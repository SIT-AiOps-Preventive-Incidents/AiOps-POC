"""The same container name on two servers is two instances, one per server. Before, the second server's report
overwrote the first one's, so a container stopped on one server was checked on the other and never raised."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import inventory  # noqa: E402


def test_one_instance_per_server_for_the_same_container(monkeypatch):
    made = []
    monkeypatch.setattr(inventory.repo, "host", lambda h: {"name": h, "owner": "team-esg"})
    monkeypatch.setattr(inventory.repo, "list_services", lambda kinds: [])
    monkeypatch.setattr(inventory.repo, "service", lambda n: {"service_name": n, "language": "node"})
    monkeypatch.setattr(inventory.repo, "ensure_instance", lambda svc, name, **kw: made.append((svc, name, kw.get("host"), kw.get("container"))))
    for name in ("upsert_connection", "prune_host_inventory", "create_service", "update_service"):
        monkeypatch.setattr(inventory.repo, name, lambda *a, **k: None)
    monkeypatch.setattr(inventory.db, "ex", lambda *a, **k: None)
    monkeypatch.setattr(inventory.netseg, "ingest", lambda *a, **k: None)
    monkeypatch.setattr(inventory, "platform_ignores", lambda: set())
    monkeypatch.setattr(inventory, "_remote_listeners", lambda: {})
    inv = {"containers": [{"name": "one-esg-360", "image": "one-esg-360:abc", "ports": ""}]}
    inventory.ingest("esg360-prod", inv)
    inventory.ingest("43-211-76-142", inv)
    names = {m[1] for m in made}
    assert names == {"esg360-prod/one-esg-360", "43-211-76-142/one-esg-360"}
    assert all(m[3] == "one-esg-360" for m in made)
