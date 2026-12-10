"""Local copies of the big files of surveys kept on the server (the shared projects library).

A survey in the library lives on the processing server (\\\\SERVER\\TPM Projects\\…). Its point cloud,
surface and photo map are large, and reading them over the network (or Tailscale) every time a page draws
would be slow. So the first time a computer opens such a survey, those files are copied here
(``<app data>/library_cache``) and every later read uses the local copy. A copy is used while the server's
file is unchanged (same size and time); a changed file is fetched again. When the server can't be reached,
the last copy is used, so a survey opened before keeps working away from the office.

Qt-free; files are copied in chunks with progress, through a .part file."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import threading
import time

CHUNK = 4 * 1024 * 1024
MAX_BYTES = 60 * 1024 ** 3            # the cache keeps at most this much (least recently used goes first)
REMOTE_PREFIXES: list[str] = []       # extra folders treated as remote (tests; Linux network mounts)
SKIP: set[str] = set()                # files the user chose to read straight from the server this session
_lock = threading.Lock()


def cache_dir() -> str:
    from .library import app_data_dir
    d = os.path.join(app_data_dir(), "library_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _drive_is_network(path: str) -> bool:
    if sys.platform != "win32":
        return False
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if not drive or drive.startswith("\\\\"):
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4      # DRIVE_REMOTE
    except Exception:  # noqa: BLE001
        return False


def is_remote(path: str) -> bool:
    """Is the file on another computer (a \\\\server\\share path or a mapped network drive)?"""
    if not path:
        return False
    a = os.path.abspath(path)
    if a.startswith("\\\\") or a.startswith("//"):
        return True
    n = os.path.normcase(a)
    for p in REMOTE_PREFIXES:
        pp = os.path.normcase(os.path.abspath(p)).rstrip("\\/")
        if n == pp or n.startswith(pp + os.sep):
            return True
    return _drive_is_network(a)


def _key(path: str) -> str:
    return hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()


def _paths(path: str) -> tuple[str, str]:
    k = _key(path)
    d = os.path.join(cache_dir(), k[:2])
    ext = os.path.splitext(path)[1]
    return os.path.join(d, k + ext), os.path.join(d, k + ".json")


def _read_meta(meta: str) -> dict:
    try:
        with open(meta, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def cached(path: str) -> str:
    """The local copy if it matches the server's file now (or the server can't be reached), else ''."""
    dest, meta = _paths(path)
    if not os.path.exists(dest):
        return ""
    m = _read_meta(meta)
    try:
        st = os.stat(path)
    except OSError:
        return dest if m else ""            # offline: the last copy
    if m.get("size") == st.st_size and abs(m.get("mtime", 0) - st.st_mtime) < 2:
        return dest
    return ""


def needs_fetch(path: str) -> bool:
    return bool(path) and is_remote(path) and os.path.exists(path) and not cached(path)


def fetch(path: str, progress=None, cancelled=lambda: False) -> str:
    """Copy the server's file here (if it isn't already) and return the local copy."""
    have = cached(path)
    if have:
        _touch(path)
        return have
    dest, meta = _paths(path)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    st = os.stat(path)
    part = dest + f".{os.getpid()}.{threading.get_ident()}.part"
    done = 0
    try:
        with open(path, "rb") as src, open(part, "wb") as out:
            while True:
                if cancelled():
                    raise InterruptedError("cancelled")
                b = src.read(CHUNK)
                if not b:
                    break
                out.write(b)
                done += len(b)
                if progress:
                    progress(done, st.st_size)
        with _lock:
            os.replace(part, dest)
            with open(meta, "w", encoding="utf-8") as f:
                json.dump({"path": os.path.abspath(path), "size": st.st_size, "mtime": st.st_mtime,
                           "used": time.time()}, f)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    prune()
    return dest


def local(path: str) -> str:
    """The path to read: a local copy for a file on the server (fetched now if needed), else ``path``.
    Never fails: if the copy can't be made, the server's file is read directly."""
    if not path or not is_remote(path):
        return path
    if os.path.normcase(os.path.abspath(path)) in SKIP:
        return cached(path) or path
    try:
        return fetch(path)
    except Exception:  # noqa: BLE001
        return path


def _touch(path: str):
    dest, meta = _paths(path)
    m = _read_meta(meta)
    if m and time.time() - m.get("used", 0) > 3600:
        m["used"] = time.time()
        try:
            with open(meta, "w", encoding="utf-8") as f:
                json.dump(m, f)
        except OSError:
            pass


def prune(max_bytes: int = MAX_BYTES):
    """Remove the least recently used copies until the cache is under max_bytes."""
    items = []
    root = cache_dir()
    for d in os.scandir(root):
        if not d.is_dir():
            continue
        for e in os.scandir(d.path):
            if e.name.endswith(".json"):
                m = _read_meta(e.path)
                data = e.path[:-5] + os.path.splitext(m.get("path", ""))[1]
                try:
                    size = os.path.getsize(data)
                except OSError:
                    continue
                items.append((m.get("used", 0), size, data, e.path))
    total = sum(i[1] for i in items)
    for _used, size, data, meta in sorted(items):
        if total <= max_bytes:
            break
        for f in (data, meta):
            try:
                os.remove(f)
            except OSError:
                pass
        total -= size


def survey_files(project) -> list[str]:
    """The big files of a survey worth having on this computer: point cloud, surfaces, photo map."""
    out = []
    for p in (project.cloud_path, project.dsm_path, project.dtm_path, project.ortho_path):
        if p and p not in out:
            out.append(p)
    return out


def to_fetch(paths) -> list[tuple[str, int]]:
    out = []
    for p in paths:
        if needs_fetch(p):
            try:
                out.append((p, os.path.getsize(p)))
            except OSError:
                pass
    return out


def fetch_all(paths, progress=None, cancelled=lambda: False) -> int:
    """Fetch several files; progress(percent, text). Returns the bytes copied."""
    todo = to_fetch(paths)
    total = max(1, sum(s for _p, s in todo))
    base = 0
    for p, size in todo:
        name = os.path.basename(p)

        def prog(done, _all, b=base, n=name):
            if progress:
                progress(int(100 * (b + done) / total), f"{n}: {human(b + done)} of {human(total)}")
        fetch(p, prog, cancelled)
        base += size
    return base


def human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024.0
    return f"{n:.1f} GB"


def clear():
    shutil.rmtree(cache_dir(), ignore_errors=True)
