"""The flight's photos (shown on the Photos & processing page): import, RTK quality, flight path."""
from __future__ import annotations

import os

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ..core.exif import list_images, read_image_meta, summarize
from .common import STATUS, T, muted, nitem, run_task, titem

IMAGE_EXTS = (".jpg", ".jpeg", ".tif", ".tiff", ".dng")


def _kpi(title):
    w = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    v = QtWidgets.QLabel("-")
    v.setStyleSheet("font-weight:600")
    t = QtWidgets.QLabel(title)
    t.setObjectName("kpilabel")
    lay.addWidget(v)
    lay.addWidget(t)
    return w, v


class PhotosPanel(QtCore.QObject):
    """The flight's photos: the add / drop box, a summary, the photo list and the flight path.
    The Photos & processing page lays these widgets out."""

    def __init__(self, state, parent):
        super().__init__(parent)
        self.state = state
        self.parent_widget = parent
        # ---- the box (empty: a big add button; else the summary)
        self.box = QtWidgets.QWidget()
        bl = QtWidgets.QVBoxLayout(self.box)
        bl.setContentsMargins(0, 0, 0, 0)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.setStyleSheet("QStackedWidget, QStackedWidget > QWidget { background: transparent; }")
        bl.addWidget(self.stack)
        empty = QtWidgets.QWidget()
        el = QtWidgets.QVBoxLayout(empty)
        el.setContentsMargins(0, 4, 0, 4)
        lbl = muted("No photos yet. Drag the flight's photos (or their folder) onto this page, or:")
        el.addWidget(lbl)
        self.btn_add_big = QtWidgets.QPushButton("Add photos…")
        self.btn_add_big.setObjectName("big")
        self.btn_add_big.clicked.connect(self.add_folder)
        el.addWidget(self.btn_add_big)
        self.stack.addWidget(empty)
        full = QtWidgets.QWidget()
        fl = QtWidgets.QVBoxLayout(full)
        fl.setContentsMargins(0, 0, 0, 0)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(18)
        self.k_count = _kpi("photos")
        self.k_rtk = _kpi("RTK fixed")
        self.k_acc = _kpi("RTK σ (H / V)")
        self.k_gsd = _kpi("ground resolution")
        self.k_cam = _kpi("camera")
        for i, (w, _v) in enumerate((self.k_count, self.k_rtk, self.k_acc, self.k_gsd, self.k_cam)):
            grid.addWidget(w, i // 3, i % 3)
        fl.addLayout(grid)
        self.warn = muted("")
        fl.addWidget(self.warn)
        row = QtWidgets.QHBoxLayout()
        self.btn_add = QtWidgets.QPushButton("Add more…")
        self.btn_add.clicked.connect(self.add_folder)
        self.btn_clear = QtWidgets.QPushButton("Remove all")
        self.btn_clear.clicked.connect(self.clear)
        row.addWidget(self.btn_add)
        row.addWidget(self.btn_clear)
        row.addStretch(1)
        fl.addLayout(row)
        self.stack.addWidget(full)

        self.table = QtWidgets.QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(["File", "Time", "Latitude", "Longitude", "Alt (m)",
                                              "AGL (m)", "RTK", "σH (cm)", "σV (cm)"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.plot = pg.PlotWidget()
        self.plot.setAspectLocked(True)
        self.plot.setLabel("bottom", "Easting offset (m)")
        self.plot.setLabel("left", "Northing offset (m)")
        self.plot.showGrid(x=True, y=True, alpha=0.15)
        self.plot.addLegend(offset=(10, 10))
        self.gcp_items = []
        self._flight_dlg = None                    # the flight path window while it is open
        state.projectLoaded.connect(self.refresh)
        state.imagesChanged.connect(self.refresh)

    def window(self):
        return self.parent_widget

    # --------------------------------------------------------------- actions
    def add_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self.parent_widget, "Folder with the flight's photos")
        if d:
            self.import_paths([d])

    def import_paths(self, items):
        """Folders and / or photo files (dragged in or picked)."""
        paths, d = [], ""
        for it in items:
            if os.path.isdir(it):
                paths += list_images(it)
                d = d or it
            elif it.lower().endswith(IMAGE_EXTS):
                paths.append(it)
                d = d or os.path.dirname(it)
        if not paths:
            QtWidgets.QMessageBox.information(self.parent_widget, "Photos", "No JPEG/TIFF photos found there.")
            return
        existing = {m.path for m in self.state.project.images}
        paths = [p for p in paths if p not in existing]

        def job(progress):
            out = []
            for i, p in enumerate(paths):
                out.append(read_image_meta(p))
                if i % 10 == 0:
                    progress(int(100 * i / len(paths)), f"Reading tags {i}/{len(paths)}")
            return out

        def done(metas):
            pr = self.state.project
            if not pr.images_dir:
                pr.images_dir = d
            pr.images.extend(m for m in metas)
            bad = [m for m in metas if m.error]
            if bad:
                QtWidgets.QMessageBox.warning(self.parent_widget, "Photos", f"{len(bad)} files could not be read and were skipped.")
            pr.images = [m for m in pr.images if not m.error]
            self.state.mark_dirty()
            self.state.imagesChanged.emit()
            added = [m.path for m in metas if not m.error]
            if added:
                QtCore.QTimer.singleShot(0, lambda: self.check_flight(added))

        run_task(self.parent_widget, job, done, "Reading image tags")

    def check_flight(self, added=None):
        """A window with the flight path, to check it looks right: "Looks right", or take the photos just
        added out again (the wrong folder, another day's flight)."""
        metas = self.state.project.images
        if not metas:
            QtWidgets.QMessageBox.information(self.parent_widget, "Flight path", "Add the flight's photos first.")
            return
        dlg = QtWidgets.QDialog(self.parent_widget)
        dlg.setObjectName("flightcheck")
        dlg.setWindowTitle("Check the flight path")
        dlg.resize(820, 640)
        lay = QtWidgets.QVBoxLayout(dlg)
        n = len(added) if added else len(metas)
        days = sorted({m.timestamp[:10] for m in metas if m.timestamp})
        head = muted(f"<b>{n:,} photo{'s' * (n != 1)}</b>{' added' if added else ''}"
                     + (f" · flown {', '.join(days)}" if days else "")
                     + ". Does the flight path cover the site as you flew it?")
        head.setWordWrap(True)
        lay.addWidget(head)
        if not any(m.lat is not None for m in metas):
            lay.addWidget(muted("These photos have no GPS position, so there is no flight path to show."))
        lay.addWidget(self.plot, 1)
        self.plot.show()
        bb = QtWidgets.QHBoxLayout()
        bb.addStretch(1)
        drop = None
        if added:
            drop = QtWidgets.QPushButton("Remove these photos")
            drop.clicked.connect(lambda: dlg.done(2))
            bb.addWidget(drop)
        ok = QtWidgets.QPushButton("Looks right")
        ok.setObjectName("primary")
        ok.setDefault(True)
        ok.clicked.connect(dlg.accept)
        bb.addWidget(ok)
        lay.addLayout(bb)
        self._flight_dlg = dlg
        r = dlg.exec()
        self.plot.setParent(None)                  # (kept for the next time)
        self.plot.hide()
        self._flight_dlg = None
        if r == 2 and added:
            gone = set(added)
            pr = self.state.project
            pr.images = [m for m in pr.images if m.path not in gone]
            if not pr.images:
                pr.images_dir = ""
            self.state.mark_dirty()
            self.state.imagesChanged.emit()

    def clear(self):
        if not self.state.project.images:
            return
        if QtWidgets.QMessageBox.question(self.parent_widget, "Photos", "Remove all photos from the survey?") \
                != QtWidgets.QMessageBox.Yes:
            return
        self.state.project.images = []
        self.state.project.images_dir = ""
        self.state.mark_dirty()
        self.state.imagesChanged.emit()

    # --------------------------------------------------------------- display
    def refresh(self):
        metas = self.state.project.images
        self.stack.setCurrentIndex(1 if metas else 0)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(metas))
        for r, m in enumerate(metas):
            self.table.setItem(r, 0, titem(m.name))
            self.table.setItem(r, 1, titem(m.timestamp.replace("T", " ")))
            self.table.setItem(r, 2, nitem(m.lat, "{:.7f}"))
            self.table.setItem(r, 3, nitem(m.lon, "{:.7f}"))
            self.table.setItem(r, 4, nitem(m.alt_abs, "{:.2f}"))
            self.table.setItem(r, 5, nitem(m.alt_rel, "{:.1f}"))
            self.table.setItem(r, 6, titem(m.rtk_label))
            self.table.setItem(r, 7, nitem(m.rtk_std_h * 100 if m.rtk_std_h is not None else None, "{:.1f}"))
            self.table.setItem(r, 8, nitem(m.rtk_std_v * 100 if m.rtk_std_v is not None else None, "{:.1f}"))
        self.table.setSortingEnabled(True)

        s = summarize(metas)
        self.k_count[1].setText(f"{s.count:,}")
        has_rtk = any(m.rtk_flag is not None for m in metas)
        self.k_rtk[1].setText(f"{s.rtk_fixed_pct:.0f}%" if has_rtk else "not reported")
        if s.mean_std_h is not None:
            self.k_acc[1].setText(f"{s.mean_std_h * 100:.1f} / {s.mean_std_v * 100:.1f} cm")
        else:
            self.k_acc[1].setText("-")
        self.k_gsd[1].setText(f"{s.gsd_cm:.1f} cm/px" if s.gsd_cm else "-")
        self.k_cam[1].setText(", ".join(s.cameras)[:28] or "-")
        warns = []
        if s.count and has_rtk and s.rtk_fixed_pct < 95:
            warns.append(f"⚠ Only {s.rtk_fixed_pct:.0f}% of images have an RTK fixed solution - add checkpoints "
                         "or GCPs to confirm accuracy.")
        if s.count and not has_rtk:
            warns.append("ⓘ No DJI RTK tags found - accuracy will rely on standard GPS unless you add GCPs.")
        if len(s.cameras) > 1:
            warns.append("ⓘ Images from more than one camera are mixed in this project.")
        if s.count and s.nadir_pct > 90:
            warns.append("ⓘ Nadir-only flight: add an oblique or crosshatch pass for steep pile faces and highwalls.")
        self.warn.setText("\n".join(warns))

        self.plot.clear()
        pts = [(m.lon, m.lat, m.rtk_flag) for m in metas if m.lat is not None]
        if not pts:
            return
        from pyproj import Transformer
        lon0, lat0 = pts[0][0], pts[0][1]
        zone = int((lon0 + 180) // 6) + 1
        epsg = (32600 if lat0 >= 0 else 32700) + zone
        tf = Transformer.from_crs(4326, epsg, always_xy=True)
        e, n = tf.transform([p[0] for p in pts], [p[1] for p in pts])
        self._frame = (epsg, float(np.mean(e)), float(np.mean(n)))
        e, n = np.array(e) - np.mean(e), np.array(n) - np.mean(n)
        flags = np.array([p[2] if p[2] is not None else -1 for p in pts])
        self.plot.plot(e, n, pen=pg.mkPen("#c2c2c2", width=1))
        groups = [("RTK fixed", flags == 50, STATUS["good"]), ("RTK float", flags == 34, STATUS["warning"]),
                  ("Single / none", (flags != 50) & (flags != 34) & (flags >= 0), STATUS["critical"]),
                  ("No RTK tag", flags < 0, "#257de0")]
        for label, sel, col in groups:
            if sel.any():
                self.plot.plot(e[sel], n[sel], pen=None, symbol="o", symbolSize=7, symbolBrush=col,
                               symbolPen=pg.mkPen("#ffffff", width=1), name=f"{label} ({int(sel.sum())})")
        self.show_gcps(getattr(self, "_gcps", None))

    def show_gcps(self, gs):
        """Draw the ground control points on the flight path (triangles, green when found in photos)."""
        self._gcps = gs
        for it in self.gcp_items:
            self.plot.removeItem(it)
        self.gcp_items = []
        frame = getattr(self, "_frame", None)
        if gs is None or not gs.points or frame is None:
            return
        from pyproj import Transformer
        try:
            tf = Transformer.from_crs(gs.crs, frame[0], always_xy=True)
        except Exception:  # noqa: BLE001
            return
        found = {k.gcp for k in gs.marks if k.use}
        xs, ys = tf.transform([q.x for q in gs.points], [q.y for q in gs.points])
        for q, x, y in zip(gs.points, xs, ys):
            ok = q.name in found
            it = self.plot.plot([x - frame[1]], [y - frame[2]], pen=None, symbol="t1", symbolSize=13,
                                symbolBrush=STATUS["good"] if ok else STATUS["critical"],
                                symbolPen=pg.mkPen("#000000", width=1))
            lab = pg.TextItem(q.name, anchor=(0, 1), color=T["ink"])
            lab.setPos(x - frame[1] + 1.5, y - frame[2] + 1.5)
            self.plot.addItem(lab)
            self.gcp_items += [it, lab]
