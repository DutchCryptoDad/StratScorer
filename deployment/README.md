# Deployment Tools

This directory contains the current systemd production installer and operational scripts. The authoritative user and operator guides are under [`../docs/`](../docs/START_HERE.md) and are also available from the application's **Documentation** page.

## Main commands

```bash
# Fresh production installation from a reviewed checkout
sudo bash deployment/install.sh

# Update the production checkout in place (run from /opt/ss26)
sudo bash deployment/update.sh

# Production health
sudo /opt/ss26/deployment/health-check.sh

# Verified recovery backup
sudo /opt/ss26/deployment/backup.sh \
  --destination /mnt/backup-disk/stratscorer

# Verify a restore without changing production
sudo /opt/ss26/deployment/restore.sh BACKUP_PATH --dry-run
```

Production consists of `stratscorer-redis`, `stratscorer-worker`, and `stratscorer-web`. The web service is Waitress hosting Flask over HTTP on the configured port (default 5000) with debugging disabled. No nginx, certificate, or TLS component is part of this deployment.

For an existing installation that predates the deployment script move, refresh the installed backup unit once from `/opt/ss26`:

```bash
sudo install -m 0644 deployment/systemd/stratscorer-backup.service /etc/systemd/system/
sudo systemctl daemon-reload
```

Read `01 Installation`, `02 Updating`, `12 Backup and Restore`, and `13 Operations and Troubleshooting` in the application before making production changes. `uninstall.sh` is destructive and should be used only after verified off-system backups have been made.

## Shared MCP service

Install and update provision .venv-mcp separately. MCP_WEB=1 serves 20 anonymous read-only tools at /mcp on the configured web port (default 5000). The web service supervises the SDK over a private Unix socket. Use [the first upgrade procedure](../docs/02_UPDATING.md) and [MCP guide](../docs/19_MCP_SERVER.md).
