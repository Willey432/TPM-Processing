"""Batch queue page: many sites processed unattended on NodeODM servers,
each turned into a project + report that waits for review."""
from __future__ import annotations

import os

from PySide6 import QtCore, QtGui, QtWidgets

from ..core import batch as B
from ..core import workload as W
from ..core.exif import list_images
from ..engine import odm
from .common import STATUS, T, ValueCombo, card, fit_wrapped, h1, muted, open_path, run_task, settings
from .. import APP_NAME, PROJECT_EXT, documents_folder, project_filter

def status_color(status: str) -> str:
    """Text colour for a job status (follows the light / dark theme)."""
    return {"uploading": T["accent_text"], "processing": T["accent_text"], "downloading": T["accent_text"],
            "reporting": T["accent_text"], "review": T["review"], "delivered": STATUS["good"],
            "failed": STATUS["critical"]}.get(status, T["ink2"])
COLS = ["#", "Site", "Customer", "Images", "Status", "Progress", "Server", "Est. time", "Done", "Details"]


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
        form.addRow("Token", self.token)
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
        url, token = self.address(), self.token.text().strip()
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
        return B.Node(self.address(), self.token.text().strip(), label=self.name.text().strip())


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
class AddSiteDialog(QtWidgets.QDialog):
    def __init__(self, queue: B.BatchQueue, parent=None):
        super().__init__(parent)
        self.q = queue
        self.setWindowTitle("Add site to the queue")
        self.setMinimumWidth(620)
        f = QtWidgets.QFormLayout(self)
        self.site = QtWidgets.QComboBox()
        self.site.setEditable(True)
        self.site.addItems(sorted(queue.site_history))
        self.site.setCurrentText("")
        self.site.currentTextChanged.connect(self._site_changed)
        self.customer = QtWidgets.QLineEdit()
        self.images = QtWidgets.QLineEdit()
        self.images.editingFinished.connect(self._count)
        self.count = muted("")
        self.template = QtWidgets.QLineEdit()
        self.template.setPlaceholderText(f"optional - last survey of this site ({PROJECT_EXT})")
        self.out_dir = QtWidgets.QLineEdit()
        self.out_dir.setPlaceholderText("automatic")
        self.preset = QtWidgets.QComboBox()
        self.preset.addItem(f"Queue default ({odm.PRESETS[queue.settings.preset]['label']})", "")
        for k, v in odm.PRESETS.items():
            self.preset.addItem(v["label"], k)
        self.extra = QtWidgets.QLineEdit()
        self.extra.setPlaceholderText("e.g. --crop 2   (large sites are split automatically)")
        self.gcp = QtWidgets.QLineEdit()
        self.gcp.setPlaceholderText("optional gcp_list.txt")
        self.detect = QtWidgets.QCheckBox("Auto-detect stockpiles when there is no previous survey")
        self.detect.setChecked(True)
        self.change = QtWidgets.QCheckBox("Cut/fill change report against the previous survey")
        self.change.setChecked(True)

        f.addRow("Site name", self.site)
        f.addRow("Customer", self.customer)
        f.addRow("Image folder", self._browse(self.images, "dir", self._count))
        f.addRow("", self.count)
        f.addRow("Previous survey", self._browse(self.template, project_filter()))
        f.addRow(muted("Reuses that survey's pile toes, materials, densities and customer details, "
                       "and compares the two surfaces."))
        f.addRow("Output folder", self._browse(self.out_dir, "dir"))
        f.addRow("Quality", self.preset)
        f.addRow("Extra ODM args", self.extra)
        f.addRow("GCP file", self._browse(self.gcp, "GCP / checkpoints (*.txt);;All files (*)"))
        f.addRow(self.detect)
        f.addRow(self.change)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Add to queue")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _browse(self, edit, kind, after=None):
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(edit, 1)
        b = QtWidgets.QToolButton()
        b.setText("Browse…")

        def pick():
            if kind == "dir":
                d = QtWidgets.QFileDialog.getExistingDirectory(self, "Select folder", edit.text())
            else:
                d, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Select file", edit.text(), kind)
            if d:
                edit.setText(d)
                if edit is self.images and not self.site.currentText().strip():
                    self.site.setCurrentText(os.path.basename(d.rstrip("\\/")))
                if after:
                    after()
        b.clicked.connect(pick)
        h.addWidget(b)
        return w

    def _site_changed(self, name):
        h = self.q.site_history.get(name.strip())
        if h:
            if not self.customer.text():
                self.customer.setText(h.get("customer", ""))
            if not self.template.text() and os.path.exists(h.get("project", "")):
                self.template.setText(h["project"])

    def _count(self):
        d = self.images.text().strip()
        if os.path.isdir(d):
            n = len(list_images(d))
            self.count.setText(f"{n:,} images found" + (" - will be processed in sub-models" if
                               self.q.settings.split_threshold and n > self.q.settings.split_threshold else ""))
        else:
            self.count.setText("")

    def _ok(self):
        if not self.site.currentText().strip():
            QtWidgets.QMessageBox.information(self, "Add site", "Enter a site name.")
            return
        if not os.path.isdir(self.images.text().strip()) or not list_images(self.images.text().strip()):
            QtWidgets.QMessageBox.information(self, "Add site", "Choose a folder that contains the flight's images.")
            return
        self.accept()

    def job_kwargs(self) -> dict:
        kw = dict(customer=self.customer.text().strip(), template=self.template.text().strip(),
                  preset=self.preset.currentData(), extra_args=self.extra.text().strip(),
                  gcp_file=self.gcp.text().strip(), auto_detect=self.detect.isChecked(),
                  change_report=self.change.isChecked())
        if self.out_dir.text().strip():
            kw["out_dir"] = self.out_dir.text().strip()
        return kw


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
        top.addWidget(h1("Batch queue"))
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
            "Add each site's flight, start the queue and leave it running. Sites are uploaded to your processing "
            "server(s), processed, downloaded, measured and reported on automatically. Each finished site waits at "
            "<b>Ready for review</b>: open it, check the toes and materials, then <b>Approve &amp; deliver</b>."))

        cards = QtWidgets.QHBoxLayout()
        self.kpis = {}
        for key, title in (("queued", "Sites waiting"), ("images", "Images to process"),
                           ("active", "Processing now"), ("review", "Ready for review"),
                           ("failed", "Failed")):
            fr, lab = card(title)
            self.kpis[key] = lab
            cards.addWidget(fr)
        root.addLayout(cards)

        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.table = QtWidgets.QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setItemDelegateForColumn(5, ProgressDelegate(self.table))
        hh = self.table.horizontalHeader()
        for i, w in enumerate((32, 140, 120, 60, 110, 100, 105, 85, 105)):
            self.table.setColumnWidth(i, w)
        hh.setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._show_details)
        self.table.doubleClicked.connect(lambda *_: self.open_selected())
        self.table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._job_menu)
        # drag a row up or down to change the order
        self.table.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.table.setDragEnabled(True)
        self.table.setAcceptDrops(True)
        self.table.setDropIndicatorShown(True)
        self.table.viewport().installEventFilter(self)
        ll.addWidget(self.table, 1)

        bar = QtWidgets.QHBoxLayout()
        for text, fn in (("Add site…", self.add_site), ("Add folder of sites…", self.add_many),
                         ("Remove", self.remove), ("Process next", self.prioritize),
                         ("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1)),
                         ("Hold / release", self.hold), ("Retry", self.retry), ("Cancel", self.cancel)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        ll.addLayout(bar)
        bar2 = QtWidgets.QHBoxLayout()
        for text, fn in (("Open project", self.open_selected), ("Open report folder", self.open_reports),
                         ("View log", self.view_log)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            bar2.addWidget(b)
        self.deliver_btn = QtWidgets.QPushButton("Approve && deliver…")
        self.deliver_btn.setObjectName("primary")
        self.deliver_btn.clicked.connect(self.approve)
        bar2.addWidget(self.deliver_btn)
        bar2.addStretch(1)
        ll.addLayout(bar2)
        split.addWidget(left)

        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        g = QtWidgets.QGroupBox("Processing servers")
        gl = QtWidgets.QVBoxLayout(g)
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
                         ("Check", self.check_nodes)):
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
        rl.addWidget(g)
        sq = QtWidgets.QGroupBox("Server queues")
        sql = QtWidgets.QVBoxLayout(sq)
        sql.setContentsMargins(8, 8, 8, 8)
        self.srv_scroll = QtWidgets.QScrollArea()
        self.srv_scroll.setWidgetResizable(True)
        self.srv_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.srv_box = QtWidgets.QWidget()
        self.srv_lay = QtWidgets.QVBoxLayout(self.srv_box)
        self.srv_lay.setContentsMargins(0, 0, 0, 0)
        self.srv_lay.setSpacing(8)
        self.srv_scroll.setWidget(self.srv_box)
        sql.addWidget(self.srv_scroll)
        self._srv_sig = None
        rl.addWidget(sq, 3)
        d = QtWidgets.QGroupBox("Selected site")
        dl = QtWidgets.QVBoxLayout(d)
        self.details = QtWidgets.QTextBrowser()
        self.details.setOpenExternalLinks(False)
        self.details.setOpenLinks(False)
        self.details.anchorClicked.connect(lambda url: open_path(url.toLocalFile()))
        dl.addWidget(self.details)
        rl.addWidget(d, 1)
        self.queue_lbl = muted("")
        self.queue_lbl.setWordWrap(True)
        rl.addWidget(self.queue_lbl)
        split.addWidget(right)
        split.setSizes([900, 420])
        root.addWidget(split, 1)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(700)
        self._fill_nodes()
        self._render()
        if any(j.status in B.ACTIVE for j in self.q.jobs) and self.q.nodes:
            self.runner.start()          # carry on with what was running when the program closed

    # ------------------------------------------------------------- plumbing
    def _changed(self, _job=None):
        self._dirty = True               # called from worker threads; the timer repaints

    def _tick(self):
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
            self.state.status.emit(f"{j.site}: processed on the server and ready for review ({j.summary})")
            cur = self.state.project.path
            if not (cur and j.project_path and
                    os.path.normcase(os.path.abspath(cur)) == os.path.normcase(os.path.abspath(j.project_path))):
                continue
            load = getattr(self.window(), "load", None)
            if load is None:
                continue
            if self.state.dirty:
                r = QtWidgets.QMessageBox.question(
                    self, "Batch queue", f"The survey you have open ({j.site}) has come back from the server with "
                    "its point cloud, surface and piles.\n\nLoad them now? Changes you haven't saved are lost.")
                if r != QtWidgets.QMessageBox.Yes:
                    continue
            load(j.project_path)

    def _estimate(self, j) -> str:
        kind, sec = W.job_estimate(j, self.q.settings.preset, self.history)
        if sec is None:
            return ""
        t = W.short_duration(sec)
        return {"takes": t, "left": f"{t} left", "took": f"took {t.lstrip('~')}"}.get(kind, "")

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
        r = self.table.currentRow()
        if r < 0:
            return None
        it = self.table.item(r, 0)
        return self.q.job(it.data(QtCore.Qt.UserRole)) if it else None

    def _render(self):
        sel = self.selected()
        sel_id = sel.id if sel else None
        with self.q.lock:
            jobs = list(self.q.jobs)
            nodes = {n.url: n.label or n.url.split("://", 1)[-1] for n in self.q.nodes}
        with self.q.lock:
            node_list = list(self.q.nodes)
        fc = W.queue_forecast(jobs, node_list, self.q.settings.preset, self.history)
        self._forecast = fc
        self.table.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            f = fc.get(j.id)
            done_by = W.when_text(f.done) if f and f.done else ""
            vals = [str(r + 1), j.site, j.customer, f"{j.image_count:,}" if j.image_count else "",
                    j.status_label, None, nodes.get(j.node, j.node) if j.node else (
                        ("→ " + nodes.get(f.server, f.server)) if f and f.server and len(nodes) > 1 else ""),
                    self._estimate(j), done_by,
                    j.message if j.status != "review" else j.summary + (f"  ·  {len(j.review_notes)} to check"
                                                                         if j.review_notes else "")]
            for c, v in enumerate(vals):
                it = self.table.item(r, c)
                if it is None:
                    it = QtWidgets.QTableWidgetItem()
                    self.table.setItem(r, c, it)
                if c == 5:
                    it.setData(QtCore.Qt.UserRole, j.progress if j.status in B.ACTIVE else
                               (100 if j.status in ("review", "delivered") else None))
                    it.setText("")
                else:
                    it.setText(v)
                if c == 0:
                    it.setData(QtCore.Qt.UserRole, j.id)
                if c == 4:
                    it.setForeground(QtGui.QColor(status_color(j.status)))
                    f = it.font()
                    f.setBold(j.status in ("review", "failed"))
                    it.setFont(f)
            if j.id == sel_id:
                self.table.selectRow(r)
        c = self.q.counts()
        self.kpis["queued"].setText(str(c.get("queued", 0) + c.get("held", 0)))
        self.kpis["images"].setText(f"{self.q.images_waiting() or sum(j.image_count for j in jobs if j.status == 'queued'):,}")
        self.kpis["active"].setText(str(sum(c.get(s, 0) for s in B.ACTIVE)))
        self.kpis["review"].setText(str(c.get("review", 0)))
        self.kpis["failed"].setText(str(c.get("failed", 0)))
        self.queue_lbl.setText(f"Queue file: {self.q.path}")
        self._render_servers(jobs, node_list, nodes, fc)
        self._show_details()

    # ------------------------------------------------------------- server queues
    def _render_servers(self, jobs, node_list, names, fc):
        """One card per server: what it is running and what waits for it, each with when it is done."""
        rows = {n.url: [] for n in node_list if n.enabled}
        for j in jobs:
            f = fc.get(j.id)
            if f and f.server in rows:
                rows[f.server].append((j, f))
        sig = tuple((u, tuple((j.id, j.status, int(j.progress), f.done.strftime("%H%M") if f.done else "")
                              for j, f in v)) for u, v in rows.items())
        if sig == self._srv_sig:
            return
        self._srv_sig = sig
        while self.srv_lay.count():
            it = self.srv_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not rows:
            self.srv_lay.addWidget(muted("Add a processing server above to see its queue here."))
            self.srv_lay.addStretch(1)
            return
        for url, items in rows.items():
            fr = QtWidgets.QFrame()
            fr.setObjectName("srvcard")
            fr.setStyleSheet(f"QFrame#srvcard {{ background:{T['surface2']}; border:1px solid {T['border']}; "
                             "border-radius:12px; } QFrame#srvcard QLabel { background: transparent; }")
            fl = QtWidgets.QVBoxLayout(fr)
            fl.setContentsMargins(12, 9, 12, 10)
            fl.setSpacing(3)
            top = QtWidgets.QHBoxLayout()
            nm = QtWidgets.QLabel(names.get(url, url))
            nm.setStyleSheet("font-weight:600")
            top.addWidget(nm)
            top.addStretch(1)
            last = max((f.done for _j, f in items if f.done), default=None)
            top.addWidget(muted(f"{len(items)} site{'s' if len(items) != 1 else ''} · clear by {W.when_text(last)}"
                                if items else "Free"))
            fl.addLayout(top)
            for k, (j, f) in enumerate(items):
                run = j.status in B.ACTIVE
                what = f"{j.status_label} {j.progress:.0f}%" if run else f"#{k + 1} waiting"
                lab = QtWidgets.QLabel(f"{'▶ ' if run else ''}{j.site}  <span style='color:{T['ink2']}'>"
                                       f"{j.image_count:,} photos · {what} · done ~{W.when_text(f.done)}</span>")
                lab.setTextFormat(QtCore.Qt.RichText)
                lab.setWordWrap(True)
                lab.setContentsMargins(4, 0, 0, 0)
                fl.addWidget(lab)
            self.srv_lay.addWidget(fr)
        self.srv_lay.addStretch(1)

    def _job_menu(self, pos):
        r = self.table.rowAt(pos.y())
        if r < 0:
            return
        self.table.selectRow(r)
        j = self.selected()
        if j is None:
            return
        m = QtWidgets.QMenu(self)
        waiting = j.status in ("queued", "held")
        a = m.addAction("Process next", self.prioritize)
        a.setEnabled(waiting)
        m.addAction("Move up", lambda: self.move(-1)).setEnabled(waiting)
        m.addAction("Move down", lambda: self.move(1)).setEnabled(waiting)
        m.addAction("Move to the end", lambda: self._move_to(j, len(self.q.jobs))).setEnabled(waiting)
        sm = m.addMenu("Run on")
        sm.setEnabled(waiting)
        g = QtGui.QActionGroup(sm)
        for url, label in [("", "Whichever server is free first")] + [
                (n.url, n.label or n.url.split("://", 1)[-1]) for n in self.q.nodes if n.enabled]:
            act = sm.addAction(label, lambda u=url: self._send_to(j, u))
            act.setCheckable(True)
            act.setChecked(j.node_pref == url)
            g.addAction(act)
        m.addSeparator()
        m.addAction("Hold / release", self.hold)
        m.addAction("Retry", self.retry)
        m.addAction("Cancel", self.cancel)
        m.addAction("Remove", self.remove)
        m.addSeparator()
        m.addAction("Open project", self.open_selected)
        m.addAction("View log", self.view_log)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _reselect(self, job_id):
        self._render()
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(QtCore.Qt.UserRole) == job_id:
                self.table.selectRow(r)

    def prioritize(self):
        j = self.selected()
        if j and j.status in ("queued", "held"):
            self.q.prioritize(j.id)
            self._reselect(j.id)

    def _move_to(self, j, index):
        self.q.move_to(j.id, index)
        self._reselect(j.id)

    def _send_to(self, j, url):
        self.q.send_to(j.id, url)
        self._reselect(j.id)

    def eventFilter(self, obj, ev):
        """Rows dragged in the table reorder the queue itself (only waiting sites move)."""
        if obj is self.table.viewport() and ev.type() == QtCore.QEvent.Drop:
            j = self.selected()
            if j is not None and j.status in ("queued", "held"):
                r = self.table.rowAt(ev.position().toPoint().y())
                self._move_to(j, r if r >= 0 else len(self.q.jobs))
            ev.ignore()
            return True
        return super().eventFilter(obj, ev)

    def _show_details(self):
        j = self.selected()
        if j is None:
            self.details.setHtml(f"<p style='color:{T['ink2']}'>Select a site.</p>")
            return
        esc = lambda s: (s or "").replace("&", "&amp;").replace("<", "&lt;")
        link = lambda p, t=None: f"<a href='{QtCore.QUrl.fromLocalFile(p).toString()}'>{esc(t or p)}</a>"
        h = [f"<h3 style='margin:0'>{esc(j.site)}</h3>",
             f"<p style='color:{status_color(j.status)};font-weight:600'>{j.status_label}"
             f"{' - ' + esc(j.message) if j.message and j.status not in ('review', 'delivered') else ''}</p>",
             "<table cellspacing=3>"]
        rows = [("Customer", esc(j.customer)), ("Images", link(j.images_dir)),
                ("Previous survey", link(j.template, os.path.basename(j.template)) if j.template else "none"),
                ("Output", link(j.out_dir)), ("Quality", odm.PRESETS.get(j.preset or self.q.settings.preset, {}).get("label", "")),
                ("Added", j.added.replace("T", " ")), ("Started", j.started.replace("T", " ")),
                ("Finished", j.finished.replace("T", " "))]
        if j.summary:
            rows.append(("Result", esc(j.summary)))
        if j.delivered_to:
            rows.append(("Delivered", esc(j.message.replace("Delivered ", ""))))
            rows.append(("Delivered to", link(j.delivered_to)))
        h += [f"<tr><td style='color:{T['ink2']}'>{k}</td><td>{v}</td></tr>" for k, v in rows if v]
        h.append("</table>")
        if j.review_notes:
            h.append("<p style='margin-bottom:2px'><b>Check before delivering:</b></p><ul style='margin-top:0'>")
            h += [f"<li>{esc(n)}</li>" for n in j.review_notes]
            h.append("</ul>")
        if j.report_files:
            h.append("<p style='margin-bottom:2px'><b>Report files:</b></p>" +
                     "<br>".join(link(f, os.path.basename(f)) for f in j.report_files))
        self.details.setHtml("".join(h))

    # -------------------------------------------------------------- servers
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

    # ------------------------------------------------------------------ jobs
    def toggle(self):
        if self.runner.running:
            self.runner.stop()
            self.state.status.emit("Queue paused. Sites already on a server keep processing there.")
        else:
            if not self.q.nodes:
                QtWidgets.QMessageBox.information(self, "Batch queue", "Add a processing server first.")
                return
            self.runner = B.BatchRunner(self.q, on_change=self._changed)
            self.runner.start()
        self._update_run_state()

    def add_site(self):
        d = QtWidgets.QDialog
        dlg = AddSiteDialog(self.q, self)
        if dlg.exec() != d.Accepted:
            return
        self.q.add_job(dlg.site.currentText().strip(), dlg.images.text().strip(), **dlg.job_kwargs())
        self._ensure_counts()
        self._dirty = True

    def add_many(self):
        root = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Folder that holds one sub-folder of images per site")
        if not root:
            return
        found = []
        for name in sorted(os.listdir(root)):
            p = os.path.join(root, name)
            if os.path.isdir(p):
                n = len(list_images(p))
                if n:
                    found.append((name, p, n))
        if not found:
            QtWidgets.QMessageBox.information(self, "Add sites", "No sub-folders with images were found.")
            return
        lines = "\n".join(f"  {name}: {n:,} images" + ("  (previous survey found)" if name in self.q.site_history
                                                         else "") for name, _p, n in found)
        total = sum(n for *_x, n in found)
        if QtWidgets.QMessageBox.question(self, "Add sites", f"Add {len(found)} sites ({total:,} images)?\n\n{lines}"
                                          ) != QtWidgets.QMessageBox.Yes:
            return
        for name, p, n in found:
            j = self.q.add_job(name, p)
            j.image_count = n
        self.q.save()
        self._dirty = True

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

    def move(self, delta):
        j = self.selected()
        if j:
            self.q.move_job(j.id, delta)
            self._render()
            for r in range(self.table.rowCount()):
                if self.table.item(r, 0).data(QtCore.Qt.UserRole) == j.id:
                    self.table.selectRow(r)

    def hold(self):
        j = self.selected()
        if j is None:
            return
        with self.q.lock:
            if j.status == "queued":
                j.status, j.message = "held", "On hold"
            elif j.status == "held":
                j.status, j.message = "queued", ""
            self.q.save()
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

    def open_reports(self):
        j = self.selected()
        if j:
            open_path(j.report_dir if j.report_dir and os.path.isdir(j.report_dir) else j.out_dir)

    def view_log(self):
        j = self.selected()
        if j and os.path.exists(j.log_path):
            open_path(j.log_path)

    def approve(self):
        j = self.selected()
        if j is None or j.status not in ("review", "delivered"):
            QtWidgets.QMessageBox.information(self, "Deliver", "Select a site that is ready for review.")
            return
        if not self.q.settings.delivery_root:
            QtWidgets.QMessageBox.information(self, "Deliver", "Set the delivery folder in Settings first.")
            self.edit_settings()
            if not self.q.settings.delivery_root:
                return
        # if the project was opened and edited since, re-export so the delivered files match it
        notes = "\n".join("  • " + n for n in j.review_notes) or "  (none)"
        r = QtWidgets.QMessageBox.question(
            self, "Approve & deliver",
            f"{j.site} - {j.summary}\n\nItems flagged for review:\n{notes}\n\n"
            "Have you checked the project? Approving re-exports the report from the saved project (so your edits "
            f"are included) and copies it to:\n{self.q.settings.delivery_root}")
        if r != QtWidgets.QMessageBox.Yes:
            return
        if self.open_project and getattr(self.state.project, "path", "") == j.project_path and self.state.dirty:
            QtWidgets.QMessageBox.information(self, "Deliver", "Save the open project first (Ctrl+S).")
            return

        def job(progress):
            from ..core.project import Project
            from ..core.reports import export_stockpile_report
            progress(20, "Re-exporting report")
            p = Project.load(j.project_path)
            st = self.q.settings
            try:
                if p.stockpiles:
                    files = export_stockpile_report(p, j.report_dir, st.csv, st.xlsx, st.pdf, st.png)
                    keep = [f for f in j.report_files if "_CutFill" in f]
                    j.report_files = files + keep
            finally:
                p.close()
            progress(70, "Copying")
            return B.deliver(self.q, j)

        def done(dest):
            self._dirty = True
            open_path(dest)

        self._workers.append(run_task(self, job, done, "Deliver"))

    def edit_settings(self):
        dlg = BatchSettingsDialog(self.q.settings, self)
        if dlg.exec() == QtWidgets.QDialog.Accepted:
            with self.q.lock:
                dlg.apply()
                self.q.save()

    def shutdown(self):
        self.runner.stop()
