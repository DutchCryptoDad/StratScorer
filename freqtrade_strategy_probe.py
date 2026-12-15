#!/usr/bin/env python3
"""Resolve one or more strategies through Freqtrade and emit manifests.

This file is executed with Freqtrade's own virtual-environment interpreter.  It
must therefore only depend on the standard library and Freqtrade itself.
"""

from __future__ import annotations

import argparse
import ast
import errno
import hashlib
import inspect
import textwrap
import json
from importlib.metadata import version
from pathlib import Path


RESULT_PREFIX = "STRATSCORER_STRATEGY_MANIFEST="


class StrategyFileAccessError(Exception):
    """Carry file-access diagnostics from strategy import or initialization."""

    def __init__(self, phase: str, error: OSError, strategy_class: str | None = None):
        super().__init__(
            f"Strategy validation failed during {phase} because the strategy could not "
            "access a file. For logging, use logging.getLogger(__name__) and let "
            "Freqtrade manage the output. Remove file writes from import and initialization."
        )
        self.diagnostic = {
            "phase": phase,
            "exception": type(error).__name__,
            "errno": error.errno,
            "path": error.filename,
            "cwd": str(Path.cwd()),
            "strategy_class": strategy_class,
        }


def _config(
    path: str,
    strategies_dir: Path,
    strategy_name: str,
    user_data_dir: Path,
) -> dict:
    from freqtrade.configuration import Configuration
    from freqtrade.enums import RunMode

    # Freqtrade initializes the user directory while loading configuration.
    config = Configuration(
        {"config": [path], "user_data_dir": str(user_data_dir)}, RunMode.OTHER
    ).get_config()
    config["strategy"] = strategy_name
    config["strategy_path"] = str(strategies_dir)
    config["recursive_strategy_search"] = False
    return config


def _candidate(strategy_input: str, strategies_dir: Path) -> dict:
    from freqtrade.resolvers import StrategyResolver

    if strategy_input.endswith(".py"):
        source_candidates = [(strategies_dir / strategy_input).resolve()]
    else:
        source_candidates = []
        # AST is only a side-effect-free candidate index. Freqtrade remains the
        # authority that imports and validates the selected IStrategy class.
        for source in strategies_dir.glob("*.py"):
            try:
                tree = ast.parse(source.read_text(encoding="utf-8"))
            except (OSError, SyntaxError, UnicodeError):
                continue
            if any(
                isinstance(node, ast.ClassDef) and node.name == strategy_input
                for node in tree.body
            ):
                source_candidates.append(source.resolve())

    candidates = []
    for location in source_candidates:
        try:
            location.relative_to(strategies_dir)
        except ValueError:
            continue
        if not location.is_file() or location.suffix != ".py":
            continue
        object_name = None if strategy_input.endswith(".py") else strategy_input
        for item in StrategyResolver._get_valid_object(  # Freqtrade's loader primitive.
            location, object_name=object_name, enum_failed=True
        ):
            if item is None:
                continue
            strategy_class = item[0]
            candidates.append({
                "name": strategy_class.__name__,
                "class": strategy_class,
                "location": location,
            })

    if not candidates:
        raise ValueError(f"Unknown or unloadable strategy: {strategy_input}")
    identities = {(item["name"], str(item["location"])) for item in candidates}
    if len(identities) != 1:
        details = ", ".join(f"{name} in {path}" for name, path in sorted(identities))
        raise ValueError(f"Ambiguous strategy selection: {details}")
    return candidates[0]


def _empty_informative_stub(method) -> bool:
    """Recognize only a literal empty return, preserving dynamic pair discovery."""
    try:
        node = ast.parse(textwrap.dedent(inspect.getsource(method))).body[0]
    except (OSError, TypeError, SyntaxError, IndexError):
        return False
    if not isinstance(node, ast.FunctionDef) or node.decorator_list:
        return False
    body = node.body[1:] if ast.get_docstring(node) is not None else node.body
    return (len(body) == 1 and isinstance(body[0], ast.Return)
            and isinstance(body[0].value, (ast.List, ast.Tuple))
            and not body[0].value.elts)


