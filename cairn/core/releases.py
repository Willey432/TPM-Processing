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
MAC_ASSET = "TPM-Processing-Mac-"            # TPM-Processing-Mac-<version>-arm64.dmg / -x86_64.dmg
IS_MAC = sys.platform == "darwin"


def mac_arch() -> str:
    import platform
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "x86_64"
CHECK_EVERY_S = 6 * 3600


def installed() -> bool:
    """Running as an installed app (not from the program's source folder)."""
    return bool(getattr(sys, "frozen", False))


def _dir() -> str:
    if IS_MAC:
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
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


def latest(kind: str = "app", token: str | None = None, repo: str = REPO, mac: bool | None = None) -> dict:
    """The newest release's installer for ``kind`` ("app" or "server"): {version, name, url, size, newest}.
    ``newest`` is the newest release's own version: newer than ``version`` when its installer for this
    computer isn't built yet (an earlier release's is given then)."""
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
    mac = IS_MAC if mac is None else mac
    if mac and kind != "server":
        prefix, ext, arch = MAC_ASSET, ".dmg", f"-{mac_arch()}"
    else:
        prefix, ext, arch = (SERVER_ASSET if kind == "server" else APP_ASSET), ".exe", ""

    def pick(rel):
        for a in rel.get("assets", []) or []:
            n = a.get("name", "")
            if n.startswith(prefix) and n.lower().endswith(ext) and (not arch or n[:-len(ext)].endswith(arch)):
                m = re.search(r"(\d+\.\d+\.\d+)", n)
                return {"version": m.group(1) if m else rel.get("tag_name", "").lstrip("v"), "name": n,
                        "url": a["url"], "size": int(a.get("size") or 0)}
        return None

    newest = str(r.json().get("tag_name") or "").lstrip("v")
    got = pick(r.json())
    if got is None:          # the newest release has no installer for this computer (yet): an earlier one
        try:
            r2 = s.get(f"{API}/repos/{repo}/releases", params={"per_page": 15}, timeout=20)
            if r2.status_code == 200:
                for rel in r2.json() or []:
                    if isinstance(rel, dict) and not rel.get("draft") and not rel.get("prerelease"):
                        got = pick(rel)
                        if got:
                            break
        except Exception:  # noqa: BLE001
            got = None
    if got is None:
        raise UpdateError(f"No release has a {prefix}…{arch}{ext} yet (GitHub may still be building it).")
    got["newest"] = newest or got["version"]
    return got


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


def mac_bundle() -> str:
    """The .app this copy runs from ('' when it isn't one)."""
    p = os.path.abspath(sys.executable)
    for _ in range(4):
        if p.endswith(".app"):
            return p
        p = os.path.dirname(p)
    return ""


MAC_SCRIPT = r"""#!/bin/bash
# TPM Processing update: waits for the app to close, swaps in the new .app, starts it again.
PID="$1"; DMG="$2"; DEST="$3"; RELAUNCH="$4"
for i in $(seq 1 300); do kill -0 "$PID" 2>/dev/null || break; sleep 1; done
MNT=$(mktemp -d /tmp/tpm-update.XXXXXX)
hdiutil attach -nobrowse -readonly -noautoopen -mountpoint "$MNT" "$DMG" || exit 1
SRC=$(ls -d "$MNT"/*.app | head -n 1)
if [ -n "$SRC" ]; then
  rm -rf "$DEST.old"
  if mv "$DEST" "$DEST.old" && ditto "$SRC" "$DEST"; then
    rm -rf "$DEST.old"
  else
    rm -rf "$DEST"; mv "$DEST.old" "$DEST"
  fi
fi
hdiutil detach "$MNT" -quiet || hdiutil detach "$MNT" -force -quiet
rmdir "$MNT" 2>/dev/null
xattr -dr com.apple.quarantine "$DEST" 2>/dev/null
[ "$RELAUNCH" = "1" ] && open "$DEST"
exit 0
"""


def _run_mac_installer(dmg: str, relaunch: bool):
    dest = mac_bundle()
    if not dest:
        raise UpdateError("This copy isn't an installed app: nothing to update.")
    script = os.path.join(os.path.dirname(dmg), "install.sh")
    with open(script, "w", encoding="utf-8") as f:
        f.write(MAC_SCRIPT)
    os.chmod(script, 0o755)
    log = open(os.path.join(os.path.dirname(dmg), "install.log"), "w")
    subprocess.Popen(["/bin/bash", script, str(os.getpid()), dmg, dest, "1" if relaunch else "0"],
                     stdout=log, stderr=log, start_new_session=True, close_fds=True)


def run_installer(setup: str, relaunch: bool = True):
    """Install silently; the installer closes this app and starts the new version when it is done
    (``relaunch=False``: when the app is being closed, it is not opened again). On a Mac: the new .app
    from the disk image takes the old one's place once this app has closed (the caller quits it)."""
    if IS_MAC or setup.lower().endswith(".dmg"):
        return _run_mac_installer(setup, relaunch)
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
        self.state = ""            # after a check: current, waiting, ready, no_token or error
        self.asked = False         # someone asked for a check that hasn't started yet
        self.checking = False
        self.got = (0, 0)          # (bytes, total) of a download under way
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()          # (the check now and then, and one asked for, never at once)

    def start(self, first_delay: float = 60.0):
        threading.Thread(target=self._loop, args=(first_delay,), daemon=True, name="tpm-autoupdate").start()

    def check_now(self):
        self.asked = True
        self._wake.set()

    def busy(self) -> bool:
        """A check (with its download) asked for or under way."""
        return self.asked or self.checking

    def _got(self, got, total):
        self.got = (got, total)

    def _loop(self, first_delay):
        self._wake.wait(first_delay)
        while not self._stop.is_set():
            self._wake.clear()
            self.check(progress=self._got)
            self._wake.wait(self.every_s)

    def check(self, progress=None) -> str:
        """One check (``progress(got, total)`` while a new version downloads). Returns a sentence for the
        person; ``state`` says what came of it."""
        with self._lock:
            self.checking, self.asked, self.got = True, False, (0, 0)
            try:
                return self._check(progress)
            finally:
                self.checking = False

    def _check(self, progress) -> str:
        where = "Mac" if IS_MAC and self.kind != "server" else "computer"
        if not get_token():
            self.state = "no_token"
            self.last = "Automatic updates are off: add a GitHub access token."
        else:
            try:
                info = latest(self.kind)
                if newer(info["version"], self.current):
                    self.on_status(f"Downloading version {info['version']}…")
                    path = download(info, progress=progress)
                    self.ready = (info, path)
                    self.state = "ready"
                    self.last = f"Version {info['version']} is ready to install."
                    self.on_ready(info, path)
                elif newer(info.get("newest", ""), self.current):
                    self.state = "waiting"
                    self.last = (f"Version {info['newest']} is out, but its installer for this {where} isn't ready "
                                 f"yet (GitHub builds it after the release; it tries again by itself). You have "
                                 f"{self.current}, the newest one for this {where} so far.")
                else:
                    self.state = "current"
                    self.last = f"You have the newest version ({self.current})."
            except Exception as exc:  # noqa: BLE001
                self.state = "error"
                self.last = f"Couldn't check for updates: {exc}"
        self.last += f" (checked {time.strftime('%H:%M')})"
        self.on_status(self.last)
        return self.last
