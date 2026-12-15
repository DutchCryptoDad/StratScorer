#!/bin/bash
# Remove production service units from systemd.
set -euo pipefail

if (( EUID != 0 )); then
    echo "Run with sudo to remove the StratScorer systemd units." >&2
    exit 1
fi

unit_dir=/etc/systemd/system
units=(
    stratscorer-backup.timer stratscorer-reconciler.timer
    stratscorer-web.service stratscorer-worker.service stratscorer-redis.service
    stratscorer-backup.service stratscorer-reconciler.service
)
for unit in "${units[@]}"; do
    if [[ -f "$unit_dir/$unit" ]]; then
        systemctl stop "$unit"
        case "$unit" in
            stratscorer-backup.service|stratscorer-reconciler.service) ;;
            *) systemctl disable "$unit" ;;
        esac
        rm -- "$unit_dir/$unit"
    fi
done
systemctl daemon-reload
echo "StratScorer service units removed. Checkout and runtime files are preserved in /opt/ss26."
