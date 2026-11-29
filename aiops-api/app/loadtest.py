"""Load test from the Demo page: send traffic to a service we monitor and log, every 10 seconds, what was sent and what
the detector sees - so a person can show how an incident is found.

Only a machine RadarOps already monitors can be targeted, at most MAX_USERS simulated users for MAX_SECONDS, one run at
a time. Each simulated user asks for the address, waits for the answer, waits a second, and asks again.
"""
from __future__ import annotations

import asyncio
import math
import time
import uuid
from urllib.parse import urlsplit

import httpx

MAX_USERS = 30
MAX_SECONDS = 600
TICK_S = 10
PROFILES = {
    "gentle": {"label": "Gentle, 10 users for 3 minutes", "peak": 10, "stages": [(60, 5), (90, 10), (30, 0)]},
    "push": {"label": "Push, 30 users for 6 minutes", "peak": 30, "stages": [(60, 5), (240, 30), (60, 0)]},
}
_runs: dict[str, dict] = {}


# ---------------- pure ----------------
def target_problems(url: str, known_hosts: set[str]) -> list[str]:
    try:
        u = urlsplit((url or "").strip())
    except ValueError:
        return ["not a web address"]
    if u.scheme not in ("http", "https") or not u.hostname:
        return ["give an http:// or https:// address"]
    if u.username or u.password:
        return ["no user name or password in the address"]
    if u.hostname.lower() not in {h.lower() for h in known_hosts}:
        return [f"{u.hostname} is not a machine RadarOps monitors"]
    return []


def users_at(t: float, stages: list[tuple[int, int]]) -> int:
    """Simulated users at second t: each stage moves linearly from the last target to its own."""
    start, prev = 0, 0
    for dur, target in stages:
        if t < start + dur:
            return round(prev + (target - prev) * (t - start) / dur)
        start, prev = start + dur, target
    return 0


def window(durations_ms: list[float], statuses: list[int]) -> dict:
    d = sorted(durations_ms)
    return {"requests": len(statuses), "errors": sum(1 for s in statuses if s == 0 or s >= 500),
            "p95_ms": round(d[max(0, math.ceil(len(d) * 0.95) - 1)]) if d else None}


def explain(w: dict, seen: dict | None) -> str:
    """One sentence a person can read out: what we sent and what the detector makes of it."""
    seen = seen or {}
    parts = []
    if w["requests"] and w["errors"] / w["requests"] >= 0.2:
        parts.append(f"{round(100 * w['errors'] / w['requests'])}% of requests failed, the safety limit is 20%")
    if seen.get("state") == "learning":
        parts.append("the detector is still learning this service, so only safety limits apply")
    elif seen.get("limit_high") and w["p95_ms"] is not None:
        side = "over the line" if w["p95_ms"] > seen["limit_high"] else "under the line"
        parts.append(f"p95 {w['p95_ms']:,} ms is {side} of {round(seen['limit_high']):,} ms (normal up to {round(seen.get('normal_high') or 0):,} ms)")
    return "; ".join(parts) or "no answer measured yet"


# ---------------- the run ----------------
def current() -> dict | None:
    return next((r for r in _runs.values() if r["state"] == "running"), None)


def get(run_id: str) -> dict | None:
    return _runs.get(run_id)


def recent() -> list[dict]:
    return sorted(_runs.values(), key=lambda r: -r["started_at"])[:5]


def start(service: str, url: str, profile: str, who: str, look) -> dict:
    """look(service, since) -> (what the detector sees, incidents opened since `since`), awaited every tick."""
    p = PROFILES[profile]
    run = {"id": uuid.uuid4().hex[:10], "service": service, "url": url, "profile": profile, "label": p["label"],
           "started_by": who, "started_at": time.time(), "state": "running", "log": [], "incidents": [],
           "totals": {"requests": 0, "errors": 0}}
    _runs[run["id"]] = run
    for k in list(_runs)[:-10]:
        _runs.pop(k, None)
    run["_task"] = asyncio.create_task(_run(run, p["stages"], look))
    return public(run)


def stop(run_id: str) -> dict | None:
    r = _runs.get(run_id)
    if r and r["state"] == "running":
        r["state"] = "stopped"
    return public(r) if r else None


def public(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


async def _user(client: httpx.AsyncClient, url: str, run: dict, me: int, durations: list, statuses: list):
    while run["state"] == "running" and me < run["_users"]:
        t0 = time.perf_counter()
        try:
            r = await client.get(url)
            statuses.append(r.status_code)
        except Exception:
            statuses.append(0)
        durations.append((time.perf_counter() - t0) * 1000)
        await asyncio.sleep(1)


async def _run(run: dict, stages: list[tuple[int, int]], look):
    total = sum(d for d, _ in stages)
    durations, statuses, tasks = [], [], []
    run["_users"] = 0
    async with httpx.AsyncClient(timeout=20, verify=False, follow_redirects=True,
                                 headers={"User-Agent": "RadarOps-load-test"}) as client:
        t0 = time.time()
        next_tick = t0 + TICK_S
        try:
            while run["state"] == "running":
                t = time.time() - t0
                if t >= total:
                    run["state"] = "done"
                    break
                run["_users"] = users_at(t, stages)
                tasks = [x for x in tasks if not x.done()]
                while len(tasks) < run["_users"]:
                    tasks.append(asyncio.create_task(_user(client, run["url"], run, len(tasks), durations, statuses)))
                if time.time() >= next_tick:
                    next_tick += TICK_S
                    w = window(durations, statuses)
                    durations.clear(); statuses.clear()
                    run["totals"]["requests"] += w["requests"]; run["totals"]["errors"] += w["errors"]
                    try:
                        seen, incidents = await look(run["service"], run["started_at"])
                    except Exception:
                        seen, incidents = None, []
                    for i in incidents:
                        if i["id"] not in {x["id"] for x in run["incidents"]}:
                            run["incidents"].append(i)
                    run["log"].append({"ts": time.time(), "users": run["_users"], **w, "seen": seen, "note": explain(w, seen)})
                await asyncio.sleep(0.5)
        finally:
            run["_users"] = 0
            await asyncio.gather(*tasks, return_exceptions=True)
