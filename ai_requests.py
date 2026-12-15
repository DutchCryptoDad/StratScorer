"""Foreground AI request identities, cancellation, and lifecycle state."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


class AIRequestCancelled(RuntimeError):
    """Raised when an operator explicitly cancels a foreground AI request."""


class AIRequestTimedOut(RuntimeError):
    """Raised when the configured end-to-end AI request deadline expires."""


@dataclass
class AIRequestControl:
    """Cooperatively stops routing and closes the currently bound HTTP resource."""

    request_id: str
    backtest_id: int | None
    kind: str
    timeout_seconds: int
    started_monotonic: float = field(default_factory=time.monotonic)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _upstream: Any = field(default=None, repr=False)
    cancellation_confirmed: bool = False

    @property
    def deadline(self) -> float:
        return self.started_monotonic + self.timeout_seconds

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def raise_if_stopped(self) -> None:
        if self.cancel_event.is_set():
            raise AIRequestCancelled("AI analysis cancelled by operator")
        if self.remaining_seconds <= 0:
            self.close_upstream()
            raise AIRequestTimedOut(
                f"AI analysis timed out after {self.timeout_seconds} seconds"
            )

    def bind_upstream(self, resource: Any) -> None:
        """Bind a closeable client or stream and close it immediately if already cancelled."""
        with self._lock:
            self._upstream = resource
            cancelled = self.cancel_event.is_set()
        if cancelled:
            self.close_upstream()
            raise AIRequestCancelled("AI analysis cancelled by operator")

    def clear_upstream(self, resource: Any) -> None:
        with self._lock:
            if self._upstream is resource:
                self._upstream = None

    def close_upstream(self) -> bool:
        with self._lock:
            resource = self._upstream
            self._upstream = None
        if resource is None:
            return False
        try:
            resource.close()
            self.cancellation_confirmed = True
            return True
        except Exception:
            return False

    def cancel(self) -> bool:
        self.cancel_event.set()
        return self.close_upstream()


class AIRequestRegistry:
    """Allow one foreground provider request per result and retain terminal status."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active_by_result: dict[int, AIRequestControl] = {}
        self._status_by_id: dict[str, dict[str, Any]] = {}

    def register(
        self, request_id: str, backtest_id: int, kind: str, timeout_seconds: int
    ) -> AIRequestControl:
        with self._lock:
            current = self._active_by_result.get(backtest_id)
            if current is not None:
                raise RuntimeError(
                    f"AI request {current.request_id} is already active for this result"
                )
            control = AIRequestControl(
                request_id=request_id, backtest_id=backtest_id, kind=kind,
                timeout_seconds=timeout_seconds,
            )
            self._active_by_result[backtest_id] = control
            self._status_by_id[request_id] = self._snapshot(control, "active")
            self._trim_history()
            return control

    def cancel(self, request_id: str, backtest_id: int) -> dict[str, Any] | None:
        with self._lock:
            control = self._active_by_result.get(backtest_id)
            if control is None or control.request_id != request_id:
                return self._status_by_id.get(request_id)
        confirmed = control.cancel()
        with self._lock:
            status = "cancelled" if confirmed else "cancellation_not_confirmed"
            snapshot = self._snapshot(control, status)
            self._status_by_id[request_id] = snapshot
            return dict(snapshot)

    def finish(self, control: AIRequestControl, status: str) -> dict[str, Any]:
        with self._lock:
            if self._active_by_result.get(control.backtest_id) is control:
                self._active_by_result.pop(control.backtest_id, None)
            snapshot = self._snapshot(control, status)
            self._status_by_id[control.request_id] = snapshot
            return dict(snapshot)

    def status(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            value = self._status_by_id.get(request_id)
            return dict(value) if value else None

    @staticmethod
    def _snapshot(control: AIRequestControl, status: str) -> dict[str, Any]:
        return {
            "request_id": control.request_id,
            "backtest_id": control.backtest_id,
            "kind": control.kind,
            "status": status,
            "provider_cancellation_confirmed": control.cancellation_confirmed,
        }

    def _trim_history(self) -> None:
        while len(self._status_by_id) > 500:
            self._status_by_id.pop(next(iter(self._status_by_id)))


AI_REQUESTS = AIRequestRegistry()
