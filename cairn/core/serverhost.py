"""This computer as the processing server: find the local NodeODM, its real token and address,
and list the jobs it has been sent (from this computer or any other). Qt-free."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass

CONTAINER = "tpm-nodeodm"
PORT = 3000
LOCAL_URL = f"http://localhost:{PORT}"
SENDER_MARK = " · from "            # task names are "<site> <date> · from <computer>"

STATUS = {10: "waiting", 20: "running", 30: "failed", 40: "finished", 50: "cancelled"}


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    """A command's output ('' if it is missing or fails); no console window flashes on Windows."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def token_from_args(args) -> str:
    """The value after --token in the container's arguments."""
    try:
        a = list(args)
        return str(a[a.index("--token") + 1]).strip()
    except (ValueError, IndexError, TypeError):
        return ""


def token_file() -> str:
    return os.path.join(os.path.expanduser("~"), "TPM Processing Server", "token.txt")


_cache: dict = {}


def _cached(key, fn, ttl=60.0):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    _cache[key] = (time.time(), v)
    return v


def local_token() -> str:
    """The token the running server really uses (from Docker), else the one processing_server.bat saved."""
    return _cached("token", _local_token, ttl=20.0)


def _local_token() -> str:
    out = _run(["docker", "inspect", CONTAINER, "--format", "{{json .Args}}"])
    if out:
        try:
            t = token_from_args(json.loads(out))
            if t:
                return t
        except ValueError:
            pass
    try:
        with open(token_file(), encoding="utf-8-sig", errors="replace") as f:
            return "".join(f.read().split())
    except OSError:
        return ""


def uses_gpu() -> bool | None:
    """Whether the running server was started with the NVIDIA GPU (None if it isn't running)."""
    def look():
        out = _run(["docker", "inspect", CONTAINER, "--format",
                    "{{.Config.Image}}|{{json .HostConfig.DeviceRequests}}"])
        if not out:
            return None
        image, _, dev = out.partition("|")
        return image.endswith(":gpu") and "gpu" in dev.lower()
    return _cached("gpu", look, ttl=60.0)


def tailscale_ip() -> str:
    return _cached("ts", _tailscale_ip, ttl=300.0)


def _tailscale_ip() -> str:
    exe = "tailscale"
    win = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")
    if sys.platform == "win32" and os.path.exists(win):
        exe = win
    out = _run([exe, "ip", "-4"], timeout=5)
    return out.splitlines()[0].strip() if out else ""


def _own_names() -> set[str]:
    names = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
    try:
        h = socket.gethostname()
        names.add(h.lower())
        names.update(socket.gethostbyname_ex(h)[2])
    except OSError:
        pass
    ip = tailscale_ip()
    if ip:
        names.add(ip)
    return names


def is_this_computer(url: str) -> bool:
    """True when a server address points at this computer (localhost, its name, its LAN or Tailscale address)."""
    from urllib.parse import urlparse
    u = url.strip()
    if "://" not in u:
        u = "http://" + u
    host = (urlparse(u).hostname or "").lower()
    if not host:
        return False
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    return host in _cached("names", _own_names, ttl=300.0)


def addresses() -> list[tuple[str, str]]:
    """(address for the other computers, when to use it)."""
    out = [(f"http://{socket.gethostname()}:{PORT}", "at the office, on the same network")]
    ip = tailscale_ip()
    if ip:
        out.append((f"http://{ip}:{PORT}", "from anywhere, with Tailscale"))
    return out


def task_name(site: str, day: str, key: str = "") -> str:
    """What a laptop names the task it sends, so the server can show who sent it (and, with ``key``, which
    survey of the library it is for: core/collect)."""
    from .collect import tag
    return f"{tag(f'{site} {day}', key)}{SENDER_MARK}{socket.gethostname()}"


