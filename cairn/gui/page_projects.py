"""Projects page: every survey, filed by customer -> site -> month.

Each survey lists its flight photos, point cloud, surfaces and reports. A
survey can be opened, compared with any earlier survey of the same site, or
used to start the next month's survey (settings and piles carry over).
"""
from __future__ import annotations

import os
from datetime import date, datetime

from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_NAME, PROJECT_EXT
from ..core import stages as G
from ..core import library as L
from ..core import units as U
from ..core.changes import fmt_pct
from ..core.project import ink_on
from .common import STATUS, ClickCard, T, Worker, card, fit_wrapped, h1, muted, nav_icon, nitem, open_path, run_task, settings, titem
from .page_work import HistoryDialog, _rgba, last_line, stage_pill

ROLE = QtCore.Qt.UserRole
KIND_ICON = {"photos": "📷", "cloud": "☁", "dsm": "⛰", "ortho": "🗺", "report": "📄"}


class ConfirmDeleteDialog(QtWidgets.QDialog):
    """Deleting can't be undone: the user types the code shown before Delete can be pressed."""

    def __init__(self, what, name, n_surveys, folders, parent=None, code=None):
        super().__init__(parent)
        import random
        self.code = code or f"{random.randint(0, 9999):04d}"
        self.setWindowTitle(f"Delete {what}")
        self.setMinimumWidth(500)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(10)
        t = QtWidgets.QLabel(f"Delete {what} '{name}'?")
        t.setObjectName("emptytitle")
        t.setWordWrap(True)
        lay.addWidget(t)
        what_in = (f"{n_surveys} survey{'s' * (n_surveys != 1)} with their photos, point clouds and reports"
                   if n_surveys else "its folder")
        warn = QtWidgets.QLabel(f"<b style='color:{T['warn_text']}'>This can't be undone.</b> {what_in} will be "
                                "deleted from this computer for good (not to the Recycle Bin).")
        warn.setWordWrap(True)
        lay.addWidget(warn)
        paths = muted("<br>".join(folders))
        paths.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        lay.addWidget(paths)
        lay.addWidget(QtWidgets.QLabel(f"To confirm, type this code:  <b style='font-size:18px; "
                                       f"letter-spacing:4px'>{self.code}</b>"))
        self.entry = QtWidgets.QLineEdit()
        self.entry.setPlaceholderText("Type the code here")
        self.entry.setMaxLength(len(self.code))
        self.entry.textChanged.connect(self._check)
        lay.addWidget(self.entry)
        bb = QtWidgets.QHBoxLayout()
        bb.addStretch(1)
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        bb.addWidget(cancel)
        self.delete = QtWidgets.QPushButton(f"Delete {what} for good")
        self.delete.setStyleSheet(f"QPushButton {{ background:#DC2626; color:white; border-radius:8px; padding:6px 14px; }}"
                                  f"QPushButton:disabled {{ background:{T['surface2']}; color:{T['disabled']}; }}")
        self.delete.setEnabled(False)
        self.delete.clicked.connect(self.accept)
        bb.addWidget(self.delete)
        lay.addLayout(bb)

    def _check(self, text):
        self.delete.setEnabled(text.strip() == self.code)

    def accept(self):
        if self.entry.text().strip() == self.code:
            super().accept()


def as_list(v) -> list:
    """QSettings may hand back a single string for a one-item list."""
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v else []
    return [str(x) for x in v if x]


RESCAN_MS = 60_000          # how often the (shared) library is read again


def _hub_exists(path: str) -> bool:
    from ..core.hub import exists
    return exists(path)


def library_roots() -> list[str]:
    roots = as_list(settings().value("library_roots", None))
    return roots or [L.default_root()]


def save_root() -> str:
    """Where a new survey goes: the first library folder that can be reached (the shared library, or this
    computer's own folder while the server can't be reached; it is copied up later)."""
    roots = library_roots()
    for r in roots:
        try:
            if os.path.isdir(r):
                return r
        except OSError:
            continue
    return roots[0]


def set_library_roots(roots):
    settings().setValue("library_roots", list(roots))


def display_units() -> U.UnitSystem:
    return U.get(settings().value("default_units", "us"))


def month_label(day: str) -> str:
    try:
        return datetime.strptime(day[:10], "%Y-%m-%d").strftime("%B %Y")
    except (ValueError, TypeError):
        return day or "Undated"


def short_month(day: str) -> str:
    try:
        return datetime.strptime(day[:10], "%Y-%m-%d").strftime("%b %Y")
    except (ValueError, TypeError):
        return day or "?"


def clear_layout(lay):
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())


