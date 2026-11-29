"""/api/v1/load-tests (store mocked: no database, nothing is sent anywhere)."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import loadtest  # noqa: E402
from app.api import errors, routes_loadtest  # noqa: E402


def client(monkeypatch, started):
    monkeypatch.setattr(routes_loadtest.repo, "service", lambda n: {"service_name": n, "entry_url": "https://43.211.76.142/login"} if n == "one-esg-360" else None)
    monkeypatch.setattr(routes_loadtest, "known_hosts", lambda: {"43.211.76.142"})
    monkeypatch.setattr(loadtest, "_runs", {})
    def fake_start(service, url, profile, who, look):
        run = {"id": "r1", "service": service, "url": url, "profile": profile, "state": "running", "started_by": who}
        loadtest._runs["r1"] = run
        started.append(run)
        return run
    monkeypatch.setattr(loadtest, "start", fake_start)
    app = FastAPI()
    errors.install(app)
    app.include_router(routes_loadtest.router)
    return TestClient(app)


def test_start_on_a_monitored_service_uses_its_address(monkeypatch):
    started = []
    r = client(monkeypatch, started).post("/api/v1/load-tests", json={"service": "one-esg-360", "profile": "gentle"})
    assert r.status_code == 202 and started[0]["url"] == "https://43.211.76.142/login"


def test_a_machine_we_do_not_monitor_is_refused(monkeypatch):
    started = []
    r = client(monkeypatch, started).post("/api/v1/load-tests", json={"service": "one-esg-360", "url": "https://example.com/", "profile": "gentle"})
    assert r.status_code == 422 and not started


def test_unknown_service_and_unknown_profile(monkeypatch):
    c = client(monkeypatch, [])
    assert c.post("/api/v1/load-tests", json={"service": "nope", "profile": "gentle"}).status_code == 404
    assert c.post("/api/v1/load-tests", json={"service": "one-esg-360", "profile": "flood"}).status_code == 422


def test_one_run_at_a_time_and_it_can_be_stopped(monkeypatch):
    c = client(monkeypatch, [])
    assert c.post("/api/v1/load-tests", json={"service": "one-esg-360", "profile": "gentle"}).status_code == 202
    assert c.post("/api/v1/load-tests", json={"service": "one-esg-360", "profile": "gentle"}).status_code == 409
    assert c.post("/api/v1/load-tests/r1/stop").json()["state"] == "stopped"
    assert c.post("/api/v1/load-tests/zzz/stop").status_code == 404
