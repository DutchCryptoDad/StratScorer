"""Regression tests for the global service health summary."""


import service_health


class FakeRedis:
    def __init__(self, healthy=True):
        self.healthy = healthy

    def ping(self):
        if not self.healthy:
            raise ConnectionError("offline")
        return True


class FakeQueue:
    def __init__(self, count=0):
        self.count = count

    def __len__(self):
        return self.count


def test_redis_failure_is_red_and_worker_becomes_unknown(monkeypatch):
    monkeypatch.setattr(service_health, "_database_health", lambda: service_health._result("Database", "green", "ok"))
    monkeypatch.setattr(service_health, "_safety_monitor_health", lambda: service_health._result("Safety Monitor", "green", "ok"))
    monkeypatch.setattr(service_health, "_resource_health", lambda: service_health._result("Host Resources", "green", "ok"))

    payload = service_health.collect_service_health(FakeRedis(False), FakeQueue())
    statuses = {item["name"]: item["status"] for item in payload["services"]}

    assert payload["overall"] == "red"
    assert statuses["Redis"] == "red"
    assert statuses["Worker"] == "orange"


def test_queue_pressure_is_orange(monkeypatch):
    monkeypatch.setattr(FakeRedis, "hget", lambda *_: b"busy", raising=False)
    monkeypatch.setattr(service_health.Worker, "all_keys", lambda **_kwargs: ["rq:worker:example"])

    redis_status, worker_status = service_health._redis_and_worker_health(
        FakeRedis(), FakeQueue(10)
    )

    assert redis_status["status"] == "green"
    assert worker_status["status"] == "orange"
    assert "10 backtests" in worker_status["reason"]


def test_no_registered_worker_is_red(monkeypatch):
    monkeypatch.setattr(service_health.Worker, "all_keys", lambda **_kwargs: [])

    _redis_status, worker_status = service_health._redis_and_worker_health(
        FakeRedis(), FakeQueue()
    )

    assert worker_status["status"] == "red"
    assert "No active RQ worker" in worker_status["reason"]
