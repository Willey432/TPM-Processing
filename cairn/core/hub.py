"""The processing server as the hub every device works through: one library and one live feed.

Before, every computer had to reach the server's shared Windows folder (\\\\SERVER\\TPM Projects), which
takes an administrator to share it and a Windows sign-in on every computer, and often didn't work. Every
computer already reaches the processing server (the address and token it sends surveys with), so the
server now also serves its projects folder and the live feed over HTTP, on the same port as the phone
version (8765), with the same token:

* **Library.** ``listing`` lists every survey in the server's projects folder and its files (not the
  photos or the processing folder). A computer keeps a **mirror** of it (``Mirror``): a local folder with
  the same Customer/Site/Section/date surveys. Project files and other small files come down by themselves;
  surfaces, photo maps and point clouds come down the first time a survey is opened. Changes made on the
  computer (piles, reports, new surveys) go back up. The Projects page reads the mirror like any folder,
  so every computer has every survey.
* **Live feed.** Each computer sends its runs' notes (core/livestatus) to the server, which keeps them in
  its projects folder, and every computer reads them all back, with every task on the server's NodeODM.

When both sides changed a file since the last sync, the server's copy wins and this computer's copy is
kept in ``.tpm-conflicts``; deleting goes to the server's ``.tpm-trash``. Qt-free."""
from __future__ import annotations

import hmac
import json
import os
import queue
import shutil
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

PORT = 8765
SMALL_BYTES = 25 * 1024 * 1024      # files up to this size come down by themselves; bigger ones when opened
CHUNK = 1024 * 1024
MANIFEST = ".tpm-hub.json"
CONFLICTS = ".tpm-conflicts"
TRASH = ".tpm-trash"
SKIP_DIRS = {"images", "photos", "processing", ".cairn_cache"}
SKIP_NAMES = {".tpm-synced", MANIFEST, "thumbs.db", "desktop.ini"}
SKIP_SUFFIX = (".tmp", ".part", ".lock")
SAME_MTIME_S = 1.0


# ------------------------------------------------------------------ shared
PROJECT_EXTS = (".tpm", ".cairn")


def _skip_file(name: str) -> bool:
    low = name.lower()
    return low in SKIP_NAMES or low.endswith(SKIP_SUFFIX) or name.startswith("~")


def _skip_dir(name: str) -> bool:
    return name.startswith(".") or name.lower() in SKIP_DIRS or name.endswith(".part")


def to_rel(path: str, root: str) -> str:
    return os.path.relpath(os.path.abspath(path), os.path.abspath(root)).replace(os.sep, "/")


def safe_join(root: str, rel: str) -> str:
    """``root``/``rel`` for a path sent over the network: inside ``root``, never a dot folder (the trash,
    the live notes, …) and never ``..``."""
    rel = (rel or "").replace("\\", "/").strip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or p.startswith(".") for p in parts):
        raise ValueError(f"Not a library path: {rel!r}")
    if ":" in parts[0]:
        raise ValueError(f"Not a library path: {rel!r}")
    out = os.path.abspath(os.path.join(root, *parts))
    r = os.path.abspath(root)
    if not (out == r or out.startswith(r.rstrip(os.sep) + os.sep)):
        raise ValueError(f"Not a library path: {rel!r}")
    return out


def same(a, b) -> bool:
    """Two (size, mtime) versions of a file are the same."""
    if not a or not b:
        return False
    return int(a[0]) == int(b[0]) and abs(float(a[1]) - float(b[1])) < SAME_MTIME_S


def stat_of(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_size, st.st_mtime)


