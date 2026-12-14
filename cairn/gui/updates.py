"""Check for updates on the laptop app: the sidebar's version button and Help › Check for updates.

The check and the download run on a worker thread, so the window never freezes while a new version comes
down; the progress shows here. A version that is ready installs now (TPM Processing saves, closes and opens
again) or by itself the next time TPM Processing is closed.
"""
from __future__ import annotations

import threading

from PySide6 import QtCore, QtWidgets

from .. import APP_NAME


def _mb(n: int) -> str:
    return f"{n / 1e6:.0f} MB"


class UpdateDialog(QtWidgets.QDialog):
    """Checks GitHub for a newer version (``updater``: core.releases.AutoUpdater), shows the download, and
    offers to install it. ``pending``: (info, path) of a version already downloaded in the background.
    After it closes, ``install_now`` says whether to install straight away."""
    _progress = QtCore.Signal(int, int)
    _done = QtCore.Signal(str)

    def __init__(self, updater, parent=None, pending=None):
        super().__init__(parent)
        self.setWindowTitle("Check for updates")
        self.setMinimumWidth(460)
        self.updater = updater
        self.install_now = False
        self._busy = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(12)
        self.title = QtWidgets.QLabel(f"{APP_NAME} {updater.current}")
        self.title.setObjectName("h1")
        self.msg = QtWidgets.QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(10)
        lay.addWidget(self.title)
        lay.addWidget(self.msg)
        lay.addWidget(self.bar)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.again_btn = QtWidgets.QPushButton("Check again")
        self.later_btn = QtWidgets.QPushButton("Later")
        self.later_btn.setToolTip(f"It installs by itself the next time you close {APP_NAME}.")
        self.install_btn = QtWidgets.QPushButton("Install now")
        self.install_btn.setObjectName("primary")
        self.close_btn = QtWidgets.QPushButton("Close")
        for b in (self.again_btn, self.later_btn, self.install_btn, self.close_btn):
            row.addWidget(b)
        lay.addLayout(row)
        self.again_btn.clicked.connect(self.start)
        self.later_btn.clicked.connect(self.accept)
        self.install_btn.clicked.connect(self._install)
        self.close_btn.clicked.connect(self.accept)
        self._progress.connect(self._show_progress)
        self._done.connect(self._finished)
        if pending:
            self._ready(pending[0])
        else:
            self.start()

    # ---- the check, off the screen's thread
    def start(self):
        self._busy = True
        self.msg.setText("Checking GitHub for a newer version…")
        self.bar.setRange(0, 0)                       # (busy)
        self.bar.show()
        self._buttons(close=True)
        threading.Thread(target=self._run, daemon=True, name="tpm-update-check").start()

    def _run(self):
        try:
            msg = self.updater.check(progress=self._emit_progress)
        except Exception as exc:  # noqa: BLE001
            msg = f"Couldn't check for updates: {exc}"
        try:
            self._done.emit(msg)
        except RuntimeError:                          # (the window was closed meanwhile)
            pass

    def _emit_progress(self, got, total):
        try:
            self._progress.emit(int(got), int(total))
        except RuntimeError:                          # (the window is gone: the download carries on)
            pass

    def _show_progress(self, got: int, total: int):
        if total > 0:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * got / total))
            self.msg.setText(f"Downloading the new version… {_mb(got)} of {_mb(total)}")
        else:
            self.msg.setText(f"Downloading the new version… {_mb(got)}")

    def _finished(self, msg: str):
        self._busy = False
        if self.updater.state == "ready" and self.updater.ready:
            self._ready(self.updater.ready[0])
            return
        self.bar.hide()
        self.msg.setText(msg)
        self._buttons(again=True, close=True)

    # ---- a version ready to install
    def _ready(self, info: dict):
        self.bar.hide()
        self.msg.setText(
            f"Version {info['version']} is ready to install.\n\n"
            f"Install now: {APP_NAME} saves your survey, closes, and opens again in about a minute.\n"
            f"Later: it installs by itself the next time you close {APP_NAME}.")
        self._buttons(later=True, install=True)
        self.install_btn.setFocus()

    def _install(self):
        self.install_now = True
        self.accept()

    def _buttons(self, again=False, later=False, install=False, close=False):
        self.again_btn.setVisible(again)
        self.later_btn.setVisible(later)
        self.install_btn.setVisible(install)
        self.close_btn.setVisible(close)
        self.close_btn.setText("Close" if not self._busy else "Close (keeps going)")
        self.adjustSize()                             # (the message's new length)
