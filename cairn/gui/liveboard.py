"""Every device's processing runs, on every device.

Three sources, read in the background and merged:
  * the notes in this computer's projects folders (core/livestatus): its own runs, and every computer's
    when the folder is a shared one;
  * the processing server's hub (core/hub): the notes every other computer sends it, and the tasks its
    NodeODM is running or holding;
  * when no hub answers, the processing servers' NodeODM directly: the tasks they are running, sent from
    any computer, even one with an older version.
This computer's runs are written to its projects folder and sent to the hub."""
from __future__ import annotations

import json
import os
import threading
import time

from PySide6 import QtCore

from ..core import hub as H
from ..core import livestatus as LS

POLL_MS = 3_000
TASK = "task:"


def _hubs() -> list[tuple]:
    try:
        from .hub_link import hub_link
        return hub_link().clients()
    except Exception:  # noqa: BLE001
        return []


def _servers() -> list[tuple[str, str, str]]:
    try:
        from .hub_link import _servers as s
        return s()
    except Exception:  # noqa: BLE001
        return []


def _server_mode() -> bool:
    try:
        from .server_panel import server_mode
        return server_mode()
    except Exception:  # noqa: BLE001
        return False


def _node_jobs(url: str, token: str):
    from ..core import serverhost as SH
    from ..engine import odm
    return SH.list_jobs(odm.NodeOdmClient(url, token, retries=0))


def remote_notes(hubs, servers=(), local_server: bool = False, me: str = "", node_jobs=_node_jobs,
                 holds: dict | None = None) -> dict:
    """{key: note} of the runs other computers are doing, from the hubs ([(client, server name, copy
    folder)]), and the tasks running on the processing servers ([(name, url, token)]: asked directly only
    when their hub doesn't answer), or on this computer's own server (``local_server``).
    A note's path is where its survey is in this computer's copy of the server's library; a task's key is
    'task:<uuid>'.
    holds: filled with the pauses and resumes the hubs were asked for (from the portal) for this computer's
    queue: {job id: request}."""
    me = me or LS.device()
    out: dict[str, dict] = {}
    tasks: list[dict] = []
    reached = set()
    for client, name, root in hubs:
        try:
            live = client.live()
        except Exception:  # noqa: BLE001
            continue
        reached.add(client.base)
        if holds is not None:
            holds.update(mine_of((live.get("holds") or {}).values(), me))
        for n in live.get("notes") or []:
            if not isinstance(n, dict) or not n.get("rel") or n.get("device") == me:
                continue
            try:
                path = H.safe_join(root, str(n["rel"]))
            except ValueError:
                continue
            n = dict(n, path=path, via=name)
            out[os.path.normcase(path)] = n
        for t in live.get("tasks") or []:
            if isinstance(t, dict) and t.get("task"):
                tasks.append(dict(t, where=name))
    for name, url, token in servers or ():
        if H.hub_base(url) in reached:
            continue
        try:
            tasks += H.task_notes(node_jobs(url, token), name)
        except Exception:  # noqa: BLE001
            continue
    if local_server:
        try:
            from ..core import serverhost as SH
            tasks += H.task_notes(node_jobs(SH.LOCAL_URL, SH.local_token()), me)
        except Exception:  # noqa: BLE001
            pass
    for t in tasks:
        key = TASK + str(t["task"])
        out.setdefault(key, dict(t, path=key))
    return out


def mine_of(requests, me: str = "") -> dict:
    """{job id: request} of the pause/resume requests (core/livestatus.ask_hold) for this computer's jobs."""
    me = me or LS.device()
    return {str(r["job"]): r for r in requests
            if isinstance(r, dict) and r.get("job") and r.get("device") == me and r.get("want") in LS.WAITING}


def merge(local: dict, remote: dict) -> dict:
    """This computer's notes win over the hub's for the same survey; a server task is shown only when no
    note already says which survey it is."""
    notes = dict(remote)
    notes.update(local)
    known = {n.get("task") for k, n in notes.items() if not k.startswith(TASK) and n.get("task")}
    return {k: n for k, n in notes.items() if not (k.startswith(TASK) and n.get("task") in known)}


