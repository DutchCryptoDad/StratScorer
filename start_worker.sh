#!/bin/bash
# RQ Worker startup script for StratScorer2026
# This script starts the Redis Queue worker that processes backtest jobs

set -e

INSTALL_DIR="$(cd -- "$(dirname -- "$0")" && pwd -P)"
cd "$INSTALL_DIR"
source deployment/runtime.sh
load_runtime manual

# Activate virtual environment
source .venv/bin/activate

# Verify the configured SQLite schema before accepting queued jobs.
python -m migrations.run_migrations --check

# Start RQ worker
# - Listens to the 'backtests' queue
# - Shares Redis settings with the installed services
# - Verbose logging for debugging
# - Suppress RQ/Click warnings
# - Worker timeout: 3600s (1 hour) to handle long backtests
# - Job timeout: 3600s (1 hour) per job
echo "Starting RQ worker for backtest queue..."
PYTHONWARNINGS="ignore::UserWarning" exec rq worker backtests \
  --url "redis://${REDIS_HOST}:${REDIS_PORT}/${REDIS_DB}" \
  --verbose \
  --worker-ttl 3600 \
  --job-monitoring-interval 30
