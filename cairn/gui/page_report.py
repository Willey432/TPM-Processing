"""Report page: customer details, map style, preview and export."""
from __future__ import annotations

import os
import tempfile

from PySide6 import QtCore, QtGui, QtWidgets

from ..core import units as U
from .common import fit_form, h1, hint, muted, open_path, run_task, scroll_column


class ReportPage(QtWidgets.QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._jobs = []
        self._loading = False
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        # the settings scroll when the window is short instead of being squeezed together
        sc, left = scroll_column(340, 520)
        lay.addWidget(sc, 2)
        left.addWidget(h1("Report"))
        self.next_hint = hint("")
        left.addWidget(self.next_hint)
        for sig in (state.projectLoaded, state.pilesChanged):
            sig.connect(self._update_next_hint)
        left.addWidget(muted("Produces a CSV for spreadsheets, a formatted Excel workbook, a PDF for the customer and "
                             "a PNG map, all from the same numbers."))
        g = QtWidgets.QGroupBox("Report details")
        f = fit_form(QtWidgets.QFormLayout(g))
        self.company = QtWidgets.QLineEdit()
        self.contact = QtWidgets.QLineEdit()
        self.customer = QtWidgets.QLineEdit()
        self.site = QtWidgets.QLineEdit()
        self.location = QtWidgets.QLineEdit()
        from .place_picker import DateButton
        self.date = DateButton()
        self.by = QtWidgets.QLineEdit()
        self.notes = QtWidgets.QPlainTextEdit()
        self.notes.setFixedHeight(70)
        self.logo = QtWidgets.QLineEdit()
        lb = QtWidgets.QToolButton()
        lb.setText("…")
        lb.clicked.connect(self._pick_logo)
        lh = QtWidgets.QHBoxLayout()
        lh.setContentsMargins(0, 0, 0, 0)
        lh.addWidget(self.logo)
        lh.addWidget(lb)
        lw = QtWidgets.QWidget()
        lw.setLayout(lh)
        f.addRow("Your company", self.company)
        f.addRow("Phone / email", self.contact)
        f.addRow("Customer", self.customer)
        f.addRow("Site", self.site)
        f.addRow("Location", self.location)
        f.addRow("Survey date", self.date)
        f.addRow("Prepared by", self.by)
        f.addRow("Logo (PDF)", lw)
        f.addRow("Notes", self.notes)
        left.addWidget(g)
        g2 = QtWidgets.QGroupBox("Layout")
        f2 = fit_form(QtWidgets.QFormLayout(g2))
        self.units = QtWidgets.QComboBox()
        for k, s in U.SYSTEMS.items():
            self.units.addItem(s.label, k)
        self.style = QtWidgets.QComboBox()
        self.style.addItem("Color by material", "material")
        self.style.addItem("Height above base (heat map)", "height")
        self.style.addItem("Outlines only", "outline")
        self.extent = QtWidgets.QComboBox()
        self.extent.addItem("Whole site", "site")
        self.extent.addItem("Zoom to stockpiles", "piles")
        self.hdr = QtWidgets.QCheckBox("Header && summary block in CSV")
        self.val = QtWidgets.QCheckBox("Show inventory value ($)")
        self.val.setToolTip("Set the prices in Materials")
        self.chg = QtWidgets.QCheckBox("Changes since the last survey")
        self.chg.setToolTip("Adds each pile's change since the site's previous survey: a section in the PDF, a "
                            "Changes sheet in Excel and a _Changes.csv file")
        f2.addRow("Units", self.units)
        f2.addRow("Map", self.style)
        f2.addRow("Extent", self.extent)
        f2.addRow(self.hdr)
        f2.addRow(self.val)
        f2.addRow(self.chg)
        left.addWidget(g2)
        g3 = QtWidgets.QGroupBox("Files")
        f3 = QtWidgets.QGridLayout(g3)
        self.o_csv = QtWidgets.QCheckBox("CSV")
        self.o_xlsx = QtWidgets.QCheckBox("Excel")
        self.o_pdf = QtWidgets.QCheckBox("PDF")
        self.o_png = QtWidgets.QCheckBox("PNG map")
        for i, w in enumerate((self.o_csv, self.o_xlsx, self.o_pdf, self.o_png)):
            w.setChecked(True)
            f3.addWidget(w, i // 2, i % 2)
        left.addWidget(g3)
        bh = QtWidgets.QHBoxLayout()
        pv = QtWidgets.QPushButton("Refresh preview")
        pv.clicked.connect(self.preview)
        ex = QtWidgets.QPushButton("Export report…")
        ex.setObjectName("primary")
        ex.clicked.connect(self.export)
        bh.addWidget(pv)
        bh.addWidget(ex)
        left.addLayout(bh)
        left.addStretch(1)

        self.pic = QtWidgets.QLabel("Preview appears here")
        self.pic.setAlignment(QtCore.Qt.AlignCenter)
        self.pic.setStyleSheet("background:white;color:#5f6368;border:1px solid #e3e6ea")  # paper preview
        self.pic.setMinimumWidth(240)
        self.pic.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        lay.addWidget(self.pic, 3)
        self._pix = None

        for w in (self.company, self.contact, self.customer, self.site, self.location, self.by, self.logo):
            w.editingFinished.connect(self._store)
        self.notes.textChanged.connect(self._store)
        self.date.dateChanged.connect(self._store)
        for w in (self.units, self.style, self.extent):
            w.currentIndexChanged.connect(self._store)
        for w in (self.hdr, self.val, self.chg):
            w.toggled.connect(self._store)
        state.projectLoaded.connect(self.load)
        state.detailsChanged.connect(self._reload_date)
        state.imagesChanged.connect(self._reload_date)
        state.unitsChanged.connect(self._sync_units)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_pix()

    def _fit_pix(self):
        if self._pix is not None:
            self.pic.setPixmap(self._pix.scaled(self.pic.size() - QtCore.QSize(10, 10), QtCore.Qt.KeepAspectRatio,
                                                QtCore.Qt.SmoothTransformation))

    def _sync_units(self):
        self._loading = True
        self.units.setCurrentIndex(self.units.findData(self.state.project.units))
        self._loading = False

    def _update_next_hint(self, *_):
        p = self.state.project
        if not p.stockpiles:
            txt = "Next: outline the piles on the Stockpiles page first."
        else:
            txt = "Next: check the customer and site details, then press Export report…"
        self.next_hint.setText(txt)

    def load(self):
        self._loading = True
        p = self.state.project
        r = p.report
        self.company.setText(r.company)
        self.contact.setText(r.company_contact)
        self.customer.setText(r.customer)
        self.site.setText(r.site or p.name)
        self.location.setText(r.location)
        self.date.setDate(QtCore.QDate.fromString(p.survey_date(), "yyyy-MM-dd"))
        self._lock_date()
        self.by.setText(r.prepared_by)
        self.notes.setPlainText(r.notes)
        self.logo.setText(r.logo_path)
        self.units.setCurrentIndex(self.units.findData(p.units))
        self.style.setCurrentIndex(max(self.style.findData(r.map_style), 0))
        self.extent.setCurrentIndex(max(self.extent.findData(r.map_extent), 0))
        self.hdr.setChecked(r.include_header_block)
        self.val.setChecked(r.include_value)
        self.chg.setChecked(r.include_changes)
        self._loading = False
        self._pix = None
        self.pic.setText("Press \"Refresh preview\"")

    def _reload_date(self):
        self._loading = True
        self.date.setDate(QtCore.QDate.fromString(self.state.project.survey_date(), "yyyy-MM-dd"))
        self._lock_date()
        self._loading = False

    def _lock_date(self):
        self.date.setToolTip("The day the site was flown (it starts as the day the photos were taken). "
                             "Click to pick another day.")

    def _store(self):
        if self._loading:
            return
        p = self.state.project
        r = p.report
        r.company = self.company.text()
        r.company_contact = self.contact.text()
        r.customer = self.customer.text()
        r.site = self.site.text()
        r.location = self.location.text()
        new_date = self.date.date().toString("yyyy-MM-dd")
        date_moved = new_date != p.survey_date()
        if date_moved or r.survey_date:
            r.survey_date = new_date
        if date_moved:
            self.state.detailsChanged.emit()
        r.prepared_by = self.by.text()
        r.notes = self.notes.toPlainText()
        r.logo_path = self.logo.text()
        r.map_style = self.style.currentData()
        r.map_extent = self.extent.currentData()
        r.include_uncertainty = False
        r.include_header_block = self.hdr.isChecked()
        r.include_value = self.val.isChecked()
        r.include_changes = self.chg.isChecked()
        if self.units.currentData() != p.units:
            p.units = self.units.currentData()
            self.state.unitsChanged.emit()
        self.state.mark_dirty()

    def _pick_logo(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Logo image", "", "Images (*.png *.jpg *.jpeg)")
        if f:
            self.logo.setText(f)
            self._store()

    def _check_ready(self) -> bool:
        p = self.state.project
        if p.dsm() is None or not p.stockpiles:
            QtWidgets.QMessageBox.information(self, "Report", "Load a surface and add at least one stockpile first.")
            return False
        return True

    def preview(self):
        if not self._check_ready():
            return
        self._store()
        p = self.state.project
        tmp = os.path.join(tempfile.gettempdir(), "cairn_preview.png")

        def job(progress):
            from ..core.mapping import render_site_map
            stale = [q for q in p.stockpiles if q.stale or q.result is None]
            if stale:
                p.apply_results(p.compute_piles(stale, progress))
            render_site_map(p, tmp, dpi=110)
            return tmp

        def done(path):
            self._pix = QtGui.QPixmap(path)
            self._fit_pix()
            self.state.pilesChanged.emit()

        self._jobs.append(run_task(self, job, done, "Rendering map"))

    def export(self):
        if not self._check_ready():
            return
        self._store()
        p = self.state.project
        if not p.path:                           # file the survey first (Customer/Site/Section/date)
            win = self.window()
            if not (hasattr(win, "save_project") and win.save_project()) or not p.path:
                return
        p.report.piles_checked = "yes"      # a report is made from checked piles
        if not p.report.prepared_by.strip():
            from ..core.activity import current_user
            p.report.prepared_by = current_user()
        # reports are kept with the survey (its Report folder), where the Projects page lists them
        d = os.path.join(p.folder, "Report")
        os.makedirs(d, exist_ok=True)
        opts = dict(csv_on=self.o_csv.isChecked(), xlsx_on=self.o_xlsx.isChecked(), pdf_on=self.o_pdf.isChecked(),
                    png_on=self.o_png.isChecked())

        def job(progress):
            from ..core.reports import export_stockpile_report
            stale = [q for q in p.stockpiles if q.stale or q.result is None]
            if stale:
                p.apply_results(p.compute_piles(stale, progress))
            progress(60, "Writing files")
            return export_stockpile_report(p, d, **opts)

        def done(files):
            self.state.pilesChanged.emit()
            from ..core import activity
            from .common import record
            kinds = ", ".join(sorted({os.path.splitext(f)[1][1:].upper() for f in files}))
            record(self, activity.REPORT, f"Stockpile report: {kinds}")
            self.state.status.emit(f"Report saved with the survey: {', '.join(os.path.basename(f) for f in files)}")
            win = self.window()
            pages = getattr(win, "pages", {})
            if "projects" in pages and p.path:
                pages["projects"].note_saved(p.path)
            if "reports" in pages:
                pages["reports"].refresh()
            open_path(d)

        self._jobs.append(run_task(self, job, done, "Exporting report"))
