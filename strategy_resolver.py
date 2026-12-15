"""Fail-closed bridge to Freqtrade's authoritative strategy resolver."""

from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

import CONFIG


RESULT_PREFIX = "STRATSCORER_STRATEGY_MANIFEST="
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_. ()-]*\.py$")


class StrategyResolutionError(ValueError):
    """Raised when Freqtrade cannot resolve exactly one approved strategy."""


def validate_strategy_input(strategy_input: object) -> str:
    """Accept only a class identifier or one basename inside the strategy dir."""
    value = str(strategy_input or "").strip()
    pattern = FILENAME if value.endswith(".py") else IDENTIFIER
    if not value or not pattern.fullmatch(value):
        raise StrategyResolutionError(
            "Strategy must be a class name or a .py basename; paths are not allowed"
        )
    return value


def _resolver_timeout_seconds(strategy_count: int) -> int:
    """Return a bounded timeout for one Freqtrade resolver subprocess."""
    return max(60, min(900, 60 + max(0, strategy_count - 1) * 30))


def _run_resolver(
    command: list[str],
    *,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    timeout_seconds: int = 60,
) -> subprocess.CompletedProcess[str]:
    if runner is not None:
        return runner(command)
    with TemporaryDirectory(prefix="stratscorer-strategy-") as working_dir:
        return subprocess.run(
            command,
            cwd=working_dir,
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )


def _resolver_command(values: list[str]) -> list[str]:
    strategies_dir = Path(CONFIG.strategies_dir).resolve()
    if not strategies_dir.is_dir():
        raise StrategyResolutionError(f"Strategy directory does not exist: {strategies_dir}")

    python = Path(CONFIG.ft_dir).absolute() / ".venv" / "bin" / "python"
    if not python.is_file():
        raise StrategyResolutionError(f"Freqtrade Python is unavailable: {python}")
    helper = Path(__file__).with_name("freqtrade_strategy_probe.py").resolve(strict=True)
    command = [
        str(python), str(helper),
        "--strategies-dir", str(strategies_dir),
        "--spot-config", str(Path(CONFIG.spot_cfg).resolve()),
        "--futures-config", str(Path(CONFIG.futures_cfg).resolve()),
        "--user-data-dir", str(Path(CONFIG.user_data_dir).resolve()),
    ]
    for value in values:
        command.extend(["--strategy", value])
    return command


def _extract_payload(completed: subprocess.CompletedProcess[str]) -> dict:
    payload_line = next(
        (line for line in reversed(completed.stdout.splitlines()) if line.startswith(RESULT_PREFIX)),
        None,
    )
    if payload_line is None:
        detail = completed.stderr.strip() or completed.stdout.strip() or "no resolver output"
        raise StrategyResolutionError(f"Freqtrade strategy resolution failed: {detail}")
    try:
        return json.loads(payload_line[len(RESULT_PREFIX):])
    except json.JSONDecodeError as exc:
        raise StrategyResolutionError("Freqtrade returned an invalid strategy manifest") from exc


def _validate_manifest(manifest: dict, strategies_dir: Path) -> dict:
    if not isinstance(manifest, dict):
        raise StrategyResolutionError("Freqtrade returned no strategy manifest")
    source = Path(str(manifest.get("strategy_file", ""))).resolve()
    try:
        source.relative_to(strategies_dir)
    except ValueError as exc:
        raise StrategyResolutionError("Resolved strategy escaped the approved directory") from exc
    required = {
        "strategy_name", "strategy_source_hash", "resolver", "resolver_version",
        "effective_market_type", "timeframe", "can_short", "config_file",
    }
    missing = sorted(key for key in required if manifest.get(key) in (None, ""))
    if missing:
        raise StrategyResolutionError("Strategy manifest is incomplete: " + ", ".join(missing))
    return manifest


def resolve_strategies(
    strategy_inputs: list[object],
    *,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> list[dict]:
    """Resolve and instantiate strategies in one isolated Freqtrade runtime."""
    values = [validate_strategy_input(strategy_input) for strategy_input in strategy_inputs]
    if not values:
        return []

    strategies_dir = Path(CONFIG.strategies_dir).resolve()
    command = _resolver_command(values)
    timeout_seconds = _resolver_timeout_seconds(len(values))
    try:
        completed = _run_resolver(
            command,
            runner=runner,
            timeout_seconds=timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise StrategyResolutionError(
            f"Freqtrade strategy resolution timed out after {timeout_seconds} seconds"
        ) from exc
    except OSError as exc:
        logging.getLogger(__name__).exception("Could not run the strategy resolver")
        raise StrategyResolutionError("Could not start Freqtrade strategy validation") from exc

    payload = _extract_payload(completed)
    if completed.returncode != 0 or not payload.get("ok"):
        if payload.get("error_code") == "strategy_file_access":
            logging.getLogger(__name__).warning(
                "Strategy validation file access failure: %s", payload.get("diagnostic")
            )
        raise StrategyResolutionError(payload.get("error") or "Freqtrade rejected the strategy")

    if "manifests" in payload:
        raw_manifests = payload.get("manifests")
        if not isinstance(raw_manifests, dict):
            raise StrategyResolutionError("Freqtrade returned invalid strategy manifests")
        return [
            _validate_manifest(raw_manifests.get(value), strategies_dir)
            for value in values
        ]

    if len(values) == 1 and "manifest" in payload:
        return [_validate_manifest(payload.get("manifest"), strategies_dir)]

    raise StrategyResolutionError("Freqtrade returned no strategy manifests")


def resolve_strategy(
    strategy_input: object,
    *,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> dict:
    """Resolve and instantiate one strategy inside Freqtrade's runtime."""
    return resolve_strategies([strategy_input], runner=runner)[0]


def analysis_compatibility(manifest: dict) -> dict:
    """Expose the legacy analysis keys while retaining the full manifest."""
    return {
        **manifest,
        "strategy_name": manifest["strategy_name"],
        "can_short": bool(manifest["can_short"]),
        "has_informative": bool(manifest.get("has_informative")),
        "trailing_stop": bool(manifest.get("trailing_stop")),
    }