# ------------------------------------------------------------------ the server's side
def _referenced(project_file: str) -> list[str]:
    """Files a project points to (surfaces, photo map, point cloud, checkpoints) - kept even when they sit
    in a folder that is otherwise skipped (processing/…)."""
    try:
        with open(project_file, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    folder = os.path.dirname(project_file)
    out = []
    for k in ("dsm_path", "dtm_path", "ortho_path", "cloud_path", "checkpoints_path"):
        v = d.get(k) or ""
        if not v:
            continue
        p = v if os.path.isabs(v) else os.path.normpath(os.path.join(folder, v))
        out.append(p)
    return out


def survey_files(folder: str, project_file: str = "") -> list[list]:
    """[[path inside the survey folder, size, mtime]] of a survey's files: everything but the photos,
    the processing folder and temporary files, plus the files its project points to."""
    out, seen = [], set()
    folder = os.path.abspath(folder)
    for cur, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not _skip_dir(d))
        for fn in sorted(files):
            if _skip_file(fn):
                continue
            p = os.path.join(cur, fn)
            st = stat_of(p)
            if st is None:
                continue
            r = to_rel(p, folder)
            seen.add(os.path.normcase(p))
            out.append([r, st[0], st[1]])
    for p in _referenced(project_file) if project_file else ():
        p = os.path.abspath(p)
        if os.path.normcase(p) in seen or not p.startswith(folder.rstrip(os.sep) + os.sep):
            continue
        st = stat_of(p)
        if st is not None:
            out.append([to_rel(p, folder), st[0], st[1]])
    return out


def listing(root: str, extra=()) -> dict:
    """Every survey in the projects folder ``root`` (and the server's other library folders ``extra``)
    with its files, and the customers / sites made before they had a survey:
    {"surveys": [{"rel", "project", "files"}], "places": [[customer, site]]}."""
    from .library import find_places, find_projects
    surveys, places, seen = [], [], set()
    for r in [root] + [x for x in extra or () if x]:
        r = os.path.abspath(r)
        if not os.path.isdir(r):
            continue
        for proj in find_projects(r):
            folder = os.path.dirname(proj)
            if os.path.normcase(folder) == os.path.normcase(r):
                continue                        # a project file lying loose in the folder: not a survey
            rel = to_rel(folder, r)
            if rel.lower() in seen or any(p.startswith(".") for p in rel.split("/")):
                continue                        # (the same survey in two folders: the first one's)
            seen.add(rel.lower())
            surveys.append({"rel": rel, "project": os.path.basename(proj), "files": survey_files(folder, proj)})
        for pl in find_places(r):
            if [pl[0], pl[1]] not in places:
                places.append([pl[0], pl[1]])
    return {"surveys": surveys, "places": places, "server": socket.gethostname()}


def locate(roots, rel: str, folder: bool = False) -> str:
    """Where ``rel`` is in the first of the server's library folders that has it (for a new file: the
    folder that has its survey, else the first). ``folder``: find the survey's folder, not the file."""
    roots = [r for r in roots if r]
    first = safe_join(roots[0], rel)
    for r in roots:
        p = safe_join(r, rel)
        probe = os.path.dirname(p) if folder else p
        if os.path.exists(probe):
            return p
    return first


