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


def ensure(log=print) -> str:
    """Make sure NodeODM is running; start it if not. Returns a short status sentence."""
    st = docker_state()
    if st == "missing":
        return "Docker Desktop is not installed: processing can't run until it is (docker.com)."
    if st == "off":
        return "Docker Desktop is not running: start it (and set it to start when you sign in)."
    img = running_image()
    if not img:
        img = start(log=log)
    return f"Processing is running ({img})."
