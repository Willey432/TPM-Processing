"""Photos & processing: add the flight's photos, set the survey date, the ground
control points and the quality, pick the device, and make the 3D model."""
from __future__ import annotations

import os
import sys
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ..core import workload as W
from ..core.pointcloud import rasterize_cloud
from ..engine import odm
from .common import STATUS, ValueCombo, h1, hint, muted, open_path, run_task, settings
from .device_panel import DevicePicker
from .gcp_panel import GcpCard
from .page_images import PhotosPanel
from .. import APP_NAME, named_folder


def L_section(name: str) -> str:
    from ..core import library as L
    return L.section_of(name) or L.DEFAULT_SECTION


def _host() -> str:
    import socket
    return socket.gethostname()


class ProcessPage(QtWidgets.QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.proc: QtCore.QProcess | None = None
        self.node_worker = None
        self.t0 = 0.0
        self._attached = False      # following a run started before TPM Processing was last closed
        self._saw_finish = False
        self._checked_dirs: set[str] = set()
        self._bg_worker = None
        self._run_info = None       # {name, images, preset} of the local run in progress
        self._loading = False
        self.setAcceptDrops(True)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.addWidget(h1("Photos & processing"))
        self.next_hint = hint("")
        lay.addWidget(self.next_hint)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(14)
        lay.addLayout(row, 1)
        self.photos = PhotosPanel(state, self)

        # -------- left column: the steps, top to bottom
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(370)
        self._left_scroll = scroll
        scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        lw = QtWidgets.QWidget()
        left = QtWidgets.QVBoxLayout(lw)
        left.setContentsMargins(0, 0, 8, 0)
        scroll.setWidget(lw)
        row.addWidget(scroll, 1)                  # the steps fill the page

        g1 = QtWidgets.QGroupBox("1  Photos")
        QtWidgets.QVBoxLayout(g1).addWidget(self.photos.box)
        left.addWidget(g1)

        g2 = QtWidgets.QGroupBox("2  Customer, site and date")
        dl = QtWidgets.QVBoxLayout(g2)
        from .place_picker import PlaceForm
        self.place = PlaceForm(None)
        self.place.changed.connect(self._place_changed)
        self.date = self.place.day                 # the flight date: picked on a calendar
        dl.addWidget(self.place)
        self.place_hint = QtWidgets.QLabel("")
        self.place_hint.setWordWrap(True)
        self.place_hint.setStyleSheet(f"color:{STATUS['warning']}; font-weight:600")
        self.place_hint.hide()
        dl.addWidget(self.place_hint)
        self.month_line = muted("")
        self.month_line.setWordWrap(True)
        dl.addWidget(self.month_line)
        left.addWidget(g2)

        self.gcps = GcpCard(state)
        self.gcps.setTitle("3  Ground control points (optional)")
        self.gcps.gcpFileChanged.connect(lambda _f: self._update_next_hint())
        left.addWidget(self.gcps)

        main = QtWidgets.QGroupBox("4  Point cloud settings")
        ml = QtWidgets.QVBoxLayout(main)
        ml.addWidget(muted("The photos become a point cloud, a surface (DSM) and a photo map (orthomosaic)."))
        pr = QtWidgets.QFormLayout()
        self.preset = QtWidgets.QComboBox()
        for k, v in odm.PRESETS.items():
            self.preset.addItem(v["label"], k)
        self.preset.currentIndexChanged.connect(self._preset_changed)
        pr.addRow("Quality", self.preset)
        ml.addLayout(pr)
        self.btn_adv = QtWidgets.QToolButton()
        self.btn_adv.setText("Advanced")
        self.btn_adv.setCheckable(True)
        self.btn_adv.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.btn_adv.setArrowType(QtCore.Qt.RightArrow)
        self.btn_adv.setToolTip("Engine on this computer, resolutions, GPS accuracy and extra ODM options")
        ml.addWidget(self.btn_adv)
        self.advanced = QtWidgets.QWidget()
        al = QtWidgets.QVBoxLayout(self.advanced)
        al.setContentsMargins(0, 0, 0, 0)
        ml.addWidget(self.advanced)
        left.addWidget(main)
        self.btn_adv.toggled.connect(self._show_advanced)

        opts = QtWidgets.QWidget()
        ol = QtWidgets.QFormLayout(opts)
        ol.setContentsMargins(0, 0, 0, 0)
        res = (1, 1.5, 2, 2.5, 3, 4, 5, 7.5, 10, 15, 20)
        self.dem_res = ValueCombo(res, "{:g} cm/px", 5, exact=True)
        self.ortho_res = ValueCombo(res, "{:g} cm/px", 2, exact=True)
        ol.addRow("DSM resolution", self.dem_res)
        ol.addRow("Ortho resolution", self.ortho_res)
        self.dtm = QtWidgets.QCheckBox("Bare-ground model (DTM) - used by auto-detect")
        self.boundary = QtWidgets.QCheckBox("Crop to flight boundary")
        self.skip3d = QtWidgets.QCheckBox("Skip textured 3D mesh (faster)")
        self.gpu = QtWidgets.QCheckBox("Use NVIDIA GPU (Docker :gpu image)")
        self.rerun = QtWidgets.QCheckBox("Start over (ignore earlier partial results)")
        for w in (self.dtm, self.boundary, self.skip3d, self.gpu, self.rerun):
            ol.addRow(w)
        self.gps_acc = ValueCombo((0, 0.02, 0.03, 0.05, 0.1, 0.2, 0.5, 1, 2, 3, 5, 10), "{:g} m", 0,
                                  labels={0: "Auto (from RTK tags)"}, exact=True)
        ol.addRow("GPS accuracy", self.gps_acc)
        self.extra = QtWidgets.QLineEdit()
        self.extra.setPlaceholderText("e.g. --matcher-neighbors 12")
        ol.addRow("Extra ODM args", self.extra)
        al.addWidget(opts)

        eng = QtWidgets.QGroupBox("This computer's engine")
        el = QtWidgets.QFormLayout(eng)
        self.engine = QtWidgets.QComboBox()
        self.engine.addItem("Docker (opendronemap/odm)", "docker")
        if sys.platform != "darwin":            # (OpenDroneMap has no Mac build: Docker or a server there)
            self.engine.addItem("Native ODM install", "native")
        self.engine.addItem("NodeODM server", "nodeodm")
        self.engine.currentIndexChanged.connect(self._engine_changed)
        el.addRow("Run with", self.engine)
        self.odm_root = QtWidgets.QLineEdit()
        b = QtWidgets.QToolButton()
        b.setText("…")
        b.clicked.connect(self._pick_root)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(self.odm_root)
        h.addWidget(b)
        self.row_root = QtWidgets.QWidget()
        self.row_root.setLayout(h)
        h.setContentsMargins(0, 0, 0, 0)
        el.addRow("ODM folder", self.row_root)
        self.node_url = QtWidgets.QLineEdit("http://localhost:3000")
        self.node_token = QtWidgets.QLineEdit()
        self.node_token.setEchoMode(QtWidgets.QLineEdit.Password)
        el.addRow("NodeODM URL", self.node_url)
        el.addRow("Token", self.node_token)
        self.engine_status = muted("")
        el.addRow(self.engine_status)
        chk = QtWidgets.QPushButton("Check engine")
        chk.clicked.connect(self.check_engine)
        el.addRow(chk)
        self.btn_setup = QtWidgets.QPushButton("Set up processing on this computer…")
        self.btn_setup.setToolTip("Download and install OpenDroneMap for Windows (no Docker needed), then use it "
                                  "as this computer's engine")
        self.btn_setup.clicked.connect(lambda: self.setup_engine())
        el.addRow(self.btn_setup)
        al.addWidget(eng)

        self.next_box = QtWidgets.QGroupBox("Point cloud ready: what is it for?")
        nl = QtWidgets.QVBoxLayout(self.next_box)
        nl.addWidget(muted("Pick the work for this survey. It opens the page for it, and the Status page tracks it."))
        nr = QtWidgets.QHBoxLayout()
        self.work_btns = {}
        from ..core import stages as G
        for key, label in G.WORKS.items():
            b = QtWidgets.QPushButton(label)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.choose_work(k))
            nr.addWidget(b)
            self.work_btns[key] = b
        nl.addLayout(nr)
        self.next_box.hide()
        left.addWidget(self.next_box)

        self.devices = DevicePicker(self)
        self.devices.setTitle("5  Process on")
        self.devices.changed.connect(self._device_changed)
        left.addWidget(self.devices)

        go = QtWidgets.QWidget()
        gl = QtWidgets.QVBoxLayout(go)
        gl.setContentsMargins(0, 4, 0, 0)
        btns = QtWidgets.QHBoxLayout()
        self.btn_start = QtWidgets.QPushButton("Start processing")
        self.btn_start.setObjectName("big")
        self.btn_start.clicked.connect(self.start)
        self.btn_cancel = QtWidgets.QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel)
        btns.addWidget(self.btn_start, 1)
        btns.addWidget(self.btn_cancel)
        gl.addLayout(btns)
        self.engine_line = muted("")
        gl.addWidget(self.engine_line)
        imp_btn = QtWidgets.QPushButton("Already processed? Import results ▾")
        imp_menu = QtWidgets.QMenu(imp_btn)
        imp_menu.addAction("ODM / WebODM results folder…", self.import_odm_folder)
        imp_menu.addAction("Point cloud (LAS / LAZ / XYZ)…", self.import_cloud)
        imp_menu.addSeparator()
        imp_menu.addAction("Surface (DSM GeoTIFF)…", lambda: self.import_raster("dsm"))
        imp_menu.addAction("Photo map (orthomosaic GeoTIFF)…", lambda: self.import_raster("ortho"))
        imp_menu.addAction("Bare ground (DTM GeoTIFF)…", lambda: self.import_raster("dtm"))
        imp_btn.setMenu(imp_menu)
        gl.addWidget(imp_btn)
        left.addWidget(go)
        left.addStretch(1)
        self.btn_adv.setChecked(settings().value("process_advanced", "false") in ("true", True))
        self._show_advanced(self.btn_adv.isChecked())

        # -------- under the steps: the run's folder, report and log. The flight path is
        # checked in its own window when the photos come in; how a run is going is on the Status page and
        # the Processing queue (the progress widgets below are kept off the page).
        # (the photo list isn't on the page either: the photos' summary is in step 1)
        right = QtWidgets.QVBoxLayout()
        right.setContentsMargins(4, 0, 0, 0)
        left.insertLayout(left.count() - 1, right)       # under the steps (before the last stretch)
        self.photos.table.setParent(self)
        self.photos.table.hide()
        self.stage = QtWidgets.QLabel("Idle")
        self.elapsed = muted("")
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)                 # tenths of a percent
        self._bar_anim = QtCore.QPropertyAnimation(self.bar, b"value", self)
        self._bar_anim.setDuration(900)
        self.prog = None                           # odm.ProgressModel of the run being followed
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(20000)
        for w in (self.stage, self.elapsed, self.bar, self.log):
            w.setParent(self)
            w.hide()
        self.outputs = muted("")
        self.outputs.setWordWrap(True)
        right.addWidget(self.outputs)
        ob = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Flight path…")
        b.setToolTip("Check the flight path of the photos in this survey")
        b.clicked.connect(lambda: self.photos.check_flight())
        ob.addWidget(b)
        self.btn_folder = QtWidgets.QPushButton("Processing folder")
        self.btn_folder.clicked.connect(lambda: open_path(self.work_dir()))
        self.btn_report = QtWidgets.QPushButton("Processing report (PDF)")
        self.btn_report.clicked.connect(self._open_report)
        b2 = QtWidgets.QPushButton("Log…")
        b2.setToolTip("What the photogrammetry engine wrote while processing (to look into a failed run)")
        b2.clicked.connect(self.show_log)
        ob.addWidget(self.btn_folder)
        ob.addWidget(self.btn_report)
        ob.addWidget(b2)
        ob.addStretch(1)
        right.addLayout(ob)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._load_settings()
        state.projectLoaded.connect(self.refresh)
        state.surfacesChanged.connect(self.refresh)
        state.imagesChanged.connect(self._images_changed)
        sig = getattr(state, "detailsChanged", None)
        if sig is not None:
            sig.connect(self._load_date)

    def show_log(self):
        """The processing log, in a window of its own."""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Processing log")
        dlg.resize(900, 560)
        lay = QtWidgets.QVBoxLayout(dlg)
        t = QtWidgets.QPlainTextEdit()
        t.setObjectName("log")
        t.setReadOnly(True)
        t.setPlainText(self.log.toPlainText() or "Nothing yet: the log fills in while a survey is processed here.")
        t.moveCursor(QtGui.QTextCursor.End)
        lay.addWidget(t, 1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        dlg.exec()

    # ------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.photos.import_paths(paths)

    def add_folder(self):
        self.photos.add_folder()

    # ------------------------------------------------------------ survey date
    def _load_date(self):
        """Fill Customer / Site / Section / date from the survey. The date starts as the day the photos
        were taken (from their DJI tags) and can be changed on the calendar."""
        from .place_picker import find_library
        p = self.state.project
        days = p.flight_days()
        if days and not p.report.survey_date:
            p.report.survey_date = days[0]
            self.state.mark_dirty()
        lib = find_library(self)
        if lib is not None:
            self.place.lib = lib
        self._loading = True
        try:
            self.place.blockSignals(True)
            self.place._fill_customers(p.report.customer.strip())
            self.place._fill_sites(p.report.site.strip())
            self.place.section.setCurrentText(L_section(p.report.section))
            self.place.day.setDate(QtCore.QDate.fromString(p.survey_date(), "yyyy-MM-dd"))
        finally:
            self.place.blockSignals(False)
            self._loading = False
        d = self.place.day.date()
        txt = f"Report month: <b>{d.toString('MMMM yyyy')}</b>."
        if days and days[0] != p.survey_date():
            txt += f" The photos say they were taken on {QtCore.QDate.fromString(days[0], 'yyyy-MM-dd').toString('d MMM yyyy')}."
        elif days:
            txt += " Taken from the photos; click the date to change it."
        elif p.images:
            txt += " These photos carry no date: click the date to pick the day the site was flown."
        self.month_line.setText(txt)

    def _place_changed(self):
        if getattr(self, "_loading", False):
            return
        p = self.state.project
        v = self.place.values()
        new = (v["customer"], v["site"], v["section"], v["date"])
        old = (p.report.customer, p.report.site, p.report.section or "Stockpiles", p.report.survey_date)
        if new == old:
            return
        p.report.customer, p.report.site, p.report.section, p.report.survey_date = new
        if new[0].strip() and new[1].strip():
            self.place_hint.hide()
        self._auto_name()
        self.state.mark_dirty()
        self.state.detailsChanged.emit()

    def _date_changed(self, d):
        self._place_changed()

    def _images_changed(self):
        self._match_place()
        self._load_date()
        self._auto_name()
        self._update_next_hint()
        self.devices._fill()

    def _match_place(self):
        """New photos with no customer/site yet: if a filed survey was flown at the same place, fill its
        customer, site and section (the date stays the new photos' own)."""
        from ..core import library as L
        from .place_picker import find_library
        p = self.state.project
        if not p.images or p.report.customer.strip() or p.report.site.strip():
            return
        lib = find_library(self)
        if lib is None:
            return
        lat, lon = L.photo_centre(p.images)
        hit = L.nearest_survey(getattr(lib, "surveys", []) or [], lat, lon, exclude=p.path or "")
        if hit is None:
            return
        p.report.customer, p.report.site = hit.customer, hit.site
        p.report.section = hit.section_label
        self.state.mark_dirty()
        self.state.detailsChanged.emit()

    def _auto_name(self):
        """Name the survey (and so its file) from the site, section and flight date once photos are in,
        unless it was named by hand."""
        from ..core import library as L
        p = self.state.project
        if not p.images or p.name not in ("Untitled survey", getattr(p, "_auto_name", None)):
            return
        site = p.report.site.strip()
        day = p.survey_date()
        name = L.survey_name(p.report.customer.strip(), site, day, p.report.section) if site else f"Survey {day}"
        if name != p.name:
            p.name = name
            p._auto_name = name
            self.state.mark_dirty()
            self.state.detailsChanged.emit()

    # ------------------------------------------------------------ devices
    def job_size(self) -> tuple[int, str]:
        return len(self.state.project.images), self.preset.currentData() or "volumetric"

    def engine_label(self) -> str:
        return self.engine.currentText()

    def local_running(self):
        if not self._run_info or not self.btn_cancel.isEnabled():
            return None
        return dict(self._run_info, elapsed=time.time() - self.t0, progress=float(self.bar.value()) / 10.0)

    def _device_changed(self):
        d = self.devices.selected()
        if d is None or d.kind == "local":
            self.btn_start.setText("Start processing")
            self.engine_line.setText(f"Runs on this computer with {self.engine.currentText()} "
                                     "· change it under Advanced")
        else:
            self.btn_start.setText(f"Send to {d.name}")
            self.engine_line.setText(f"The photos are uploaded to {d.name} through the batch queue. Once uploaded "
                                     f"you can close {APP_NAME}; the results come back into this survey.")
        self._update_next_hint()

    def _show_advanced(self, on):
        self.advanced.setVisible(on)
        self.btn_adv.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        settings().setValue("process_advanced", bool(on))

    # -------------------------------------------------------------- settings
    def _load_settings(self):
        s = settings()
        from ..engine import odm_setup
        found = odm_setup.find_installed()
        i = self.engine.findData(s.value("engine", "native" if found else "docker"))
        self.engine.setCurrentIndex(max(i, 0))
        self.odm_root.setText(s.value("odm_root", found or ("C:\\ODM" if os.name == "nt" else "")))
        self.node_url.setText(s.value("nodeodm_url", "http://localhost:3000"))
        self.node_token.setText(s.value("nodeodm_token", ""))
        self._engine_changed()

    def _save_settings(self):
        s = settings()
        s.setValue("engine", self.engine.currentData())
        s.setValue("odm_root", self.odm_root.text())
        s.setValue("nodeodm_url", self.node_url.text())
        s.setValue("nodeodm_token", self.node_token.text())

    def _engine_changed(self):
        e = self.engine.currentData()
        self.row_root.setEnabled(e == "native")
        self.node_url.setEnabled(e == "nodeodm")
        self.node_token.setEnabled(e == "nodeodm")
        self.gpu.setEnabled(e == "docker")
        if e == "docker":
            self.gpu.setText("Use NVIDIA GPU (Docker :gpu image)")
            self.gpu.setToolTip("")
        else:
            self.gpu.setText("NVIDIA GPU: chosen by the processing server")
            self.gpu.setToolTip(
                "When processing on a server, the server decides: processing_server.bat starts it with the NVIDIA "
                "GPU whenever the computer has one (the Processing queue page on the server shows GPU or CPU). "
                "This box only applies to the 'Docker on this computer' engine.")
        self._device_changed()

    def _preset_changed(self):
        p = odm.PRESETS[self.preset.currentData()]
        self.dem_res.setValue(p["dem"])
        self.ortho_res.setValue(p["ortho"])
        if hasattr(self, "devices"):
            self.devices._fill()           # the times on each device follow the quality

    def options(self) -> odm.OdmOptions:
        return odm.OdmOptions(
            preset=self.preset.currentData(), dem_resolution_cm=self.dem_res.value(),
            ortho_resolution_cm=self.ortho_res.value(), dtm=self.dtm.isChecked(), gpu=self.gpu.isChecked(),
            auto_boundary=self.boundary.isChecked(), skip_3dmodel=self.skip3d.isChecked(),
            gcp_file=self.gcp_file(), gps_accuracy_m=self.gps_acc.value(),
            extra_args=self.extra.text().strip() + (" --rerun-all" if self.rerun.isChecked() else ""))

    def _sync_work(self):
        from ..core import stages as G
        p = self.state.project
        ready = bool(p.dsm_path and os.path.exists(p.dsm_path))
        self.next_box.setVisible(ready)
        cur = p.report.work or ""
        for k, b in self.work_btns.items():
            b.setChecked(k == cur)
            b.setObjectName("primary" if k == cur else "")
            b.style().unpolish(b)
            b.style().polish(b)

    def choose_work(self, key):
        """After processing: what the point cloud is for. Saved, then its page opens."""
        from ..core import stages as G
        p = self.state.project
        if p.report.work != key:
            p.report.work = key
            from ..core import activity
            activity.log(p, activity.WORK, G.WORKS[key])
            self.state.mark_dirty()
            win = self.window()
            if p.path and hasattr(win, "save_project"):
                win.save_project()
        self._sync_work()
        self._update_next_hint()
        win = self.window()
        if hasattr(win, "show_page"):
            win.show_page(G.WORK_PAGE[key])

    def refresh(self):
        self._sync_work()
        o = odm.OdmOptions.from_dict(self.state.project.processing)
        i = self.preset.findData(o.preset)
        self.preset.setCurrentIndex(max(i, 0))
        self.dem_res.setValue(o.dem_resolution_cm)
        self.ortho_res.setValue(o.ortho_resolution_cm)
        self.dtm.setChecked(o.dtm)
        self.boundary.setChecked(o.auto_boundary)
        self.skip3d.setChecked(o.skip_3dmodel)
        # the NVIDIA GPU is used whenever this PC has one, unless this survey was set otherwise
        self.gpu.setChecked(o.gpu if "gpu" in (self.state.project.processing or {}) else _has_nvidia())
        self.gps_acc.setValue(o.gps_accuracy_m)
        self._gcp_stored = o.gcp_file
        self._load_date()
        self.devices._fill()
        self.extra.setText(o.extra_args.replace("--rerun-all", "").strip())
        p = self.state.project
        lines = []
        for label, path in (("DSM", p.dsm_path), ("DTM", p.dtm_path), ("Orthomosaic", p.ortho_path),
                            ("Point cloud", p.cloud_path)):
            if path:
                lines.append(f"<b>{label}</b>: {path}")
        self.outputs.setText("<br>".join(lines) if lines else "No surfaces loaded yet.")
        self._update_next_hint()
        self.btn_report.setEnabled(bool(p.odm_dir and os.path.exists(os.path.join(p.odm_dir, "odm_report", "report.pdf"))))
        QtCore.QTimer.singleShot(300, self.check_background)

    def _update_next_hint(self):
        p = self.state.project
        if self.btn_cancel.isEnabled():
            txt = "Processing… you can keep working on other surveys; the results load here when it ends."
        elif p.dsm_path and os.path.exists(p.dsm_path):
            txt = ("Done. Next: pick what the point cloud is for (Stockpiles, Cut / fill or Contour map)." if not p.report.work else "Done. Next: open the " + {"stockpiles": "Stockpiles", "cutfill": "Cut / fill", "contours": "Contours"}.get(p.report.work, "Stockpiles") + " page.")
        elif not p.images:
            txt = "Start by adding the flight's photos (drag them onto this page), or import results you processed before."
        else:
            d = self.devices.selected()
            where = "this computer" if d is None or d.kind == "local" else d.name
            txt = (f"{len(p.images):,} photos ready. Check the survey date, add GCPs if you have them, pick the "
                   f"quality, then start on {where}.")
        self.next_hint.setText(txt)

    def work_dir(self) -> str:
        p = self.state.project
        if p.odm_dir:
            return p.odm_dir
        base = p.folder if p.path else named_folder(os.path.expanduser("~"), "Projects")
        return os.path.join(base, "processing")

    # ---------------------------------------------------------------- engine
    def check_engine(self):
        self._save_settings()
        e = self.engine.currentData()
        if e == "docker":
            ok, msg = odm.docker_available()
        elif e == "native":
            root = self.odm_root.text().strip()
            script = os.path.join(root, "run.bat" if os.name == "nt" else "run.sh")
            ok, msg = os.path.exists(script), (f"Found {script}" if os.path.exists(script) else f"{script} not found")
        else:
            try:
                info = odm.NodeOdmClient(self.node_url.text(), self.node_token.text()).info()
                ok, msg = True, f"NodeODM {info.get('version', '')}, engine {info.get('engineVersion', '')}, " \
                                f"queue {info.get('taskQueueCount', 0)}"
            except Exception as exc:
                ok, msg = False, f"Cannot reach server: {exc}"
        self.engine_status.setText(("✔ " if ok else "✖ ") + msg)
        return ok

    # ------------------------------------------------- one-click engine setup
    def _offer_setup(self, why: str) -> bool:
        """No engine here: offer to install OpenDroneMap (then start again). False if not offered/declined."""
        from ..engine import odm_setup
        ok, _msg = odm_setup.supported()
        if not ok:
            return False
        found = odm_setup.find_installed([self.odm_root.text().strip()])
        if found:
            self._use_native(found)
            QtCore.QTimer.singleShot(0, self.start)
            return True
        r = QtWidgets.QMessageBox.question(
            self, "Set up processing",
            f"{why}\n\n{APP_NAME} can set it up for you now: it downloads OpenDroneMap (a large download, a few "
            "GB) and installs it. This takes 10–30 minutes, once. Windows may ask once to allow Microsoft's "
            "Visual C++ runtime.\n\nSet it up now? (Or send the survey to a processing server instead.)")
        if r != QtWidgets.QMessageBox.Yes:
            return False
        self.setup_engine(then_start=True)
        return True

    def setup_engine(self, then_start: bool = False):
        from ..engine import odm_setup
        ok, msg = odm_setup.supported()
        if not ok:
            QtWidgets.QMessageBox.information(self, "Set up processing", msg)
            return
        found = odm_setup.find_installed()
        if found and not then_start:
            r = QtWidgets.QMessageBox.question(
                self, "Set up processing", f"OpenDroneMap is already installed in {found}.\n\n"
                "Yes = use it\nNo = download the latest version again")
            if r == QtWidgets.QMessageBox.Yes:
                self._use_native(found)
                return

        def done(root):
            self._use_native(root)
            QtWidgets.QMessageBox.information(self, "Set up processing", "OpenDroneMap is installed: this "
                                              "computer can process photos now.")
            if then_start:
                self.start()
        run_task(self, lambda prog: odm_setup.setup(progress=lambda pc, m: prog(pc, m)), done,
                 title="Set up processing", text="Finding OpenDroneMap's latest version…")

    def _use_native(self, root: str):
        self.engine.setCurrentIndex(max(0, self.engine.findData("native")))
        self.odm_root.setText(root)
        self._save_settings()
        self._engine_changed()
        self.engine_status.setText(f"✔ OpenDroneMap in {root}")

    def _pick_root(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "ODM install folder (contains run.bat / run.sh)")
        if d:
            self.odm_root.setText(d)

    def gcp_file(self) -> str:
        """The GCP card's gcp_list.txt, else one set on an earlier version of this page."""
        f = self.gcps.gcp_file()
        if f:
            return f
        old = getattr(self, "_gcp_stored", "")
        return old if old and os.path.exists(old) else ""

    def _open_report(self):
        p = os.path.join(self.state.project.odm_dir, "odm_report", "report.pdf")
        if os.path.exists(p):
            open_path(p)

    # ------------------------------------------------------------------- run
    def _require_saved(self) -> bool:
        """Save the survey by itself into its place in the projects folder (Customer/Site/Section/date).
        Only when step 2 has no customer or site yet is there nowhere to put it: then point there."""
        p = self.state.project
        if p.path:
            if self.state.dirty:
                self.window().save_project()
            return True
        if not (p.report.customer.strip() and p.report.site.strip()):
            self.place_hint.setText("Pick the customer and site here first, so the survey can be filed "
                                    "in its folder.")
            self.place_hint.show()
            self.place.setFocus()
            return False
        self.place_hint.hide()
        return bool(self.window().save_project()) and bool(p.path)

    def start(self):
        p = self.state.project
        imgs = [m.path for m in p.images if os.path.exists(m.path)]
        if len(imgs) < 5:
            QtWidgets.QMessageBox.information(self, "Process", "Add at least 5 of the flight's photos first (step 1).")
            return
        if not self._require_saved():
            return
        self._save_settings()
        if not self.devices.is_local():
            self.send_to_server()
            return
        if self.engine.currentData() == "nodeodm" and self.node_url.text().strip():
            self.send_to_server(self._queue_node())       # a processing server: through the queue too
            return
        if self.engine.currentData() == "docker":
            own = self._own_server()
            if own:
                # this PC runs the processing server (processing_server.bat): use it, not a second ODM
                # beside it. It has the GPU, keeps its work inside Docker's own disk (much quicker than a
                # Windows folder) and runs one survey at a time with all of the PC.
                self.send_to_server(own)
                return
        opt = self.options()
        p.processing = opt.to_dict()
        p.processing["extra_args"] = self.extra.text().strip()
        wd = self.work_dir()
        os.makedirs(wd, exist_ok=True)
        # let go of the last run's surface and photo, so ODM can replace them (Windows locks open files)
        p.close()
        locked = odm.locked_outputs(wd)
        if locked:
            names = "\n".join(os.path.relpath(f, wd) for f in locked[:8])
            QtWidgets.QMessageBox.warning(
                self, "Process",
                "These results from the last run are open in another program, so processing could not "
                f"replace them and would stop near the end:\n\n{names}\n\nClose any other program that has "
                f"them open (QGIS, another {APP_NAME} window, a File Explorer preview, a photo viewer), then "
                "press Start again.")
            return
        p.odm_dir = wd
        self._run_info = {"name": p.name, "images": len(imgs), "preset": opt.preset}
        self._live_path, self._live_images, self._live_t = p.path, len(imgs), 0.0
        self._live_task = ""
        from ..core import activity
        activity.log(p, activity.PROCESSING, "on this computer")
        self.state.mark_dirty()
        self.log.clear()
        self._new_progress(len(imgs), opt.preset)
        e = self.engine.currentData()
        self.t0 = time.time()
        self.timer.start(1000)
        if e == "nodeodm":
            self._start_nodeodm(imgs, opt, wd)
            return
        if e == "docker":
            ok, msg = odm.docker_available()
            if not ok:
                self.timer.stop()
                if self._offer_setup("Docker isn't running on this computer, so it can't process photos."):
                    return
                QtWidgets.QMessageBox.warning(self, "Docker", msg + "\n\nInstall Docker Desktop (with WSL2 on "
                                              "Windows) or choose another engine.")
                return
            name = odm.running_container(wd)
            if name:
                r = QtWidgets.QMessageBox.question(
                    self, "Already processing",
                    f"This project is already being processed in the background (it was started before {APP_NAME} "
                    "was closed).\n\nYes = follow that run\nNo = stop it and start again")
                if r == QtWidgets.QMessageBox.Yes:
                    self.attach(name)
                    return
                self._log("Stopping the earlier run…")
                odm.docker_stop(name)
            others = [n for n in odm.docker_running_odm() if n != name]
            if others:
                r = QtWidgets.QMessageBox.question(
                    self, "Another run is going",
                    f"{len(others)} other processing run(s) are already going in Docker (for example one started "
                    f"before {APP_NAME} was updated, or for another project). Running two at once makes both slower "
                    "and can run out of memory.\n\nYou can see and stop them in Docker Desktop → Containers.\n\n"
                    "Start this one anyway?")
                if r != QtWidgets.QMessageBox.Yes:
                    self.timer.stop()
                    return
            if os.path.abspath(wd).startswith("\\\\"):
                QtWidgets.QMessageBox.warning(
                    self, "Process on this computer",
                    "This survey is in a network folder, which Docker on this computer cannot read.\n\n"
                    "Process it on the processing server instead (Process on: the server), or open the survey "
                    "from the projects folder's own path on the computer that has it (e.g. C:\\TPM Projects).")
                self.timer.stop()
                return
            # Photos are gathered into the survey's own folder first: Docker cannot see photos on an SD card,
            # a USB drive or a network folder (it would hand ODM an empty folder).
            self._log(f"Gathering {len(imgs)} photos into the survey folder…")
            QtWidgets.QApplication.processEvents()
            img_dir = odm.prepare_workspace(wd, imgs)
            n = odm.count_images(img_dir)
            if n < 2:
                QtWidgets.QMessageBox.warning(
                    self, "Process on this computer",
                    f"Only {n} usable photo(s) could be put in {img_dir}. Check that the photos are JPG or TIF "
                    "files and that the drive they are on is still connected.")
                self.timer.stop()
                return
            self._log(f"{n} photos ready.")
            cmd = odm.docker_command(wd, opt)
        else:
            from ..engine import odm_setup
            if not odm_setup.is_installed(self.odm_root.text().strip()):
                self.timer.stop()
                if not self._offer_setup("OpenDroneMap isn't installed on this computer yet."):
                    QtWidgets.QMessageBox.warning(self, "Process on this computer",
                                                  "Set the ODM folder (Advanced › This computer's engine).")
                return
            odm.prepare_workspace(wd, imgs)
            cmd = odm.native_command(self.odm_root.text().strip(), wd, opt)
        self._log("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        self._attached = False
        self._saw_finish = False
        self.proc = QtCore.QProcess(self)
        self.proc.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(lambda err: self._log(f"Process error: {err}"))
        self.proc.start(cmd[0], cmd[1:])
        self._running(True)

    def _own_server(self):
        """(url, name) of the processing server running on this PC, as a queue device; None if none is."""
        from ..core import serverhost as SH
        try:
            if SH.uses_gpu() is None or not SH.local_token():
                return None
        except Exception:  # noqa: BLE001
            return None
        return self._queue_node(SH.LOCAL_URL, SH.local_token())

    def _queue_node(self, url: str | None = None, token: str | None = None):
        """The processing server set under Advanced (engine: processing server), as a queue device:
        (url, name). It is added to the queue's servers if it isn't one yet."""
        from ..core import batch as B
        url = (url or self.node_url.text()).strip()
        if "://" not in url:
            url = "http://" + url
        bp = getattr(self.window(), "pages", {}).get("batch")
        if bp is None:
            return None
        for n in bp.q.nodes:
            if n.url.rstrip("/") == url.rstrip("/"):
                return n.url, n.name
        from ..core import serverhost as SH
        label = "This computer" if SH.is_this_computer(url) else url.split("://", 1)[-1].split(":")[0]
        with bp.q.lock:
            bp.q.nodes.append(B.Node(url, odm.clean_token(token if token is not None else self.node_token.text()),
                                     label=label))
            bp.q.save()
        bp._fill_nodes()
        return url, label

    def send_to_server(self, target=None):
        """Hand the survey to the batch queue for the chosen server, with this page's settings; then this
        page starts a new survey (the run is followed on the Processing queue and Status pages)."""
        p = self.state.project
        win = self.window()
        bp = getattr(win, "pages", {}).get("batch")
        if target is not None:
            from types import SimpleNamespace
            d = SimpleNamespace(url=target[0], name=target[1])
        else:
            d = self.devices.selected()
        if d is None or bp is None:
            return
        if self.state.dirty and hasattr(win, "save_project") and not win.save_project():
            return
        opt = self.options()
        p.processing = opt.to_dict()
        p.processing["extra_args"] = self.extra.text().strip()
        from ..core import activity
        activity.log(p, activity.PROCESSING, f"on {d.name}")
        self.state.mark_dirty()
        if hasattr(self.window(), "save_project"):
            self.window().save_project()
        try:
            job = bp.add_survey(p.path, d.url, preset=opt.preset, gcp_file=opt.gcp_file,
                                extra_args=opt.extra_args)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Process", str(exc))
            return
        n = job.image_count or len(p.images)
        self.state.status.emit(f"{job.site}: sent to {d.name} ({n:,} photos). Follow it on the Processing queue "
                               "and Status pages; the results come back into the survey.")
        self._fresh_page(f"✓ {job.site} was sent to {d.name} ({n:,} photos"
                         + (", with GCPs" if opt.gcp_file else "") + "). It is on the Processing queue and "
                         "Status pages, and its results come back into the survey by themselves.\n\n"
                         "Add the next flight's photos to start another survey.")
        QtCore.QTimer.singleShot(500, self.devices.refresh)

    def _fresh_page(self, message: str = ""):
        """Start a new, empty survey on this page (the one just sent is saved and on its way)."""
        from ..core.project import Project
        from .common import settings as _settings
        np_ = Project()
        np_.units = _settings().value("default_units", "us")
        self.state.set_project(np_)
        self.state.dirty = False
        self.log.clear()
        if message:
            self._log(message)
        self.stage.setText("Idle")
        self._set_bar(0, animate=False)
        self.elapsed.setText("")

    def _start_nodeodm(self, imgs, opt, wd):
        from .common import Worker
        client = odm.NodeOdmClient(self.node_url.text(), self.node_token.text())
        name = self.state.project.name

        def job(progress):
            def log(line):
                progress(-1, "LOG:" + line)
            return client.run(name, imgs, opt, wd, log, lambda p, t="": progress(p, t),
                              lambda: worker.cancelled)

        worker = Worker(job, self)
        worker.progress.connect(self._node_progress)
        worker.done.connect(lambda outs: self._done(outs))
        worker.failed.connect(lambda msg: (self._log("FAILED: " + msg), self._live("failed", force=True),
                                           self._running(False), self.timer.stop()))
        self.node_worker = worker
        worker.start()
        self._running(True)

    def _node_progress(self, p, text):
        if text.startswith("LOG:"):
            self._log(text[4:])
            if text.startswith("LOG:NodeODM task ") and text.rstrip().endswith(" created"):
                self._live_task = text[len("LOG:NodeODM task "):].split()[0]
                self._live(force=True)
            if self.prog is not None:
                self.prog.feed(text[4:])
            return
        if p >= 0 and self.prog is not None:
            self.prog.set_floor(p)
            self._set_bar(self.prog.value())
        if text and (self.prog is None or self.prog.k < 0):
            self.stage.setText(text)

    # ---- the run's live status, seen by every device (Status board, Processing queue, phone)
    def live_note(self, status: str = "processing") -> dict | None:
        """This computer's run as a live note (what every other device is told), or None."""
        path = getattr(self, "_live_path", "")
        if not path:
            return None
        from datetime import datetime, timedelta
        from ..core.activity import current_user
        now = time.time()
        pct = self.prog.value() if self.prog is not None else 0.0
        eta = ""
        if status == "processing" and self.prog is not None and getattr(self, "t0", 0):
            el = now - self.t0
            left = max(60.0, (self.prog.expected_s - el) if pct < 5 else el * (100 - pct) / max(pct, 1))
            eta = (datetime.now() + timedelta(seconds=left)).isoformat(timespec="minutes")
        p = self.state.project
        return dict(status=status, progress=round(pct), stage=self.stage.text(), where=_host(),
                    user=current_user(), images=getattr(self, "_live_images", 0), eta=eta,
                    customer=p.report.customer, site=p.report.site, date=p.survey_date(), job="local",
                    task=getattr(self, "_live_task", ""))

    def _live(self, status: str = "processing", force: bool = False):
        path = getattr(self, "_live_path", "")
        if not path:
            return
        now = time.time()
        if not force and now - getattr(self, "_live_t", 0.0) < 3:
            return
        self._live_t = now
        from .liveboard import board
        note = self.live_note(status)
        if note:
            board().publish(path, **note)

    def _live_end(self):
        path = getattr(self, "_live_path", "")
        if path:
            from .liveboard import board
            board().clear(path)
        self._live_path = ""

    def _running(self, on: bool):
        self.btn_start.setEnabled(not on)
        self.btn_cancel.setEnabled(on)
        if on:
            self._live(force=True)
        p = self.state.project
        if on:
            p.close()                    # ODM replaces the last run's files: keep them closed until it ends
            p._hold_dir = self.work_dir()
        elif p._hold_dir:
            p._hold_dir = ""
            self.state.surfacesChanged.emit()      # show the surface again (new or, if the run failed, old)
        self._update_next_hint()

    def _log(self, line: str):
        self.log.appendPlainText(line.rstrip())

    def _read(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if odm.log_finished_ok(data):
            self._saw_finish = True
        for line in data.splitlines():
            self._log(line)
            if self.prog is None:
                self._new_progress(len(self.state.project.images))
            self.prog.feed(line)

    def _set_bar(self, pct: float, animate: bool = True):
        """Move the bar to pct (0..100): forward smoothly, never back (except to 0 for a new run)."""
        target = int(round(max(0.0, min(100.0, pct)) * 10))
        cur = self.bar.value()
        if target < cur and target != 0:
            return
        self._bar_anim.stop()
        if not animate or target == 0 or target - cur > 300:
            self.bar.setValue(target)
            return
        self._bar_anim.setStartValue(cur)
        self._bar_anim.setEndValue(target)
        self._bar_anim.start()

    def _new_progress(self, images: int, preset: str = "volumetric"):
        from ..core import workload
        try:
            est = workload.estimate_s(images, preset)
        except Exception:  # noqa: BLE001
            est = images * 12.0
        self.prog = odm.ProgressModel(images, est)
        self._set_bar(0, animate=False)

    def _tick(self):
        if self.is_processing() or (self.node_worker and self.node_worker.isRunning()):
            self._live()
        if self.prog is not None:
            self._set_bar(self.prog.value())
            if self.prog.k >= 0 or self.prog.done:
                self.stage.setText(self.prog.label)
        s = int(time.time() - self.t0)
        self.elapsed.setText(f"Elapsed {s // 3600:d}:{(s // 60) % 60:02d}:{s % 60:02d}")

    def detach(self):
        """Stop following the log (TPM Processing is closing); the engine keeps running."""
        if self.proc and self.proc.state() != QtCore.QProcess.NotRunning:
            self.proc.finished.disconnect(self._finished)
            self.proc.kill()
            self.proc.waitForFinished(3000)

    def is_processing(self) -> bool:
        return bool(self.proc and self.proc.state() != QtCore.QProcess.NotRunning)

    def cancel(self):
        if QtWidgets.QMessageBox.question(self, "Cancel", "Stop processing? Work done so far is kept, so the next "
                                          "run carries on from the last finished stage.") != QtWidgets.QMessageBox.Yes:
            return
        self.stop_processing()

    def stop_processing(self):
        uses_docker = self._attached or self.engine.currentData() == "docker"
        if self.proc and self.proc.state() != QtCore.QProcess.NotRunning:
            self.proc.finished.disconnect(self._finished)
            self.proc.kill()
        if uses_docker and self.state.project.odm_dir:
            self._log("Stopping the processing engine…")
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            try:
                for name in odm.container_names(self.work_dir()):
                    odm.docker_stop(name)
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
        if self.node_worker:
            self.node_worker.cancel()
        self._log("Cancelled.")
        self._live_end()
        self.stage.setText("Cancelled")
        self._attached = False
        self._running(False)
        self.timer.stop()

    # ------------------------------------------------- runs left in the background
    def attach(self, name: str):
        """Follow a container that was started before TPM Processing was last closed."""
        self.log.clear()
        self._log("Processing was started earlier and is still running in the background. Following it…")
        self._attached = True
        self._saw_finish = False
        self._live_path, self._live_images, self._live_t = self.state.project.path, len(self.state.project.images), 0.0
        self._new_progress(len(self.state.project.images))
        self.t0 = time.time()
        self.elapsed.setText("")
        self.stage.setText("Still processing (started earlier)")
        self.proc = QtCore.QProcess(self)
        self.proc.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self.proc.start("docker", ["logs", "-f", "--tail", "400", name])
        self._running(True)

    def check_background(self):
        """On opening a project: pick up a run that is still going, or results
        that finished while TPM Processing was closed."""
        p = self.state.project
        if not p.path or not p.odm_dir or self.is_processing() or self.node_worker and self.node_worker.isRunning():
            return
        wd = self.work_dir()
        if wd in self._checked_dirs or not os.path.isdir(wd):
            return
        self._checked_dirs.add(wd)
        from .common import Worker
        w = Worker(lambda _prog: odm.running_container(wd), self)

        def done(name):
            if self.state.project.path != p.path:
                return
            if name:
                self.attach(name)
                self.state.status.emit("Processing is still running in the background - following it on the Process page.")
                return
            outs = odm.collect_outputs(wd)
            if "dsm" in outs and os.path.normcase(outs["dsm"]) != os.path.normcase(p.dsm_path or ""):
                self._log(f"Processing finished while {APP_NAME} was closed. Results loaded.")
                self.stage.setText(f"Finished (while {APP_NAME} was closed)")
                self._set_bar(100, animate=False)
                self._apply_outputs(outs)
                self.state.status.emit(f"Processing finished while {APP_NAME} was closed - results loaded.")

        w.done.connect(done)
        self._bg_worker = w
        w.start()

    def _finished(self, code, _status):
        self.timer.stop()
        self._running(False)
        if self._attached:
            self._attached = False
            outs = odm.collect_outputs(self.work_dir())
            if self._saw_finish and "dsm" in outs:
                self._done(outs)
            else:
                self._live("failed", force=True)
                self.stage.setText("The background run stopped - see log")
                QtWidgets.QMessageBox.warning(self, "Processing", "The processing that was running in the background "
                                              "stopped before finishing. The last lines of the log usually say why. "
                                              "Press Start processing to carry on from the last finished stage.")
            return
        if code != 0:
            self._live("failed", force=True)
            if code == 137 or code == -9 or "Killed" in self.log.toPlainText()[-3000:]:
                self.stage.setText("Ran out of memory - see log")
            else:
                self.stage.setText(f"Failed (exit code {code}) - see log")
            QtWidgets.QMessageBox.warning(self, "Processing failed",
                                          "The engine stopped with an error. The last lines of the log usually say why "
                                          "(not enough overlap, out of memory, unreadable images…).")
            return
        self._done(odm.collect_outputs(self.work_dir()))

    def _done(self, outs: dict):
        self.timer.stop()
        self._live_end()
        info, self._run_info = self._run_info, None
        if info and "dsm" in outs and not self._attached and self.t0:
            try:
                self.devices.history.add(W.LOCAL, info["preset"], info["images"], time.time() - self.t0)
            except Exception:  # noqa: BLE001
                pass
        self._running(False)
        if "dsm" not in outs:
            self.stage.setText("Finished, but no DSM was produced - check the log")
            return
        self._set_bar(100, animate=False)
        self.stage.setText("Finished")
        t0 = getattr(self, "t0", 0) or 0
        self._apply_outputs(dict(outs, run_s=time.time() - t0) if t0 else outs)
        from ..core import activity
        activity.log(self.state.project, activity.PROCESSED, "on this computer")

    def _apply_outputs(self, outs: dict):
        p = self.state.project
        p.dsm_path = outs.get("dsm", p.dsm_path)
        p.dtm_path = outs.get("dtm", p.dtm_path)
        p.ortho_path = outs.get("ortho", p.ortho_path)
        p.cloud_path = outs.get("cloud", p.cloud_path)
        for pile in p.stockpiles:
            pile.stale = True
        if "stats" in outs:
            st = odm.read_stats(outs["stats"])
            if st:
                self._log("Summary: " + ", ".join(f"{k}={v}" for k, v in st.items()))
        try:
            from ..core.quality import assess
            p.processing = dict(p.processing or {}, quality=assess(p))
        except Exception:  # noqa: BLE001
            pass
        if outs.get("run_s"):
            p.processing = dict(p.processing or {}, run_s=round(float(outs["run_s"])))
        self.state.mark_dirty()
        self.state.surfacesChanged.emit()
        self.refresh()

    # ---------------------------------------------------------------- import
    def import_odm_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "ODM / WebODM project folder (or extracted all.zip)")
        if not d:
            return
        outs = odm.collect_outputs(d)
        if "dsm" not in outs:
            QtWidgets.QMessageBox.warning(self, "Import", "No odm_dem/dsm.tif found in that folder.")
            return
        self.state.project.odm_dir = d
        self._apply_outputs(outs)

    def import_raster(self, kind: str):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, f"Select {kind.upper()} GeoTIFF", "",
                                                     "GeoTIFF (*.tif *.tiff);;All files (*)")
        if not f:
            return
        p = self.state.project
        setattr(p, {"dsm": "dsm_path", "dtm": "dtm_path", "ortho": "ortho_path"}[kind], f)
        if kind == "dsm":
            for pile in p.stockpiles:
                pile.stale = True
        self.state.mark_dirty()
        self.state.surfacesChanged.emit()
        self.refresh()

    def import_cloud(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Point cloud", "",
                                                     "Point clouds (*.las *.laz *.xyz *.txt *.csv *.pts)")
        if not f:
            return
        cell, ok = QtWidgets.QInputDialog.getDouble(self, "Surface from point cloud",
                                                    "Grid cell size (in the cloud's units, e.g. 0.05 m):",
                                                    0.05, 0.005, 10.0, 3)
        if not ok:
            return
        crs = None
        from ..core.pointcloud import cloud_info
        try:
            info = cloud_info(f)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Point cloud", str(exc))
            return
        if info.get("crs") is None:
            epsg, ok = QtWidgets.QInputDialog.getInt(self, "Coordinate system",
                                                     "The file has no coordinate system. EPSG code "
                                                     "(e.g. 32617 = UTM 17N, 6494 = Michigan South ft):", 32617, 1000, 999999)
            if not ok:
                return
            from rasterio.crs import CRS
            crs = CRS.from_epsg(epsg)
        if not self._require_saved():
            return
        out = os.path.join(self.state.project.folder, "surfaces",
                           os.path.splitext(os.path.basename(f))[0] + "_dsm.tif")

        def job(progress):
            return rasterize_cloud(f, out, cell, "mean", crs, progress=lambda v: progress(v, "Gridding points"))

        def done(path):
            p = self.state.project
            p.dsm_path = path
            p.cloud_path = f
            for pile in p.stockpiles:
                pile.stale = True
            self.state.mark_dirty()
            self.state.surfacesChanged.emit()
            self.refresh()

        run_task(self, job, done, "Building surface from point cloud")


_nvidia: bool | None = None


def _has_nvidia() -> bool:
    """An NVIDIA graphics card (its driver's nvidia-smi answers): ODM's :gpu image can use it."""
    global _nvidia
    if _nvidia is None:
        import shutil
        import subprocess
        exe = shutil.which("nvidia-smi")
        ok = False
        if exe:
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                ok = subprocess.run([exe, "-L"], capture_output=True, timeout=8, creationflags=flags).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        _nvidia = ok
    return _nvidia
