"""The detector reads up to 8 days of history one day at a time, so one heavy query cannot take Prometheus down,
and a day that fails leaves the other days to learn from."""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import detector  # noqa: E402

NOW = 1_800_000_000.0


def test_eight_days_are_eight_one_day_pieces_back_to_back():
    pieces = detector.day_pieces(NOW, 8 * 24 * 60)
    assert len(pieces) == 8
    assert pieces[0][0] == NOW - 8 * 86400 and pieces[-1][1] == NOW
    assert all(a[1] == b[0] for a, b in zip(pieces, pieces[1:]))


def test_a_short_history_is_one_piece():
    assert detector.day_pieces(NOW, 60) == [(NOW - 3600, NOW)]


def test_a_failing_day_does_not_lose_the_others(monkeypatch):
    calls = []

    async def fake_range(expr, start, end, step):
        calls.append((start, end))
        if len(calls) == 3:
            return []                                    # Prometheus gave up on this day
        return [{"points": [[start + 300, 1.0], [end - 300, None]]}]
    monkeypatch.setattr(detector.tm, "prom_range_at", fake_range, raising=False)
    pts = asyncio.run(detector.history("expr", NOW, 8 * 24 * 60))
    assert len(calls) == 8 and len(pts) == 7 and all(v == 1.0 for _, v in pts)
