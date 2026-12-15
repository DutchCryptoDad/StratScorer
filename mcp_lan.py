"""IPv4 HTTP transports for anonymous reads or authenticated LAN access."""

from contextvars import ContextVar
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import os
import signal
from threading import Thread
import time

from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings

import mcp_control as control


PRIVATE_NETWORKS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
peer_ip = ContextVar("peer_ip", default="unknown")


def addresses():
    """Require a private interface and a matching explicit RFC 1918 network."""
    host = IPv4Address(os.environ["MCP_LAN_IP"])
    network = IPv4Network(os.environ["MCP_LAN_CIDR"])
    if (not any(network.subnet_of(IPv4Network(block)) for block in PRIVATE_NETWORKS)
            or host not in network or host in (network.network_address, network.broadcast_address)):
        raise ValueError("Configure a private host inside MCP_LAN_CIDR.")
    return str(host), network


class LanTokens:
    """Look up hashed bearer tokens and recheck client grants on every call."""

    async def verify_token(self, token: str) -> AccessToken | None:
        """Authenticate one LAN client without making external requests."""
        if not token.startswith("ss26_") or len(token) != 48:
            return None
        with control.store() as db:
            row = db.execute("SELECT client FROM lan_tokens WHERE digest=?",
                             (sha256(token.encode()).hexdigest(),)).fetchone()
            if not row:
                return None
            client = row["client"]
            scopes = control.permissions(db, client)
        if "read" not in scopes:
            return None
        return AccessToken(token=token, client_id=client, scopes=sorted(scopes), subject=client)


def _watch_parent(parent):
    """Stop the private adapter if its owning web process disappears abruptly."""
    while os.getppid() == parent:
        time.sleep(1)
    os.kill(os.getpid(), signal.SIGTERM)


def options(read_only=False):
    """Use a specific private bind address in both modes."""
    shared = read_only and os.getenv("MCP_WEB_SOCKET")
    if shared:
        host = "127.0.0.1"
        if os.getenv("MCP_PARENT_PID"):
            Thread(target=_watch_parent, args=(int(os.environ["MCP_PARENT_PID"]),), daemon=True).start()
    elif read_only:
        ip = IPv4Address(os.environ["MCP_LAN_IP"])
        if not any(ip in IPv4Network(block) for block in PRIVATE_NETWORKS):
            raise ValueError("Configure a private MCP_LAN_IP.")
        host = str(ip)
    else:
        host, _ = addresses()
    with control.store() as db:
        port = control.settings(db).get("port", 5002)
    if shared:
        port = int(os.environ["STRATSCORER_API_PORT"])
    authority = f"{host}:{port}"
    return dict(
        host=host, port=port, stateless_http=True, json_response=True,
        token_verifier=None if read_only else LanTokens(),
        max_request_body_size=512 * 1024,
        auth=None if read_only else AuthSettings(
            issuer_url="http://" + authority, resource_server_url=None,
            required_scopes=["read"]),
        transport_security=TransportSecuritySettings(
            allowed_hosts=[authority], allowed_origins=["http://" + authority]),
    )


def restrict(app, read_only=False):
    """Expose only /mcp and enforce the appropriate access policy."""
    network = None if read_only else addresses()[1]

    async def serve(scope, receive, send):
        if scope["type"] == "lifespan":
            return await app(scope, receive, send)
        peer = scope.get("client")
        if read_only:
            with control.store() as db:
                allowed = control.settings(db).get("enabled", False)
        else:
            try:
                allowed = peer and IPv4Address(peer[0]) in network
            except ValueError:
                allowed = False
        if allowed and scope["path"] == "/mcp":
            address = peer[0] if peer else "unknown"
            if read_only and os.getenv("MCP_WEB_SOCKET"):
                address = dict(scope["headers"]).get(b"x-mcp-peer", b"unknown").decode("ascii")
            marker = peer_ip.set(address)
            try:
                return await app(scope, receive, send)
            finally:
                peer_ip.reset(marker)
        await send({"type": "http.response.start", "status": 403, "headers": []})
        await send({"type": "http.response.body", "body": b"Forbidden"})
    return serve
