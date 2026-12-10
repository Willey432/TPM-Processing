"""'This computer is the processing server' panel for the Processing queue page.

When server mode is on, it shows every job the local NodeODM has been sent (from this computer or a
laptop), refreshed every few seconds in the background, plus the address and the real token the other
computers need."""
from __future__ import annotations

import sys
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ..core import fullpower
from ..core import serverhost as SH
from ..engine import odm
from .common import STATUS, T, Worker, muted, settings

POLL_MS = 5000
TOKEN_TTL = 60.0
POWER_TTL = 60.0                 # how often the CPU / memory / power plan check runs again


def server_mode() -> bool:
    """On when the user switched it on; until they choose, on when this computer runs the server."""
    v = settings().value("server_mode", None)
    if v is None:
        return bool(SH.local_token())
    return v in (True, "true", "1", 1)


def set_server_mode(on: bool):
    settings().setValue("server_mode", "true" if on else "false")


def job_color(status: str) -> str:
    return {"running": T["accent_text"], "finished": STATUS["good"], "failed": STATUS["critical"]}.get(
        status, T["ink2"])


class ServerPanel(QtWidgets.QFrame):
    CAN_SET_POWER = sys.platform == "win32"         # .wslconfig, powercfg and Docker Desktop are Windows'
    COLS = ["Job", "Sent from", "Status", "Progress", "Photos", "Sent", "Run time"]

    def __init__(self, parent=None, client_factory=None):
        super().__init__(parent)
        from .page_batch import ProgressDelegate
        self.setObjectName("card")
        self._client_factory = client_factory or (lambda token: odm.NodeOdmClient(SH.LOCAL_URL, token, retries=0))
        self._token, self._token_t = "", 0.0
        self._worker = None
        self._jobs: list[SH.ServerJob] = []
        self._addresses: list[tuple[str, str]] | None = None
        self._power = None               # fullpower.Power: what processing gets of this PC
        self._power_t = 0.0
        self._power_job = None
        self._check_power = fullpower.check

        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(14, 10, 14, 10)
        v.setSpacing(6)
        top = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel("<b>This computer is the processing server</b>")
        top.addWidget(self.title)
        top.addSpacing(10)
        self.state = muted("checking…")
        top.addWidget(self.state, 1)
        self.btn_start = QtWidgets.QPushButton("Start server")
        self.btn_start.setToolTip("Open processing_server.bat to start the server (Docker must be running)")
        self.btn_start.clicked.connect(self.start_server)
        self.btn_start.hide()
        top.addWidget(self.btn_start)
        self.btn_token = QtWidgets.QPushButton("Copy token")
        self.btn_token.setToolTip("Copy the token the server is really using, to paste on a laptop")
        self.btn_token.clicked.connect(self.copy_token)
        top.addWidget(self.btn_token)
        self.btn_log = QtWidgets.QPushButton("View log")
        self.btn_log.clicked.connect(self.view_log)
        top.addWidget(self.btn_log)
        self.btn_cancel = QtWidgets.QPushButton("Cancel job")
        self.btn_cancel.clicked.connect(self.cancel_job)
        top.addWidget(self.btn_cancel)
        v.addLayout(top)

        prow = QtWidgets.QHBoxLayout()
        self.power = muted("")
        self.power.setWordWrap(True)
        prow.addWidget(self.power, 1)
        self.btn_full = QtWidgets.QPushButton("Use all of this PC")
        self.btn_full.setObjectName("primary")
        self.btn_full.setToolTip("Let every survey use all of this PC's memory and CPU threads, on the High "
                                 "performance power plan, without sleeping (Docker restarts once)")
        self.btn_full.clicked.connect(self.use_full_power)
        self.btn_full.hide()
        prow.addWidget(self.btn_full)
        v.addLayout(prow)

        self.addr = muted("")
        self.addr.setWordWrap(True)
        self.addr.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        v.addWidget(self.addr)

        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setTextElideMode(QtCore.Qt.ElideRight)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for c, w in ((1, 120), (2, 80), (3, 120), (4, 60), (5, 90), (6, 90)):
            self.table.setColumnWidth(c, w)
        self.table.setItemDelegateForColumn(3, ProgressDelegate(self.table))
        self.table.setMinimumHeight(90)
        self.table.setMaximumHeight(200)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.doubleClicked.connect(lambda _i: self.view_log())
        v.addWidget(self.table)
        self.empty = muted("No jobs on the server yet. Surveys sent here from this computer or a laptop show "
                           "up as soon as they arrive.")
        self.empty.setWordWrap(True)
        v.addWidget(self.empty)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self._update_buttons()

    # -------------------------------------------------------------- polling
    def setVisible(self, on):  # noqa: N802  (Qt name)
        super().setVisible(on)
        if on:
            self.refresh()
            self.timer.start(POLL_MS)
        else:
            self.timer.stop()

    def token(self) -> str:
        if not self._token or time.time() - self._token_t > TOKEN_TTL:
            self._token, self._token_t = SH.local_token(), time.time()
        return self._token

    def refresh(self):
        if self._worker is not None:
            return

        def job(_progress):
            if self._addresses is None:
                self._addresses = SH.addresses()
            tok = self.token()
            c = self._client_factory(tok)
            power = None
            if time.time() - self._power_t > POWER_TTL:
                try:
                    power = self._check_power()
                except Exception:  # noqa: BLE001
                    power = None
            try:
                return ("ok", (SH.list_jobs(c), SH.uses_gpu(), power))
            except odm.NodeOdmError as exc:
                return ("token" if "token" in str(exc).lower() else "error", str(exc))
            except Exception as exc:  # noqa: BLE001
                return ("down", str(exc))

        w = Worker(job, self)
        w.done.connect(self._got)
        w.failed.connect(lambda msg: self._got(("down", msg)))
        w.finished.connect(lambda: setattr(self, "_worker", None))
        self._worker = w
        w.start()

    def _got(self, res):
        kind, val = res
        self._render_addresses()
        if kind == "ok":
            jobs, gpu, power = val
            if power is not None:
                self._power, self._power_t = power, time.time()
            self._show_power()
            self.btn_start.hide()
            self._show_jobs(jobs)
            hw = {True: " · using the NVIDIA GPU", False: " · CPU only (no GPU)"}.get(gpu, "")
            self.state.setText("· " + SH.summary(jobs) + hw)
            return
        self._show_jobs([])
        if kind == "token":
            self._token = ""
            self.state.setText("· the server is running but refused its own token — restart the server "
                               "(processing_server.bat in the TPM Processing folder)")
        elif kind == "error":
            self.state.setText(f"· the server answered with an error: {val[:160]}")
        else:
            self.btn_start.setVisible(bool(SH.server_script()))
            self.state.setText("· the server isn't running. Start Docker Desktop, then start the server.")
        self.empty.setText("Jobs show here once the server is running.")

    def _show_power(self):
        """What processing gets of this PC, and the button when it isn't all of it."""
        pw = self._power
        if pw is None or not pw.docker:
            self.power.setText("")
            self.btn_full.hide()
            return
        if pw.full:
            self.power.setText(f"Every survey gets all of this PC, one at a time: {pw.describe()}.")
            self.btn_full.hide()
        else:
            self.power.setText(f"<span style='color:{STATUS['warning']}'>Not all of this PC goes to processing: "
                               + "; ".join(pw.problems()) + ".</span> " + pw.describe())
            self.btn_full.setVisible(self.CAN_SET_POWER)

    def use_full_power(self):
        if self._power_job is not None:
            return
        busy = [j for j in self._jobs if j.status == "running"]
        if busy:
            QtWidgets.QMessageBox.information(
                self, "Use all of this PC",
                f"{busy[0].name} is processing right now. Docker has to restart for this, which would start it "
                "again from the beginning, so do it once the server is idle (or run processing_server.bat full).")
            return
        if QtWidgets.QMessageBox.question(
                self, "Use all of this PC",
                "Every survey will get all of this PC's CPU threads and all but a few GB of its memory, the power "
                "plan is set to High performance and the PC won't sleep while plugged in.\n\nDocker restarts "
                "once to take it (about a minute); the server starts again by itself.") != QtWidgets.QMessageBox.Yes:
            return
        self.btn_full.setEnabled(False)
        self.power.setText("Setting the server to use all of this PC… (Docker is restarting)")
        said = []

        def job(_p):
            code = fullpower.apply(restart=True, log=said.append)
            return code, fullpower.check()

        def done(res):
            self._power_job = None
            self.btn_full.setEnabled(True)
            code, pw = res
            self._power, self._power_t = pw, time.time()
            self._show_power()
            if not pw.full:
                QtWidgets.QMessageBox.information(self, "Use all of this PC", "\n".join(said))
            self.refresh()

        def failed(msg):
            self._power_job = None
            self.btn_full.setEnabled(True)
            QtWidgets.QMessageBox.warning(self, "Use all of this PC", msg)

        w = Worker(job, self)
        w.done.connect(done)
        w.failed.connect(failed)
        self._power_job = w
        w.start()

    def _render_addresses(self):
        parts = [f"<b>{a}</b> ({why})" for a, why in (self._addresses or [])]
        self.addr.setText("Laptops send surveys to " + " or ".join(parts) + ", with the token from "
                          "<b>Copy token</b>." if parts else "")

    def _show_jobs(self, jobs: list[SH.ServerJob]):
        keep = self.selected_uuid()
        self._jobs = jobs
        self.table.setRowCount(len(jobs))
        now = time.time()
        for r, j in enumerate(jobs):
            cells = [j.name, j.sender or "—", j.status, "", str(j.images or ""), SH.age(j.created, now),
                     SH.duration(j.run_s) if j.run_s else ""]
            for c, text in enumerate(cells):
                it = QtWidgets.QTableWidgetItem(text)
                if c == 0:
                    it.setData(QtCore.Qt.UserRole + 1, j.uuid)
                    it.setToolTip(j.error or j.name)
                if c == 2:
                    it.setForeground(QtGui.QColor(job_color(j.status)))
                    if j.error:
                        it.setToolTip(j.error)
                if c == 3:
                    it.setData(QtCore.Qt.UserRole, round(j.progress) if j.status == "running" else
                               (100 if j.status == "finished" else None))
                self.table.setItem(r, c, it)
            if j.uuid == keep:
                self.table.selectRow(r)
        self.table.setVisible(bool(jobs))
        self.empty.setVisible(not jobs)
        if not jobs:
            self.empty.setText("No jobs on the server yet. Surveys sent here from this computer or a laptop "
                               "show up as soon as they arrive.")
        self._update_buttons()

    # -------------------------------------------------------------- actions
    def selected_uuid(self) -> str:
        r = self.table.currentRow()
        if r < 0 or not self.table.selectionModel().hasSelection():
            return ""
        it = self.table.item(r, 0)
        return it.data(QtCore.Qt.UserRole + 1) if it else ""

    def selected_job(self) -> SH.ServerJob | None:
        u = self.selected_uuid()
        return next((j for j in self._jobs if j.uuid == u), None)

    def _update_buttons(self):
        j = self.selected_job()
        self.btn_log.setEnabled(j is not None)
        self.btn_cancel.setEnabled(j is not None and j.active)

    def copy_token(self):
        tok = SH.local_token()
        if tok:
            QtWidgets.QApplication.clipboard().setText(tok)
            self.btn_token.setText("✓  Copied")
            QtCore.QTimer.singleShot(1800, lambda: self.btn_token.setText("Copy token"))
        else:
            QtWidgets.QMessageBox.information(
                self, "No token", "The server's token wasn't found. Start the server with processing_server.bat.")

    def start_server(self):
        if SH.start_server():
            self.state.setText("· starting the server… (this can take a minute)")
        else:
            QtWidgets.QMessageBox.information(
                self, "Start server", "Run processing_server.bat from the TPM Processing folder to start the server.")

    def cancel_job(self):
        j = self.selected_job()
        if not j or not j.active:
            return
        who = f" (sent from {j.sender})" if j.sender else ""
        if QtWidgets.QMessageBox.question(
                self, "Cancel job", f"Stop {j.name}{who} on this server?\n\nThe computer that sent it will show "
                                    "it as failed.") != QtWidgets.QMessageBox.Yes:
            return
        try:
            self._client_factory(self.token()).cancel(j.uuid)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Cancel job", f"Couldn't cancel the job: {exc}")
        self.refresh()

    def view_log(self):
        j = self.selected_job()
        if not j:
            return
        try:
            lines = self._client_factory(self.token()).output(j.uuid, -300)
        except Exception as exc:  # noqa: BLE001
            lines = [f"Couldn't read the log: {exc}"]
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(f"Server log — {j.name}")
        dlg.resize(820, 520)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(muted(f"Last {len(lines)} lines · {j.status}" + (f" · {j.error}" if j.error else "")))
        txt = QtWidgets.QPlainTextEdit("\n".join(lines))
        txt.setReadOnly(True)
        txt.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        txt.moveCursor(QtGui.QTextCursor.End)
        lay.addWidget(txt)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        dlg.exec()

    def shutdown(self):
        self.timer.stop()
        if self._worker is not None:
            self._worker.wait(3000)
