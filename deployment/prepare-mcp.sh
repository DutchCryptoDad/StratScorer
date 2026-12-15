#!/usr/bin/env bash
# Can run from a verified candidate before changing an older checkout.
set -euo pipefail
root=${1:-/opt/ss26}
source_dir=$(cd "$(dirname "$0")/.." && pwd -P)
cd "$root"
umask 022
.venv/bin/python -m venv .venv-mcp
bash "$source_dir/deployment/install-requirements.sh" "$root/.venv-mcp/bin/python" "$source_dir/requirements-mcp.txt"
for env in .venv .venv-mcp; do
    runuser -u stratscorer -- "$root/$env/bin/python" -m pip --no-cache-dir check
done
runuser -u stratscorer -- "$root/.venv/bin/python" -B -c 'import flask, redis, rq'
runuser -u stratscorer -- "$root/.venv-mcp/bin/python" -B -c 'import mcp.server.fastmcp, uvicorn'
