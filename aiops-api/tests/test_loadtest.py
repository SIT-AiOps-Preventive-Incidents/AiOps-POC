"""Load test from the Demo page: who may be targeted, how the load rises, and the log a person reads. Pure."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import loadtest as lt  # noqa: E402

KNOWN = {"43.211.76.142", "esg360-prod", "34.2.129.3", "cp26pt1.example"}


def test_only_a_machine_we_monitor_can_be_targeted():
    assert lt.target_problems("https://43.211.76.142/login", KNOWN) == []
    assert lt.target_problems("http://cp26pt1.example:8080/", KNOWN) == []
    assert lt.target_problems("https://example.com/", KNOWN)
    assert lt.target_problems("https://43.211.76.142.evil.com/", KNOWN)


@pytest.mark.parametrize("bad", ["", "ftp://43.211.76.142/", "43.211.76.142/login", "https://user:pw@43.211.76.142/", "javascript:alert(1)"])
def test_anything_that_is_not_a_plain_web_address_is_refused(bad):
    assert lt.target_problems(bad, KNOWN)


def test_profiles_are_capped():
    for p in lt.PROFILES.values():
        assert p["peak"] <= lt.MAX_USERS and sum(s for s, _ in p["stages"]) <= lt.MAX_SECONDS
    assert set(lt.PROFILES) == {"gentle", "push"}


def test_users_rise_and_fall_with_the_stages():
    stages = [(60, 5), (120, 10), (30, 0)]
    assert lt.users_at(0, stages) == 0
    assert lt.users_at(30, stages) == 2 or lt.users_at(30, stages) == 3
    assert lt.users_at(60, stages) == 5
    assert lt.users_at(180, stages) == 10
    assert lt.users_at(210, stages) == 0
    assert lt.users_at(999, stages) == 0


def test_a_window_is_summed_as_requests_server_errors_and_p95():
    w = lt.window([100, 200, 300, 400, 5000], [200, 200, 502, 0, 200])
    assert w == {"requests": 5, "errors": 2, "p95_ms": 5000}
    assert lt.window([], []) == {"requests": 0, "errors": 0, "p95_ms": None}


def test_each_log_line_says_what_the_detector_sees():
    ok = lt.explain({"requests": 40, "errors": 0, "p95_ms": 900}, {"normal_high": 2600, "limit_high": 5200, "state": "ok"})
    assert "under the line" in ok
    hot = lt.explain({"requests": 80, "errors": 0, "p95_ms": 6100}, {"normal_high": 2600, "limit_high": 5200, "state": "high"})
    assert "over the line" in hot and "6100" in hot.replace(",", "")
    learning = lt.explain({"requests": 10, "errors": 0, "p95_ms": 700}, {"state": "learning"})
    assert "still learning" in learning
    bad = lt.explain({"requests": 50, "errors": 15, "p95_ms": 700}, {"state": "ok"})
    assert "30%" in bad
