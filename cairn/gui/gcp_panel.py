"""Ground control points on the Photos & processing page: import the surveyed
coordinates, find the targets in the photos automatically, check the marks
(click a photo to move one, or to mark a GCP that wasn't found), and hand
the gcp_list.txt to processing."""
from __future__ import annotations

import os

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..core import gcp as G
from .common import STATUS, T, ValueCombo, Worker, muted, settings

FORMATS = [("PNEZD", "Point, Northing, Easting, Elevation (PNEZD)"),
           ("PENZD", "Point, Easting, Northing, Elevation (PENZD)"),
           ("NEZ", "Northing, Easting, Elevation (no names)"),
           ("ENZ", "Easting, Northing, Elevation (no names)")]


def _crs_name(text: str) -> str:
    try:
        from pyproj import CRS
        c = CRS.from_user_input(text.strip())
        unit = c.axis_info[0].unit_name if c.axis_info else ""
        return f"{c.name}" + (f" · {unit}" if unit else "")
    except Exception:  # noqa: BLE001
        return ""


def _photo_epsg(images) -> str:
    m = next((m for m in images if m.lat is not None and m.lon is not None), None)
    if m is None:
        return ""
    zone = int((m.lon + 180) // 6) + 1
    return f"EPSG:{(32600 if m.lat >= 0 else 32700) + zone}"


# the coordinate systems offered: the photos' UTM zone (WGS 84 and NAD83) and the Texas State Plane
# zones (NAD83, US survey feet); any other can still be typed in
STATE_PLANE = ("EPSG:2275", "EPSG:2276", "EPSG:2277", "EPSG:2278", "EPSG:2279")


def _crs_choices(images, last: str = "") -> list:
    out = []
    utm = _photo_epsg(images)
    if utm:
        zone = int(utm.split(":")[1]) % 100
        out += [utm] + ([f"EPSG:{26900 + zone}"] if utm.startswith("EPSG:326") else [])
    out += list(STATE_PLANE)
    if last and last.strip() and last.strip() not in out:
        out.insert(0, last.strip())
    return out


class CrsCombo(QtWidgets.QComboBox):
    """A drop-down of coordinate systems ("EPSG:2276 · NAD83 / Texas North Central (ftUS)") that can
    still be typed in. text() is the code part."""
    textChanged = QtCore.Signal(str)

    def __init__(self, codes, current="", parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        for c in codes:
            name = _crs_name(c)
            self.addItem(f"{c} · {name}" if name else c, c)
        self.lineEdit().setPlaceholderText("Pick one, or type e.g. EPSG:6543")
        self.editTextChanged.connect(lambda _t: self.textChanged.emit(self.text()))
        self.setText(current)

    def text(self) -> str:
        t = self.currentText().strip()
        return t.split(" · ")[0].strip()

    def setText(self, code: str):
        code = (code or "").strip()
        i = self.findData(code)
        if i >= 0:
            self.setCurrentIndex(i)
        else:
            self.setEditText(code)


class GcpImportDialog(QtWidgets.QDialog):
    def __init__(self, images, crs_hint: str = "", us_units=True, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ground control points")
        self.setMinimumWidth(560)
        s = settings()
        lay = QtWidgets.QFormLayout(self)
        lay.addRow(muted("The surveyed coordinates of the targets, one per line (a CSV or text file from the "
                         "rover or the surveyor). The targets are then found in the photos automatically."))
        self.path = QtWidgets.QLineEdit()
        b = QtWidgets.QToolButton()
        b.setText("…")
        b.clicked.connect(self._browse)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(self.path, 1)
        h.addWidget(b)
        lay.addRow("File", h)
        self.fmt = QtWidgets.QComboBox()
        for k, v in FORMATS:
            self.fmt.addItem(v, k)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(s.value("gcp_format", "PNEZD"))))
        lay.addRow("Columns", self.fmt)
        self.crs = CrsCombo(_crs_choices(images, s.value("gcp_crs", "")), crs_hint or s.value("gcp_crs", "")
                            or _photo_epsg(images))
        self.crs_name = muted("")
        self.crs.textChanged.connect(lambda t: self.crs_name.setText(_crs_name(t) or "Unknown coordinate system"))
        lay.addRow("Coordinate system", self.crs)
        lay.addRow("", self.crs_name)
        self.crs_name.setText(_crs_name(self.crs.text()))
        self.us = us_units
        tm = float(s.value("gcp_target_m", 0.61))
        if us_units:
            self.size = ValueCombo((1, 1.5, 2, 2.5, 3, 4, 5, 6), "{:g} ft", tm / 0.3048)
        else:
            self.size = ValueCombo((0.3, 0.45, 0.6, 0.75, 0.9, 1.2, 1.5, 2.0), "{:g} m", tm, exact=True)
        self.size.setToolTip("Width of the whole target board (both colours). Helps find it in the photos.")
        lay.addRow("Target size", self.size)
        lay.addRow(muted("Targets: black-and-white checkerboard boards (2×2 squares, or an X). Heights in the "
                         "same unit as the coordinates."))
        self.preview = muted("")
        lay.addRow(self.preview)
        for w in (self.path, self.crs):
            w.textChanged.connect(self._check)
        self.fmt.currentIndexChanged.connect(self._check)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Import and find in photos")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        self.bb = bb
        lay.addRow(bb)
        self._check()

    def _browse(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "GCP coordinates", "",
                                                     "Point files (*.csv *.txt);;All files (*)")
        if f:
            self.path.setText(f)

    def points(self):
        p = self.path.text().strip()
        if not p or not os.path.exists(p):
            return []
        try:
            return G.read_points_file(p, self.fmt.currentData())
        except Exception:  # noqa: BLE001
            return []

    def _check(self):
        pts = self.points()
        ok = bool(pts) and bool(_crs_name(self.crs.text()))
        if pts:
            self.preview.setText(f"{len(pts)} points: " + ", ".join(
                f"{q.name} ({q.x:,.2f}, {q.y:,.2f}, {q.z:,.2f})" for q in pts[:3]) + (" …" if len(pts) > 3 else ""))
        else:
            self.preview.setText("No points read yet." if self.path.text() else "")
        self.bb.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(ok)

    def _ok(self):
        s = settings()
        s.setValue("gcp_format", self.fmt.currentData())
        s.setValue("gcp_crs", self.crs.text().strip())
        s.setValue("gcp_target_m", self.target_m())
        self.accept()

    def target_m(self) -> float:
        return self.size.value() * (0.3048 if self.us else 1.0)


# ====================================================================== review
_CROP = 70          # half size (photo pixels) of a mark's tile
_FIND = 220         # half size of a suggested (not yet marked) tile
_TILE = 190         # tile size on screen


class _PhotoCache:
    def __init__(self, keep=6):
        self.keep = keep
        self.d: dict = {}

    def get(self, path) -> np.ndarray | None:
        if path in self.d:
            img = self.d.pop(path)
            self.d[path] = img
            return img
        try:
            from PIL import Image
            with Image.open(path) as im:
                img = np.asarray(im.convert("RGB"))
        except Exception:  # noqa: BLE001
            return None
        self.d[path] = img
        while len(self.d) > self.keep:
            self.d.pop(next(iter(self.d)))
        return img


class MarkTile(QtWidgets.QFrame):
    """One photo around a GCP: click to put the mark on the target's centre."""
    changed = QtCore.Signal()

    def __init__(self, mark: G.Mark, suggested: bool, parent=None):
        super().__init__(parent)
        self.mark, self.suggested = mark, suggested
        self.setObjectName("card")
        self.pix = None
        self.box = (0, 0, 1, 1)        # crop in photo pixels (c0, r0, c1, r1)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(3)
        self.canvas = QtWidgets.QLabel("Loading…")
        self.canvas.setFixedSize(_TILE, _TILE)
        self.canvas.setAlignment(QtCore.Qt.AlignCenter)
        self.canvas.setCursor(QtCore.Qt.CrossCursor)
        self.canvas.mousePressEvent = self._click
        lay.addWidget(self.canvas)
        row = QtWidgets.QHBoxLayout()
        self.use = QtWidgets.QCheckBox("Use")
        self.use.setChecked(mark.use)
        self.use.toggled.connect(self._use)
        row.addWidget(self.use)
        row.addStretch(1)
        lay.addLayout(row)
        self.info = QtWidgets.QLabel("")
        self.info.setObjectName("kpilabel")
        lay.addWidget(self.info)
        self._text()

    def _text(self):
        k = self.mark
        how = "click the target's centre" if self.suggested and not k.use else (
            "found automatically" if k.auto else "placed by hand")
        self.info.setText(f"{k.image}<br>{how}" + (f" · clarity {k.score:.0f}" if k.auto and k.score else ""))
        self.use.setEnabled(not (self.suggested and not k.use and k.auto is False and k.u == k.pred_u))

    def set_photo(self, img: np.ndarray | None):
        if img is None:
            self.canvas.setText("Can't read this photo")
            return
        half = _FIND if (self.suggested and not self.mark.use) else _CROP
        H, W = img.shape[:2]
        c0, r0 = int(self.mark.u - half), int(self.mark.v - half)
        c1, r1 = c0 + 2 * half, r0 + 2 * half
        self.box = (c0, r0, c1, r1)
        crop = np.zeros((2 * half, 2 * half, 3), np.uint8)
        a0, b0, a1, b1 = max(0, r0), max(0, c0), min(H, r1), min(W, c1)
        if a1 > a0 and b1 > b0:
            crop[a0 - r0:a1 - r0, b0 - c0:b1 - c0] = img[a0:a1, b0:b1]
        q = QtGui.QImage(crop.data, crop.shape[1], crop.shape[0], 3 * crop.shape[1], QtGui.QImage.Format_RGB888).copy()
        self.pix = QtGui.QPixmap.fromImage(q).scaled(_TILE, _TILE, QtCore.Qt.IgnoreAspectRatio,
                                                     QtCore.Qt.SmoothTransformation)
        self._draw()

    def _to_screen(self, u, v):
        c0, r0, c1, r1 = self.box
        return (u - c0) / (c1 - c0) * _TILE, (v - r0) / (r1 - r0) * _TILE

    def _draw(self):
        if self.pix is None:
            return
        pm = QtGui.QPixmap(self.pix)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        x, y = self._to_screen(self.mark.u, self.mark.v)
        if self.mark.use:
            col = QtGui.QColor(STATUS["good"] if self.mark.auto else T["accent"])
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 4))
            for pen_col in (None, col):
                if pen_col is not None:
                    p.setPen(QtGui.QPen(pen_col, 2))
                g, r = 9, 24          # gap in the middle so the target's centre stays visible
                p.drawLine(QtCore.QPointF(x - r, y), QtCore.QPointF(x - g, y))
                p.drawLine(QtCore.QPointF(x + g, y), QtCore.QPointF(x + r, y))
                p.drawLine(QtCore.QPointF(x, y - r), QtCore.QPointF(x, y - g))
                p.drawLine(QtCore.QPointF(x, y + g), QtCore.QPointF(x, y + r))
        else:
            p.setPen(QtGui.QPen(QtGui.QColor(STATUS["warning"]), 2, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(QtCore.QPointF(x, y), 30, 30)
        p.end()
        self.canvas.setPixmap(pm)

    def _click(self, ev):
        if self.pix is None:
            return
        c0, r0, c1, r1 = self.box
        pos = ev.position()
        self.mark.u = c0 + pos.x() / _TILE * (c1 - c0)
        self.mark.v = r0 + pos.y() / _TILE * (r1 - r0)
        self.mark.auto = False
        self.mark.score = 0.0
        self.mark.use = True
        self.use.blockSignals(True)
        self.use.setChecked(True)
        self.use.blockSignals(False)
        self._text()
        self._draw()
        self.changed.emit()

    def _use(self, on):
        self.mark.use = on
        self._draw()
        self._text()
        self.changed.emit()


class GcpReviewDialog(QtWidgets.QDialog):
    """Every GCP with the photos it was found in. Click a photo to move a mark;
    a GCP found in fewer than 3 photos also shows photos to mark it in by hand."""

    def __init__(self, images, gs: G.GcpSet, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Check the ground control points")
        self.resize(1100, 760)
        self.images, self.gs = images, gs
        self.cache = _PhotoCache()
        lay = QtWidgets.QHBoxLayout(self)
        left = QtWidgets.QVBoxLayout()
        self.list = QtWidgets.QListWidget()
        self.list.setFixedWidth(220)
        self.list.currentRowChanged.connect(self._show)
        left.addWidget(self.list, 1)
        left.addWidget(muted("Green cross: found automatically. Teal: placed by you. Click a photo to move the "
                             "mark onto the target's centre; untick Use to leave a photo out. ODM needs each GCP in "
                             "at least 3 photos, 5 or more is better."))
        lay.addLayout(left)
        right = QtWidgets.QVBoxLayout()
        self.title = QtWidgets.QLabel("")
        self.title.setObjectName("emptytitle")
        right.addWidget(self.title)
        self.sub = muted("")
        right.addWidget(self.sub)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        right.addWidget(self.scroll, 1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Save marks")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)
        lay.addLayout(right, 1)
        self.tiles = []
        self._fill_list()
        if self.list.count():
            self.list.setCurrentRow(0)
            self._show(0)

    def _fill_list(self):
        row = max(0, self.list.currentRow())
        self.list.blockSignals(True)
        self.list.clear()
        for p in self.gs.points:
            n = len([k for k in self.gs.marks if k.gcp == p.name and k.use])
            it = QtWidgets.QListWidgetItem(f"{p.name}   ·   {n} photo{'s' if n != 1 else ''}")
            it.setForeground(QtGui.QColor(STATUS["good"] if n >= 3 else (STATUS["warning"] if n else
                                                                         STATUS["critical"])))
            self.list.addItem(it)
        self.list.setCurrentRow(min(row, self.list.count() - 1))
        self.list.blockSignals(False)

    def _show(self, row):
        if row < 0 or row >= len(self.gs.points):
            return
        p = self.gs.points[row]
        marks = self.gs.marks_of(p.name)
        self.title.setText(p.name)
        self.sub.setText(f"X {p.x:,.3f} · Y {p.y:,.3f} · Z {p.z:,.3f}")
        tiles = [(k, False) for k in marks]
        if len([k for k in marks if k.use]) < 5:
            have = {k.image for k in marks}
            for k in G.candidates(self.images, self.gs, p.name, 8):
                if k.image not in have and len(tiles) < 12:
                    tiles.append((k, True))
        host = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(host)
        cols = 4
        self.tiles = []
        for i, (k, sug) in enumerate(tiles):
            t = MarkTile(k, sug)
            t.changed.connect(lambda t=t: self._tile_changed(t))
            grid.addWidget(t, i // cols, i % cols)
            self.tiles.append(t)
        grid.setRowStretch(len(tiles) // cols + 1, 1)
        self.scroll.setWidget(host)
        if not tiles:
            self.sub.setText(self.sub.text() + " · no photo should show this point: check its coordinates and the "
                                               "coordinate system")
        QtCore.QTimer.singleShot(0, self._load_tiles)

    def _load_tiles(self):
        tiles = list(self.tiles)
        for t in tiles:
            QtWidgets.QApplication.processEvents()
            if t not in self.tiles:
                return              # another GCP was picked meanwhile
            t.set_photo(self.cache.get(t.mark.path))

    def _tile_changed(self, t):
        if t.suggested and t.mark.use and t.mark not in self.gs.marks:
            self.gs.marks.append(t.mark)
            t.suggested = False
            t.set_photo(self.cache.get(t.mark.path))
        self._fill_list()


# ====================================================================== the card
class GcpCard(QtWidgets.QGroupBox):
    """'Ground control points (optional)' on the Photos & processing page."""
    gcpFileChanged = QtCore.Signal(str)           # the gcp_list.txt to process with ("" = none)

    def __init__(self, state, parent=None):
        super().__init__("Ground control points (optional)", parent)
        self.state = state
        self.gs: G.GcpSet | None = None
        self.target_m = 0.61
        self._worker = None
        lay = QtWidgets.QVBoxLayout(self)
        self.text = muted("")
        lay.addWidget(self.text)
        row = QtWidgets.QHBoxLayout()
        self.btn_add = QtWidgets.QPushButton("Add coordinates…")
        self.btn_add.clicked.connect(self.import_points)
        self.btn_find = QtWidgets.QPushButton("Find in photos")
        self.btn_find.setToolTip("Look for each target in the photos again (marks you placed by hand are kept)")
        self.btn_find.clicked.connect(self.find)
        self.btn_check = QtWidgets.QPushButton("Check marks…")
        self.btn_check.clicked.connect(self.review)
        self.btn_more = QtWidgets.QToolButton()
        self.btn_more.setText("•••")
        self.btn_more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        m = QtWidgets.QMenu(self.btn_more)
        m.addAction("Use a gcp_list.txt made elsewhere…", self.use_file)
        m.addAction("Remove the GCPs from this survey", self.remove)
        self.btn_more.setMenu(m)
        for w in (self.btn_add, self.btn_find, self.btn_check):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.btn_more)
        lay.addLayout(row)
        self.bar = QtWidgets.QProgressBar()
        self.bar.hide()
        lay.addWidget(self.bar)
        state.projectLoaded.connect(self.load)
        self.load()

    # -------------------------------------------------------------- files
    def _folder(self) -> str:
        p = self.state.project
        return p.folder if p.path else ""

    def _json(self) -> str:
        f = self._folder()
        return os.path.join(f, "gcp.json") if f else ""

    def load(self):
        self.gs = None
        j = self._json()
        if j and os.path.exists(j):
            try:
                self.gs, extra = G.load_set(j)
                self.target_m = float(extra.get("target_m", self.target_m))
            except Exception:  # noqa: BLE001
                self.gs = None
        self._update()

    def _save(self):
        j = self._json()
        if not j or self.gs is None:
            return
        G.save_set(j, self.gs, {"target_m": self.target_m})
        out = G.default_path(self._folder())
        n = G.write_gcp_list(out, self.gs)
        self.gcpFileChanged.emit(out if n else "")

    def _update(self):
        gs = self.gs
        has = gs is not None and bool(gs.points)
        self.btn_find.setVisible(has)
        self.btn_check.setVisible(has)
        if not has:
            self.text.setText("Surveyed targets on the ground make the model's position and heights match your "
                              "survey exactly. Add their coordinates and they are found in the photos for you.")
        else:
            ok = len({k.gcp for k in gs.marks if k.use and
                      len([m for m in gs.marks if m.gcp == k.gcp and m.use]) >= 3})
            col = STATUS["good"] if ok == len(gs.points) else STATUS["warning"]
            self.text.setText(f"<span style='color:{col}'>●</span> {G.summary(gs)}")
        win = self.window()
        plot = getattr(getattr(win, "pages", {}).get("process"), "photos", None) if win else None
        if plot is not None:
            plot.show_gcps(gs)

    # -------------------------------------------------------------- actions
    def _need_saved(self) -> bool:
        if self.state.project.path:
            return True
        QtWidgets.QMessageBox.information(self, "Ground control points", "Save the survey first: the GCPs are kept "
                                                                          "in its folder.")
        return False

    def import_points(self):
        if not self._need_saved():
            return
        p = self.state.project
        dsm = p.dsm()
        hint = ""
        if dsm is not None and dsm.crs is not None:
            epsg = dsm.crs.to_epsg()
            hint = f"EPSG:{epsg}" if epsg else ""
        d = GcpImportDialog(p.images, settings().value("gcp_crs", "") or hint, p.units == "us", self)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        self.gs = G.GcpSet(d.crs.text().strip(), d.points())
        self.target_m = d.target_m()
        self._save()
        self._update()
        if p.images:
            self.find()

    def find(self):
        p = self.state.project
        if self.gs is None or not self.gs.points:
            return
        if not p.images:
            QtWidgets.QMessageBox.information(self, "Ground control points", "Add the flight's photos first.")
            return
        if self._worker is not None and self._worker.isRunning():
            return
        gs, images, target = self.gs, list(p.images), self.target_m
        self.bar.setValue(0)
        self.bar.show()
        self.btn_find.setEnabled(False)

        def job(progress):
            return G.detect(images, gs, target, progress=lambda v, t="": progress(v, t),
                            cancelled=lambda: w.cancelled)

        w = Worker(job, self)
        w.progress.connect(lambda v, t: (self.bar.setValue(v), self.text.setText(t) if t else None))

        def done(res):
            self.bar.hide()
            self.btn_find.setEnabled(True)
            self.gs = res
            self._save()
            self._update()
            self.review()

        def failed(msg):
            self.bar.hide()
            self.btn_find.setEnabled(True)
            self._update()
            QtWidgets.QMessageBox.warning(self, "Ground control points", f"Could not look for the targets:\n{msg}")

        w.done.connect(done)
        w.failed.connect(failed)
        self._worker = w
        w.start()

    def review(self):
        if self.gs is None:
            return
        import copy
        gs = copy.deepcopy(self.gs)
        d = GcpReviewDialog(self.state.project.images, gs, self)
        if d.exec() == QtWidgets.QDialog.Accepted:
            self.gs = gs
            self._save()
            self._update()

    def use_file(self):
        if not self._need_saved():
            return
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "gcp_list.txt", "", "GCP list (*.txt);;All files (*)")
        if not f:
            return
        try:
            self.gs = G.read_gcp_list(f, self.state.project.images)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Ground control points", f"Could not read it:\n{exc}")
            return
        self._save()
        self._update()

    def remove(self):
        if self.gs is None:
            return
        if QtWidgets.QMessageBox.question(self, "Ground control points", "Stop using GCPs for this survey?") \
                != QtWidgets.QMessageBox.Yes:
            return
        for f in (self._json(), G.default_path(self._folder()) if self._folder() else ""):
            if f and os.path.exists(f):
                os.replace(f, f + ".removed")
        self.gs = None
        self.gcpFileChanged.emit("")
        self._update()

    def gcp_file(self) -> str:
        f = G.default_path(self._folder()) if self._folder() else ""
        return f if self.gs is not None and f and os.path.exists(f) else ""
