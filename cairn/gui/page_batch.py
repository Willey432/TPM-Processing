"""Processing queue page: surveys waiting for, or running on, each processing device (NodeODM servers),
in the order each will run, with when each should be done. Finished surveys land in Projects."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6 import QtCore, QtGui, QtWidgets

from ..core import batch as B
from ..core import workload as W
from ..core.exif import list_images
from ..engine import odm
from .common import STATUS, T, ValueCombo, card, fit_wrapped, h1, muted, nav_icon, open_path, run_task, settings
from .. import APP_NAME, documents_folder

def status_color(status: str) -> str:
    """Text colour for a job status (follows the light / dark theme)."""
    return {"uploading": T["accent_text"], "processing": T["accent_text"], "downloading": T["accent_text"],
            "reporting": T["accent_text"], "review": T["review"], "delivered": STATUS["good"],
            "failed": STATUS["critical"]}.get(status, T["ink2"])
COLS = ["#", "Site", "Customer", "Images", "Status", "Progress", "Server", "Est. time", "Done", "Details"]


def _host() -> str:
    import socket
    return socket.gethostname()


def default_queue_path() -> str:
    return os.path.join(documents_folder("Batch"), "queue.json")


SERVER_HELP = (
    "<b>Your desktop as the processing server.</b> On the desktop, run <code>processing_server.bat</code> from the "
    f"{APP_NAME} folder: it starts NodeODM (OpenDroneMap's processing server) in Docker and shows the address and "
    "token to enter here.<br>"
    "<b>From anywhere:</b> install <a href='https://tailscale.com/download'>Tailscale</a> on both computers "
    "and sign in with the same account, then use the desktop's Tailscale name, e.g. "
    "<code>http://desktop:3000</code>. Never forward port 3000 on your router.<br>"
    f"Photos are uploaded while {APP_NAME} is open and online; after that the laptop can be closed. The results "
    f"are downloaded the next time {APP_NAME} is open and can reach the desktop.")


class ServerDialog(QtWidgets.QDialog):
    """Name, address and token of a NodeODM server, with a connection test."""

    def __init__(self, node: B.Node | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Processing server")
        self.resize(600, 380)
        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.name = QtWidgets.QLineEdit(node.label if node else "Desktop")
        self.name.setPlaceholderText("e.g. Desktop")
        self.url = QtWidgets.QLineEdit(node.url if node else "")
        self.url.setPlaceholderText("http://desktop:3000   (the desktop's name or Tailscale address)")
        self.token = QtWidgets.QLineEdit(node.token if node else "")
        self.token.setEchoMode(QtWidgets.QLineEdit.Password)
        self.token.setPlaceholderText("the token processing_server.bat shows (empty if none)")
        form.addRow("Name", self.name)
        form.addRow("Address", self.url)
        show = QtWidgets.QPushButton("Show")
        show.setCheckable(True)
        show.toggled.connect(lambda on: (self.token.setEchoMode(QtWidgets.QLineEdit.Normal if on else
                                                                QtWidgets.QLineEdit.Password),
                                         show.setText("Hide" if on else "Show")))
        trow = QtWidgets.QHBoxLayout()
        trow.setContentsMargins(0, 0, 0, 0)
        trow.addWidget(self.token, 1)
        trow.addWidget(show)
        form.addRow("Token", trow)
        lay.addLayout(form)
        tr = QtWidgets.QHBoxLayout()
        tb = QtWidgets.QPushButton("Test connection")
        tb.clicked.connect(self.test)
        tr.addWidget(tb)
        self.result = muted("")
        self.result.setWordWrap(True)
        tr.addWidget(self.result, 1)
        lay.addLayout(tr)
        help_ = fit_wrapped(muted(SERVER_HELP))
        help_.setOpenExternalLinks(True)
        lay.addWidget(help_)
        lay.addStretch(1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._worker = None

    def address(self) -> str:
        url = self.url.text().strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            url = "http://" + url
        if url and url.count(":") == 1:          # no port given: NodeODM's
            url += ":3000"
        return url

    def test(self):
        url, token = self.address(), odm.clean_token(self.token.text())
        if not url:
            self.result.setText("Enter the address first.")
            return
        self.result.setText("Connecting…")

        def job(_progress):
            return odm.NodeOdmClient(url, token, retries=0).info()

        def done(info):
            q = info.get("taskQueueCount", 0)
            mem = info.get("availableMemory")
            cores = info.get("cpuCores")
            extra = ", ".join(x for x in (f"{cores} CPU cores" if cores else "",
                                           f"{mem / 2 ** 30:.0f} GB free memory" if mem else "",
                                           f"{q} task(s) waiting" if q else "") if x)
            self.result.setText(f"<span style='color:{STATUS['good']}'>✔ Connected</span> · NodeODM "
                                f"{info.get('version', '?')} · {info.get('engine', 'odm')} "
                                f"{info.get('engineVersion', '')}" + (f" · {extra}" if extra else ""))

        def failed(msg):
            if "token" in msg.lower():
                self.result.setText(f"<span style='color:{STATUS['critical']}'>✖ Wrong token.</span> On the server "
                                    "computer open TPM Processing › Processing queue and press <b>Copy token</b>, "
                                    "then paste it here with Ctrl+V. Press Show to check it.")
                return
            self.result.setText(f"<span style='color:{STATUS['critical']}'>✖ {msg[:300]}</span><br>Is the desktop on, "
                                "Docker running and processing_server.bat started? Away from home: is Tailscale "
                                "connected on both computers?")

        from .common import Worker
        w = Worker(job, self)
        w.done.connect(done)
        w.failed.connect(failed)
        self._worker = w
        w.start()

    def _ok(self):
        if not self.address():
            self.result.setText("Enter the server's address.")
            return
        self.accept()

    def node(self) -> B.Node:
        return B.Node(self.address(), odm.clean_token(self.token.text()), label=self.name.text().strip())


class ProgressDelegate(QtWidgets.QStyledItemDelegate):
    def paint(self, painter, option, index):
        v = index.data(QtCore.Qt.UserRole)
        if v is None:
            return super().paint(painter, option, index)
        opt = QtWidgets.QStyleOptionProgressBar()
        opt.rect = option.rect.adjusted(4, 5, -4, -5)
        opt.minimum, opt.maximum, opt.progress = 0, 100, int(v)
        opt.text, opt.textVisible = f"{int(v)}%", True
        QtWidgets.QApplication.style().drawControl(QtWidgets.QStyle.CE_ProgressBar, opt, painter)


# -------------------------------------------------------------------- dialogs
class BatchSettingsDialog(QtWidgets.QDialog):
    def __init__(self, st: B.BatchSettings, parent=None):
        super().__init__(parent)
        self.st = st
        self.setWindowTitle("Batch settings")
        self.setMinimumWidth(600)
        f = QtWidgets.QFormLayout(self)
        self.preset = QtWidgets.QComboBox()
        for k, v in odm.PRESETS.items():
            self.preset.addItem(v["label"], k)
        self.preset.setCurrentIndex(max(0, self.preset.findData(st.preset)))
        self.out = QtWidgets.QLineEdit(st.output_root)
        self.out.setPlaceholderText(f"next to the queue file (…\\{os.path.basename(documents_folder('Batch'))}\\Sites)")
        self.deliver = QtWidgets.QLineEdit(st.delivery_root)
        self.deliver.setPlaceholderText("e.g. a OneDrive / Dropbox / shared folder customers can reach")
        self.split = ValueCombo((0, 500, 750, 1000, 1500, 2000, 3000, 5000), "{:g} images", st.split_threshold,
                                labels={0: "never"}, exact=True)
        self.split_size = ValueCombo((200, 300, 400, 500, 750, 1000, 1500), "{:g} images", st.split_size,
                                     exact=True)
        self.prefetch = QtWidgets.QCheckBox("Upload the next site while a server is still busy")
        self.prefetch.setChecked(st.prefetch)
        self.remove = QtWidgets.QCheckBox("Delete finished tasks from the server after downloading")
        self.remove.setChecked(st.remove_from_node)
        self.units = QtWidgets.QComboBox()
        self.units.addItem("US (ft, yd³, tons)", "us")
        self.units.addItem("Metric (m, m³, t)", "metric")
        self.units.setCurrentIndex(max(0, self.units.findData(st.units)))
        self.company = QtWidgets.QLineEdit(st.company)
        self.contact = QtWidgets.QLineEdit(st.company_contact)
        self.by = QtWidgets.QLineEdit(st.prepared_by)
        self.logo = QtWidgets.QLineEdit(st.logo_path)
        fm = QtWidgets.QHBoxLayout()
        self.fmt = {}
        for k, lab in (("csv", "CSV"), ("xlsx", "Excel"), ("pdf", "PDF"), ("png", "PNG map")):
            c = QtWidgets.QCheckBox(lab)
            c.setChecked(getattr(st, k))
            self.fmt[k] = c
            fm.addWidget(c)
        fm.addStretch(1)
        self.rtk = ValueCombo((0, 50, 75, 80, 90, 95, 98, 100), "{:g} %", st.min_rtk_fixed_pct,
                              labels={0: "no check"}, exact=True)

        f.addRow(h1("Processing"))
        f.addRow("Default quality", self.preset)
        f.addRow("Split sites larger than", self.split)
        f.addRow("Sub-model size", self.split_size)
        f.addRow(self.prefetch)
        f.addRow(self.remove)
        f.addRow(h1("Output"))
        f.addRow("Site folders in", self.out)
        f.addRow("Deliver approved reports to", self.deliver)
        f.addRow("Report files", fm)
        f.addRow("Units (new sites)", self.units)
        f.addRow("Flag RTK fixed below", self.rtk)
        f.addRow(h1("Report header (new sites)"))
        f.addRow("Your company", self.company)
        f.addRow("Phone / email", self.contact)
        f.addRow("Prepared by", self.by)
        f.addRow("Logo", self.logo)
        f.addRow(muted("Sites with a previous survey keep that survey's units and header."))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def apply(self):
        s = self.st
        s.preset = self.preset.currentData()
        s.output_root, s.delivery_root = self.out.text().strip(), self.deliver.text().strip()
        s.split_threshold, s.split_size = int(self.split.value()), int(self.split_size.value())
        s.prefetch, s.remove_from_node = self.prefetch.isChecked(), self.remove.isChecked()
        s.units = self.units.currentData()
        s.company, s.company_contact = self.company.text().strip(), self.contact.text().strip()
        s.prepared_by, s.logo_path = self.by.text().strip(), self.logo.text().strip()
        for k, c in self.fmt.items():
            setattr(s, k, c.isChecked())
        s.min_rtk_fixed_pct = self.rtk.value()


# ----------------------------------------------------------------------- page
class BatchPage(QtWidgets.QWidget):
    def __init__(self, state, open_project=None, parent=None):
        super().__init__(parent)
        self.state = state
        self.open_project = open_project
        path = settings().value("batch_queue", default_queue_path())
        try:
            self.q = B.BatchQueue.load(path)
        except Exception:  # noqa: BLE001
            self.q = B.BatchQueue(default_queue_path())
        self.runner = B.BatchRunner(self.q, on_change=self._changed)
        self._dirty = True
        self._workers = []
        self._last_status = {j.id: j.status for j in self.q.jobs}
        self.history = W.History()

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(h1("Processing queue"))
        top.addSpacing(12)
        self.run_state = muted("")
        top.addWidget(self.run_state)
        top.addStretch(1)
        b = QtWidgets.QPushButton("Settings…")
        b.clicked.connect(self.edit_settings)
        top.addWidget(b)
        self.start_btn = QtWidgets.QPushButton("Start queue")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.toggle)
        top.addWidget(self.start_btn)
        root.addLayout(top)
        root.addWidget(muted(
            "Surveys sent from Photos &amp; processing wait here for a device. Each device shows what it is "
            "running and what is waiting for it, in order, with when each should be done. Use ▲ / ▼ to change "
            "the order on a device, or <b>Move to</b> to send a survey to another device. Finished surveys go "
            "into Projects (Customer › Site › Section › date) and show on the Status page."))

        cards = QtWidgets.QHBoxLayout()
        self.kpis = {}
        for key, title in (("queued", "Waiting"), ("active", "Processing now"), ("images", "Photos to process"),
                           ("failed", "Failed")):
            fr, lab = card(title)
            self.kpis[key] = lab
            cards.addWidget(fr)
        self.btn_clear_failed = QtWidgets.QPushButton("Clear failed")
        self.btn_clear_failed.setToolTip("Take every failed survey off the queue (this computer's, and the failed "
                                         "notices from other devices). The surveys themselves are kept.")
        self.btn_clear_failed.clicked.connect(self.clear_failed)
        self.btn_clear_failed.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Fixed)
        cards.addWidget(self.btn_clear_failed, 0, QtCore.Qt.AlignVCenter)
        self.btn_clear_deleted = QtWidgets.QPushButton("Clear deleted surveys")
        self.btn_clear_deleted.setToolTip("Take every survey that is no longer in the library off the queue and "
                                          "the Status page (here, on the server and on the other computers).")
        self.btn_clear_deleted.clicked.connect(self.clear_deleted)
        self.btn_clear_deleted.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Fixed)
        cards.addWidget(self.btn_clear_deleted, 0, QtCore.Qt.AlignVCenter)
        root.addLayout(cards)

        from .server_panel import ServerPanel, server_mode
        self.server_panel = ServerPanel(self)
        self._sm_on = server_mode()
        self.server_panel.setVisible(self._sm_on)
        root.addWidget(self.server_panel)

        self.srv_scroll = QtWidgets.QScrollArea()
        self.srv_scroll.setWidgetResizable(True)
        self.srv_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.srv_box = QtWidgets.QWidget()
        self.srv_lay = QtWidgets.QHBoxLayout(self.srv_box)
        self.srv_lay.setContentsMargins(0, 0, 0, 0)
        self.srv_lay.setSpacing(12)
        self.srv_scroll.setWidget(self.srv_box)
        self._srv_sig = None
        self._sel_id = None
        root.addWidget(self.srv_scroll, 1)

        self.btn_servers = QtWidgets.QToolButton()
        self.btn_servers.setText("Devices and servers")
        self.btn_servers.setCheckable(True)
        self.btn_servers.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.btn_servers.setArrowType(QtCore.Qt.RightArrow)
        root.addWidget(self.btn_servers)
        g = QtWidgets.QGroupBox("Processing servers")
        gl = QtWidgets.QVBoxLayout(g)
        sm = QtWidgets.QHBoxLayout()
        self.btn_server_mode = QtWidgets.QPushButton()
        self.btn_server_mode.setCheckable(True)
        self.btn_server_mode.setChecked(self._sm_on)
        self.btn_server_mode.setToolTip(
            "On: this computer runs the processing server (processing_server.bat). The top of this page then "
            "shows every job the server has been sent, from this computer or a laptop.")
        self.btn_server_mode.toggled.connect(self._server_mode_toggled)
        self._server_mode_toggled(self.btn_server_mode.isChecked(), save=False)
        sm.addWidget(self.btn_server_mode)
        sm.addStretch(1)
        gl.addLayout(sm)
        self.nodes = QtWidgets.QTableWidget(0, 4)
        self.nodes.setHorizontalHeaderLabels(["Name", "Server address", "Jobs", "Status"])
        self.nodes.horizontalHeaderItem(2).setToolTip("Sites processed at the same time on this server")
        self.nodes.verticalHeader().setVisible(False)
        self.nodes.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.nodes.setColumnWidth(0, 90)
        self.nodes.setColumnWidth(2, 40)
        self.nodes.setColumnWidth(3, 100)
        self.nodes.setTextElideMode(QtCore.Qt.ElideMiddle)
        self.nodes.doubleClicked.connect(lambda idx: self.edit_node() if idx.column() in (0, 1) else None)
        self.nodes.setMaximumHeight(150)
        self.nodes.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.nodes.itemChanged.connect(self._node_edited)
        gl.addWidget(self.nodes)
        nb = QtWidgets.QHBoxLayout()
        for text, fn in (("Add…", self.add_node), ("Edit…", self.edit_node), ("Remove", self.remove_node),
                         ("Check", self.check_nodes), ("Update server…", self.update_server)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            nb.addWidget(b)
        nb.addStretch(1)
        gl.addLayout(nb)
        hl = muted(SERVER_HELP + "<br>With ClusterODM, enter only the ClusterODM address and set <i>Jobs</i> to "
                                 "the number of nodes behind it.")
        hl.setWordWrap(True)
        hl.setOpenExternalLinks(True)
        hl.hide()
        how = QtWidgets.QToolButton()
        how.setText("How to set up a server")
        how.setCheckable(True)
        how.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        how.setArrowType(QtCore.Qt.RightArrow)
        how.toggled.connect(lambda on: (hl.setVisible(on), how.setArrowType(
            QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)))
        nb.addWidget(how)
        gl.addWidget(hl)
        g.setTitle("")
        g.hide()
        self.btn_servers.toggled.connect(lambda on: (g.setVisible(on), self.btn_servers.setArrowType(
            QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)))
        root.addWidget(g)
        self.queue_lbl = muted("")
        self.queue_lbl.setWordWrap(True)
        self.queue_lbl.hide()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(700)
        from .liveboard import board
        self._live_sent: set = set()
        self._live_t = 0.0
        board().changed.connect(self._live_changed)
        from .node_watch import NodeWatcher
        self.watch = NodeWatcher(lambda: [(n.url, n.token) for n in list(self.q.nodes) if n.enabled], self)
        self.watch.changed.connect(self._live_changed)
        self._fill_nodes()
        self._render()
        if any(j.status in B.ACTIVE for j in self.q.jobs) and self.q.nodes:
            self.runner.start()          # carry on with what was running when the program closed

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self.watch.start()               # each server's live tasks, read while this page is open
        from .liveboard import board
        board().poll()

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self.watch.stop()

    def _server_mode_toggled(self, on: bool, save: bool = True):
        from .server_panel import set_server_mode
        self.btn_server_mode.setText("✓  This computer is the processing server: on" if on
                                     else "This computer is the processing server: off")
        if save:
            set_server_mode(on)
            self.server_panel.setVisible(on)

    # ------------------------------------------------------------- plumbing
    def _changed(self, _job=None):
        self._dirty = True               # called from worker threads; the timer repaints

    def _live_changed(self):
        for url, tasks in list(self.watch.jobs.items()):
            try:
                W.learn_from_server(self.history, url, tasks)
            except Exception:  # noqa: BLE001
                pass
        self._srv_sig = None
        self._dirty = True

    def _publish_live(self, force=False):
        """Tell every device how this computer's queue is doing (see core/livestatus)."""
        import time as _t
        if not force and _t.time() - self._live_t < 3:
            return
        self._live_t = _t.time()
        from .liveboard import board
        fc = getattr(self, "_forecast", {}) or {}
        with self.q.lock:
            jobs = list(self.q.jobs)
            names = {n.url: n.label or n.url.split("://", 1)[-1] for n in self.q.nodes}
        cols = self.device_jobs(jobs, fc)
        pos = {}
        for url, items in cols.items():
            k = 0
            for j in items:
                if j.status == "queued":
                    k += 1
                    pos[j.id] = (k, url)
                else:
                    pos[j.id] = (0, url)
        now_sent = set()
        for j in jobs:
            if not j.project_path:
                continue
            if j.status in ("queued", "held", "failed") + B.ACTIVE:
                f = fc.get(j.id)
                k, url = pos.get(j.id, (0, j.node or j.node_pref))
                board().publish(j.project_path, status=j.status, progress=round(j.progress or 0),
                                stage=j.message, where=names.get(j.node or url, "") or "the first free device",
                                user=j.added_by, images=j.image_count, position=k,
                                eta=f.done.isoformat(timespec="minutes") if f and f.done else "",
                                customer=j.customer, site=j.site, date=os.path.basename(os.path.dirname(j.project_path)),
                                job=j.id, task=j.task_uuid or "",
                                error=j.message if j.status == "failed" else "")
                now_sent.add(j.project_path)
        for path in self._live_sent - now_sent:
            board().clear(path)
        self._live_sent = now_sent

    def _apply_holds(self):
        """Pause or resume the jobs someone asked for on the web portal (core/livestatus.ask_hold). Each
        request is done once: a later change made here is not undone by it."""
        from .liveboard import board
        done = getattr(self, "_holds_done", set())
        self._holds_done = done
        for jid, r in list(board().holds.items()):
            sig = (jid, r.get("want"), r.get("at"))
            if sig in done:
                continue
            done.add(sig)
            who = r.get("by") or ""
            if self.q.hold_job(jid, r["want"] == "held", f"paused from the web portal by {who}" if who else
                               "paused from the web portal"):
                self._dirty = True

    def _tick(self):
        self._apply_holds()
        if self.isVisible() and self._own_local_note() is not None:
            self._dirty = True           # this computer's own run: follow it live (redrawn only when it moves)
        self._publish_live(force=self._dirty)
        if self._dirty:
            self._dirty = False
            self._render()
            self._check_finished()
        self._update_run_state()

    def _check_finished(self):
        """A site that has just come back from the server: say so, and reload it if it is open."""
        for j in list(self.q.jobs):
            old = self._last_status.get(j.id)
            self._last_status[j.id] = j.status
            if old is None or old == j.status or j.status != "review":
                continue
            self._learn(j)
            self.state.status.emit(f"{j.site}: processed; the point cloud is ready and the survey is in Projects "
                                   f"(needs measuring)")
            pages = getattr(self.window(), "pages", {}) or {}
            if j.project_path and "projects" in pages:
                pages["projects"].note_saved(j.project_path)
            cur = self.state.project.path
            if not (cur and j.project_path and
                    os.path.normcase(os.path.abspath(cur)) == os.path.normcase(os.path.abspath(j.project_path))):
                continue
            load = getattr(self.window(), "load", None)
            if load is None:
                continue
            if self.state.dirty:
                r = QtWidgets.QMessageBox.question(
                    self, "Processing queue", f"The survey you have open ({j.site}) has come back from the server with "
                    "its point cloud, surface and piles.\n\nLoad them now? Changes you haven't saved are lost.")
                if r != QtWidgets.QMessageBox.Yes:
                    continue
            load(j.project_path)

    def _estimate(self, j) -> str:
        kind, sec = W.job_estimate(j, self.q.settings.preset, self.history)
        if sec is None:
            return ""
        t = W.short_duration(sec)
        return {"takes": f"takes {t}", "left": f"{t} left", "took": f"took {t.lstrip('~')}"}.get(kind, "")

    def _when_label(self, how_long: str, f) -> QtWidgets.QLabel:
        """'Takes ~1 h 20 min · done ~16:40' (or '~35 min left · …'), with when it starts if others are
        ahead of it."""
        bits = []
        if how_long:
            bits.append(how_long[:1].upper() + how_long[1:])
        now = datetime.now()
        if f.start and (f.start - now).total_seconds() > 90:
            bits.append(f"starts ~{W.when_text(f.start, now)}")
        bits.append(f"done ~<b>{W.when_text(f.done, now)}</b>")
        d = QtWidgets.QLabel(" · ".join(bits))
        d.setWordWrap(True)
        d.setStyleSheet(f"color:{T['accent_text']}")
        d.setToolTip("From this device's speed on earlier surveys and the photos of every survey ahead of it")
        return d

    def _learn(self, j):
        """A site back from a server teaches the time estimates that server's speed."""
        try:
            from datetime import datetime
            sec = (datetime.fromisoformat(j.finished) - datetime.fromisoformat(j.started)).total_seconds()
            if j.node and j.image_count and sec > 0:
                self.history.add(j.node, j.preset or self.q.settings.preset, j.image_count, sec,
                                 key=f"node:{j.task_uuid}" if j.task_uuid else f"batch:{j.id}")
        except (TypeError, ValueError):
            pass

    def _update_run_state(self):
        on = self.runner.running
        self.start_btn.setText("Pause queue" if on else "Start queue")
        if on:
            self.run_state.setText("● Running")
            self.run_state.setStyleSheet(f"color:{STATUS['good']};font-weight:600")
        else:
            self.run_state.setText("Paused")
            self.run_state.setStyleSheet(f"color:{T['ink2']}")

    def selected(self) -> B.BatchJob | None:
        return self.q.job(self._sel_id) if self._sel_id else None

    def _render(self):
        with self.q.lock:
            jobs = list(self.q.jobs)
            node_list = list(self.q.nodes)
            names = {n.url: n.label or n.url.split("://", 1)[-1] for n in node_list}
        on_server = {n.url: self.watch.active(n.url) for n in node_list}
        fc = W.queue_forecast(jobs, node_list, self.q.settings.preset, self.history, server_tasks=on_server)
        self._forecast = fc
        c = self.q.counts()
        self.kpis["queued"].setText(str(c.get("queued", 0) + c.get("held", 0)))
        self.kpis["images"].setText(f"{sum(W.job_images(j) for j in jobs if j.status in ('queued', 'held') + B.ACTIVE):,}")
        self.kpis["active"].setText(str(sum(c.get(s, 0) for s in B.ACTIVE)))
        n_failed = c.get("failed", 0) + len(self._failed_notes())
        self.kpis["failed"].setText(str(n_failed))
        self.btn_clear_failed.setEnabled(n_failed > 0)
        self.queue_lbl.setText(f"Queue file: {self.q.path}")
        self._render_servers(jobs, node_list, names, fc)

    def device_jobs(self, jobs=None, fc=None) -> dict:
        """{server url: [job, …]} in the order each device will take them ("" = no device yet)."""
        jobs = list(self.q.jobs) if jobs is None else jobs
        fc = getattr(self, "_forecast", {}) if fc is None else fc
        out = {n.url: [] for n in self.q.nodes if n.enabled}
        out[""] = []
        for j in jobs:
            if j.status in ("review", "delivered", "cancelled"):
                continue
            f = fc.get(j.id)
            url = j.node if j.status in B.ACTIVE else (f.server if f else (j.node_pref or ""))
            if j.status in ("failed", "held") and not f:
                url = j.node or j.node_pref or ""
            out.setdefault(url if url in out else "", []).append(j)
        for url in out:          # running first, then the order they will run in
            out[url].sort(key=lambda j: (0 if j.status in B.ACTIVE else 2 if j.status == "failed" else 1,
                                         fc[j.id].start if j.id in fc and fc[j.id].start else datetime.max))
        if not out[""]:
            del out[""]
        return out

    # ------------------------------------------------------------- device columns
    def _render_servers(self, jobs, node_list, names, fc):
        """One column per device: what it is running and what waits for it, each with when it is done."""
        cols = self.device_jobs(jobs, fc)
        from .liveboard import board
        self._matched = self._matched_tasks(jobs)
        sig = (tuple(sorted((k, v.get("status"), v.get("progress"), v.get("updated")) for k, v in board().notes.items())),
               T.get("surface"), self._sel_id, tuple(j.id for j in self._finished(jobs)), self.watch._sig(), self._local_sig(), tuple((u, tuple((j.id, j.status, int(j.progress), j.node_pref,
                                                               fc[j.id].done.strftime("%d%H%M") if j.id in fc and fc[j.id].done else "")
                                                              for j in v)) for u, v in cols.items()))
        if sig == self._srv_sig:
            return
        self._srv_sig = sig
        while self.srv_lay.count():
            it = self.srv_lay.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        done = self._finished(jobs)
        if not node_list and not self._remote_runs(jobs) and not done:
            e = muted("No processing devices yet. Open <b>Devices and servers</b> below and add your processing "
                      "server (the desktop running processing_server.bat).")
            e.setWordWrap(True)
            self.srv_lay.addWidget(e, 1)
            return
        remote = self._remote_runs(jobs)
        shown = set()
        for url, items in cols.items():
            name = names.get(url, "Waiting for a device")
            extra = remote.get(name.lower(), [])
            shown.add(name.lower())
            self.srv_lay.addWidget(self._device_column(url, name, items, fc, extra), 1)
        for key, extra in remote.items():
            if key not in shown:
                self.srv_lay.addWidget(self._device_column(None, extra[0].get("where") or "Another device", [], fc,
                                                           extra), 1)
        if done:
            self.srv_lay.addWidget(self._finished_column(done, names), 1)
        self.srv_lay.addStretch(0)

    FINISHED_SHOWN = 10

    def _finished(self, jobs) -> list:
        """The latest surveys back from a server, newest first (they stay listed with how long they took)."""
        out = [j for j in jobs if j.status in ("review", "delivered") and j.finished]
        return sorted(out, key=lambda j: j.finished, reverse=True)[:self.FINISHED_SHOWN]

    def _finished_column(self, done, names) -> QtWidgets.QFrame:
        from ..core.serverhost import duration
        fr = QtWidgets.QFrame()
        fr.setObjectName("devcol")
        fr.setMinimumWidth(300)
        fr.setStyleSheet(f"QFrame#devcol {{ background:{T['surface']}; border:1px solid {T['border']}; "
                         "border-radius:14px; } QFrame#devcol QLabel { background: transparent; }")
        fl = QtWidgets.QVBoxLayout(fr)
        fl.setContentsMargins(12, 10, 12, 12)
        fl.setSpacing(8)
        top = QtWidgets.QHBoxLayout()
        nm = QtWidgets.QLabel("✔ Finished")
        nm.setStyleSheet("font-weight:600; font-size:15px")
        top.addWidget(nm)
        top.addStretch(1)
        top.addWidget(muted("latest first"))
        fl.addLayout(top)
        for j in done:
            card_ = QtWidgets.QFrame()
            card_.setObjectName("fincard")
            card_.setStyleSheet(f"QFrame#fincard {{ background:{T['surface2'] if 'surface2' in T else T['surface']}; "
                                f"border:1px solid {T['border']}; border-radius:10px; }}")
            cl = QtWidgets.QVBoxLayout(card_)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(2)
            t = QtWidgets.QLabel(f"{j.customer} › {j.site}" if j.customer else j.site)
            t.setStyleSheet("font-weight:600")
            cl.addWidget(t)
            day = os.path.basename(os.path.dirname(j.project_path)) if j.project_path else ""
            bits = [b for b in (day, f"{j.image_count:,} photos" if j.image_count else "") if b]
            if bits:
                cl.addWidget(muted(" · ".join(bits)))
            try:
                sec = (datetime.fromisoformat(j.finished) - datetime.fromisoformat(j.started)).total_seconds() \
                    if j.started else 0
            except ValueError:
                sec = 0
            when = W.when_text(datetime.fromisoformat(j.finished)) if j.finished else ""
            where = names.get(j.node, "") or (j.node.split("://", 1)[-1] if j.node else "")
            took = QtWidgets.QLabel(f"Took <b>{duration(sec)}</b>" if sec else "Done")
            took.setStyleSheet(f"color:{T['accent_text']}")
            took.setToolTip("From sending the photos to the results being back")
            cl.addWidget(took)
            cl.addWidget(muted(" · ".join(b for b in (f"finished {when}" if when else "",
                                                       f"on {where}" if where else "") if b)))
            fl.addWidget(card_)
        fl.addStretch(1)
        return fr

    def _own_local_note(self) -> dict | None:
        """The run started on this computer's Photos & processing page, as it is right now."""
        pr = (getattr(self.window(), "pages", {}) or {}).get("process")
        if not pr or not getattr(pr, "_live_path", "") or not hasattr(pr, "live_note"):
            return None
        try:
            n = pr.live_note()
        except Exception:  # noqa: BLE001
            return None
        if not n:
            return None
        n.update(path=os.path.abspath(pr._live_path), device=_host(),
                 rel=os.path.basename(os.path.dirname(pr._live_path)))
        return n

    def _local_sig(self):
        n = self._own_local_note()
        return (n.get("status"), n.get("progress"), n.get("stage"), n.get("task")) if n else None

    def _this_node_name(self) -> str:
        from ..core import serverhost as SH
        for n in self.q.nodes:
            try:
                if n.enabled and SH.is_this_computer(n.url):
                    return n.label or n.url.split("://", 1)[-1]
            except Exception:  # noqa: BLE001
                pass
        return ""

    def _remote_runs(self, jobs) -> dict:
        """{device name (lower case): [live note, …]} of runs this computer's queue does not hold:
        surveys processed on other computers or sent by other devices, and the one started on this
        computer's Photos & processing page."""
        from .liveboard import board
        mine = {j.id for j in jobs}
        mine_paths = {os.path.normcase(os.path.abspath(j.project_path)) for j in jobs if j.project_path
                      and j.status in ("queued", "held", "failed") + B.ACTIVE}
        names = {n.url: n.label or n.url.split("://", 1)[-1] for n in self.q.nodes}
        task_url = {t.uuid: url for url, v in self.watch.jobs.items() for t in v}
        notes = dict(board().notes)
        own = self._own_local_note()
        if own:
            notes[os.path.normcase(own["path"])] = own
        here = None
        out: dict = {}
        for key, n in notes.items():
            if n.get("job") in mine or key in mine_paths:
                continue
            if n.get("device") == _host() and n.get("job") not in (None, "", "local") and n.get("path") \
                    and not str(n.get("path")).startswith("task:"):
                board().clear(n["path"])           # this computer's own job that is no longer in its queue
                continue
            n = dict(n)
            t = n.get("task")
            if t and t in task_url:                   # placed on the server that is really running it
                n["where"] = names.get(task_url[t], n.get("where"))
            elif n.get("where") and n.get("where") == _host() and n.get("device") == _host():
                here = self._this_node_name() if here is None else here
                n["where"] = here or n["where"]
            out.setdefault((n.get("where") or "Another device").lower(), []).append(n)
        for v in out.values():
            v.sort(key=lambda n: (0 if n.get("status") in B.ACTIVE else 1, n.get("position") or 0))
        return out

    def _matched_tasks(self, jobs) -> set:
        from .liveboard import board
        got = {j.task_uuid for j in jobs if j.task_uuid}
        got |= {n.get("task") for n in board().notes.values() if n.get("task")}
        own = self._own_local_note()
        if own and own.get("task"):
            got.add(own["task"])
        return got

    def _server_row(self, sj):
        """A task the server is running that no queue or live note here knows about (sent from another
        computer that doesn't share the projects folder, for example)."""
        from ..core import serverhost as SH
        row = QtWidgets.QFrame()
        row.setObjectName("jobrow")
        row.setStyleSheet(f"QFrame#jobrow {{ background:{T['surface2']}; border:1px dashed {T['border2']}; "
                          "border-radius:10px; } QFrame#jobrow QLabel { background: transparent; }")
        v = QtWidgets.QVBoxLayout(row)
        v.setContentsMargins(10, 6, 8, 7)
        v.setSpacing(1)
        run = sj.status == "running"
        t = QtWidgets.QLabel(("▶ " if run else "") + sj.name)
        t.setStyleSheet("font-weight:600")
        t.setWordWrap(True)
        v.addWidget(t)
        bits = [f"{sj.images:,} photos" if sj.images else "",
                f"Processing {B.overall_progress(sj.progress):.0f}%" if run else "Waiting on the server",
                f"running {SH.duration(sj.run_s)}" if run and sj.run_s else ""]
        m = muted(" · ".join(x for x in bits if x))
        m.setWordWrap(True)
        v.addWidget(m)
        v.addWidget(muted((f"Sent from {sj.sender}" if sj.sender else "Sent from another computer") +
                          " · on the server"))
        f = getattr(self, "_forecast", {}).get("task:" + sj.uuid)
        if f and f.done and f.start:
            left = (f.done - max(f.start, datetime.now())).total_seconds()
            v.addWidget(self._when_label(f"{W.short_duration(left)} left" if run else
                                         f"takes {W.short_duration(left)}", f))
        if run:
            bar = QtWidgets.QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(B.overall_progress(sj.progress)))
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setStyleSheet("QProgressBar{min-height:4px;max-height:4px;}")
            v.addWidget(bar)
        return row

    def _remote_row(self, n):
        """A run from another device: shown, not moved (it is moved on the device that sent it)."""
        from ..core import livestatus as LS
        row = QtWidgets.QFrame()
        row.setObjectName("jobrow")
        row.setStyleSheet(f"QFrame#jobrow {{ background:{T['surface2']}; border:1px dashed {T['border2']}; "
                          "border-radius:10px; } QFrame#jobrow QLabel { background: transparent; }")
        v = QtWidgets.QVBoxLayout(row)
        v.setContentsMargins(10, 6, 8, 7)
        v.setSpacing(1)
        run = n.get("status") in B.ACTIVE
        place = " › ".join(x for x in (n.get("customer"), n.get("site")) if x) or n.get("rel", "")
        t = QtWidgets.QLabel(("▶ " if run else "") + place)
        t.setStyleSheet("font-weight:600")
        t.setWordWrap(True)
        v.addWidget(t)
        bits = [x for x in (n.get("date"), f"{n['images']:,} photos" if n.get("images") else "") if x]
        m = muted(" · ".join(bits + [LS.describe(n)]))
        m.setWordWrap(True)
        v.addWidget(m)
        if run and n.get("stage"):
            sg = QtWidgets.QLabel(str(n["stage"])[:160])
            sg.setWordWrap(True)
            sg.setStyleSheet(f"color:{T['accent_text']}")
            v.addWidget(sg)
        f = getattr(self, "_forecast", {}).get("task:" + str(n.get("task"))) if n.get("task") else None
        if f and f.done and f.start and n.get("status") != "failed":
            left = (f.done - max(f.start, datetime.now())).total_seconds()
            started = f.start <= datetime.now()
            v.addWidget(self._when_label(f"{W.short_duration(left)} left" if started else
                                         f"takes {W.short_duration(left)}", f))
        if n.get("status") == "failed" and n.get("error"):
            e = QtWidgets.QLabel(n["error"])
            e.setWordWrap(True)
            e.setStyleSheet(f"color:{STATUS['critical']}")
            v.addWidget(e)
        if n.get("status") == "failed":
            v.addLayout(self._fix_row(
                (("Clear", "Take this failed notice off every device's queue (retry it on the device that sent it)",
                  lambda _=False, note=n: self._dismiss(note)),)))
        own = n.get("job") == "local" and n.get("device") == _host()
        src = (f"Sent from {n.get('device')}" if n.get("job") != "local" else
               "Started on this computer's Photos & processing page" if own else f"Started on {n.get('device')}")
        v.addWidget(muted(src + ("" if own else " · change it there")))
        if run:
            bar = QtWidgets.QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(n.get("progress") or 0))
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setStyleSheet("QProgressBar{min-height:4px;max-height:4px;}")
            v.addWidget(bar)
        row.setToolTip(n.get("path", ""))
        return row

    def _device_column(self, url, name, items, fc, extra=()):
        fr = QtWidgets.QFrame()
        fr.setObjectName("devcol")
        fr.setMinimumWidth(330)
        fr.setStyleSheet(f"QFrame#devcol {{ background:{T['surface']}; border:1px solid {T['border']}; "
                         "border-radius:14px; } QFrame#devcol QLabel { background: transparent; }")
        fl = QtWidgets.QVBoxLayout(fr)
        fl.setContentsMargins(12, 10, 12, 12)
        fl.setSpacing(8)
        top = QtWidgets.QHBoxLayout()
        ic = QtWidgets.QLabel()
        ic.setPixmap(nav_icon("batch", T["accent_text"]).pixmap(18, 18))
        top.addWidget(ic)
        nm = QtWidgets.QLabel(name)
        nm.setStyleSheet("font-weight:600; font-size:15px")
        top.addWidget(nm)
        top.addStretch(1)
        srv = [t for t in self.watch.active(url) if t.uuid not in getattr(self, "_matched", set())] if url else []
        ends = [fc[j.id].done for j in items if j.id in fc and fc[j.id].done]
        ends += [fc["task:" + t.uuid].done for t in srv if "task:" + t.uuid in fc and fc["task:" + t.uuid].done]
        last = max(ends, default=None)
        busy = len(items) + len(extra) + len(srv)
        top.addWidget(muted(f"{busy} in queue" + (f" · clear {W.when_text(last)}" if last else "") if busy else "Free"))
        fl.addLayout(top)
        if url:
            st = self._node_state.get(url, "") if hasattr(self, "_node_state") else ""
            live = self.watch.state.get(url)
            if live:
                st = live
            elif url in self.watch.state:
                run = sum(t.status == "running" for t in self.watch.jobs.get(url, []))
                st = (f"<span style='color:{STATUS['good']}'>●</span> live · " +
                      (f"{run} running on the server" if run else "server idle"))
            sub = muted(url.split("://", 1)[-1] + (f" · {st}" if st else ""))
            fl.addWidget(sub)
        waiting = [j for j in items if j.status in ("queued", "held")]
        n_pos = 0
        for kind, obj in self._in_order(items, srv, extra, fc):
            if kind == "job":
                w = self._job_row(obj, fc.get(obj.id), url, waiting)
                counts = obj.status not in ("failed", "held", "cancelled")
            elif kind == "task":
                w = self._server_row(obj)
                counts = True
            else:
                w = self._remote_row(obj)
                counts = obj.get("status") != "failed"
            if counts:
                n_pos += 1
            fl.addWidget(self._numbered(w, n_pos if counts else 0))
        if not items and not extra and not srv:
            fl.addWidget(muted("Nothing queued on this device."))
        fl.addStretch(1)
        return fr

    def _in_order(self, items, srv, extra, fc):
        """Everything on one device in the order it will be done: what runs now, then what is next, …;
        then surveys on hold, then failed ones. [(kind, object)] with kind "job", "task" or "note"."""
        far = datetime.max

        def key(f, active, status):
            if status == "failed":
                return (3, far)
            if status == "held":
                return (2, far)
            if f is not None and f.start is not None:
                return (0, f.start)
            return (0, datetime.min) if active else (1, far)
        rows = [(key(fc.get(j.id), j.status in B.ACTIVE, j.status), i, "job", j) for i, j in enumerate(items)]
        rows += [(key(fc.get("task:" + t.uuid), t.status == "running", ""), i, "task", t) for i, t in enumerate(srv)]
        rows += [(key(fc.get("task:" + str(n.get("task"))) if n.get("task") else None,
                      n.get("status") in B.ACTIVE, n.get("status")), i, "note", n) for i, n in enumerate(extra)]
        order = {"job": 0, "task": 1, "note": 2}
        rows.sort(key=lambda r: (r[0], order[r[2]], r[1]))
        return [(r[2], r[3]) for r in rows]

    @staticmethod
    def _numbered(row, pos: int) -> QtWidgets.QWidget:
        """A card with its place in the line on its left (1 = being done now or first)."""
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        n = QtWidgets.QLabel(str(pos) if pos else "")
        n.setFixedWidth(22)
        n.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)
        n.setStyleSheet(f"color:{T['accent_text'] if pos == 1 else T['ink2']}; font-weight:700; "
                        "font-size:15px; padding-top:7px; background:transparent")
        if pos:
            n.setToolTip("Place in this device's line" + (": being done now or first" if pos == 1 else ""))
        h.addWidget(n)
        h.addWidget(row, 1)
        return w

    def _job_row(self, j, f, url, waiting):
        run = j.status in B.ACTIVE
        row = QtWidgets.QFrame()
        row.setObjectName("jobrow")
        sel = j.id == self._sel_id
        border = T["accent"] if sel else T["border"]
        row.setStyleSheet(f"QFrame#jobrow {{ background:{T['surface2']}; border:{2 if sel else 1}px solid {border}; "
                          "border-radius:10px; } QFrame#jobrow QLabel { background: transparent; }")
        row.mousePressEvent = lambda _e, jid=j.id: self._select(jid)
        row.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        row.customContextMenuRequested.connect(lambda pos, jid=j.id, w=row: self._job_menu(jid, w.mapToGlobal(pos)))
        hl = QtWidgets.QHBoxLayout(row)
        hl.setContentsMargins(8, 6, 6, 7)
        hl.setSpacing(6)
        arrows = QtWidgets.QVBoxLayout()
        arrows.setSpacing(2)
        k = waiting.index(j) if j in waiting else -1
        for arrow, d, ok in (("▲", -1, k > 0), ("▼", 1, 0 <= k < len(waiting) - 1)):
            b = QtWidgets.QToolButton()
            b.setText(arrow)
            b.setAutoRaise(True)
            b.setStyleSheet(f"QToolButton {{ padding:0; min-width:24px; max-width:24px; min-height:20px; "
                            f"font-size:11px; color:{T['ink']}; border-radius:6px; }}"
                            f"QToolButton:hover {{ background:{T['surface']}; }}"
                            f"QToolButton:disabled {{ color:{T['border2']}; }}")
            b.setEnabled(ok)
            b.setToolTip("Earlier on this device" if d < 0 else "Later on this device")
            b.clicked.connect(lambda _=False, jid=j.id, d_=d: self.move_on_device(jid, d_))
            arrows.addWidget(b)
        hl.addLayout(arrows)
        txt = QtWidgets.QVBoxLayout()
        txt.setSpacing(1)
        place = " › ".join(x for x in (j.customer, j.site) if x) or j.site
        t = QtWidgets.QLabel(("▶ " if run else "") + place)
        t.setStyleSheet("font-weight:600")
        t.setWordWrap(True)
        txt.addWidget(t)
        day = ""
        if j.project_path:
            base = os.path.basename(os.path.dirname(j.project_path))
            day = base if len(base) == 10 and base[4] == "-" else ""
        what = (f"{j.status_label} {j.progress:.0f}%" if run else
                "waiting" if j.status == "queued" else j.status_label)
        parts = [x for x in (day, f"{j.image_count:,} photos" if j.image_count else "", what) if x]
        m = muted(" · ".join(parts))
        m.setWordWrap(True)
        txt.addWidget(m)
        if j.status == "failed" and j.message:
            e = QtWidgets.QLabel(j.message)
            e.setWordWrap(True)
            e.setStyleSheet(f"color:{STATUS['critical']}")
            txt.addWidget(e)
        if j.status in ("failed", "cancelled"):
            txt.addLayout(self._fix_row(
                (("Retry", "Send it again (after fixing what went wrong)", lambda _=False, jid=j.id: self._retry_id(jid)),
                 ("Clear", "Take it off the queue (the survey is kept)", lambda _=False, jid=j.id: self._remove_id(jid)))))
        if run and j.message:
            sg = QtWidgets.QLabel(j.message[:160])
            sg.setWordWrap(True)
            sg.setStyleSheet(f"color:{T['accent_text']}")
            txt.addWidget(sg)
        if j.status != "failed" and f and f.done:
            txt.addWidget(self._when_label(self._estimate(j), f))
        if run:
            bar = QtWidgets.QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(j.progress))
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setStyleSheet("QProgressBar{min-height:4px;max-height:4px;}")
            txt.addWidget(bar)
        hl.addLayout(txt, 1)
        mv = QtWidgets.QToolButton()
        mv.setText("Move to")
        mv.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        mv.setEnabled(j.status in ("queued", "held", "failed"))
        menu = QtWidgets.QMenu(mv)
        for n in self.q.nodes:
            if n.enabled and n.url != url:
                menu.addAction(n.label or n.url.split("://", 1)[-1], lambda u=n.url, jid=j.id: self._send_to_id(jid, u))
        if j.node_pref:
            menu.addAction("Whichever device is free first", lambda jid=j.id: self._send_to_id(jid, ""))
        if menu.isEmpty():
            mv.setEnabled(False)
        mv.setMenu(menu)
        hl.addWidget(mv, 0, QtCore.Qt.AlignTop)
        more = QtWidgets.QToolButton()
        more.setText("⋯")
        more.setAutoRaise(True)
        more.clicked.connect(lambda _=False, jid=j.id, w=more: self._job_menu(jid, w.mapToGlobal(w.rect().bottomLeft())))
        hl.addWidget(more, 0, QtCore.Qt.AlignTop)
        return row

    def _select(self, jid):
        self._sel_id = jid
        self._srv_sig = None
        self._render()

    @staticmethod
    def _fix_row(buttons):
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
        for text, tip, fn in buttons:
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        return row

    def _retry_id(self, jid):
        self.q.retry_job(jid)
        self._dirty = True
        self._srv_sig = None

    def _remove_id(self, jid):
        j = self.q.job(jid)
        if j is None or j.status in B.ACTIVE:
            return
        path = j.project_path
        self.q.remove_job(jid)
        if path:
            from .liveboard import board
            board().clear(path)
        self._dirty = True
        self._srv_sig = None

    def _failed_notes(self) -> list:
        """Failed notices from other devices (or left by this one) shown on the queue."""
        from .liveboard import board
        mine = {j.id for j in self.q.jobs}
        return [n for n in board().notes.values() if n.get("status") == "failed" and n.get("job") not in mine]

    def _dismiss(self, note):
        from .liveboard import board
        board().dismiss(note)
        self._dirty = True
        self._srv_sig = None

    def clear_failed(self):
        """Every failed survey off the queue: this computer's jobs, and the failed notices."""
        with self.q.lock:
            ids = [j.id for j in self.q.jobs if j.status == "failed"]
        for jid in ids:
            self._remove_id(jid)
        for n in self._failed_notes():
            self._dismiss(n)
        self._dirty = True
        self._srv_sig = None

    def forget_surveys(self, paths=(), folders=()) -> int:
        """Take deleted surveys off the queue and the live notes (so the Status page drops them too), on
        this computer, the server and the other computers. With no ``paths`` / ``folders``: every survey
        whose project file is gone (runs still going on another computer stay: they come back anyway).
        A run of a deleted survey that is processing now is cancelled. Returns how many entries went."""
        from ..core import livestatus as LS
        from .liveboard import TASK, board
        nc = os.path.normcase
        named = {nc(os.path.abspath(p)) for p in paths if p}
        dirs = [nc(os.path.abspath(f)).rstrip(os.sep) + os.sep for f in folders if f]
        explicit = bool(named or dirs)

        def deleted(path: str) -> bool:
            if not path or path.startswith(TASK):
                return False
            n = nc(os.path.abspath(path))
            if explicit:
                return n in named or any(n.startswith(d) for d in dirs)
            return not os.path.exists(path)

        gone = 0
        with self.q.lock:
            jobs = list(self.q.jobs)
        for j in jobs:
            ref = j.project_path or ""
            hit = deleted(ref) if ref else (explicit and deleted(os.path.join(j.out_dir, "x")))
            if not hit:
                continue
            if j.status in B.ACTIVE + ("queued", "held"):
                if not explicit and j.status in B.ACTIVE:
                    continue
                self.runner.cancel(j.id)
                QtCore.QTimer.singleShot(8000, lambda jid=j.id: self._remove_id(jid))
            self._remove_id(j.id)
            gone += 1
        notes = list(board().notes.values())
        try:                                     # also the notes on disk the board hasn't read yet
            seen = {nc(n.get("path") or "") for n in notes}
            notes += [n for k, n in LS.read_all(board().roots()).items() if k not in seen]
        except Exception:  # noqa: BLE001
            pass
        for note in notes:
            path = note.get("path") or ""
            if not deleted(path):
                continue
            if not explicit and note.get("status") in LS.ACTIVE and not LS.is_quiet(note):
                continue
            board().dismiss(note)
            gone += 1
        self._dirty = True
        self._srv_sig = None
        return gone

    def clear_deleted(self):
        n = self.forget_surveys()
        QtWidgets.QMessageBox.information(
            self, "Clear deleted surveys",
            f"Took {n} entr{'ies' if n != 1 else 'y'} of deleted surveys off the queue and the Status page."
            if n else "Nothing to clear: every survey on the queue and the Status page is still in the library.")

    def _job_menu(self, jid, gpos):
        self._sel_id = jid
        j = self.selected()
        if j is None:
            return
        m = QtWidgets.QMenu(self)
        waiting = j.status in ("queued", "held")
        m.addAction("Process next on this device", self.prioritize).setEnabled(waiting)
        m.addAction("Hold" if j.status == "queued" else "Release", self.hold).setEnabled(waiting)
        if j.status in ("failed", "cancelled"):
            m.addAction("Retry", self.retry)
        if j.status in ("queued", "held") + B.ACTIVE:
            m.addAction("Cancel processing", self.cancel)
        if j.status not in B.ACTIVE:
            m.addAction("Remove from the queue", self.remove)
        m.addSeparator()
        m.addAction("Open survey", self.open_selected).setEnabled(bool(j.project_path and os.path.exists(j.project_path)))
        m.addAction("View processing log", self.view_log).setEnabled(os.path.exists(j.log_path))
        m.exec(gpos)
        self._srv_sig = None
        self._dirty = True

    def move_on_device(self, jid, delta):
        """Swap a waiting survey with its neighbour on the same device (both stay on that device)."""
        cols = self.device_jobs()
        for url, items in cols.items():
            waiting = [j for j in items if j.status in ("queued", "held")]
            ids = [j.id for j in waiting]
            if jid not in ids:
                continue
            k = ids.index(jid)
            o = k + delta
            if not 0 <= o < len(ids):
                return
            other = waiting[o]
            if url:
                self.q.send_to(jid, url)
                self.q.send_to(other.id, url)
            idx = next(i for i, x in enumerate(self.q.jobs) if x.id == other.id)
            self.q.move_to(jid, idx)
            break
        self._sel_id = jid
        self._srv_sig = None
        self._render()

    def prioritize(self):
        j = self.selected()
        if j and j.status in ("queued", "held"):
            f = getattr(self, "_forecast", {}).get(j.id)
            if f and f.server:
                self.q.send_to(j.id, f.server)
            self.q.prioritize(j.id)
            self._srv_sig = None
            self._render()

    def _send_to_id(self, jid, url):
        j = self.q.job(jid)
        if j is not None and j.status == "failed":
            self.q.retry_job(jid)
        self.q.send_to(jid, url)
        self._sel_id = jid
        self._srv_sig = None
        self._render()

    def move(self, delta):
        if self._sel_id:
            self.move_on_device(self._sel_id, delta)

    def _fill_nodes(self):
        self.nodes.blockSignals(True)
        self.nodes.setRowCount(len(self.q.nodes))
        for r, n in enumerate(self.q.nodes):
            nm = QtWidgets.QTableWidgetItem(n.label or "")
            nm.setFlags(nm.flags() | QtCore.Qt.ItemIsUserCheckable)
            nm.setCheckState(QtCore.Qt.Checked if n.enabled else QtCore.Qt.Unchecked)
            nm.setToolTip("Untick to stop sending new sites to this server")
            self.nodes.setItem(r, 0, nm)
            a = QtWidgets.QTableWidgetItem(n.url[7:] if n.url.startswith("http://") else n.url)
            a.setFlags(a.flags() & ~QtCore.Qt.ItemIsEditable)
            a.setToolTip(f"{n.url}\nDouble-click to change the address or token")
            self.nodes.setItem(r, 1, a)
            self.nodes.setItem(r, 2, QtWidgets.QTableWidgetItem(str(n.slots)))
            st = self.nodes.item(r, 3)
            if st is None:                     # (kept between refreshes: it shows the last check)
                st = QtWidgets.QTableWidgetItem("")
                self.nodes.setItem(r, 3, st)
            st.setFlags(st.flags() & ~QtCore.Qt.ItemIsEditable)
        self.nodes.blockSignals(False)

    def _node_edited(self, it):
        r = it.row()
        if r >= len(self.q.nodes):
            return
        n = self.q.nodes[r]
        with self.q.lock:
            if it.column() == 0:
                n.enabled = it.checkState() == QtCore.Qt.Checked
                n.label = it.text().strip()
            elif it.column() == 2:
                try:
                    n.slots = max(1, int(it.text()))
                except ValueError:
                    pass
            self.q.save()
        self._fill_nodes()

    def add_node(self):
        d = ServerDialog(None, self)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        with self.q.lock:
            self.q.nodes.append(d.node())
            self.q.save()
        self._fill_nodes()
        self.check_nodes()

    def edit_node(self):
        r = self.nodes.currentRow()
        if r < 0 or r >= len(self.q.nodes):
            return
        n = self.q.nodes[r]
        d = ServerDialog(n, self)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        new = d.node()
        with self.q.lock:
            if new.url != n.url:            # keep following the sites already on it
                for j in self.q.jobs:
                    if j.node == n.url:
                        j.node = new.url
                    if j.node_pref == n.url:
                        j.node_pref = new.url
            n.url, n.token, n.label = new.url, new.token, new.label
            self.q.save()
        self._fill_nodes()
        self.check_nodes()

    def servers(self) -> list[tuple[str, str]]:
        """(name, address) of the enabled servers."""
        return [(n.label or n.url.split("://", 1)[-1], n.url) for n in self.q.nodes if n.enabled]

    def start_runner(self):
        if not self.runner.running:
            self.runner = B.BatchRunner(self.q, on_change=self._changed)
            self.runner.start()
        self._update_run_state()

    def add_survey(self, project_path: str, node_url: str = "", **kw) -> B.BatchJob:
        """Send a survey's photos to a server; its results come back into the survey.
        kw: preset, gcp_file, extra_args (BatchJob fields)."""
        if "survey_key" not in kw:
            from ..core.collect import survey_key
            from .page_projects import library_roots
            kw["survey_key"] = survey_key(project_path, library_roots())
        job = self.q.add_survey(project_path, node_url, **kw)
        self._dirty = True
        self.start_runner()
        return job

    def job_for(self, project_path: str) -> B.BatchJob | None:
        """The latest batch job of a survey (by its project file or folder)."""
        if not project_path:
            return None
        key = os.path.normcase(os.path.abspath(project_path))
        folder = os.path.dirname(key)
        best = None
        for j in self.q.jobs:
            if (j.project_path and os.path.normcase(j.project_path) == key) or (
                    j.out_dir and os.path.normcase(j.out_dir) == folder):
                best = j
        return best

    def remove_node(self):
        r = self.nodes.currentRow()
        if r < 0:
            return
        n = self.q.nodes[r]
        if any(j.node == n.url and j.status in B.ON_NODE for j in self.q.jobs):
            QtWidgets.QMessageBox.information(self, "Servers", "Sites are running on this server. Untick it to stop "
                                              "sending new sites, and remove it once they are finished.")
            return
        with self.q.lock:
            self.q.nodes.pop(r)
            self.q.save()
        self._fill_nodes()

    def check_nodes(self):
        nodes = list(self.q.nodes)

        def job(progress):
            out = []
            for n in nodes:
                try:
                    i = odm.NodeOdmClient(n.url, n.token, retries=0).info()
                    q = i.get("taskQueueCount")
                    out.append(f"✔ online{f', {q} queued' if q else ''}")
                except odm.NodeOdmError as exc:          # it answered: e.g. the token is wrong
                    out.append("✖ " + ("wrong token" if "token" in str(exc).lower() else str(exc)[:60]))
                except Exception as exc:  # noqa: BLE001
                    out.append("✖ not reachable" if odm.is_network_error(exc) else
                               "✖ " + exc.__class__.__name__.replace("Error", " error"))
            return out

        def done(res):
            for r, text in enumerate(res):
                it = self.nodes.item(r, 3)
                if it:
                    it.setText(text)
                    it.setForeground(QtGui.QColor(STATUS["good"] if text.startswith("✔") else STATUS["critical"]))

        self._workers.append(run_task(self, job, done, "Checking servers", modal=False))

    def update_server(self):
        """Send an update zip to the processing server: it installs it and restarts by itself."""
        from ..core import selfupdate as SU
        from ..core import hub as H
        if not self.q.nodes:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Add the processing server first (Add…).")
            return
        r = self.nodes.currentRow()
        n = self.q.nodes[r if 0 <= r < len(self.q.nodes) else 0]
        try:
            st = H.HubClient(H.hub_base(n.url), n.token, timeout=10).update_state()
        except Exception:  # noqa: BLE001
            st = {}
        if st.get("auto"):                       # the Server app: it updates itself from GitHub
            def ask(progress):
                return H.HubClient(H.hub_base(n.url), n.token, timeout=10).check_updates()
            self._workers.append(run_task(self, ask, lambda d: QtWidgets.QMessageBox.information(
                self, APP_NAME, f"{n.name} runs version {d.get('version')} and updates itself from GitHub. It is "
                                f"checking now.\n\n{d.get('message', '')}"), f"Updating {n.name}"))
            return
        start = os.path.join(os.path.expanduser("~"), "Downloads")
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, f"Update {n.name}: pick the update", start,
                                                        "TPM Processing update (TPM_Processing_update_*.zip *.zip)")
        if not path:
            return
        try:
            new = SU.zip_version(path)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, APP_NAME, str(exc))
            return
        if QtWidgets.QMessageBox.question(
                self, APP_NAME,
                f"Send version {new} to {n.name} and install it there?\n\n"
                "The server waits until it isn't busy, installs the update and restarts by itself (about a "
                "minute). Surveys already processing carry on. If the new version doesn't start, the server "
                "goes back to the one it has now.") != QtWidgets.QMessageBox.Yes:
            return
        import socket
        import time

        def job(progress):
            c = H.HubClient(H.hub_base(n.url), n.token, timeout=10)
            st = c.update_state()
            if st.get("can_update") is False:
                raise RuntimeError(st.get("why") or "The server can't take updates.")
            c.send_update(path, who=socket.gethostname(),
                          progress=lambda d, t: progress(int(60 * d / max(t, 1)), f"Sending version {new}…"))
            t0, seen_restart = time.time(), False
            while time.time() - t0 < 600:
                time.sleep(3)
                try:
                    st = c.update_state()
                except Exception:  # noqa: BLE001  (restarting)
                    seen_restart = True
                    progress(85, "The server is restarting…")
                    continue
                last = st.get("last") or {}
                if st.get("state") == "failed":
                    raise RuntimeError(st.get("message"))
                if last.get("tried") == new and time.time() - float(last.get("t") or 0) < 900:
                    if last.get("ok"):
                        return f"{n.name} is updated to version {new}."
                    raise RuntimeError(last.get("message"))
                if st.get("state") == "idle" and st.get("version") == new and seen_restart:
                    return f"{n.name} is updated to version {new}."
                progress(60 + int(st.get("progress", 0) * 0.35), st.get("message") or "Installing…")
            return (f"{n.name} has version {new} and will install it as soon as it is free "
                    f"({st.get('message', '')}). You can close this; it carries on by itself.")

        def done(msg):
            QtWidgets.QMessageBox.information(self, APP_NAME, msg)
            self.state.status.emit(msg)

        self._workers.append(run_task(self, job, done, f"Updating {n.name}"))

    # ------------------------------------------------------------------ jobs
    def toggle(self):
        if self.runner.running:
            self.runner.stop()
            self.state.status.emit("Queue paused. Sites already on a server keep processing there.")
        else:
            if not self.q.nodes:
                QtWidgets.QMessageBox.information(self, "Processing queue", "Add a processing server first.")
                return
            self.runner = B.BatchRunner(self.q, on_change=self._changed)
            self.runner.start()
        self._update_run_state()

    def _ensure_counts(self):
        todo = [j for j in self.q.jobs if not j.image_count and j.status == "queued"]
        for j in todo:
            j.image_count = len(list_images(j.images_dir))
        if todo:
            self.q.save()

    def remove(self):
        j = self.selected()
        if j is None:
            return
        if j.status in B.ACTIVE:
            QtWidgets.QMessageBox.information(self, "Remove", "Cancel the site first.")
            return
        self.q.remove_job(j.id)
        self._dirty = True

    def hold(self):
        j = self.selected()
        if j is None:
            return
        self.q.hold_job(j.id, j.status == "queued")
        self._dirty = True

    def retry(self):
        j = self.selected()
        if j:
            self.q.retry_job(j.id)
            self._dirty = True

    def cancel(self):
        j = self.selected()
        if j is None or j.status not in ("queued", "held") + B.ACTIVE:
            return
        if QtWidgets.QMessageBox.question(self, "Cancel", f"Cancel {j.site}?") == QtWidgets.QMessageBox.Yes:
            self.runner.cancel(j.id)
            self._dirty = True

    def open_selected(self):
        j = self.selected()
        if j and j.project_path and os.path.exists(j.project_path) and self.open_project:
            self.open_project(j.project_path)

    def view_log(self):
        j = self.selected()
        if j and os.path.exists(j.log_path):
            open_path(j.log_path)

    def edit_settings(self):
        dlg = BatchSettingsDialog(self.q.settings, self)
        if dlg.exec() == QtWidgets.QDialog.Accepted:
            with self.q.lock:
                dlg.apply()
                self.q.save()

    def shutdown(self):
        self.server_panel.shutdown()
        self.runner.stop()
