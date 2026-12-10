"""Live processing status shared by every device through the projects folder.

Each computer keeps its own processing queue, and a run started with "Process on: this computer" is in no
queue at all, so other devices could not see it. Every run therefore writes a small note into
``<projects folder>/.tpm-live/``: which survey, where it runs, who started it, how far it is and when it
should be done. Every device (and the phone version) reads that folder, so the Status board and the
Processing queue show every run everywhere.

One note per survey (named from its path inside the projects folder), rewritten as the run moves on and
removed when it finishes. A note that has not been rewritten for a while is shown as "not heard from".
Writes go through a background thread: a projects folder on another computer can be slow or unreachable."""
from __future__ import annotations

import hashlib
import json
import os
import queue
import socket
import threading
import time
from datetime import datetime

DIR = ".tpm-live"
ACTIVE = ("uploading", "processing", "downloading", "reporting")
WAITING = ("queued", "held")
HEARTBEAT_S = 60          # a note is rewritten at least this often while its run is going
QUIET_S = 5 * 60          # an active note older than this: "not heard from since …"
FORGET_S = 3 * 24 * 3600  # notes older than this are ignored (and tidied away)


def device() -> str:
    return socket.gethostname()


def root_of(path: str, roots) -> str:
    """The projects folder ``path`` is in ("" if none)."""
    p = os.path.normcase(os.path.abspath(path))
    for r in roots or ():
        if not r:
            continue
        rr = os.path.normcase(os.path.abspath(r))
        if p == rr or p.startswith(rr.rstrip("\\/") + os.sep):
            return os.path.abspath(r)
    return ""


def rel_key(path: str, root: str) -> str:
    """The survey's path inside the projects folder, the same on every device ("Acme/North Pit/…")."""
    return os.path.relpath(os.path.abspath(path), root).replace(os.sep, "/")


def note_path(root: str, rel: str) -> str:
    h = hashlib.sha1(rel.lower().encode("utf-8")).hexdigest()[:16]
    return os.path.join(root, DIR, h + ".json")


def _write(root: str, data: dict | None, rel: str):
    f = note_path(root, rel)
    if data is None:
        try:
            os.remove(f)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(f), exist_ok=True)
    tmp = f + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, f)


def _places(root: str, also) -> list[str]:
    out = [root]
    for r in also or ():
        if r and os.path.normcase(os.path.abspath(r)) != os.path.normcase(os.path.abspath(root)):
            out.append(r)
    return out


class Publisher:
    """Writes notes in the background, skipping repeats (a note is rewritten when it changes, and at
    least every HEARTBEAT_S while active)."""

    def __init__(self, writer=_write):
        self._q: queue.Queue = queue.Queue()
        self._last: dict[str, tuple[str, float]] = {}
        self._writer = writer
        self._lock = threading.Lock()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def publish(self, survey_path: str, roots, also=(), **info) -> bool:
        """Say how a survey's run is going (status: queued, held, uploading, processing, downloading,
        reporting or failed). Returns False when the survey is not in a projects folder.
        also: other projects folders to put the note in too (the shared library, for a survey still only
        on this computer, so every other computer sees its run)."""
        root = root_of(survey_path, roots)
        if not root:
            return False
        rel = rel_key(survey_path, root)
        data = {"rel": rel, "device": device(), **info}
        sig = json.dumps(data, sort_keys=True, default=str)
        key = os.path.normcase(note_path(root, rel))
        now = time.time()
        with self._lock:
            old = self._last.get(key)
            if old and old[0] == sig and now - old[1] < HEARTBEAT_S:
                return True
            self._last[key] = (sig, now)
        data["updated"] = datetime.now().isoformat(timespec="seconds")
        for r in _places(root, also):
            self._q.put((r, dict(data, elsewhere=True) if r != root else data, rel))
        return True

    def clear(self, survey_path: str, roots, also=()):
        """The run is over (finished or cancelled): take its note away."""
        root = root_of(survey_path, roots)
        if not root:
            return
        rel = rel_key(survey_path, root)
        with self._lock:
            self._last.pop(os.path.normcase(note_path(root, rel)), None)
        for r in _places(root, also):
            self._q.put((r, None, rel))

    def flush(self, timeout: float = 5.0):
        """Wait until every queued write is done (tests, closing the program)."""
        end = time.time() + timeout
        while self._q.unfinished_tasks and time.time() < end:
            time.sleep(0.02)

    def _run(self):
        while True:
            root, data, rel = self._q.get()
            try:
                self._writer(root, data, rel)
            except Exception:  # noqa: BLE001  (an unreachable projects folder: try again on the next change)
                pass
            finally:
                self._q.task_done()


_pub: Publisher | None = None


def publisher() -> Publisher:
    global _pub
    if _pub is None:
        _pub = Publisher()
    return _pub


def age_s(note: dict) -> float:
    try:
        return max(0.0, time.time() - datetime.fromisoformat(note.get("updated", "")).timestamp())
    except (TypeError, ValueError):
        return FORGET_S + 1


def read_all(roots) -> dict[str, dict]:
    """{normcased survey path on this device: note} for every run noted in the projects folders."""
    out: dict[str, dict] = {}
    for r in roots or ():
        d = os.path.join(r, DIR)
        try:
            names = [e.name for e in os.scandir(d) if e.name.endswith(".json")]
        except OSError:
            continue
        for n in names:
            f = os.path.join(d, n)
            try:
                with open(f, encoding="utf-8") as fh:
                    note = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(note, dict) or not note.get("rel"):
                continue
            if age_s(note) > FORGET_S:
                try:
                    os.remove(f)
                except OSError:
                    pass
                continue
            path = os.path.abspath(os.path.join(r, note["rel"].replace("/", os.sep)))
            note["path"] = path
            out[os.path.normcase(path)] = note
    return out


def job_status(note: dict | None) -> str:
    """The note as a queue status for stages.stage ("" when there is none or it is over)."""
    if not note:
        return ""
    st = note.get("status", "")
    return st if st in ACTIVE + WAITING else ""


def is_quiet(note: dict) -> bool:
    return note.get("status") in ACTIVE and age_s(note) > QUIET_S


def describe(note: dict) -> str:
    """'Processing 45% · on Desktop · Jordan · done ~3:40 pm' for a card."""
    st = note.get("status", "")
    label = {"queued": "Waiting", "held": "On hold", "uploading": "Uploading photos", "processing": "Processing",
             "downloading": "Bringing back results", "reporting": "Finishing", "failed": "Failed"}.get(st, st)
    if st in ACTIVE and note.get("progress") is not None:
        label += f" {float(note['progress']):.0f}%"
    if st == "queued" and note.get("position"):
        label += f" (#{note['position']})"
    parts = [label]
    if note.get("where"):
        parts.append(f"on {note['where']}")
    if note.get("user"):
        parts.append(note["user"])
    if is_quiet(note):
        mins = int(age_s(note) // 60)
        parts.append(f"not heard from for {mins} min" if mins < 120 else f"not heard from for {mins // 60} h")
    elif note.get("eta") and st in ACTIVE + WAITING:
        try:
            from .workload import when_text
            parts.append("done ~" + when_text(datetime.fromisoformat(note["eta"])))
        except Exception:  # noqa: BLE001
            pass
    return " · ".join(parts)
