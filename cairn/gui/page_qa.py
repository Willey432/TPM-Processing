"""Contours page: a contour map of the site (previewed live as the settings change, zoomable, saved with
the survey's reports), contour lines for CAD/GIS, plus checkpoint accuracy and pile-boundary exports."""
from __future__ import annotations

import os

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..core import accuracy, exports
from ..core.surface import crs_label
from .common import (T, Segmented, ValueCombo, Worker, fit_form, h1, hint, muted, nitem, open_path, run_task,
                     settings, titem)

CONTOUR_STEPS = (0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50)
PREVIEW_DELAY_MS = 350          # a change waits this long for the next before the preview is drawn again
DETAIL_DELAY_MS = 450           # zooming or panning the map view waits this long before drawing it sharper
MAX_ZOOM = 24.0                 # times the whole map
PAGE_DPI = 220
VIEW_PX_PER_IN = 120            # map view: a figure inch per this many screen pixels (labels read at ~11 px)
VIEWS = (("page", "Page", "The whole page as it will print: title, legend and notes"),
         ("map", "Map", "Just the map, filling the preview: zoom in and it is drawn again in finer detail"))
EMPTY_TEXT = "The contour map shows here once the survey has a surface."


def _qimage(rgba: np.ndarray) -> QtGui.QImage:
    h, w = rgba.shape[:2]
    return QtGui.QImage(rgba.data, w, h, 4 * w, QtGui.QImage.Format_RGBA8888).copy()


