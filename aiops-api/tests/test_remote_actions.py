"""Fixes on a connected server: the platform leaves an order, the agent there picks it up and runs it, and reports.
Only `docker start` / `docker restart` of a container that machine reported. Pure, no database."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import remote_actions as ra  # noqa: E402


@pytest.fixture(autouse=True)
def clean():
    ra._orders.clear()
    ra._results.clear()


def test_an_order_waits_for_its_machine_and_is_handed_over_once():
    oid = ra.order("aws", "start", "one-esg-360")
    assert ra.take("poc") == []
    got = ra.take("aws")
    assert got == [{"id": oid, "action": "start", "container": "one-esg-360"}]
    assert ra.take("aws") == []


def test_the_agent_reports_back_and_the_platform_reads_it():
    oid = ra.order("aws", "restart", "metabase")
    ra.take("aws")
    ra.record("aws", [{"id": oid, "ok": True, "output": "metabase"}, {"id": "forged", "ok": True}])
    assert ra.result(oid) == {"ok": True, "output": "metabase"}
    assert ra.result("forged") is None


def test_a_report_from_another_machine_is_ignored():
    oid = ra.order("aws", "start", "one-esg-360")
    ra.take("aws")
    ra.record("poc", [{"id": oid, "ok": True}])
    assert ra.result(oid) is None


@pytest.mark.parametrize("action, name", [("rm", "x"), ("start", "x; rm -rf /"), ("start", ""), ("start", "-v"), ("exec", "web")])
def test_only_start_and_restart_of_a_plain_container_name(action, name):
    with pytest.raises(ValueError):
        ra.order("aws", action, name)


def test_the_agent_side_check_refuses_anything_it_did_not_report():
    known = {"one-esg-360", "metabase"}
    assert ra.agent_may_run({"action": "start", "container": "one-esg-360"}, known)
    assert not ra.agent_may_run({"action": "start", "container": "esg-backup"}, known)
    assert not ra.agent_may_run({"action": "rm", "container": "metabase"}, known)
    assert not ra.agent_may_run({"action": "start", "container": "metabase; reboot"}, known | {"metabase; reboot"})
