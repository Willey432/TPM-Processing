"""One-click setup of the processing engine on this computer (Windows), with no Docker.

OpenDroneMap publishes a Windows installer with each release (``ODM_Setup_<version>.exe`` on GitHub). This
finds the latest one, downloads it (through a .part file, with progress), and runs it silently into
TPM Processing's own folder (``%LOCALAPPDATA%\\TPM Processing\\ODM``): no administrator rights needed
(Windows may still ask once, for Microsoft's Visual C++ runtime). The engine is then the "Native ODM install"
one, run through its run.bat. Qt-free."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

RELEASES_API = "https://api.github.com/repos/OpenDroneMap/ODM/releases"
ASSET_RE = re.compile(r"^ODM_Setup_.*\.exe$", re.I)
CHUNK = 1 << 20


def default_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "TPM Processing", "ODM")


def script_in(root: str) -> str:
    return os.path.join(root, "run.bat" if os.name == "nt" else "run.sh")


def is_installed(root: str) -> bool:
    return bool(root) and os.path.isfile(script_in(root))


def find_installed(extra=()) -> str:
    """An ODM install on this computer (ours, ODM's own default C:\\ODM, or one given), or ''."""
    for r in [*extra, default_dir(), "C:\\ODM"]:
        if r and is_installed(r):
            return r
    return ""


def supported() -> tuple[bool, str]:
    if sys.platform == "darwin":
        return False, ("OpenDroneMap has no Mac installer. To process on this Mac, install Docker Desktop "
                       "(docker.com) and choose the Docker engine; or send the survey to your processing server "
                       "(Processing queue), which is faster.")
    if sys.platform != "win32":
        return False, "The one-click setup is for Windows. On Linux, install Docker or build ODM."
    import platform
    if platform.machine().lower() not in ("amd64", "x86_64"):
        return False, "OpenDroneMap's Windows installer needs a 64-bit Intel or AMD processor."
    return True, ""


def pick_asset(releases) -> dict | None:
    """The newest release's Windows installer: {"version", "url", "size"} (drafts and pre-releases skipped)."""
    if isinstance(releases, dict):
        releases = [releases]
    for rel in releases or []:
        if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
            continue
        for a in rel.get("assets") or []:
            if ASSET_RE.match(str(a.get("name") or "")) and a.get("browser_download_url"):
                return {"version": str(rel.get("tag_name") or "").lstrip("v"), "url": a["browser_download_url"],
                        "size": int(a.get("size") or 0), "name": a["name"]}
    return None


def latest(session=None) -> dict:
    import requests
    s = session or requests.Session()
    r = s.get(RELEASES_API, params={"per_page": 10}, timeout=30,
              headers={"Accept": "application/vnd.github+json", "User-Agent": "TPM-Processing"})
    if r.status_code != 200:
        raise RuntimeError(f"Could not ask GitHub for OpenDroneMap's latest version (HTTP {r.status_code}). "
                           "Check the internet connection and try again.")
    hit = pick_asset(json.loads(r.text))
    if hit is None:
        raise RuntimeError("OpenDroneMap's latest releases have no Windows installer. Try again later, or use "
                           "Docker Desktop.")
    return hit


def download(url: str, dest: str, progress=None, cancelled=lambda: False, session=None) -> str:
    """Download ``url`` to ``dest`` (a .part file first; a finished file of the right size is kept).
    progress(done_bytes, total_bytes)."""
    import requests
    s = session or requests.Session()
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    with s.get(url, stream=True, timeout=(30, 300), headers={"User-Agent": "TPM-Processing"}) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        if total and os.path.isfile(dest) and os.path.getsize(dest) == total:
            return dest
        done = 0
        with open(part, "wb") as f:
            for b in r.iter_content(CHUNK):
                if cancelled():
                    raise RuntimeError("Cancelled")
                f.write(b)
                done += len(b)
                if progress:
                    progress(done, total)
        if total and done != total:
            raise RuntimeError("The download stopped part way. Try again.")
    os.replace(part, dest)
    return dest


def install_command(setup_exe: str, target: str, log: str) -> list[str]:
    return [setup_exe, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", f"/DIR={target}",
            f"/LOG={log}"]


def install(setup_exe: str, target: str, run=subprocess.run) -> str:
    """Run the installer silently into ``target``. Returns ``target``."""
    os.makedirs(os.path.dirname(target), exist_ok=True)
    log = os.path.join(os.path.dirname(target), "odm_install_log.txt")
    r = run(install_command(setup_exe, target, log))
    if getattr(r, "returncode", 0) != 0 or not is_installed(target):
        raise RuntimeError(f"OpenDroneMap's installer did not finish (code {getattr(r, 'returncode', '?')}). "
                           f"Its log: {log}")
    return target


def setup(progress=None, cancelled=lambda: False, target: str = "", session=None, run=subprocess.run) -> str:
    """Find, download and install the latest OpenDroneMap for Windows. progress(percent, message).
    Returns the install folder (for the "Native ODM install" engine)."""
    say = progress or (lambda pc, msg: None)
    target = target or default_dir()
    say(0, "Finding OpenDroneMap's latest version")
    a = latest(session)
    exe = os.path.join(os.path.dirname(target), "downloads", a["name"])

    def got(done, total):
        total = total or a["size"]
        pc = int(85 * done / total) if total else 0
        say(pc, f"Downloading OpenDroneMap {a['version']}: {done / 1e9:.2f} of {total / 1e9:.2f} GB"
            if total else f"Downloading OpenDroneMap {a['version']}: {done / 1e9:.2f} GB")
    download(a["url"], exe, got, cancelled, session)
    if cancelled():
        raise RuntimeError("Cancelled")
    say(88, f"Installing OpenDroneMap {a['version']} (a few minutes; Windows may ask to allow Microsoft's "
            "Visual C++ runtime)")
    install(exe, target, run=run)
    try:
        os.remove(exe)
    except OSError:
        pass
    say(100, "OpenDroneMap is ready")
    return target
