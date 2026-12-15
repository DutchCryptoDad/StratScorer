#!/bin/bash
# Keep recovery data outside the fresh checkout.
set -euo pipefail
INSTALL_DIR=/opt/ss26
cd "$INSTALL_DIR"
[[ "$EUID" == 0 && -t 0 && "$PWD" == "$(pwd -P)" && -d .git && ! -L .git ]] || exit 1
source deployment/install-mode.sh
source deployment/http-readiness.sh
exec 8<deployment
flock -n 8 || { echo "Another installation or update is running."; exit 1; }
[[ "$(installation_state "$PWD" /etc/systemd/system)" == installed ]] || exit 1
web_health_matches_installation || { echo "Resolve the web service or version mismatch first."; exit 1; }
for unit in stratscorer-worker stratscorer-redis; do systemctl is-active --quiet "$unit"; done

idle() {
    local pending
    pending=$(runuser -u stratscorer -- sqlite3 -readonly data/stratscorer.db \
        "SELECT count(*) FROM (SELECT status FROM backtest_jobs UNION ALL SELECT status FROM backtest_batch_items)
         WHERE lower(status) IN ('queued','pending','running','started','enqueue_unknown');") || return 1
    [[ "$pending" == 0 ]] || { echo "Drain the queue and finish all jobs first."; return 1; }
}

operator=$(stat -c %U .)
checkout() { runuser -u "$operator" -- git -C "$INSTALL_DIR" "$@"; }
idle
plan=
archive=
echo "Finish jobs and downloads, prevent new submissions and take a VM snapshot before proceeding."
case "$1" in
    1)
        plan=$(mktemp -d /run/stratscorer-config.XXXXXXXX)
        trap 'rm -rf -- "$plan"' EXIT
        python3 -IB deployment/reconfigure.py plan "$plan"
        if [[ ! -f "$plan/ready" ]]; then echo "Nothing changed."; exit 0; fi
        confirmation=APPLY ;;
    4)
        changes=$(checkout status --porcelain)
        [[ -z "$changes" ]] || { echo "Clean the Git checkout before archiving."; exit 1; }
        branch=$(checkout branch --show-current)
        revision=$(checkout rev-parse HEAD)
        origin=$(checkout remote get-url origin)
        [[ -n "$branch" && -n "$origin" && ! -L data && ! -L deployment ]] || exit 1
        mounts=$(findmnt -rn -o TARGET)
        if grep -E '^/opt/ss26(/|$)' <<< "$mounts" >/dev/null; then
            echo "Mounted installation paths require manual migration."; exit 1
        fi
        for unit in deployment/systemd/stratscorer-*.{service,timer}; do
            target="/etc/systemd/system/$(basename "$unit")"
            if [[ -L "$target" || -e "$target.d" ]] || ! cmp -s "$unit" "$target"; then
                echo "Review custom or missing unit $target before starting fresh."; exit 1
            fi
        done
        echo "Archive the entire checkout, database, Redis, secrets and backups under /opt."
        echo "Start the same revision with an EMPTY database and new settings. Backup scheduling will be off."
        echo "External Freqtrade, strategies, profiles and candles stay in place. Normal install ACLs apply."
        confirmation=ARCHIVE ;;
    *) exit 2 ;;
esac
read -r -p "Type $confirmation to continue or press Enter to cancel: " answer
if [[ "$answer" != "$confirmation" ]]; then echo "Cancelled."; exit 0; fi
idle
bash deployment/backup.sh
exec 9<"$INSTALL_DIR"
flock -n 9 || { echo "Backup or recovery in progress."; exit 1; }
timers=()
for unit in stratscorer-{reconciler,backup}.timer; do
    if systemctl is-active --quiet "$unit"; then timers+=("$unit"); fi
done
scheduled=false
if systemctl is-enabled --quiet stratscorer-backup.timer; then scheduled=true; fi
if [[ "$1" == 4 ]]; then
    [[ "$(checkout status --porcelain)" == "" && "$(checkout rev-parse HEAD)" == "$revision" ]] || exit 1
    archive=$(mktemp -d /opt/ss26-archive.XXXXXXXX)
    stage=$(mktemp -d /opt/ss26-stage.XXXXXXXX)
    chown "$operator" "$stage"
    runuser -u "$operator" -- git clone --quiet --no-local --no-tags --single-branch \
        --branch "$branch" "$INSTALL_DIR" "$stage"
    runuser -u "$operator" -- git -C "$stage" remote set-url origin "$origin"
    [[ "$(runuser -u "$operator" -- git -C "$stage" rev-parse HEAD)" == "$revision" ]] || exit 1
    [[ "$(runuser -u "$operator" -- git -C "$stage" status --porcelain)" == "" ]] || exit 1
    chmod 0755 "$stage"
    echo "Recovery directory: $archive/ss26"
fi

resume_timers() {
    if (( ${#timers[@]} )); then systemctl start "${timers[@]}"; fi
}

recover() {
    trap - EXIT INT TERM
    set +e
    echo "Maintenance incomplete. Attempting to restore the previous installation." >&2
    if [[ -n "$archive" && -d "$archive/ss26" ]]; then
        cd /opt || exit 1
        if [[ -e "$INSTALL_DIR" ]]; then
            systemctl stop stratscorer-{backup,reconciler}.timer stratscorer-{backup,reconciler}.service \
                stratscorer-web stratscorer-worker stratscorer-redis || exit 1
            mv -T "$INSTALL_DIR" "$archive/incomplete" || exit 1
        fi
        mv -T "$archive/ss26" "$INSTALL_DIR" || exit 1
        cd "$INSTALL_DIR" || exit 1
    elif [[ -n "$plan" ]] && compgen -G "$plan/*.started" >/dev/null; then
        systemctl stop stratscorer-web stratscorer-worker
        python3 -IB deployment/reconfigure.py restore "$plan" || {
            echo "Restore settings manually from $plan and the verified backup."; exit 1; }
    fi
    if [[ -n "$plan" ]]; then rm -rf -- "$plan"; fi
    if "$scheduled" && [[ -n "$archive" ]]; then systemctl enable stratscorer-backup.timer; fi
    systemctl start stratscorer-redis stratscorer-worker stratscorer-web
    resume_timers
    wait_for_http_health || echo "Check the recovery guide before continuing." >&2
    exit 1
}

trap recover EXIT
trap 'exit 1' INT TERM
systemctl stop stratscorer-{backup,reconciler}.timer
if systemctl is-active --quiet stratscorer-backup.service || systemctl is-active --quiet stratscorer-reconciler.service; then
    echo "Scheduled work still active. Retry later."; exit 1
fi
systemctl stop stratscorer-web
idle
systemctl stop stratscorer-worker
if [[ "$1" == 1 ]]; then
    python3 -IB deployment/reconfigure.py apply "$plan"
    systemctl start stratscorer-worker stratscorer-web
    wait_for_http_health
    systemctl is-active --quiet stratscorer-worker
    resume_timers
    rm -rf -- "$plan"
else
    systemctl stop stratscorer-redis
    systemctl disable stratscorer-backup.timer
    cd /opt
    mv -T "$INSTALL_DIR" "$archive/ss26"
    mv -T "$stage" "$INSTALL_DIR"
    cd "$INSTALL_DIR"
    (
        set +u
        source deployment/install.sh
        exec 7<deployment
        flock -n 7
        install_fresh
    )
    wait_for_http_health
    echo "Old installation retained at $archive/ss26. Reopen your shell in /opt/ss26."
fi
trap - EXIT INT TERM
echo "Maintenance completed successfully."
