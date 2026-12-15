"""Private maintenance settings and recovery without external services."""

import json
import os
from types import SimpleNamespace

import pytest

from deployment import reconfigure as config
from deployment import setup_wizard as wizard


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Provide private settings, service ownership and external sample profiles."""
    for name in ("data", "deployment/config", "plan", "external"):
        (tmp_path / name).mkdir(parents=True)
    for market in ("spot", "futures"):
        (tmp_path / "external" / f"{market}2026_config.json").write_bytes(wizard.profile(market))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(wizard, "ROOT", tmp_path)
    monkeypatch.setattr(wizard, "USER_DATA", tmp_path / "external")
    monkeypatch.setattr(config.pwd, "getpwnam", lambda _: SimpleNamespace(
        pw_uid=os.getuid(), pw_gid=os.getgid()))
    return tmp_path


def answer(monkeypatch, *replies):
    """Exhaust an explicit sequence of terminal responses."""
    items = iter(replies)
    monkeypatch.setattr("builtins.input", lambda _: next(items))


def test_keep_all(home, monkeypatch):
    """Enter on all questions leaves every existing file byte-identical."""
    answer(monkeypatch, "", "", "", "", "")
    config.plan(home / "plan")
    assert not list((home / "plan").iterdir())


def test_plan_apply_and_rollback(home, monkeypatch):
    """Preserve unrelated entries and roll back created and changed files."""
    runtime = home / "deployment/config/runtime.env"
    runtime.write_bytes(b"# private\nREDIS_PORT=17000\nWEB_HOST=127.0.0.1\n")
    env = home / ".env"
    env.write_text("OTHER=keep\nAI_PROVIDER=disabled\n")
    old = {p: p.read_bytes() for p in (runtime, env)}
    answer(monkeypatch, "2", "LAN", "y", "5", "demo:1", "1", "y",
           "spot2026_config.json", "", "y", "1h 5m", "20240101-20240401", "n", "")
    monkeypatch.setattr(wizard.getpass, "getpass", lambda _: "")
    monkeypatch.setattr(wizard, "freqtrade", lambda *args: args[0] == "show-config")
    folder = home / "plan"
    config.plan(folder)
    assert all(p.read_bytes() == v for p, v in old.items())
    config.publish(folder)
    assert runtime.read_text() == "# private\nREDIS_PORT=17000\nWEB_HOST=0.0.0.0\nWEB_LAN_ACCESS=read-only\n"
    assert "OTHER=keep\nAI_PROVIDER=local\n" in env.read_text()
    assert env.stat().st_mode & 0o777 == 0o640
    assert not json.loads((home / "data/discord.json").read_text())["enabled"]
    assert "spot2026_config.json" in (home / "data/CONFIG.local.py").read_text()
    assert json.loads((home / "data/backtest-settings.json").read_text())["bt_tf"] == ["1h", "5m"]
    config.publish(folder, restore=True)
    assert all(p.read_bytes() == v for p, v in old.items())
    assert not list((home / "data").iterdir())


def test_refuse_intervening_edit(home, monkeypatch):
    """Restore the first change while retaining an administrator's later edit."""
    answer(monkeypatch, "1", "", "1", "", "")
    folder = home / "plan"
    config.plan(folder)
    discord = home / "data/discord.json"
    discord.write_text("concurrent")
    with pytest.raises(ValueError, match="Concurrent"):
        config.publish(folder)
    config.publish(folder, restore=True)
    assert discord.read_text() == "concurrent"
    assert not (home / "deployment/config/runtime.env").exists()


@pytest.mark.parametrize("reply", ["no", "lan", ""])
def test_require_lan_confirmation(home, monkeypatch, reply):
    """Do not open LAN by accident."""
    answer(monkeypatch, "2", reply, "", "", "", "")
    config.plan(home / "plan")
    assert not (home / "plan/ready").exists()


def test_refuse_symlink(home, monkeypatch):
    """Reject links even to missing files."""
    (home / ".env").symlink_to(home / "absent")
    answer(monkeypatch, "", "y", "1")
    with pytest.raises(ValueError, match="linked"):
        config.plan(home / "plan")


def test_no_profile_escape(home, monkeypatch):
    """Require profile names inside the Freqtrade user directory."""
    answer(monkeypatch, "", "", "", "y", "../spot2026_config.json")
    with pytest.raises(ValueError, match="spot"):
        config.plan(home / "plan")


def test_invalid_dates(home, monkeypatch):
    """Use the same calendar validation as the web service."""
    answer(monkeypatch, "", "", "", "", "y", "1h", "20250101-20240101", "", "")
    with pytest.raises(ValueError):
        config.plan(home / "plan")


def test_existing_profiles_after_archive(home, monkeypatch):
    """A fresh database can use the short range with external profiles unchanged."""
    original = {p: p.read_bytes() for p in wizard.USER_DATA.iterdir()}
    answer(monkeypatch, "1", "n", "y", "n")
    monkeypatch.setenv("WEB_HOST", "127.0.0.1")
    wizard.main()
    assert "20240101-20240401" in (home / "data/CONFIG.local.py").read_text()
    assert all(p.read_bytes() == v for p, v in original.items())


def test_redis_restart_preflight():
    """A just-closed Redis connection must not block a fresh install."""
    import socket
    import subprocess

    def check(port):
        return subprocess.run(
            ["bash", "-ec", 'source "$1"; REDIS_HOST=127.0.0.1 REDIS_PORT=$2 redis_preflight',
             "bash", str(config.ROOT / "deployment/runtime.sh"), str(port)],
            capture_output=True, timeout=10)

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert check(port).returncode != 0
        with socket.create_connection(listener.getsockname(), timeout=2) as client:
            conn, _ = listener.accept()
            conn.close()
            assert client.recv(1) == b""
    assert check(port).returncode == 0


@pytest.mark.parametrize("selection,host", [("1", "127.0.0.1"), ("2", "0.0.0.0")])
def test_revoke_full_access(home, monkeypatch, selection, host):
    """Removing full control also clears the opt-in before future LAN changes."""
    folder = home / "plan"
    answer(monkeypatch, "3", "FULL LAN", "", "", "", "")
    config.plan(folder)
    config.publish(folder)
    runtime = home / "deployment/config/runtime.env"
    assert runtime.read_text() == "WEB_HOST=0.0.0.0\nWEB_LAN_ACCESS=full\n"
    folder = home / "second"
    folder.mkdir()
    answer(monkeypatch, selection, *(["LAN"] if selection == "2" else []), "", "", "", "")
    config.plan(folder)
    config.publish(folder)
    assert runtime.read_text() == f"WEB_HOST={host}\nWEB_LAN_ACCESS=read-only\n"


def test_reconfigure_full_requires_confirmation(home, monkeypatch):
    """Reject the weaker read-only confirmation for full access."""
    answer(monkeypatch, "3", "LAN", "", "", "", "")
    config.plan(home / "plan")
    assert not (home / "plan/ready").exists()
