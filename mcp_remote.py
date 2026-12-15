"""OAuth resource server for the optional HTTPS MCP endpoint."""

import os
import asyncio
from contextlib import suppress
import time
from urllib.parse import urlsplit

import httpx
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings

import mcp_control as control


def _https(name):
    value = os.environ[name]
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.fragment or url.query:
        raise ValueError(f"{name} requires an HTTPS URL")
    return value


class Introspection:
    """Verify every request with the configured OAuth authorization server."""

    def __init__(self):
        self.resource = _https("MCP_RESOURCE")
        self.issuer = _https("MCP_ISSUER")
        self.endpoint = _https("MCP_INTROSPECTION")
        self.credentials = (os.environ["MCP_CLIENT_ID"], os.environ["MCP_CLIENT_SECRET"])
        if not all(self.credentials) or urlsplit(self.resource).path != "/mcp":
            raise ValueError("Configure OAuth credentials and the /mcp resource.")

    async def verify_token(self, token: str) -> AccessToken | None:
        """Reject unknown principals, invalid credentials and stale policy."""
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False,
                                         verify=os.getenv("MCP_CA_FILE") or True) as client:
                response = await client.post(self.endpoint, auth=self.credentials,
                                             data={"token": token})
                response.raise_for_status()
                claims = response.json()
            audience = claims["aud"]
            client_id = claims["client_id"]
            if (claims["active"] is not True or claims["iss"] != self.issuer
                    or not isinstance(client_id, str) or not client_id
                    or client_id.startswith("lan:")
                    or not isinstance(claims["exp"], int) or claims["exp"] <= time.time()
                    or claims.get("nbf", 0) > time.time()
                    or self.resource not in (audience if isinstance(audience, list) else [audience])):
                return None
            with control.store() as db:
                granted = control.permissions(db, client_id)
                if "read" not in granted:
                    return None
            scopes = granted.intersection(claims["scope"].split())
            return AccessToken(token=token, client_id=client_id, scopes=sorted(scopes),
                               resource=self.resource, expires_at=claims["exp"],
                               subject=claims.get("sub"))
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
            return None


def options():
    """Configure stateless Streamable HTTP behind TLS, bound only to loopback."""
    verifier = Introspection()
    host = urlsplit(verifier.resource).netloc
    with control.store() as db:
        port = control.settings(db).get("port", 5002)
    return dict(
        host="127.0.0.1", port=port, stateless_http=True, json_response=True,
        token_verifier=verifier, max_request_body_size=512 * 1024,
        auth=AuthSettings(issuer_url=verifier.issuer, resource_server_url=verifier.resource,
                          required_scopes=["read"], validate_token_resource=True),
        transport_security=TransportSecuritySettings(
            allowed_hosts=[host], allowed_origins=["https://" + host]),
    )


def monitored(app, port, host, read_only=False):
    """Report listener lifespan independently of tool traffic."""
    def stamp(value):
        with control.store() as db:
            control.configure(db, heartbeat=value, active_port=port, active_host=host,
                              lan_read_only=read_only)
            control.expire(db)

    async def pulse():
        while True:
            stamp(int(time.time()))
            await asyncio.sleep(10)

    async def serve(scope, receive, send):
        if scope["type"] != "lifespan":
            return await app(scope, receive, send)
        task = asyncio.create_task(pulse())
        async def notify(message):
            if message["type"] == "lifespan.shutdown.complete":
                task.cancel()
                stamp(0)
            await send(message)

        try:
            await app(scope, receive, notify)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            stamp(0)
    return serve
