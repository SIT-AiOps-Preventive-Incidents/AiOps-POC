"""One incident per episode: a problem that is still going on stays one incident, a problem that comes back after it
cleared opens a new one, even when the old one was never closed."""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import detector  # noqa: E402
from app.detector import same_episode  # noqa: E402

NOW = 10_000.0
OLD = {"id": 7, "detected_at": NOW - 86_400}          # opened yesterday, never closed
FRESH = {"id": 9, "detected_at": NOW - 120}


def test_no_open_incident_means_a_new_one():
    assert not same_episode(None, None, NOW)


def test_still_going_on_is_the_same_incident():
    assert same_episode(OLD, {"id": 7, "cleared_at": None}, NOW)


def test_it_cleared_a_moment_ago_and_flaps_back_is_still_the_same():
    assert same_episode(OLD, {"id": 7, "cleared_at": NOW - 60}, NOW)


def test_it_cleared_for_a_while_and_came_back_is_a_new_incident_even_if_the_old_one_is_open():
    assert not same_episode(OLD, {"id": 7, "cleared_at": NOW - 600}, NOW)


def test_after_a_restart_only_a_fresh_open_incident_counts():
    assert same_episode(FRESH, None, NOW)
    assert not same_episode(OLD, None, NOW)


def test_an_episode_of_an_incident_someone_already_closed_does_not_count():
    assert not same_episode(None, {"id": 7, "cleared_at": None}, NOW)


# ------------------------------------------------------------------ the detector end to end, with a fake store
class Store:
    def __init__(self, incidents=()):
        self.incidents = {i["id"]: dict(i, status="awaiting_approval") for i in incidents}
        self.next = 100

    def open_incident(self, entity, kind):
        rows = [i for i in self.incidents.values() if i["entity"] == entity and i["kind"] == kind and i["status"] != "closed"]
        return max(rows, key=lambda i: i["id"]) if rows else None

    def related_incident(self, kind, since):
        return None

    def create_incident(self, title, kind, sev, etype, entity, sig, started_at):
        self.next += 1
        self.incidents[self.next] = {"id": self.next, "kind": kind, "entity": entity, "detected_at": detector.time.time(),
                                     "status": "open"}
        return self.next


def run(monkeypatch, store, ticks):
    """ticks: list of True (signal firing) / False (healthy). Returns the ids of incidents created."""
    monkeypatch.setattr(detector, "repo", type("R", (), {k: staticmethod(getattr(store, k)) for k in
                                                         ("open_incident", "related_incident", "create_incident")}))
    monkeypatch.setattr(detector.db, "setting", lambda k: "0")
    async def no_notify(*a, **k):
        return None
    monkeypatch.setattr(detector.notify, "send", no_notify)
    detector._streak.clear()
    detector._episode.clear()
    before = set(store.incidents)
    sig = {"kind": "container_down", "entity_type": "service", "entity": "esg", "value": 1, "threshold": 0}
    clock = [NOW]
    monkeypatch.setattr(detector.time, "time", lambda: clock[0])
    for firing in ticks:
        if firing:
            asyncio.run(detector.raise_signal(dict(sig)))
        else:
            detector.clear("container_down", "esg")
        clock[0] += detector.INTERVAL
    return sorted(set(store.incidents) - before)


def test_a_long_outage_is_one_incident(monkeypatch):
    assert len(run(monkeypatch, Store(), [True] * 40)) == 1


def test_an_old_open_incident_does_not_hide_a_new_outage(monkeypatch):
    store = Store([{"id": 7, "kind": "container_down", "entity": "esg", "detected_at": NOW - 86_400}])
    assert len(run(monkeypatch, store, [True] * 6)) == 1


def test_the_same_problem_twice_with_a_quiet_gap_is_two_incidents(monkeypatch):
    assert len(run(monkeypatch, Store(), [True] * 6 + [False] * 30 + [True] * 6)) == 2


def test_a_short_flap_stays_one_incident(monkeypatch):
    assert len(run(monkeypatch, Store(), [True] * 6 + [False] * 2 + [True] * 6)) == 1
