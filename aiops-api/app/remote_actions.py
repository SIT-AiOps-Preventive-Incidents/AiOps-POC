"""Orders for the agent on a connected server: the only way a fix reaches a customer's machine.

The platform cannot run commands there (its SSH key opens two ports, no shell). Instead it leaves an order; the agent
on that machine asks for orders every 15 s, runs it, and reports back. An order is `docker start` or `docker restart`
of a container that machine reported, nothing else: the agent checks the same rule again before running it.
In memory: an order that was never picked up is gone after a restart, and the fix is then marked failed.
"""
from __future__ import annotations

import re
import time
import uuid

ACTIONS = ("start", "restart")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_orders: dict[str, list[dict]] = {}          # host -> orders not picked up yet
_results: dict[str, dict] = {}               # order id -> {"host", "ok", "output"} once the agent answered
_sent: dict[str, str] = {}                   # order id -> host it was handed to


def _valid(action: str, container: str) -> bool:
    return action in ACTIONS and bool(NAME.fullmatch(container or ""))


def order(host: str, action: str, container: str) -> str:
    if not _valid(action, container):
        raise ValueError(f"not an allowed order: {action} {container!r}")
    oid = uuid.uuid4().hex[:12]
    _orders.setdefault(host, []).append({"id": oid, "action": action, "container": container, "at": time.time()})
    return oid


def take(host: str) -> list[dict]:
    got = _orders.pop(host, [])
    for o in got:
        _sent[o["id"]] = host
    return [{k: o[k] for k in ("id", "action", "container")} for o in got]


def record(host: str, results: list[dict]):
    for r in results or []:
        oid = str(r.get("id") or "")
        if _sent.get(oid) == host:
            _results[oid] = {"ok": bool(r.get("ok")), "output": str(r.get("output") or "")[:300]}


def result(oid: str) -> dict | None:
    return _results.get(oid)


def agent_may_run(o: dict, reported: set[str]) -> bool:
    """The agent's own check, the same rule again: an allowed action on a container this machine runs."""
    return _valid(o.get("action"), o.get("container")) and o.get("container") in reported
