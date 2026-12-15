"""
RQ (Redis Queue) tasks for background backtest execution.

This module contains the async tasks that are executed by RQ workers.
"""

import json
import subprocess
import os
import re
import selectors
import time
from pathlib import Path
from datetime import datetime
from rq import get_current_job
from rq import Queue
from rq.timeouts import JobTimeoutException
from redis import Redis

import CONFIG
import database
import job_logs
import results_manager
import main
import web_settings
from backtest_processes import record_process, terminate_process_group
from backtest_resources import (
    BacktestResourceMonitor,
    classify_process_failure,
    monitor_settings,
)


class BacktestCutOff(RuntimeError):
    """Raised when continuing a backtest would endanger service availability."""

    def __init__(self, message, reason_code, telemetry):
        super().__init__(message)
        self.reason_code = reason_code
        self.telemetry = telemetry


class BacktestAborted(RuntimeError):
    """Raised when the user requests cancellation."""


def _stream_backtest(process, should_abort, write_line):
    """Drain process output while polling cancellation even during quiet runs."""
    pending = b""
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            if should_abort():
                raise BacktestAborted("Aborted by user")
            if not selector.select(timeout=1):
                continue
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                if pending:
                    write_line(pending.decode(errors="replace").strip())
                break
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                write_line(line.decode(errors="replace").strip())

    while True:
        if should_abort():
            raise BacktestAborted("Aborted by user")
        try:
            return process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            continue


def _job_results_dir(job_id):
    """Create a writable, isolated Freqtrade result directory for one RQ job."""
    safe_job_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(job_id))
    results_dir = Path(CONFIG.freqtrade_results_dir).absolute() / "stratscorer" / safe_job_id
    results_dir.mkdir(mode=0o770, parents=True, exist_ok=True)
    if not os.access(results_dir, os.W_OK | os.X_OK):
        raise PermissionError(
            f"Backtest result directory is not writable: {results_dir}"
        )
    return results_dir


def _snapshot_result_zips(results_dir=None):
    results_dir = Path(results_dir or CONFIG.freqtrade_results_dir)
    if not results_dir.exists():
        return {}

    return {
        zip_path.name: zip_path.stat().st_mtime
        for zip_path in results_dir.glob("backtest-result-*.zip")
    }


def _find_new_result_zip(before_snapshot, started_at, results_dir=None):
    results_dir = Path(results_dir or CONFIG.freqtrade_results_dir)
    if not results_dir.exists():
        return None

    candidates = []
    for zip_path in results_dir.glob("backtest-result-*.zip"):
        try:
            mtime = zip_path.stat().st_mtime
        except OSError:
            continue

        previous_mtime = before_snapshot.get(zip_path.name)
        if previous_mtime is None or mtime > previous_mtime or mtime >= started_at - 2:
            candidates.append((mtime, zip_path.name))

    if not candidates:
        return None

    return max(candidates)[1]


