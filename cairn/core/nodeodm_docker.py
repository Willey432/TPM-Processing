"""NodeODM in Docker on the server (what processing_server.bat does, for the Server app).

Same container name, token file and settings as processing_server.bat, so either can start it and the
other finds it: one survey at a time, the NVIDIA GPU when there is one, finished tasks kept 14 days.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import uuid

from .serverhost import CONTAINER, PORT

KEEP_MIN = 20160
IMAGE = "opendronemap/nodeodm"


def _run(cmd, timeout=60.0) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def token_file() -> str:
    return os.path.join(os.path.expanduser("~"), "TPM Processing Server", "token.txt")


def token() -> str:
    p = token_file()
    try:
        with open(p, encoding="utf-8-sig") as f:
            t = f.read().strip()
        if t:
            return t
    except OSError:
        pass
    os.makedirs(os.path.dirname(p), exist_ok=True)
    t = uuid.uuid4().hex
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)
    return t


def docker_state() -> str:
    """"missing", "off" (installed, not running) or "ok"."""
    if not shutil.which("docker"):
        return "missing"
    return "ok" if _run(["docker", "info"], 30)[0] == 0 else "off"


def running_image() -> str:
    code, out = _run(["docker", "ps", "--filter", f"name=^{CONTAINER}$", "--format", "{{.Image}}"], 20)
    return out.strip() if code == 0 else ""


def start(gpu: bool | None = None, pull: bool = False, log=print) -> str:
    """Start (or restart) NodeODM. Returns the image it runs."""
    tok = token()
    if gpu is None:
        gpu = bool(shutil.which("nvidia-smi"))
    tries = [("opendronemap/nodeodm:gpu", ["--gpus", "all"])] if gpu else []
    tries.append((IMAGE, []))
    for image, gpu_args in tries:
        if pull:
            log(f"Downloading the newest {image} …")
            _run(["docker", "pull", image], 3600)
        _run(["docker", "rm", "-f", CONTAINER], 60)
        log(f"Starting {image} (the first time it downloads several GB) …")
        code, out = _run(["docker", "run", "-d", "--name", CONTAINER, "--restart", "unless-stopped", *gpu_args,
                          "-p", f"{PORT}:3000", "-v", "tpm-nodeodm-data:/var/www/data",
                          "-v", "tpm-nodeodm-tmp:/var/www/tmp", image, "--token", tok,
                          "--parallel_queue_processing", "1", "--cleanup_tasks_after", str(KEEP_MIN),
                          "--cleanup_uploads_after", str(KEEP_MIN)], 3600)
        if code == 0:
            return image
        log(out.strip()[-400:])
    raise RuntimeError("Processing (NodeODM) did not start in Docker. Is Docker Desktop running?")


def answers(timeout: float = 20.0) -> bool:
    """NodeODM answers on its port: it is running, however slow Docker's own commands are just now."""
    import urllib.error
    import urllib.request
    from .serverhost import LOCAL_URL
    try:
        with urllib.request.urlopen(f"{LOCAL_URL}/info", timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True                       # (it answered: only the token was missing)
    except Exception:  # noqa: BLE001  (refused, timed out: not running, or too busy to say)
        return False


def container_state() -> str:
    """"running", "stopped", "missing" (no container yet) or "unknown" (Docker didn't answer in time)."""
    code, out = _run(["docker", "ps", "-a", "--filter", f"name=^{CONTAINER}$", "--format", "{{.State}}"], 90)
    if code != 0:
        return "unknown"
    st = out.strip().splitlines()[0].strip().lower() if out.strip() else ""
    if not st:
        return "missing"
    return "running" if st in ("running", "restarting") else "stopped"


def ensure(log=print, answers=answers, docker_state=docker_state, container_state=container_state) -> str:
    """Make sure NodeODM is running; start it if not. Returns a short status sentence.

    Run every few minutes while surveys process, so it must never stop a run: the last steps of a big survey
    (elevation surface, photo map) load the PC so much that Docker's own commands can take a minute to
    answer. A container that is there is never removed here (that killed the run, which then started over
    on the server); a stopped one is started again with its tasks, and only a missing one is made anew."""
    if answers():
        return "Processing is running."
    st = docker_state()
    if st == "missing":
        return "Docker Desktop is not installed: processing can't run until it is (docker.com)."
    if st == "off":
        return "Docker Desktop is not running or not answering: start it (and set it to start when you sign in)."
    c = container_state()
    if c in ("running", "unknown"):
        return "Processing is running (busy: it is slow to answer just now)."
    if c == "stopped":
        log("Starting processing again …")
        code, out = _run(["docker", "start", CONTAINER], 300)
        if code == 0:
            return "Processing is running (started again)."
        log(out.strip()[-400:])
        return "Processing (NodeODM) is stopped and did not start again: use Restart processing in the menu."
    img = start(log=log)
    return f"Processing is running ({img})."
