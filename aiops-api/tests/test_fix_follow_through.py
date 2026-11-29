"""After approval: a manual fix is only marked verified once the problem is really gone, and a fix sent to a connected
server runs in the background so the Approve button does not wait for the agent."""
from __future__ import annotations

import asyncio
import os
import sys
from unittest.mock import AsyncMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api import errors, routes_incidents  # noqa: E402


def make(monkeypatch, cand):
    st = {"status": [], "verify": [], "exec": []}
    inc = {"id": 7, "status": "awaiting_approval", "owner": "team-esg", "kind": "error_rate", "entity": "esg-prod-web",
           "candidates": [cand]}
    monkeypatch.setattr(routes_incidents.repo, "incident", lambda iid: inc)
    monkeypatch.setattr(routes_incidents.repo, "record_approval", lambda *a, **k: 11)
    monkeypatch.setattr(routes_incidents.repo, "add_dry_run", lambda *a, **k: 5)
    monkeypatch.setattr(routes_incidents.repo, "record_execution", lambda aid, ok, detail: st["exec"].append((ok, detail)))
    monkeypatch.setattr(routes_incidents.repo, "set_incident", lambda iid, **k: st["status"].append(k.get("status")))
    monkeypatch.setattr(routes_incidents.remediation, "dry_run", AsyncMock(return_value={"ok": True, "checks": []}))
    monkeypatch.setattr(routes_incidents.servicemap, "build", AsyncMock(return_value={"edges": []}))
    monkeypatch.setattr(routes_incidents.remediation, "execute", AsyncMock(return_value={"ok": True, "detail": "agent on aws: started"}))

    async def fake_verify(iid, aid, attempts=5, wait_first=None):
        st["verify"].append((attempts, wait_first))
    monkeypatch.setattr(routes_incidents, "_verify", fake_verify)

    async def send(*a, **k):
        return None
    monkeypatch.setattr(routes_incidents.notify, "send", send)
    app = FastAPI()
    errors.install(app)
    app.include_router(routes_incidents.router)
    return TestClient(app), st


def test_a_manual_fix_waits_until_the_problem_is_gone_before_it_is_verified(monkeypatch):
    c, st = make(monkeypatch, {"id": 1, "type": "manual", "params": {}, "label": "manual"})
    r = c.post("/api/v1/incidents/7/approvals", json={"decision": "approve", "owner_confirmed": True, "approver": "x"})
    assert r.status_code == 201
    assert "resolved" not in st["status"] and st["status"][-1] == "verifying"
    assert st["verify"] and st["verify"][0][0] >= 30       # people take longer than a machine: about 10 minutes


def test_a_fix_on_a_connected_server_runs_in_the_background_then_is_verified(monkeypatch):
    c, st = make(monkeypatch, {"id": 1, "type": "start_container", "label": "Start container one-esg-360 on aws",
                               "params": {"service": "one-esg-360", "host": "aws", "container": "one-esg-360"}})
    r = c.post("/api/v1/incidents/7/approvals", json={"decision": "approve", "owner_confirmed": True, "approver": "x"})
    assert r.status_code == 201 and "remediating" in st["status"]
    assert st["exec"] == [(True, "agent on aws: started")] and st["verify"]
