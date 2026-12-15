"""Access separation, Redis ownership and integration privacy checks."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest
from rq import Queue

import ai_providers
from ai_config import AIAnalysisConfig
import database
import discord_sender
from queue_maintenance import cancel_pending
import tasks


ROOT = Path(__file__).resolve().parents[1]


def test_admin_and_reader(client, test_db):
    """Check result reads and deny configuration, mutations and forwarded identities."""
    lan = {"REMOTE_ADDR": "192.0.2.10"}
    assert client.get("/admin").status_code == 200
    for url in ("/", "/api/results", "/api/result/1", "/report/1", "/league", "/api/league"):
        assert client.get(url, environ_base=lan).status_code == 200
    for url in ("/admin", "/api/config/file", "/api/system-params", "/api/result/1/note",
                "/api/result/1/strategy-file", "/api/analysis/config", "/api/backtest/logs/1"):
        assert client.get(url, environ_base=lan, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    for rule in client.application.url_map.iter_rules():
        if rule.endpoint != "web_mcp":
            for method in rule.methods - {"GET", "HEAD", "OPTIONS"}:
                assert client.open(rule.rule, method=method, environ_base=lan).status_code == 403
    for headers in ({"Origin": "https://example.org"}, {"Host": "example.org"},
                    {"Sec-Fetch-Site": "cross-site"}):
        assert client.post("/api/config/file", json={}, headers=headers).status_code == 403


def test_pending_only(private_redis, test_db):
    """Preserve unrelated functions and other queues."""
    q = Queue("backtests", connection=private_redis)
    other = Queue("default", connection=private_redis)
    other.enqueue(sum, [1], job_id="other")
    q.enqueue(sum, [2], job_id="unrelated")
    database.create_job("single", "Example")
    q.enqueue(tasks.run_backtest_task, "Example", job_id="single")
    database.create_batch("batch", ["Example"], rq_job_id="batch")
    q.enqueue(tasks.run_backtest_batch_task, "batch", ["Example"], job_id="batch")
    database.create_batch("parent", ["Example"], rq_job_id="parent")
    assert database.claim_batch_start("parent", "example.log")
    item = database.get_batch_items("parent")[0]
    assert database.set_batch_item_rq_job(item["id"], "child")
    q.enqueue(tasks.run_backtest_batch_item_task, "parent", item["id"], job_id="child")
    assert cancel_pending(private_redis) == 3
    assert database.get_job("single")["status"] == "canceled"
    assert database.get_batch("batch")["status"] == "aborted"
    assert database.get_batch_item(item["id"])["status"] == "aborted"
    assert database.get_batch("parent")["status"] == "aborted"
    assert q.job_ids == ["unrelated"] and other.job_ids == ["other"]
    assert cancel_pending(private_redis) == 0


def test_redis_preflight(tmp_path):
    """A competing listener blocks installation before side effects."""
    import socket

    config = tmp_path / "deployment/config"
    config.mkdir(parents=True)
    shutil.copy(ROOT / "deployment/config/environment", config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.2", 0))
        sock.listen()
        port = sock.getsockname()[1]
        (config / "runtime.env").write_text(f"REDIS_HOST=127.0.0.2\nREDIS_PORT={port}\nREDIS_DB=6\n")
        command = ['bash', '-ec', 'INSTALL_DIR=$1; source "$2"; load_runtime; redis_preflight',
                   'preflight', str(tmp_path), str(ROOT / 'deployment/runtime.sh')]
        result = subprocess.run(command, capture_output=True, text=True)
        assert result.returncode and f"127.0.0.2:{port}" in result.stderr
        with socket.create_connection(sock.getsockname(), timeout=1):
            pass
    subprocess.run(command, check=True)
    installer = (ROOT / "deployment/install.sh").read_text()
    assert installer.index("    redis_preflight") < installer.index("    install_dependencies\n")
    assert "systemctl disable" not in installer
    unit = (ROOT / "deployment/systemd/stratscorer-redis.service").read_text()
    assert "redis-cli shutdown" not in unit


def test_disabled_integrations(monkeypatch, test_db):
    """Disable every outbound AI and Discord path even with stored credentials."""
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network request")

    monkeypatch.setattr("requests.sessions.Session.request", unexpected)
    monkeypatch.setattr("socket.socket.connect", unexpected)
    monkeypatch.setattr(AIAnalysisConfig, "PRIMARY_PROVIDER", "disabled")
    monkeypatch.setenv("DISCORD_ENABLED", "false")
    config = dict(provider="openrouter", model="one", base_url="https://example.org",
                  fallback_models=["two"], api_key="fixture")
    assert ai_providers.fetch_openrouter_model_info(config=config, force=True) is None
    with pytest.raises(ai_providers.AIProviderError):
        ai_providers.invoke_narrative("system", "fixture", config)
    assert not discord_sender.send_to_discord("marker")


def test_discord_opt_in(monkeypatch, test_db):
    """Only the chosen message and forum name may leave via the webhook."""
    sent = []
    monkeypatch.setenv("DISCORD_ENABLED", "true")
    monkeypatch.setattr(discord_sender.CONFIG, "discord_webhook_url",
                        "https://discord.com/api/webhooks/123/" + "x" * 60)

    def send(url, json, timeout, allow_redirects):
        assert not allow_redirects
        sent.append(dict(json))
        return SimpleNamespace(status_code=400 if len(sent) == 1 else 204)

    monkeypatch.setattr(discord_sender.requests, "post", send)
    assert discord_sender.send_to_discord("Synthetic result", "Example")
    expected = {"content": "Synthetic result", "allowed_mentions": {"parse": []}}
    assert sent == [expected, {**expected, "thread_name": "Example"}]


@pytest.mark.parametrize("enabled", [False, True])
def test_actual_model_fallback_payload(test_db, monkeypatch, tmp_path, enabled):
    """Capture both SDK messages after a simulated primary model failure."""
    from analysis_service import BacktestAnalyzer
    from tests.test_strategy_rules import SOURCE

    monkeypatch.setattr(AIAnalysisConfig, "INCLUDE_ARCHIVED_STRATEGY_EXCERPTS", enabled)
    monkeypatch.setattr(AIAnalysisConfig, "PRIMARY_PROVIDER", "openrouter")
    strategy = tmp_path / "fixture.py"
    strategy.write_text(SOURCE + """
    def custom_stoploss(self, **kwargs):
        return self.synthetic_boundary()

    def synthetic_boundary(self):
        return -0.07
""")
    _, system, user = BacktestAnalyzer.build_grounded_messages(
        {"strategy_name": "RuleFixture", "timeframe": "1h", "strategy_file_path": str(strategy)}, {})
    sent = []

    def create(**payload):
        sent.append(payload)
        if len(sent) == 1:
            raise RuntimeError("Simulated outage")
        return [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Synthetic"))])]

    def client(**kwargs):
        return SimpleNamespace(close=lambda: None, chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=client))
    monkeypatch.setattr(ai_providers, "fetch_openrouter_model_info", lambda **kw: None)
    result = ai_providers.invoke_narrative(system, user, {
        "provider": "openrouter", "model": "one", "fallback_models": ["two"], "api_key": "fixture",
    })
    assert result.content == "Synthetic"
    assert [payload["model"] for payload in sent] == ["one", "two"]
    for payload in sent:
        body = json.dumps(payload["messages"])
        assert ("self.synthetic_boundary()" in body) is enabled
        assert "RuleFixture" in body
