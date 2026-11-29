"""/api/v1/load-tests - send traffic to a monitored service from the Demo page and read what the detector sees."""
from urllib.parse import urlsplit

from fastapi import APIRouter, Request

from .. import detector, loadtest, repo
from .errors import ApiError, not_found
from .guard import current_user

router = APIRouter(prefix="/api/v1/load-tests", tags=["demo"])


def known_hosts() -> set[str]:
    """Every name and address of a machine RadarOps monitors."""
    out = set()
    for h in repo.list_hosts():
        out.add(h["name"])
        out.update(ip.split("/")[0] for ip in h.get("ip_addresses") or [])
        out.add(h["name"].replace("-", "."))     # hosts connected by address are named 43-211-76-142
    out.update(link["address"] for link in repo.ssh_links())
    for s in repo.list_services(("service", "network", "process", "external")):
        if s.get("entry_url"):
            out.add(urlsplit(s["entry_url"]).hostname or "")
    return {h for h in out if h}


async def look(service: str, since: float):
    seen = (await detector.normal_ranges("service", service)).get("p95") or {}
    incidents = [{"id": i["id"], "title": i["title"], "detected_at": i["detected_at"]}
                 for i in repo.list_incidents(limit=100) if i["entity"] == service and i["detected_at"] >= since]
    return {k: seen.get(k) for k in ("state", "normal_high", "limit_high", "value")}, incidents


@router.get("", summary="The running load test and the last few")
async def list_runs():
    return {"profiles": {k: {"label": v["label"], "peak": v["peak"]} for k, v in loadtest.PROFILES.items()},
            "runs": [loadtest.public(r) for r in loadtest.recent()]}


@router.post("", status_code=202, summary="Start a load test on a monitored service")
async def start(body: dict, request: Request):
    svc = repo.service(str(body.get("service") or ""))
    if not svc:
        raise not_found("service", body.get("service"))
    if body.get("profile") not in loadtest.PROFILES:
        raise ApiError(422, f"profile must be one of {', '.join(loadtest.PROFILES)}")
    url = str(body.get("url") or svc.get("entry_url") or "").strip()
    problems = loadtest.target_problems(url, known_hosts())
    if problems:
        raise ApiError(422, "; ".join(problems), details={"problems": problems})
    if loadtest.current():
        raise ApiError(409, "a load test is already running; stop it first")
    who = current_user(request) or {}
    return loadtest.start(svc["service_name"], url, body["profile"], who.get("name") or who.get("email") or "-", look)


@router.get("/{run_id}", summary="One load test with its log")
async def get_run(run_id: str):
    r = loadtest.get(run_id)
    if not r:
        raise not_found("load test", run_id)
    return loadtest.public(r)


@router.post("/{run_id}/stop", summary="Stop a load test")
async def stop(run_id: str):
    r = loadtest.stop(run_id)
    if not r:
        raise not_found("load test", run_id)
    return r
