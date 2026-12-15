import json
import hashlib
import math
import re
import tempfile
from contextlib import closing
import zipfile
import os
from pathlib import Path
import CONFIG
import database


STRATEGY_PARAMETER_KEYS = (
    "minimal_roi", "stoploss", "trailing_stop", "trailing_stop_positive",
    "trailing_stop_positive_offset", "trailing_only_offset_is_reached",
    "use_custom_stoploss", "use_exit_signal", "exit_profit_only",
    "exit_profit_offset", "ignore_roi_if_entry_signal", "timeframe",
    "timeframe_detail", "trading_mode", "margin_mode", "stake_amount",
    "max_open_trades", "enable_protections",
)


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _store_content_addressed(source, destination_dir, payload=None):
    """Store one immutable artifact and return its path and SHA-256."""
    source = Path(source)
    destination_dir = Path(destination_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    content = source.read_bytes() if payload is None else payload
    digest = _sha256_bytes(content)
    destination = destination_dir / f"{source.stem}-{digest[:12]}{source.suffix}"
    if destination.exists():
        if _sha256_file(destination) != digest:
            raise ValueError(f"Immutable artifact collision: {destination}")
    else:
        # Only expose complete files. Concurrent writers can publish the same bytes.
        with tempfile.NamedTemporaryFile(dir=destination_dir, delete=False) as handle:
            pending = Path(handle.name)
            try:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
                try:
                    os.link(pending, destination)
                except FileExistsError:
                    if _sha256_file(destination) != digest:
                        raise ValueError("Immutable artifact collision")
            finally:
                pending.unlink(missing_ok=True)
    return destination, digest


def _finite_number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _analysis_config(value):
    """Project only known research settings. Never copy arbitrary subtrees."""
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ("fee", "stake_amount", "max_open_trades", "dry_run_wallet",
                "stoploss", "trailing_stop_positive", "trailing_stop_positive_offset",
                "exit_profit_offset", "tradable_balance_ratio"):
        if _finite_number(value.get(key)):
            result[key] = value[key]
    for key in ("trailing_stop", "trailing_only_offset_is_reached", "use_custom_stoploss",
                "use_exit_signal", "exit_profit_only", "ignore_roi_if_entry_signal",
                "enable_protections"):
        if type(value.get(key)) is bool:
            result[key] = value[key]
    for key, pattern in {
        "timeframe": r"[1-9][0-9]{0,3}[smhdwMy]",
        "timeframe_detail": r"[1-9][0-9]{0,3}[smhdwMy]",
        "stake_currency": r"[A-Z0-9]{2,12}",
        "margin_mode": r"isolated|cross",
        "trading_mode": r"spot|futures|margin",
    }.items():
        if isinstance(value.get(key), str) and re.fullmatch(pattern, value[key]):
            result[key] = value[key]
    if value.get("stake_amount") == "unlimited":
        result["stake_amount"] = "unlimited"
    roi = value.get("minimal_roi")
    if isinstance(roi, dict):
        result["minimal_roi"] = {k: v for k, v in roi.items()
                                 if re.fullmatch(r"[0-9]+", k) and _finite_number(v)}
    selection = value.get("pairlists")
    if isinstance(selection, list) and selection:
        # Keep a category only. Plugin settings and implementation names stay private.
        methods = [p.get("method") if isinstance(p, dict) else None for p in selection]
        if methods == ["StaticPairList"]:
            result["pair_selection"] = "static"
        elif any(method in ("VolumePairList", "PercentChangePairList", "MarketCapPairList")
                 for method in methods):
            result["pair_selection"] = "dynamic"
        else:
            result["pair_selection"] = "filtered_or_unknown"
    exchange = value.get("exchange")
    if isinstance(exchange, dict):
        safe = {}
        name = exchange.get("name")
        if isinstance(name, str) and re.fullmatch(r"[a-z0-9]{2,24}", name):
            safe["name"] = name
        for key in ("pair_whitelist", "pair_blacklist"):
            pairs = exchange.get(key)
            if isinstance(pairs, list):
                safe[key] = [pair for pair in pairs if isinstance(pair, str)
                             and re.fullmatch(r"[A-Z0-9]{1,20}/[A-Z0-9]{1,16}(:[A-Z0-9]{1,16})?", pair)]
                if key == "pair_whitelist" and len(safe[key]) != len(pairs):
                    safe["pair_whitelist_partial"] = True
        # Keep the previous placeholder format for standard exchange fields.
        for key in ("key", "secret", "password"):
            if key in exchange:
                safe[key] = "<redacted>"
        if safe:
            result["exchange"] = safe
    return result


def remove_unreferenced_artifacts(paths):
    """Remove committed-result files only when no database row references them."""
    return remove_files_within(
        database.unreferenced_artifact_paths(paths),
        [CONFIG.trade_data_jsons_dir, CONFIG.strategy_and_config_dir],
    )


def remove_files_within(paths, allowed_roots):
    """Remove only regular, non-symlink files contained in approved roots."""
    removed = []
    errors = []
    roots = [Path(root).resolve() for root in allowed_roots]
    for stored_path in sorted({str(value) for value in paths if value}):
        path = Path(stored_path)
        try:
            resolved = path.resolve(strict=True)
        except FileNotFoundError:
            continue
        except (OSError, RuntimeError) as exc:
            errors.append(f"{path}: {exc}")
            continue
        if not any(_is_relative_to(resolved, root) for root in roots):
            errors.append(f"Refusing to remove file outside approved roots: {path}")
            continue
        if path.is_symlink() or not resolved.is_file():
            errors.append(f"Refusing to remove non-regular artifact: {path}")
            continue
        try:
            resolved.unlink()
            removed.append(str(resolved))
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    return {"removed": removed, "errors": errors}


def _is_relative_to(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False

def get_latest_backtest_filename(results_dir=None):
    """
    Read .last_result.json to find the latest backtest zip filename.
    """
    results_dir = Path(results_dir or CONFIG.freqtrade_results_dir)
    last_result_path = results_dir / ".last_result.json"
    if not last_result_path.exists():
        print(f"Error: {last_result_path} not found.")
        return None

    try:
        with open(last_result_path, 'r') as f:
            data = json.load(f)
            return data.get("latest_backtest")
    except Exception as e:
        print(f"Error reading .last_result.json: {e}")
        return None


def process_latest_result(
    zip_filename=None, job_id=None, provenance=None, reuse_existing=True,
    results_dir=None,
):
    """
    Extract and process the latest backtest result.
    If zip_filename is provided, process that specific file.
    """
    if not zip_filename:
        zip_filename = get_latest_backtest_filename(results_dir)

    if not zip_filename:
        return []

    results_dir = Path(results_dir or CONFIG.freqtrade_results_dir)
    zip_path = results_dir / zip_filename
    return _process_zip(zip_path, job_id, provenance, reuse_existing)["result_ids"]


def _process_zip(zip_path, job_id=None, provenance=None, reuse_existing=True):
    """Provide safe per-file status while keeping the legacy list-returning API."""
    report = {"filename": zip_path.name, "status": "failed", "result_ids": []}
    try:
        with zip_path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            ids = database.completed_import_ids(digest) if reuse_existing else []
            if ids:
                _check_unchanged(zip_path, before)
                return {**report, "status": "skipped", "result_ids": ids}
            with tempfile.TemporaryDirectory() as tmp:
                stream.seek(0)
                with zipfile.ZipFile(stream) as archive:
                    archive.extractall(tmp)
                _check_unchanged(zip_path, before)
                ids = _import_extracted(Path(tmp), zip_path, digest, job_id,
                                                 provenance or {}, reuse_existing)
                report.update(status="processed", result_ids=ids)
    except zipfile.BadZipFile:
        report["reason"] = "invalid_zip"
    except (ValueError, KeyError, TypeError, AttributeError):
        report["reason"] = "invalid_result"
    except OSError:
        report["reason"] = "file_error"
    except Exception:
        report["reason"] = "import_failed"
    return report


def _check_unchanged(path, before):
    """Reject replacement or writes between opening the ZIP and reading it."""
    after = path.stat()
    if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
            after.st_size, after.st_mtime_ns):
        raise OSError("Archive changed during import")


def _import_extracted(extract_dir, zip_path, origin_zip_hash, job_id, provenance, reuse_existing):
    """Publish immutable artifacts first, then commit all strategies together."""
    # Identify files
    json_file = None
    strategy_file = None
    config_file = None

    for file_path in extract_dir.glob("*"):
        if file_path.name.endswith("_config.json"):
            config_file = file_path
        elif file_path.name.startswith("backtest-result-") and file_path.name.endswith(".json"):
            json_file = file_path
        elif file_path.name.endswith(".py"):
            strategy_file = file_path

    if not json_file:
        raise ValueError("Missing result JSON")

    result_ids = []

    # Store content-addressed artifacts so a later run can never overwrite
    # the exact files referenced by an older result.
    dest_json_path, result_artifact_hash = _store_content_addressed(
        json_file, CONFIG.trade_data_jsons_dir
    )

    # Strategy & Config. Persist only the analysis settings.
    dest_strat_path = None
    strategy_artifact_hash = None
    if strategy_file:
        dest_strat_path, strategy_artifact_hash = _store_content_addressed(
            strategy_file, CONFIG.strategy_and_config_dir
        )

    dest_config_path = None
    config_artifact_hash = None
    if config_file:
        raw_config = json.loads(config_file.read_text(encoding="utf-8"))
        redacted_config = _analysis_config(raw_config)
        redacted_payload = (json.dumps(redacted_config, indent=2, sort_keys=True) + "\n").encode("utf-8")
        dest_config_path, config_artifact_hash = _store_content_addressed(
            config_file, CONFIG.strategy_and_config_dir, payload=redacted_payload
        )

    data = json.loads(dest_json_path.read_bytes())

    strategies_data = data.get("strategy", {})
    if not isinstance(strategies_data, dict) or not strategies_data:
        raise ValueError("Missing strategy results")
    with closing(database.get_db_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for strat_name, strat_stats in strategies_data.items():
            trades = strat_stats.get("trades", [])
            if not isinstance(trades, list):
                raise ValueError("Invalid trades")
            strategy_metadata = provenance.get("strategy_metadata") or {}
            parameters = {
                key: strat_stats.get(key)
                for key in STRATEGY_PARAMETER_KEYS
                if key in strat_stats
            }
            provenance_record = {
                "schema_version": "result-provenance-v1",
                "import_complete": {"strategies": len(strategies_data), "trades": len(trades)},
                "job_id": job_id,
                "strategy_name": strat_name,
                "timeframe": strat_stats.get("timeframe"),
                "timerange": strat_stats.get("timerange"),
                "result_artifact_hash": result_artifact_hash,
                "strategy_artifact_hash": strategy_artifact_hash,
                "config_artifact_hash": config_artifact_hash,
                "origin_zip_hash": origin_zip_hash,
                "resolver": strategy_metadata.get("resolver"),
                "resolver_version": strategy_metadata.get("resolver_version"),
                "preflight_strategy_source_hash": strategy_metadata.get("strategy_source_hash"),
                "parameters": parameters,
            }
            identity_record = {
                key: provenance_record[key]
                for key in (
                    "schema_version", "strategy_name", "timeframe", "timerange",
                    "result_artifact_hash", "strategy_artifact_hash",
                    "config_artifact_hash", "parameters",
                )
            }
            provenance_identity_hash = _sha256_bytes(
                _canonical_json(identity_record).encode("utf-8")
            )
            db_data = {
                "strategy_name": strat_name,
                "job_id": job_id,
                "timeframe": strat_stats.get("timeframe"),
                "timerange": strat_stats.get("timerange"),
                "stoploss": strat_stats.get("stoploss"),
                "trailing_stop": strat_stats.get("trailing_stop"),

                "total_trades": strat_stats.get("total_trades"),
                "winrate": strat_stats.get("winrate"),
                "profit_total": strat_stats.get("profit_total"),
                "profit_total_pct": strat_stats.get("profit_total_pct"), # Note: might be in comparison or calculated
                "profit_factor": strat_stats.get("profit_factor"),
                "max_drawdown_abs": strat_stats.get("max_drawdown_abs"),
                "max_drawdown_account": strat_stats.get("max_drawdown_account"),
                "sharpe": strat_stats.get("sharpe"),
                "sortino": strat_stats.get("sortino"),
                "calmar": strat_stats.get("calmar"),
                "cagr": strat_stats.get("cagr"),
                "expectancy": strat_stats.get("expectancy"),
                "expectancy_ratio": strat_stats.get("expectancy_ratio"),
                "sqn": strat_stats.get("sqn"),

                "json_file_path": str(dest_json_path),
                "strategy_file_path": str(dest_strat_path) if dest_strat_path else None,
                "config_file_path": str(dest_config_path) if dest_config_path else None,
                "provenance_identity_hash": provenance_identity_hash,
                "result_artifact_hash": result_artifact_hash,
                "strategy_artifact_hash": strategy_artifact_hash,
                "config_artifact_hash": config_artifact_hash,
                "parameters_json": _canonical_json(parameters),
                "provenance_json": _canonical_json(provenance_record),
                "origin_zip_path": str(zip_path.resolve()),
                "origin_zip_hash": origin_zip_hash,
            }
            db_data.update({
                "strategy_source_hash": (
                    strategy_artifact_hash or strategy_metadata.get("strategy_source_hash")
                ),
                "strategy_resolver": strategy_metadata.get("resolver"),
                "strategy_resolver_version": strategy_metadata.get("resolver_version"),
                "strategy_metadata_json": (
                    json.dumps(strategy_metadata, sort_keys=True) if strategy_metadata else None
                ),
                "effective_market_type": strategy_metadata.get("effective_market_type"),
                "effective_timeframe": strat_stats.get("timeframe"),
                # Legacy compatibility columns are automatic and never require
                # operator input. AI family classification is stored separately.
                "experiment_family": (
                    f"source:{strategy_artifact_hash}"
                    if strategy_artifact_hash else f"strategy:{strat_name}"
                ),
                "evaluation_role": "research",
                "trial_id": None,
            })

            if "strategy_comparison" in data:
                for comp in data["strategy_comparison"]:
                    if comp["key"] == strat_name:
                        db_data["profit_total_pct"] = comp.get("profit_total_pct")
                        break

            result_id = database.import_strategy(conn, db_data, trades, reuse_existing)
            result_ids.append(result_id)
    return result_ids


def process_all_results():
    """Continue after bad archives and preserve the outcome of every input."""
    summary = {"processed": 0, "skipped": 0, "failed": 0, "files": []}
    try:
        paths = sorted(path for path in Path(CONFIG.freqtrade_results_dir).iterdir()
                       if path.match("backtest-result-*.zip"))
    except OSError:
        return {**summary, "success": False, "status": "failed", "error": "scan_failed"}
    for path in paths:
        report = _process_zip(path)
        summary[report["status"]] += 1
        summary["files"].append(report)
    if summary["failed"]:
        return {**summary, "success": False, "status": "failed", "error": "archive_failures"}
    return {**summary, "success": True, "status": "completed"}


if __name__ == "__main__":
    # For testing, we can pass a filename if needed
    import sys
    if len(sys.argv) > 1:
        process_latest_result(sys.argv[1])
    else:
        process_latest_result()
