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
    from .fileio import write_json
    write_json(f, data, wait_s=1.0)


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


# ---------------------------------------------------------------- pause / resume from another device
# The web portal can pause a survey waiting in a computer's queue, or let it go again. The queue is that
# computer's own, so the portal only asks: the request is kept in the projects folder (and sent out with
# the hub's live notes), and the computer holding the job moves it to "On hold" or back to waiting the next
# time it looks (a few seconds). A request is dropped once the job's note shows it done.
HOLDS = "_holds.json"     # in DIR; it has no "rel", so read_all passes it by
HOLD_KEEP_S = 7 * 24 * 3600   # a computer that is switched off picks the request up when it is back
HOLD_GONE_S = 10 * 60         # the job's note is gone (run started, removed…): forget the request


def holds_path(root: str) -> str:
    return os.path.join(root, DIR, HOLDS)


def read_holds(root: str) -> dict[str, dict]:
    """{survey rel: {"job", "device", "want": "held" | "queued", "by", "at"}} asked for in this folder."""
    try:
        with open(holds_path(root), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return {}
    d = d.get("holds") if isinstance(d, dict) else None
    return {k: v for k, v in (d or {}).items()
            if isinstance(v, dict) and v.get("job") and v.get("want") in WAITING}


def _write_holds(root: str, holds: dict):
    from .fileio import write_json
    write_json(holds_path(root), {"holds": holds}, wait_s=1.0)


def _age(iso: str) -> float:
    try:
        return max(0.0, time.time() - datetime.fromisoformat(iso).timestamp())
    except (TypeError, ValueError):
        return HOLD_KEEP_S + 1


def ask_hold(root: str, note: dict, hold: bool, who: str = "") -> dict:
    """Ask the computer whose queue holds ``note``'s job to pause it (hold) or let it go again."""
    if note.get("status") not in WAITING or not note.get("job") or not note.get("rel"):
        raise ValueError("Only a survey waiting in a queue can be paused. One that has started can only be "
                         "cancelled, on the computer that sent it.")
    req = {"job": str(note["job"]), "device": str(note.get("device") or ""), "want": "held" if hold else "queued",
           "by": who, "at": datetime.now().isoformat(timespec="seconds")}
    holds = read_holds(root)
    if note.get("status") == req["want"]:
        holds.pop(note["rel"], None)          # already so (or the earlier request is undone)
    else:
        holds[note["rel"]] = req
    _write_holds(root, holds)
    return holds


def settle_holds(root: str, notes: dict[str, dict]) -> dict[str, dict]:
    """Drop the requests that are done (the job's note shows it), stale or for a job that has moved on.
    ``notes``: read_all's notes for this folder. Returns the requests still waiting."""
    holds = read_holds(root)
    if not holds:
        return {}
    by_rel = {n.get("rel"): n for n in notes.values()}
    keep = {}
    for rel, r in holds.items():
        n = by_rel.get(rel)
        age = _age(r.get("at", ""))
        if age > HOLD_KEEP_S:
            continue
        if n is None or str(n.get("job") or "") != r["job"] or n.get("status") not in WAITING:
            if age > HOLD_GONE_S:
                continue
        elif n.get("status") == r["want"]:
            continue
        keep[rel] = r
    if keep != holds:
        try:
            _write_holds(root, keep)
        except OSError:
            pass
    return keep
