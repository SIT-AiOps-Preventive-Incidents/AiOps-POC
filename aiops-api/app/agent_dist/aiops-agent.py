#!/usr/bin/env python3
"""AIOps host agent - stdlib only, Python 3.8+, macOS and Linux.

Every 15 s it measures CPU, memory, disk and load, and every 30 s the top processes,
then PUSHES them to the platform's OpenTelemetry endpoint (OTLP/HTTP JSON).
Every minute it reports what listens here; the platform answers with the ports worth tracing, and on Linux
the agent traces them with eBPF (Grafana Beyla in a container) - no code change in the apps.
Nothing listens on this machine; it only makes outbound HTTP requests.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

VERSION = "1.6.0"
DIR = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(DIR, "config.json")))
HOST, OTLP, API = CFG["host"], CFG["otlp"].rstrip("/"), CFG.get("api", "").rstrip("/")
DARWIN = platform.system() == "Darwin"
NCPU = os.cpu_count() or 1


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def cpu_pct():
    if DARWIN:
        lines = [l for l in sh(["top", "-l", "2", "-n", "0", "-s", "1"]).splitlines() if l.startswith("CPU usage")]
        m = re.search(r"([\d.]+)% idle", lines[-1]) if lines else None
        return round(100 - float(m.group(1)), 2) if m else None

    def snap():
        f = open("/proc/stat").readline().split()[1:]
        v = [int(x) for x in f]
        return v[3] + v[4], sum(v)
    i1, t1 = snap()
    time.sleep(1)
    i2, t2 = snap()
    return round(100 * (1 - (i2 - i1) / max(t2 - t1, 1)), 2)


def mem_pct():
    if DARWIN:
        total = int(sh(["sysctl", "-n", "hw.memsize"]).strip())
        out = sh(["vm_stat"])
        page = int(re.search(r"page size of (\d+)", out).group(1))

        def pages(label):
            m = re.search(label + r":\s+(\d+)", out)
            return int(m.group(1)) if m else 0
        used = (pages("Pages active") + pages("Pages wired down") + pages("Pages occupied by compressor")) * page
        return round(100 * used / total, 2)
    info = dict(l.split(":", 1) for l in open("/proc/meminfo"))
    tot = int(info["MemTotal"].split()[0])
    avail = int(info["MemAvailable"].split()[0])
    return round(100 * (1 - avail / tot), 2)


def disk_pct():
    path = "/System/Volumes/Data" if DARWIN and os.path.exists("/System/Volumes/Data") else "/"
    u = shutil.disk_usage(path)
    return round(100 * (1 - u.free / u.total), 2)


def top_processes(n=5):
    cmd = ["ps", "-Ao", "pid,pcpu,pmem,comm", "-r"] if DARWIN else ["ps", "-eo", "pid,pcpu,pmem,comm", "--sort=-pcpu"]
    rows = []
    for line in sh(cmd).splitlines()[1:n + 1]:
        parts = line.split(None, 3)
        if len(parts) == 4:
            rows.append({"pid": int(parts[0]), "cpu": float(parts[1]), "mem": float(parts[2]),
                         "name": os.path.basename(parts[3])[:60]})
    return rows


# ---------------- service discovery ----------------
def _split_addr(a):
    a = a.strip().strip("[]")
    host, _, port = a.rpartition(":")
    return host.strip("[]"), int(port) if port.isdigit() else 0


def _lsof(state):
    """macOS: full command names via lsof field output (-F)."""
    out, cur = [], {}
    for line in sh(["lsof", "+c", "0", "-nP", "-iTCP", "-sTCP:" + state, "-Fpcn"]).splitlines():
        tag, val = line[:1], line[1:]
        if tag == "p":
            cur = {"pid": int(val)}
        elif tag == "c":
            cur["process"] = val
        elif tag == "n":
            out.append({**cur, "name": val})
    return out


def _ss(args):
    """Linux: ss output; the users:(("proc",pid=1,...)) part is only present for our own processes."""
    rows = []
    for line in sh(["ss", "-H", "-tn"] + args).splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        m = re.search(r'users:\(\("([^"]+)",pid=(\d+)', line)
        rows.append({"local": parts[3], "remote": parts[4], "process": m.group(1) if m else "", "pid": int(m.group(2)) if m else None})
    return rows


def ip_addresses():
    if DARWIN:
        return sorted(set(re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", sh(["ifconfig"]))) - {"127.0.0.1"})
    return [x for x in sh(["hostname", "-I"]).split() if ":" not in x]


def inventory():
    listeners, conns = [], []
    if DARWIN:
        for r in _lsof("LISTEN"):
            _, port = _split_addr(r["name"])
            listeners.append({"process": r.get("process", ""), "pid": r.get("pid"), "port": port})
        for r in _lsof("ESTABLISHED"):
            if "->" not in r["name"]:
                continue
            loc, rem = r["name"].split("->", 1)
            _, lport = _split_addr(loc)
            rip, rport = _split_addr(rem)
            conns.append({"process": r.get("process", ""), "pid": r.get("pid"), "local_port": lport,
                          "remote_ip": rip, "remote_port": rport})
    else:
        for r in _ss(["-lp"]):
            _, port = _split_addr(r["local"])
            listeners.append({"process": r["process"], "pid": r["pid"], "port": port})
        for r in _ss(["-p", "state", "established"]):
            _, lport = _split_addr(r["local"])
            rip, rport = _split_addr(r["remote"])
            conns.append({"process": r["process"], "pid": r["pid"], "local_port": lport, "remote_ip": rip, "remote_port": rport})
    seen, uniq = set(), []
    for l in listeners:  # same process often listens on IPv4 and IPv6
        k = (l["process"], l["port"])
        if l["port"] and k not in seen:
            seen.add(k)
            uniq.append(l)
    containers = []
    for line in sh(["docker", "ps", "--format", "{{.Names}}\t{{.Image}}\t{{.Ports}}"]).splitlines():
        p = line.split("\t")
        if len(p) >= 2:
            containers.append({"name": p[0], "image": p[1], "ports": p[2] if len(p) > 2 else ""})
    details = container_details([c["name"] for c in containers])
    for c in containers:
        c.update(details.get(c["name"], {}))
    return {"ips": ip_addresses(), "listeners": uniq, "connections": conns[:500], "containers": containers,
            "interfaces": interfaces(), "neighbors": neighbors()}


# ---------------- your network: the segment this machine sits on (passive, nothing is scanned) ----------------
NET_SKIP = ("lo", "docker", "br-", "veth", "virbr", "cni", "flannel", "kube", "tun", "tap", "wg", "tailscale", "zt")
NAMES = {}


def interfaces():
    if DARWIN:
        return []
    try:
        addrs = json.loads(sh(["ip", "-j", "addr", "show"]) or "[]")
        routes = json.loads(sh(["ip", "-j", "route", "show", "default"]) or "[]")
    except ValueError:
        return []
    gw = {r.get("dev"): r.get("gateway") for r in routes}
    out = []
    for a in addrs:
        name = a.get("ifname", "")
        if name.startswith(NET_SKIP):
            continue
        for ai in a.get("addr_info") or []:
            if ai.get("family") == "inet" and ai.get("scope") == "global":
                out.append({"name": name, "cidr": f"{ai['local']}/{ai['prefixlen']}", "mac": a.get("address"),
                            "gateway": gw.get(name)})
    return out


def _name(ip):
    """Reverse DNS, cached; slow or missing answers are skipped."""
    if ip not in NAMES:
        import concurrent.futures as cf
        with cf.ThreadPoolExecutor(1) as ex:
            try:
                NAMES[ip] = ex.submit(socket.gethostbyaddr, ip).result(timeout=1)[0]
            except Exception:
                NAMES[ip] = None
    return NAMES[ip]


def neighbors():
    """What the passive watcher heard over ARP, plus the kernel's own neighbour table."""
    if DARWIN:
        return []
    seen = {}
    try:
        for ip, v in json.load(open(os.path.join(DIR, "net", "neighbors.json"))).items():
            seen[ip] = {"ip": ip, "mac": v.get("mac"), "last_seen": v.get("last_seen")}
    except (OSError, ValueError):
        pass
    try:
        for n in json.loads(sh(["ip", "-j", "neigh", "show"]) or "[]"):
            dev = n.get("dev", "")
            if n.get("lladdr") and not dev.startswith(NET_SKIP) and n.get("dst", "").count(".") == 3:
                seen.setdefault(n["dst"], {"ip": n["dst"], "mac": n["lladdr"], "last_seen": time.time()})
    except ValueError:
        pass
    new = [ip for ip in seen if ip not in NAMES][:16]
    for ip in new:
        _name(ip)
    for ip, n in seen.items():
        n["name"] = NAMES.get(ip)
    return list(seen.values())[:1000]


