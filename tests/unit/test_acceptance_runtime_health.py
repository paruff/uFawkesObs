"""Health checks must require HTTP 200, and cover Tempo."""

from __future__ import annotations

from tests.acceptance import runtime


def test_health_urls_include_tempo():
    assert runtime.SERVICE_HEALTH_URLS["tempo"] == "http://localhost:3200/ready"


def test_wait_for_healthy_requires_http_200(monkeypatch, tmp_path):
    monkeypatch.setattr(
        runtime, "SERVICE_HEALTH_URLS", {"prometheus": "http://localhost:9090"}
    )
    monkeypatch.setattr(
        runtime.requests,
        "get",
        lambda *a, **k: (_ for _ in ()).throw(
            runtime.requests.RequestException("down")
        ),
    )

    def fail_docker(*args, **kwargs):
        raise AssertionError("docker ps fallback used for an HTTP health service")

    monkeypatch.setattr(runtime.subprocess, "run", fail_docker)
    monkeypatch.setattr(runtime.time, "sleep", lambda _: None)
    stack = runtime.ObservabilityStack(compose_dir=tmp_path)
    health = stack.wait_for_healthy(timeout=0.05)
    assert health.all_healthy is False
    assert health.services[0].healthy is False
