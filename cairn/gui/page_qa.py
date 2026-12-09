"""QA & export page: checkpoint accuracy, contours, CAD/GIS exports."""
from __future__ import annotations

import os

from PySide6 import QtWidgets

from ..core import accuracy, exports
from ..core.surface import crs_label
from .common import ValueCombo, h1, hint, muted, nitem, open_path, run_task, settings, titem

CONTOUR_STEPS = (0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50)


class ContourMapDialog(QtWidgets.QDialog):
    """Settings for a contour map (remembered between uses)."""

    def __init__(self, project, parent=None):
        from ..core.contourmap import BACKDROPS, PAPER, SURFACES
        super().__init__(parent)
        self.setWindowTitle("Contour map")
        u = project.unit_system
        st = settings()
        f = QtWidgets.QFormLayout(self)
        f.addRow(muted("Contour lines at a regular step, with a bolder <b>index line</b> every few steps. The "
                       "index lines carry their elevation, so benches, faces and floors stand out."))
        row = QtWidgets.QHBoxLayout()
        self.auto = QtWidgets.QCheckBox("Auto")
        self.auto.setToolTip("Pick a step that suits how much height the site has (about 25 lines top to bottom)")
        self.interval = ValueCombo(CONTOUR_STEPS, f"{{:g}} {u.length}",
                                   float(st.value("cmap_interval", 2.0 if u.key == "us" else 1.0)), exact=True)
        self.auto.setChecked(str(st.value("cmap_auto", "true")).lower() == "true")
        self.auto.toggled.connect(lambda on: self.interval.setEnabled(not on))
        self.interval.setEnabled(not self.auto.isChecked())
        row.addWidget(self.interval, 1)
        row.addWidget(self.auto)
        f.addRow("Contour every", row)
        self.major = ValueCombo((2, 3, 4, 5, 10), "{:g} lines", int(st.value("cmap_major", 5)), exact=True)
        self.major.setToolTip("Every this many lines is a bold index line with its elevation written on it "
                              "(with Auto: 5, or 4 for a 2.5 step)")
        f.addRow("Index line every", self.major)
        self.surface = QtWidgets.QComboBox()
        has_dtm = bool(project.dtm_path and os.path.exists(project.dtm_path))
        for k, v in SURFACES.items():
            if k == "dtm" and not has_dtm:
                continue
            self.surface.addItem(v, k)
        self.surface.setToolTip("Ground (DTM) leaves out trees, buildings and machines, so they don't clutter "
                                "the map with little rings. Surface (DSM) is everything the drone saw.")
        self._pick(self.surface, st.value("cmap_surface", "auto"))
        f.addRow("Draw from", self.surface)
        self.backdrop = QtWidgets.QComboBox()
        for k, v in BACKDROPS.items():
            if k == "photo" and not (project.ortho_path and os.path.exists(project.ortho_path)):
                continue
            self.backdrop.addItem(v, k)
        self._pick(self.backdrop, st.value("cmap_backdrop", "tint"))
        f.addRow("Background", self.backdrop)
        self.label_all = QtWidgets.QCheckBox("Write the elevation on every line, not only the index lines")
        self.label_all.setChecked(str(st.value("cmap_label_all", "false")).lower() == "true")
        f.addRow("", self.label_all)
        self.paper = QtWidgets.QComboBox()
        for k, (label, _sz) in PAPER.items():
            self.paper.addItem(label, k)
        self._pick(self.paper, st.value("cmap_paper", "letter"))
        f.addRow("Page", self.paper)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Save).setText("Save map…")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    @staticmethod
    def _pick(combo, key):
        i = combo.findData(key)
        if i >= 0:
            combo.setCurrentIndex(i)

    def values(self) -> dict:
        st = settings()
        st.setValue("cmap_auto", "true" if self.auto.isChecked() else "false")
        st.setValue("cmap_interval", self.interval.value())
        st.setValue("cmap_major", int(self.major.value()))
        st.setValue("cmap_surface", self.surface.currentData())
        st.setValue("cmap_backdrop", self.backdrop.currentData())
        st.setValue("cmap_label_all", "true" if self.label_all.isChecked() else "false")
        st.setValue("cmap_paper", self.paper.currentData())
        return dict(interval=None if self.auto.isChecked() else self.interval.value(),
                    major_every=int(self.major.value()), surface=self.surface.currentData(),
                    backdrop=self.backdrop.currentData(), label_all=self.label_all.isChecked(),
                    paper=self.paper.currentData())