class ZoomPreview(QtWidgets.QGraphicsView):
    """The contour map preview: the wheel zooms where the mouse is, dragging pans, a double-click shows
    it all again. In the map view the scene is in survey coordinates (y up becomes y down), so a sharper
    drawing of the part on screen can be laid exactly over it."""
    viewChanged = QtCore.Signal()          # zoomed or panned by the user
    zoomChanged = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cmappreview")
        self.setScene(QtWidgets.QGraphicsScene(self))
        self.setRenderHints(QtGui.QPainter.SmoothPixmapTransform | QtGui.QPainter.Antialiasing)
        self.setDragMode(QtWidgets.QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QtWidgets.QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QtWidgets.QGraphicsView.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setMinimumSize(240, 200)
        self.base = None
        self.tile = None
        self.message = EMPTY_TEXT
        self._fitted = True
        self._rect = QtCore.QRectF()

    # pictures -----------------------------------------------------------------
    def _place(self, item, img: QtGui.QImage, rect: QtCore.QRectF):
        item.setPixmap(QtGui.QPixmap.fromImage(img))
        item.setTransformationMode(QtCore.Qt.SmoothTransformation)
        item.setTransform(QtGui.QTransform.fromScale(rect.width() / max(img.width(), 1),
                                                     rect.height() / max(img.height(), 1)))
        item.setPos(rect.topLeft())

    def set_picture(self, img: QtGui.QImage, rect: QtCore.QRectF, keep_view: bool = False):
        """Show ``img`` over ``rect`` (scene units). keep_view: stay zoomed where it is (the same
        map redrawn with other settings) instead of showing it all."""
        sc = self.scene()
        self.clear_tile()
        if self.base is None:
            self.base = sc.addPixmap(QtGui.QPixmap())
            self.base.setZValue(0)
        self._place(self.base, img, rect)
        pad = max(rect.width(), rect.height()) * 0.5
        sc.setSceneRect(rect.adjusted(-pad, -pad, pad, pad))
        same = keep_view and not self._fitted and self._rect == rect
        self._rect = QtCore.QRectF(rect)
        self.message = ""
        if not same:
            self.fit()
        self.viewport().update()

    def set_tile(self, img: QtGui.QImage, rect: QtCore.QRectF):
        """A sharper drawing of part of the map, laid over it."""
        if self.base is None:
            return
        if self.tile is None:
            self.tile = self.scene().addPixmap(QtGui.QPixmap())
            self.tile.setZValue(1)
        self._place(self.tile, img, rect)
        self.tile.show()

    def clear_tile(self):
        if self.tile is not None:
            self.tile.hide()

    def clear(self, message: str = EMPTY_TEXT):
        sc = self.scene()
        sc.clear()
        self.base = self.tile = None
        self._rect = QtCore.QRectF()
        self.message = message
        self._fitted = True
        self.viewport().update()

    def has_picture(self) -> bool:
        return self.base is not None

    # zoom ---------------------------------------------------------------------
    def _fit_scale(self) -> float:
        if self._rect.isEmpty():
            return 1.0
        vr = self.viewport().rect().adjusted(8, 8, -8, -8)
        return max(1e-9, min(vr.width() / self._rect.width(), vr.height() / self._rect.height()))

    def zoom(self) -> float:
        """How far it is zoomed in: 1 = the whole map fits."""
        return self.transform().m11() / self._fit_scale()

    def fit(self):
        if self._rect.isEmpty():
            return
        s = self._fit_scale()
        self.setTransform(QtGui.QTransform.fromScale(s, s))
        self.centerOn(self._rect.center())
        self._fitted = True
        self.zoomChanged.emit(1.0)

    def zoom_by(self, factor: float, anchor: QtCore.QPoint | None = None):
        if self._rect.isEmpty():
            return
        z = self.zoom()
        nz = min(MAX_ZOOM, max(1.0, z * factor))
        if abs(nz - z) < 1e-6:
            return
        if nz <= 1.0 + 1e-6:
            self.fit()
            self.viewChanged.emit()
            return
        if anchor is None:
            anchor = self.viewport().rect().center()
        before = self.mapToScene(anchor)
        old = self.transformationAnchor()
        self.setTransformationAnchor(QtWidgets.QGraphicsView.NoAnchor)
        self.scale(nz / z, nz / z)
        after = self.mapToScene(anchor)
        d = after - before
        self.translate(d.x(), d.y())
        self.setTransformationAnchor(old)
        self._fitted = False
        self.zoomChanged.emit(nz)
        self.viewChanged.emit()

    def visible_rect(self) -> QtCore.QRectF:
        return self.mapToScene(self.viewport().rect()).boundingRect()

    # events -------------------------------------------------------------------
    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        if steps:
            self.zoom_by(1.25 ** steps, e.position().toPoint())
        e.accept()

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if not self._fitted:
            self.viewChanged.emit()

    def mouseDoubleClickEvent(self, e):
        self.fit()
        self.viewChanged.emit()

    def keyPressEvent(self, e):
        k = e.key()
        if k in (QtCore.Qt.Key_Plus, QtCore.Qt.Key_Equal):
            self.zoom_by(1.5)
        elif k == QtCore.Qt.Key_Minus:
            self.zoom_by(1 / 1.5)
        elif k in (QtCore.Qt.Key_0, QtCore.Qt.Key_Home):
            self.fit()
            self.viewChanged.emit()
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fitted:
            self.fit()

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, QtGui.QColor(T["surface"]))

    def drawForeground(self, painter, rect):
        if not self.message:
            return
        painter.save()
        painter.resetTransform()
        painter.setPen(QtGui.QColor(T["ink2"]))
        painter.drawText(self.viewport().rect().adjusted(20, 20, -20, -20),
                         QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self.message)
        painter.restore()


def _picked(combo, key):
    i = combo.findData(key)
    if i >= 0:
        combo.setCurrentIndex(i)


def _toggle(text: str, tip: str) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setCheckable(True)
    b.setToolTip(tip)
    b.setCursor(QtCore.Qt.PointingHandCursor)
    return b


