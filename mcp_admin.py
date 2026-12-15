"""Loopback-only MCP console actions. Never accept operator credentials through MCP."""

from contextlib import closing
import hmac
import json
import re
import time
import os
from pathlib import Path

from flask import Blueprint, request, current_app

import CONFIG
import database
import mcp_control as control

admin = Blueprint("mcp_admin", __name__, url_prefix="/api/admin/mcp")


@admin.before_request
def operator():
    """Require a separately provisioned operator secret and a local connection."""
    secret = os.getenv("STRATSCORER_OPERATOR_TOKEN", "")
    supplied = request.headers.get("Authorization", "")
    if (request.remote_addr != "127.0.0.1" or len(secret) < 32
            or not hmac.compare_digest(supplied.encode(), ("Bearer " + secret).encode())):
        return {"error": "Local operator authorization required"}, 403
    if not os.getenv("STRATSCORER_DB_DIR"):
        return {"error": "Set STRATSCORER_DB_DIR for both Flask and MCP"}, 503


@admin.after_request
def private(response):
    """Prevent caching private proposals."""
    response.headers["Cache-Control"] = "no-store"
    return response


def _dispatch(action, args, uid):
    if action == "create_campaign":
        campaign_id = database.create_campaign(args["name"], args["description"])
        if not campaign_id:
            raise ValueError("Duplicate campaign")
        return {"campaign_id": campaign_id}
    if action == "add_result_note":
        with closing(database.get_db_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT personal_note FROM backtests WHERE id=?",
                             (args["result_id"],)).fetchone()
            text = "\n\n".join(filter(None, (row[0], args["note"])))
            if len(text) > 10000:
                raise ValueError("Note too long")
            db.execute("UPDATE backtests SET personal_note=? WHERE id=?", (text, args["result_id"]))
        return {"result_id": args["result_id"], "saved": True}
    if action == "upload_strategy":
        # Deliberately quarantine code outside Freqtrade's import path.
        folder = Path(CONFIG.db_dir) / "mcp" / "uploads" / uid
        folder.mkdir(parents=True, mode=0o700)
        with (folder / args["filename"]).open("x", encoding="utf-8") as file:
            file.write(args["source"])
        return {"filename": args["filename"], "upload_id": uid, "status": "quarantined"}
    result = current_app.extensions["mcp_dispatch"][action](args)
    response = current_app.make_response(result)
    data = response.get_json()
    if response.status_code != 200 or not data.get("success"):
        raise ValueError("Operation rejected")
    return {k: data[k] for k in ("job_id", "batch_id", "status", "cancellation_pending") if k in data}


@admin.post("/proposals/<uid>")
def decide(uid):
    """Approve or reject one immutable proposal."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get("approve")) is not bool:
        return {"error": "Explicit decision required"}, 400
    return control.decide(uid, data["approve"], _dispatch)


@admin.get("")
def overview():
    """Return policy, recent activity and proposals for local review."""
    with control.store() as db:
        control.expire(db)
        policy = control.settings(db)
        events = [dict(row) for row in db.execute("SELECT * FROM audit ORDER BY rowid DESC LIMIT 100")]
        clients = [{"id": row["id"], "scopes": json.loads(row["grants"]),
                    "last": row["last"], "calls": row["calls"]} for row in db.execute("""
            SELECT c.*, max(a.at) AS last, count(a.at) AS calls FROM clients c
            LEFT JOIN audit a ON c.id=a.client AND a.outcome IN ('ok','error')
            GROUP BY c.id ORDER BY c.id""")]
        proposals = [dict(row) for row in db.execute("""
            SELECT id,client,subject,action,payload,expires,state,receipt FROM proposals
            WHERE state='pending' OR state='executing' OR rowid IN
            (SELECT rowid FROM proposals ORDER BY rowid DESC LIMIT 30)
            ORDER BY state='pending' DESC, rowid DESC""")]
    host = policy.get("active_host")
    lan_url = f"http://{host}:{policy['active_port']}/mcp" if host and host != "127.0.0.1" else None
    shared = os.getenv("MCP_WEB") == "1"
    if shared:
        address = os.getenv("MCP_LAN_IP")
        lan_url = f"http://{address}:{request.environ['SERVER_PORT']}/mcp" if address else None
    return {"shared_web": shared, "lan_url": lan_url, "lan_read_only": shared or policy.get("lan_read_only", False),
            "enabled": policy.get("enabled", False), "port": policy.get("port", 5002),
            "source": policy.get("source", False), "writes": policy.get("writes", False),
            "running": time.time() - policy.get("heartbeat", 0) < 30,
            "heartbeat": policy.get("heartbeat"), "active_port": policy.get("active_port"),
            "clients": clients, "events": events, "proposals": proposals}


@admin.put("/policy")
def policy():
    """Change the remote kill switch, startup port and global permissions."""
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or set(body) != {"enabled", "port", "writes", "source"}
            or any(type(body[key]) is not bool for key in ("enabled", "writes", "source"))
            or type(body["port"]) is not int or not 1024 <= body["port"] <= 65535
            or str(body["port"]) == request.environ.get("SERVER_PORT")):
        return {"error": "Invalid policy"}, 400
    with control.store() as db:
        control.configure(db, **body)
        control.record(db, "operator", "policy", "remote", "updated")
    return {"saved": True}


@admin.put("/clients")
def client_grants():
    """Replace the allowed scopes for an exact OAuth client ID."""
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or set(body) != {"id", "scopes"}
            or not isinstance(body["id"], str)
            or not re.fullmatch(r"[a-zA-Z0-9._:/@-]{1,200}", body["id"])
            or not isinstance(body["scopes"], list)
            or any(not isinstance(s, str) or s not in control.SCOPES for s in body["scopes"])
            or (body["scopes"] and "read" not in body["scopes"])):
        return {"error": "Invalid client or permissions"}, 400
    with control.store() as db:
        control.grant(db, body["id"], body["scopes"])
        control.record(db, "operator", "grants", body["id"], "updated" if body["scopes"] else "revoked")
    return {"saved": True}


@admin.post("/lan-token")
def lan_token():
    """Display a new bearer credential once to the authenticated local operator."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"id"}:
        return {"error": "Supply a LAN client ID"}, 400
    with control.store() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            token = control.issue_lan_token(db, data["id"])
        except ValueError as exc:
            return {"error": str(exc)}, 400
    return {"token": token}
