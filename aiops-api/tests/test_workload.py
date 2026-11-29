"""Apps without traces still get detected and explained: error logs and their container."""
from __future__ import annotations

import asyncio
import os
import sys
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import agent, baseline, detector, telemetry as tm  # noqa: E402


def test_error_logs_need_volume_and_double_the_usual():
    band = {"low": 0.0, "high": 2.0, "median": 1.0}
    assert baseline.judge("log_errors", 4, band)["state"] == "ok"        # under 5/min is noise
    assert baseline.judge("log_errors", 9, band)["state"] == "high"


def test_container_memory_safety_limit_applies_while_learning():
    assert baseline.judge("cmem", 98, None)["state"] == "high"
    assert baseline.judge("ccpu", 160, None)["state"] == "learning"


def test_container_query_targets_one_container_on_one_server():
    e = tm.container_expr("esg360-prod", "metabase", "mem")
    assert 'host_name="esg360-prod"' in e and 'container_name="metabase"' in e


@pytest.mark.parametrize(("host", "docker_status", "expect_down"), [
    ("local", "running", False),
    ("local", "exited", True),
    ("local", None, True),
    ("remote", "running", True),
])
def test_container_missing_cpu_metrics_checks_local_docker(monkeypatch, host, docker_status, expect_down):
    monkeypatch.setattr(detector, "PLATFORM_HOST", "local")
    monkeypatch.setattr(detector, "assess", AsyncMock())
    monkeypatch.setattr(tm, "prom_value", AsyncMock(return_value=None))
    monkeypatch.setattr(tm, "container_count", AsyncMock(return_value=2))
    info = AsyncMock(return_value={"status": docker_status} if docker_status else None)
    monkeypatch.setattr(tm, "container_info", info)

    workload = {"service_name": "worker", "instances": [{"host": host, "container": "worker"}]}
    signals = asyncio.run(detector.check_workload(workload))

    assert [signal["kind"] for signal in signals] == (["container_down"] if expect_down else [])
    if host == "local":
        info.assert_awaited_once_with("worker")
    else:
        info.assert_not_awaited()


def test_findings_explain_a_stopped_container_and_its_logs():
    facts = {"service": "lo-calc", "host": "esg360-prod", "container": "lo-calc", "error_log_count": 3,
             "top_error_log": "soffice crashed", "top_error_log_count": 3, "remote_host": True}
    text = " ".join(agent.findings("container_down", facts))
    assert "not running" in text and "soffice crashed" in text and "observe-only" in text
    fb = agent.fallback_text("container_down", facts, {"type": "manual", "params": {}})
    assert "lo-calc" in fb["root_cause"] and "docker logs lo-calc" in fb["runbook"][0]


def test_every_new_signal_has_a_skill_and_a_label():
    for k in ("log_errors", "container_cpu", "container_mem", "container_down"):
        assert agent.rule_skill(k) == "workload-analysis" and k in agent.KIND_LABEL


# ------------------------------------------------------------------ a stopped container is seen in about a minute
# Container numbers go through the platform collector's prometheus/push exporter, which keeps showing the last value
# for metric_expiration after a container stops. 90 s of that, 30 s between reports and 4 checks in a row made a
# stopped container take about 3 minutes to raise. Now: reports every 10 s, forgotten after 45 s, 2 checks.
def test_two_checks_in_a_row_raise_a_stopped_container():
    assert detector.STREAK["container_down"] == 2


def test_container_numbers_are_sent_every_10_seconds():
    from app import collector
    assert '"collection_interval": "10s"' in collector.config("h", [{"name": "a", "image": "nginx", "ports": ""}])


def test_the_platform_forgets_a_stopped_containers_numbers_within_45_seconds():
    import re
    text = open(os.path.join(os.path.dirname(__file__), "..", "..", "otel", "collector.yaml")).read()
    push = text[text.index("prometheus/push:"):]
    assert int(re.search(r"metric_expiration:\s*(\d+)s", push).group(1)) <= 45
