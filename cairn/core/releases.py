"""Updates from GitHub Releases, for the installed apps (the laptop app and the Server app).

GitHub builds both installers for every new version (.github/workflows/windows-installer.yml) and publishes
them as a release. Each installed copy checks that release now and then, downloads the installer meant for
it and runs it silently; the installer starts the app again when it is done. The repository is private, so
each device needs a read-only GitHub token once (saved in this computer's app data, never sent anywhere
but GitHub).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time

REPO = "Willey432/TPM-Processing"
API = "https://api.github.com"
APP_ASSET = "TPM-Processing-Setup-"
SERVER_ASSET = "TPM-Processing-Server-Setup-"
CHECK_EVERY_S = 6 * 3600


def installed() -> bool:
    """Running as an installed app (not from the program's source folder)."""
    return bool(getattr(sys, "frozen", False))


def _dir() -> str:
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "TPM Processing")
    os.makedirs(d, exist_ok=True)
    return d


def token_path() -> str:
    return os.path.join(_dir(), "github_token.txt")


def get_token() -> str:
    try:
        with open(token_path(), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def set_token(tok: str):
    tok = (tok or "").strip()
    p = token_path()
    if not tok:
        try:
            os.remove(p)
        except OSError:
            pass
        return
    with open(p, "w", encoding="utf-8") as f:
        f.write(tok)


def vkey(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4]) or (0,)


def newer(a: str, b: str) -> bool:
    """Is version ``a`` newer than ``b``?"""
    return vkey(a) > vkey(b)


class UpdateError(RuntimeError):
    pass


def _session(token: str):
    import requests
    s = requests.Session()
    s.headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                      "User-Agent": "TPM-Processing-updater"})
    if token:
        s.headers["Authorization"] = f"Bearer {token}"
    return s


def latest(kind: str = "app", token: str | None = None, repo: str = REPO) -> dict:
    """The newest release's installer for ``kind`` ("app" or "server"): {version, name, url, size}."""
    token = get_token() if token is None else token
    if not token:
        raise UpdateError("Add a GitHub access token first (Updates > GitHub access token…).")
    s = _session(token)
    r = s.get(f"{API}/repos/{repo}/releases/latest", timeout=20)
    if r.status_code in (401, 403):
        raise UpdateError("GitHub refused the access token: check it, or make a new one.")
    if r.status_code == 404:
        raise UpdateError("No release found (or the token can't read the repository).")
    r.raise_for_status()
    rel = r.json()
    prefix = SERVER_ASSET if kind == "server" else APP_ASSET
    for a in rel.get("assets", []):
        if a.get("name", "").startswith(prefix) and a["name"].lower().endswith(".exe"):
            m = re.search(r"(\d+\.\d+\.\d+)", a["name"])
            return {"version": m.group(1) if m else rel.get("tag_name", "").lstrip("v"), "name": a["name"],
                    "url": a["url"], "size": int(a.get("size") or 0)}
    raise UpdateError(f"The newest release has no {prefix}….exe.")


def download(info: dict, dest_dir: str = "", token: str | None = None, progress=None) -> str:
    token = get_token() if token is None else token
    dest_dir = dest_dir or os.path.join(_dir(), "updates")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, info["name"])
    if os.path.isfile(dest) and info.get("size") and os.path.getsize(dest) == info["size"]:
        return dest
    s = _session(token)
    s.headers["Accept"] = "application/octet-stream"
    part = dest + ".part"
    with s.get(info["url"], stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        got = 0
        with open(part, "wb") as f:
            for b in r.iter_content(1 << 20):
                f.write(b)
                got += len(b)
                if progress:
                    progress(got, total)
    if total and got != total:
        os.remove(part)
        raise UpdateError("The update came down incomplete. Try again.")
    os.replace(part, dest)
    return dest


def run_installer(setup: str, relaunch: bool = True):
    """Install silently; the installer closes this app and starts the new version when it is done
    (``relaunch=False``: when the app is being closed, it is not opened again)."""
    det = (0x00000008 | 0x00000200) if os.name == "nt" else 0
    subprocess.Popen([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                      "/LOG=" + os.path.join(os.path.dirname(setup), "install.log")]
                     + ([] if relaunch else ["/NORELAUNCH=1"]),
                     creationflags=det, close_fds=True)


class AutoUpdater:
    """Checks GitHub now and then. ``on_ready(info, setup_path)`` is called (from a worker thread) when a
    newer version has been downloaded; the app then installs it at a good moment (``install``)."""

    def __init__(self, kind: str, current: str, on_ready=None, on_status=None, every_s: float = CHECK_EVERY_S):
        self.kind, self.current = kind, current
        self.on_ready = on_ready or (lambda info, path: None)
        self.on_status = on_status or (lambda text: None)
        self.every_s = every_s
        self.ready: tuple | None = None
        self.last = ""
        self._stop = threading.Event()
        self._wake = threading.Event()

    def start(self, first_delay: float = 60.0):
        threading.Thread(target=self._loop, args=(first_delay,), daemon=True, name="tpm-autoupdate").start()

    def check_now(self):
        self._wake.set()

    def _loop(self, first_delay):
        self._wake.wait(first_delay)
        while not self._stop.is_set():
            self._wake.clear()
            self.check()
            self._wake.wait(self.every_s)

    def check(self) -> str:
        """One check. Returns a sentence for the person."""
        if not get_token():
            self.last = "Automatic updates are off: add a GitHub access token."
        else:
            try:
                info = latest(self.kind)
                if not newer(info["version"], self.current):
                    self.last = f"Up to date ({self.current})."
                else:
                    self.on_status(f"Downloading version {info['version']}…")
                    path = download(info)
                    self.ready = (info, path)
                    self.last = f"Version {info['version']} is ready to install."
                    self.on_ready(info, path)
            except Exception as exc:  # noqa: BLE001
                self.last = f"Couldn't check for updates: {exc}"
        self.last += f" (checked {time.strftime('%H:%M')})"
        self.on_status(self.last)
        return self.last