def build_manifest(args: argparse.Namespace, strategy_input: str) -> dict:
    from freqtrade.resolvers import StrategyResolver
    from freqtrade.strategy import IStrategy

    strategies_dir = Path(args.strategies_dir).resolve(strict=True)
    try:
        candidate = _candidate(strategy_input, strategies_dir)
    except OSError as exc:
        if exc.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
            raise
        raise StrategyFileAccessError("import", exc) from exc
    strategy_name = candidate["name"]
    strategy_class = candidate["class"]
    can_short = bool(getattr(strategy_class, "can_short", False))
    config_path = args.futures_config if can_short else args.spot_config
    user_data_dir = Path(args.user_data_dir).resolve(strict=True)
    effective_config = _config(
        config_path, strategies_dir, strategy_name, user_data_dir
    )
    try:
        strategy = StrategyResolver.load_strategy(effective_config)
    except OSError as exc:
        if exc.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
            raise
        raise StrategyFileAccessError("strategy loading", exc, strategy_name) from exc

    source_path = Path(candidate["location"]).resolve(strict=True)
    source_path.relative_to(strategies_dir)
    informative_timeframes = {
        str(data.timeframe)
        for data, _method in getattr(strategy, "_ft_informative", [])
        if getattr(data, "timeframe", None)
    }
    informative_error = None
    custom_informative_method = (
        type(strategy).informative_pairs is not IStrategy.informative_pairs
    )
    try:
        for pair_info in strategy.informative_pairs() or []:
            if len(pair_info) >= 2 and pair_info[1]:
                informative_timeframes.add(str(pair_info[1]))
    except Exception as exc:  # Some strategies require an initialized DataProvider.
        informative_error = f"{type(exc).__name__}: {exc}"

    protections = getattr(strategy, "protections", [])
    try:
        json.dumps(protections)
    except TypeError:
        protections = repr(protections)

    config_bytes = Path(config_path).read_bytes()
    effective_parameters = {
        "minimal_roi": strategy.minimal_roi,
        "stoploss": float(strategy.stoploss),
        "trailing_stop": bool(strategy.trailing_stop),
        "trailing_stop_positive": getattr(strategy, "trailing_stop_positive", None),
        "trailing_stop_positive_offset": getattr(
            strategy, "trailing_stop_positive_offset", None
        ),
        "startup_candle_count": getattr(strategy, "startup_candle_count", None),
        "position_adjustment_enable": getattr(
            strategy, "position_adjustment_enable", False
        ),
        "max_entry_position_adjustment": getattr(
            strategy, "max_entry_position_adjustment", -1
        ),
        "process_only_new_candles": getattr(
            strategy, "process_only_new_candles", True
        ),
        "order_types": getattr(strategy, "order_types", None),
        "use_exit_signal": getattr(strategy, "use_exit_signal", True),
    }
    return {
        "schema_version": "stratscorer.strategy-resolution.v1",
        "resolver": "freqtrade.StrategyResolver",
        "resolver_version": version("freqtrade"),
        "strategy_name": strategy_name,
        "strategy_file": str(source_path),
        "strategy_source_hash": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "config_file": str(Path(config_path).resolve()),
        "config_hash": hashlib.sha256(config_bytes).hexdigest(),
        "user_data_dir": str(user_data_dir),
        "effective_market_type": "futures" if bool(strategy.can_short) else "spot",
        "can_short": bool(strategy.can_short),
        "timeframe": str(strategy.timeframe),
        "trailing_stop": bool(strategy.trailing_stop),
        "informative_timeframes": sorted(informative_timeframes),
        "has_informative": bool(informative_timeframes) or informative_error is not None or (
            custom_informative_method and not _empty_informative_stub(strategy.informative_pairs)
        ),
        "custom_informative_method": custom_informative_method,
        "informative_discovery_warning": informative_error,
        "protections": protections,
        "stoploss": float(strategy.stoploss),
        "effective_parameters": effective_parameters,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strategy", required=True, action="append")
    parser.add_argument("--strategies-dir", required=True)
    parser.add_argument("--spot-config", required=True)
    parser.add_argument("--futures-config", required=True)
    parser.add_argument("--user-data-dir", required=True)
    args = parser.parse_args()
    current_strategy = None
    try:
        if len(args.strategy) == 1:
            current_strategy = args.strategy[0]
            result = {"ok": True, "manifest": build_manifest(args, current_strategy)}
        else:
            manifests = {}
            for strategy_input in args.strategy:
                current_strategy = strategy_input
                manifests[strategy_input] = build_manifest(args, strategy_input)
            result = {"ok": True, "manifests": manifests}
        exit_code = 0
    except StrategyFileAccessError as exc:
        result = {
            "ok": False,
            "error": str(exc),
            "error_code": "strategy_file_access",
            "diagnostic": {"strategy_input": current_strategy, **exc.diagnostic},
        }
        exit_code = 2
    except Exception as exc:
        if len(args.strategy) == 1 or current_strategy is None:
            error = f"{type(exc).__name__}: {exc}"
        else:
            error = f"{current_strategy}: {type(exc).__name__}: {exc}"
        result = {"ok": False, "error": error}
        exit_code = 2
    print(RESULT_PREFIX + json.dumps(result, sort_keys=True, default=str))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
