"""Private MCP policy and audit store shared by the adapter and local console."""

from contextlib import contextmanager, closing
from hashlib import sha256
import json
import re
import secrets
import os
from pathlib import Path
import sqlite3
import time

SCOPES = {"read", "source", "run", "campaign", "abort", "note", "upload"}


@contextmanager
def store():
    """Open the dedicated control database, independent of backtest migrations."""
    root = Path(os.environ["STRATSCORER_DB_DIR"]) / "mcp"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "control.sqlite", timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS proposals (
                id TEXT PRIMARY KEY, client TEXT, subject TEXT, request_id TEXT,
                action TEXT, digest TEXT, payload TEXT, expires INTEGER, state TEXT,
                receipt TEXT, UNIQUE(client,subject,request_id)
            );
            CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, grants TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lan_tokens (
                client TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS audit (
                at INTEGER, client TEXT, tool TEXT, target TEXT, outcome TEXT
            );
        """)
        with db:
            yield db


def settings(db):
    """Return policy with remote access and sensitive features disabled initially."""
    return {row["key"]: json.loads(row["value"]) for row in db.execute("SELECT * FROM settings")}


def configure(db, **values):
    """Persist validated server preferences."""
    db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)",
                   [(key, json.dumps(value)) for key, value in values.items()])


def grant(db, client, scopes):
    """Replace a client grant. An empty set revokes access immediately."""
    if not set(scopes) <= SCOPES:
        raise ValueError("Invalid permissions")
    if not scopes:
        db.execute("DELETE FROM lan_tokens WHERE client=?", (client,))
    db.execute("INSERT OR REPLACE INTO clients VALUES (?,?)", (client, json.dumps(sorted(scopes))))


def issue_lan_token(db, client):
    """Issue or rotate a token, creating new LAN clients with read permission only."""
    if not isinstance(client, str) or not re.fullmatch(r"lan:[a-zA-Z0-9._-]{1,64}", client):
        raise ValueError("Use a client ID such as lan:codex.")
    token = "ss26_" + secrets.token_urlsafe(32)
    row = db.execute("SELECT grants FROM clients WHERE id=?", (client,)).fetchone()
    if not row or not json.loads(row[0]):
        grant(db, client, ["read"])
    db.execute("INSERT OR REPLACE INTO lan_tokens VALUES (?,?)",
               (client, sha256(token.encode()).hexdigest()))
    record(db, "operator", "token", client, "issued")
    return token


def permissions(db, client):
    """Intersect the operator's client grant with global policy."""
    config = settings(db)
    if not config.get("enabled"):
        return set()
    row = db.execute("SELECT grants FROM clients WHERE id=?", (client,)).fetchone()
    allowed = {"read"}
    if config.get("source"):
        allowed.add("source")
    if config.get("writes"):
        allowed.update(SCOPES - {"read", "source"})
    return allowed.intersection(json.loads(row[0])) if row else set()


def record(db, client, tool, target, outcome):
    """Retain the most recent 2000 metadata-only events."""
    db.execute("INSERT INTO audit VALUES (?,?,?,?,?)",
               (int(time.time()), client, tool, str(target), outcome))
    db.execute("DELETE FROM audit WHERE rowid <= (SELECT max(rowid)-2000 FROM audit)")


ACTIONS = {"start_backtest": "run", "start_batch": "run", "abort_backtest": "abort",
           "create_campaign": "campaign", "add_result_note": "note", "upload_strategy": "upload"}


def expire(db):
    """Expire outstanding proposals and discard their content."""
    db.execute("""UPDATE proposals SET state='expired', payload=NULL
                  WHERE state='pending' AND expires<=?""", (int(time.time()),))


def propose(client, subject, action, request_id, arguments):
    """Create a durable one-shot proposal or return the original receipt."""
    import hashlib
    import uuid

    body = json.dumps(arguments, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256(body.encode()).hexdigest()
    with store() as db:
        db.execute("BEGIN IMMEDIATE")
        expire(db)
        if ACTIONS[action] not in permissions(db, client):
            raise ValueError("Permission denied.")
        key = (client, subject, request_id)
        row = db.execute("SELECT * FROM proposals WHERE client=? AND subject=? AND request_id=?",
                         key).fetchone()
        if row:
            if row["digest"] != digest or row["action"] != action:
                raise ValueError("Request ID already in use for different parameters.")
            return {"proposal_id": row["id"], "state": row["state"],
                    "receipt": json.loads(row["receipt"] or "{}")}
        if db.execute("SELECT count(*) FROM proposals WHERE state='pending' AND client=?",
                      (client,)).fetchone()[0] >= 30:
            raise ValueError("Too many pending requests.")
        uid = uuid.uuid4().hex
        db.execute("""INSERT INTO proposals
                      (id,client,subject,request_id,action,digest,payload,expires,state)
                      VALUES (?,?,?,?,?,?,?,?,'pending')""",
                   (uid, *key, action, digest, body, int(time.time()) + 900))
        return {"proposal_id": uid, "state": "pending", "receipt": {}}


def decide(uid, approve, dispatch):
    """Claim the exact saved action before dispatch. Never replay an uncertain outcome."""
    with store() as db:
        db.execute("BEGIN IMMEDIATE")
        expire(db)
        row = db.execute("SELECT * FROM proposals WHERE id=?", (uid,)).fetchone()
        if not row or row["state"] != "pending":
            return {"error": "Proposal unavailable or already handled"}, 409
        scope = ACTIONS[row["action"]]
        if approve and not {"read", scope} <= permissions(db, row["client"]):
            return {"error": "Permission revoked"}, 403
        state = "executing" if approve else "rejected"
        db.execute("UPDATE proposals SET state=?, payload=NULL WHERE id=?", (state, uid))
        record(db, row["client"], row["action"], uid, state)
    if not approve:
        return {"state": state}, 200
    try:
        receipt = dispatch(row["action"], json.loads(row["payload"]), uid)
        state = "completed"
    except Exception:
        receipt = {}
        state = "failed"
    with store() as db:
        db.execute("UPDATE proposals SET state=?, receipt=? WHERE id=?",
                   (state, json.dumps(receipt), uid))
        record(db, row["client"], row["action"], uid, state)
    return {"state": state, "receipt": receipt}, 200 if state == "completed" else 409