class QAPage(QtWidgets.QWidget):
    """The Contours page (kept under its old class name)."""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._jobs = []
        self._worker = None          # the preview being drawn
        self._detail = None          # the sharper part of the map view being drawn
        self._gen = 0                # bumps on every change, so an older drawing is thrown away
        self._stale = True
        self._info = None            # what the last preview drew (the step Auto picked, its bounds)
        self._loading = False
        st = settings()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.addWidget(h1("Contours"))
        lay.addWidget(hint("A contour map of the site for the customer: change the contour lines on the right and "
                           "the preview follows. Scroll to zoom, drag to move around, double-click to see it all. "
                           "Saved maps are kept with the survey's reports (and show on Check & export)."))
        self.info = muted("")
        lay.addWidget(self.info)
        row = QtWidgets.QHBoxLayout()
        lay.addLayout(row, 1)

        # preview ----------------------------------------------------------------
        pv = QtWidgets.QFrame()
        pv.setObjectName("cmapframe")
        pv.setStyleSheet(f"QFrame#cmapframe {{ background:{T['surface']}; border:1px solid {T['border']}; "
                         f"border-radius:14px; }}")
        pvl = QtWidgets.QVBoxLayout(pv)
        pvl.setContentsMargins(8, 8, 8, 8)
        pvl.setSpacing(6)
        bar = QtWidgets.QHBoxLayout()
        self.view_seg = Segmented(VIEWS)
        self.view_seg.set_current(str(st.value("cmap_view", "map")) if str(st.value("cmap_view", "map")) in
                                  ("page", "map") else "map")
        self.view_seg.changed.connect(self._view_changed)
        bar.addWidget(self.view_seg)
        self.busy = muted("")
        bar.addWidget(self.busy, 1)
        self.btn_out = QtWidgets.QToolButton()
        self.btn_out.setText("−")
        self.btn_out.setToolTip("Zoom out (−)")
        self.btn_fit = QtWidgets.QToolButton()
        self.btn_fit.setText("Fit")
        self.btn_fit.setToolTip("Show it all (double-click the preview)")
        self.btn_in = QtWidgets.QToolButton()
        self.btn_in.setText("+")
        self.btn_in.setToolTip("Zoom in (+, or scroll on the preview)")
        self.zoom_label = muted("100%")
        self.zoom_label.setMinimumWidth(44)
        self.zoom_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        for w in (self.btn_out, self.btn_fit, self.btn_in):
            w.setCursor(QtCore.Qt.PointingHandCursor)
            bar.addWidget(w)
        bar.addWidget(self.zoom_label)
        pvl.addLayout(bar)
        self.preview = ZoomPreview()
        pvl.addWidget(self.preview, 1)
        self.btn_out.clicked.connect(lambda: self.preview.zoom_by(1 / 1.5))
        self.btn_in.clicked.connect(lambda: self.preview.zoom_by(1.5))
        self.btn_fit.clicked.connect(lambda: (self.preview.fit(), self.preview.viewChanged.emit()))
        self.preview.zoomChanged.connect(lambda z: self.zoom_label.setText(f"{z * 100:.0f}%"))
        self.preview.viewChanged.connect(self._view_moved)
        row.addWidget(pv, 3)

        side = QtWidgets.QWidget()
        right = QtWidgets.QVBoxLayout(side)
        right.setContentsMargins(0, 0, 0, 0)
        sc = QtWidgets.QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QtWidgets.QFrame.NoFrame)
        sc.setWidget(side)
        sc.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        sc.setMinimumWidth(320)
        sc.setMaximumWidth(470)
        row.addWidget(sc, 2)

        # contour lines: drive the preview, the PDF map and the CAD / GIS lines --------------
        g2 = QtWidgets.QGroupBox("Contour lines")
        g2l = fit_form(QtWidgets.QFormLayout(g2))
        g2l.addRow(muted("Lines at a regular step, with a bolder, labelled <b>index line</b> every few. "
                         "The preview changes as you change these."))
        irow = QtWidgets.QHBoxLayout()
        self.interval = ValueCombo(CONTOUR_STEPS, "{:g}", float(st.value("cmap_interval", 1.0)), exact=True)
        self.auto = _toggle("Auto", "Pick a step that suits how much height the site has (about 25 lines top to "
                                    "bottom)")
        self.auto.setChecked(str(st.value("cmap_auto", "true")).lower() == "true")
        irow.addWidget(self.interval, 1)
        irow.addWidget(self.auto)
        g2l.addRow("Contour every", irow)
        self.major = ValueCombo((2, 3, 4, 5, 10), "{:g} lines", int(st.value("cmap_major", 5)), exact=True)
        self.major.setToolTip("Every this many lines is a bold index line with its elevation written on it "
                              "(with Auto: 5)")
        g2l.addRow("Index line every", self.major)
        self.surface = QtWidgets.QComboBox()
        self.surface.setToolTip("Ground (DTM) leaves out trees, buildings and machines, so they don't clutter "
                                "the map with little rings. Surface (DSM) is everything the drone saw.")
        g2l.addRow("Draw from", self.surface)
        self.backdrop = QtWidgets.QComboBox()
        self.backdrop.setToolTip("What the lines are drawn on")
        g2l.addRow("Background", self.backdrop)
        self.label_all = _toggle("Elevation on every line", "Write the elevation on every line, not only the "
                                                            "index lines")
        self.label_all.setChecked(str(st.value("cmap_label_all", "false")).lower() == "true")
        g2l.addRow("", self.label_all)
        self.picked = muted("")
        g2l.addRow(self.picked)
        cb = QtWidgets.QHBoxLayout()
        b1 = QtWidgets.QPushButton("Export DXF")
        b1.setToolTip("These contour lines for CAD, saved in the survey's Report folder")
        b1.clicked.connect(lambda: self.export_contours("dxf"))
        b2 = QtWidgets.QPushButton("Export GeoJSON")
        b2.setToolTip("These contour lines for GIS, saved in the survey's Report folder")
        b2.clicked.connect(lambda: self.export_contours("geojson"))
        cb.addWidget(b1)
        cb.addWidget(b2)
        g2l.addRow(cb)
        right.addWidget(g2)

        g0 = QtWidgets.QGroupBox("Contour map")
        g0l = fit_form(QtWidgets.QFormLayout(g0))
        g0l.addRow(muted("The contour lines above on a page with a title, legend and scale, ready to send."))
        from ..core.contourmap import PAPER
        self.paper = QtWidgets.QComboBox()
        for k, (label, _sz) in PAPER.items():
            self.paper.addItem(label.split(" (")[0], k)
            self.paper.setItemData(self.paper.count() - 1, label, QtCore.Qt.ToolTipRole)
        _picked(self.paper, st.value("cmap_paper", "letter"))
        g0l.addRow("Page", self.paper)
        b3 = QtWidgets.QPushButton("🗺 Save contour map (PDF)")
        b3.setObjectName("primary")
        b3.setToolTip("Saved in the survey's Report folder, ready to send")
        b3.clicked.connect(self.contour_map)
        self.btn_cmap = b3
        g0l.addRow(b3)
        right.addWidget(g0)

        for w in (self.interval, self.major):
            w.valueChanged.connect(self._changed)
        for w in (self.surface, self.backdrop, self.paper):
            w.currentIndexChanged.connect(self._changed)
        self.auto.toggled.connect(self._changed)
        self.label_all.toggled.connect(self._changed)

        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(PREVIEW_DELAY_MS)
        self._timer.timeout.connect(self.preview_map)
        self._detail_timer = QtCore.QTimer(self)
        self._detail_timer.setSingleShot(True)
        self._detail_timer.setInterval(DETAIL_DELAY_MS)
        self._detail_timer.timeout.connect(self._draw_detail)

        g = QtWidgets.QGroupBox("Checkpoint accuracy (vertical)")
        gl = QtWidgets.QVBoxLayout(g)
        gl.addWidget(muted("Surveyed checkpoints (GNSS rover shots on hard, flat ground) in the survey's coordinate "
                           "system, compared with the surface."))
        h = QtWidgets.QHBoxLayout()
        self.fmt = QtWidgets.QComboBox()
        for k, v in accuracy.FORMATS.items():
            self.fmt.addItem(f"{k} ({v})", k)
        b = QtWidgets.QPushButton("Import…")
        b.clicked.connect(self.import_points)
        # long format names shrink with the panel instead of pushing it off the screen
        self.fmt.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.fmt.setMinimumContentsLength(8)
        h.addWidget(self.fmt, 1)
        h.addWidget(b)
        gl.addLayout(h)
        self.cp_stats = QtWidgets.QLabel("")
        self.cp_stats.setWordWrap(True)
        gl.addWidget(self.cp_stats)
        self.cp_table = QtWidgets.QTableWidget(0, 6)
        self.cp_table.setHorizontalHeaderLabels(["Point", "Easting", "Northing", "Surveyed Z", "Surface Z", "ΔZ"])
        self.cp_table.verticalHeader().setVisible(False)
        self.cp_table.setMinimumHeight(140)
        gl.addWidget(self.cp_table, 1)
        right.addWidget(g)

        g3 = QtWidgets.QGroupBox("Stockpile boundaries")
        g3l = QtWidgets.QVBoxLayout(g3)
        for label, kind in (("DXF (3D toe lines + labels) for CAD…", "dxf"), ("GeoJSON (survey CRS)…", "geojson"),
                            ("KML for Google Earth…", "kml")):
            bb = QtWidgets.QPushButton(label)
            bb.clicked.connect(lambda _=False, k=kind: self.export_piles(k))
            g3l.addWidget(bb)
        right.addWidget(g3)
        right.addStretch(1)
        state.projectLoaded.connect(self.refresh)
        state.projectLoaded.connect(self._clear_preview)
        state.surfacesChanged.connect(self.refresh)
        state.surfacesChanged.connect(self._surfaces_changed)
        state.unitsChanged.connect(self.refresh)
        state.unitsChanged.connect(self._changed)
        self.refresh()

    @property
    def p(self):
        return self.state.project

    def _has_surface(self) -> bool:
        p = self.p
        return bool(p.dsm_path and os.path.exists(p.dsm_path))

    # ------------------------------------------------------------- settings
    def options(self) -> dict:
        """The contour map's settings as on the cards (remembered between uses)."""
        st = settings()
        st.setValue("cmap_auto", "true" if self.auto.isChecked() else "false")
        st.setValue("cmap_interval", self.interval.value())
        st.setValue("cmap_major", int(self.major.value()))
        if self.surface.currentData():
            st.setValue("cmap_surface", self.surface.currentData())
        if self.backdrop.currentData():
            st.setValue("cmap_backdrop", self.backdrop.currentData())
        st.setValue("cmap_label_all", "true" if self.label_all.isChecked() else "false")
        st.setValue("cmap_paper", self.paper.currentData())
        return dict(interval=None if self.auto.isChecked() else self.interval.value(),
                    major_every=int(self.major.value()), surface=self.surface.currentData() or "auto",
                    backdrop=self.backdrop.currentData() or "tint", label_all=self.label_all.isChecked(),
                    paper=self.paper.currentData() or "letter")

    def _fill_choices(self):
        """Draw from / Background offer what this survey has (no DTM, no photo: not offered)."""
        from ..core.contourmap import BACKDROPS, SURFACES
        p = self.p
        st = settings()
        self._loading = True
        try:
            has_dtm = bool(p.dtm_path and os.path.exists(p.dtm_path))
            has_photo = bool(p.ortho_path and os.path.exists(p.ortho_path))
            for combo, items, key, default in (
                    (self.surface, [(k, v) for k, v in SURFACES.items() if k != "dtm" or has_dtm], "cmap_surface",
                     "auto"),
                    (self.backdrop, [(k, v) for k, v in BACKDROPS.items() if k != "photo" or has_photo],
                     "cmap_backdrop", "tint")):
                want = combo.currentData() or st.value(key, default)
                combo.blockSignals(True)
                combo.clear()
                for k, v in items:
                    combo.addItem(v, k)
                combo.setCurrentIndex(max(0, combo.findData(want)))
                combo.blockSignals(False)
        finally:
            self._loading = False

    def _sync_auto(self):
        self.interval.setEnabled(not self.auto.isChecked())

    def _changed(self, *_):
        """A setting changed: draw the preview again shortly (one drawing for a quick run of changes)."""
        if self._loading:
            return
        self._sync_auto()
        self.options()
        self._gen += 1
        self._stale = True
        if self._has_surface() and self.isVisible():
            self.busy.setText("Updating…")
            self._timer.start()

    def _view_changed(self, key):
        settings().setValue("cmap_view", key)
        self._changed()

    def _surfaces_changed(self):
        self._fill_choices()
        self._changed()

    def view(self) -> str:
        return self.view_seg.current() or "map"

    # ------------------------------------------------------------- preview
    def _report_dir(self) -> str | None:
        """The survey's Report folder (the survey is filed first if it isn't yet)."""
        p = self.p
        if not p.path:
            win = self.window()
            if not (hasattr(win, "save_project") and win.save_project()) or not p.path:
                return None
        d = os.path.join(p.folder, "Report")
        os.makedirs(d, exist_ok=True)
        return d

    def _clear_preview(self):
        self._gen += 1
        self._info = None
        self._stale = True
        self._fill_choices()
        self.picked.setText("")
        self.busy.setText("")
        self.preview.clear()
        if self.isVisible():
            self._changed()

    def showEvent(self, e):
        super().showEvent(e)
        if self._stale and self._has_surface():
            self.busy.setText("Updating…")
            self._timer.start()

    def _figure_size(self) -> tuple[float, float]:
        vp = self.preview.viewport()
        return max(vp.width(), 240) / VIEW_PX_PER_IN, max(vp.height(), 200) / VIEW_PX_PER_IN

    def _render_job(self, opts, layout, size=None, bounds=None):
        p = self.p
        dpi = PAGE_DPI if layout == "page" else 2 * VIEW_PX_PER_IN

        def job(progress):
            from ..core.contourmap import render_contour_map
            fig, info = render_contour_map(p, None, progress=progress, dpi=dpi, layout=layout, size=size,
                                           bounds=bounds, **opts)
            fig.canvas.draw()
            progress(95, "")
            return np.asarray(fig.canvas.buffer_rgba()).copy(), info
        return job

    def preview_map(self):
        """Draw the preview with the cards' settings (in the background; a newer change wins)."""
        self._timer.stop()
        if not self._has_surface():
            self.preview.clear()
            self.busy.setText("")
            return
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
        if self._detail is not None and self._detail.isRunning():
            self._detail.cancel()
        gen = self._gen
        layout = self.view()
        opts = self.options()
        if layout == "map":
            opts.pop("paper", None)
        w = Worker(self._render_job(opts, layout, size=self._figure_size() if layout == "map" else None), self)
        self._worker = w
        self.busy.setText("Updating…")
        keep = self._info is not None and self._info.get("layout") == layout

        def done(res):
            if gen != self._gen or w is not self._worker:
                return
            rgba, info = res
            img = _qimage(rgba)
            if layout == "map":
                x0, y0, x1, y1 = info["bounds"]
                rect = QtCore.QRectF(x0, -y1, x1 - x0, y1 - y0)
            else:
                rect = QtCore.QRectF(0, 0, img.width(), img.height())
            self._info = info
            self._stale = False
            self.preview.set_picture(img, rect, keep_view=keep)
            self.busy.setText("")
            self._show_picked(info)
            if layout == "map" and self.preview.zoom() > 1.3:
                self._detail_timer.start()

        def failed(msg):
            if gen != self._gen or w is not self._worker or msg == "Cancelled":
                return
            self.busy.setText("")
            self.preview.clear(f"The contour map could not be drawn: {msg}")

        w.done.connect(done)
        w.failed.connect(failed)
        w.start()

    def _show_picked(self, info):
        u = self.p.unit_system.length
        n = info.get("lines", 0)
        if self.auto.isChecked():
            self._loading = True
            self.interval.setValue(info["interval"])
            self._loading = False
            self.picked.setText(f"Auto picked a line every <b>{info['interval']:g} {u}</b> · {n:,} lines drawn")
        else:
            self.picked.setText(f"{n:,} lines drawn")

    def _view_moved(self):
        """Zoomed or panned: in the map view, draw what is on screen again in finer detail."""
        if self.view() != "map" or self._info is None:
            return
        self.preview.clear_tile()
        if self.preview.zoom() > 1.3:
            self._detail_timer.start()

    def _draw_detail(self):
        if self.view() != "map" or self._info is None or not self.preview.has_picture():
            return
        if self._worker is not None and self._worker.isRunning():
            return                      # the whole map is being drawn again: it asks for this after
        if self._detail is not None and self._detail.isRunning():
            self._detail.cancel()
        r = self.preview.visible_rect()
        bounds = (r.left(), -r.bottom(), r.right(), -r.top())
        opts = self.options()
        opts.pop("paper", None)
        if opts["interval"] is None:          # keep the step Auto picked for the whole map
            opts["interval"], opts["major_every"] = self._info["interval"], self._info["major_every"]
        gen = self._gen
        w = Worker(self._render_job(opts, "map", size=self._figure_size(), bounds=bounds), self)
        self._detail = w
        self.busy.setText("Sharpening…")

        def done(res):
            if gen != self._gen or w is not self._detail:
                return
            rgba, info = res
            x0, y0, x1, y1 = info["bounds"]
            self.preview.set_tile(_qimage(rgba), QtCore.QRectF(x0, -y1, x1 - x0, y1 - y0))
            self.busy.setText("")

        def failed(_msg):
            if w is self._detail:
                self.busy.setText("")

        w.done.connect(done)
        w.failed.connect(failed)
        w.start()

    def refresh(self):
        p = self.p
        u = p.unit_system
        self._loading = True
        self.interval.set_values(CONTOUR_STEPS, f"{{:g}} {u.length}")
        if self.interval.value() < 0.06:
            self.interval.setValue(1.0 if u.key == "us" else 0.5)
        self._loading = False
        self._fill_choices()
        self._sync_auto()
        dsm = p.dsm()
        if dsm is not None:
            st = dsm.stats()
            self.info.setText(f"Surface: {os.path.basename(p.dsm_path)} · {dsm.width:,} × {dsm.height:,} cells at "
                              f"{u.fmt_length(dsm.res * dsm.unit_m, 3)} · {crs_label(dsm.crs)} · elevation "
                              f"{u.length_from_m(st['min'] * dsm.unit_m):,.1f} – "
                              f"{u.length_from_m(st['max'] * dsm.unit_m):,.1f} {u.length}")
        else:
            self.info.setText("No surface loaded.")
        if p.checkpoints_path and os.path.exists(p.checkpoints_path):
            i = self.fmt.findData(p.checkpoints_format)
            self.fmt.setCurrentIndex(max(i, 0))
            self._evaluate(p.checkpoints_path)
        else:
            self.cp_table.setRowCount(0)
            self.cp_stats.setText("")

    def import_points(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Checkpoints", "", "Point files (*.csv *.txt);;All (*)")
        if not f:
            return
        self.p.checkpoints_path = f
        self.p.checkpoints_format = self.fmt.currentData()
        self.state.mark_dirty()
        self._evaluate(f)

    def _evaluate(self, path):
        dsm = self.p.dsm()
        if dsm is None:
            self.cp_stats.setText("Load a surface first.")
            return
        pts = accuracy.read_points(path, self.fmt.currentData())
        st = accuracy.evaluate(pts, dsm)
        u = self.p.unit_system
        um = dsm.unit_m
        self.cp_table.setRowCount(len(pts))
        for r, q in enumerate(pts):
            self.cp_table.setItem(r, 0, titem(q.name))
            self.cp_table.setItem(r, 1, nitem(q.x, "{:,.3f}"))
            self.cp_table.setItem(r, 2, nitem(q.y, "{:,.3f}"))
            self.cp_table.setItem(r, 3, nitem(u.length_from_m(q.z * um), "{:,.3f}"))
            self.cp_table.setItem(r, 4, nitem(u.length_from_m(q.dsm_z * um), "{:,.3f}"))
            self.cp_table.setItem(r, 5, nitem(u.length_from_m(q.dz * um), "{:+.3f}"))
        if st.get("n"):
            small = (lambda m: f"{m * 100:.1f} cm") if u.key == "metric" else (lambda m: f"{m / 0.0254:.2f} in")
            self.cp_stats.setText(
                f"<b>{st['n']} points</b> · RMSE <b>{small(st['rmse_m'])}</b> · mean {small(st['mean_m'])} · "
                f"std {small(st['std_m'])} · max |Δ| {small(st['max_abs_m'])}"
                + (f" · {st['outside']} outside the surface" if st.get("outside") else ""))
        else:
            self.cp_stats.setText("No checkpoints fall on the surface - check the file format and coordinate system.")

    def _export_step(self, s) -> tuple[float, int]:
        """(interval in display units, index every) for the CAD / GIS lines: the card's, or Auto's pick."""
        o = self.options()
        if o["interval"] is not None:
            return o["interval"], o["major_every"]
        if self._info is not None:
            return self._info["interval"], self._info["major_every"]
        from ..core.contourmap import auto_interval
        st = s.stats()
        u = self.p.unit_system
        return auto_interval(u.length_from_m((st["max"] - st["min"]) * s.unit_m))

    def export_contours(self, kind):
        p = self.p
        if p.dsm() is None:
            return
        ext = "dxf" if kind == "dxf" else "geojson"
        d = self._report_dir()
        if d is None:
            return
        from ..core.reports import base_filename
        f = os.path.join(d, f"{base_filename(p)}_contours.{ext}")
        u = p.unit_system
        want = self.surface.currentData() or "auto"
        has_dtm = bool(p.dtm_path and os.path.exists(p.dtm_path))
        path = p.dtm_path if (want == "dtm" or (want == "auto" and has_dtm)) and has_dtm else p.dsm_path
        from ..core.surface import Surface
        probe = Surface(path)
        try:
            step, major = self._export_step(probe)
            interval = u.length_to_m(step) / probe.unit_m
        finally:
            probe.close()

        def job(progress):
            s = Surface(path)
            try:
                progress(20, "Tracing contours")
                cs = exports.make_contours(s, interval, major_every=major)
                progress(80, "Writing")
                if kind == "dxf":
                    return exports.contours_to_dxf(cs, f)
                return exports.contours_to_geojson(cs, f, crs_label(s.crs))
            finally:
                s.close()

        self._jobs.append(run_task(self, job, lambda out: open_path(os.path.dirname(out)), "Contours"))

    def contour_map(self):
        p = self.p
        if not self._has_surface():
            QtWidgets.QMessageBox.information(self, "Contour map", "Process the flight or import a DSM first.")
            return
        d = self._report_dir()
        if d is None:
            return
        opts = self.options()
        from ..core.reports import base_filename
        f = os.path.join(d, f"{base_filename(p)}_contours.pdf")

        def job(progress):
            from ..core.contourmap import render_contour_map
            render_contour_map(p, f, progress=progress, **opts)
            return f

        def done(out):
            if p.report.work not in ("contours",) and not p.report.work:
                p.report.work = "contours"
                self.state.mark_dirty()
            from ..core import activity
            from .common import record
            record(self, activity.REPORT, "Contour map")
            self.state.status.emit(f"Contour map saved with the survey: {os.path.basename(out)}")
            pages = getattr(self.window(), "pages", {}) or {}
            if "projects" in pages and p.path:
                pages["projects"].note_saved(p.path)
            open_path(out)

        self._jobs.append(run_task(self, job, done, "Contour map"))

    def export_piles(self, kind):
        p = self.p
        if not p.stockpiles:
            QtWidgets.QMessageBox.information(self, "Export", "No stockpiles to export.")
            return
        ext = {"dxf": "dxf", "geojson": "geojson", "kml": "kml"}[kind]
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save boundaries", f"stockpiles.{ext}", f"*.{ext}")
        if not f:
            return
        dsm = p.dsm()
        u = p.unit_system
        try:
            if kind == "dxf":
                exports.piles_to_dxf(p.stockpiles, f, dsm, u)
            elif kind == "geojson":
                exports.piles_to_geojson(p.stockpiles, f, dsm.crs if dsm else None, u)
            else:
                if dsm is None:
                    raise RuntimeError("A surface with a coordinate system is needed for KML")
                exports.piles_to_kml(p.stockpiles, f, dsm.crs, u, p.pile_color)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Export", str(exc))
            return
        open_path(os.path.dirname(f))
