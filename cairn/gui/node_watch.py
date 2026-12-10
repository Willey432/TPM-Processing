"""Live view of what every processing server is doing, read straight from each server (NodeODM /task/list).

The Processing queue shows each device's column live from this, so a survey sent by any computer, or
started on the Photos & processing page, shows its progress there even when the computers don't share a
projects folder."""
from __future__ import annotations

import threading
import time

from PySide6 import QtCore

from ..core import serverhost as SH
from ..engine import odm

POLL_MS = 4000


class NodeWatcher(QtCore.QObject):
    changed = QtCore.Signal()
    _done = QtCore.Signal(object)

    def __init__(self, nodes_fn, parent=None, client_factory=None):
        """nodes_fn() -> [(url, token), …] of the servers to watch."""
        super().__init__(parent)
        self.nodes_fn = nodes_fn
        self.client_factory = client_factory or (lambda url, tok: odm.NodeOdmClient(url, tok, retries=0))
        self.jobs: dict[str, list[SH.ServerJob]] = {}       # url -> its tasks (running first)
        self.state: dict[str, str] = {}                     # url -> "" (fine) or why it can't be read
        self.updated = 0.0
        self._busy = False
        self._done.connect(self._take)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.poll)

    def start(self):
        if not self.timer.isActive():
            self.timer.start(POLL_MS)
            self.poll()

    def stop(self):
        self.timer.stop()

    def poll(self):
        if self._busy:
            return
        nodes = [(u, t) for u, t in self.nodes_fn() if u]
        if not nodes:
            if self.jobs:
                self.jobs, self.state = {}, {}
                self.changed.emit()
            return
        self._busy = True

        def run():
            jobs, state = {}, {}
            for url, tok in nodes:
                try:
                    c = self.client_factory(url, tok)
                    jobs[url] = SH.list_jobs(c)
                    state[url] = ""
                except Exception as exc:  # noqa: BLE001
                    jobs[url] = []
                    state[url] = "wrong token" if "token" in str(exc).lower() else "not reachable"
            self._done.emit((jobs, state))

        threading.Thread(target=run, daemon=True).start()

    def _take(self, res):
        self._busy = False
        jobs, state = res
        old = self._sig()
        self.jobs, self.state, self.updated = jobs, state, time.time()
        if self._sig() != old:
            self.changed.emit()

    def _sig(self):
        return (tuple(sorted(self.state.items())),
                tuple((u, tuple((j.uuid, j.status, round(j.progress))
                                for j in v)) for u, v in sorted(self.jobs.items())))

    def active(self, url: str) -> list[SH.ServerJob]:
        return [j for j in self.jobs.get(url, []) if j.active]

    def known_uuids(self) -> set[str]:
        return {j.uuid for v in self.jobs.values() for j in v}
