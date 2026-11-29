"""The agent on a connected server runs an order only if it is start/restart of a container it runs itself."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(__file__)


def load_agent(monkeypatch):
    d = tempfile.mkdtemp()      # the agent reads config.json next to itself
    json.dump({"host": "aws", "otlp": "http://x:4318", "api": "http://x:8080"}, open(os.path.join(d, "config.json"), "w"))
    shutil.copy(os.path.join(HERE, "..", "app", "agent_dist", "aiops-agent.py"), os.path.join(d, "aiops-agent.py"))
    spec = importlib.util.spec_from_file_location("aiops_agent", os.path.join(d, "aiops-agent.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_runs_only_allowed_orders_and_reports_each(monkeypatch):
    a = load_agent(monkeypatch)
    monkeypatch.setattr(a, "DARWIN", False)   # the test runs on a Mac; the agent skips orders there
    ran, posted = [], []
    monkeypatch.setattr(a, "sh", lambda cmd: "one-esg-360\nmetabase\n" if cmd[:3] == ["docker", "ps", "-a"] else "")
    def fake_run(cmd, **kw):
        ran.append(cmd)
        class R: returncode, stdout, stderr = 0, cmd[-1] + "\n", ""
        return R()
    monkeypatch.setattr(a.subprocess, "run", fake_run)
    monkeypatch.setattr(a, "_api", lambda method, path, body=None: posted.append((method, path, body)) or {
        "orders": [{"id": "1", "action": "start", "container": "one-esg-360"},
                   {"id": "2", "action": "start", "container": "esg-backup"},
                   {"id": "3", "action": "rm", "container": "metabase"}]})
    a.run_orders()
    assert ran == [["docker", "start", "one-esg-360"]]
    results = {r["id"]: r["ok"] for r in posted[-1][2]["results"]}
    assert results == {"1": True, "2": False, "3": False}
