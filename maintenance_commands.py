"""Run trusted local Freqtrade maintenance with an independent wall-clock limit."""

from contextlib import nullcontext, suppress
import logging
import os
from queue import Queue
import selectors
import signal
import subprocess
from tempfile import TemporaryDirectory
import threading
import time

from redis.exceptions import RedisError

from job_logs import MAX_BYTES, MAX_LINES


COMMAND_SECONDS = 30
DOWNLOAD_SECONDS = 7200
OUTPUT_TTL = 7200
MAX_LINE = 64 * 1024
logger = logging.getLogger(__name__)


def _stream(process, deadline, cancelled, emit):
    """Observe the deadline even with no output, partial lines or a closed pipe."""
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        pending = b""
        while True:
            if cancelled.is_set():
                raise InterruptedError
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            wait = min(remaining, 0.1)
            if not selector.get_map():
                # Even a successful leader may have left helpers with both
                # output descriptors closed. Keep its process group reserved.
                if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    _terminate(process)
                    return process.returncode
                cancelled.wait(wait)
                continue
            if not selector.select(wait):
                continue
            chunk = os.read(process.stdout.fileno(), MAX_LINE)
            if not chunk:
                selector.unregister(process.stdout)
                if pending:
                    emit([pending])
                continue
            *lines, pending = (pending + chunk).split(b"\n")
            if len(pending) >= MAX_LINE:
                lines.append(pending)
                pending = b""
            if lines:
                emit(lines)


def _terminate(process):
    """Stop the private process group, including helpers retaining the pipe."""
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    # Keep the group leader unreaped during the grace period to prevent PID reuse.
    time.sleep(0.25)
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


class _Output:
    """Bound progress in memory and Redis without blocking the subprocess reader."""

    def __init__(self, redis, key):
        self.queue = Queue(maxsize=MAX_LINES)
        self.remaining = MAX_LINES - 3  # reserve truncation, message and exit code
        self.truncated = False
        self.writer = threading.Thread(target=self._publish, args=(redis, key), daemon=True)
        self.writer.start()

    def _publish(self, redis, key):
        while True:
            final, lines = self.queue.get()
            try:
                with redis.pipeline() as pipe:
                    pipe.rpush(key, *lines)
                    pipe.expire(key, OUTPUT_TTL)
                    pipe.execute()
            except RedisError as exc:
                logger.warning("Maintenance output unavailable (%s)", type(exc).__name__)
            if final:
                return

    def emit(self, lines):
        if len(lines) > self.remaining:
            self.truncated = True
        if not self.remaining:
            return
        batch = []
        for raw in lines[:self.remaining]:
            line = raw.decode("utf-8", errors="replace").rstrip("\r")
            if line.startswith(("__EXIT_CODE__:", "__ERROR__:")):
                line = " " + line
            encoded = line.encode()
            if len(encoded) > MAX_BYTES:
                line = encoded[:MAX_BYTES - 3].decode(errors="ignore") + "..."
            batch.append(line)
        self.remaining -= len(batch)
        self.queue.put_nowait((False, batch))

    def finish(self, message, code):
        lines = ["Additional output omitted."] if self.truncated else []
        self.queue.put_nowait((True, [*lines, message, f"__EXIT_CODE__:{code}"]))
        self.writer.join(timeout=2)


def command_timeout(kind):
    """Expose the same elapsed-time limit to the command runner and UI."""
    return DOWNLOAD_SECONDS if kind.startswith("download-") else COMMAND_SECONDS


def run_command(redis, key, command, cwd, kind, cancelled):
    """Always publish one terminal marker, after stream and process cleanup."""
    timeout = command_timeout(kind)
    output = _Output(redis, key)
    code = -1
    message = "Command failed."
    try:
        directory = (TemporaryDirectory(prefix="stratscorer-list-strategies-")
                     if kind == "list-strategies" else nullcontext(cwd))
        with directory as working_dir:
            deadline = time.monotonic() + timeout
            process = subprocess.Popen(
                command, cwd=working_dir, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=True,
            )
            with process.stdout:
                try:
                    code = _stream(process, deadline, cancelled, output.emit)
                finally:
                    if process.returncode is None:
                        _terminate(process)
            message = "Command completed successfully." if code == 0 else f"Command exited with code {code}."
    except InterruptedError:
        message = "Command cancelled."
    except TimeoutError:
        message = f"Command timed out after {timeout} seconds."
    except Exception as exc:
        logger.warning("Maintenance command failed (%s)", type(exc).__name__)
    finally:
        output.finish(message, code)


class Maintenance:
    """Track only maintenance threads started by this single web process."""

    def __init__(self):
        self.stop = threading.Event()
        self.lock = threading.RLock()
        self.active = set()

    def start(self, *args):
        """Start a command unless service shutdown has already begun."""
        def work():
            try:
                run_command(*args, self.stop)
            finally:
                with self.lock:
                    self.active.discard(thread)

        thread = threading.Thread(target=work, daemon=True)
        with self.lock:
            if self.stop.is_set():
                return False
            self.active.add(thread)
            try:
                thread.start()
            except Exception:
                self.active.discard(thread)
                raise
        return True

    def shutdown(self):
        """Cancel ongoing maintenance and allow a bounded time to reap children."""
        self.stop.set()
        deadline = time.monotonic() + 4
        with self.lock:
            active = list(self.active)
        for thread in active:
            thread.join(timeout=max(0, deadline - time.monotonic()))