class QAPage(QtWidgets.QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._jobs = []
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.addWidget(h1("Check & export"))
        lay.addWidget(hint("Next: import checkpoints to prove the accuracy, or export the surface, contours or a "
                           "contour map for the customer."))
        self.info = muted("")
        lay.addWidget(self.info)
        row = QtWidgets.QHBoxLayout()
        lay.addLayout(row, 1)

        # checkpoints ------------------------------------------------------------
        g = QtWidgets.QGroupBox("Checkpoint accuracy (vertical)")
        gl = QtWidgets.QVBoxLayout(g)
        gl.addWidget(muted("Import surveyed checkpoints (GNSS rover shots on hard, flat ground) in the same "
                           "coordinate system as the survey. Their elevations are compared with the surface."))
        h = QtWidgets.QHBoxLayout()
        self.fmt = QtWidgets.QComboBox()
        for k, v in accuracy.FORMATS.items():
            self.fmt.addItem(f"{k} ({v})", k)
        b = QtWidgets.QPushButton("Import checkpoints…")
        b.clicked.connect(self.import_points)
        h.addWidget(self.fmt, 1)
        h.addWidget(b)
        gl.addLayout(h)
        self.cp_stats = QtWidgets.QLabel("")
        gl.addWidget(self.cp_stats)
        self.cp_table = QtWidgets.QTableWidget(0, 6)
        self.cp_table.setHorizontalHeaderLabels(["Point", "Easting", "Northing", "Surveyed Z", "Surface Z", "ΔZ"])
        self.cp_table.verticalHeader().setVisible(False)
        gl.addWidget(self.cp_table, 1)
        row.addWidget(g, 3)

        # exports --------------------------------------------------------------
        right = QtWidgets.QVBoxLayout()
        row.addLayout(right, 2)
        g2 = QtWidgets.QGroupBox("Contours")
        g2l = QtWidgets.QFormLayout(g2)
        self.interval = ValueCombo(CONTOUR_STEPS, "{:g}", 1.0, exact=True)
        self.major = ValueCombo((2, 3, 4, 5, 10), "every {:g}", 5, exact=True)
        g2l.addRow("Interval", self.interval)
        g2l.addRow("Major every", self.major)
        cb = QtWidgets.QHBoxLayout()
        b1 = QtWidgets.QPushButton("Export DXF…")
        b1.clicked.connect(lambda: self.export_contours("dxf"))
        b2 = QtWidgets.QPushButton("Export GeoJSON…")
        b2.clicked.connect(lambda: self.export_contours("geojson"))
        cb.addWidget(b1)
        cb.addWidget(b2)
        g2l.addRow(cb)
        b3 = QtWidgets.QPushButton("🗺 Contour map (PDF/PNG)…")
        b3.setToolTip("A printable map of the site's contours with their elevations, for quarries and pits")
        b3.clicked.connect(self.contour_map)
        self.btn_cmap = b3
        g2l.addRow(b3)
        right.addWidget(g2)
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
        state.surfacesChanged.connect(self.refresh)
        state.unitsChanged.connect(self.refresh)

    @property
    def p(self):
        return self.state.project

    def refresh(self):
        p = self.p
        u = p.unit_system
        self.interval.set_values(CONTOUR_STEPS, f"{{:g}} {u.length}")
        if self.interval.value() < 0.06:
            self.interval.setValue(1.0 if u.key == "us" else 0.5)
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

    def export_contours(self, kind):
        dsm = self.p.dsm()
        if dsm is None:
            return
        ext = "dxf" if kind == "dxf" else "geojson"
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save contours", f"contours.{ext}", f"*.{ext}")
        if not f:
            return
        u = self.p.unit_system
        interval = u.length_to_m(self.interval.value()) / dsm.unit_m
        major = int(self.major.value())
        path = self.p.dsm_path

        def job(progress):
            from ..core.surface import Surface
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
        if not (p.dsm_path and os.path.exists(p.dsm_path)):
            QtWidgets.QMessageBox.information(self, "Contour map", "Process the flight or import a DSM first.")
            return
        dlg = ContourMapDialog(p, self)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        opts = dlg.values()
        from ..core.reports import base_filename
        start = os.path.join(p.folder, f"{base_filename(p)}_contours.pdf")
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save contour map", start,
                                                     "PDF (*.pdf);;PNG image (*.png)")
        if not f:
            return
        if not f.lower().endswith((".pdf", ".png")):
            f += ".pdf"

        def job(progress):
            from ..core.contourmap import render_contour_map
            render_contour_map(p, f, progress=progress, **opts)
            return f

        self._jobs.append(run_task(self, job, lambda out: open_path(out), "Contour map"))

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
