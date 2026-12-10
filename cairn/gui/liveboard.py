"""Every device's processing runs, read from the projects folder in the background (core/livestatus)."""
from __future__ import annotations

import threading

from PySide6 import QtCore

from ..core import livestatus as LS

POLL_MS = 3_000


class LiveBoard(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.notes: dict[str, dict] = {}
        self._busy = False
        self._done.connect(self._take)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)
        QtCore.QTimer.singleShot(0, self.poll)

    _done = QtCore.Signal(object)

    @staticmethod
    def roots() -> list[str]:
        from .page_projects import library_roots
        return library_roots()

    def poll(self):
        """Read the notes in a thread (a projects folder on another computer may be slow to answer)."""
        if self._busy:
            return
        self._busy = True
        roots = self.roots()

        def run():
            try:
                notes = LS.read_all(roots)
            except Exception:  # noqa: BLE001
                notes = None
            self._done.emit(notes)

        threading.Thread(target=run, daemon=True).start()

    def _take(self, notes):
        self._busy = False
        if notes is None:
            return
        old = {k: (v.get("status"), v.get("progress"), v.get("updated")) for k, v in self.notes.items()}
        new = {k: (v.get("status"), v.get("progress"), v.get("updated")) for k, v in notes.items()}
        self.notes = notes
        if old != new:
            self.changed.emit()

    def note(self, path: str) -> dict | None:
        import os
        return self.notes.get(os.path.normcase(os.path.abspath(path))) if path else None

    # ---- writing this computer's runs
    @staticmethod
    def _also() -> list[str]:
        """The shared library, where a run's note also goes when its survey isn't there yet."""
        from .library_sync import shared_library
        s = shared_library()
        return [s] if s else []

    def publish(self, survey_path: str, **info):
        if survey_path:
            LS.publisher().publish(survey_path, self.roots(), also=self._also(), **info)

    def clear(self, survey_path: str):
        if survey_path:
            LS.publisher().clear(survey_path, self.roots(), also=self._also())
            QtCore.QTimer.singleShot(1500, self.poll)


_board: LiveBoard | None = None


def board() -> LiveBoard:
    global _board
    if _board is None:
        _board = LiveBoard()
    return _board
