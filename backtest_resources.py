"""Resource monitoring and controlled termination for Freqtrade subprocesses."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import signal
import threading
import time


MIB = 1024 * 1024


@dataclass
class ResourceTelemetry:
    """Bounded, non-sensitive measurements for one backtest process group."""

    peak_rss_bytes: int = 0
    minimum_available_bytes: int | None = None
    cutoff_reason: str | None = None
    cutoff_message: str | None = None
    terminated_with_sigkill: bool = False

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _memory_available_bytes(meminfo_path: Path = Path("/proc/meminfo")) -> int | None:
    try:
        for line in meminfo_path.read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _process_group_rss_bytes(process_group: int, proc_root: Path = Path("/proc")) -> int:
    """Return RSS for processes still belonging to an exact process group."""
    page_size = os.sysconf("SC_PAGE_SIZE")
    total = 0
    try:
        entries = proc_root.iterdir()
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="ascii")
            closing = stat.rfind(")")
            fields = stat[closing + 2:].split()
            # After stripping pid/comm, pgrp is field index 2.
            if closing < 0 or int(fields[2]) != process_group:
                continue
            rss_pages = int((entry / "statm").read_text(encoding="ascii").split()[1])
            total += rss_pages * page_size
        except (OSError, ValueError, IndexError):
            continue
    return total


class BacktestResourceMonitor:
    """Watch a dedicated process group and stop it before host exhaustion."""

    def __init__(
        self,
        process,
        *,
        max_rss_bytes: int,
        min_available_bytes: int,
        interval_seconds: float = 1.0,
        breach_samples: int = 3,
        terminate_grace_seconds: float = 10.0,
    ) -> None:
        self.process = process
        self.process_group = os.getpgid(process.pid)
        self.max_rss_bytes = max_rss_bytes
        self.min_available_bytes = min_available_bytes
        self.interval_seconds = max(0.1, interval_seconds)
        self.breach_samples = max(1, breach_samples)
        self.terminate_grace_seconds = max(0.1, terminate_grace_seconds)
        self.telemetry = ResourceTelemetry()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> ResourceTelemetry:
        self._stop.set()
        self._thread.join(timeout=self.interval_seconds + 1)
        return self.telemetry

    def _run(self) -> None:
        breaches = 0
        while not self._stop.wait(self.interval_seconds):
            if self.process.poll() is not None:
                return
            rss = _process_group_rss_bytes(self.process_group)
            available = _memory_available_bytes()
            self.telemetry.peak_rss_bytes = max(self.telemetry.peak_rss_bytes, rss)
            if available is not None:
                current_min = self.telemetry.minimum_available_bytes
                self.telemetry.minimum_available_bytes = (
                    available if current_min is None else min(current_min, available)
                )

            reason = None
            message = None
            if self.max_rss_bytes > 0 and rss >= self.max_rss_bytes:
                reason = "memory_soft_limit"
                message = (
                    "Backtest cut off before host memory was exhausted: the "
                    "strategy exceeded the configured backtest memory limit."
                )
            elif (
                available is not None
                and self.min_available_bytes > 0
                and available <= self.min_available_bytes
            ):
                reason = "host_memory_reserve"
                message = (
                    "Backtest cut off before host memory was exhausted: continuing "
                    "would consume the configured host memory reserve."
                )

            breaches = breaches + 1 if reason else 0
            if reason and breaches >= self.breach_samples:
                self.telemetry.cutoff_reason = reason
                self.telemetry.cutoff_message = message
                self._terminate_process_group()
                return

    def _same_process_group(self) -> bool:
        try:
            return self.process.poll() is None and os.getpgid(self.process.pid) == self.process_group
        except (ProcessLookupError, PermissionError):
            return False

    def _terminate_process_group(self) -> None:
        if not self._same_process_group():
            return
        try:
            os.killpg(self.process_group, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return
        deadline = time.monotonic() + self.terminate_grace_seconds
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                return
            if self._stop.wait(0.1):
                return
        if self._same_process_group():
            try:
                os.killpg(self.process_group, signal.SIGKILL)
                self.telemetry.terminated_with_sigkill = True
            except (ProcessLookupError, PermissionError):
                pass


def monitor_settings(config) -> dict[str, object]:
    """Load and validate resource limits from application configuration."""
    max_mib = int(os.getenv(
        "BACKTEST_MAX_MEMORY_MIB",
        str(getattr(config, "backtest_max_memory_mib", 12 * 1024)),
    ))
    reserve_mib = int(os.getenv(
        "BACKTEST_HOST_MEMORY_RESERVE_MIB",
        str(getattr(config, "backtest_host_memory_reserve_mib", 4096)),
    ))
    if max_mib < 512 or reserve_mib < 512:
        raise ValueError("Backtest memory limits must each be at least 512 MiB")
    return {
        "max_rss_bytes": max_mib * MIB,
        "min_available_bytes": reserve_mib * MIB,
        "interval_seconds": float(os.getenv(
            "BACKTEST_MEMORY_SAMPLE_SECONDS",
            str(getattr(config, "backtest_memory_sample_seconds", 1)),
        )),
        "breach_samples": int(os.getenv(
            "BACKTEST_MEMORY_BREACH_SAMPLES",
            str(getattr(config, "backtest_memory_breach_samples", 3)),
        )),
        "terminate_grace_seconds": float(
            os.getenv(
                "BACKTEST_TERMINATE_GRACE_SECONDS",
                str(getattr(config, "backtest_terminate_grace_seconds", 10)),
            )
        ),
    }


def classify_process_failure(return_code: int, telemetry: ResourceTelemetry) -> tuple[str, str, str]:
    """Return status, reason code, and safe user message for a failed process."""
    if telemetry.cutoff_reason:
        return "cut_off", telemetry.cutoff_reason, str(telemetry.cutoff_message)
    if return_code == -signal.SIGKILL:
        return (
            "cut_off",
            "process_sigkill_probable_oom",
            "Backtest cut off: the process was killed (SIGKILL/-9), probably because "
            "it exhausted available memory. StratScorer did not retry it automatically.",
        )
    return "failed", "process_exit", f"Backtest process exited with status {return_code}."