NETWATCH_IMAGE = CFG.get("netwatch_image", "python:3.12-alpine")
NETWATCH_NAME = "aiops-netwatch"
NETWATCH = {"state": "disabled", "error": None}


def netwatch_apply():
    """Run the passive ARP listener (CAP_NET_RAW only, 48 MB, a tenth of a CPU)."""
    if DARWIN or str(CFG.get("netwatch", "auto")).lower() in ("off", "0", "false", "no"):
        NETWATCH.update(state="disabled", error=None)
        return
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        NETWATCH.update(state="unavailable", error="Docker is not installed or this user cannot run it")
        return
    script = os.path.join(DIR, "netwatch.py")
    try:
        code = urllib.request.urlopen(f"{API}/install/netwatch.py", timeout=15).read()
        if not os.path.exists(script) or open(script, "rb").read() != code:
            with open(script, "wb") as f:
                f.write(code)
    except Exception as e:
        if not os.path.exists(script):
            NETWATCH.update(state="error", error=f"cannot download the watcher: {e}")
            return
    net = os.path.join(DIR, "net")
    os.makedirs(net, exist_ok=True)
    os.chmod(net, 0o770)  # the watcher writes here through this user's group - it has no root file rights
    digest = hashlib.sha1(open(script, "rb").read() + NETWATCH_IMAGE.encode()).hexdigest()[:12]
    cur = sh(["docker", "inspect", "-f", '{{index .Config.Labels "aiops.cfg"}} {{.State.Running}}', NETWATCH_NAME]).split()
    if cur == [digest, "true"]:
        NETWATCH.update(state="running", error=None)
        return
    sh(["docker", "rm", "-f", NETWATCH_NAME])
    r = subprocess.run(["docker", "run", "-d", "--name", NETWATCH_NAME, "--restart", "unless-stopped",
                        "--label", f"aiops.cfg={digest}", "--network=host", "--cap-drop", "ALL", "--cap-add", "NET_RAW",
                        "--group-add", str(os.getgid()),
                        "--memory", "48m", "--cpus", "0.1", "-v", f"{script}:/w/netwatch.py:ro",
                        "-v", f"{os.path.join(DIR, 'net')}:/out", NETWATCH_IMAGE, "python3", "/w/netwatch.py",
                        "/out/neighbors.json"], capture_output=True, text=True, timeout=600)
    if r.returncode == 0:
        NETWATCH.update(state="starting", error=None)
        print(f"{time.strftime('%H:%M:%S')} network watcher started (listens to ARP only)", flush=True)
    else:
        NETWATCH.update(state="error", error=(r.stderr or r.stdout).strip()[-300:])


