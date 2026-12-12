"""Update the processing server from another device (the laptop's app, or a phone's browser).

The update zip (TPM_Processing_update_N.zip: its root is the program's folder) is sent to the server's
web app. The server waits until nothing of its own is busy (photos being sent from a phone, results
being brought into the library), keeps a copy of every file the update replaces, unpacks the update,
then hands over to a small watchdog script and quits. The watchdog starts the server again and checks
that the new version answers; if it does not within a few minutes, it puts the old files back and starts
the old version, so a bad update can't leave a server you are far away from unreachable.

Processing already running in NodeODM (Docker) is not touched: it carries on through the restart.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile

DIR = ".tpm-update"
MAX_ZIP = 300 * 1024 * 1024
VERSION_RE = re.compile(r'__version__\s*=\s*["\']([^"\']+)["\']')


def program_dir() -> str:
    """The folder holding the cairn package (setup_windows.bat's folder on the server)."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _safe_member(name: str) -> bool:
    n = name.replace("\\", "/")
    return bool(n) and not n.startswith("/") and ":" not in n and ".." not in n.split("/")


def zip_version(path: str) -> str:
    """The version inside an update zip; ValueError if it is not a TPM Processing update."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            bad = [n for n in names if not _safe_member(n)]
            if bad:
                raise ValueError(f"The update has a file outside the program's folder: {bad[0]}")
            if "cairn/__init__.py" not in names:
                raise ValueError("That is not a TPM Processing update (pick TPM_Processing_update_….zip).")
            m = VERSION_RE.search(z.read("cairn/__init__.py").decode("utf-8", "replace"))
            if z.testzip() is not None:
                raise ValueError("The update file is damaged. Download it again.")
    except zipfile.BadZipFile:
        raise ValueError("That is not a zip file (pick TPM_Processing_update_….zip).") from None
    if not m:
        raise ValueError("The update has no version number.")
    return m.group(1)


def _vkey(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v))


def last_result(prog: str = "") -> dict:
    try:
        with open(os.path.join(prog or program_dir(), DIR, "last.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_json(path: str, d: dict):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, path)


def install_files(zip_path: str, prog: str, backup: str) -> list[str]:
    """Unpack the update over ``prog``, keeping a copy of each replaced file in ``backup``.
    Returns the files the update added (removed again on a roll back)."""
    added = []
    if os.path.isdir(backup):
        shutil.rmtree(backup)
    os.makedirs(backup)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir() or not _safe_member(info.filename):
                continue
            rel = info.filename.replace("\\", "/")
            dest = os.path.join(prog, *rel.split("/"))
            if os.path.isfile(dest):
                keep = os.path.join(backup, *rel.split("/"))
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.copy2(dest, keep)
            else:
                added.append(rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".tpm-new"
            with z.open(info) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            os.replace(tmp, dest)
    # stale compiled files of the old version
    for base, dirs, _files in os.walk(os.path.join(prog, "cairn")):
        if "__pycache__" in dirs:
            shutil.rmtree(os.path.join(base, "__pycache__"), ignore_errors=True)
    _write_json(os.path.join(backup, "..", "added.json"), {"added": added})
    return added


def restore_files(prog: str, backup: str, added: list[str]):
    """Put the old version back (the watchdog does the same in its own copy of this)."""
    for rel in added:
        try:
            os.remove(os.path.join(prog, *rel.split("/")))
        except OSError:
            pass
    for base, _dirs, files in os.walk(backup):
        for fn in files:
            src = os.path.join(base, fn)
            dest = os.path.join(prog, os.path.relpath(src, backup))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(src, dest)


def _digest(path: str) -> str:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def _console_python(exe: str) -> str:
    """python.exe next to pythonw.exe (pip wants a console one)."""
    d, b = os.path.split(exe)
    if b.lower() == "pythonw.exe" and os.path.isfile(os.path.join(d, "python.exe")):
        return os.path.join(d, "python.exe")
    return exe


# The watchdog: plain Python with nothing imported from the program (whose files it may put back).
WATCHDOG = r'''
import json, os, shutil, subprocess, sys, time, urllib.request
cfg = json.load(open(sys.argv[1], encoding="utf-8"))
prog, port, want = cfg["prog"], cfg["port"], cfg["version"]
DET = (0x00000008 | 0x00000200) if os.name == "nt" else 0

def hello():
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/hello" % port, timeout=3) as r:
            return json.load(r).get("version", "")
    except Exception:
        return None

def launch():
    return subprocess.Popen(cfg["cmd"], cwd=prog, creationflags=DET, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def write(ok, msg):
    d = {"ok": ok, "version": want if ok else cfg["old"], "tried": want, "from": cfg["old"],
         "message": msg, "t": time.time(), "who": cfg.get("who", "")}
    p = os.path.join(prog, ".tpm-update", "last.json")
    open(p + ".tmp", "w", encoding="utf-8").write(json.dumps(d))
    os.replace(p + ".tmp", p)

t0 = time.time()
while hello() is not None and time.time() - t0 < 90:      # the old server closing
    time.sleep(1)
child = launch()
t0 = time.time()
ok = False
while time.time() - t0 < cfg.get("wait", 180):
    if hello() == want:
        ok = True
        break
    if child.poll() is not None and time.time() - t0 > 10:
        break                                              # it crashed
    time.sleep(2)
if ok:
    write(True, "Updated to %s." % want)
    sys.exit(0)
try:
    child.kill()
except Exception:
    pass
time.sleep(2)
for rel in cfg["added"]:
    try:
        os.remove(os.path.join(prog, *rel.split("/")))
    except OSError:
        pass
b = cfg["backup"]
for base, dirs, files in os.walk(b):
    for fn in files:
        src = os.path.join(base, fn)
        dest = os.path.join(prog, os.path.relpath(src, b))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(src, dest)
for base, dirs, files in os.walk(os.path.join(prog, "cairn")):
    if "__pycache__" in dirs:
        shutil.rmtree(os.path.join(base, "__pycache__"), ignore_errors=True)
launch()
write(False, "Version %s did not start on the server, so it went back to %s." % (want, cfg["old"]))
'''


class Updater:
    """On the server: takes an update, waits for a quiet moment, installs it and restarts."""

    def __init__(self, prog: str = "", busy_fn=None, port: int = 8765, can_restart: bool = True,
                 exit_fn=None, launch_fn=None, poll_s: float = 15.0):
        from .. import __version__
        self.prog = prog or program_dir()
        self.dir = os.path.join(self.prog, DIR)
        self.busy_fn = busy_fn or (lambda: "")
        self.port = port
        self.can_restart = can_restart
        self.exit_fn = exit_fn or (lambda: os._exit(0))
        self.launch_fn = launch_fn or self._launch_watchdog
        self.poll_s = poll_s
        self.version = __version__
        self.lock = threading.Lock()
        self.state = {"state": "idle", "message": "", "progress": 0}
        self._thread = None

    # ---- what the devices see
    def status(self) -> dict:
        with self.lock:
            s = dict(self.state)
        s["version"] = self.version
        last = last_result(self.prog)
        if last:
            s["last"] = last
        if getattr(sys, "frozen", False):
            s["can_update"] = False
            s["why"] = ("This server runs the installed program: update it with the new installer on the "
                        "server itself (or over Chrome Remote Desktop).")
        elif not self.can_restart:
            s["can_update"] = False
            s["why"] = ("The server's library is being served by the TPM Processing window on it, not in the "
                        "background: run processing_server.bat on the server once, then updates can be sent.")
        else:
            s["can_update"] = True
        return s

    def _set(self, state, message="", progress=0):
        with self.lock:
            self.state = {"state": state, "message": message, "progress": progress, "t": time.time()}

    def busy(self) -> bool:
        with self.lock:
            return self.state["state"] in ("waiting", "installing", "restarting")

    # ---- receiving
    def receive(self, stream, length: int, who: str = "") -> dict:
        st = self.status()
        if not st["can_update"]:
            raise ValueError(st["why"])
        if self.busy():
            raise ValueError("An update is already being installed on the server.")
        if length <= 0 or length > MAX_ZIP:
            raise ValueError("That file is not an update (too big or empty).")
        os.makedirs(self.dir, exist_ok=True)
        part = os.path.join(self.dir, "incoming.zip.part")
        got = 0
        with open(part, "wb") as f:
            while got < length:
                b = stream.read(min(1 << 20, length - got))
                if not b:
                    break
                f.write(b)
                got += len(b)
        if got != length:
            os.remove(part)
            raise ValueError("The update came in incomplete. Try again.")
        try:
            new = zip_version(part)
        except ValueError:
            os.remove(part)
            raise
        path = os.path.join(self.dir, "incoming.zip")
        os.replace(part, path)
        self.start(path, new, who)
        return self.status()

    def start(self, path: str, new: str, who: str = ""):
        self._set("waiting", f"Version {new} received. Waiting for the server to be free…", 5)
        self._thread = threading.Thread(target=self._run, args=(path, new, who), daemon=True, name="tpm-update")
        self._thread.start()

    # ---- installing
    def _run(self, path: str, new: str, who: str):
        try:
            while True:
                why = self.busy_fn()
                if not why:
                    break
                self._set("waiting", f"Version {new} received. Waiting until {why} finishes…", 5)
                time.sleep(self.poll_s)
            self.install(path, new, who)
        except Exception as exc:  # noqa: BLE001
            self._set("failed", f"The update was not installed: {exc}. The server still runs {self.version}.")

    def install(self, path: str, new: str, who: str = ""):
        self._set("installing", f"Installing version {new}…", 30)
        backup = os.path.join(self.dir, "backup")
        req = os.path.join(self.prog, "requirements.txt")
        req_before = _digest(req)
        added = install_files(path, self.prog, backup)
        if os.path.isfile(req) and _digest(req) != req_before:
            self._set("installing", "Installing the new parts it needs (a few minutes)…", 50)
            r = subprocess.run([_console_python(sys.executable), "-m", "pip", "install", "-q", "-r", req],
                               cwd=self.prog, capture_output=True, text=True, timeout=1800,
                               creationflags=0x08000000 if os.name == "nt" else 0)
            if r.returncode != 0:
                restore_files(self.prog, backup, added)
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
                raise RuntimeError(f"its new parts could not be installed ({tail[0]})")
        self._set("restarting", f"Restarting the server with version {new} (about a minute)…", 80)
        cfg = {"prog": self.prog, "port": self.port, "version": new, "old": self.version, "who": who,
               "backup": backup, "added": added, "cmd": [sys.executable, "-m", "cairn"] + _web_args()}
        _write_json(os.path.join(self.dir, "watch.json"), cfg)
        with open(os.path.join(self.dir, "watch.py"), "w", encoding="utf-8") as f:
            f.write(WATCHDOG)
        try:
            os.remove(path)
        except OSError:
            pass
        self.launch_fn()
        time.sleep(1.5)                       # let the devices hear "restarting"
        self.exit_fn()

    def _launch_watchdog(self):
        det = (0x00000008 | 0x00000200) if os.name == "nt" else 0
        subprocess.Popen([sys.executable, "-I", os.path.join(self.dir, "watch.py"),
                          os.path.join(self.dir, "watch.json")], cwd=self.dir, creationflags=det,
                         close_fds=True, start_new_session=os.name != "nt",
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _web_args() -> list[str]:
    """This server's own command line after "-m cairn" (--web, --root …, --background)."""
    args = list(sys.argv[1:])
    if "--web" not in args:
        args = ["--web", "--background"] + args
    return args