def _same(a: str, b: str) -> bool:
    return bool(a) and bool(b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _swatch(color: str, text: str = "") -> QtWidgets.QTableWidgetItem:
    it = titem(text)
    it.setTextAlignment(QtCore.Qt.AlignCenter)
    if color:
        it.setBackground(QtGui.QColor(color))
        it.setForeground(QtGui.QColor(ink_on(color)))
    return it


def fill_change_table(t: QtWidgets.QTableWidget, cs, u, compact: bool = False):
    """Pile-by-pile changes (core.changes.ChangeSet) in a table. Row data: the pile id.

    compact: for a narrow panel - short headers (the unit is in their tooltips) and
    each row's note in its tooltip instead of a column of its own."""
    t.clear()
    vol = u.volume
    if compact:
        heads = ["#", "Pile", "Status", "Before", "Now", "Change"]
    else:
        heads = ["#", "Pile", "Status", f"Before ({vol})", f"Now ({vol})", f"Change ({vol})", "Note"]
    t.setColumnCount(len(heads))
    t.setHorizontalHeaderLabels(heads)
    if compact:
        tips = ["Pile number", "", "", f"Volume in the previous survey ({vol})", f"Volume now ({vol})",
                f"Change in volume ({vol}) and in percent"]
        for c, tip in enumerate(tips):
            if tip:
                t.horizontalHeaderItem(c).setToolTip(tip)
    t.setRowCount(len(cs.rows))
    for r, row in enumerate(cs.rows):
        it = _swatch(row.color, str(row.cur_id) if row.cur_id is not None else "")
        it.setData(ROLE, row.cur_id)
        cells = [it, titem(row.name), titem(f"{row.symbol} {row.label}"),
                 nitem(u.volume_from_m3(row.prev_m3) if row.prev_m3 is not None else None),
                 nitem(u.volume_from_m3(row.cur_m3) if row.cur_m3 is not None else None)]
        dm = row.d_m3
        txt = ""
        if dm is not None:
            txt = f"{u.volume_from_m3(dm):+,.0f}".replace("-", "−")
            if row.pct is not None:
                txt += f" ({fmt_pct(row.pct)})"
        ci = titem(txt)
        ci.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        cells.append(ci)
        if not compact:
            cells.append(titem(row.note))
        for c, cell in enumerate(cells):
            tip = f"{row.name}: {row.label}" + (f"\n{row.note}" if row.note else "")
            cell.setToolTip(tip if compact or c != len(cells) - 1 else row.note)
            t.setItem(r, c, cell)
    hh = t.horizontalHeader()
    hh.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
    hh.setSectionResizeMode(1 if compact else 6, QtWidgets.QHeaderView.Stretch)


# ====================================================================== dialogs
class LibraryFoldersDialog(QtWidgets.QDialog):
    def __init__(self, roots, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Library folders")
        self.resize(620, 320)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(muted("Surveys saved anywhere under these folders appear on the Projects page. New surveys are "
                            "filed in the first one as <b>Customer \\ Site \\ date</b>."))
        self.list = QtWidgets.QListWidget()
        self.list.addItems(roots)
        lay.addWidget(self.list, 1)
        row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton("Add folder…")
        add.clicked.connect(self._add)
        rem = QtWidgets.QPushButton("Remove")
        rem.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        up = QtWidgets.QPushButton("Make first")
        up.setToolTip("New surveys are saved in the first folder")
        up.clicked.connect(self._first)
        for b in (add, rem, up):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Folder with surveys")
        if d and not self.list.findItems(d, QtCore.Qt.MatchExactly):
            self.list.addItem(os.path.normpath(d))

    def _first(self):
        r = self.list.currentRow()
        if r > 0:
            self.list.insertItem(0, self.list.takeItem(r))
            self.list.setCurrentRow(0)

    def roots(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]


class NewSurveyDialog(QtWidgets.QDialog):
    """A new survey for a customer's site: where its data comes from and which
    earlier survey it follows."""

    def __init__(self, lib: L.Library, roots, customer="", site="", previous="", parent=None, results="",
                 servers=None, section=""):
        super().__init__(parent)
        self.lib = lib
        self.servers = list(servers or [])          # [(name, address)] of the batch queue's servers
        self.setWindowTitle("New survey")
        self.resize(720, 560)
        self._previous_hint = previous
        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.customer = QtWidgets.QComboBox()
        self.customer.setEditable(True)
        self.customer.addItems(lib.customers())
        self.customer.setCurrentText(customer)
        self.customer.lineEdit().setPlaceholderText("Customer (e.g. Granite Co)")
        self.site = QtWidgets.QComboBox()
        self.site.setEditable(True)
        self.site.lineEdit().setPlaceholderText("Site (e.g. North Pit)")
        self.section = QtWidgets.QComboBox()
        self.section.addItems(L.SECTIONS)
        self.section.setCurrentText(L.section_of(section) or L.DEFAULT_SECTION)
        from .place_picker import DateButton
        self.day = DateButton(QtCore.QDate.currentDate())
        self.root = QtWidgets.QComboBox()
        self.root.addItems(roots)
        rb = QtWidgets.QToolButton()
        rb.setText("…")
        rb.clicked.connect(self._pick_root)
        rr = QtWidgets.QHBoxLayout()
        rr.setContentsMargins(0, 0, 0, 0)
        rr.addWidget(self.root, 1)
        rr.addWidget(rb)
        form.addRow("Customer", self.customer)
        form.addRow("Site", self.site)
        form.addRow("Section", self.section)
        form.addRow("Flight date", self.day)
        form.addRow("Library folder", rr)
        lay.addLayout(form)

        src = QtWidgets.QGroupBox("This month's data")
        sl = QtWidgets.QGridLayout(src)
        self.r_photos = QtWidgets.QRadioButton("Flight photos (process them with OpenDroneMap)")
        self.r_results = QtWidgets.QRadioButton("A point cloud or results processed before (LAS/LAZ, DSM GeoTIFF or "
                                                "ODM folder)")
        self.r_none = QtWidgets.QRadioButton("Nothing yet: just make the survey's folder")
        self.r_photos.setChecked(True)
        self.photos = QtWidgets.QLineEdit()
        self.photos.setPlaceholderText("Folder with the flight's JPEGs")
        pb = QtWidgets.QToolButton()
        pb.setText("…")
        pb.clicked.connect(self._pick_photos)
        self.copy_photos = QtWidgets.QCheckBox("Copy the photos into the survey's folder (keeps each month's flight "
                                               "with its survey)")
        self.copy_photos.setChecked(True)
        self.photos_info = muted("")
        self.where_here = QtWidgets.QRadioButton("Process them on this computer (Process page)")
        self.where_server = QtWidgets.QRadioButton("Process them on")
        self.server = QtWidgets.QComboBox()
        for name, url in self.servers:
            self.server.addItem(f"{name}  ({url.split('://', 1)[-1]})", url)
        if self.servers:
            self.where_server.setChecked(settings().value("new_survey_on_server", "true") == "true")
        else:
            self.server.addItem("a processing server: add one on the Processing queue page")
            self.where_server.setEnabled(False)
            self.server.setEnabled(False)
        if not self.where_server.isChecked():
            self.where_here.setChecked(True)
        self.where_grp = QtWidgets.QButtonGroup(self)
        self.where_grp.addButton(self.where_here)
        self.where_grp.addButton(self.where_server)
        srv_row = QtWidgets.QHBoxLayout()
        srv_row.setContentsMargins(0, 0, 0, 0)
        srv_row.addWidget(self.where_server)
        srv_row.addWidget(self.server, 1)
        self.srv_w = QtWidgets.QWidget()
        self.srv_w.setLayout(srv_row)
        self.server_note = muted(f"The photos are uploaded to the server now (keep {APP_NAME} open until that is done); "
                                 "it makes the point cloud, and the results come back into this survey by "
                                 f"themselves the next time {APP_NAME} is open and can reach it.")
        fit_wrapped(self.server_note)
        self.results = QtWidgets.QLineEdit()
        self.results.setPlaceholderText("Point cloud, DSM, or an ODM / WebODM results folder")
        fb = QtWidgets.QToolButton()
        fb.setText("File…")
        fb.clicked.connect(self._pick_result_file)
        db = QtWidgets.QToolButton()
        db.setText("Folder…")
        db.clicked.connect(self._pick_result_dir)
        self.copy_results = QtWidgets.QCheckBox("Copy into the survey's folder")
        self.copy_results.setChecked(True)
        sl.addWidget(self.r_photos, 0, 0, 1, 3)
        sl.addWidget(self.photos, 1, 0)
        sl.addWidget(pb, 1, 1)
        sl.addWidget(self.copy_photos, 2, 0, 1, 3)
        sl.addWidget(self.photos_info, 3, 0, 1, 3)
        sl.addWidget(self.where_here, 4, 0, 1, 3)
        sl.addWidget(self.srv_w, 5, 0, 1, 3)
        sl.addWidget(self.server_note, 6, 0, 1, 3)
        sl.addWidget(self.r_results, 7, 0, 1, 3)
        sl.addWidget(self.results, 8, 0)
        sl.addWidget(fb, 8, 1)
        sl.addWidget(db, 8, 2)
        sl.addWidget(self.copy_results, 9, 0, 1, 3)
        sl.addWidget(self.r_none, 10, 0, 1, 3)
        sl.setColumnStretch(0, 1)
        lay.addWidget(src)

        prev = QtWidgets.QGroupBox("Follow on from")
        pl = QtWidgets.QFormLayout(prev)
        self.previous = QtWidgets.QComboBox()
        pl.addRow("Previous survey", self.previous)
        self.find = QtWidgets.QCheckBox("Find this month's piles from the previous survey's (names, materials and "
                                        "colours carry over; changes are noted)")
        self.find.setChecked(True)
        pl.addRow(self.find)
        lay.addWidget(prev)
        self.where = muted("")
        lay.addWidget(self.where)
        lay.addStretch(1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Create survey")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.customer.currentTextChanged.connect(self._customer_changed)
        self.site.currentTextChanged.connect(self._update)
        self.section.currentTextChanged.connect(self._update)
        self.day.dateChanged.connect(self._update)
        self.root.currentTextChanged.connect(self._update)
        for r in (self.r_photos, self.r_results, self.r_none, self.where_here, self.where_server):
            r.toggled.connect(self._update)
        self.previous.currentIndexChanged.connect(self._update_find)
        self._customer_changed()
        self.site.setCurrentText(site)
        if results:
            self.results.setText(os.path.normpath(results))
            self.r_results.setChecked(True)
        self._update()

    # ------------------------------------------------------------- pickers
    def _pick_root(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Library folder", self.root.currentText())
        if d:
            self.root.insertItem(0, os.path.normpath(d))
            self.root.setCurrentIndex(0)

    def _pick_photos(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Folder with the flight's photos")
        if not d:
            return
        self.photos.setText(os.path.normpath(d))
        self.r_photos.setChecked(True)
        from ..core.exif import list_images, read_image_meta
        files = list_images(d)
        size = 0
        for f in files:
            try:
                size += os.path.getsize(f)
            except OSError:
                pass
        txt = f"{len(files):,} photos, {L.human_size(size)}"
        if files:
            m = read_image_meta(files[0])
            if m.timestamp:
                try:
                    self.day.setDate(QtCore.QDate.fromString(m.timestamp[:10], "yyyy-MM-dd"))
                    txt += f" · flown {m.timestamp[:10]}"
                except Exception:  # noqa: BLE001
                    pass
        else:
            txt = "No JPEG/TIFF photos found in that folder."
        self.photos_info.setText(txt)

    def _pick_result_file(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Point cloud or surface", "",
            "Point clouds and surfaces (*.las *.laz *.xyz *.txt *.csv *.pts *.tif *.tiff);;All files (*)")
        if f:
            self.results.setText(os.path.normpath(f))
            self.r_results.setChecked(True)

    def _pick_result_dir(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "ODM / WebODM results folder")
        if d:
            self.results.setText(os.path.normpath(d))
            self.r_results.setChecked(True)

    # -------------------------------------------------------------- update
    def _customer_changed(self):
        cur = self.site.currentText()
        self.site.blockSignals(True)
        self.site.clear()
        self.site.addItems(self.lib.sites_of(self.customer.currentText()))
        self.site.setCurrentText(cur)
        self.site.blockSignals(False)
        self._update()

    def _day(self) -> str:
        return self.day.date().toString("yyyy-MM-dd")

    def _update(self):
        cust, site, day = self.customer.currentText().strip(), self.site.currentText().strip(), self._day()
        keep = self.previous.currentData() or self._previous_hint
        self.previous.blockSignals(True)
        self.previous.clear()
        self.previous.addItem("None (first survey of this site)", "")
        cands = []
        for c in self.lib.groups():
            for g in c.sites:
                if L.norm(g.site) == L.norm(site) and (not cust or L.norm(c.name) in (L.norm(cust), "no customer")):
                    cands += [s for s in g.in_section(self.section.currentText()) if not s.date or s.date < day]
        cands.sort(key=lambda s: (s.date, s.mtime), reverse=True)
        for s in cands:
            n = len(s.piles)
            self.previous.addItem(f"{s.date or 'undated'} · {s.site_label} · {n} pile{'s' * (n != 1)}", s.path)
        idx = next((i for i in range(self.previous.count()) if _same(self.previous.itemData(i), keep)), -1)
        self.previous.setCurrentIndex(idx if idx >= 0 else (1 if cands else 0))
        self.previous.blockSignals(False)
        self._update_find()
        if cust and site and self.root.currentText():
            path = L.survey_path(self.root.currentText(), cust, site, day, self.section.currentText())
            self.where.setText(f"Saved as <b>{os.path.basename(path)}</b> in {os.path.dirname(path)}")
        else:
            self.where.setText("Enter the customer and the site.")
        self.copy_photos.setEnabled(self.r_photos.isChecked())
        self.photos.setEnabled(self.r_photos.isChecked())
        self.where_here.setEnabled(self.r_photos.isChecked())
        self.where_server.setEnabled(self.r_photos.isChecked() and bool(self.servers))
        self.server.setEnabled(self.r_photos.isChecked() and bool(self.servers))
        self.server_note.setVisible(self.r_photos.isChecked() and self.where_server.isChecked())
        self.results.setEnabled(self.r_results.isChecked())
        self.copy_results.setEnabled(self.r_results.isChecked())

    def _update_find(self):
        has_prev = bool(self.previous.currentData())
        self.find.setEnabled(has_prev and not self.r_none.isChecked())
        if self.r_photos.isChecked() and self.where_server.isChecked():
            self.find.setText("Find this month's piles from the previous survey's when the results come back "
                              "(and write the report)")
        elif self.r_photos.isChecked():
            self.find.setText("Find this month's piles from the previous survey's once processing has finished "
                              "(Stockpiles page)")
        else:
            self.find.setText("Find this month's piles from the previous survey's (names, materials and colours "
                              "carry over; changes are noted)")

    def _ok(self):
        if not self.customer.currentText().strip() or not self.site.currentText().strip():
            QtWidgets.QMessageBox.information(self, "New survey", "Enter the customer and the site.")
            return
        if not self.root.currentText():
            QtWidgets.QMessageBox.information(self, "New survey", "Choose a library folder.")
            return
        if self.r_photos.isChecked() and not os.path.isdir(self.photos.text().strip()):
            QtWidgets.QMessageBox.information(self, "New survey", "Choose the folder with the flight's photos.")
            return
        if self.r_results.isChecked() and not os.path.exists(self.results.text().strip()):
            QtWidgets.QMessageBox.information(self, "New survey", "Choose the point cloud, DSM or results folder.")
            return
        self.accept()

    def values(self) -> dict:
        src = "photos" if self.r_photos.isChecked() else ("results" if self.r_results.isChecked() else "none")
        on_server = src == "photos" and self.where_server.isChecked() and bool(self.servers)
        if src == "photos" and self.servers:
            settings().setValue("new_survey_on_server", "true" if on_server else "false")
        return {"server": self.server.currentData() if on_server else "",
                "customer": self.customer.currentText().strip(), "site": self.site.currentText().strip(),
                "date": self._day(), "root": self.root.currentText(), "source": src,
                "section": self.section.currentText(),
                "photos": self.photos.text().strip(), "copy_photos": self.copy_photos.isChecked(),
                "results": self.results.text().strip(), "copy_results": self.copy_results.isChecked(),
                "previous": self.previous.currentData() or "",
                "find": self.find.isChecked() and self.find.isEnabled()}


def create_survey_job(v: dict, units: str, progress, cancelled=lambda: False) -> dict:
    """Make the survey (runs in a worker thread). Returns {path, notes, page}."""
    from ..core.project import Project
    p = L.create_survey(v["root"], v["customer"], v["site"], v["date"], v["previous"], units,
                        v.get("section", L.DEFAULT_SECTION))
    notes, page = [], "process"
    try:
        if v["source"] == "photos":
            from ..core.exif import list_images
            src = v["photos"]
            if v["copy_photos"]:
                dst = os.path.join(p.folder, "Images")
                L.copy_images(src, dst, lambda pc, t: progress(int(pc * 0.75), t), cancelled)
                src = dst
            files = list_images(src)
            from ..core.exif import read_many
            metas = read_many(files, lambda i, n: progress(75 + int(25 * i / max(n, 1)),
                                                           f"Reading photo tags {i:,} / {n:,}"), cancelled)
            p.images = [m for m in metas if not m.error]
            p.images_dir = src
            page = "process"
            if v.get("server"):
                page = "batch"                         # the batch queue sends them to the server
            elif v["find"] and p.previous_survey:
                p.processing["find_piles"] = True     # done on the Stockpiles page once processed
        elif v["source"] == "results":
            L.attach_results(p, v["results"], copy=v["copy_results"],
                             progress=lambda pc, t="": progress(int(pc * (0.5 if v["find"] else 1.0)), t))
            page = "piles"
            if v["find"] and p.previous_survey:
                from ..core.changes import carry_notes, find_piles
                prev = Project.load(p.previous_survey)
                try:
                    res, vols = find_piles(p, prev, progress=lambda pc, t="": progress(50 + int(pc * 0.5), t))
                    p.stockpiles = res.piles
                    p.apply_results(vols)
                    notes = carry_notes(len(p.stockpiles), res.counts, with_pile_lines=True) + res.lines[1:]
                finally:
                    prev.close()
        p.save()
        return {"path": p.path, "notes": notes, "page": page}
    finally:
        p.close()


# ========================================================================= page
class ProjectsPage(QtWidgets.QWidget):
    """open_survey(path, page=None, view3d=False) opens a survey in the main window."""

    def __init__(self, state, open_survey=None, extra_roots=None, parent=None, batch=None):
        super().__init__(parent)
        self.state = state
        self.open_survey = open_survey or (lambda *a, **k: None)
        self.extra_roots = extra_roots or (lambda: [])
        self.batch = batch or (lambda: None)       # the Batch queue page (processing servers)
        self.lib = L.Library(self._roots())
        self._scan_worker = None
        self._cmp_worker = None
        self._cmp_token = 0
        self._scanned = False
        self._rescan = False
        self._selected_key = None
        self._shown = None
        self._lib_sig = None
        # the library is shared with the other computers: read it again now and then, so surveys they add
        # or change (piles done, reports made, processed) show up here without restarting
        self.rescan_timer = QtCore.QTimer(self)
        self.rescan_timer.timeout.connect(self._auto_rescan)
        self.rescan_timer.start(RESCAN_MS)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 12)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(h1("Projects"))
        top.addSpacing(12)
        self.scan_state = muted("")
        top.addWidget(self.scan_state)
        top.addStretch(1)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Find a customer, site or date…")
        self.search.setToolTip("Every survey in your library folders, by customer, then site, then month")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(self._fill_tree)
        top.addWidget(self.search)
        b = QtWidgets.QPushButton("📁  Projects folder…")
        b.setToolTip("Choose where surveys are saved: Projects folder › Customer › Site › Section › date")
        b.clicked.connect(self.choose_projects_folder)
        top.addWidget(b)
        b = QtWidgets.QPushButton("Refresh")
        b.setToolTip("Look for new or changed surveys (F5)")
        b.clicked.connect(lambda: self.scan(force=True))
        top.addWidget(b)
        lay.addLayout(top)
        # the server's library, when this computer can't use it yet: why, and what to do
        self.hub_note = muted("")
        self.hub_note.setWordWrap(True)
        self.hub_note.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.hub_note.setStyleSheet(self.hub_note.styleSheet() + f";color:{STATUS['warning']}")
        self.hub_note.hide()
        lay.addWidget(self.hub_note)
        try:
            from .hub_link import hub_link
            hub_link().status.connect(self._hub_status)
            hub_link().joined.connect(lambda _r: self._hub_status(""))
        except Exception:  # noqa: BLE001
            pass
        lay.addSpacing(6)
        QtGui.QShortcut(QtGui.QKeySequence("Alt+Left"), self, activated=self.go_back)
        sc = QtGui.QShortcut(QtGui.QKeySequence("F5"), self)
        sc.activated.connect(lambda: self.scan(force=True))

        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("libtree")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(18)
        self.tree.setIconSize(QtCore.QSize(18, 18))
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(False)
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemExpanded.connect(self._expanded)
        self.tree.hide()                       # the index behind the cards (not shown)
        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        cap = QtWidgets.QLabel("CUSTOMERS")
        cap.setObjectName("navsection")
        cap.setStyleSheet(f"color:{T['ink2']}; font-weight:700; font-size:11px; padding-left:4px")
        ll.addWidget(cap)
        self.custlist = QtWidgets.QListWidget()
        self.custlist.setObjectName("custlist")
        self.custlist.setIconSize(QtCore.QSize(18, 18))
        self.custlist.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.custlist.customContextMenuRequested.connect(self._cust_menu)
        self.custlist.itemClicked.connect(self._cust_clicked)
        self.custlist.currentItemChanged.connect(lambda cur, _old: self._cust_clicked(cur))
        ll.addWidget(self.custlist, 1)
        nb = QtWidgets.QPushButton("＋  New customer")
        nb.clicked.connect(self.add_customer)
        ll.addWidget(nb)
        ll.addWidget(self.tree)
        split.addWidget(left)
        left.hide()                            # customers are cards on the right (All customers)
        self.details_scroll = QtWidgets.QScrollArea()
        self.details_scroll.setWidgetResizable(True)
        self.details_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.details = QtWidgets.QWidget()
        self.dl = QtWidgets.QVBoxLayout(self.details)
        self.dl.setContentsMargins(14, 4, 4, 4)
        self.details_scroll.setWidget(self.details)
        self.details.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.details.customContextMenuRequested.connect(
            lambda pos: self._key_menu(None, self.details.mapToGlobal(pos)))
        split.addWidget(self.details_scroll)
        split.setSizes([280, 920])
        split.setChildrenCollapsible(False)
        left.setMinimumWidth(220)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)
        self._show_empty()
        state.projectLoaded.connect(self._mark_open)

    # ------------------------------------------------------------- library
    def _roots(self) -> list[str]:
        roots = library_roots()
        try:
            extra = list(self.extra_roots())
        except Exception:  # noqa: BLE001
            extra = []
        for r in extra:
            if r and not any(_same(r, x) for x in roots):
                roots.append(r)
        return roots

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._scanned:
            self._scanned = True
            QtCore.QTimer.singleShot(50, self.scan)

    def scan(self, force=False):
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return
        self.lib.roots = [os.path.abspath(r) for r in self._roots()]
        recent = as_list(settings().value("recent", []))
        lib = self.lib
        self.scan_state.setText("Looking for surveys…")
        w = Worker(lambda prog: lib.scan(extra=recent, progress=lambda v: prog(v)), self)
        w.progress.connect(lambda v, _t: self.scan_state.setText(f"Looking for surveys… {v}%"))
        w.done.connect(self._scanned_ok)
        w.failed.connect(lambda msg: self.scan_state.setText(f"Could not read the library: {msg}"))
        self._scan_worker = w
        w.start()

    def _auto_rescan(self):
        if self._scanned:
            self.scan()

    def _scanned_ok(self, _surveys):
        if self._rescan:
            self._rescan = False
            QtCore.QTimer.singleShot(0, self.scan)
        n = len(self.lib.surveys)
        roots = self.lib.roots
        self.scan_state.setText(f"{n:,} survey{'s' * (n != 1)} · {len(roots)} library folder"
                                f"{'s' * (len(roots) != 1)}")
        self.scan_state.setToolTip("\n".join(roots))
        sig = (tuple(roots), tuple(sorted((os.path.normcase(s_.path), s_.mtime) for s_ in self.lib.surveys)),
               tuple(sorted(repr(pl) for pl in getattr(self.lib, "places", []) or [])))
        if sig == self._lib_sig:
            return                       # nothing changed anywhere (the tree is left as it is)
        self._lib_sig = sig
        self._fill_tree()
        self.refresh_stages()

    def refresh_stages(self):
        """The Status and Reports pages read the library: tell them it changed."""
        pages = getattr(self.window(), "pages", {}) or {}
        for k in ("status", "reports"):
            pg = pages.get(k)
            if pg is not None and pg.isVisible():
                pg.refresh()

    def _hub_status(self, text: str):
        """Show the library link's problems (not its routine news) under the title."""
        from .hub_link import hub_link
        bad = bool(text) and hub_link().mirror is None and hub_link().client is None
        self.hub_note.setText(text + "  (Projects folder… › Check the connection)" if bad else "")
        self.hub_note.setVisible(bad)

    def note_saved(self, path: str):
        """A project was saved: update its entry (and show it if it is new)."""
        if not path:
            return
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._rescan = True          # the running scan may have read it already
            return
        try:
            self.lib.refresh_one(path)
        except Exception:  # noqa: BLE001
            return
        self._fill_tree()
        self.refresh_stages()

    def choose_projects_folder(self):
        """The projects library: shared from the processing server, or a folder of this computer's own."""
        from .library_sync import SharedLibraryDialog, library_sync
        from .server_panel import server_mode
        roots = library_roots()
        dlg = SharedLibraryDialog(roots, server_mode(), self)
        if dlg.exec() != QtWidgets.QDialog.Accepted or not dlg.chosen:
            self.scan(force=True)
            return
        d = dlg.chosen
        set_library_roots([d] + [r for r in roots if not _same(r, d)])     # (the others stay listed until copied up)
        self.scan(force=True)
        library_sync().run()
        self.state.status.emit(f"New surveys are saved in {d}")

    def go_back(self):
        """One level up: survey -> its site, site -> its customer's sites, customer -> all customers."""
        key = self._selected_key
        if not key:
            return
        if key[0] == "survey":
            info = self._info(key[1])
            if info is not None:
                self._select_site(info.customer_label, info.site_label)
                return
        if key[0] == "section":
            self._select_site(key[1], key[2])
            return
        if key[0] == "site":
            self._select_key(("customer", self._customer_name(key[1])))
            return
        self._crumb("lib:")

    def edit_roots(self):
        d = LibraryFoldersDialog(library_roots(), self)
        if d.exec() == QtWidgets.QDialog.Accepted:
            set_library_roots(d.roots())
            self.scan(force=True)

    # ---------------------------------------------------------------- tree
    def _headers(self):
        u = display_units()
        return ["Customer / site / survey", "Date", "Photos", "Piles", u.volume, u.mass]

    def _key(self, item) -> tuple | None:
        v = item.data(0, ROLE) if item is not None else None
        return tuple(v) if v is not None else None

    def _fill_tree(self):
        self.tree.setUpdatesEnabled(False)        # the new list appears in one go, not cleared then filled
        try:
            self._fill_tree_now()
        finally:
            self.tree.setUpdatesEnabled(True)

    def _fill_tree_now(self):
        u = display_units()
        t = self.tree
        expanded = set()
        it = QtWidgets.QTreeWidgetItemIterator(t)
        while it.value():
            if it.value().isExpanded():
                expanded.add(self._key(it.value()))
            it += 1
        sel = self._key(t.currentItem()) if t.currentItem() else self._selected_key
        self._shown = None
        t.blockSignals(True)
        t.clear()
        t.setColumnCount(2)
        flt = L.norm(self.search.text())
        open_path_ = self.state.project.path
        bold = QtGui.QFont()
        bold.setBold(True)
        dim = QtGui.QColor(T["ink2"])
        icons = {k: nav_icon(k, T["ink2"]) for k in ("customer", "site", "survey", "section")}
        groups = self.lib.groups()
        first = len(groups) <= 3 and not expanded
        restore = None

        def row(parent, text, detail, key, icon, tip=""):
            it = QtWidgets.QTreeWidgetItem([text, detail])
            it.setData(0, ROLE, key)
            it.setIcon(0, icons[icon])
            it.setForeground(1, dim)
            it.setTextAlignment(1, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            if tip:
                it.setToolTip(0, tip)
                it.setToolTip(1, tip)
            (parent.addChild if parent is not None else t.addTopLevelItem)(it)
            return it

        for c in groups:
            sites = []
            for g in c.sites:
                match_c = not flt or flt in L.norm(c.name) or flt in L.norm(g.site)
                surveys = g.surveys if match_c else [s for s in g.surveys if flt in s.date or flt in L.norm(
                    month_label(s.date))]
                if surveys or not flt or match_c:
                    sites.append((g, surveys))
            if not sites and (flt and flt not in L.norm(c.name)):
                continue
            n_s = sum(len(s) for _, s in sites)
            ci = row(None, c.name, f"{len(sites)} site{'s' * (len(sites) != 1)}" if sites else "no sites yet", ("customer", c.name), "customer",
                     f"{len(sites)} sites · {n_s} surveys")
            ci.setFont(0, bold)
            for g, surveys in sites:
                last, m = g.latest, g.measured
                tip = f"{len(g.surveys)} surveys · latest {last.date}" if last else "No surveys yet"
                if m is not None:
                    tip += f"\n{len(m.piles)} piles · {u.volume_from_m3(m.total_m3):,.0f} {u.volume} · " \
                           f"{u.mass_from_kg(m.total_kg):,.0f} {u.mass}"
                    if m is not last:
                        tip += f" (from {m.date}; {last.date} has no piles yet)"
                si = row(ci, g.site, f"{len(g.surveys)} survey{'s' * (len(g.surveys) != 1)}" if g.surveys
                         else "no surveys yet", ("site", c.name, g.site), "site", tip)
                for sec in L.SECTIONS:
                    in_sec = [x for x in surveys if x.section_label == sec]
                    if flt and not in_sec:
                        continue
                    xi = row(si, sec, str(len(in_sec)) if in_sec else "", ("section", c.name, g.site, sec), "section")
                    if (self._key(xi) in expanded) or flt or (sec == L.DEFAULT_SECTION and in_sec
                                                               and self._key(si) not in expanded and first):
                        xi.setExpanded(True)
                    if sel and sel == self._key(xi):
                        restore = xi
                    for s in in_sec:
                        detail = f"{len(s.piles)} pile{'s' * (len(s.piles) != 1)}" if s.piles else "no piles yet"
                        tip = f"Flown {s.date}"
                        if s.piles:
                            tip += f" · {u.volume_from_m3(s.total_m3):,.0f} {u.volume} · {u.mass_from_kg(s.total_kg):,.0f} {u.mass}"
                        if s.n_images:
                            tip += f" · {s.n_images:,} photos"
                        tip += "\n" + s.path + (f"\n{s.error}" if s.error else "")
                        vi = row(xi, month_label(s.date), detail, ("survey", s.path), "survey", tip)
                        if s.error:
                            vi.setForeground(0, QtGui.QColor(T["warn_text"]))
                        if _same(s.path, open_path_):
                            vi.setFont(0, bold)
                            vi.setText(1, "open now")
                            vi.setForeground(1, QtGui.QColor(T["accent_text"]))
                        if sel and ("survey", s.path) == sel:
                            restore = vi
                if (self._key(si) in expanded) or flt or first:
                    si.setExpanded(True)
                if sel and sel == self._key(si):
                    restore = si
            if self._key(ci) in expanded or first or flt:
                ci.setExpanded(True)
            if sel and sel == self._key(ci):
                restore = ci
        self._fill_customers()
        hh = t.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        t.blockSignals(False)
        if restore is not None:
            t.blockSignals(True)
            t.setCurrentItem(restore)
            t.blockSignals(False)
            self._selection_changed()
        elif t.topLevelItemCount() == 0 and flt:
            clear_layout(self.dl)
            self._title("Nothing found", f"No customer, site or survey date matches '{self.search.text()}'.")
            self.dl.addStretch(1)
        elif t.topLevelItemCount() == 0:
            self._show_empty()
        else:
            self._show_overview()

    def _expanded(self, item):
        key = self._key(item)
        if not key or key[0] != "survey" or item.childCount() != 1 or self._key(item.child(0)) != ("placeholder",):
            return
        item.takeChild(0)
        info = self._info(key[1])
        if info is None:
            return
        files = L.survey_files(info)
        if not files:
            ch = QtWidgets.QTreeWidgetItem(["No photos, point cloud or reports yet"])
            ch.setForeground(0, QtGui.QColor(T['ink2']))
            ch.setData(0, ROLE, ("none",))
            item.addChild(ch)
            ch.setFirstColumnSpanned(True)
        for kind, label, path, detail, exists in files:
            text = f"{KIND_ICON.get(kind, '')}  {label}" + (f"   ·   {detail}" if detail and kind != "report" else "")
            ch = QtWidgets.QTreeWidgetItem([text, "", "", "", "", ""])
            ch.setData(0, ROLE, ("file", kind, path, info.path))
            ch.setToolTip(0, path + ("" if exists else "\n(not found - moved or deleted?)"))
            if not exists:
                ch.setForeground(0, QtGui.QColor(T["disabled"]))
            item.addChild(ch)
            ch.setFirstColumnSpanned(True)          # file names use the whole row

    def _info(self, path) -> L.SurveyInfo | None:
        return next((s for s in self.lib.surveys if _same(s.path, path)), None)

    def _site(self, customer, site) -> L.SiteGroup | None:
        for c in self.lib.groups():
            if L.norm(c.name) == L.norm(customer):
                for g in c.sites:
                    if L.norm(g.site) == L.norm(site):
                        return g
        return None

    def _customer(self, name) -> L.CustomerGroup | None:
        return next((c for c in self.lib.groups() if L.norm(c.name) == L.norm(name)), None)

    def _mark_open(self):
        if self._scanned and self.lib.surveys:
            self._fill_tree()

    # -------------------------------------------------------------- actions
    def _selection_changed(self):
        key = self._key(self.tree.currentItem())
        self._selected_key = key
        self._sync_customer(key)
        if not key:
            return
        if key[0] == "customer":
            self._show_customer(key[1])
        elif key[0] == "site":
            self._show_site(key[1], key[2])
        elif key[0] == "section":
            self._show_section(key[1], key[2], key[3])
        elif key[0] == "survey":
            self._show_survey(key[1])
        elif key[0] == "file":
            self._show_survey(key[3])

    def _double_clicked(self, item, _col):
        key = self._key(item)
        if not key:
            return
        if key[0] == "survey":
            self.open_survey(key[1])
        elif key[0] == "file":
            self._open_file(key[1], key[2], key[3])

    def _open_file(self, kind, path, survey):
        if kind == "cloud":
            self.open_survey(survey, "piles", cloud=True)
        elif kind == "photos":
            open_path(path)
        elif kind in ("dsm", "ortho"):
            self.open_survey(survey, "piles")
        elif os.path.exists(path):
            open_path(path)

    def _tree_menu(self, pos):
        self._key_menu(self._key(self.tree.itemAt(pos)), self.tree.viewport().mapToGlobal(pos))

    def _key_menu(self, key, gpos):
        m = QtWidgets.QMenu(self)
        if not key:                                   # an empty part of the page
            m.addAction("New customer…", self.add_customer)
            m.exec(gpos)
            return
        if key[0] == "section":
            cust, site, sec = key[1], key[2], key[3]
            m.addAction(f"New survey in {sec}…", lambda: self.start_survey(cust, site, sec))
            m.addSeparator()
            m.addAction("Open folder", lambda: self._open_section_folder(cust, site, sec))
            m.addSeparator()
            m.addAction(f"Delete {sec}…", lambda: self.delete_item(key))
        elif key[0] == "survey":
            info = self._info(key[1])
            m.addAction("Open survey", lambda: self.open_survey(key[1]))
            m.addAction("Open in 3D", lambda: self.open_survey(key[1], "piles", view3d=True))
            m.addAction("Open folder", lambda: open_path(os.path.dirname(key[1])))
            info_ = self._info(key[1])
            choices = self._reprocess_choices(info_) if info_ is not None and self._servers() else []
            if choices:
                sub = m.addMenu("Process again at")
                for preset, label in choices:
                    sub.addAction(label, lambda pr=preset, p_=key[1]: self.reprocess(p_, pr))
            if info_ is not None and self._can_get_results(info_):
                m.addAction("Get results from server", lambda p_=key[1]: self.get_results(p_))
            if info is not None:
                m.addAction("History…", lambda: HistoryDialog(info, self).exec())
            reps = G.report_files(key[1])
            if reps:
                m.addSeparator()
                for f in reps[:8]:
                    m.addAction(nav_icon("report", T["ink2"]), f"Open report: {os.path.basename(f)}",
                                lambda f=f: open_path(f))
                m.addAction("Open report folder", lambda: open_path(G.report_dir(key[1])))
                sent = G.is_sent(key[1])
                m.addAction("Mark report as not sent" if sent else "Mark report as sent",
                            lambda: (G.mark_sent(key[1], not sent), self._fill_tree(), self.refresh_stages()))
            m.addSeparator()
            m.addAction("Delete survey…", lambda: self.delete_item(key))
        elif key[0] == "site":
            g = self._site(key[1], key[2])
            if g is not None:
                if g.latest is not None:
                    m.addAction("Open latest survey", lambda: self.open_survey(g.latest.path))
                m.addAction("New survey…", lambda: self.start_survey(g.customer, g.site))
                m.addAction("Open site folder", lambda: open_path(self._site_folder(g)))
                m.addSeparator()
                m.addAction("Delete site…", lambda: self.delete_item(key))
        elif key[0] == "customer":
            m.addAction("Add a site…", lambda: self.add_site(key[1]))
            m.addAction("New survey…", lambda: self.start_survey(key[1]))
            m.addSeparator()
            m.addAction("Delete customer…", lambda: self.delete_item(key))
        elif key[0] == "file":
            kind, path, survey = key[1], key[2], key[3]
            if kind == "cloud":
                m.addAction("View in 3D", lambda: self._open_file(kind, path, survey))
            elif kind == "photos":
                m.addAction("Open photo folder", lambda: open_path(path))
            else:
                m.addAction("Open", lambda: self._open_file(kind, path, survey))
            m.addAction("Show in folder", lambda: open_path(os.path.dirname(path) if os.path.isfile(path) else path))
        m.exec(gpos)

    def start_survey(self, customer="", site="", section=""):
        """A new survey: opens Photos & processing with the customer, site and section filled in."""
        win = self.window()
        if not hasattr(win, "new_project"):
            return
        before = self.state.project
        win.new_project()
        p = self.state.project
        if p is before:                           # kept the open survey (Cancel)
            return
        p.report.customer, p.report.site = customer, site
        p.report.section = section or L.DEFAULT_SECTION
        self.state.detailsChanged.emit()

    def _site_folder(self, g: L.SiteGroup) -> str:
        """The site's own folder. A survey saved inside another site's folder (its site comes from the
        name saved in it) must not make this open that other site: then the site's proper folder is used."""
        d = self._site_folder_guess(g)
        if not d or L.norm(os.path.basename(d)) == L.norm(L.folder_name(g.site, "Site")):
            return d
        roots = self._roots()
        root = next((r for r in roots if g.latest and _inside(g.latest.folder, r)), roots[0] if roots else "")
        if not root:
            return d
        proper = L.site_dir(root, g.customer, g.site)
        os.makedirs(proper, exist_ok=True)
        return proper

    @staticmethod
    def _site_folder_guess(g: L.SiteGroup) -> str:
        if g.folder:
            return g.folder
        folders = [s.folder for s in g.surveys]
        try:
            common = os.path.commonpath(folders)
        except ValueError:
            common = ""
        if len(folders) == 1 or not common or os.path.dirname(common) == common:
            common = os.path.dirname(g.latest.folder)
        while L.section_of(os.path.basename(common)) and os.path.dirname(common) != common:
            common = os.path.dirname(common)            # <site>/<section>/<date>: the site's folder
        return common

    # -------------------------------------------------------------- details
    # ------------------------------------------------------- customer list
    def _fill_customers(self):
        cl = self.custlist
        cl.blockSignals(True)
        cl.clear()
        icon = nav_icon("customer", T["ink2"])
        for i in range(self.tree.topLevelItemCount()):
            ti = self.tree.topLevelItem(i)
            key = self._key(ti)
            it = QtWidgets.QListWidgetItem(icon, ti.text(0))
            it.setData(ROLE, key)
            it.setToolTip(ti.toolTip(0))
            cl.addItem(it)
        cl.blockSignals(False)
        self._sync_customer(self._selected_key)

    def _sync_customer(self, key):
        cl = self.custlist
        cl.blockSignals(True)
        cl.setCurrentRow(-1)
        cl.clearSelection()
        if key:
            want = self._customer_name(key[1]) if key[0] in ("customer", "site", "section") else None
            if key[0] == "survey":
                info = self._info(key[1])
                want = self._customer_name(info.customer_label) if info else None
            for r in range(cl.count()):
                ck = cl.item(r).data(ROLE)
                if ck and want and L.norm(ck[1]) == L.norm(want):
                    cl.setCurrentRow(r)
                    break
        cl.blockSignals(False)

    def _cust_clicked(self, item):
        key = item.data(ROLE) if item is not None else None
        if key:
            self._select_key(tuple(key))

    def _cust_menu(self, pos):
        it = self.custlist.itemAt(pos)
        self._key_menu(tuple(it.data(ROLE)) if it is not None else None, self.custlist.viewport().mapToGlobal(pos))

    # ---------------------------------------------------------------- tiles
    def _tile(self, title, lines, on_click, key=None, icon="", accent=False):
        """A rounded card that opens what it stands for (right-click: its actions)."""
        b = QtWidgets.QPushButton()
        b.setObjectName("tile")
        b.setCursor(QtCore.Qt.PointingHandCursor)
        lay = QtWidgets.QVBoxLayout(b)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(2)
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(8)
        if icon:
            ic = QtWidgets.QLabel()
            ic.setPixmap(nav_icon(icon, T["accent_text"]).pixmap(20, 20))
            head.addWidget(ic)
        t = QtWidgets.QLabel(title)
        t.setStyleSheet("font-weight:600; font-size:15px; background:transparent")
        head.addWidget(t, 1)
        lay.addLayout(head)
        for ln in lines:
            m = muted(ln)
            m.setStyleSheet("background:transparent")
            lay.addWidget(m)
        for w in b.findChildren(QtWidgets.QLabel):
            w.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        b.setMinimumHeight(62 + 18 * len(lines))
        b.setStyleSheet(f"QPushButton#tile {{ text-align:left; background:{T['surface']}; border:1px solid "
                        f"{T['accent'] if accent else T['border']}; border-radius:14px; padding:0; }}"
                        f"QPushButton#tile:hover {{ border-color:{T['accent']}; background:{T['surface2']}; }}")
        b.clicked.connect(on_click)
        if key is not None:
            b.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos, k=key, w=b: self._key_menu(k, w.mapToGlobal(pos)))
        return b

    def _grid(self, tiles, cols=3):
        g = QtWidgets.QGridLayout()
        g.setSpacing(12)
        for i, w in enumerate(tiles):
            g.addWidget(w, i // cols, i % cols)
        for c in range(cols):
            g.setColumnStretch(c, 1)
        self.dl.addLayout(g)

    def _select_key(self, key) -> bool:
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            if self._key(it.value()) == key:
                p = it.value().parent()
                while p is not None:
                    p.setExpanded(True)
                    p = p.parent()
                self.tree.setCurrentItem(it.value())
                self.tree.scrollToItem(it.value())
                return True
            it += 1
        return False

    def _select_section(self, customer, site, section):
        g = self._site(customer, site)
        if g is not None:
            self._select_key(("section", self._customer_name(customer), g.site, section))

    def _customer_name(self, name) -> str:
        c = self._customer(name)
        return c.name if c else name

    def _section_folder(self, customer, site, section) -> str:
        g = self._site(customer, site)
        if g is not None:
            for s in g.in_section(section):
                f = os.path.dirname(s.folder)
                if (L.section_of(os.path.basename(f)) == section and L.norm(os.path.basename(os.path.dirname(f)))
                        == L.norm(L.folder_name(g.site, "Site"))):
                    return f
            if g.surveys or g.folder:
                d = os.path.join(self._site_folder(g), section)
                return d
        roots = self._roots()
        return os.path.join(L.site_dir(roots[0], customer, site), section) if roots else ""

    def _open_section_folder(self, customer, site, section):
        d = self._section_folder(customer, site, section)
        if d:
            os.makedirs(d, exist_ok=True)
            open_path(d)

    def _show_section(self, customer, site, section):
        g = self._site(customer, site)
        if g is None:
            return
        clear_layout(self.dl)
        self._shown = ("section", customer, site, section)
        self._cmp_token += 1
        u = display_units()
        lst = g.in_section(section)
        self._crumbs(g.customer, g.site)
        self._title(section, f"{len(lst)} survey{'s' * (len(lst) != 1)}" if lst else "No surveys yet")
        self._buttons(("Open folder", lambda: self._open_section_folder(g.customer, g.site, section), False))
        if not lst:
            self.dl.addWidget(muted(f"Nothing in {section} yet. Surveys are added on the Photos & processing page."))
        box = QtWidgets.QGroupBox("Surveys")
        sl = QtWidgets.QVBoxLayout(box)
        for s in lst:
            what_ = (f"{len(s.piles)} pile{'s' * (len(s.piles) != 1)}  ·  {u.fmt_volume(s.total_m3)}" if s.piles
                     else (f"{s.n_images:,} photos" if s.n_images else "no data yet"))
            b = QtWidgets.QPushButton(f"{month_label(s.date)}  ·  {s.date}  ·  {what_}")
            b.setStyleSheet("text-align:left")
            b.clicked.connect(lambda _=False, p=s.path: self._select_path(p))
            sl.addWidget(b)
        if lst:
            self.dl.addWidget(box)
        self.dl.addStretch(1)

    # ------------------------------------------------- customers, sites, delete
    def _ask_name(self, title, label, existing=()) -> str:
        d = QtWidgets.QInputDialog(self)
        d.setWindowTitle(title)
        d.setLabelText(label)
        d.setInputMode(QtWidgets.QInputDialog.TextInput)
        d.resize(420, 120)
        while d.exec() == QtWidgets.QDialog.Accepted:
            name = d.textValue().strip()
            if not name:
                continue
            if any(L.norm(name) == L.norm(x) for x in existing):
                QtWidgets.QMessageBox.information(self, title, f"'{name}' is already there.")
                continue
            return name
        return ""

    def _library_root(self) -> str:
        roots = self._roots()
        return save_root() if roots else L.default_root()

    def add_customer(self):
        name = self._ask_name("New customer", "Customer name:", self.lib.customers())
        if not name:
            return
        try:
            folder = L.add_customer(self._library_root(), name)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "New customer", f"Could not make the folder:\n{exc}")
            return
        self.lib.places.append((name, "", folder))
        self._fill_tree()
        self._select_key(("customer", name))
        if QtWidgets.QMessageBox.question(self, "New customer", f"Add a site for {name} now?") == \
                QtWidgets.QMessageBox.Yes:
            self.add_site(name)

    def add_site(self, customer):
        name = self._ask_name(f"New site for {customer}", "Site name:", self.lib.sites_of(customer))
        if not name:
            return
        try:
            folder = L.add_site(self._library_root(), customer, name)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "New site", f"Could not make the folder:\n{exc}")
            return
        self.lib.places.append((customer, name, folder))
        self._fill_tree()
        self._select_key(("site", self._customer_name(customer), name))

    def _folders_of(self, key) -> tuple[list[str], list]:
        """The folders a tree entry stands for, and the surveys in them."""
        if key[0] == "survey":
            info = self._info(key[1])
            return ([info.folder] if info else []), ([info] if info else [])
        if key[0] == "section":
            g = self._site(key[1], key[2])
            lst = g.in_section(key[3]) if g else []
            folders = {os.path.dirname(s.folder) if L.section_of(os.path.basename(os.path.dirname(s.folder)))
                       else s.folder for s in lst}
            d = self._section_folder(key[1], key[2], key[3])
            if d and os.path.isdir(d):
                folders.add(d)
            return sorted(folders), lst
        if key[0] == "site":
            g = self._site(key[1], key[2])
            if g is None:
                return [], []
            return [self._site_folder(g)], list(g.surveys)
        c = self._customer(key[1])
        if c is None:
            return [], []
        folders = {c.folder} if c.folder else set()
        surveys = [s for g in c.sites for s in g.surveys]
        for g in c.sites:
            sf = self._site_folder(g)
            parent = os.path.dirname(sf)
            if L.norm(os.path.basename(parent)) == L.norm(c.name):
                folders.add(parent)
            else:
                folders.add(sf)
        return sorted(f for f in folders if f), surveys

    def delete_item(self, key):
        """Delete a customer, site, section or survey from this computer, after a typed code."""
        what = {"customer": "customer", "site": "site", "section": "section", "survey": "survey"}[key[0]]
        folders, surveys = self._folders_of(key)
        roots = self._roots()
        folders = [f for f in folders if f and os.path.isdir(f) and L.inside(f, roots)]

        def under(path):
            n = os.path.normcase(os.path.abspath(path))
            return any(n.startswith(os.path.normcase(f) + os.sep) for f in folders)

        # surveys saved outside the projects folder: only their own files
        loose = []
        for sv in surveys:
            if not under(sv.path):
                loose += L.survey_targets(sv.path)
        targets = folders + loose
        if not targets:
            QtWidgets.QMessageBox.information(self, f"Delete {what}", "There is nothing on the disk to delete.")
            return
        open_p = self.state.project.path
        if open_p and (under(open_p) or any(_same(open_p, sv.path) for sv in surveys)):
            QtWidgets.QMessageBox.information(self, f"Delete {what}", "The survey open now is in there. Open "
                                              "another survey (or File ▸ New) first, then delete it.")
            return
        if key[0] == "customer":
            name = key[1]
        elif key[0] == "site":
            name = key[2]
        elif key[0] == "section":
            name = f"{key[2]} › {key[3]}"
        else:
            name = f"{surveys[0].site_label} › {month_label(surveys[0].date)}" if surveys else ""
        n = len(surveys)
        d = ConfirmDeleteDialog(what, name, n, targets, self)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return

        errors = []
        for f in folders:
            try:
                L.delete_folder(f, roots)                 # from the disk, for good
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{f}: {exc}")
            self.lib.forget_under(f)
        errors += L.delete_paths(loose)
        gone = {os.path.normcase(os.path.abspath(sv.path)) for sv in surveys}
        self.lib.surveys = [sv for sv in self.lib.surveys if os.path.normcase(sv.path) not in gone]
        if key[0] == "customer":
            self.lib.places = [pl for pl in self.lib.places if L.norm(pl[0]) != L.norm(key[1])]
        elif key[0] == "site":
            self.lib.places = [pl for pl in self.lib.places
                               if not (L.norm(pl[0]) == L.norm(key[1]) and L.norm(pl[1]) == L.norm(key[2]))]
        batch = (getattr(self.window(), "pages", {}) or {}).get("batch")
        if batch is not None:                    # off the queue and the Status page too, on every computer
            try:
                batch.forget_surveys(paths=[sv.path for sv in surveys], folders=folders)
            except Exception:  # noqa: BLE001
                pass
        recent = [r for r in as_list(settings().value("recent", []))
                  if not under(r) and os.path.normcase(os.path.abspath(r)) not in gone]
        settings().setValue("recent", recent)
        self._selected_key = None
        self._fill_tree()
        if errors:
            QtWidgets.QMessageBox.warning(self, f"Delete {what}", "Some files could not be deleted:\n\n"
                                          + "\n".join(errors))
        else:
            self.state.status.emit(f"Deleted {what} '{name}' from this computer")
        self.scan(force=True)

    def _crumbs(self, customer="", site="", section=""):
        """'Library › Customer › Site' above the title, each part a link back up."""
        from html import escape
        from urllib.parse import quote
        a = f"color:{T['accent_text']}; text-decoration:none"
        parts = [f"<a href='lib:' style='{a}'>All customers</a>"]
        if customer:
            parts.append(f"<a href='c:{quote(customer)}' style='{a}'>{escape(customer)}</a>")
        if site:
            parts.append(f"<a href='s:{quote(customer)}|{quote(site)}' style='{a}'>{escape(site)}</a>")
        if section:
            parts.append(f"<a href='x:{quote(customer)}|{quote(site)}|{quote(section)}' style='{a}'>"
                         f"{escape(section)}</a>")
        lab = QtWidgets.QLabel(f"  <span style='color:{T['ink2']}'>›</span>  ".join(parts))
        lab.setTextFormat(QtCore.Qt.RichText)
        lab.linkActivated.connect(self._crumb)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(10)
        back = QtWidgets.QPushButton("←  Back")
        back.setObjectName("backbtn")
        back.setToolTip("Back one level (Alt+Left)")
        back.setCursor(QtCore.Qt.PointingHandCursor)
        back.clicked.connect(self.go_back)
        self.back_btn = back
        row.addWidget(back)
        row.addWidget(lab)
        row.addStretch(1)
        self.dl.addLayout(row)

    def _crumb(self, link):
        from urllib.parse import unquote
        kind, _, rest = link.partition(":")
        if kind == "lib":
            self.tree.clearSelection()
            self.tree.setCurrentItem(None)
            self._selected_key = None
            self._show_overview()
        elif kind == "c":
            name = unquote(rest)
            it = QtWidgets.QTreeWidgetItemIterator(self.tree)
            while it.value():
                if self._key(it.value()) == ("customer", name):
                    self.tree.setCurrentItem(it.value())
                    return
                it += 1
        elif kind == "s":
            c, _, site = rest.partition("|")
            self._select_site(unquote(c), unquote(site))
        elif kind == "x":
            c, site, _sec = (unquote(x) for x in rest.split("|"))
            self._select_site(c, site)

    def _title(self, text, sub=""):
        self.dl.addWidget(h1(text))
        if sub:
            lab = muted(sub)
            lab.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            self.dl.addWidget(lab)

    def _buttons(self, *specs):
        row = QtWidgets.QHBoxLayout()
        for text, fn, primary in specs:
            b = QtWidgets.QPushButton(text)
            if primary:
                b.setObjectName("primary")
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        self.dl.addLayout(row)

    def _cards(self, items):
        row = QtWidgets.QHBoxLayout()
        labels = []
        for title, value in items:
            fr, lab = card(title, value)
            row.addWidget(fr)
            labels.append(lab)
        self.dl.addLayout(row)
        return labels

    def _show_empty(self):
        clear_layout(self.dl)
        self._shown = ("empty",)
        self._cmp_token += 1
        roots = self.lib.roots or library_roots()
        self._title("No surveys yet")
        self.dl.addWidget(muted(
            "Start on the <b>Photos & processing</b> page: add the flight's photos and pick the customer, site, "
            "section and date. Each survey is saved in your projects folder as <b>Customer › Site › Section › "
            "date</b>:<br><br>" + "<br>".join(roots[:1]) + "<br><br>Choose another folder with <b>Projects "
            "folder…</b>."))
        self.dl.addStretch(1)

    def _show_overview(self):
        clear_layout(self.dl)
        self._shown = ("overview",)
        self._cmp_token += 1
        groups = self.lib.groups()
        n_sites = sum(len(c.sites) for c in groups)
        self._title("Customers", f"{len(groups)} customer{'s' * (len(groups) != 1)} · {n_sites} sites · "
                                 f"{len(self.lib.surveys)} surveys")
        tiles = []
        for c in groups:
            n = len(c.sites)
            tiles.append(self._tile(c.name, [f"{n} site{'s' * (n != 1)} · {c.n_surveys} survey"
                                             f"{'s' * (c.n_surveys != 1)}" if n else "No sites yet"],
                                    lambda _=False, k=("customer", c.name): self._select_key(k),
                                    ("customer", c.name), "customer"))
        self._grid(tiles)
        self.dl.addStretch(1)

    def _select_path(self, path):
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            if self._key(it.value()) == ("survey", path):
                self.tree.setCurrentItem(it.value())
                self.tree.scrollToItem(it.value())
                return
            it += 1

    def _show_customer(self, name):
        c = self._customer(name)
        if c is None:
            return
        clear_layout(self.dl)
        self._shown = ("customer", name)
        self._cmp_token += 1
        u = display_units()
        self._crumbs()
        self._title(c.name, f"{len(c.sites)} site{'s' * (len(c.sites) != 1)} · {c.n_surveys} surveys")
        self._buttons(("＋  Add a site", lambda: self.add_site(c.name), True),
                      ("Delete customer…", lambda: self.delete_item(("customer", c.name)), False))
        tiles = []
        for g in c.sites:
            lines = []
            if g.latest is not None:
                lines.append(f"{len(g.surveys)} survey{'s' * (len(g.surveys) != 1)} · latest {g.latest.date}")
                m = g.measured
                if m is not None:
                    lines.append(f"{len(m.piles)} piles · {u.fmt_volume(m.total_m3)}")
            else:
                lines.append("No surveys yet")
            tiles.append(self._tile(g.site, lines, lambda _=False, s_=g.site: self._select_site(c.name, s_),
                                    ("site", c.name, g.site), "site"))
        if not tiles:
            self.dl.addWidget(muted("No sites yet: add one with <b>Add a site</b>."))
        self._grid(tiles)
        self.dl.addStretch(1)

    def _select_site(self, customer, site):
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            k = self._key(it.value())
            if k and k[0] == "site" and L.norm(k[1]) == L.norm(customer) and L.norm(k[2]) == L.norm(site):
                it.value().setExpanded(True)
                self.tree.setCurrentItem(it.value())
                return
            it += 1

    def _show_site(self, customer, site):
        g = self._site(customer, site)
        if g is None:
            return
        clear_layout(self.dl)
        self._shown = ("site", customer, site)
        self._cmp_token += 1
        u = display_units()
        last = g.latest
        self._crumbs(g.customer)
        self._title(g.site, (f"{len(g.surveys)} survey{'s' * (len(g.surveys) != 1)} · latest {last.date}")
                    if last else "No surveys yet")
        piles = g.in_section(L.DEFAULT_SECTION)
        btns = [("Open site folder", lambda: open_path(self._site_folder(g)), False),
                ("Delete site…", lambda: self.delete_item(("site", g.customer, g.site)), False)]
        if last:
            btns.insert(0, ("Open latest survey", lambda: self.open_survey(last.path), False))
        self._buttons(*btns)
        for sec in L.SECTIONS:
            self.dl.addWidget(self._section_card(g, sec, u))
        if any(x.piles for x in piles):
            self._pile_history(g, piles, u)
        self.dl.addStretch(1)

    def _section_card(self, g, sec, u):
        """One section of a site: its name, then each survey's date (click one to open it)."""
        lst = g.in_section(sec)
        fr = QtWidgets.QFrame()
        fr.setObjectName("seccard")
        fr.setStyleSheet(f"QFrame#seccard {{ background:{T['surface']}; border:1px solid {T['border']}; "
                         f"border-radius:14px; }} QFrame#seccard QLabel {{ background:transparent; }}")
        fr.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        key = ("section", g.customer, g.site, sec)
        fr.customContextMenuRequested.connect(lambda pos: self._key_menu(key, fr.mapToGlobal(pos)))
        lay = QtWidgets.QVBoxLayout(fr)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        head = QtWidgets.QHBoxLayout()
        ic = QtWidgets.QLabel()
        ic.setPixmap(nav_icon("section", T["accent_text"]).pixmap(20, 20))
        head.addWidget(ic)
        t = QtWidgets.QLabel(sec)
        t.setStyleSheet("font-weight:600; font-size:15px")
        head.addWidget(t)
        head.addWidget(muted(f"{len(lst)} survey{'s' * (len(lst) != 1)}" if lst else "none yet"))
        head.addStretch(1)
        lay.addLayout(head)
        q_ = getattr(self.batch(), "q", None)
        jobs_ = G.jobs_by_path(q_)
        if lst:
            flow = QtWidgets.QGridLayout()
            flow.setSpacing(8)
            for i, s_ in enumerate(lst):
                what_ = (f"{len(s_.piles)} pile{'s' * (len(s_.piles) != 1)} · {u.fmt_volume(s_.total_m3)}"
                         if s_.piles else (f"{s_.n_images:,} photos" if s_.n_images else "no data yet"))
                b = ClickCard()
                b.setObjectName("datechip")
                b.setCursor(QtCore.Qt.PointingHandCursor)
                b.setToolTip(s_.path)
                bl_ = QtWidgets.QVBoxLayout(b)
                bl_.setContentsMargins(12, 8, 12, 9)
                bl_.setSpacing(2)
                t_ = QtWidgets.QLabel(month_label(s_.date))
                t_.setStyleSheet("font-weight:600; background:transparent")
                bl_.addWidget(t_)
                now_ = "  ·  open now" if _same(s_.path, self.state.project.path) else ""
                m_ = muted(f"{s_.date}  ·  {what_}{now_}")
                m_.setWordWrap(True)
                bl_.addWidget(m_)
                from .liveboard import board as _board
                st_ = G.stage(s_, G.job_status_for(jobs_, s_.path, _board().notes))
                row_ = QtWidgets.QHBoxLayout()
                row_.addWidget(stage_pill(st_))
                qp_ = quality_pill(s_.quality, "Cloud: ")
                if qp_ is not None:
                    qp_.setToolTip("Point cloud quality\n" + qp_.toolTip())
                    row_.addWidget(qp_)
                if s_.run_s:
                    rt_ = muted(f"⏱ {run_text(s_.run_s)}")
                    rt_.setToolTip("How long the processing took (from sending the photos to the results)")
                    row_.addWidget(rt_)
                reps_ = G.report_files(s_.path)
                if reps_:
                    r_ = muted(f"{len(reps_)} report file{'s' * (len(reps_) != 1)}")
                    r_.setToolTip("Right-click to open a report\n" + "\n".join(os.path.basename(f) for f in reps_))
                    row_.addWidget(r_)
                row_.addStretch(1)
                bl_.addLayout(row_)
                ll_ = last_line(s_)
                if ll_:
                    h_ = muted(ll_)
                    h_.setWordWrap(True)
                    h_.setStyleSheet(h_.styleSheet() + ";font-size:12px")
                    h_.setToolTip("Right-click ▸ History… for every step")
                    bl_.addWidget(h_)
                b.setStyleSheet(f"QFrame#datechip {{ border-radius:10px; "
                                f"background:{T['surface2']}; border:1px solid {T['border']}; }}"
                                f"QFrame#datechip:hover {{ border-color:{T['accent']}; }}"
                                "QFrame#datechip QLabel { border: none; background: transparent; }")
                b.clicked.connect(lambda p_=s_.path: self._select_path(p_))
                b.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
                b.customContextMenuRequested.connect(
                    lambda pos, k=("survey", s_.path), w=b: self._key_menu(k, w.mapToGlobal(pos)))
                flow.addWidget(b, i // 3, i % 3)
            for c in range(3):
                flow.setColumnStretch(c, 1)
            lay.addLayout(flow)
        return fr

    def _pile_history(self, g, piles, u):
        seq, tracks, ref = L.site_history(piles)
        box = QtWidgets.QGroupBox("Piles month by month")
        bl = QtWidgets.QVBoxLayout(box)
        pending = [s for s in piles if not s.piles]
        if pending:
            names = ", ".join(month_label(s.date) for s in pending[:3]) + (" …" if len(pending) > 3 else "")
            note = muted(f"{names} {'has' if len(pending) == 1 else 'have'} no piles yet, so "
                         f"{'it is' if len(pending) == 1 else 'they are'} not in the table. Open the survey: "
                         f"the Stockpiles page finds its piles where the previous survey's were "
                         f"(⟲ From last survey).")
            note.setWordWrap(True)
            bl.addWidget(note)
        if not seq:
            bl.addWidget(muted("No survey of this site has piles yet."))
            bl.addStretch(1)
        else:
            hr = QtWidgets.QHBoxLayout()
            what = QtWidgets.QComboBox()
            what.addItems([f"Volume ({u.volume})", f"Tonnage ({u.mass})"])
            hr.addWidget(what)
            hr.addWidget(muted("Piles are followed from survey to survey (also when they were renamed, split or "
                               "merged). A dash means the pile wasn't there."))
            hr.addStretch(1)
            bl.addLayout(hr)
            tab = QtWidgets.QTableWidget()
            tab.verticalHeader().setVisible(False)
            tab.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            tab.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            bl.addWidget(tab, 1)

            def fill():
                mass = what.currentIndex() == 1
                conv = u.mass_from_kg if mass else u.volume_from_m3
                labels = [short_month(s.date) for s in seq]
                dup = {x for x in labels if labels.count(x) > 1}
                labels = [s.date if lab in dup else lab for s, lab in zip(seq, labels)]
                tab.clear()
                tab.setColumnCount(len(seq) + 3)
                tab.setRowCount(len(tracks) + 1)
                tab.setHorizontalHeaderLabels(["", "Pile"] + labels
                                              + [f"Change vs {labels[ref]}" if ref is not None else "Change"])
                for k, s in enumerate(seq):
                    tab.horizontalHeaderItem(k + 2).setToolTip(f"{s.date}\n{s.path}")
                if ref is not None:
                    tab.horizontalHeaderItem(len(seq) + 2).setToolTip(
                        f"{seq[-1].date} compared with {seq[ref].date}, the survey it follows on from")
                tot = [0.0] * len(seq)
                for r, tr in enumerate(tracks):
                    tab.setItem(r, 0, _swatch(tr.color))
                    name = titem(tr.name)
                    name.setToolTip(tr.material)
                    tab.setItem(r, 1, name)
                    vals = tr.kg if mass else tr.m3
                    for k, v in enumerate(vals):
                        if tr.present[k]:
                            tab.setItem(r, k + 2, nitem(conv(v) if v is not None else None))
                            tot[k] += v or 0.0
                        else:
                            it = titem("–")
                            it.setTextAlignment(QtCore.Qt.AlignCenter)
                            it.setForeground(QtGui.QColor(T["disabled"]))
                            tab.setItem(r, k + 2, it)
                    tab.setItem(r, len(seq) + 2, self._change_item(vals, tr.present, conv, ref))
                r = len(tracks)
                tb = titem("Total")
                f = tb.font()
                f.setBold(True)
                tb.setFont(f)
                tab.setItem(r, 1, tb)
                for k, v in enumerate(tot):
                    it = nitem(conv(v))
                    it.setFont(f)
                    tab.setItem(r, k + 2, it)
                tab.setItem(r, len(seq) + 2, self._change_item(tot, [True] * len(tot), conv, ref))
                hh = tab.horizontalHeader()
                hh.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
                hh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
                tab.setColumnWidth(0, 14)

            what.currentIndexChanged.connect(fill)
            fill()
            tab.setMinimumHeight(min(60 + 26 * (len(tracks) + 1), 520))
        self.dl.addWidget(box, 1)

    @staticmethod
    def _change_item(vals, present, conv, ref=None):
        """The latest survey vs the one it follows on from (index ``ref``; default the one before it)."""
        if len(vals) < 2:
            return titem("")
        r = len(vals) - 2 if ref is None else ref
        a, b = vals[r], vals[-1]
        if not present[-1] and present[r]:
            return titem("✕ gone")
        if present[-1] and not present[r]:
            return titem("✚ new")
        if a is None or b is None or not (present[-1] or present[r]):
            return titem("")
        d = conv(b) - conv(a)
        txt = f"{d:+,.0f}".replace("-", "−")
        if a:
            txt += f" ({fmt_pct((b - a) / a)})"
        it = titem(("▲ " if d > 0 else "▼ " if d < 0 else "") + txt)
        it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        return it

    def _show_survey(self, path):
        info = self._info(path)
        if info is None:
            return
        if self._shown == ("survey", path):
            return                       # e.g. one of its files was selected
        clear_layout(self.dl)
        self._shown = ("survey", path)
        u = display_units()
        g = self._site(info.customer_label, info.site_label)
        self._crumbs(g.customer if g else info.customer_label, g.site if g else info.site_label,
                     info.section_label)
        self._title(month_label(info.date) if info.date else os.path.basename(info.path),
                    f"Flown {info.date or 'date unknown'}")
        self.dl.itemAt(self.dl.count() - 1).widget().setToolTip(info.path)
        if info.error:
            self.dl.addWidget(muted(f"<span style='color:{T['warn_text']}'>{info.error}</span>"))
        btns = [("Open survey", lambda: self.open_survey(info.path), True)]
        from ..core.hub import exists as _have
        if info.cloud_path and _have(info.cloud_path) or info.dsm_path and _have(info.dsm_path):
            btns.append(("Open in 3D", lambda: self.open_survey(info.path, "piles", view3d=True), False))
        btns.append(("Open folder", lambda: open_path(info.folder), False))
        btns.append(("Delete survey…", lambda: self.delete_item(("survey", info.path)), False))
        self._buttons(*btns)
        self._server_status(info)
        labels = self._cards([("Piles", f"{len(info.piles)}"), (f"Volume ({u.volume})",
                              f"{u.volume_from_m3(info.total_m3):,.0f}"),
                              (f"Tonnage ({u.mass})", f"{u.mass_from_kg(info.total_kg):,.0f}"),
                              ("Change since previous", "…")])
        self._change_card = labels[3]
        self._quality_box(info)

        files = QtWidgets.QGroupBox("Flight, point cloud and reports")
        fl = QtWidgets.QGridLayout(files)
        rows = L.survey_files(info)
        if not rows:
            fl.addWidget(muted("Nothing yet. Open the survey to add the flight's photos (Images) or a point cloud "
                               "(Process › Import)."), 0, 0)
        for r, (kind, label, fpath, detail, exists) in enumerate(rows):
            lab = QtWidgets.QLabel(f"{KIND_ICON.get(kind, '')}  {label}")
            det = muted(detail if exists else f"{detail} (not found)")
            det.setToolTip(fpath)
            fl.addWidget(lab, r, 0)
            fl.addWidget(det, r, 1)
            acts = QtWidgets.QHBoxLayout()
            if kind == "cloud":
                b = QtWidgets.QPushButton("View in 3D")
                b.clicked.connect(lambda _=False: self.open_survey(info.path, "piles", cloud=True))
                b.setEnabled(exists)
                acts.addWidget(b)
            if kind == "photos":
                b = QtWidgets.QPushButton("Open folder")
                b.clicked.connect(lambda _=False, p=fpath: open_path(p))
                b.setEnabled(exists)
                acts.addWidget(b)
            elif kind == "report":
                b = QtWidgets.QPushButton("Open")
                b.clicked.connect(lambda _=False, p=fpath: open_path(p))
                b.setEnabled(exists)
                acts.addWidget(b)
            else:
                b = QtWidgets.QPushButton("Show in folder")
                b.clicked.connect(lambda _=False, p=fpath: open_path(os.path.dirname(p)))
                b.setEnabled(exists)
                acts.addWidget(b)
            aw = QtWidgets.QWidget()
            acts.setContentsMargins(0, 0, 0, 0)
            aw.setLayout(acts)
            fl.addWidget(aw, r, 2)
        fl.setColumnStretch(1, 1)
        self.dl.addWidget(files)

        # cross-reference with an earlier survey of the same site ---------------------------
        cmp_box = QtWidgets.QGroupBox("Compared with an earlier survey of this site")
        cl = QtWidgets.QVBoxLayout(cmp_box)
        row = QtWidgets.QHBoxLayout()
        combo = QtWidgets.QComboBox()
        earlier = [s for s in (g.in_section(info.section_label) if g else []) if not _same(s.path, info.path)
                   and (not info.date or not s.date or s.date <= info.date)]
        linked = info.previous_survey if info.previous_survey and os.path.exists(info.previous_survey) else ""
        if linked and not any(_same(s.path, linked) for s in earlier):
            li = self._info(linked)
            earlier.insert(0, li or L.SurveyInfo(path=linked, date="?", site=os.path.basename(linked)))
        for s in earlier:
            mark = "  (linked previous survey)" if _same(s.path, linked) else ""
            combo.addItem(f"{s.date} · {month_label(s.date)}{mark}", s.path)
        if not earlier:
            combo.addItem("No earlier survey of this site", "")
        start = next((i for i in range(combo.count()) if _same(combo.itemData(i), linked)), 0)
        combo.setCurrentIndex(start)
        row.addWidget(QtWidgets.QLabel("Compare with"))
        row.addWidget(combo, 1)
        link = QtWidgets.QPushButton("Use as previous survey")
        link.setToolTip("Month-to-month tracking and the report's change section use this survey")
        row.addWidget(link)
        cl.addLayout(row)
        self._cmp_summary = muted("")
        cl.addWidget(self._cmp_summary)
        self._cmp_table = QtWidgets.QTableWidget(0, 7)
        self._cmp_table.verticalHeader().setVisible(False)
        self._cmp_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self._cmp_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self._cmp_table.hide()
        cl.addWidget(self._cmp_table, 100)
        cl.addStretch(1)                    # keeps a lone message at the top while the table is hidden
        self.dl.addWidget(cmp_box, 1)

        def changed():
            other = combo.currentData()
            link.setEnabled(bool(other) and not _same(other, linked))
            self._compare(info.path, other)

        combo.currentIndexChanged.connect(changed)
        link.clicked.connect(lambda: self._link_previous(info.path, combo.currentData()))
        changed()

    def _quality_box(self, info):
        """The point cloud's grade, its figures, and what holds it back."""
        from ..core.quality import summary
        q = info.quality or {}
        if not q:
            return
        box = QtWidgets.QGroupBox("Point cloud quality")
        lay = QtWidgets.QVBoxLayout(box)
        row = QtWidgets.QHBoxLayout()
        pill = quality_pill(q, "")
        if pill is not None:
            row.addWidget(pill)
        figs = muted((summary(q) or "No processing statistics with this survey (its results were imported).")
                     + (f" · processing took {run_text(info.run_s)}" if info.run_s else ""))
        figs.setWordWrap(True)
        row.addWidget(figs, 1)
        lay.addLayout(row)
        if q.get("notes"):
            n = muted("To check: " + "; ".join(q["notes"]) + ".")
            n.setWordWrap(True)
            lay.addWidget(n)
        choices = self._reprocess_choices(info) if self._servers() else []
        if choices:
            b = QtWidgets.QPushButton("Process again at a higher quality…")
            b.setToolTip("Send the flight's photos to the server again for a better point cloud; the survey's "
                         "piles are kept and measured on it")
            m = QtWidgets.QMenu(b)
            for preset, label in choices:
                m.addAction(label, lambda pr=preset: self.reprocess(info.path, pr))
            b.setMenu(m)
            row.addWidget(b)
        self.dl.addWidget(box)

    def _server_status(self, info):
        """Where the survey's processing on a server stands (batch queue), or a button to start it."""
        bp = self.batch()
        if bp is None:
            return
        job = bp.job_for(info.path)
        servers = self._servers()
        row = QtWidgets.QHBoxLayout()
        if job is not None and job.status != "cancelled" and not (job.status in ("review", "delivered")
                                                                  and info.dsm_path):
            name = next((n for n, u in servers if u in (job.node, job.node_pref)), job.node or job.node_pref)
            col = {"failed": T["warn_text"], "review": T["review"]}.get(job.status, T["ink2"])
            txt = f"<b style='color:{col}'>{job.status_label}</b>"
            if job.status in ("uploading", "processing", "downloading", "reporting"):
                txt += f" on {name} · {job.progress:.0f}%"
            msg = job.message if job.status != "review" else job.summary
            lab = muted(f"{txt} · {msg}" if msg else txt)
            lab.setWordWrap(True)
            row.addWidget(lab, 1)
            b = QtWidgets.QPushButton("Batch queue")
            b.clicked.connect(lambda: self.window().show_page("batch") if hasattr(self.window(), "show_page")
                              else None)
            row.addWidget(b)
        elif servers and info.n_images and not (info.dsm_path and _hub_exists(info.dsm_path)):
            lab = muted(f"{info.n_images:,} photos, not processed yet.")
            row.addWidget(lab, 1)
            b = QtWidgets.QPushButton(f"Process on {servers[0][0]}…" if len(servers) == 1
                                      else "Process on a server…")
            b.setToolTip("Upload the photos to your processing server (batch queue); the point cloud, surface and "
                         "piles come back into this survey when it is done.")
            b.clicked.connect(lambda: self._send_survey(info.path))
            g = QtWidgets.QPushButton("Get results from server")
            g.setToolTip("Already processed (from this computer or another)? Bring the finished run's point cloud, "
                         "surface and photo map from the server into this survey.")
            g.clicked.connect(lambda: self.get_results(info.path))
            row.addWidget(g)
            row.addWidget(b)
        elif self._can_get_results(info):
            lab = muted("Not processed on this computer yet.")
            row.addWidget(lab, 1)
            g = QtWidgets.QPushButton("Get results from server")
            g.setToolTip("Bring the finished run's point cloud, surface and photo map from the server into this "
                         "survey.")
            g.clicked.connect(lambda: self.get_results(info.path))
            row.addWidget(g)
        else:
            return
        self.dl.addLayout(row)

    def _can_get_results(self, info) -> bool:
        """No surface here, and a server to ask."""
        if info is None or (info.dsm_path and _hub_exists(info.dsm_path)):
            return False
        from .hub_link import hub_link
        return bool(self._servers()) or bool(hub_link().folder_of(info.path))

    def get_results(self, path: str):
        """Get results from server: the survey's finished run (sent from any computer) comes into it."""
        from ..core import collect as C
        from .hub_link import hub_link
        link = hub_link()
        folder = link.folder_of(path)
        hub = link.client if folder else None
        bp = self.batch()
        nodes = [(n.url, n.token) for n in bp.q.nodes if n.enabled] if bp is not None else []
        if hub is None and not nodes:
            QtWidgets.QMessageBox.information(self, "Get results from server", "Add your processing server on the "
                                              "Processing queue page first.")
            return
        p = self.state.project
        is_open = bool(p.path) and _same(p.path, path)
        if is_open and self.state.dirty:
            save = getattr(self.window(), "save_project", None)
            if save is None or not save():
                return
        key = C.survey_key(path, library_roots())
        title = "Get results from server"

        def job(prog):
            return C.get_results(path, hub=hub, folder=folder,
                                 fetch=(lambda: link.fetch(path)) if hub is not None else None,
                                 nodes=nodes, key=key, progress=lambda pc, msg: prog(pc, msg))

        def done(msg):
            self._shown = None
            self.scan(force=True)
            got = C.read_state(path).get("surface")
            if got and is_open:
                self.open_survey(path)          # the open copy is the one without results: read it again
            elif got:
                self._show_survey(path)
            (QtWidgets.QMessageBox.information if got else QtWidgets.QMessageBox.warning)(self, title, msg)

        run_task(self, job, done, title=title, text="Looking for the survey's results…")

    def _send_survey(self, path):
        p = self.state.project
        if _same(p.path, path) and self.state.dirty:
            save = getattr(self.window(), "save_project", None)
            if save is None or not save():
                return
        if self.send_to_server(path):
            self._shown = None

    # ---------------------------------------------------------------- compare
    def _compare(self, path, other):
        self._cmp_token += 1
        token = self._cmp_token
        if not other:
            self._cmp_summary.setText("This is the site's first survey." if self._site_has_one(path) else
                                      "Pick an earlier survey to compare with.")
            self._change_card.setText("–")
            self._cmp_table.hide()
            return
        self._cmp_summary.setText("Comparing…")

        def job(_prog):
            from ..core.changes import changes_for
            from ..core.project import Project
            cur, prev = Project.load(path), Project.load(other)
            try:
                return changes_for(cur, prev)
            finally:
                cur.close()
                prev.close()

        w = Worker(job, self)
        w.done.connect(lambda cs: self._show_changes(cs) if token == self._cmp_token else None)
        w.failed.connect(lambda msg: self._cmp_summary.setText(f"Could not compare: {msg}")
                         if token == self._cmp_token else None)
        self._cmp_worker = w
        w.start()

    def _site_has_one(self, path) -> bool:
        info = self._info(path)
        g = self._site(info.customer_label, info.site_label) if info else None
        return g is not None and len(g.surveys) == 1

    def _show_changes(self, cs):
        try:
            self._cmp_table.isVisible()
        except RuntimeError:        # the panel was rebuilt meanwhile
            return
        u = display_units()
        if cs is None or (not cs.rows):
            self._cmp_summary.setText("Neither survey has stockpiles to compare.")
            self._change_card.setText("–")
            self._cmp_table.hide()
            return
        if all(r.cur_id is None for r in cs.rows):
            self._cmp_summary.setText("This survey has no piles yet. Open it: the Stockpiles page offers to find "
                                      "them where the earlier survey's piles were.")
            self._change_card.setText("–")
            self._cmp_table.hide()
            return
        d = cs.cur_total_m3 - cs.prev_total_m3
        self._change_card.setText(f"{u.volume_from_m3(d):+,.0f}".replace("-", "−"))
        self._change_card.setToolTip(cs.summary(u))
        self._cmp_summary.setText(cs.summary(u))
        fill_change_table(self._cmp_table, cs, u)
        self._cmp_table.setMinimumHeight(min(60 + 26 * len(cs.rows), 440))
        self._cmp_table.show()

    def _link_previous(self, path, other):
        if not other:
            return
        p = self.state.project
        if _same(p.path, path):
            p.previous_survey = os.path.abspath(other)
            self.state.mark_dirty()
            self.state.pilesChanged.emit()
            self.state.status.emit("Previous survey set; it is kept when you save the project.")
            return
        from ..core.project import Project
        try:
            q = Project.load(path)
            q.previous_survey = os.path.abspath(other)
            q.save()
            q.close()
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Previous survey", f"Could not update the survey:\n{exc}")
            return
        self._shown = None
        self.note_saved(path)

    # ------------------------------------------------------------ new survey
    def _servers(self) -> list:
        bp = self.batch()
        return bp.servers() if bp is not None else []

    def reprocess(self, path: str, preset: str):
        """Send a survey's photos to the server again at a higher quality (its piles are kept and measured
        on the new point cloud)."""
        from ..core import batch as B
        from ..engine import odm
        try:
            info = B.survey_job_info(path)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Process again", f"Could not read the survey: {exc}")
            return
        if not info["images_dir"] or not info["n_images"]:
            QtWidgets.QMessageBox.information(
                self, "Process again",
                "This survey's flight photos are not on this computer, so it can't be sent again from here.\n\n"
                "Do it from the computer that has the photos, or add them to the survey on Photos & processing.")
            return
        label = odm.PRESETS[preset]["label"].split(" (")[0]
        r = QtWidgets.QMessageBox.question(
            self, "Process again",
            f"Send the survey's {info['n_images']:,} photos to the server again at {label}?\n\n"
            "The new point cloud, surface and orthomosaic replace the current ones. The survey's pile outlines are "
            "kept and measured again on the new surface; the volumes may change.")
        if r != QtWidgets.QMessageBox.Yes:
            return
        p = self.state.project
        if _same(p.path, path) and self.state.dirty:
            save = getattr(self.window(), "save_project", None)
            if save is None or not save():
                return
        if self.send_to_server(path, preset=preset):
            self._shown = None

    def _reprocess_choices(self, info) -> list:
        """[(preset, label)] better than what the survey was processed at."""
        from ..engine import odm
        rank = ["draft", "standard", "volumetric", "max"]
        now = (info.quality or {}).get("preset") or ""
        if not info.n_images or now == "max":
            return []
        better = rank[rank.index(now) + 1:] if now in rank else ["volumetric", "max"]
        return [(k, odm.PRESETS[k]["label"]) for k in better if k in ("volumetric", "max")]

    def send_to_server(self, path: str, url: str = "", preset: str = "") -> bool:
        """Process a survey's photos on a server through the batch queue."""
        bp = self.batch()
        servers = self._servers()
        if bp is None or not servers:
            QtWidgets.QMessageBox.information(self, "Process on a server", "Add your processing server (e.g. "
                                              "the desktop) on the Batch queue page first.")
            return False
        if not url:
            url = servers[0][1]
            if len(servers) > 1:
                names = [f"{n}  ({u})" for n, u in servers]
                pick, ok = QtWidgets.QInputDialog.getItem(self, "Process on a server", "Server", names, 0, False)
                if not ok:
                    return False
                url = servers[names.index(pick)][1]
        try:
            job = bp.add_survey(path, url, **({"preset": preset} if preset else {}))
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Process on a server", str(exc))
            return False
        name = next((n for n, u in servers if u == url), url)
        self.state.status.emit(f"{job.site}: sending {job.image_count or ''} photos to {name}…".replace("  ", " "))
        win = self.window()
        if hasattr(win, "show_page"):
            win.show_page("batch")
        return True

    def new_survey(self, customer="", site="", previous="", results="", section=""):
        roots = self._roots()
        d = NewSurveyDialog(self.lib, roots, customer, site, previous, self, results=results,
                            servers=self._servers(), section=section)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        v = d.values()
        if not any(_same(v["root"], r) for r in library_roots()):
            set_library_roots(library_roots() + [v["root"]])
            self.lib.roots = [os.path.abspath(r) for r in self._roots()]
        units = settings().value("default_units", "us")
        if v["previous"]:
            info = self._info(v["previous"])
            units = info.units if info else units
        dlg = QtWidgets.QProgressDialog("Creating the survey…", "Cancel", 0, 100, self)
        dlg.setWindowTitle("New survey")
        dlg.setWindowModality(QtCore.Qt.WindowModal)
        dlg.setMinimumDuration(200)
        dlg.setAutoClose(False)
        dlg.setValue(0)
        holder = {}
        w = Worker(lambda prog: create_survey_job(v, units, prog, lambda: holder["w"].cancelled), self)
        holder["w"] = w

        def prog(pc, text):
            dlg.setValue(max(0, min(100, pc)))
            if text:
                dlg.setLabelText(text)

        def done(res):
            dlg.close()
            self.note_saved(res["path"])
            self._select_path(os.path.abspath(res["path"]))
            if v.get("server"):
                # the batch queue uploads the photos and brings the results back into this survey
                self.send_to_server(res["path"], v["server"])
                return
            self.open_survey(res["path"], res["page"], view3d=res["page"] == "piles")
            if res["notes"]:
                QtWidgets.QMessageBox.information(self.window(), "New survey", "\n\n".join(res["notes"]))

        def failed(msg):
            dlg.close()
            self.scan(force=True)
            if msg == "Cancelled":
                QtWidgets.QMessageBox.information(self, "New survey", "Stopped. The survey's folder was made; add "
                                                  "the photos later on the Photos & processing page.")
            else:
                QtWidgets.QMessageBox.warning(self, "New survey", msg)

        dlg.canceled.connect(w.cancel)
        w.progress.connect(prog)
        w.done.connect(done)
        w.failed.connect(failed)
        w.start()

    # ---------------------------------------------------------------- save as
    def default_save_path(self, project) -> str:
        """Where an unsaved project goes by default: the library's Customer/Site/date folder."""
        cust, site = project.customer_site()
        if cust and site:
            day = project.survey_date() or date.today().isoformat()
            return L.survey_path(save_root(), cust, site, day, project.report.section)
        return os.path.join(os.path.expanduser("~"), "Documents", f"{project.name}{PROJECT_EXT}")


__all__ = ["ProjectsPage", "NewSurveyDialog", "LibraryFoldersDialog", "library_roots", "save_root", "fill_change_table"]


QUALITY_TONE = {"Volumetric": "good", "Standard": "warning", "Quick Look": "critical"}


def run_text(sec: float) -> str:
    """How long a run took: '48 min', '1 h 12 min'."""
    from ..core.serverhost import duration
    return duration(sec)


def quality_pill(q: dict, prefix: str = "Point cloud: ") -> QtWidgets.QLabel | None:
    """A survey's point cloud grade (core/quality) as a small coloured label with an icon, figures on hover."""
    from ..core.quality import summary
    g = (q or {}).get("grade")
    if not g:
        return None
    tone = STATUS.get(QUALITY_TONE.get(g, ""), T["ink2"])
    ink = QtGui.QColor(tone)
    if QtGui.QColor(T["surface"]).lightness() > 128:
        ink = ink.darker(150)
    mark = {"Volumetric": "✔", "Standard": "!", "Quick Look": "✖"}.get(g, "")
    lab = QtWidgets.QLabel(f"{mark} {prefix}{g}")
    lab.setStyleSheet(f"background:{_rgba(tone, 0.16)}; color:{ink.name()}; border-radius:9px; "
                      "padding:1px 9px; font-weight:600;")
    tip = summary(q)
    if q.get("notes"):
        tip += "\n\nTo check: " + "; ".join(q["notes"])
    lab.setToolTip(tip)
    return lab


def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False