def split_name(name: str) -> tuple[str, str]:
    """'Eagle Pass 2026-12-09 · from LAPTOP' -> ('Eagle Pass 2026-12-09', 'LAPTOP')."""
    name = name or ""
    if SENDER_MARK in name:
        a, b = name.rsplit(SENDER_MARK, 1)
        return a.strip(), b.strip()
    return name.strip(), ""


@dataclass
class ServerJob:
    uuid: str
    name: str
    sender: str
    status: str
    progress: float
    images: int
    created: float            # epoch seconds
    run_s: float              # processing time so far
    error: str = ""
    preset: str = ""          # the quality setting it runs at (from its pc-quality), "" if not told
    key: str = ""             # the survey it is for (its folder in the projects library), "" if not told

    @property
    def active(self) -> bool:
        return self.status in ("waiting", "running")


def job_from_info(info: dict) -> ServerJob:
    st = info.get("status") or {}
    code = st.get("code") if isinstance(st, dict) else st
    from .collect import split_key
    name, sender = split_name(str(info.get("name") or ""))
    name, key = split_key(name)
    created = info.get("dateCreated") or 0
    created = float(created) / (1000.0 if created and float(created) > 1e11 else 1.0)
    run = info.get("processingTime") or 0
    run_s = float(run) / 1000.0 if run and float(run) > 0 else 0.0
    return ServerJob(uuid=str(info.get("uuid") or ""), name=name or "(no name)", sender=sender,
                     status=STATUS.get(code, "unknown"), progress=float(info.get("progress") or 0),
                     images=int(info.get("imagesCount") or 0), created=created, run_s=run_s,
                     error=str(st.get("errorMessage") or "") if isinstance(st, dict) else "",
                     preset=_preset_of(info), key=key)


def _preset_of(info: dict) -> str:
    from .workload import PC_QUALITY_PRESET
    for o in info.get("options") or []:
        if isinstance(o, dict) and o.get("name") == "pc-quality":
            return PC_QUALITY_PRESET.get(str(o.get("value")), "")
    return ""


def list_jobs(client) -> list[ServerJob]:
    """Every task on the server: running first, then waiting (in order), then the rest, newest first."""
    uuids = client.task_list()
    jobs = []
    for u in uuids:
        try:
            jobs.append(job_from_info(client.task_info(u)))
        except Exception:  # noqa: BLE001  (a task removed while we were reading the list)
            continue
    order = {"running": 0, "waiting": 1}
    jobs.sort(key=lambda j: (order.get(j.status, 2), j.created if j.status == "waiting" else -j.created))
    return jobs


def summary(jobs: list[ServerJob]) -> str:
    run = sum(j.status == "running" for j in jobs)
    wait = sum(j.status == "waiting" for j in jobs)
    if not run and not wait:
        return "idle — no jobs running"
    parts = []
    if run:
        parts.append(f"{run} running")
    if wait:
        parts.append(f"{wait} waiting")
    return ", ".join(parts)


def duration(s: float) -> str:
    s = int(max(0, s))
    if s < 60:
        return f"{s} s"
    m = s // 60
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60:02d} min"


def age(t: float, now: float | None = None) -> str:
    if not t:
        return ""
    d = (now or time.time()) - t
    if d < 90:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return time.strftime("%b %d", time.localtime(t))


def server_script() -> str:
    """processing_server.bat in the app folder ('' when it isn't there, e.g. not on Windows)."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    app = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else here   # (the installed program)
    for p in (os.path.join(app, "processing_server.bat"), os.path.join(here, "processing_server.bat"),
              os.path.join(os.getcwd(), "processing_server.bat")):
        if os.path.exists(p):
            return p
    return ""


def start_server() -> bool:
    """Open processing_server.bat in its own window (Windows)."""
    bat = server_script()
    if not bat or sys.platform != "win32":
        return False
    subprocess.Popen(["cmd", "/c", "start", "TPM Processing server", "cmd", "/k", bat],
                     cwd=os.path.dirname(bat))
    return True
