"""Issue a LAN credential from a trusted StratScorer host terminal."""

import argparse
import os
from pathlib import Path

import mcp_control as control


def main():
    """Issue a single credential or revoke an existing token."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", help="Unique client name, e.g. codex-workstation")
    parser.add_argument("--revoke", action="store_true")
    parser.add_argument("--rotate", action="store_true")
    args = parser.parse_args()
    os.environ.setdefault("STRATSCORER_DB_DIR", str(Path(__file__).resolve().parent / "data"))
    name = "lan:" + args.client
    with control.store() as db:
        db.execute("BEGIN IMMEDIATE")
        exists = db.execute("SELECT 1 FROM lan_tokens WHERE client=?", (name,)).fetchone()
        if args.revoke:
            if not exists:
                parser.error("No active token for this client.")
            control.grant(db, name, [])
            control.record(db, "operator", "grants", name, "revoked")
            return
        if exists and not args.rotate:
            parser.error("Client already has a token. Use --rotate to invalidate it.")
        try:
            token = control.issue_lan_token(db, name)
        except ValueError as exc:
            parser.error(str(exc))
    print(token)


if __name__ == "__main__":
    main()
