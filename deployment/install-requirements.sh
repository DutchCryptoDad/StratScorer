#!/usr/bin/env bash
# Install either pinned dependency set into its explicit virtual environment.
set -euo pipefail
umask 022
python=$1
requirements=$2
args=(--require-hashes --only-binary=:all: -r "$requirements")
if uv_bin=$(type -P uv); then
    echo "[INFO] Installing ${requirements##*/} with uv pip"
    exec "$uv_bin" pip install --no-config --no-cache --link-mode copy \
        --python "$python" "${args[@]}"
fi
echo "[INFO] Installing ${requirements##*/} with pip (uv absent from installer PATH)"
exec "$python" -m pip install --disable-pip-version-check --no-cache-dir "${args[@]}"
