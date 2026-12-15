"""Install or update the daily benchmark from the trusted-LAN maintenance console."""

import logging
import os
from pathlib import Path
from threading import Thread
from time import monotonic
from uuid import uuid4

import requests

from deployment import download_btc_benchmark as source


def start_download(redis, data_dir, configured):
    """Reuse the command output stream without invoking Freqtrade or a shell."""
    destination = Path(data_dir) / "BTC_USDT-1d.feather"
    if Path(configured) not in (source.ROOT / destination.name, destination):
        return {"error": "A custom BTC benchmark is configured. No file was changed."}, 409
    if destination.is_symlink() or (destination.exists() and not destination.is_file()):
        return {"error": "Expected a regular managed benchmark file. No file was changed."}, 409

    job_id = str(uuid4())
    key = f"freqtrade_output:{job_id}"

    def report(*lines):
        with redis.pipeline() as pipe:
            pipe.rpush(key, *lines)
            pipe.expire(key, 7200)
            pipe.execute()

    def run():
        try:
            deadline = monotonic() + 1800

            def progress(message):
                if monotonic() >= deadline:
                    raise TimeoutError("Benchmark download timed out")
                report(message)

            with requests.Session() as session:
                summary = source.publish_locked(
                    destination, lambda name: source.download(session, name),
                    update=True, progress=progress,
                )
            from btc_benchmark import benchmark_status
            status = benchmark_status(destination)
            report(summary.replace(status, "").strip(), status, "__EXIT_CODE__:0")
        except Exception as exc:
            logging.getLogger(__name__).warning("BTC download failed (%s)", type(exc).__name__)
            report("Download failed. Check Binance availability, archive checksums and data directory permissions.",
                   "__EXIT_CODE__:1")
        finally:
            os.close(lock)

    # A directory lock coordinates web processes and is released on process exit.
    try:
        lock = source.acquire_lock(data_dir)
    except BlockingIOError:
        return {"error": "A benchmark download is already running."}, 409
    except OSError:
        return {"error": "Benchmark directory unavailable."}, 503
    try:
        report("Checking Binance Spot BTC/USDT daily archives…")
        Thread(target=run, daemon=True).start()
    except Exception:
        os.close(lock)
        return {"error": "Unable to start the benchmark download."}, 503
    return {"success": True, "job_id": job_id, "command": "download-btc-benchmark"}
