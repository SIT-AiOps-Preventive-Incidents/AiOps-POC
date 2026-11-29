"""Start or restart a container on a connected server: dry run, the fix itself, and when the AI proposes it."""
from __future__ import annotations

import asyncio
import os
import sys
import time
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import agent, remediation, remote_actions  # noqa: E402

NOW = time.time()
ACT = {"type": "start_container", "params": {"service": "one-esg-360", "host": "aws", "container": "one-esg-360"}}


def fake_store(monkeypatch, reported_s_ago=20, container_seen_s_ago=60, cpu=None):
    monkeypatch.setattr(remediation.repo, "host", lambda h: {"name": h, "last_inventory_at": NOW - reported_s_ago} if h == "aws" else None)
    monkeypatch.setattr(remediation.repo, "service", lambda n: {"service_name": n, "instances": [
        {"host": "aws", "container": "one-esg-360", "last_seen": NOW - container_seen_s_ago},
        {"host": "poc", "container": "one-esg-360", "last_seen": NOW}]})
    monkeypatch.setattr(remediation.tm, "prom_value", AsyncMock(return_value=cpu))


def test_dry_run_passes_and_says_what_will_run_where(monkeypatch):
    fake_store(monkeypatch)
    dr = asyncio.run(remediation.dry_run(ACT))
    assert dr["ok"], dr["checks"]
    assert dr["changes"] == ["docker start one-esg-360 on aws, run by the RadarOps agent there"]
    assert "aws" in dr["impact"]


def test_dry_run_fails_when_the_agent_is_not_reporting(monkeypatch):
    fake_store(monkeypatch, reported_s_ago=900)
    dr = asyncio.run(remediation.dry_run(ACT))
    assert not dr["ok"] and any(c["name"].startswith("agent on aws") and not c["ok"] for c in dr["checks"])


def test_dry_run_fails_for_a_container_that_machine_never_ran(monkeypatch):
    fake_store(monkeypatch)
    dr = asyncio.run(remediation.dry_run({**ACT, "params": {**ACT["params"], "container": "esg-backup"}}))
    assert not dr["ok"]


def test_a_running_container_is_restarted_not_started(monkeypatch):
    fake_store(monkeypatch, cpu=12.0)
    dr = asyncio.run(remediation.dry_run(ACT))
    assert dr["changes"][0].startswith("docker restart one-esg-360")


def test_the_fix_leaves_an_order_and_waits_for_the_agent(monkeypatch):
    fake_store(monkeypatch)
    remote_actions._orders.clear(); remote_actions._results.clear()
    monkeypatch.setattr(remediation, "ORDER_WAIT_S", 3)

    async def agent_answers():
        await asyncio.sleep(0.3)
        (o,) = remote_actions.take("aws")
        remote_actions.record("aws", [{"id": o["id"], "ok": True, "output": "one-esg-360"}])

    async def both():
        return (await asyncio.gather(remediation.execute(ACT, 99, "nok"), agent_answers()))[0]
    res = asyncio.run(both())
    assert res["ok"] and "aws" in res["detail"]


def test_the_fix_fails_when_the_agent_never_answers(monkeypatch):
    fake_store(monkeypatch)
    remote_actions._orders.clear(); remote_actions._results.clear()
    monkeypatch.setattr(remediation, "ORDER_WAIT_S", 1)
    res = asyncio.run(remediation.execute(ACT, 99, "nok"))
    assert not res["ok"] and "did not answer" in res["detail"]


def test_the_ai_proposes_starting_the_container_that_stopped_on_a_connected_server(monkeypatch):
    monkeypatch.setattr(agent, "PLATFORM_HOST", "cp26pt1")
    monkeypatch.setattr(agent.repo, "service", lambda n: {"service_name": n, "instances": [
        {"host": "aws", "container": "one-esg-360"}, {"host": "poc", "container": "one-esg-360"}, {"host": "cp26pt1", "container": "x"}]})
    async def cpu(expr):
        return None if 'host_name="aws"' in expr else 5.0
    monkeypatch.setattr(agent.tm, "prom_value", cpu)
    got = asyncio.run(agent.remote_container_fixes("one-esg-360"))
    assert got == [{"type": "start_container", "params": {"service": "one-esg-360", "host": "aws", "container": "one-esg-360"}}]
    assert remediation.label(got[0]) == "Start container one-esg-360 on aws"