def container_details(names):
    """Container id (to find its log file) and the NAMES of its environment variables (official images declare their
    runtime there: NODE_VERSION, JAVA_HOME ...). Values are dropped here and never leave this machine."""
    if not names:
        return {}
    out = {}
    fmt = "{{.Name}}\t{{.Id}}\t{{range .Config.Env}}{{.}}\x1f{{end}}"
    for line in sh(["docker", "inspect", "--format", fmt] + names).splitlines():
        p = line.split("\t", 2)  # an environment value may itself contain tabs
        if len(p) == 3:
            keys = sorted({kv.split("=", 1)[0] for kv in p[2].split("\x1f") if kv})
            out[p[0].lstrip("/")] = {"id": p[1], "env_keys": keys}
    return out


def push_inventory():
    if not API:
        return
    inv = inventory()
    inv["ebpf"] = EBPF
    inv["collector"] = COLLECTOR
    inv["netwatch"] = NETWATCH
    req = urllib.request.Request(f"{API}/api/v1/hosts/{HOST}/inventory", data=json.dumps(inv).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    reply = json.loads(urllib.request.urlopen(req, timeout=15).read() or b"{}")
    if reply.get("uninstall"):  # someone pressed Remove agent on the web page
        self_uninstall()
    ebpf_apply(reply.get("instrument") or [])
    collector_apply(reply.get("collector"))
    netwatch_apply()
    if reply.get("netscan"):  # operator pressed "Scan this segment": ask the watcher to do one active ARP pass
        try:
            net = os.path.join(DIR, "net")
            os.makedirs(net, exist_ok=True)
            open(os.path.join(net, "scan.request"), "w").close()
            print(f"{time.strftime('%H:%M:%S')} active segment sweep requested", flush=True)
        except OSError as e:
            print(f"could not request sweep: {e}", flush=True)


def self_uninstall():
    """Remove everything AIOps put on this machine, tell the platform, then stop. Same as uninstall.sh."""
    print(f"{time.strftime('%H:%M:%S')} removing myself (asked from the AIOps web page)", flush=True)
    sh(["docker", "rm", "-f", EBPF_NAME, COLLECTOR_NAME, NETWATCH_NAME])
    cron = sh(["crontab", "-l"])
    if "aiops-agent.py" in cron:
        keep = "".join(l + "\n" for l in cron.splitlines() if "aiops-agent.py" not in l)
        subprocess.run(["crontab", "-"], input=keep, text=True, capture_output=True)
    ak = os.path.expanduser("~/.ssh/authorized_keys")
    try:  # the key AIOps used to keep its data channel open (connected from the web page)
        lines = open(ak).read().splitlines(keepends=True)
        kept = [l for l in lines if not l.rstrip().endswith(" aiops-platform")]
        if len(kept) != len(lines):
            with open(ak, "w") as f:
                f.writelines(kept)
    except OSError:
        pass
    try:
        urllib.request.urlopen(urllib.request.Request(f"{API}/api/v1/hosts/{HOST}/uninstalled", data=b"", method="POST"),
                               timeout=15).read()
    except Exception as e:
        print(f"could not tell the platform: {e}", flush=True)
    plist = os.path.expanduser("~/Library/LaunchAgents/com.aiops.agent.plist")
    shutil.rmtree(DIR, ignore_errors=True)
    if DARWIN and os.path.exists(plist):
        os.remove(plist)
        subprocess.run(["launchctl", "remove", "com.aiops.agent"], capture_output=True)  # ends this process too
    os._exit(0)


# ---------------- logs + container metrics (OpenTelemetry Collector) ----------------
COLLECTOR_IMAGE = CFG.get("collector_image", "otel/opentelemetry-collector-contrib:0.120.0")
COLLECTOR_NAME = "aiops-otelcol"
COLLECTOR_CFG = os.path.join(DIR, "otelcol.json")
COLLECTOR = {"state": "disabled", "error": None, "version": COLLECTOR_IMAGE.rsplit(":", 1)[-1]}


def collector_apply(cfg):
    """Run the collector with the config the platform wrote for this server (which containers' logs to read)."""
    if DARWIN or not cfg:
        COLLECTOR.update(state="disabled" if DARWIN else "idle", error=None)
        return
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        COLLECTOR.update(state="unavailable", error="Docker is not installed or this user cannot run it")
        return
    api = sh(["docker", "version", "--format", "{{.Server.APIVersion}}"]).strip() or "1.44"
    cfg = cfg.replace("%OTLP%", OTLP).replace("%DOCKER_API%", api)
    digest = hashlib.sha1((cfg + COLLECTOR_IMAGE).encode()).hexdigest()[:12]
    cur = sh(["docker", "inspect", "-f", '{{index .Config.Labels "aiops.cfg"}} {{.State.Running}}', COLLECTOR_NAME]).split()
    if cur == [digest, "true"]:
        COLLECTOR.update(state="running", error=None)
        return
    with open(COLLECTOR_CFG, "w") as f:
        f.write(cfg)
    sh(["docker", "rm", "-f", COLLECTOR_NAME])
    # read-only: container log files and the Docker API for per-container stats. Capped, so on a busy production
    # machine only the collector can be killed if it grows, never the apps.
    r = subprocess.run(["docker", "run", "-d", "--name", COLLECTOR_NAME, "--restart", "unless-stopped",
                        "--label", f"aiops.cfg={digest}", "--memory", CFG.get("collector_memory", "256m"),
                        "--cpus", str(CFG.get("collector_cpus", "0.5")), "--network=host", "--user", "0:0",
                        "-v", f"{COLLECTOR_CFG}:/etc/otelcol/config.json:ro",
                        "-v", "/var/lib/docker/containers:/var/lib/docker/containers:ro",
                        "-v", "/var/run/docker.sock:/var/run/docker.sock:ro",
                        COLLECTOR_IMAGE, "--config=/etc/otelcol/config.json"],
                       capture_output=True, text=True, timeout=600)
    if r.returncode == 0:
        COLLECTOR.update(state="starting", error=None)
        print(f"{time.strftime('%H:%M:%S')} collector started (logs + container metrics)", flush=True)
    else:
        COLLECTOR.update(state="error", error=(r.stderr or r.stdout).strip()[-300:])


# ---------------- automatic tracing (eBPF) ----------------
EBPF_IMAGE = CFG.get("ebpf_image", "grafana/beyla:3.38.0")
EBPF_NAME = "aiops-ebpf"
EBPF_CFG = os.path.join(DIR, "ebpf.yml")
EBPF = {"state": "disabled", "services": [], "error": None, "version": EBPF_IMAGE.rsplit(":", 1)[-1]}


def ebpf_blocker():
    """Why automatic tracing cannot run here, or None."""
    if str(CFG.get("ebpf", "auto")).lower() in ("off", "0", "false", "no"):
        return "disabled", "turned off at install (AIOPS_EBPF=0)"
    if DARWIN:
        return "unavailable", "macOS has no eBPF - services are discovered, not traced"
    if not os.path.exists("/sys/kernel/btf/vmlinux"):
        return "unavailable", "kernel has no BTF (needs Linux 5.8+ with CONFIG_DEBUG_INFO_BTF)"
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        return "unavailable", "Docker is not installed or this user cannot run it (add the user to the docker group)"
    return None


def ebpf_config(targets):
    lines = ["# generated by aiops-agent - which ports to trace and how each service is named",
             "discovery:", "  exclude_otel_instrumented_services: true", "  instrument:"]
    for t in targets:
        lines += [f"    - open_ports: {int(t['port'])}", f"      name: {json.dumps(t['service'])}"]
        if t.get("exe"):  # two apps on the same port inside their containers: told apart by their program
            lines += [f"      exe_path: {json.dumps(t['exe'])}"]
    lines += ["ebpf:", "  context_propagation: headers",
              "otel_traces_export:", f"  endpoint: {OTLP}", ""]
    return "\n".join(lines)


def ebpf_apply(targets):
    blocked = ebpf_blocker()
    if blocked:
        EBPF.update(state=blocked[0], error=blocked[1], services=[])
        return
    if not targets:
        sh(["docker", "rm", "-f", EBPF_NAME])
        EBPF.update(state="idle", error=None, services=[])
        return
    cfg = ebpf_config(targets)
    digest = hashlib.sha1((cfg + EBPF_IMAGE).encode()).hexdigest()[:12]
    cur = sh(["docker", "inspect", "-f", '{{index .Config.Labels "aiops.cfg"}} {{.State.Running}}', EBPF_NAME]).split()
    EBPF["services"] = [t["service"] for t in targets]
    if cur == [digest, "true"]:
        EBPF.update(state="running", error=None)
        return
    with open(EBPF_CFG, "w") as f:
        f.write(cfg)
    sh(["docker", "rm", "-f", EBPF_NAME])
    r = subprocess.run(["docker", "run", "-d", "--name", EBPF_NAME, "--restart", "unless-stopped", "--label", f"aiops.cfg={digest}",
                        # capped, so on a busy production machine only the tracer is killed if it grows, never the apps
                        "--memory", CFG.get("ebpf_memory", "384m"), "--cpus", str(CFG.get("ebpf_cpus", "0.5")),
                        "--privileged", "--pid=host", "--network=host", "-v", f"{EBPF_CFG}:/config.yml:ro",
                        "-v", "/sys/fs/bpf:/sys/fs/bpf", "-e", "BEYLA_CONFIG_PATH=/config.yml",
                        "-e", f"OTEL_RESOURCE_ATTRIBUTES=host.name={HOST}", EBPF_IMAGE],
                       capture_output=True, text=True, timeout=600)
    if r.returncode == 0:
        EBPF.update(state="starting", error=None)
        print(f"{time.strftime('%H:%M:%S')} eBPF tracing {len(targets)} service(s): {', '.join(EBPF['services'])}", flush=True)
    else:
        EBPF.update(state="error", error=(r.stderr or r.stdout).strip()[-300:])


RESOURCE = {"attributes": [
    {"key": "service.name", "value": {"stringValue": "aiops-agent"}},
    {"key": "host.name", "value": {"stringValue": HOST}},
    {"key": "os.type", "value": {"stringValue": platform.system().lower()}},
    {"key": "host.arch", "value": {"stringValue": platform.machine()}},
    {"key": "aiops.agent.version", "value": {"stringValue": VERSION}},
]}


def post(path, body):
    req = urllib.request.Request(OTLP + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10).read()


def push_metrics(values):
    now = str(time.time_ns())
    metrics = [{"name": "aiops.host." + k, "gauge": {"dataPoints": [{"asDouble": float(v), "timeUnixNano": now}]}}
               for k, v in values.items() if v is not None]
    post("/v1/metrics", {"resourceMetrics": [{"resource": RESOURCE, "scopeMetrics": [
        {"scope": {"name": "aiops-agent", "version": VERSION}, "metrics": metrics}]}]})


def push_log(body):
    post("/v1/logs", {"resourceLogs": [{"resource": RESOURCE, "scopeLogs": [{"scope": {"name": "aiops-agent"},
        "logRecords": [{"timeUnixNano": str(time.time_ns()), "severityText": "INFO",
                        "body": {"stringValue": json.dumps(body)}}]}]}]})


# ---------------- fixes approved on the web page ----------------
ORDER_ACTIONS = ("start", "restart")
ORDER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def _api(method, path, body=None):
    req = urllib.request.Request(f"{API}{path}", method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    raw = urllib.request.urlopen(req, timeout=15).read()
    return json.loads(raw) if raw else {}


def run_orders():
    """Ask the platform for approved fixes and run them. Only docker start / restart of a container this machine
    runs: the platform checks the same rule, this is the second check, on the machine itself."""
    if not API or DARWIN:
        return
    orders = (_api("GET", f"/api/v1/hosts/{HOST}/orders") or {}).get("orders") or []
    if not orders:
        return
    mine = set(sh(["docker", "ps", "-a", "--format", "{{.Names}}"]).split())
    results = []
    for o in orders:
        act, name = o.get("action"), o.get("container") or ""
        if act not in ORDER_ACTIONS or not ORDER_NAME.fullmatch(name) or name not in mine:
            results.append({"id": o.get("id"), "ok": False, "output": "refused by the agent: not an allowed order"})
            continue
        r = subprocess.run(["docker", act, name], capture_output=True, text=True, timeout=90)
        results.append({"id": o.get("id"), "ok": r.returncode == 0, "output": (r.stdout or r.stderr).strip()[-200:]})
        print(f"{time.strftime('%H:%M:%S')} order {act} {name}: {'ok' if r.returncode == 0 else 'failed'}", flush=True)
    _api("POST", f"/api/v1/hosts/{HOST}/orders", {"results": results})


def main():
    print(f"aiops-agent {VERSION} -> {OTLP} as {HOST}", flush=True)
    tick = 0
    while True:
        try:
            vals = {"cpu.utilization": cpu_pct(), "memory.utilization": mem_pct(), "disk.utilization": disk_pct(),
                    "load1": round(os.getloadavg()[0], 2), "cpu.count": NCPU, "up": 1}
            push_metrics(vals)
            if tick % 2 == 0:
                push_log({"type": "top_processes", "host": HOST, "processes": top_processes()})
            if tick % 4 == 0:  # every minute: what runs here and who it talks to
                push_inventory()
            run_orders()     # every 15 s: a fix someone approved on the web page
        except Exception as e:  # keep running through network blips (e.g. laptop leaves the VPN)
            print(f"{time.strftime('%H:%M:%S')} push failed: {e}", file=sys.stderr, flush=True)
        tick += 1
        time.sleep(15)


if __name__ == "__main__":
    main()