def save_upload(root: str, rel: str, stream, length: int, mtime: float | None = None) -> list:
    """Write ``length`` bytes from ``stream`` to ``root``/``rel`` (through a .part file). Returns
    [size, mtime] of the file now on the server."""
    dst = safe_join(root, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + f".{os.getpid()}.{threading.get_ident()}.part"
    left = int(length)
    try:
        with open(part, "wb") as f:
            while left > 0:
                b = stream.read(min(CHUNK, left))
                if not b:
                    raise IOError("The upload stopped part way.")
                f.write(b)
                left -= len(b)
        if mtime:
            os.utime(part, (time.time(), float(mtime)))
        os.replace(part, dst)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    st = stat_of(dst)
    return [st[0], st[1]]


def _note_file(rel: str) -> bool:
    """A "who has it open" note (core/editlock): kept in step like the rest, but never worth keeping aside."""
    return rel.lower().endswith(".editing")


def to_trash(root: str, rel: str) -> str:
    """Move a survey folder or one file into ``root``/.tpm-trash/<date>/… (kept, not deleted)."""
    src = safe_join(root, rel)
    if not os.path.exists(src):
        return ""
    if _note_file(rel) and os.path.isfile(src):
        os.remove(src)
        return ""
    if os.path.normcase(src) == os.path.normcase(os.path.abspath(root)):
        raise ValueError("Not the whole library.")
    dst = os.path.join(root, TRASH, datetime.now().strftime("%Y-%m-%d %H%M%S"), *rel.split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(src, dst)
    return dst


TRASH_KEEP_S = 7 * 24 * 3600     # deleted surveys stay this long in the server's trash, then they are gone


def _photos_outside(folder: str) -> list[str]:
    """Photo folders a survey in ``folder`` points to outside its own folder (moved to the archive drive)."""
    out = []
    try:
        names = [f for f in os.listdir(folder) if f.lower().endswith(PROJECT_EXTS)]
    except OSError:
        return out
    inside = os.path.normcase(os.path.abspath(folder)).rstrip(os.sep) + os.sep
    for n in names:
        try:
            with open(os.path.join(folder, n), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        v = d.get("images_dir") or ""
        if not v:
            continue
        p = os.path.abspath(v if os.path.isabs(v) else os.path.join(folder, v))
        if not os.path.normcase(p).startswith(inside) and os.path.isdir(p):
            out.append(p)
    return out


def to_trash_with_photos(root: str, rel: str, photo_roots=()) -> str:
    """``to_trash``, and a survey's photos moved to the archive drive go to that drive's trash with it
    (only photos inside one of ``photo_roots``, never anything else)."""
    src = safe_join(root, rel)
    photos = _photos_outside(src) if os.path.isdir(src) else []
    dst = to_trash(root, rel)
    for p in photos:
        for pr in photo_roots or ():
            pr = os.path.abspath(pr)
            if os.path.normcase(p).startswith(os.path.normcase(pr).rstrip(os.sep) + os.sep):
                try:
                    to_trash(pr, os.path.relpath(p, pr).replace(os.sep, "/"))
                except (OSError, ValueError):
                    pass
                break
    return dst


def _size(path: str) -> int:
    n = 0
    for cur, _dirs, files in os.walk(path):
        for f in files:
            try:
                n += os.path.getsize(os.path.join(cur, f))
            except OSError:
                pass
    return n


def trash_size(roots) -> int:
    return sum(_size(os.path.join(r, TRASH)) for r in roots if r and os.path.isdir(os.path.join(r, TRASH)))


def empty_trash(roots, keep_s: float = TRASH_KEEP_S, now: float | None = None) -> int:
    """Delete for good what has been in the servers' trash longer than ``keep_s`` (0: everything).
    Returns the bytes freed."""
    now = time.time() if now is None else now
    freed = 0
    for r in roots or ():
        t = os.path.join(r, TRASH) if r else ""
        if not t or not os.path.isdir(t):
            continue
        for e in os.scandir(t):
            try:
                age = now - datetime.strptime(e.name, "%Y-%m-%d %H%M%S").timestamp()
            except ValueError:
                try:
                    age = now - e.stat().st_mtime
                except OSError:
                    continue
            if age < keep_s:
                continue
            n = _size(e.path) if e.is_dir() else e.stat().st_size
            try:
                shutil.rmtree(e.path) if e.is_dir() else os.remove(e.path)
                freed += n
            except OSError:
                pass
    return freed


def check_token(given: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest((given or "").strip(), expected.strip())


def task_notes(jobs, server: str) -> list[dict]:
    """Live notes for the tasks a NodeODM server is running or holding (core/serverhost.ServerJob), with
    the whole survey's progress (core/batch.overall_progress), as every page shows it."""
    from .batch import overall_progress
    out = []
    for j in jobs:
        if j.status not in ("running", "waiting"):
            continue
        site = j.name
        day = ""
        bits = site.rsplit(" ", 1)
        if len(bits) == 2 and len(bits[1]) == 10 and bits[1][4] == "-":
            site, day = bits[0], bits[1]
        out.append({"rel": f"task:{j.uuid}", "task": j.uuid, "site": site, "date": day,
                    "status": "processing" if j.status == "running" else "queued",
                    "progress": round(overall_progress(j.progress)) if j.status == "running" else 0,
                    "device": j.sender or server, "where": server,
                    "images": j.images, "from_server": True, "key": getattr(j, "key", ""),
                    "run_s": getattr(j, "run_s", 0.0),
                    "updated": datetime.now().isoformat(timespec="seconds")})
    return out


# ------------------------------------------------------------------ a computer's side
_remote: set[str] = set()          # local paths of files the server has and this computer hasn't fetched yet
_remote_lock = threading.Lock()


def exists(path: str) -> bool:
    """The file is here, or on the server and comes down when its survey is opened (a surface or point
    cloud of a survey in the server's library): for the Status board and the Projects page."""
    if not path:
        return False
    if os.path.exists(path):
        return True
    with _remote_lock:
        return os.path.normcase(os.path.abspath(path)) in _remote


def hub_base(node_url: str) -> str:
    """The hub on the same computer as a NodeODM server: http://<host>:8765."""
    u = (node_url or "").strip()
    if "://" not in u:
        u = "http://" + u
    host = u.split("://", 1)[1].split("/")[0]
    if host.startswith("["):
        host = host.split("]")[0] + "]"
    else:
        host = host.split(":")[0]
    return f"http://{host}:{PORT}"


def host_of(base: str) -> str:
    return base.split("://", 1)[-1].split("/")[0].rsplit(":", 1)[0].strip("[]")


class HubError(Exception):
    pass


class HubClient:
    """Talks to the hub on a processing server."""

    def __init__(self, base: str, token: str, timeout: float = 8.0):
        from ..engine.odm import clean_token
        self.base = base.rstrip("/")
        self.token = clean_token(token)
        self.timeout = timeout
        self._tl = threading.local()       # one connection per thread (the sync, the live feed, an open)

    @property
    def s(self):
        s = getattr(self._tl, "s", None)
        if s is None:
            import requests
            s = self._tl.s = requests.Session()
            s.headers.update({"X-TPM": "1", "X-TPM-Token": self.token})
        return s

    def _wait(self, read: float) -> tuple:
        """(connect, read) timeouts: a server that is off is given up on quickly, a big answer isn't."""
        return (min(self.timeout, 6.0), max(self.timeout, read))

    def _check(self, r):
        if r.status_code in (401, 403):
            raise HubError("The server refused the token (check it on the Processing queue page).")
        if r.status_code >= 400:
            try:
                msg = r.json().get("error", "")
            except ValueError:
                msg = ""
            if r.status_code == 404 and not msg:
                raise HubError("This server's TPM Processing is older: update it to share the library.")
            raise HubError(msg or f"HTTP {r.status_code}")
        return r

    def _get(self, path, **params):
        return self._check(self.s.get(self.base + path, params=params, timeout=self.timeout)).json()

    def _post(self, path, body=None, **params):
        return self._check(self.s.post(self.base + path, params=params, json=body or {},
                                       timeout=self.timeout)).json()

    def hello(self) -> dict:
        return self._get("/api/hub/hello")

    def live(self) -> dict:
        return self._get("/api/hub/live")

    def note(self, rel: str, note: dict | None):
        return self._post("/api/hub/note", {"rel": rel, "note": note})

    def listing(self) -> dict:
        r = self.s.get(self.base + "/api/hub/library", timeout=self._wait(60))
        return self._check(r).json()

    def delete(self, rel: str):
        return self._post("/api/hub/delete", {"rel": rel})

    def collect(self, rel: str) -> dict:
        """Ask the server to bring a survey's finished run into the library now (core/collect)."""
        return self._post("/api/hub/collect", {"rel": rel})

    def collect_state(self, rel: str) -> dict:
        return self._get("/api/hub/collect", rel=rel)

    OLD_FOR_UPDATES = ("The server's TPM Processing is older than 0.39, so it can't take updates from here "
                       "yet: install this one update on the server itself (unzip it into the program's "
                       "folder there and run processing_server.bat), or over Chrome Remote Desktop. After "
                       "that, updates can be sent from here.")

    def update_state(self) -> dict:
        r = self.s.get(self.base + "/api/hub/update", timeout=self.timeout)
        if r.status_code == 404:
            raise HubError(self.OLD_FOR_UPDATES)
        return self._check(r).json()

    def check_updates(self) -> dict:
        """Ask a Server app (it updates itself from GitHub) to look for an update now."""
        return self._post("/api/hub/update/check")

    def send_update(self, zip_path: str, who: str = "", progress=None) -> dict:
        """Send an update zip to the server, which installs it and restarts (core/selfupdate)."""
        size = os.path.getsize(zip_path)

        class Reader:
            def __init__(self, f):
                self.f, self.n = f, 0

            def read(self, k=-1):
                b = self.f.read(k if k and k > 0 else CHUNK)
                self.n += len(b)
                if progress:
                    progress(self.n, size)
                return b

            def __len__(self):
                return size

        with open(zip_path, "rb") as f:
            r = self.s.post(self.base + "/api/hub/update", params={"who": who}, data=Reader(f),
                            headers={"Content-Length": str(size), "Content-Type": "application/zip"},
                            timeout=self._wait(300))
        if r.status_code == 404:
            raise HubError(self.OLD_FOR_UPDATES)
        return self._check(r).json()

    def download(self, rel: str, dest: str, progress=None, cancelled=lambda: False) -> tuple:
        """Fetch ``rel`` into ``dest`` (through a .part file), with the server's time on it."""
        r = self._check(self.s.get(self.base + "/api/hub/get", params={"rel": rel}, stream=True,
                                   timeout=self._wait(60)))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = f"{dest}.{threading.get_ident()}.part"      # the background round and an open may both fetch it
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        try:
            with open(part, "wb") as f:
                for b in r.iter_content(CHUNK):
                    if cancelled():
                        raise InterruptedError("cancelled")
                    f.write(b)
                    got += len(b)
                    if progress:
                        progress(got, total)
            if total and got != total:
                raise HubError(f"{os.path.basename(dest)} came down incomplete.")
            mt = float(r.headers.get("X-TPM-Mtime") or 0)
            if mt:
                os.utime(part, (time.time(), mt))
            os.replace(part, dest)
        finally:
            r.close()
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
        return stat_of(dest)

    def upload(self, rel: str, src: str, progress=None) -> list:
        st = os.stat(src)

        class Reader:
            def __init__(self, f):
                self.f, self.n = f, 0

            def read(self, k=-1):
                b = self.f.read(k if k and k > 0 else CHUNK)
                self.n += len(b)
                if progress:
                    progress(self.n, st.st_size)
                return b

            def __len__(self):
                return st.st_size

        with open(src, "rb") as f:
            r = self.s.post(self.base + "/api/hub/put", params={"rel": rel, "mtime": repr(st.st_mtime)},
                            data=Reader(f), headers={"Content-Length": str(st.st_size),
                                                     "Content-Type": "application/octet-stream"},
                            timeout=self._wait(120))
        return self._check(r).json()["file"]


def mirror_root(host: str) -> str:
    """This computer's copy of a server's library."""
    from .library import app_data_dir, folder_name
    return os.path.join(app_data_dir(), "Server library", folder_name(host, "server"))


def is_mirror(path: str) -> bool:
    """A folder that is a copy of a server's library (made by ``Mirror``)."""
    return bool(path) and os.path.exists(os.path.join(path, MANIFEST))


@dataclass
class SyncResult:
    down: list = field(default_factory=list)       # files brought from the server
    up: list = field(default_factory=list)         # files sent to it
    removed: list = field(default_factory=list)    # surveys / files deleted on one side, gone on the other
    conflicts: list = field(default_factory=list)  # this computer's copies kept aside
    waiting: int = 0                               # big files left for when the survey is opened
    errors: list = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.down or self.removed or self.conflicts)


class Mirror:
    """A computer's copy of the server's library, kept in step both ways."""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)
        self.path = os.path.join(self.root, MANIFEST)
        self.lock = threading.RLock()
        self.waiting: dict[str, list] = {}        # big files on the server, fetched when the survey is opened
        self.m: dict[str, dict] = self._load()
        self.last: dict | None = None          # the last listing from the server

    # ---- the record of what was in step
    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        self.waiting = {r: v for r, v in (d.get("waiting") or {}).items() if isinstance(v, list)}
        self._register()
        return d.get("files", {}) or {}

    def _register(self):
        """Tell ``exists`` which files are on the server only (big ones not fetched yet)."""
        prefix = os.path.normcase(self.root.rstrip(os.sep) + os.sep)
        mine = {os.path.normcase(self.local(r)) for r in list(self.waiting)}
        with _remote_lock:
            for p in [x for x in _remote if x.startswith(prefix)]:
                _remote.discard(p)
            _remote.update(mine)

    def save(self):
        with self.lock:
            self._register()
            tmp = f"{self.path}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"files": dict(self.m), "waiting": dict(self.waiting)}, f)
            os.replace(tmp, self.path)

    def _record(self, rel: str, server, local):
        self.m[rel] = {"s": [int(server[0]), float(server[1])], "l": [int(local[0]), float(local[1])]}

    def local(self, rel: str) -> str:
        return os.path.join(self.root, *rel.split("/"))

    def local_changed(self, rel: str) -> bool:
        st = stat_of(self.local(rel))
        ent = self.m.get(rel)
        if st is None:
            return False
        return ent is None or not same(st, ent["l"])

    def server_changed(self, rel: str, server) -> bool:
        ent = self.m.get(rel)
        return ent is None or not same(server, ent["s"])

    def _aside(self, rel: str, res: SyncResult):
        src = self.local(rel)
        if not os.path.exists(src):
            return
        stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
        dst = os.path.join(self.root, CONFLICTS, stamp, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        res.conflicts.append(rel)

    # ---- what the server has
    def server_files(self, lst: dict) -> dict:
        """{file rel: (size, mtime)} of every file the server listed."""
        out = {}
        for s in lst.get("surveys", []):
            for frel, size, mt in s.get("files", []):
                out[f"{s['rel']}/{frel}"] = (int(size), float(mt))
        return out

    def _survey_of(self, rel: str, folders) -> str:
        best = ""
        for f in folders:
            if rel.startswith(f + "/") and len(f) > len(best):
                best = f
        return best

    # ---- down
    def pull(self, client: HubClient, lst: dict | None = None, big: bool = False, cancelled=lambda: False,
             only: str = "", progress=None) -> SyncResult:
        """Bring down what changed on the server (small files; big ones too with ``big``, or every file of
        the survey ``only``). Files changed here and not there are left for ``push``."""
        res = SyncResult()
        lst = lst if lst is not None else client.listing()
        self.last = lst
        files = self.server_files(lst)
        folders = {s["rel"] for s in lst.get("surveys", [])}
        if not only:
            self.waiting = {}
        todo = []
        for rel, sv in files.items():
            if only and not rel.startswith(only.rstrip("/") + "/"):
                continue
            path = self.local(rel)
            here = stat_of(path)
            if not self.server_changed(rel, sv):
                continue
            if here is not None and same(here, sv):      # the same file already (copied here too)
                self._record(rel, sv, here)
                continue
            if _note_file(rel):
                pass                                     # who has it open: the server's note is the one
            elif self.local_changed(rel) and rel in self.m:
                self._aside(rel, res)                    # changed on both sides: the server's wins
            elif here is not None and rel not in self.m:
                self._aside(rel, res)                    # a different file of the same name
            if sv[0] > SMALL_BYTES and not big and not only and not rel.lower().endswith(PROJECT_EXTS):
                res.waiting += 1
                self.waiting[rel] = [sv[0], sv[1]]
                continue
            todo.append((rel, sv))
        total = sum(sv[0] for _r, sv in todo) or 1
        done = [0]
        for rel, sv in todo:
            if cancelled():
                break
            base = done[0]
            try:
                st = client.download(rel, self.local(rel), cancelled=cancelled,
                                     progress=(lambda g, _t, b=base: progress(min(99, int(100 * (b + g) / total)),
                                                                             rel)) if progress else None)
            except InterruptedError:
                break
            except Exception as exc:  # noqa: BLE001
                res.errors.append(f"{rel}: {exc}")
                continue
            done[0] += sv[0]
            with self.lock:
                self._record(rel, sv, st)
                self.waiting.pop(rel, None)
            res.down.append(rel)
        if not only:
            self._gone_on_server(files, folders, res)
            self._places(lst)
        self.save()
        return res

    def _gone_on_server(self, files: dict, _folders: set, res: SyncResult):
        """Deleted on the server (or on another computer): take away this computer's copy if it wasn't
        changed here since."""
        for rel in [r for r in list(self.m) if r not in files]:
            if self.local_changed(rel):
                continue                                  # changed here: push sends it up again
            p = self.local(rel)
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    continue
            self.m.pop(rel, None)
            res.removed.append(rel)
        self._prune_empty(res.removed)

    def _prune_empty(self, rels):
        """Take away the folders left empty by files that went (not other empty folders made here)."""
        root = os.path.normcase(self.root)
        for rel in rels:
            d = os.path.dirname(self.local(rel))
            while os.path.normcase(d) != root and os.path.normcase(d).startswith(root + os.sep):
                try:
                    if os.listdir(d):
                        break
                    os.rmdir(d)
                except OSError:
                    break
                d = os.path.dirname(d)

    def _places(self, lst: dict):
        """Customers and sites added on the server before they had a survey."""
        from .library import CUSTOMER_MARK, SITE_MARK, add_customer, add_site
        for pl in lst.get("places") or []:
            try:
                c, st_ = str(pl[0]), str(pl[1] or "")
                safe_join(self.root, c + ("/" + st_ if st_ else ""))
                mark = os.path.join(self.root, c, st_, SITE_MARK) if st_ else os.path.join(self.root, c, CUSTOMER_MARK)
                if not os.path.exists(mark):
                    add_site(self.root, c, st_) if st_ else add_customer(self.root, c)
            except (ValueError, OSError, IndexError, TypeError):
                continue

    # ---- what this computer has
    def local_surveys(self) -> list[str]:
        """Survey folders (relative) in the mirror."""
        from .library import find_projects
        out = []
        for proj in find_projects(self.root):
            folder = os.path.dirname(proj)
            if os.path.normcase(folder) != os.path.normcase(self.root):
                out.append(to_rel(folder, self.root))
        return out

    def local_files(self, folder_rel: str) -> list[str]:
        folder = self.local(folder_rel)
        try:
            proj = next((os.path.join(folder, f) for f in sorted(os.listdir(folder))
                         if f.lower().endswith(PROJECT_EXTS)), "")
        except OSError:
            proj = ""
        return [f"{folder_rel}/{r}" for r, _s, _m in survey_files(folder, proj)]

    # ---- up
    def push(self, client: HubClient, lst: dict | None = None, cancelled=lambda: False, progress=None) -> SyncResult:
        """Send up what changed here (and new surveys); delete on the server what was deleted here."""
        res = SyncResult()
        lst = lst if lst is not None else (self.last or client.listing())
        files = self.server_files(lst)
        folders = {s["rel"] for s in lst.get("surveys", [])}
        here = set()
        for folder in self.local_surveys():
            for rel in self.local_files(folder):
                here.add(rel)
        todo = []
        for rel in sorted(here):
            if not self.local_changed(rel):
                continue
            sv = files.get(rel)
            if sv is not None and rel in self.m and self.server_changed(rel, sv):
                continue                         # changed there too: pull settles it first
            todo.append(rel)
        # project files last, so a survey shows on other computers once its files are there
        todo.sort(key=lambda r: r.lower().endswith(PROJECT_EXTS))
        total = sum((stat_of(self.local(r)) or (0, 0))[0] for r in todo) or 1
        sent = [0]
        for rel in todo:
            if cancelled():
                break
            path = self.local(rel)
            st = stat_of(path)
            if st is None:
                continue
            base = sent[0]
            try:
                server = client.upload(rel, path, progress=(lambda g, _t, b=base: progress(
                    min(99, int(100 * (b + g) / total)), rel)) if progress else None)
            except Exception as exc:  # noqa: BLE001
                res.errors.append(f"{rel}: {exc}")
                continue
            sent[0] += st[0]
            with self.lock:
                self._record(rel, server, stat_of(path) or st)
            res.up.append(rel)
        # deleted here (in step before, gone now, unchanged there): delete there too (into its trash)
        gone = [r for r in list(self.m) if r not in here and not os.path.exists(self.local(r))]
        whole = {}
        for rel in gone:
            folder = self._survey_of(rel, folders) or rel.rsplit("/", 1)[0]
            whole.setdefault(folder, []).append(rel)
        for folder, rels in whole.items():
            sv_ok = all(not self.server_changed(r, files[r]) for r in rels if r in files)
            if not sv_ok:
                for r in rels:
                    self.m.pop(r, None)              # changed there: it comes down again
                continue
            try:
                if not os.path.isdir(self.local(folder)) and folder in folders:
                    client.delete(folder)            # the whole survey was deleted here
                else:
                    for r in rels:
                        if r in files:
                            client.delete(r)
            except Exception as exc:  # noqa: BLE001
                res.errors.append(f"{folder}: {exc}")
                continue
            for r in rels:
                self.m.pop(r, None)
            res.removed.append(folder)
        self.save()
        return res

    def sync(self, client: HubClient, cancelled=lambda: False) -> SyncResult:
        """One round: what changed on the server comes down, then what changed here goes up."""
        lst = client.listing()
        res = self.pull(client, lst, cancelled=cancelled)
        up = self.push(client, lst, cancelled=cancelled)
        res.up, res.errors = up.up, res.errors + up.errors
        res.removed += up.removed
        if up.up or up.removed:
            self.last = None
        return res

    def missing(self, folder_rel: str, lst: dict | None = None) -> list[tuple[str, int]]:
        """[(file, size)] of a survey's files the server has newer than this computer (to fetch on open)."""
        lst = lst or self.last
        if not lst:
            return []
        out = []
        for rel, sv in self.server_files(lst).items():
            if rel.startswith(folder_rel.rstrip("/") + "/") and self.server_changed(rel, sv) \
                    and not self.local_changed(rel):
                out.append((rel, sv[0]))
        return out


def folder_rel_of(path: str, root: str) -> str:
    """The survey folder (relative) a project file in the mirror is in."""
    return to_rel(os.path.dirname(os.path.abspath(path)), root)


# ------------------------------------------------------------------ sending notes
class NotePoster:
    """Sends a computer's run notes to the hubs in the background (the newest note per survey wins)."""

    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def post(self, clients, rel: str, note: dict | None):
        for c in clients:
            self._q.put((c, rel, note))

    def flush(self, timeout: float = 5.0):
        end = time.time() + timeout
        while self._q.unfinished_tasks and time.time() < end:
            time.sleep(0.02)

    def _run(self):
        while True:
            c, rel, note = self._q.get()
            try:
                c.note(rel, note)
            except Exception:  # noqa: BLE001  (offline: the next change or heartbeat sends it again)
                pass
            finally:
                self._q.task_done()


_poster: NotePoster | None = None


def poster() -> NotePoster:
    global _poster
    if _poster is None:
        _poster = NotePoster()
    return _poster