class LiveBoard(QtCore.QObject):
    changed = QtCore.Signal()
    _done = QtCore.Signal(object)
    _rdone = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.notes: dict[str, dict] = {}
        self.local: dict[str, dict] = {}
        self.remote: dict[str, dict] = {}
        self.holds: dict[str, dict] = {}       # job id -> pause/resume asked from the portal (this computer's)
        self._lholds: dict[str, dict] = {}
        self._rholds: dict[str, dict] = {}
        self.dismissed: dict[str, str] = {}   # path key -> 'updated' of a note cleared here (hidden till it changes)
        self._busy = False
        self._rbusy = False
        self._rt = 0.0                   # when the servers were last asked (NodeODM directly: not so often)
        self._sent: dict[str, tuple[str, float]] = {}
        self._done.connect(self._take)
        self._rdone.connect(self._rtake)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)
        QtCore.QTimer.singleShot(0, self.poll)

    @staticmethod
    def roots() -> list[str]:
        from .page_projects import library_roots
        return library_roots()

    def poll(self):
        """Read the notes in threads (a projects folder or a server on another computer may be slow to
        answer, so the two don't wait for each other)."""
        if not self._busy:
            self._busy = True
            roots = self.roots()

            def run():
                try:
                    notes = LS.read_all(roots)
                    holds = {}
                    for r in roots:
                        holds.update(mine_of(LS.read_holds(r).values()))
                except Exception:  # noqa: BLE001
                    notes = holds = None
                self._done.emit((notes, holds))
            threading.Thread(target=run, daemon=True).start()
        hubs = _hubs()
        if not self._rbusy and time.time() - self._rt >= (2.5 if hubs else 8.0):
            self._rbusy = True
            self._rt = time.time()
            servers, local = _servers(), _server_mode()

            def rrun():
                holds: dict = {}
                try:
                    notes = remote_notes(hubs, servers, local, holds=holds) if (hubs or servers or local) else {}
                except Exception:  # noqa: BLE001
                    notes, holds = None, None
                self._rdone.emit((notes, holds))
            threading.Thread(target=rrun, daemon=True).start()

    def _take(self, got):
        self._busy = False
        notes, holds = got
        if notes is not None:
            self.local, self._lholds = notes, holds
            self._merge()

    def _rtake(self, got):
        self._rbusy = False
        notes, holds = got
        if notes is not None:
            self.remote, self._rholds = notes, holds
            self._merge()

    def _merge(self):
        self.holds = {**self._rholds, **self._lholds}
        notes = merge(self.local, self.remote)
        notes = {k: v for k, v in notes.items()
                 if self.dismissed.get(k) is None or self.dismissed[k] != str(v.get("updated"))}
        old = {k: (v.get("status"), v.get("progress"), v.get("updated")) for k, v in self.notes.items()}
        new = {k: (v.get("status"), v.get("progress"), v.get("updated")) for k, v in notes.items()}
        self.notes = notes
        if old != new:
            self.changed.emit()

    def note(self, path: str) -> dict | None:
        if not path:
            return None
        if path.startswith(TASK):
            return self.notes.get(path)
        return self.notes.get(os.path.normcase(os.path.abspath(path)))

    # ---- writing this computer's runs
    @staticmethod
    def _also() -> list[str]:
        """The shared library, where a run's note also goes when its survey isn't there yet."""
        from .library_sync import shared_library
        s = shared_library()
        return [s] if s and not H.is_mirror(s) else []

    def hub_rel(self, survey_path: str, info: dict | None = None) -> str:
        """The survey's place in the server's library: where it is in this computer's copy of it, or
        where it went when it was copied up, or else its place in this computer's own library."""
        hubs = _hubs()
        for p in (survey_path, _synced(survey_path)):
            for _c, _n, root in hubs:
                if p and LS.root_of(p, [root]):
                    return LS.rel_key(p, root)
        root = LS.root_of(survey_path, self.roots())
        if root:
            return LS.rel_key(survey_path, root)
        info = info or {}
        bits = [str(info.get(k) or "").replace("/", "-") for k in ("customer", "site", "date")]
        return "/".join([b for b in bits if b] + [os.path.basename(survey_path)])

    def _send(self, survey_path: str, info: dict | None):
        hubs = _hubs()
        if not hubs:
            return
        rel = self.hub_rel(survey_path, info)
        if not rel:
            return
        if info is None:
            self._sent.pop(rel, None)
            H.poster().post([c for c, _n, _r in hubs], rel, None)
            return
        note = {"rel": rel, "device": LS.device(), **info}
        sig = json.dumps(note, sort_keys=True, default=str)
        old = self._sent.get(rel)
        now = time.time()
        if old and old[0] == sig and now - old[1] < LS.HEARTBEAT_S:
            return
        self._sent[rel] = (sig, now)
        H.poster().post([c for c, _n, _r in hubs], rel, note)

    def publish(self, survey_path: str, **info):
        if survey_path:
            LS.publisher().publish(survey_path, self.roots(), also=self._also(), **info)
            self._send(survey_path, info)

    def dismiss(self, note: dict):
        """Take a note off every device (a failed run's notice, once it has been dealt with)."""
        path = note.get("path") or ""
        if path and not path.startswith(TASK):
            root = LS.root_of(path, self.roots())
            if root:
                LS._write(root, None, LS.rel_key(path, root))
        hubs = _hubs()
        if hubs and note.get("rel") and not str(note["rel"]).startswith(TASK):
            H.poster().post([c for c, _n, _r in hubs], str(note["rel"]), None)
        for k in [k for k, v in self.notes.items() if v is note or (path and v.get("path") == path)]:
            self.dismissed[k] = str(self.notes[k].get("updated"))
            self.notes.pop(k, None)
            self.local.pop(k, None)
            self.remote.pop(k, None)
        self.changed.emit()
        QtCore.QTimer.singleShot(1500, self.poll)

    def clear(self, survey_path: str):
        if survey_path:
            LS.publisher().clear(survey_path, self.roots(), also=self._also())
            self._send(survey_path, None)
            QtCore.QTimer.singleShot(1500, self.poll)


def _synced(path: str) -> str:
    try:
        from ..core import libsync
        return libsync.synced_target(path)
    except Exception:  # noqa: BLE001
        return ""


_board: LiveBoard | None = None


def board() -> LiveBoard:
    global _board
    if _board is None:
        _board = LiveBoard()
    return _board
