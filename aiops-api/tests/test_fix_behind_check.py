"""An outside check fails (the site answers 502): the fix is to bring back the app on the server behind that address,
not to "restart" the check. The stopped container comes first; if none looks stopped yet (its last numbers linger for
up to 45 s), the busiest traced app on that server is proposed with docker restart, which also starts a stopped one."""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import agent  # noqa: E402

CHECK = {"service_name": "esg-prod-web", "instrumentation": "check", "entry_url": "https://43.211.76.142/login"}
SERVICES = [
    {"service_name": "one-esg-360", "kind": "service", "instances": [{"host": "43-211-76-142", "container": "one-esg-360"},
                                                                       {"host": "esg360-prod", "container": "one-esg-360"}]},
    {"service_name": "metabase", "kind": "service", "instances": [{"host": "43-211-76-142", "container": "metabase"}]},
    {"service_name": "esg-alloy", "kind": "process", "instances": [{"host": "43-211-76-142", "container": "esg-alloy"}]},
    CHECK,
]


def setup(monkeypatch, stopped=(), rps=None):
    rps = rps or {"one-esg-360": 4.0, "metabase": 0.3}
    monkeypatch.setattr(agent, "PLATFORM_HOST", "cp26pt1")
    monkeypatch.setattr(agent.repo, "list_hosts", lambda: [{"name": "43-211-76-142", "ip_addresses": ["172.31.18.209"]},
                                                           {"name": "esg360-prod", "ip_addresses": ["10.148.0.4"]}])
    monkeypatch.setattr(agent.repo, "ssh_links", lambda: [{"host_name": "43-211-76-142", "address": "43.211.76.142"}])
    monkeypatch.setattr(agent.repo, "list_services", lambda kinds=None: SERVICES)

    async def value(expr):
        if "container_cpu_utilization_ratio" in expr:
            return None if any(f'container_name="{c}"' in expr for c in stopped) else 3.0
        for name, v in rps.items():
            if f'service_name="{name}"' in expr:
                return v
        return None
    monkeypatch.setattr(agent.tm, "prom_value", value)


def test_the_server_behind_the_address_is_found_by_its_public_address():
    assert agent.host_for_address("43.211.76.142", [{"name": "43-211-76-142", "ip_addresses": []}],
                                  [{"host_name": "43-211-76-142", "address": "43.211.76.142"}]) == "43-211-76-142"
    assert agent.host_for_address("example.com", [], []) is None


def test_the_stopped_container_behind_the_check_is_proposed_first(monkeypatch):
    setup(monkeypatch, stopped=("one-esg-360",))
    got = asyncio.run(agent.fixes_behind_check(CHECK))
    assert got[0] == {"type": "start_container", "params": {"service": "one-esg-360", "host": "43-211-76-142", "container": "one-esg-360"}}


def test_when_nothing_looks_stopped_yet_the_busiest_app_there_is_proposed(monkeypatch):
    setup(monkeypatch)
    got = asyncio.run(agent.fixes_behind_check(CHECK))
    assert [g["params"]["container"] for g in got] == ["one-esg-360", "metabase"]
    assert all(g["params"]["host"] == "43-211-76-142" for g in got)


def test_a_check_on_an_address_we_do_not_monitor_proposes_nothing(monkeypatch):
    setup(monkeypatch)
    assert asyncio.run(agent.fixes_behind_check({**CHECK, "entry_url": "https://example.com/"})) == []


SILENT_SERVICES = SERVICES + [{"service_name": "dohttps", "kind": "service",
                               "instances": [{"host": "cp26pt1", "container": "dohttps"}]}]


def test_only_apps_on_the_server_behind_the_check_count(monkeypatch):
    setup(monkeypatch)
    assert agent.apps_behind_check(CHECK) == [("one-esg-360", "one-esg-360"), ("metabase", "metabase")]
    assert agent.apps_behind_check({"instrumentation": "check", "entry_url": "https://example.com/"}) == []


class FakeRun:
    def __init__(self):
        self.calls = []

    async def tool(self, name, **args):
        self.calls.append((name, args))
        if name == "findSilentServices":
            return await agent.TOOLS[name](**args)
        return {}


def test_a_failing_check_never_blames_an_unrelated_app_that_went_quiet(monkeypatch):
    """esg-prod-web (a check of the AWS site) failed. dohttps, the platform's own web server, also got quiet because
    nobody was browsing it. Only the apps on the server behind the check may be the cause: one-esg-360 there stopped."""
    setup(monkeypatch, stopped=("one-esg-360",))
    monkeypatch.setattr(agent.repo, "list_services", lambda kinds=None: SILENT_SERVICES)
    monkeypatch.setattr(agent.repo, "service", lambda n: next((s for s in SILENT_SERVICES if s["service_name"] == n), None))
    monkeypatch.setattr(agent.db, "fsetting", lambda k: 0.05)
    monkeypatch.setattr(agent, "placement", lambda s: (None, None))
    monkeypatch.setattr(agent.remediation, "containers_of", lambda s: [])
    monkeypatch.setattr(agent.remediation, "app_row", lambda s: None)
    before = {"dohttps": 0.74, "one-esg-360": 0.07, "esg-prod-web": 0.05}
    now = {"dohttps": 0.12, "one-esg-360": 0.0, "esg-prod-web": 0.05}

    async def prom(expr):
        src = before if "offset" in expr else now
        return [{"metric": {"service_name": k}, "value": [0, str(v)]} for k, v in src.items()]
    monkeypatch.setattr(agent.tm, "prom", prom)
    facts, cands = asyncio.run(agent.play_service_error(FakeRun(), {"entity": "esg-prod-web", "kind": "error_rate"}))
    assert facts["error_origin_service"] == "one-esg-360"
    assert [s["service"] for s in facts["silent_services"]] == ["one-esg-360"]
    assert cands[0] == {"type": "start_container", "params": {"service": "one-esg-360", "host": "43-211-76-142", "container": "one-esg-360"}}
    assert all(c["params"].get("service") != "dohttps" for c in cands)
