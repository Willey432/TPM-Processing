"""Cut / fill page: compare the survey with a design grade or an earlier survey."""
from __future__ import annotations

import os

import numpy as np
from PySide6 import QtCore, QtWidgets

from ..core.cutfill import MODES, compute_cutfill
from .common import T, ValueCombo, fit_form, h1, hint, muted, nitem, open_path, run_task, scroll_column, titem
from .mapview import MapCanvas, MapPanel, rgba_from_cmap


class CutFillPage(QtWidgets.QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.result = None
        self._jobs = []
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        split = QtWidgets.QSplitter()
        lay.addWidget(split)
        self.map = MapPanel(state)
        self.act_boundary = self.map.toolbar.addAction("✏ Draw boundary")
        self.act_boundary.setCheckable(True)
        self.act_boundary.setToolTip("Outline the area to compare (double-click or Enter to finish)")
        self.act_boundary.toggled.connect(self._draw_toggled)
        clr = self.map.toolbar.addAction("Clear boundary")
        clr.triggered.connect(self._clear_boundary)
        self.map.add_layer_selector()
        self.map.canvas.polygonFinished.connect(self._boundary_done)
        self.map.canvas.mouseMovedData.connect(self._cursor)
        split.addWidget(self.map)

        side, sl = scroll_column(300, 0, (12, 10, 12, 10))
        sl.addWidget(h1("Cut / fill"))
        sl.addWidget(hint("Next: choose what to compare with, then press Compute cut / fill."))
        sl.addWidget(muted("Compare today's surface with a design grade (LandXML TIN or a flat elevation) or with "
                           "an earlier survey. Red = cut, blue = fill."))
        g = QtWidgets.QGroupBox("Reference surface")
        gl = fit_form(QtWidgets.QFormLayout(g))
        self.ref_type = QtWidgets.QComboBox()
        self.ref_type.addItem("Earlier survey / surface (GeoTIFF)", "surface")
        self.ref_type.addItem("Design surface (LandXML TIN)", "landxml")
        self.ref_type.addItem("Flat design elevation", "elevation")
        self.ref_type.currentIndexChanged.connect(self._ref_type_changed)
        gl.addRow("Type", self.ref_type)
        self.ref_path = QtWidgets.QLineEdit()
        b = QtWidgets.QToolButton()
        b.setText("…")
        b.clicked.connect(self._pick_ref)
        h = QtWidgets.QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.ref_path)
        h.addWidget(b)
        self.row_path = QtWidgets.QWidget()
        self.row_path.setLayout(h)
        gl.addRow("File", self.row_path)
        self.epsg = QtWidgets.QSpinBox()
        self.epsg.setRange(0, 999999)
        self.epsg.setSpecialValueText("Same as survey")
        self.epsg.setToolTip("Coordinate system of the LandXML file, if different from the survey "
                             "(e.g. 2264 = NC State Plane ft). Points are re-projected.")
        gl.addRow("Design EPSG", self.epsg)
        self.elev = QtWidgets.QDoubleSpinBox()
        self.elev.setRange(-1e6, 1e6)
        self.elev.setDecimals(3)
        gl.addRow("Design elevation", self.elev)
        self.mode = QtWidgets.QComboBox()
        for k, v in MODES.items():
            self.mode.addItem(v, k)
        gl.addRow("Comparison", self.mode)
        sl.addWidget(g)

        g2 = QtWidgets.QGroupBox("Area && grid")
        g2l = fit_form(QtWidgets.QFormLayout(g2))
        self.boundary_lbl = muted("Whole overlapping area")
        g2l.addRow("Boundary", self.boundary_lbl)
        self.regions = QtWidgets.QCheckBox("Report each stockpile as a region")
        g2l.addRow(self.regions)
        self.cell = ValueCombo(())                  # (stored in metres: shown as the nearest step)
        g2l.addRow("Grid cell", self.cell)
        self.tol = ValueCombo(())
        self.tol.setToolTip("Differences smaller than this are treated as on-grade (shown gray)")
        g2l.addRow("On-grade tolerance ±", self.tol)
        sl.addWidget(g2)
        bh = QtWidgets.QHBoxLayout()
        self.btn_run = QtWidgets.QPushButton("Compute cut / fill")
        self.btn_run.setObjectName("primary")
        self.btn_run.clicked.connect(self.run)
        self.btn_export = QtWidgets.QPushButton("Export report…")
        self.btn_export.clicked.connect(self.export)
        self.btn_export.setEnabled(False)
        bh.addWidget(self.btn_run)
        bh.addWidget(self.btn_export)
        sl.addLayout(bh)
        self.summary = QtWidgets.QLabel("")
        self.summary.setTextFormat(QtCore.Qt.RichText)
        self.summary.setWordWrap(True)
        sl.addWidget(self.summary)
        self.reg_table = QtWidgets.QTableWidget(0, 4)
        self.reg_table.verticalHeader().setVisible(False)
        self.reg_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        self.reg_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.reg_table.setMinimumHeight(180)
        sl.addWidget(self.reg_table, 1)
        split.addWidget(side)
        split.setSizes([900, 430])
        state.projectLoaded.connect(self.reload)
        state.surfacesChanged.connect(self.reload)
        state.unitsChanged.connect(self._units)

    @property
    def p(self):
        return self.state.project

    def _cursor(self, x, y):
        """Live readout where the mouse is: the surface's elevation, and once compared, the reference's
        elevation and the cut or fill there."""
        u = self.p.unit_system
        dsm = self.p.dsm()
        z = np.nan
        if dsm is not None:
            z = float(dsm.overview(2048).sample([x], [y])[0])
        um = dsm.unit_m if dsm is not None else 1.0
        lines, status = [], [f"E {x:,.2f}   N {y:,.2f}"]
        if np.isfinite(z):
            lines.append(f"Elevation <b>{u.length_from_m(z * um):,.2f} {u.length}</b>")
            status.append(f"Elev {u.length_from_m(z * um):,.2f} {u.length}")
        r = self.result
        v = float(r.grid.sample([x], [y])[0]) if r is not None and r.grid is not None else np.nan
        if np.isfinite(v):
            design = r.mode == "design"
            kind = ("fill" if v > 0 else "cut") if abs(v) > 1e-9 else "on grade"
            if design and kind != "on grade":
                kind += " to grade"
            elif not design:
                kind = {"fill": "gained", "cut": "removed"}.get(kind, "no change")
            if np.isfinite(z):
                ref_z = z * um + (v if design else -v)          # metres
                lines.append(f"{'Grade' if design else 'Earlier'} {u.length_from_m(ref_z):,.2f} {u.length}")
            col = "#60A5FA" if v > 0 else ("#F87171" if v < 0 else "#e5e7eb")
            lines.append(f"<span style='color:{col}'><b>{kind[0].upper() + kind[1:]} "
                         f"{u.fmt_length(abs(v))}</b></span>")
            status.append(f"{kind} {u.fmt_length(abs(v))}")
        self.map.canvas.set_readout("<br>".join(lines))
        self.state.status.emit("   ".join(status))

    # ------------------------------------------------------------------ setup
    def reload(self):
        self.map.load_backdrops(force=True)
        cf = self.p.cutfill
        self.ref_type.setCurrentIndex(max(self.ref_type.findData(cf.reference_type), 0))
        self.ref_path.setText(cf.reference_path)
        self.epsg.setValue(cf.design_epsg or 0)
        self.mode.setCurrentIndex(max(self.mode.findData(cf.mode), 0))
        self.regions.setChecked(cf.use_piles_as_regions)
        self._units()
        self.result = None
        self.btn_export.setEnabled(False)
        self.summary.setText("")
        self.reg_table.setRowCount(0)
        self.map.canvas.clear_overlays()
        self._show_boundary()
        self._ref_type_changed()

    def _units(self):
        u = self.p.unit_system
        cf = self.p.cutfill
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm else 1.0
        ft = u.length == "ft"
        self.cell.set_values((0.25, 0.5, 1, 2, 3, 5, 10) if ft else (0.1, 0.25, 0.5, 1, 2, 3), f"{{:g}} {u.length}")
        self.tol.set_values((0, 0.05, 0.1, 0.2, 0.25, 0.5, 1) if ft else (0, 0.02, 0.05, 0.1, 0.15, 0.25, 0.5),
                            f"± {{:g}} {u.length}")
        self.elev.setSuffix(f" {u.length}")
        self.cell.setValue(u.length_from_m(cf.cell_m))
        self.tol.setValue(u.length_from_m(cf.tolerance_m))
        self.elev.setValue(u.length_from_m(cf.design_elevation * um))

    def _ref_type_changed(self):
        t = self.ref_type.currentData()
        self.row_path.setEnabled(t != "elevation")
        self.epsg.setEnabled(t == "landxml")
        self.elev.setEnabled(t == "elevation")
        if t in ("landxml", "elevation"):
            self.mode.setCurrentIndex(self.mode.findData("design"))
        else:
            self.mode.setCurrentIndex(self.mode.findData("change"))

    def _pick_ref(self):
        if self.ref_type.currentData() == "landxml":
            f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Design surface", "", "LandXML (*.xml);;All files (*)")
        else:
            f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Earlier survey DSM", "", "GeoTIFF (*.tif *.tiff)")
        if f:
            self.ref_path.setText(f)

    def _draw_toggled(self, on):
        self.map.canvas.set_mode(MapCanvas.MODE_DRAW if on else MapCanvas.MODE_NONE)
        if on:
            self.map.canvas.setFocus()

    def _boundary_done(self, pts):
        self.act_boundary.setChecked(False)
        self.p.cutfill.boundary = [tuple(map(float, q)) for q in pts]
        self.state.mark_dirty()
        self._show_boundary()

    def _clear_boundary(self):
        self.p.cutfill.boundary = []
        self.state.mark_dirty()
        self._show_boundary()

    def _show_boundary(self):
        c = self.map.canvas
        if getattr(self, "_bitem", None) is not None:
            c.vb.removeItem(self._bitem)
            self._bitem = None
        b = self.p.cutfill.boundary
        if b:
            from PySide6 import QtGui, QtWidgets as W
            from .mapview import _pen
            it = W.QGraphicsPolygonItem(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in b]))
            it.setPen(_pen("#191919", 2, QtCore.Qt.DashLine))
            it.setZValue(50)
            c.vb.addItem(it)
            self._bitem = it
            from shapely.geometry import Polygon
            dsm = self.p.dsm()
            um = dsm.unit_m if dsm else 1.0
            self.boundary_lbl.setText(f"Drawn polygon · {self.p.unit_system.fmt_area(Polygon(b).area * um * um)}")
        else:
            self.boundary_lbl.setText("Whole overlapping area")

    # ------------------------------------------------------------------ run
    def _save_settings(self):
        cf = self.p.cutfill
        u = self.p.unit_system
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm else 1.0
        cf.reference_type = self.ref_type.currentData()
        cf.reference_path = self.ref_path.text().strip()
        cf.design_epsg = self.epsg.value()
        cf.mode = self.mode.currentData()
        cf.cell_m = u.length_to_m(self.cell.value())
        cf.tolerance_m = u.length_to_m(self.tol.value())
        cf.design_elevation = u.length_to_m(self.elev.value()) / um
        cf.use_piles_as_regions = self.regions.isChecked()
        self.state.mark_dirty()

    def run(self):
        proj = self.p
        if proj.dsm() is None:
            QtWidgets.QMessageBox.information(self, "Cut / fill", "Load or process a surface (DSM) first.")
            return
        self._save_settings()
        cf = proj.cutfill
        if cf.reference_type != "elevation" and not os.path.exists(cf.reference_path):
            QtWidgets.QMessageBox.information(self, "Cut / fill", "Choose the reference file.")
            return
        if cf.reference_type == "elevation" and not cf.boundary:
            QtWidgets.QMessageBox.information(self, "Cut / fill", "Draw a boundary for a flat design elevation.")
            return
        regions = [(f"{q.id}. {q.name}", q.polygon) for q in proj.stockpiles] if cf.use_piles_as_regions else None

        def job(progress):
            from ..core.surface import Surface
            from ..core.landxml import read_landxml
            dsm = Surface(proj.dsm_path)
            ref_obj, label, close = None, "", None
            try:
                progress(10, "Loading reference")
                if cf.reference_type == "surface":
                    ref_obj = Surface(cf.reference_path, target_crs=dsm.crs)
                    close = ref_obj
                    label = os.path.basename(cf.reference_path)
                elif cf.reference_type == "landxml":
                    ref_obj = read_landxml(cf.reference_path, source_epsg=cf.design_epsg or None,
                                           target_crs=dsm.crs if cf.design_epsg else None, target_unit_m=dsm.unit_m)
                    label = f"{os.path.basename(cf.reference_path)} ({ref_obj.name})"
                else:
                    ref_obj = float(cf.design_elevation)
                    u = proj.unit_system
                    label = f"Flat grade at {u.length_from_m(cf.design_elevation * dsm.unit_m):,.2f} {u.length}"
                progress(35, "Comparing surfaces")
                return compute_cutfill(dsm, ref_obj, cf.mode, cf.boundary or None, cf.cell_m / dsm.unit_m,
                                       cf.tolerance_m, regions, label)
            finally:
                dsm.close()
                if close:
                    close.close()

        self._jobs.append(run_task(self, job, self._show, "Cut / fill"))

    def _show(self, res):
        self.result = res
        res._region_polys = [(q.name, q.polygon) for q in self.p.stockpiles] if res.regions else []
        u = self.p.unit_system
        c = self.map.canvas
        c.clear_overlays()
        vals = res.grid.data
        nz = np.abs(vals[np.isfinite(vals) & (vals != 0)])
        lim = float(np.percentile(nz, 98)) if nz.size else 1.0
        from ..core.mapping import CUTFILL_CMAP      # (matplotlib: only once a map is drawn, not at start-up)
        rgba = rgba_from_cmap(vals, CUTFILL_CMAP, -lim, lim, 0.85)
        c.add_overlay_image(rgba, res.grid.bounds, z=5)
        t = res.total
        rows = [("Cut", u.fmt_volume(t.cut_m3)), ("Fill", u.fmt_volume(t.fill_m3)),
                ("Net (fill - cut)", u.fmt_volume(t.net_m3)),
                ("Area", f"{u.fmt_area(t.area_m2)} ({u.fmt_acres(t.area_m2)})"),
                ("Max cut / fill depth", f"{u.fmt_length(res.max_cut_m)} / {u.fmt_length(res.max_fill_m)}"),
                ("Color scale", f"saturates at ± {u.fmt_length(lim)} (98th percentile)"),
                ("Coverage", f"{res.coverage_pct:.1f}%")]
        html = "<table cellspacing=3>" + "".join(
            f"<tr><td style='color:{T['ink2']};padding-right:10px'>{k}</td><td><b>{v}</b></td></tr>" for k, v in rows) + "</table>"
        if res.warnings:
            html += "<p>" + "<br>".join("⚠ " + w for w in res.warnings) + "</p>"
        self.summary.setText(html)
        self.reg_table.setRowCount(len(res.regions))
        self.reg_table.setHorizontalHeaderLabels(["Region", f"Cut ({u.volume})", f"Fill ({u.volume})",
                                                  f"Net ({u.volume})"])
        for r, reg in enumerate(res.regions):
            self.reg_table.setItem(r, 0, titem(reg.name))
            self.reg_table.setItem(r, 1, nitem(u.volume_from_m3(reg.cut_m3)))
            self.reg_table.setItem(r, 2, nitem(u.volume_from_m3(reg.fill_m3)))
            self.reg_table.setItem(r, 3, nitem(u.volume_from_m3(reg.net_m3)))
        self.btn_export.setEnabled(True)

    def export(self):
        if self.result is None:
            return
        p = self.p
        if not p.path:                         # file the survey first (Customer/Site/Section/date)
            win = self.window()
            if not (hasattr(win, "save_project") and win.save_project()) or not p.path:
                return
        d = os.path.join(p.folder, "Report")   # kept with the survey, where Check & export lists it
        os.makedirs(d, exist_ok=True)
        if not p.report.work:
            p.report.work = "cutfill"
            self.state.mark_dirty()
        from ..core.reports import export_cutfill_report
        res = self.result

        def done(files):
            from ..core import activity
            from .common import record
            record(self, activity.REPORT, "Cut / fill report")
            self.state.status.emit("Cut / fill report saved with the survey: "
                                   + ", ".join(os.path.basename(f) for f in files))
            pages = getattr(self.window(), "pages", {}) or {}
            if "projects" in pages and p.path:
                pages["projects"].note_saved(p.path)
            open_path(d)

        self._jobs.append(run_task(self, lambda prog: export_cutfill_report(self.p, res, d), done,
                                   "Writing cut / fill report"))