def run_backtest_task(
    strategy_name,
    timeframe=None,
    timeframes=None,
    strategy_metadata=None,
    experiment_family=None,
    evaluation_role="research",
    trial_id=None,
    replace_result_ids=None,
    replace_job_ids=None,
    batch_item_id=None,
    completed_result_ids=None,
):
    """
    RQ task to run a backtest in the background.

    Args:
        strategy_name: Name or filename of the strategy
        timeframe: Optional specific timeframe to test (deprecated, use timeframes)
        timeframes: Optional list of timeframes to test

    Returns:
        dict: Result information including success status and result_id
    """
    job = get_current_job()
    job_id = job.id if job else "unknown"

    # Create logs directory if it doesn't exist
    logs_dir = Path(CONFIG.logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    
    # Create log file for this job
    log_file_path = logs_dir / f"{job_id}.log"
    
    # Open log file for appending so batch jobs can reuse the same RQ job log.
    log_file = open(log_file_path, 'a', buffering=1)  # Line buffered
    
    def log_message(message):
        """Log to both file and stdout"""
        print(message)
        log_file.write(message + '\n')
        log_file.flush()

    # Redis connection for control signals and live logs
    redis_conn = Redis(host=CONFIG.redis_host, port=CONFIG.redis_port, db=CONFIG.redis_db)

    tail = job_logs.LogTail(redis_conn, job_id)

    def should_abort():
        """Check if an abort was requested via RQ cancel or redis flag."""
        if batch_item_id is not None:
            item = database.get_batch_item(batch_item_id)
            if item and database.get_batch(item["batch_id"])["canceled_at"]:
                return True
        return redis_conn.exists(f"job_abort:{job_id}") == 1
    
    log_message(f"[Job {job_id}] Starting backtest for {strategy_name}")
    log_message(f"[Job {job_id}] Log file: {log_file_path}")
    result_ids = list(completed_result_ids or [])
    current_timeframe = None
    timeframe_started = None
    planned_timeframes = []
    completed_timeframes = set()
    task_started = time.monotonic()
    replacement_committed = False
    terminal_reason_code = None
    resource_telemetry = None

    try:
        if should_abort():
            raise BacktestAborted("Aborted by user")
        # Update job status to started with log file path
        database.update_job_status(job_id, 'started')
        
        # Update job with log file path
        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE backtest_jobs
            SET log_file_path = ?
            WHERE id = ?
        """, (str(log_file_path), job_id))
        conn.commit()
        conn.close()

        # Resolve again at execution time. The queued manifest is useful for
        # admission/audit, but the worker identity is closer to what Freqtrade
        # actually loads and the archived result artifacts remain authoritative.
        queued_metadata = strategy_metadata or {}
        settings = queued_metadata.get("backtest_settings") or web_settings.current(CONFIG)
        web_settings.validate(settings)
        analysis = main.analyze_strategy(strategy_name)

        if not analysis:
            raise Exception(f"Could not analyze strategy: {strategy_name}")

        analysis = dict(analysis, backtest_settings=settings)
        strategy_name = analysis.get("strategy_name")
        if not strategy_name:
            raise Exception("Could not determine strategy name")

        log_message(f"[Job {job_id}] Strategy: {strategy_name}")
        experiment_family = f"source:{analysis['strategy_source_hash']}"
        database.update_job_strategy_metadata(
            job_id,
            analysis,
            experiment_family=experiment_family,
            evaluation_role="research",
            trial_id=None,
            batch_item_id=batch_item_id,
        )
        if queued_metadata.get("strategy_source_hash") not in (
            None, analysis["strategy_source_hash"]
        ):
            log_message(
                f"[Job {job_id}] NOTICE: strategy source changed after queueing; "
                "execution-time source will be archived"
            )
        log_message(
            f"[Job {job_id}] Source SHA-256: {analysis['strategy_source_hash']}"
        )

        # Select config based on can_short
        if analysis["can_short"]:
            config_path = analysis.get("config_file") or CONFIG.futures_cfg
            log_message(f"[Job {job_id}] Using Futures config")
        else:
            config_path = analysis.get("config_file") or CONFIG.spot_cfg
            log_message(f"[Job {job_id}] Using Spot config")

        # Warn about trailing stop
        if analysis["trailing_stop"]:
            log_message(f"[Job {job_id}] WARNING: trailing_stop detected")

        # Determine timeframes to run
        if analysis["has_informative"]:
            timeframes_to_run = [None]
            log_message(
                f"[Job {job_id}] Informative strategy: using resolved timeframe "
                f"{analysis['timeframe']} instead of the requested set {timeframes or timeframe or 'All'}"
            )
        elif timeframes and len(timeframes) > 0:
            # Specific list of timeframes requested
            timeframes_to_run = timeframes
        elif timeframe:
            # Legacy single timeframe
            timeframes_to_run = [timeframe]
        else:
            # Run all configured timeframes
            timeframes_to_run = settings['bt_tf']

        log_message(f"[Job {job_id}] Timeframes: {timeframes_to_run}")
        log_message(f"[Job {job_id}] Timerange: {settings['bt_tr']}")

        # Verify freqtrade venv python exists
        ft_bin_dir = Path(CONFIG.ft_dir).absolute() / ".venv" / "bin"
        ft_python = ft_bin_dir / "python"
        if not ft_python.exists():
            raise Exception(f"Freqtrade python not found at {ft_python}")

        job_results_dir = _job_results_dir(job_id)
        log_message(f"[Job {job_id}] Isolated result directory: {job_results_dir}")

        for result_id in result_ids:
            row = database.get_backtest(result_id)
            if row:
                completed_timeframes.add(row["timeframe"])

        planned_timeframes = [value or analysis["timeframe"] for value in timeframes_to_run]
        progress = {
            "planned_timeframes": planned_timeframes,
            "completed_timeframes": sorted(completed_timeframes),
            "durations_seconds": {},
        }
        for tf in timeframes_to_run:
            current_timeframe = tf or analysis["timeframe"]
            if current_timeframe in completed_timeframes:
                continue
            if should_abort():
                raise BacktestAborted("Aborted by user")
            timeframe_started = datetime.now().isoformat()
            timeframe_clock = time.monotonic()
            if job:
                progress.update({
                    "timeframe": current_timeframe,
                    "timeframe_started": timeframe_started,
                    "started_epoch": time.time(),
                })
                job.meta["backtest_progress"] = progress
                job.save_meta()
            log_message(f"\n[Job {job_id}] {'='*50}")
            if tf:
                log_message(f"[Job {job_id}] Running backtest: {strategy_name} on {tf}")
            else:
                log_message(f"[Job {job_id}] Running backtest: {strategy_name} (default TF)")
            log_message(f"[Job {job_id}] {'='*50}")

            cmd = [
                str(ft_python),
                str(ft_bin_dir / "freqtrade"),
                "backtesting",
                "-c", str(Path(config_path).absolute()),
                "--userdir", str(Path(CONFIG.user_data_dir).absolute()),
                "--datadir", str(Path(CONFIG.data_dir).absolute() / CONFIG.crypto_exch),
                "--timerange", settings['bt_tr'],
                "--strategy-path", str(Path(CONFIG.strategies_dir).absolute()),
                "--strategy", strategy_name,
                "--backtest-directory", str(job_results_dir),
            ]

            if tf:
                cmd.extend(["--timeframe", tf])

            # Use intra-candle simulation if enabled and timeframe is higher than detail timeframe
            if settings['use_timeframe_detail'] and tf and str(tf).lower() != str(settings['timeframe_detail']).lower():
                cmd.extend(["--timeframe-detail", settings['timeframe_detail']])
                log_message(f"[Job {job_id}] Using timeframe-detail: {settings['timeframe_detail']}")

            # Create copy-pasteable command string
            cmd_str = ' '.join(cmd)
            log_message(f"[Job {job_id}] Executing: {cmd_str}")

            process = monitor = process_record = None
            configuration_error = None
            missing_candles = False
            try:
                before_result_zips = _snapshot_result_zips(job_results_dir)
                backtest_started_at = datetime.now().timestamp()

                # Use Popen to stream output
                process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    cwd=job_results_dir,
                )
                if job:
                    process_record = record_process(
                        logs_dir, job_id, process.pid, strategy_name,
                        current_timeframe, job_results_dir,
                    )
                    job.meta["process_record"] = process_record.name if process_record else None
                    job.save_meta()
                monitor = BacktestResourceMonitor(process, **monitor_settings(CONFIG))
                monitor.start()

                def write_line(line):
                    nonlocal configuration_error, missing_candles
                    if line:
                        _, _, message = line.partition(" - freqtrade - ERROR - ")
                        if message.startswith("Configuration error:"):
                            configuration_error = message
                        elif message.startswith("No data found."):
                            missing_candles = True
                        log_message(f"[Job {job_id}] {line}")
                        tail.append(line)

                try:
                    return_code = _stream_backtest(process, should_abort, write_line)
                finally:
                    telemetry = monitor.stop()
                    resource_telemetry = telemetry.as_dict()
                
                if return_code != 0:
                    status, reason_code, safe_message = classify_process_failure(
                        return_code, telemetry
                    )
                    if status == "cut_off":
                        raise BacktestCutOff(safe_message, reason_code, resource_telemetry)
                    if missing_candles:
                        market = "futures" if analysis["can_short"] else "spot"
                        raise RuntimeError(
                            f"No {market} candle data available for {strategy_name} on "
                            f"{current_timeframe} in {settings['bt_tr']}. Download candles for "
                            "the configured pairs and timeframe, then retry."
                        )
                    if not configuration_error:
                        raise subprocess.CalledProcessError(return_code, cmd)
                if configuration_error:
                    raise RuntimeError(configuration_error)

                # Process the result produced by this subprocess. Falling back to
                # .last_result.json is only for unusual cases where the zip cannot
                # be detected from the result directory snapshot.
                result_zip = _find_new_result_zip(
                    before_result_zips, backtest_started_at, job_results_dir
                )
                if result_zip:
                    log_message(f"[Job {job_id}] Processing result file: {result_zip}")
                else:
                    log_message(f"[Job {job_id}] WARNING: Could not identify new result zip; falling back to .last_result.json")

                processed_ids = results_manager.process_latest_result(
                    result_zip,
                    job_id=job_id,
                    provenance={
                        "strategy_metadata": analysis,
                    },
                    reuse_existing=not bool(replace_result_ids),
                    results_dir=job_results_dir,
                )
                matching_ids = []
                for processed_id in processed_ids:
                    row = database.get_backtest(processed_id)
                    if not row or row["strategy_name"] != strategy_name:
                        continue
                    if row["timeframe"] != current_timeframe:
                        continue
                    matching_ids.append(processed_id)

                if not matching_ids:
                    raise Exception(
                        f"No matching result was stored for {strategy_name}"
                        f" on {current_timeframe}. Processed ids: {processed_ids or 'none'}"
                    )

                result_ids.extend(matching_ids)
                completed_timeframes.add(current_timeframe)
                if job:
                    progress["completed_timeframes"] = sorted(completed_timeframes)
                    progress["durations_seconds"][current_timeframe] = time.monotonic() - timeframe_clock
                    progress.update({"timeframe": None, "timeframe_started": None, "started_epoch": None})
                    job.save_meta()
                if batch_item_id is not None:
                    database.save_batch_item_results(batch_item_id, result_ids)
                log_message(f"[Job {job_id}] Backtest completed successfully")

            except BacktestCutOff:
                raise
            except subprocess.CalledProcessError as e:
                error_msg = f"Backtest failed for {strategy_name} on {current_timeframe}: Command '{cmd_str}' returned non-zero exit status {e.returncode}"
                log_message(f"[Job {job_id}] ERROR: {error_msg}")
                if hasattr(e, 'stderr') and e.stderr:
                    log_message(f"[Job {job_id}] STDERR: {e.stderr}")
                    tail.append(f"ERROR: {e.stderr}")
                raise Exception(error_msg)
            finally:
                if process is not None:
                    terminated = terminate_process_group(process.pid)
                    process.stdout.close()
                    if terminated:
                        process.wait(timeout=5)
                        if process_record:
                            process_record.unlink(missing_ok=True)
                    else:
                        log_message(f"[Job {job_id}] Freqtrade process group still active")

        replacement_summary = {"replaced_result_ids": [], "removed_artifacts": []}
        if replace_result_ids:
            replacement_ids = sorted({int(value) for value in replace_result_ids})
            log_message(
                f"[Job {job_id}] Replacement backtests succeeded; "
                f"atomically removing {len(replacement_ids)} older result(s)"
            )
            artifact_paths = database.replace_backtests(
                replacement_ids, job_id, result_ids
            )
            replacement_committed = True
            cleanup = results_manager.remove_unreferenced_artifacts(artifact_paths)
            for cleanup_error in cleanup["errors"]:
                log_message(f"[Job {job_id}] WARNING: artifact cleanup: {cleanup_error}")
            for old_job_id in sorted(set(replace_job_ids or [])):
                if old_job_id == job_id:
                    continue
                old_job = database.get_job(old_job_id)
                if not old_job or old_job["status"] in ("queued", "started"):
                    continue
                try:
                    redis_conn.delete(*job_logs.keys(old_job_id))
                    old_log = old_job["log_file_path"]
                    if old_log and Path(old_log).is_file():
                        Path(old_log).unlink()
                    database.delete_job(old_job_id)
                except Exception as cleanup_exc:
                    log_message(
                        f"[Job {job_id}] WARNING: old job cleanup {old_job_id}: "
                        f"{cleanup_exc}"
                    )
            replacement_summary = {
                "replaced_result_ids": replacement_ids,
                "removed_artifacts": cleanup["removed"],
            }

        # Update job status to completed with first result ID
        result_id = result_ids[0] if result_ids else None
        if not replacement_committed:
            database.update_job_status(job_id, 'completed', result_id=result_id)

        log_message(f"[Job {job_id}] All backtests completed successfully")
        
        # Close log file
        log_file.close()

        return {
            "success": True,
            "strategy_name": strategy_name,
            "result_ids": result_ids,
            "timeframes_tested": len(timeframes_to_run),
            "strategy_metadata": analysis,
            **replacement_summary,
        }

    except Exception as e:
        error_msg = str(e)
        if isinstance(e, JobTimeoutException):
            terminal_reason_code = 'rq_job_timeout'
            elapsed = int(time.monotonic() - task_started)
            error_msg = (
                f"Timed out after {elapsed}s (configured timeout: {job.timeout if job else 'unknown'}) "
                f"while running {strategy_name} on {current_timeframe or 'strategy setup'}."
            )
            if timeframe_started:
                error_msg += f" Timeframe started at {timeframe_started}."
            completed_label = ", ".join(tf for tf in planned_timeframes if tf in completed_timeframes)
            pending_label = ", ".join(tf for tf in planned_timeframes if tf not in completed_timeframes)
            if planned_timeframes:
                error_msg += f" Completed: {completed_label or 'none'}. Incomplete: {pending_label or 'none'}."
        if replace_result_ids and result_ids and not replacement_committed:
            try:
                partial_artifacts = database.delete_backtests(result_ids)
                cleanup = results_manager.remove_unreferenced_artifacts(partial_artifacts)
                log_message(
                    f"[Job {job_id}] Rolled back {len(result_ids)} partial "
                    "replacement result(s); older results remain active"
                )
                for cleanup_error in cleanup["errors"]:
                    log_message(f"[Job {job_id}] WARNING: rollback cleanup: {cleanup_error}")
            except Exception as rollback_exc:
                error_msg += f"; partial replacement rollback failed: {rollback_exc}"
        log_message(f"[Job {job_id}] FAILED: {error_msg}")
        tail.append(f"FAILED: {error_msg}")
        # Close log file
        log_file.close()

        # Update job status to aborted vs resource cutoff vs ordinary failure.
        if isinstance(e, BacktestCutOff):
            status = 'cut_off'
            terminal_reason_code = e.reason_code
            resource_telemetry = e.telemetry
        else:
            status = 'aborted' if isinstance(e, BacktestAborted) else 'failed'
        database.update_job_status(
            job_id,
            status,
            error_message=error_msg,
            terminal_reason_code=terminal_reason_code,
            resource_telemetry=resource_telemetry,
        )

        return {
            "success": False,
            "error": error_msg,
            "status": status,
            "terminal_reason_code": terminal_reason_code,
            "resource_telemetry": resource_telemetry,
            "result_ids": result_ids,
        }


def run_backtest_batch_task(
    batch_id,
    strategies,
    timeframes=None,
    mode='add',
    strategy_metadata_map=None,
    experiment_family=None,
    evaluation_role="research",
):
    """Enqueue one independent RQ job per batch item, then exit."""
    job = get_current_job()
    job_id = job.id if job else batch_id
    logs_dir = Path(CONFIG.logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file_path = logs_dir / f"{job_id}.log"
    redis_conn = Redis(host=CONFIG.redis_host, port=CONFIG.redis_port, db=CONFIG.redis_db)
    tail = job_logs.LogTail(redis_conn, job_id)

    def log_message(message):
        print(message)
        with open(log_file_path, 'a') as log_file:
            log_file.write(message + '\n')
        tail.append(message)

    log_message(f"[Batch {batch_id}] Starting batch orchestrator {job_id}")
    log_message(f"[Batch {batch_id}] Strategies: {len(strategies)}")
    log_message(f"[Batch {batch_id}] Timeframes: {timeframes or 'All'}")
    if not database.claim_batch_start(batch_id, str(log_file_path)):
        return {"success": False, "batch_id": batch_id, "enqueued_count": 0,
                "error": "Batch is no longer awaiting dispatch"}

    try:
        items = database.get_pending_batch_items(batch_id)
        queue = Queue('backtests', connection=redis_conn)
        enqueued = 0
        for item in items:
            item_job_id = f"{batch_id}-item-{item['id']}"
            if not database.set_batch_item_rq_job(item['id'], item_job_id):
                continue
            try:
                child = queue.enqueue(
                    run_backtest_batch_item_task,
                    batch_id,
                    item['id'],
                    timeframes=timeframes,
                    strategy_metadata=(json.loads(dict(item).get("strategy_metadata_json") or "{}")
                                       or (strategy_metadata_map or {}).get(item["strategy_name"])),
                    job_id=item_job_id,
                    job_timeout=getattr(CONFIG, 'batch_item_job_timeout', '24h'),
                    result_ttl=86400,
                )
            except Exception as exc:
                database.update_batch_item(item['id'], 'failed', error_message=f"Enqueue failed: {exc}")
                log_message(f"[Batch {batch_id}] Could not queue {item['strategy_name']}")
                continue
            enqueued += 1
            log_message(
                f"[Batch {batch_id}] Queued {item['strategy_name']} as {child.id}"
            )
        log_message(f"[Batch {batch_id}] Orchestrator queued {enqueued} item jobs")
        return {
            "success": True,
            "batch_id": batch_id,
            "enqueued_count": enqueued,
        }
    except Exception as exc:
        error_message = str(exc)
        database.update_batch_status(batch_id, 'failed', error_message=error_message)
        log_message(f"[Batch {batch_id}] FAILED: {error_message}")
        return {"success": False, "batch_id": batch_id, "error": error_message}


def run_backtest_batch_item_task(
    batch_id, item_id, timeframes=None, strategy_metadata=None
):
    """Run exactly one batch item inside its own RQ failure boundary."""
    item = database.get_batch_item(item_id)
    if not item or item['batch_id'] != batch_id:
        return {"success": False, "status": "failed", "error": "Batch item not found"}
    job = get_current_job()
    if not database.claim_batch_item(item_id, job.id if job else None):
        return {"success": False, "status": item['status'], "error": "Batch item is not claimable"}
    item = database.get_batch_item(item_id)

    try:
        result = run_backtest_task(
            item['strategy_name'],
            timeframes=timeframes,
            strategy_metadata=strategy_metadata,
            batch_item_id=item_id,
            completed_result_ids=[
                int(value) for value in (item['result_ids'] or '').split(',') if value
            ],
        )
        if result.get('success'):
            database.update_batch_item(
                item_id, 'completed', result_ids=result.get('result_ids') or []
            )
        else:
            database.update_batch_item(
                item_id,
                result.get('status') or 'failed',
                error_message=result.get('error') or 'Backtest failed',
                terminal_reason_code=result.get('terminal_reason_code'),
                resource_telemetry=result.get('resource_telemetry'),
            )
        return result
    except Exception as exc:
        database.update_batch_item(item_id, 'failed', error_message=str(exc))
        return {"success": False, "status": "failed", "error": str(exc)}


def process_all_unprocessed_results():
    """Expose the same summary to direct callers and the RQ operator."""
    job = get_current_job()
    summary = results_manager.process_all_results()
    if job is not None:
        job.meta["import_summary"] = summary
        job.save_meta()
        if not summary["success"]:
            # Returning a failure dictionary alone marks an RQ job as finished.
            raise RuntimeError("Result import failed. See import_summary in job metadata.")
    return summary
