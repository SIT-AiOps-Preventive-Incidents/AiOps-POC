"""The agent's own calls for orders: no session (agents have none), and a report only counts for its own machine."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import rbac, remote_actions  # noqa: E402
from app.api import errors, routes_hosts  # noqa: E402


def client():
    app = FastAPI()
    errors.install(app)
    app.include_router(routes_hosts.router)
    return TestClient(app)


def test_agent_takes_its_orders_and_reports(monkeypatch):
    remote_actions._orders.clear(); remote_actions._results.clear()
    oid = remote_actions.order("aws", "start", "one-esg-360")
    c = client()
    assert c.get("/api/v1/hosts/aws/orders").json() == {"orders": [{"id": oid, "action": "start", "container": "one-esg-360"}]}
    assert c.get("/api/v1/hosts/aws/orders").json() == {"orders": []}
    assert c.post("/api/v1/hosts/aws/orders", json={"results": [{"id": oid, "ok": True, "output": "one-esg-360"}]}).status_code == 204
    assert remote_actions.result(oid)["ok"] is True


def test_these_calls_are_the_agents_own():
    assert rbac.route_permission("GET", "/api/v1/hosts/aws/orders") == rbac.MACHINE
    assert rbac.route_permission("POST", "/api/v1/hosts/aws/orders") == rbac.MACHINE
