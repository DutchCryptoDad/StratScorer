"""Integration tests with synthetic Discord destinations and no external network."""

from pathlib import Path
from types import SimpleNamespace

import pytest

import CONFIG
import discord_sender as discord


URL = "/api/admin/discord"
RESULT = "/api/result/1/send-discord"
WEBHOOK = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 65


@pytest.fixture
def deliveries(test_db, monkeypatch):
    """Use a private DB directory and capture only simulated deliveries."""
    sent = []
    monkeypatch.setattr(CONFIG, "discord_webhook_url", "")
    monkeypatch.setenv("DISCORD_ENABLED", "false")

    def send(url, json, timeout, allow_redirects):
        assert not allow_redirects and timeout == 10
        sent.append((url, dict(json)))
        return SimpleNamespace(status_code=204)

    monkeypatch.setattr(discord.requests, "post", send)
    return sent


def test_discord_admin_lifecycle(client, deliveries):
    """Check atomic storage, masking, replacement and the actual report endpoint."""
    assert not client.get(URL).json["configured"]
    assert client.post(URL + "/test").status_code == 403
    assert client.post(RESULT).status_code == 403
    assert client.post(URL, json={"enabled": True}).status_code == 400
    saved = client.post(URL, json={"enabled": True, "webhook": WEBHOOK})
    assert saved.json == {"configured": True, "enabled": True, "source": "Admin"}
    path = Path(CONFIG.db_dir) / "discord.json"
    assert path.stat().st_mode & 0o777 == 0o600
    for route in [URL, "/admin", "/api/system-params", "/api/config/file"]:
        assert "a" * 30 not in client.get(route).text
    assert "no-store" in client.get(URL).headers["Cache-Control"]
    assert deliveries == []
    assert client.post(URL + "/test").status_code == 200
    assert deliveries[0][1]["content"] == "StratScorer test message"
    assert client.post(RESULT).status_code == 200
    assert "TestStrategy" in deliveries[1][1]["content"]
    assert client.post(URL, json={"enabled": False, "webhook": ""}).json["configured"]
    assert client.post(RESULT).status_code == 403
    assert client.post(URL + "/test").status_code == 403
    assert client.post(URL, json={"enabled": True}).json["enabled"]
    assert client.post(URL + "/test").status_code == 200
    changed = WEBHOOK.replace("a" * 65, "b" * 65)
    assert client.post(URL, json={"enabled": True, "webhook": changed}).status_code == 200
    assert client.post(RESULT).status_code == 200
    assert [item[0] for item in deliveries] == [WEBHOOK] * 3 + [changed]
    assert not client.delete(URL).json["configured"]
    assert "b" * 65 not in path.read_text()
    assert client.post(RESULT).status_code == 403


def test_environment_fallback(client, deliveries, monkeypatch):
    """A removed webhook must stay disabled even after the environment is reloaded."""
    monkeypatch.setattr(CONFIG, "discord_webhook_url", WEBHOOK)
    monkeypatch.setenv("DISCORD_ENABLED", "true")
    assert client.get(URL).json["source"] == "Environment"
    assert client.post(URL + "/test").status_code == 200
    assert not client.post(URL, json={"enabled": False}).json["enabled"]
    assert client.post(RESULT).status_code == 403
    assert client.delete(URL).status_code == 200
    assert not client.get(URL).json["configured"]
    assert client.post(URL, json={"enabled": True}).status_code == 400
    assert WEBHOOK not in (Path(CONFIG.db_dir) / "discord.json").read_text()


def test_invalid_destination_and_permissions(client, deliveries):
    """Reject invalid inputs and remote access before any writes or deliveries."""
    for bad in [None, 42, WEBHOOK + "?wait=true", WEBHOOK.replace("https:", "http:"),
                WEBHOOK.replace("discord.com", "example.org"), "https://discord.com/"]:
        reply = client.post(URL, json={"enabled": True, "webhook": bad})
        assert reply.status_code == 400 and "a" * 30 not in reply.text
    for data in ({"enabled": "false"}, {"enabled": False, "other": 1}, [], None):
        assert client.post(URL, json=data).status_code == 400
    for path, method in [(URL, "GET"), (URL, "DELETE"), (URL, "POST"), (URL + "/test", "POST")]:
        assert client.open(path, method=method, environ_base={"REMOTE_ADDR": "192.0.2.1"}).status_code == 403
    assert not (Path(CONFIG.db_dir) / "discord.json").exists()
    assert not deliveries


def test_delivery_failure_keeps_secret_private(client, deliveries, monkeypatch, capsys, caplog):
    """Do not disclose webhook-bearing exceptions or follow redirects."""
    client.post(URL, json={"enabled": True, "webhook": WEBHOOK})

    def fail(url, **kwargs):
        raise discord.requests.RequestException(url)

    monkeypatch.setattr(discord.requests, "post", fail)
    for route in (URL + "/test", RESULT):
        response = client.post(route)
        assert response.status_code == 502 and WEBHOOK not in response.text
    out = capsys.readouterr()
    assert WEBHOOK not in out.err + out.out + caplog.text
    monkeypatch.setattr(discord.requests, "post", lambda *a, **k: SimpleNamespace(status_code=302))
    assert client.post(URL + "/test").status_code == 502


def test_private_backup_recovers_settings(tmp_path):
    """The private recovery bundle preserves settings with restricted permissions."""
    from tests.test_backup_script import create_fixture, run_backup
    from tests.test_restore_script import run_restore

    root, user = create_fixture(tmp_path)
    path = root / "data/discord.json"
    content = '{"enabled":false,"webhook":""}'
    path.write_text(content)
    dest = tmp_path / "bundles"
    assert run_backup(root, user, dest).returncode == 0
    path.unlink()
    restored = run_restore(root, user, next(dest.glob("stratscorer-*")), "--yes",
                           "--no-service-control", env_overrides={"STRATSCORER_SERVICE_USER": "fixture-no-user"})
    assert restored.returncode == 0, restored.stderr
    assert path.read_text() == content
    assert path.stat().st_mode & 0o777 == 0o600
