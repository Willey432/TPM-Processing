"""Stockpiles page: the site in 2D and 3D, piles drawn / detected / followed
from last survey, base methods, volumes and the changes since last survey."""
from __future__ import annotations

import os

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_NAME, project_filter
from ..core.project import Stockpile, ink_on, valid_color
from ..core.volumes import BASE_METHODS, METHOD_DESCRIPTIONS

# the base choices, in the order offered (median and mode of the toe's ground points near the top)
BASE_ORDER = ["auto", "median", "mode", "ground", "plane", "tin", "lowest", "highest", "fixed", "surface"]
BASE_CHOICES = {
    "auto": "Automatic (plane or toe surface, per pile; ground for touching piles)",
    "ground": "Ground around the pile (for piles touching each other)",
    "median": "Median of toe ground points (level)",
    "mode": "Mode of toe ground points (level)",
    "plane": "Best-fit plane through the toe",
    "tin": "Toe surface (follows the toe)",
    "lowest": "Lowest toe point (level)",
    "highest": "Highest toe point (level)",
    "fixed": "Fixed elevation…",
    "surface": "Reference surface (empty pad / DTM)…",
}
assert set(BASE_ORDER) == set(BASE_METHODS)
from .common import ColorButton, Segmented, WrapBar, T, h1, hint, muted, nitem, run_task, settings, titem
from .mapview import MapCanvas, MapPanel, rgba_from_cmap

VIEWS = [("2d", "Map"), ("both", "Map + 3D"), ("3d", "3D")]
TOE_MODES = [("auto", "Automatic: keep last survey's toe where the pile still fits inside it"),
             ("detected", "Always use the newly found outline"),
             ("previous", "Always keep last survey's toe")]


CLOUD_FILTER = "Point clouds (*.las *.laz *.xyz *.txt *.csv *.pts);;All files (*)"



def _hidden(proj, c, coords) -> list:
    """A found pile's assumed toe under a tree's branch, kept where it is still on the outline ``coords``."""
    from ..core.detect import hidden_of
    dsm = proj.dsm()
    return hidden_of(c, coords, dsm.unit_m if dsm is not None else 1.0)


def _sun(dsm, ortho, photos):
    """Where the sun was during the flight (from the photos' time and place, checked against the shadows in the
    photo map; worked out once per survey), so detection knows which dark patches are shadow."""
    from ..core import sun as SU
    SU.for_survey(dsm, ortho, photos)

def _largest(geom):
    """The largest polygon of a shapely geometry (None if there is none)."""
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "Polygon":
        return geom if geom.area > 0 else None
    parts = [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon" and g.area > 0]
    return max(parts, key=lambda g: g.area) if parts else None


def _poly(coords):
    """A valid shapely polygon from an outline, or None."""
    from shapely.geometry import Polygon
    if coords is None or len(coords) < 3:
        return None
    try:
        q = Polygon(coords)
        if not q.is_valid:
            q = q.buffer(0)
    except Exception:  # noqa: BLE001
        return None
    return _largest(q)


def _coords(poly) -> list:
    return [(float(x), float(y)) for x, y in list(poly.exterior.coords)[:-1]]



MAX_CHECKED = 20          # piles whose outline is double-checked after a box or whole-site search


def ask_outlines() -> bool:
    """Detecting never stops to ask which outline looks best: it takes the best one by itself."""
    return False


def confirm_clicks() -> bool:
    """A Detect click adds the pile's best outline straight away (no window to confirm it)."""
    return False


NOT_A_PILE = "not a pile"           # what _pick_outline returns when the user says so


def _doubts(dsm, ortho, base_method, todo, progress=None, lo=0, hi=100, always=False):
    """For each (point, candidate-or-None): the outlines to choose from, with a picture and volumes.
    Runs in a worker. Returns [(candidate, None) | (candidate, {choices, rgb, extent, vols})].
    always: show a pile's outline even when it is the only one (to confirm it)."""
    from ..core.detect import NoPileHere, detect_choices
    from ..core.volumes import compute_volume
    from .outline_choice import option_background
    out = []
    for i, (pt, cand) in enumerate(todo):
        if progress:
            progress(lo + int((hi - lo) * i / max(len(todo), 1)), "Checking the outlines")
        try:
            ch = detect_choices(dsm, pt[0], pt[1], ortho, base=cand)
        except NoPileHere:
            if cand is None:
                raise
            out.append((cand, None))
            continue
        if (len(ch) < 2 and not always) or (ch[0].candidate.kind != "pile" and cand is None):
            out.append((ch[0].candidate, None))
            continue
        vols = []
        for c in ch:
            try:
                vols.append(compute_volume(dsm, c.polygon, base_method).cut_m3)
            except Exception:  # noqa: BLE001
                vols.append(None)
        rgb, extent = option_background(dsm, ortho, [c.polygon for c in ch])
        out.append((ch[0].candidate, {"choices": ch, "rgb": rgb, "extent": extent, "vols": vols}))
    return out


class PreviousSurveyDialog(QtWidgets.QDialog):
    """Pick the survey this one follows on from, and whether to find the piles from it."""

    def __init__(self, project, surveys, n_piles: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Last survey of this site")
        self.resize(640, 360)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(muted(f"Piles usually stay in about the same place from month to month. {APP_NAME} looks for "
                            "this survey's piles where last survey's were, keeps their numbers, names, materials "
                            "and colours, and notes what changed: grew, shrank, moved, new, gone, merged or split."))
        form = QtWidgets.QFormLayout()
        self.combo = QtWidgets.QComboBox()
        for s in surveys:
            n = len(s.piles)
            self.combo.addItem(f"{s.date or 'undated'} · {s.site_label} · {n} pile{'s' * (n != 1)}", s.path)
        if project.previous_survey and self.combo.findData(project.previous_survey) < 0:
            self.combo.insertItem(0, os.path.basename(project.previous_survey), project.previous_survey)
        i = self.combo.findData(project.previous_survey) if project.previous_survey else 0
        self.combo.setCurrentIndex(max(i, 0))
        b = QtWidgets.QToolButton()
        b.setText("Browse…")
        b.clicked.connect(self._browse)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.combo, 1)
        row.addWidget(b)
        form.addRow("Previous survey", row)
        lay.addLayout(form)
        self.r_find = QtWidgets.QRadioButton("Find this survey's piles from it" +
                                             (f" (replaces the {n_piles} piles here)" if n_piles else ""))
        self.r_link = QtWidgets.QRadioButton("Only compare: keep the piles I have and note the changes")
        self.r_find.setChecked(n_piles == 0)
        self.r_link.setChecked(n_piles > 0)
        lay.addWidget(self.r_find)
        tl = QtWidgets.QHBoxLayout()
        tl.addSpacing(22)
        tl.addWidget(QtWidgets.QLabel("Toe outlines"))
        self.toe = QtWidgets.QComboBox()
        for k, label in TOE_MODES:
            self.toe.addItem(label, k)
        tl.addWidget(self.toe, 1)
        lay.addLayout(tl)
        lay.addWidget(self.r_link)
        self.r_find.toggled.connect(self.toe.setEnabled)
        self.toe.setEnabled(self.r_find.isChecked())
        lay.addStretch(1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Previous survey", "", project_filter())
        if f:
            self.combo.insertItem(0, f, os.path.abspath(f))
            self.combo.setCurrentIndex(0)

    def _ok(self):
        if not self.combo.currentData():
            QtWidgets.QMessageBox.information(self, "Last survey", "Choose the previous survey (Browse…).")
            return
        self.accept()

    def values(self):
        return self.combo.currentData(), self.r_find.isChecked(), self.toe.currentData()


def _material_text(pile) -> str:
    """The pile table's second column: the material, and the pile's own name if it has one."""
    mat = pile.material or "Unassigned"
    return f"{mat}  ·  {pile.own_name}" if pile.own_name else mat


class PilesPage(QtWidgets.QWidget):
    def __init__(self, state, library=None, parent=None):
        super().__init__(parent)
        self.state = state
        self.library = library or (lambda: None)
        self.selected: int | None = None
        self._loading_form = False
        self._jobs = []
        self._detect_job = None
        self._aside: list = []        # (outline, map items) of things the Detect tool set aside
        self._prev_cache = (None, None, None)     # (path, mtime, Project)
        self._banner_dismissed = None
        self._banner_prev = None
        self._cs = None
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        split = QtWidgets.QSplitter()
        lay.addWidget(split)

        # ----------------------------------------------------- tools (both views)
        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        tb = WrapBar()
        tb.setIconSize(QtCore.QSize(16, 16))
        self.toolbar = tb
        # view: an Apple-style segmented switch (the actions stay for the 3 shortcut and old code)
        self.view_seg = Segmented([(k, lbl, {"2d": "The map only", "both": "The map above, the site in 3D below",
                                             "3d": "The site in 3D only"}[k] + " (3 switches views)")
                                   for k, lbl in VIEWS])
        self.view_seg.changed.connect(self.show_view)
        tb.addWidget(self.view_seg)
        self.view_group = QtGui.QActionGroup(self)
        self.view_group.setExclusive(True)
        self.view_acts = {}
        for key, label in VIEWS:
            a = QtGui.QAction(label, self)
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=key: self.show_view(k))
            self.view_group.addAction(a)
            self.view_acts[key] = a
        cyc = QtGui.QAction(self)
        cyc.setShortcut("3")
        cyc.triggered.connect(self._cycle_view)
        self.addAction(cyc)
        tb.addSeparator()
        # finding piles
        self.act_detect = tb.addAction("🎯 Detect")
        self.act_detect.setCheckable(True)
        self.act_detect.setShortcut("A")
        self.act_detect.setToolTip("Click a pile to outline it, or drag a box (Shift-drag in 3D) to find every "
                                   "pile in it. Buildings, machines, trees and berms are left out. (A)")
        self.act_detect.toggled.connect(self._detect_toggled)
        find = QtWidgets.QToolButton()
        find.setText("Find piles ▾")
        find.setToolTip("Find every pile on the site at once, or where last survey's piles were")
        find.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        fm = QtWidgets.QMenu(find)
        a = fm.addAction("✨ In an area (drag a box)")
        a.setToolTip("Drag a box over the piles to find them (over the whole site for all of them); you then "
                     "pick which to add. Anything you marked Not a pile and piles already outlined are left out.")
        a.triggered.connect(self.find_in_area)
        a = fm.addAction("⟲ Where last survey's piles were…")
        a.setToolTip("Find this survey's piles where last survey's were (names, materials and colours carry "
                     "over), or compare with last survey")
        a.triggered.connect(self.from_last_survey)
        fm.addSeparator()
        self.act_forget_ignored = fm.addAction("Forget the spots marked Not a pile")
        self.act_forget_ignored.setToolTip("Searches leave out what you marked Not a pile. This lets them find "
                                           "those spots again.")
        self.act_forget_ignored.triggered.connect(self._forget_ignored)
        fm.aboutToShow.connect(self._update_ignored_action)
        find.setMenu(fm)
        tb.addWidget(find)
        tb.addSeparator()
        # drawing and measuring
        self.act_draw = tb.addAction("✏ Draw")
        self.act_draw.setCheckable(True)
        self.act_draw.setShortcut("D")
        self.act_draw.setToolTip("Draw a pile: click around its toe, on the map or in 3D. Double-click, right-click "
                                 "or Enter to close. Backspace removes the last point, Esc cancels. (D)")
        self.act_draw.toggled.connect(self._draw_toggled)
        self.act_edit = tb.addAction("⬚ Edit toe")
        self.act_edit.setCheckable(True)
        self.act_edit.setShortcut("E")
        self.act_edit.setToolTip("On: click a pile and drag its toe points, on the map or in 3D. Click the ground just "
                                 "outside the pile to take its toe out to there (keep clicking around it to add more); "
                                 "right-click a point to remove it. To remove many: click a point, Shift-click another (every point "
                                 "between them, the shorter way round, is selected), then press Delete. "
                                 "It is on whenever no other tool is. (E)")
        self.act_edit.toggled.connect(self._edit_toggled)
        self.act_edit.blockSignals(True)
        self.act_edit.setChecked(True)           # click a pile, edit its toe: no extra step
        self.act_edit.blockSignals(False)
        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        tb.addWidget(spacer)
        more = QtWidgets.QToolButton()
        more.setText("•••")
        more.setToolTip("More: measure, height labels, save a sample")
        more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        mm = QtWidgets.QMenu(more)
        self.act_measure = mm.addAction("📏 Measure distance and area")
        self.act_measure.setCheckable(True)
        self.act_measure.setToolTip("Click points on the map to measure distance and area. Right-click to restart.")
        self.act_measure.toggled.connect(self._measure_toggled)
        self.addAction(self.act_measure)
        self.act_heights = mm.addAction("Show heights on the map")
        self.act_heights.setCheckable(True)
        self.act_heights.setToolTip("Overlay height above base for each pile (map)")
        self.act_heights.toggled.connect(self._heights_toggled)
        mm.addSeparator()
        a = mm.addAction("📤 Save a sample…")
        a.setToolTip("Save the part of the site the map shows now, with its pile outlines, as a small zip "
                     "file: send it in when Detect gets a pile wrong, so it can be fixed on your real data")
        a.triggered.connect(self.save_sample)
        self.act_sample = a
        more.setMenu(mm)
        tb.addWidget(more)
        ll.addWidget(tb)
        self.next_hint = hint("")
        self.next_hint.setContentsMargins(10, 0, 10, 4)
        ll.addWidget(self.next_hint)
        self.detect_hint = muted("<b>Detect:</b> click a pile to outline it · drag a box to find every pile in "
                                 "it · Ctrl-drag or middle-drag pans · Esc stops")
        self.detect_hint.setContentsMargins(8, 3, 8, 3)
        self.detect_hint.hide()
        ll.addWidget(self.detect_hint)

        # banner: last survey found, no piles yet
        self.banner = QtWidgets.QFrame()
        self.banner.setObjectName("banner")
        bl = QtWidgets.QHBoxLayout(self.banner)
        bl.setContentsMargins(10, 6, 10, 6)
        self.banner_text = QtWidgets.QLabel("")
        self.banner_text.setWordWrap(True)
        bl.addWidget(self.banner_text, 1)
        self.banner_go = QtWidgets.QPushButton("Find this survey's piles")
        self.banner_go.setObjectName("primary")
        self.banner_go.clicked.connect(lambda: self._run_find(self._banner_prev, "auto"))
        bl.addWidget(self.banner_go)
        b = QtWidgets.QPushButton("Choose…")
        b.clicked.connect(self.from_last_survey)
        bl.addWidget(b)
        b = QtWidgets.QToolButton()
        b.setText("✕")
        b.setToolTip("Hide")
        b.clicked.connect(self._dismiss_banner)
        bl.addWidget(b)
        self.banner.hide()
        ll.addWidget(self.banner)

        # --------------------------------------------------------------- views
        self.map = MapPanel(state)
        self.map.add_layer_selector()
        c = self.map.canvas
        c.polygonFinished.connect(self._new_polygon)
        c.pileClicked.connect(self.select)
        c.pileEdited.connect(self._pile_edited)
        c.editSelection.connect(self._points_selected)
        c.groundClicked.connect(self.extend_toe)
        c.mouseMovedData.connect(self._cursor)
        c.detectAt.connect(self.detect_at)
        c.areaSelected.connect(self.detect_area)
        c.toolEnded.connect(self._tool_ended)
        c.measure_fmt = self._measure_text
        from .toe3d import SiteView3D
        self.view3d = SiteView3D()
        self.view3d.set_edit(self.act_edit.isChecked())
        self.view3d.pileClicked.connect(lambda pid: self.select(pid, zoom3d=False))
        self.view3d.pileEdited.connect(self._pile_edited_3d)
        self.view3d.groundClicked.connect(self.extend_toe)
        self.view3d.editSelection.connect(self._points_selected)
        self.view3d.polygonFinished.connect(self._new_polygon)
        self.view3d.deleteRequested.connect(self.delete_selected)
        self.view3d.loadCloudRequested.connect(self.load_point_cloud)
        self.view3d.detectAt.connect(self.detect_at)
        self.view3d.areaSelected.connect(self.detect_area)
        self.view3d.toolEnded.connect(self._tool_ended)
        self.vsplit = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self.vsplit.addWidget(self.map)
        self.vsplit.addWidget(self.view3d)
        self.vsplit.setStretchFactor(0, 1)
        self.vsplit.setStretchFactor(1, 1)
        ll.addWidget(self.vsplit, 1)
        split.addWidget(left)

        # ---------------------------------------------------------------- side
        side = QtWidgets.QWidget()
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(12, 10, 12, 10)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(h1("Stockpiles"))
        top.addStretch(1)
        self.btn_all = QtWidgets.QPushButton("Recompute all")
        self.btn_all.clicked.connect(self.compute_all)
        top.addWidget(self.btn_all)
        self.btn_done = QtWidgets.QPushButton("Stockpiles done")
        self.btn_done.setCheckable(True)
        self.btn_done.setObjectName("primary")          # the theme's blue: easy to spot
        self.btn_done.setToolTip("Tick once every pile is checked: the survey then moves from \u201cNeeds measuring\u201d to \u201cNeeds report\u201d "
                                 "on the Status page")
        self.btn_done.setFocusPolicy(QtCore.Qt.NoFocus)    # keys (D, E, Delete, Esc) stay with the map / 3D
        self.btn_done.toggled.connect(self._done_toggled)
        top.addWidget(self.btn_done)
        sl.addLayout(top)
        self.totals = muted("")
        sl.addWidget(self.totals)
        self.tabs = QtWidgets.QTabWidget()
        sl.addWidget(self.tabs, 1)

        piles_tab = QtWidgets.QWidget()
        pl = QtWidgets.QVBoxLayout(piles_tab)
        pl.setContentsMargins(0, 6, 0, 0)
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._table_sel)
        self.table.setSortingEnabled(True)
        # the Name column can be edited in place: double-click, F2, or just start typing
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked |
                                   QtWidgets.QAbstractItemView.EditKeyPressed |
                                   QtWidgets.QAbstractItemView.AnyKeyPressed)
        self.table.itemChanged.connect(self._table_edited)
        self.table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.table.setToolTip("Double-click a name to rename the pile")
        pl.addWidget(self.table, 3)

        form_box = QtWidgets.QGroupBox("Selected pile")
        fl = QtWidgets.QFormLayout(form_box)
        self.f_name = QtWidgets.QLineEdit()
        self.f_name.setPlaceholderText("e.g. what the customer calls it: 57 stone, Bin 3, North ABC…")
        self.f_name.setClearButtonEnabled(True)
        self.f_mat = QtWidgets.QComboBox()
        self.f_mat.setEditable(True)
        self.f_mat.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.f_method = QtWidgets.QComboBox()
        for k in BASE_ORDER:
            self.f_method.addItem(BASE_CHOICES[k], k)
            self.f_method.setItemData(self.f_method.count() - 1, METHOD_DESCRIPTIONS[k].capitalize() + ".",
                                      QtCore.Qt.ToolTipRole)
        self.f_method.setToolTip("The pile's base: the ground level under it that its volume is measured from, "
                                 "worked out from the ground points along its toe")
        # narrow in the form; its list still opens wide enough to read every choice in full
        self.f_method.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.f_method.setMinimumContentsLength(12)
        fm_ = self.f_method.fontMetrics()
        self.f_method.view().setMinimumWidth(max(fm_.horizontalAdvance(BASE_CHOICES[k]) for k in BASE_ORDER) + 48)
        self.btn_base_all = QtWidgets.QToolButton()
        self.btn_base_all.setText("All piles")
        self.btn_base_all.setToolTip("Measure every pile in this survey from the same kind of base")
        self.btn_base_all.clicked.connect(self._base_for_all)
        mh = QtWidgets.QHBoxLayout()
        mh.setContentsMargins(0, 0, 0, 0)
        mh.addWidget(self.f_method, 1)
        mh.addWidget(self.btn_base_all)
        self.method_row = QtWidgets.QWidget()
        self.method_row.setLayout(mh)
        self.f_elev = QtWidgets.QDoubleSpinBox()
        self.f_elev.setRange(-1e6, 1e6)
        self.f_elev.setDecimals(3)
        self.f_ref = QtWidgets.QLineEdit()
        self.f_ref.setPlaceholderText("(project DTM)")
        rb = QtWidgets.QToolButton()
        rb.setText("…")
        rb.clicked.connect(self._pick_ref)
        rh = QtWidgets.QHBoxLayout()
        rh.setContentsMargins(0, 0, 0, 0)
        rh.addWidget(self.f_ref)
        rh.addWidget(rb)
        self.ref_row = QtWidgets.QWidget()
        self.ref_row.setLayout(rh)
        self.f_notes = QtWidgets.QLineEdit()
        self.f_color = ColorButton("Use the material's colour")
        self.f_color.chosen.connect(self._color_chosen)
        fl.addRow("Name", self.f_name)
        fl.addRow("Material", self.f_mat)
        fl.addRow("Colour", self.f_color)
        fl.addRow("Base (toe)", self.method_row)
        self.f_base = muted("")
        self.f_base.setWordWrap(True)
        fl.addRow("", self.f_base)
        fl.addRow("Base elevation", self.f_elev)
        fl.addRow("Base surface", self.ref_row)
        self._form_layout = fl
        for w_ in (self.f_elev, self.ref_row):
            fl.setRowVisible(w_, False)
        fl.addRow("Notes", self.f_notes)
        bh = QtWidgets.QHBoxLayout()
        self.btn_del = QtWidgets.QPushButton("Delete pile")
        self.btn_del.clicked.connect(self.delete_selected)
        self.btn_zoom = QtWidgets.QPushButton()
        self.btn_zoom.setCheckable(True)
        self.btn_zoom.setChecked(settings().value("zoom_to_selected", "true") in ("true", True))
        self.btn_zoom.setToolTip("On: the map and the 3D view zoom to each pile you select. Off: they stay put.")
        self.btn_zoom.toggled.connect(self._zoom_toggled)
        self._zoom_text()
        bh.addWidget(self.btn_zoom)
        bh.addStretch(1)
        bh.addWidget(self.btn_del)
        fl.addRow(bh)
        pl.addWidget(form_box)
        self.result = QtWidgets.QLabel("")
        self.result.setTextFormat(QtCore.Qt.RichText)
        self.result.setWordWrap(True)
        self.result.setAlignment(QtCore.Qt.AlignTop)
        rs = QtWidgets.QScrollArea()
        rs.setWidgetResizable(True)
        rs.setWidget(self.result)
        rs.setFrameShape(QtWidgets.QFrame.NoFrame)
        pl.addWidget(rs, 2)
        self.tabs.addTab(piles_tab, "Piles")

        ch_tab = QtWidgets.QWidget()
        cl = QtWidgets.QVBoxLayout(ch_tab)
        cl.setContentsMargins(0, 6, 0, 0)
        self.ch_head = muted("")
        self.ch_head.setTextFormat(QtCore.Qt.RichText)
        cl.addWidget(self.ch_head)
        ch_row = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Previous survey…")
        b.clicked.connect(self.from_last_survey)
        ch_row.addWidget(b)
        self.ch_outlines = QtWidgets.QCheckBox("Show its outlines on the map")
        self.ch_outlines.setToolTip("Last survey's toes, dashed white, on the map")
        self.ch_outlines.toggled.connect(self._draw_prev_outlines)
        ch_row.addWidget(self.ch_outlines)
        ch_row.addStretch(1)
        cl.addLayout(ch_row)
        self.ch_summary = QtWidgets.QLabel("")
        self.ch_summary.setWordWrap(True)
        cl.addWidget(self.ch_summary)
        self.ch_table = QtWidgets.QTableWidget(0, 7)
        self.ch_table.verticalHeader().setVisible(False)
        self.ch_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.ch_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.ch_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.ch_table.itemSelectionChanged.connect(self._change_row_selected)
        cl.addWidget(self.ch_table, 1)
        cl.addWidget(muted("Volumes are compared pile by pile. A change smaller than about 3 % (or the "
                           "measurement uncertainty) counts as no significant change. Piles outside this "
                           "flight are listed but not counted."))
        self.tabs.addTab(ch_tab, "Changes")
        self.tabs.currentChanged.connect(lambda i: self.refresh_changes() if i == 1 else None)
        split.addWidget(side)
        split.setSizes([920, 450])

        self.f_name.editingFinished.connect(self._form_changed)
        self.f_name.textEdited.connect(self._name_typed)      # saved as you type, never lost
        self.f_mat.activated.connect(self._form_changed)
        self.f_mat.lineEdit().editingFinished.connect(self._form_changed)
        self.f_method.currentIndexChanged.connect(self._form_changed)
        self.f_elev.editingFinished.connect(self._form_changed)
        self.f_ref.editingFinished.connect(self._form_changed)
        self.f_notes.editingFinished.connect(self._form_changed)

        self.del_sc = QtGui.QShortcut(QtGui.QKeySequence.Delete, self.map.canvas)
        self.del_sc.activated.connect(self._delete_key)

        self._changes_timer = QtCore.QTimer(self, singleShot=True, interval=400)
        self._changes_timer.timeout.connect(self.refresh_changes)
        state.projectLoaded.connect(lambda: self.map.canvas.clear_overlays())   # before reload redraws
        state.projectLoaded.connect(self._project_loaded)
        state.projectLoaded.connect(self._sync_done)
        state.surfacesChanged.connect(self.reload)
        state.unitsChanged.connect(self.refresh_all)
        state.pilesChanged.connect(self.refresh_all)
        state.pileUpdated.connect(lambda _pid: self._changes_timer.start())
        self.show_view(settings().value("piles_view", "both"), remember=False)

    # -------------------------------------------------------------- helpers
    @property
    def p(self):
        return self.state.project

    def _u(self):
        return self.p.unit_system

    def _measure_text(self, length_m, area_m2):
        u = self._u()
        t = f"Length {u.fmt_length(length_m)}"
        if area_m2 > 0:
            t += f"\nArea {u.fmt_area(area_m2)} ({u.fmt_acres(area_m2)})"
        return t

    def _cursor(self, x, y):
        dsm = self.p.dsm()
        if dsm is None:
            return
        g = dsm.overview(2048)
        z = g.sample([x], [y])[0]
        u = self._u()
        ztxt = f"   Elev {u.length_from_m(z * dsm.unit_m):,.2f} {u.length}" if np.isfinite(z) else ""
        self.state.status.emit(f"E {x:,.2f}   N {y:,.2f}{ztxt}")
        self.map.canvas.set_readout(f"Elevation <b>{u.length_from_m(z * dsm.unit_m):,.2f} {u.length}</b>"
                                    if np.isfinite(z) else "")

    # ----------------------------------------------------------------- views
    def show_view(self, key: str, remember=True, cloud=False):
        key = key if key in dict(VIEWS) else "both"
        self.view_acts[key].setChecked(True)
        self.view_seg.set_current(key)
        self.map.setVisible(key in ("2d", "both"))
        self.view3d.setVisible(key in ("3d", "both"))
        if key == "both":
            h = max(self.vsplit.height(), 400)
            self.vsplit.setSizes([h // 2, h - h // 2])
        if key in ("3d", "both"):
            self.view3d.set_project(self.p)
            self.view3d.refresh_piles(self.selected)
            if cloud:
                self.view3d.show_cloud()
        if remember:
            settings().setValue("piles_view", key)
        self.act_measure.setEnabled(key != "3d")
        self.act_heights.setEnabled(key != "3d")
        self.detect_hint.setVisible(self.act_detect.isChecked() and key != "3d")

    def _cycle_view(self):
        order = ["2d", "both", "3d"]
        cur = next((k for k, a in self.view_acts.items() if a.isChecked()), "2d")
        self.show_view(order[(order.index(cur) + 1) % 3])

    def _view_key(self):
        return next((k for k, a in self.view_acts.items() if a.isChecked()), "2d")

    # ------------------------------------------------------------- loading
    def _sync_done(self):
        on = getattr(self.state.project.report, "piles_checked", "") == "yes"
        self.btn_done.blockSignals(True)
        self.btn_done.setChecked(on)
        self.btn_done.setText("✓ Stockpiles done" if on else "Stockpiles done")
        self.btn_done.blockSignals(False)

    def _done_toggled(self, on):
        p = self.state.project
        p.report.piles_checked = "yes" if on else "no"
        self._sync_done()
        if not on:
            self._reset_tools()              # reopened: clicking a pile edits it, Draw and Detect work again
        from ..core import activity
        activity.log(p, activity.PILES_DONE if on else activity.EDITED, "" if on else "Stockpiles reopened")
        self.state.mark_dirty()
        if p.path:                      # saved at once, so the Status page sees it
            win = self.window()
            if hasattr(win, "save_project"):
                win.save_project()

    def _project_loaded(self):
        """Another survey was opened: nothing of the last one may stay on screen."""
        self._changes_timer.stop()
        self._prev_cache = (None, None, None)
        self._banner_dismissed = None
        self.selected = None
        self._cs = None
        self._aside = []
        self.ch_outlines.blockSignals(True)
        self.ch_outlines.setChecked(False)
        self.ch_outlines.blockSignals(False)
        self.map.canvas.clear_overlays()
        self._reset_tools()
        self.ch_head.setText("")
        self.ch_summary.setText("")
        self.ch_table.setRowCount(0)
        self.tabs.setTabText(1, "Changes")
        self.reload()

    def _reset_tools(self):
        """Every tool off and back to editing (click a pile to edit its toe): nothing half-done - a
        draft outline, a measurement, a Detect box, a handle being dragged - carries over."""
        for a in (self.act_draw, self.act_measure, self.act_detect):
            if a.isChecked():
                a.blockSignals(True)
                a.setChecked(False)
                a.blockSignals(False)
        c = self.map.canvas
        c.set_mode(MapCanvas.MODE_NONE)
        self.view3d.reset_input()
        self.view3d.set_draw(False)
        self.view3d.set_detect(False)
        key = self._view_key()
        for a in (self.act_draw, self.act_detect, self.act_edit):
            a.setEnabled(True)
        self.act_measure.setEnabled(key != "3d")
        self.act_heights.setEnabled(key != "3d")
        self.detect_hint.setVisible(False)
        for w in (self.map, self.view3d, self.table):
            w.setEnabled(True)
        if self.act_edit.isChecked():
            self._edit_toggled(True)
        else:
            self.act_edit.setChecked(True)

    def reload(self):
        self.map.load_backdrops(force=True)
        self.view3d.set_project(self.p)
        self.refresh_all()
        self._update_banner()
        self._changes_timer.start()
        todo = [q for q in self.p.stockpiles if (q.stale or q.result is None) and len(q.polygon) >= 3]
        if todo and self.p.dsm() is not None:
            self.compute(todo, modal=False)      # this survey's own volumes, never ones carried over
        if self.p.processing.get("find_piles") and self.p.dsm() is not None and not self.p.stockpiles:
            prev = self.p.previous_survey
            self.p.processing.pop("find_piles", None)
            if prev and os.path.exists(prev):
                QtCore.QTimer.singleShot(300, lambda: self._run_find(prev, "auto"))

    def refresh_all(self):
        c = self.map.canvas
        c.clear_piles()
        for pile in self.p.stockpiles:
            self._draw_pile(pile)
        self._refresh_table()
        self._fill_materials()
        if self.selected is not None and self.p.pile(self.selected) is None:
            self.selected = None
        self._load_form()
        self.view3d.refresh_piles(self.selected)
        if self.act_heights.isChecked():
            self._heights_toggled(True)        # also redraws last survey's outlines
        elif self.ch_outlines.isChecked():
            self._draw_prev_outlines()

    def _draw_pile(self, pile: Stockpile):
        col = self.p.pile_color(pile)
        self.map.canvas.set_pile(pile.id, pile.polygon, col, str(pile.id), selected=(pile.id == self.selected),
                                 fill_alpha=25 if self.act_heights.isChecked() else 70, hidden=pile.hidden_toe,
                                 bunker=pile.bunker)

    def _fill_materials(self):
        cur = self.f_mat.currentText()
        self.f_mat.blockSignals(True)
        self.f_mat.clear()
        for m in self.p.materials:
            self.f_mat.addItem(m.name)
        self.f_mat.setCurrentText(cur)
        self.f_mat.blockSignals(False)

    def _refresh_table(self):
        u = self._u()
        t = self.table
        t.setSortingEnabled(False)
        t.blockSignals(True)
        t.clear()
        t.setColumnCount(5)
        t.setHorizontalHeaderLabels(["#", "Material", u.volume, u.mass, ""])
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        t.setRowCount(len(self.p.stockpiles))
        tv = tt = 0.0
        stale = 0
        from ..core.volumes import BASE_METHOD_SHORT
        for r, pile in enumerate(sorted(self.p.stockpiles, key=lambda q: q.id)):
            it = nitem(pile.id, "{:d}")
            it.setTextAlignment(QtCore.Qt.AlignCenter)
            col = QtGui.QColor(self.p.pile_color(pile))
            it.setBackground(col)
            it.setForeground(QtGui.QColor(ink_on(col.name())))
            f = it.font()
            f.setBold(True)
            it.setFont(f)
            t.setItem(r, 0, it)
            ni = QtWidgets.QTableWidgetItem(_material_text(pile))
            ni.setFlags(ni.flags() & ~QtCore.Qt.ItemIsEditable)
            ni.setData(QtCore.Qt.UserRole, pile.id)
            ni.setToolTip(f"Pile {pile.id}: {pile.material} · base: "
                          f"{BASE_METHOD_SHORT.get(pile.base_method, pile.base_method)}"
                          "\nChange the material or give it a name under Selected pile")
            t.setItem(r, 1, ni)
            res = pile.result
            v = u.volume_from_m3(res.cut_m3) if res else None
            m = u.mass_from_kg(self.p.tonnage_kg(pile)) if res else None
            t.setItem(r, 2, nitem(v))
            t.setItem(r, 3, nitem(m))
            flag = "⟳" if (pile.stale or res is None) else ("⚠" if res.warnings else "")
            fi = titem(flag)
            if res and res.warnings:
                fi.setToolTip("\n".join(res.warnings))
            elif pile.stale:
                fi.setToolTip("Needs recomputing")
            t.setItem(r, 4, fi)
            if res:
                tv += v
                tt += m
            if pile.stale or res is None:
                stale += 1
        t.setSortingEnabled(True)
        if not getattr(self, "_sorted_once", False):
            t.sortByColumn(0, QtCore.Qt.AscendingOrder)
            self._sorted_once = True
        n = len(self.p.stockpiles)
        txt = f"{n} piles · {tv:,.0f} {u.volume} · {tt:,.0f} {u.mass}"
        if stale:
            txt += f" · {stale} need recomputing"
        self.totals.setText(txt)
        t.blockSignals(False)
        self._update_next_hint()
        self._select_row(self.selected)

    def _update_next_hint(self):
        p = self.p
        if not (p.dsm_path and os.path.exists(p.dsm_path)):
            txt = "Next: process the photos on the Process page, or load a point cloud, to see the site here."
        elif not p.stockpiles:
            txt = "Next: click 🎯 Detect, then click a pile on the map or in 3D, or use Find piles ▾ to find them all."
        elif any(q.stale or q.result is None for q in p.stockpiles):
            txt = "Working out the volumes…"
        else:
            txt = "Next: check each outline (select a pile, then ⬚ Edit toe), then make the Report."
        self.next_hint.setText(txt)

    def _select_row(self, pid):
        self.table.blockSignals(True)
        self.table.clearSelection()
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.data(QtCore.Qt.UserRole) == pid:
                self.table.selectRow(r)
                break
        self.table.blockSignals(False)

    # ------------------------------------------------------------ selection
    def _table_sel(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        if not rows:
            return
        pid = self.table.item(rows.pop(), 0).data(QtCore.Qt.UserRole)
        self.select(int(pid), from_table=True)

    def select(self, pid, from_table=False, zoom3d=True):
        old = self.selected
        self.selected = pid
        for q in (old, pid):
            pile = self.p.pile(q) if q is not None else None
            if pile:
                self._draw_pile(pile)
        if not from_table:
            self._select_row(pid)
        if self.act_edit.isChecked():
            self.map.canvas.begin_edit(pid)
        self.view3d.select(pid)
        pile = self.p.pile(pid) if pid is not None else None
        if zoom3d and pile is not None and pid != old and self.btn_zoom.isChecked():
            self._zoom_sel()
        self._load_form()

    def _zoom_text(self):
        on = self.btn_zoom.isChecked()
        self.btn_zoom.setText("✓  Zoom to pile: on" if on else "Zoom to pile: off")

    def _zoom_toggled(self, on):
        settings().setValue("zoom_to_selected", bool(on))
        self._zoom_text()
        if on:
            self._zoom_sel()

    def _zoom_sel(self):
        pile = self.p.pile(self.selected) if self.selected else None
        if pile:
            xs = [x for x, _ in pile.polygon]
            ys = [y for _, y in pile.polygon]
            m = max(max(xs) - min(xs), max(ys) - min(ys)) * 0.4
            self.map.canvas.fit((min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m))
            self.view3d.zoom_to(pile.polygon)

    def _load_form(self):
        pile = self.p.pile(self.selected) if self.selected is not None else None
        self._loading_form = True
        on = pile is not None
        for w in (self.f_name, self.f_mat, self.f_color, self.f_method, self.btn_base_all, self.f_elev, self.f_ref,
                  self.f_notes, self.btn_del):
            w.setEnabled(on)
        if not on:
            # nothing selected (or another survey was opened): show an empty form, not the last pile's values
            self.f_name.clear()
            self.f_mat.setCurrentIndex(-1)
            self.f_color.setIcon(QtGui.QIcon())
            self.f_color.setText("")
            self.f_elev.setValue(0.0)
            self.f_ref.clear()
            self.f_notes.clear()
            self.result.setText(f"<span style='color:{T['ink2']}'>Select a pile on the map, in 3D or in the table, "
                                "or draw a new one with ✏ Draw pile (D).</span>")
            self._loading_form = False
            return
        u = self._u()
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm else 1.0
        self.f_name.setText(pile.name)
        self.f_mat.setCurrentText(pile.material)
        self._show_color(pile)
        self.f_method.setCurrentIndex(self.f_method.findData(pile.base_method))
        self.f_elev.setSuffix(f" {u.length}")
        if pile.base_elevation is not None:
            self.f_elev.setValue(u.length_from_m(pile.base_elevation * um))
        elif pile.result:
            self.f_elev.setValue(u.length_from_m(pile.result.base_min * um))
        self.f_ref.setText(pile.reference_path)
        self.f_notes.setText(pile.notes)
        self._base_rows(pile.base_method)
        self._base_text(pile)
        self._loading_form = False
        self._show_result(pile)

    def _show_result(self, pile):
        u = self._u()
        r = pile.result
        if r is None:
            self.result.setText("<i>Not computed yet.</i>")
            return
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm else 1.0
        mat = self.p.material(pile.material)
        rows = [
            ("Volume (above base)", f"<b>{u.fmt_volume(r.cut_m3)}</b>"),
            ("Tonnage", f"<b>{u.fmt_mass(self.p.tonnage_kg(pile))}</b> @ {u.fmt_density(mat.density_kgm3)}"),
            ("Uncertainty (1σ)", f"± {u.fmt_volume(r.uncertainty_m3, 1)}"),
        ] + ([("Under a tree (assumed)", f"{u.fmt_volume(r.assumed_m3, 1)} over {u.fmt_area(r.assumed_area_m2)}")]
             if r.assumed_m3 > 0 or pile.hidden_toe else []) + [
            ("Below base", u.fmt_volume(r.fill_m3, 1)),
            ("Net volume", u.fmt_volume(r.net_m3)),
            ("Footprint", f"{u.fmt_area(r.area_m2)} ({u.fmt_acres(r.area_m2)})"),
            ("Max height", u.fmt_length(r.max_height_m, 1)),
            ("Base elevation", f"{u.length_from_m(r.base_min * um):,.2f} – {u.length_from_m(r.base_max * um):,.2f} {u.length}"),
            ("Top elevation", f"{u.length_from_m(r.top_elev * um):,.2f} {u.length}"),
            ("Toe roughness", f"{u.length_from_m(r.toe_roughness_m) * (12 if u.key == 'us' else 100):.1f} "
                              f"{'in' if u.key == 'us' else 'cm'} RMS ({r.toe_samples} samples, {r.toe_rejected} rejected)"),
            ("Grid", f"{u.fmt_length(r.cell_m, 3)} · {r.n_cells:,} cells"),
        ]
        change = self._change_for(pile.id)
        if change is not None:
            rows.insert(2, ("Since last survey", f"{change.symbol} {change.note or change.label}"))
        html = "<table cellspacing=3>" + "".join(
            f"<tr><td style='color:{T['ink2']};padding-right:10px'>{k}</td><td>{v}</td></tr>" for k, v in rows) + "</table>"
        if pile.stale:
            html = f"<p style='color:{T['warn_text']}'>⟳ Out of date - recomputing…</p>" + html
        if r.warnings:
            html += "<p>" + "<br>".join(f"⚠ {w}" for w in r.warnings) + "</p>"
        self.result.setText(html)

    # --------------------------------------------------------------- editing
    def _form_changed(self):
        if self._loading_form or self.selected is None:
            return
        pile = self.p.pile(self.selected)
        if pile is None:
            return
        u = self._u()
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm else 1.0
        before = (pile.material, pile.base_method, pile.base_elevation, pile.reference_path)
        pile.name = self.f_name.text().strip() or pile.name
        mat = self.f_mat.currentText().strip() or "Unassigned"
        self.p.material(mat)
        pile.material = mat
        pile.base_method = self.f_method.currentData()
        if pile.base_method == "fixed":
            pile.base_elevation = u.length_to_m(self.f_elev.value()) / um
        pile.reference_path = self.f_ref.text().strip()
        pile.notes = self.f_notes.text()
        self._base_rows(pile.base_method)
        self.state.mark_dirty()
        after = (pile.material, pile.base_method, pile.base_elevation, pile.reference_path)
        if before[1:] != after[1:]:
            pile.stale = True
            self.compute([pile])
        else:
            self._draw_pile(pile)
            self._refresh_table()
            self._show_result(pile)
            self._show_color(pile)
            self.view3d.refresh_piles()
            if before[0] != after[0]:
                self._changes_timer.start()

    def _base_rows(self, method):
        """Base elevation only for a fixed base, base surface only for a reference surface."""
        for w_, on in ((self.f_elev, method == "fixed"), (self.ref_row, method == "surface")):
            w_.setEnabled(on)
            self._form_layout.setRowVisible(w_, on)

    def _base_text(self, pile):
        """Under the base choice: what it came to for this pile."""
        from ..core.volumes import BASE_METHOD_SHORT as _bs
        r_ = pile.result
        u = self._u()
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm else 1.0
        txt = ""
        if r_ is not None:
            if getattr(r_, "auto", False):
                txt = f"Automatic chose: {_bs.get(r_.method, r_.method).lower()}"
            if abs(r_.base_max - r_.base_min) < 1e-9:
                lvl = f"level at {u.length_from_m(r_.base_min * um):,.2f} {u.length}"
                txt = f"{txt} · {lvl}" if txt else lvl[0].upper() + lvl[1:]
            if r_.toe_samples and pile.base_method in ("median", "mode", "lowest", "highest", "plane", "tin",
                                                       "auto"):
                txt += f" · from {r_.toe_samples - r_.toe_rejected:,} ground points along the toe"
        elif pile.stale or r_ is None:
            txt = "Working it out…" if self.p.dsm() is not None else ""
        self.f_base.setText(txt)

    def _base_for_all(self):
        method = self.f_method.currentData()
        if not method or not self.p.stockpiles:
            return
        if method == "fixed" and len(self.p.stockpiles) > 1:
            QtWidgets.QMessageBox.information(self, "Base", "A fixed base elevation is set pile by pile (each bin "
                                              "or pad has its own floor). Pick it for each pile instead.")
            return
        changed = []
        for q in self.p.stockpiles:
            if q.base_method != method:
                q.base_method = method
                if method == "surface" and self.selected is not None and q.id != self.selected:
                    q.reference_path = self.p.pile(self.selected).reference_path
                q.stale = True
                changed.append(q)
        if not changed:
            self._tell(f"Every pile already uses {BASE_CHOICES[method].lower()}.")
            return
        self.state.mark_dirty()
        self._tell(f"{len(changed)} pile{'s' * (len(changed) != 1)} now measured from: "
                   f"{BASE_CHOICES[method].lower()}.")
        self.compute(changed)

    def _show_color(self, pile):
        own = valid_color(pile.color)
        self.f_color.set_color(own, self.p.pile_color(pile),
                               "" if own else f"Same as {pile.material}"[:32])

    def _color_chosen(self, c: str):
        pile = self.p.pile(self.selected) if self.selected is not None else None
        if pile is None:
            return
        pile.color = c
        self.state.mark_dirty()
        self._show_color(pile)
        self._draw_pile(pile)
        self._refresh_table()
        self.view3d.refresh_piles()

    def _name_typed(self, text):
        pile = self.p.pile(self.selected) if self.selected is not None else None
        if pile is None or self._loading_form or not text.strip():
            return
        pile.name = text.strip()
        self.state.mark_dirty()
        if getattr(self, "_name_timer", None) is None:
            self._name_timer = QtCore.QTimer(self, singleShot=True, interval=400)
            self._name_timer.timeout.connect(lambda: self._renamed(self.p.pile(self._name_pid))
                                             if self.p.pile(self._name_pid) else None)
        self._name_pid = pile.id
        self._name_timer.start()

    def _renamed(self, pile):
        """Show a new name in the table and on the map without rebuilding the form."""
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 1)
            if it and it.data(QtCore.Qt.UserRole) == pile.id and it.text() != _material_text(pile):
                it.setText(_material_text(pile))
        self.table.blockSignals(False)
        self._draw_pile(pile)
        self.view3d.refresh_piles()
        self._changes_timer.start()

    def _table_edited(self, item):
        if item.column() != 1:
            return
        pid = item.data(QtCore.Qt.UserRole)
        pile = self.p.pile(pid) if pid is not None else None
        if pile is None:
            return
        name = item.text().strip()
        if not name:
            self.table.blockSignals(True)
            item.setText(pile.name)
            self.table.blockSignals(False)
            return
        if name != pile.name:
            pile.name = name
            self.state.mark_dirty()
            if self.selected == pid:
                self._loading_form = True
                self.f_name.setText(name)
                self._loading_form = False
            self._draw_pile(pile)
            self.view3d.refresh_piles()

    def _table_menu(self, pos):
        it = self.table.itemAt(pos)
        if it is None:
            return
        row = it.row()
        pid = self.table.item(row, 0).data(QtCore.Qt.UserRole)
        self.select(int(pid))
        m = QtWidgets.QMenu(self)
        m.addAction("Rename…", lambda: (self.f_name.setFocus(), self.f_name.selectAll()))
        m.addAction("Zoom to", self._zoom_sel)
        m.addAction("Change colour…", lambda: self.f_color.showMenu())
        pile = self.p.pile(int(pid))
        near = self.p.touching(pile) if pile is not None and self.p.dsm() is not None else []
        if near:
            jm = m.addMenu("One pile, not two: join with")
            for o in near:
                jm.addAction(f"{o.id} {o.name if o.own_name else ''}".strip(), lambda o=o: self.join_piles(int(pid), o.id))
        m.addAction("Split in two…", lambda: self.start_split(int(pid)))
        bm = m.addMenu("In a bunker")
        bm.addAction("Square it to the bunker's walls", lambda: self.square_bunker(int(pid)))
        bm.addAction("Click the bunker's walls…", lambda: self.start_bunker(int(pid)))
        if pile is not None and pile.bunker:
            bm.addAction("Not in a bunker", lambda: self.clear_bunker(int(pid)))
        m.addAction("Toe hidden under a tree: mark it…", lambda: self.start_hidden(int(pid)))
        if pile is not None and pile.hidden_toe:
            m.addAction("Clear the hidden toe", lambda: self.clear_hidden(int(pid)))
        m.addSeparator()
        m.addAction("Delete pile", self.delete_selected)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _pick_ref(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Base surface (GeoTIFF)", "", "GeoTIFF (*.tif *.tiff)")
        if f:
            self.f_ref.setText(f)
            self._form_changed()

    def join_piles(self, keep: int, other: int):
        a, b = self.p.pile(keep), self.p.pile(other)
        if a is None or b is None:
            return
        if QtWidgets.QMessageBox.question(self, "One pile, not two",
                                          f"Join pile {a.id} and pile {b.id} into one? It keeps pile {a.id}'s name "
                                          "and material.") != QtWidgets.QMessageBox.Yes:
            return
        near = [n for q in (a, b) for n in self.p.touching(q) if n.id not in (a.id, b.id)]
        try:
            q = self.p.merge_piles(keep, other)
        except ValueError as exc:
            QtWidgets.QMessageBox.information(self, "Join piles", str(exc))
            return
        self.map.canvas.end_edit()
        self.map.canvas.remove_pile(other)
        self.state.mark_dirty()
        self.compute([q] + near)
        self.refresh_all()
        self.select(q.id)
        self._changes_timer.start()

    def start_split(self, pid: int):
        """Draw the dividing line across the pile (click points, double-click or right-click to finish)."""
        self._split_id, self._hide_id, self._bunk_id = pid, None, None
        self.map.canvas.min_points = 2
        self.act_draw.setChecked(True)
        self._tell(f"Split pile {pid}: click on one side of the pile, then the other, along where it divides "
                   "(e.g. the low point between two piles); double-click to finish. Esc cancels.")

    def _split_done(self, pts):
        pid, self._split_id = self._split_id, None
        self.map.canvas.min_points = 3
        self.act_draw.setChecked(False)
        try:
            one, two = self.p.split_pile(pid, pts)
        except ValueError as exc:
            QtWidgets.QMessageBox.information(self, "Split pile", str(exc))
            return
        self.state.mark_dirty()
        self.refresh_all()
        self.compute([one, two])
        self.select(two.id)
        self._changes_timer.start()

    def square_bunker(self, pid: int):
        """Square the pile's outline to its bunker's three walls, found as straight ridges round it."""
        from ..core import bunkers as BK
        pile, dsm = self.p.pile(pid), self.p.dsm()
        if pile is None or dsm is None:
            return
        got = BK.square_pile(dsm, pile.polygon)
        if got is None:
            if QtWidgets.QMessageBox.question(
                    self, "In a bunker", "Couldn't find three straight walls round this pile (they may be buried "
                    "under it or too low to see).\n\nClick the walls on the map instead?") == \
                    QtWidgets.QMessageBox.StandardButton.Yes:
                self.start_bunker(pid)
            return
        self._set_bunker(pile, *got)

    def _set_bunker(self, pile, polygon, walls):
        pile.polygon, pile.bunker, pile.hidden_toe = polygon, walls, []
        pile.stale = True
        self.state.mark_dirty()
        self.compute([pile])
        self.refresh_all()
        self.select(pile.id)
        self._tell(f"Pile {pile.id} is squared to its bunker: straight along the walls, measured straight down at "
                   "them from the ground at the open face.")

    def start_bunker(self, pid: int):
        """Click the bunker's three walls: the open end of one side wall, the two back corners, the other open end."""
        self._bunk_id, self._hide_id, self._split_id = pid, None, None
        self.map.canvas.min_points = 4
        self.act_draw.setChecked(True)
        self._tell(f"Bunker of pile {pid}: click the open end of one side wall, the back corner along it, the other "
                   "back corner, then double-click the open end of the other side wall. Esc cancels.")

    def _bunker_done(self, pts):
        pid, self._bunk_id = self._bunk_id, None
        self.map.canvas.min_points = 3
        self.act_draw.setChecked(False)
        pile, dsm = self.p.pile(pid), self.p.dsm()
        if pile is None or dsm is None:
            return
        from ..core import bunkers as BK
        try:
            walls = BK.from_taps(list(pts)[:4] if len(pts) >= 4 else pts)
            self._set_bunker(pile, BK.squared(pile.polygon, walls, dsm.unit_m), walls)
        except ValueError as exc:
            QtWidgets.QMessageBox.information(self, "In a bunker", str(exc))

    def clear_bunker(self, pid: int):
        pile = self.p.pile(pid)
        if pile is None:
            return
        pile.bunker = []
        pile.stale = True
        self.state.mark_dirty()
        self.compute([pile])
        self.refresh_all()
        self.select(pid)

    def start_hidden(self, pid: int):
        """Mark the stretch of toe a tree hides: click where it starts on the outline, then where it ends."""
        self._hide_id, self._split_id, self._bunk_id = pid, None, None
        self.map.canvas.min_points = 2
        self.act_draw.setChecked(True)
        self._tell(f"Hidden toe of pile {pid}: first move the outline out under the tree to where the toe should "
                   "be (Edit toe). Then click the outline where the tree starts to cover the toe, and double-click "
                   "where it stops. The toe between is assumed from the toe either side, and the pile under the "
                   "leaves from what can be seen of it. Esc cancels.")

    def _hidden_done(self, pts):
        pid, self._hide_id = self._hide_id, None
        self.map.canvas.min_points = 3
        self.act_draw.setChecked(False)
        pile = self.p.pile(pid)
        if pile is None:
            return
        from ..core.volumes import outline_stretch
        old = list(pile.hidden_toe)
        pile.hidden_toe = old + [outline_stretch(pile.polygon, pts[0], pts[-1])]
        try:
            self.p.compute_pile(pile)
        except ValueError as exc:
            pile.hidden_toe = old
            QtWidgets.QMessageBox.information(self, "Hidden toe", str(exc))
            return
        self.state.mark_dirty()
        self.refresh_all()
        self.select(pid)

    def clear_hidden(self, pid: int):
        pile = self.p.pile(pid)
        if pile is None:
            return
        pile.hidden_toe = []
        pile.stale = True
        self.state.mark_dirty()
        self.compute([pile])
        self.refresh_all()
        self.select(pid)

    def _new_polygon(self, pts):
        if getattr(self, "_bunk_id", None) is not None:
            return self._bunker_done(pts)
        if getattr(self, "_hide_id", None) is not None:
            return self._hidden_done(pts)
        if getattr(self, "_split_id", None) is not None:
            return self._split_done(pts)
        if self.p.dsm() is None:
            QtWidgets.QMessageBox.information(self, "Stockpiles", "Load or process a surface (DSM) first.")
            return
        pid = self.p.next_pile_id()
        last = self.p.stockpiles[-1] if self.p.stockpiles else None
        pile = Stockpile(id=pid, name=str(pid), polygon=[tuple(map(float, q)) for q in pts],
                         material=last.material if last else "Unassigned",
                         base_method=self._base_for_new())
        self.p.stockpiles.append(pile)
        self.state.mark_dirty()
        old = self.selected
        self.selected = pid
        if old is not None and self.p.pile(old):
            self._draw_pile(self.p.pile(old))
        self._draw_pile(pile)
        self.view3d.refresh_piles(pid)
        self.compute([pile])

    def _pile_edited(self, pid, pts):
        pile = self.p.pile(pid)
        if pile is None:
            return
        pile.polygon = pts
        if pile.hidden_toe:
            from ..core.volumes import hidden_toe_after
            dsm = self.p.dsm()
            pile.hidden_toe = hidden_toe_after(pile.hidden_toe, pts, 0.3 / (dsm.unit_m if dsm else 1.0))
        pile.stale = True
        self.state.mark_dirty()
        self._draw_pile(pile)
        self.view3d.update_pile(pile)
        self.compute([pile])

    def extend_toe(self, x, y):
        """Edit toe: a click on the ground just outside the selected pile grows its toe out to there (for a
        pile whose outline stops short of where it meets the ground). Click again to keep adding."""
        if not self.act_edit.isChecked() or self.selected is None:
            return
        pile = self.p.pile(self.selected)
        if pile is None or len(pile.polygon) < 3:
            return
        from ..core.volumes import extend_outline, extend_reach
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm else 1.0
        pts = extend_outline(pile.polygon, (x, y), extend_reach(pile.polygon, um))
        if pts is None:
            self.state.status.emit("To add to a pile's toe, click the ground just outside it (Edit toe).")
            return
        self._pile_edited(pile.id, pts)
        self.map.canvas.begin_edit(pile.id)
        self.view3d.refresh_piles(pile.id)
        self.state.status.emit(f"Toe of {pile.name} taken out to where you clicked · keep clicking around it "
                               "to add more")

    def _pile_edited_3d(self, pid, pts):
        """A toe edited in 3D: same as a 2D edit, then refresh the 2D handles."""
        self._pile_edited(pid, pts)
        if self.act_edit.isChecked() and self.selected == pid:
            self.map.canvas.begin_edit(pid)

    def _delete_key(self):
        """Delete on the map: the toe points selected, when there are any; otherwise the pile (asked first)."""
        c = self.map.canvas
        if c.edit_sel:
            c.delete_selected_points()
            return
        self.delete_selected()

    def _points_selected(self, n: int):
        if n < 0:
            self._tell("An outline needs at least three points: select fewer to delete.")
        elif n == 1:
            self._tell("1 point selected. Shift-click another to select all the points between them; "
                       "Delete removes them, Esc clears.", tip=False)
        elif n > 1:
            self._tell(f"{n} points selected. Delete removes them (right-click one: Delete the selected points), "
                       "Esc clears.", tip=False)

    def delete_selected(self):
        if self.selected is None:
            return
        pile = self.p.pile(self.selected)
        if pile is None:
            return
        if QtWidgets.QMessageBox.question(self, "Delete", f"Delete pile {pile.id} '{pile.name}'?") \
                != QtWidgets.QMessageBox.Yes:
            return
        self.map.canvas.end_edit()
        self.p.stockpiles.remove(pile)
        self.map.canvas.remove_pile(pile.id)
        self.selected = None
        self.state.mark_dirty()
        self.refresh_all()
        self._changes_timer.start()

    # ----------------------------------------------------------------- tools
    def _draw_toggled(self, on):
        if on:
            self.act_measure.setChecked(False)
            self.act_edit.setChecked(False)
            self.act_detect.setChecked(False)
            self.map.canvas.set_mode(MapCanvas.MODE_DRAW)
            if self.map.isVisible():
                self.map.canvas.setFocus()
            elif self.view3d.view is not None:
                self.view3d.view.setFocus()
        else:
            self._split_id = self._hide_id = self._bunk_id = None
            self.map.canvas.min_points = 3
            if self.map.canvas.mode == MapCanvas.MODE_DRAW:
                self.map.canvas.set_mode(MapCanvas.MODE_NONE)
            self._back_to_edit()
        self.view3d.set_draw(on)

    def _measure_toggled(self, on):
        if on:
            self.act_draw.setChecked(False)
            self.act_edit.setChecked(False)
            self.act_detect.setChecked(False)
            self.map.canvas.set_mode(MapCanvas.MODE_MEASURE)
            self.map.canvas.setFocus()
        else:
            if self.map.canvas.mode == MapCanvas.MODE_MEASURE:
                self.map.canvas.set_mode(MapCanvas.MODE_NONE)
            self._back_to_edit()

    def _back_to_edit(self):
        """No tool on any more: clicking a pile edits its toe again."""
        if not any(a.isChecked() for a in (self.act_draw, self.act_measure, self.act_detect, self.act_edit)):
            QtCore.QTimer.singleShot(0, lambda: None if any(a.isChecked() for a in (
                self.act_draw, self.act_measure, self.act_detect)) else self.act_edit.setChecked(True))

    def _edit_toggled(self, on):
        if on:
            self.act_draw.setChecked(False)
            self.act_measure.setChecked(False)
            self.act_detect.setChecked(False)
            if self.selected is not None:
                self.map.canvas.begin_edit(self.selected)
        else:
            self.map.canvas.end_edit()
        self.view3d.set_edit(on)

    def _detect_toggled(self, on):
        if on:
            self.act_draw.setChecked(False)
            self.act_measure.setChecked(False)
            self.act_edit.setChecked(False)
            self.map.canvas.set_mode(MapCanvas.MODE_DETECT)
            if self.map.isVisible():
                self.map.canvas.setFocus()
            elif self.view3d.view is not None:
                self.view3d.view.setFocus()
        else:
            if self.map.canvas.mode == MapCanvas.MODE_DETECT:
                self.map.canvas.set_mode(MapCanvas.MODE_NONE)
            self._back_to_edit()
        self.view3d.set_detect(on)
        self.detect_hint.setVisible(on and self.map.isVisible())

    def _tool_ended(self):
        """Esc on the map or in 3D: leave the tool in use."""
        for a in (self.act_draw, self.act_measure, self.act_detect):
            if a.isChecked():
                a.setChecked(False)

    def _heights_toggled(self, on):
        c = self.map.canvas
        c.clear_overlays()
        for pile in self.p.stockpiles:
            self._draw_pile(pile)
        if self.ch_outlines.isChecked():
            self._draw_prev_outlines(clear=False)
        if not on or self.p.dsm() is None:
            return
        piles = list(self.p.stockpiles)
        proj = self.p

        def job(progress):
            from ..core.surface import Surface
            dsm = Surface(proj.dsm_path)
            out = []
            try:
                for i, pile in enumerate(piles):
                    try:
                        dh, b = proj.pile_heightmap(pile, dsm=dsm, refs={})
                        out.append((dh, b))
                    except Exception:
                        pass
                    progress(int(100 * (i + 1) / max(len(piles), 1)))
            finally:
                dsm.close()
            return out

        def done(maps):
            if self.p is not proj or not self.act_heights.isChecked():
                return
            hmax = max((float(np.nanmax(dh)) for dh, _ in maps if np.isfinite(dh).any()), default=1.0)
            from ..core.mapping import HEIGHT_CMAP
            for dh, b in maps:
                v = np.where(dh > 0, dh, np.nan).astype(float)
                c.add_overlay_image(rgba_from_cmap(v, HEIGHT_CMAP, 0, hmax, 0.9), b, z=10)
            u = self._u()
            self.state.status.emit(f"Height above base: light = 0, dark = {u.fmt_length(hmax, 1)}")

        self._jobs.append(run_task(self, job, done, "Height maps", modal=False))

    def auto_detect(self):
        if self.p.dsm() is None:
            QtWidgets.QMessageBox.information(self, "Auto-detect", "Load or process a surface (DSM) first.")
            return
        proj = self.p
        ask, method = ask_outlines(), self._base_for_new()
        ignored = list(proj.ignored)
        outlined = [list(q.polygon) for q in proj.stockpiles if q.polygon and len(q.polygon) >= 3]

        def job(progress):
            from ..core.detect import detect_site
            from ..core.project import is_ignored
            from ..core.surface import Surface
            dsm = Surface(proj.dsm_path)
            try:
                _sun(dsm, proj.ortho_path or None, proj.images)
                cands = detect_site(dsm, proj.ortho_path or None,
                                    progress=lambda v: progress(int(v * (0.55 if ask else 0.8)), "Finding the piles"))
                # leave out what was marked Not a pile, and the piles already outlined
                cands = [c for c in cands if c.is_pile and not is_ignored(ignored, c.polygon)
                         and not is_ignored(outlined, c.polygon, 0.3)]
                found = self._check_found(dsm, proj.ortho_path or None, method, cands, progress, 55, 80) if ask \
                    else [(c, None) for c in cands]
                return found, self._previews(dsm, proj.ortho_path or None, method, [c for c, _d in found],
                                             progress, 80)
            finally:
                dsm.close()

        def done(res):
            if self.p is not proj:
                return
            found, previews = res
            if not found:
                QtWidgets.QMessageBox.information(
                    self, "Auto-detect", "No new stockpiles found.\n\nIf a pile was missed, click it with "
                    "🎯 Detect (A) or draw it with Draw pile (D).")
                return
            from .review_found import ADD, IGNORE, FoundPilesDialog
            d = FoundPilesDialog(previews, self, measure=self._measure_outline(method))
            if d.exec() != QtWidgets.QDialog.Accepted:
                return
            found = self._take_edits(found, d)
            for (c, _dbt), st in zip(found, d.states):
                if st == IGNORE:
                    self._ignore(c.polygon)
            approved = [fd for fd, st in zip(found, d.states) if st == ADD]
            cands = self._resolve(approved)
            if cands is None:
                return
            from ..core.project import is_ignored
            from ..core.detect import hidden_of
            um = proj.dsm().unit_m if proj.dsm() is not None else 1.0
            polys = [(c.polygon, c.metrics.get("bunker") or [], hidden_of(c, c.polygon, um)) for c in cands if c.is_pile]
            existing = [list(q.polygon) for q in proj.stockpiles if q.polygon and len(q.polygon) >= 3]
            added = []
            for poly, walls, hidden in polys:
                if is_ignored(existing, poly, 0.3):                 # already outlined
                    continue
                pid = proj.next_pile_id()
                pile = Stockpile(id=pid, name=str(pid), polygon=poly, material="Unassigned", base_method=method,
                                 bunker=[tuple(p) for p in walls], hidden_toe=hidden)
                existing.append(list(poly))
                proj.stockpiles.append(pile)
                added.append(pile)
            self.state.mark_dirty()
            self._update_ignored_action()
            self._drop_overlays([it for _q, items in self._aside for it in items])
            self._aside = []
            self.refresh_all()
            if added:
                self._tell(f"Added {len(added)} pile{'s' * (len(added) != 1)}. Next: rename them and set their "
                           "materials.")
                self.compute(added)

        run_task(self, job, done, "Auto-detect stockpiles")

    # ------------------------------------------------------------ sample for support
    def save_sample(self):
        """Save the part of the site the map shows now (with its pile outlines) as a small zip."""
        from ..core.exports import export_sample
        dsm = self.p.dsm()
        if dsm is None:
            QtWidgets.QMessageBox.information(self, "Save a sample", "Load or process a surface (DSM) first.")
            return
        if not self.map.isVisible():
            self.show_view("both")
        bounds = self.map.canvas.visible_bounds()
        w, h = bounds[2] - bounds[0], bounds[3] - bounds[1]
        u = getattr(dsm, "unit_m", 1.0) or 1.0
        if max(w, h) * u > 600:
            r = QtWidgets.QMessageBox.question(
                self, "Save a sample",
                f"The map shows an area {w * u:,.0f} m across. A sample works best zoomed in on one or two "
                "piles (the file stays small and keeps full detail).\n\nSave this whole area anyway?")
            if r != QtWidgets.QMessageBox.Yes:
                return
        name = (self.p.name or "site").replace(" ", "_")
        start = os.path.join(self.p.folder, f"{name}_sample.zip")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save a sample", start, "Zip file (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            export_sample(dsm, bounds, path, self.p.stockpiles, note=f"Project: {self.p.name}",
                          ortho_path=self.p.ortho_path or None)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Save a sample", f"Could not save the sample:\n{exc}")
            return
        mb = os.path.getsize(path) / 1e6
        QtWidgets.QMessageBox.information(
            self, "Save a sample",
            f"Saved {os.path.basename(path)} ({mb:.1f} MB).\n\nSend it along with a screenshot and a note "
            "of which pile is wrong (and where its toe really is).")

    # ------------------------------------------------------------ Detect tool
    def _detect_ready(self) -> bool:
        if self.p.dsm() is None:
            QtWidgets.QMessageBox.information(self, "Detect", "Load or process a surface (DSM) first.")
            return False
        if self._detect_job is not None and self._detect_job.isRunning():
            self._tell("Still working on the last one…")
            return False
        return True

    def _tell(self, msg: str, tip: bool = True):
        """A short message in the status bar, and by the mouse (where the eye is)."""
        self.state.status.emit(msg)
        if tip and self.isVisible():
            QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), msg, self, QtCore.QRect(), 5000)

    ASIDE_LABELS = {"structure": "✕ not a pile", "vegetation": "✕ trees", "thin": "✕ berm?"}

    def _in_units(self, text: str) -> str:
        """Lengths in a detection message ('4.1 m') in the project's units."""
        import re
        u = self._u()
        return re.sub(r"(\d+(?:\.\d+)?) m\b", lambda m_: u.fmt_length(float(m_.group(1)), 1), text)

    def _show_set_aside(self, cands, preview=False) -> list:
        """As a preview, dashed outlines of an outline about to be used. Returns the map items.
        (Things that are not piles are not marked on the map: they are simply left out.)"""
        if not preview:
            return []
        c_ = self.map.canvas
        shown = []
        for c in cands:
            poly = _poly(c.polygon)
            if not preview:
                self._forget_aside(poly)                # an earlier mark for the same thing
            items = [c_.add_overlay_polygon(c.polygon, "#ffcc00" if preview else "#ffffff", 2.2, dashed=True)]
            if not preview and poly is not None:
                x0, y0, x1, _y1 = poly.bounds
                it = c_.add_overlay_text(0.5 * (x0 + x1), y0, self.ASIDE_LABELS.get(c.kind, "✕ not a pile"))
                it.setAnchor((0.5, 0.0))               # just under it, so the thing itself stays visible
                it.setToolTip(f"Set aside: {self._in_units(c.reason)}. Click it with 🎯 Detect to add it anyway.")
                items.append(it)
                self._aside.append((poly, items))
            shown += items
        return shown

    def _forget_aside(self, poly):
        """Take away the dashed marks of set-aside things that ``poly`` covers."""
        c_ = self.map.canvas
        keep = []
        for q, items in self._aside:
            live = [it for it in items if it in c_.overlay_items]
            if not live:
                continue
            if poly is not None and q is not None and q.intersects(poly) and \
                    q.intersection(poly).area > 0.3 * min(q.area, poly.area):
                self._drop_overlays(live)
            else:
                keep.append((q, live))
        self._aside = keep

    def _drop_overlays(self, items):
        c_ = self.map.canvas
        for it in items:
            if it in c_.overlay_items:
                c_.vb.removeItem(it)
                c_.overlay_items.remove(it)

    def detect_at(self, x: float, y: float):
        """Detect tool: outline the pile under a click (map or 3D)."""
        if not self._detect_ready():
            return
        proj = self.p
        dsm_path, ortho = proj.dsm_path, proj.ortho_path or None
        photos = list(proj.images)

        ask, method = ask_outlines() or confirm_clicks(), self._base_for_new()
        always = confirm_clicks()

        def job(progress):
            from ..core.detect import NoPileHere, detect_at
            from ..core.surface import Surface
            dsm = Surface(dsm_path)
            try:
                _sun(dsm, ortho, photos)
                if ask:
                    return _doubts(dsm, ortho, method, [((x, y), None)], always=always)[0]
                return detect_at(dsm, x, y, ortho), None
            except NoPileHere as exc:
                return str(exc)
            finally:
                dsm.close()

        def finish(res):
            if self.p is not proj:
                return
            if isinstance(res, str):
                self._tell(res)
                return
            c = self._pick_outline(*res)
            if c is NOT_A_PILE:
                self._tell("Marked as not a pile: searches will leave it out. (Find piles ▸ Forget the spots "
                           "marked Not a pile undoes this.)")
            elif c is not None:
                self._add_detected(c, (x, y))

        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        self.state.status.emit("Finding the pile…")
        w = run_task(self, job, finish, "Detect", modal=False)
        w.finished.connect(QtWidgets.QApplication.restoreOverrideCursor)
        self._detect_job = w

    def _base_for_new(self) -> str:
        """New piles are measured the way the survey's other piles are (a fixed elevation or a reference
        surface belongs to one pile, so those aren't carried over)."""
        kinds = {q.base_method for q in self.p.stockpiles} - {"fixed", "surface"}
        return kinds.pop() if len(kinds) == 1 else "auto"

    @staticmethod
    def _check_found(dsm, ortho, method, cands, progress, lo, hi=100):
        """(Worker) double-check the outlines of the piles found: [(candidate, doubt or None)]."""
        from shapely.geometry import Polygon
        piles = [c for c in cands if c.kind == "pile"][:MAX_CHECKED]
        todo = []
        for c in piles:
            pt = Polygon(c.polygon).buffer(0).representative_point()
            todo.append(((pt.x, pt.y), c))
        checked = _doubts(dsm, ortho, method, todo, progress, lo, hi)
        done = {id(c) for _pt, c in todo}
        return checked + [(c, None) for c in cands if id(c) not in done]

    def _previews(self, dsm, ortho, method, cands, progress, lo):
        """(Worker) a picture, area and volume for each pile found, for the review."""
        from ..core.volumes import compute_volume
        from .outline_choice import option_background
        u = self._u()
        out = []
        for i, c in enumerate(cands):
            progress(lo + int((100 - lo) * i / max(len(cands), 1)), "Getting the piles ready to review")
            rgb, extent = option_background(dsm, ortho, [c.polygon], max_px=700)
            lines = []
            try:
                lines.append(f"Volume {u.fmt_volume(compute_volume(dsm, c.polygon, method).cut_m3)}")
            except Exception:  # noqa: BLE001
                pass
            lines.append(f"Area {u.fmt_area(c.area_m2)}")
            note = c.metrics.get("note", "")
            if note:
                lines.append(self._in_units(note[0].upper() + note[1:]))
            x0, y0, x1, y1 = extent
            others = [o.polygon for o in cands if o is not c and any(
                x0 <= x <= x1 and y0 <= y <= y1 for x, y in o.polygon)]
            out.append({"polygon": c.polygon, "rgb": rgb, "extent": extent, "lines": lines, "others": others})
        return out

    def _measure_outline(self, method):
        """For the review of piles found: the area and volume of an outline edited there."""
        dsm = self.p.dsm()
        u = self._u()

        def lines(poly):
            from shapely.geometry import Polygon
            from ..core.volumes import compute_volume
            out = []
            if dsm is None:
                return out
            try:
                out.append(f"Volume {u.fmt_volume(compute_volume(dsm, poly, method).cut_m3)}")
            except Exception:  # noqa: BLE001
                pass
            out.append(f"Area {u.fmt_area(Polygon(poly).area * dsm.unit_m ** 2)}")
            return out
        return lines

    def _take_edits(self, found, d):
        """The toes edited in the review: those outlines are the ones added (and not asked about again)."""
        from shapely.geometry import Polygon
        dsm = self.p.dsm()
        um = dsm.unit_m if dsm is not None else 1.0
        out = list(found)
        for i in sorted(d.edited):
            c, _dbt = out[i]
            c.polygon = [tuple(map(float, q)) for q in d.polygons[i]]
            try:
                c.area_m2 = Polygon(c.polygon).area * um * um
            except Exception:  # noqa: BLE001
                pass
            c.metrics = dict(c.metrics, note="")
            out[i] = (c, None)
        return out

    def _option_lines(self, doubt):
        u = self._u()
        ch, vols = doubt["choices"], doubt["vols"]
        v0 = vols[0]
        out = []
        for c, v in zip(ch, vols):
            lines = [f"Area {u.fmt_area(c.area_m2)}"]
            if v is not None:
                txt = f"Volume {u.fmt_volume(v)}"
                if c.key != "suggested" and v0:
                    d = (v - v0) / v0 * 100
                    txt += f"  ({abs(d):.0f}% {'more' if d > 0 else 'less'} than outline 1)"
                lines.append(txt)
            note = c.candidate.metrics.get("note", "")
            if note:
                lines.append(self._in_units(note[0].upper() + note[1:]))
            out.append(lines)
        return out

    def _pick_outline(self, cand, doubt, heading="", skip_text=""):
        """The outline the user picks when there is a doubt (None = cancelled)."""
        if doubt is None:
            return cand
        from .outline_choice import OutlineChoiceDialog
        QtWidgets.QApplication.restoreOverrideCursor()
        d = OutlineChoiceDialog(doubt["choices"], self._option_lines(doubt), doubt["rgb"], doubt["extent"],
                                heading, skip_text, self)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return None
        if d.ignored:
            self._ignore(doubt["choices"][0].candidate.polygon)
            return NOT_A_PILE
        return doubt["choices"][d.choice].candidate

    def _ignore(self, polygon):
        """Remember a spot marked Not a pile, so searches leave it out."""
        self.p.ignored.append([(float(x), float(y)) for x, y in polygon])
        self.state.mark_dirty()

    def _unignore(self, poly):
        """A pile added where a spot was marked Not a pile: that mark is wrong, drop it."""
        from ..core.project import is_ignored
        if poly is not None and self.p.ignored:
            coords = list(poly.exterior.coords)
            self.p.ignored = [g for g in self.p.ignored if not is_ignored([g], coords)]

    def _update_ignored_action(self):
        n = len(self.p.ignored) if self.p else 0
        self.act_forget_ignored.setEnabled(n > 0)
        self.act_forget_ignored.setText(f"Forget the spots marked Not a pile ({n})" if n else
                                        "Forget the spots marked Not a pile")

    def _forget_ignored(self):
        if self.p and self.p.ignored:
            n = len(self.p.ignored)
            self.p.ignored = []
            self.state.mark_dirty()
            self._tell(f"Forgot {n} spot{'s' * (n != 1)} marked Not a pile: searches will look at them again.")

    def _resolve(self, found):
        """Ask about each pile whose outline is in doubt, one after another. Returns the candidates."""
        n = sum(1 for _c, dbt in found if dbt is not None)
        out, k = [], 0
        for cand, doubt in found:
            if doubt is not None:
                k += 1
                c = self._pick_outline(cand, doubt, f"Pile {k} of {n} to check" if n > 1 else "",
                                       "Keep the suggested one")
                if c is NOT_A_PILE:
                    continue
                cand = c if c is not None else cand
            out.append(cand)
        return out

    def _add_detected(self, c, click):
        """Add a pile found by a click, or give an existing pile there the new outline."""
        from shapely.geometry import Point
        from shapely.ops import unary_union
        from ..core.detect import KIND_LABELS
        new = _poly(c.polygon)
        if new is None:
            self._tell("No clear outline there.")
            return
        # a pile here already? (the click inside its toe, or much of the new outline on it)
        pt = Point(*click)
        same, best = None, 0.3
        for pile in self.p.stockpiles:
            ep = _poly(pile.polygon)
            if ep is None:
                continue
            share = ep.intersection(new).area / max(min(ep.area, new.area), 1e-12)
            if ep.contains(pt):
                share += 1.0
            if share > best:
                same, best = pile, share
        if c.kind != "pile":
            what = KIND_LABELS.get(c.kind, c.kind)
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, "Detect",
                                        f"That looks like a {what}, not a stockpile:\n{self._in_units(c.reason)}.",
                                        parent=self)
            box.setInformativeText("Add it as a pile anyway?")
            yes = box.addButton("Add as a pile", QtWidgets.QMessageBox.AcceptRole)
            box.addButton("Don't add", QtWidgets.QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is not yes:
                return
            self._forget_aside(new)
        note = c.metrics.get("note", "")
        if same is not None:
            shown = self._show_set_aside([c], preview=True)
            r = QtWidgets.QMessageBox.question(
                self, "Detect", f"Pile {same.id} '{same.name}' is already here.\n\nGive it the outline just found "
                                "(dashed yellow)? Its name, material and base stay the same.")
            self._drop_overlays(shown)
            if r != QtWidgets.QMessageBox.Yes:
                return
            others = [q for q in (_poly(p.polygon) for p in self.p.stockpiles if p is not same) if q is not None]
            poly = _largest(new.difference(unary_union(others))) if others else new
            if poly is None:
                self._tell("The piles around it cover all of that outline.")
                return
            self.map.canvas.end_edit()
            self._forget_aside(poly)
            same.polygon = _coords(poly)
            same.bunker = [tuple(p) for p in c.metrics.get("bunker") or []]
            same.hidden_toe = _hidden(self.p, c, same.polygon)
            same.stale = True
            self.state.mark_dirty()
            self._draw_pile(same)
            self.view3d.update_pile(same)
            self.select(same.id, zoom3d=False)
            self.compute([same])
            msg = f"New outline for pile {same.id} '{same.name}'"
        else:
            others = [q for q in (_poly(p.polygon) for p in self.p.stockpiles) if q is not None]
            poly = _largest(new.difference(unary_union(others))) if others else new
            if poly is None or poly.area < 0.5 * new.area:
                self._tell("That pile is already outlined.")
                return
            pid = self.p.next_pile_id()
            pile = Stockpile(id=pid, name=str(pid), polygon=_coords(poly), material="Unassigned",
                             base_method="auto", bunker=[tuple(p) for p in c.metrics.get("bunker") or []])
            pile.hidden_toe = _hidden(self.p, c, pile.polygon)
            self._forget_aside(poly)
            self._unignore(poly)
            self.p.stockpiles.append(pile)
            self.state.mark_dirty()
            self._draw_pile(pile)
            self.view3d.refresh_piles(pid)
            self.select(pid, zoom3d=False)
            self.compute([pile])
            msg = f"Added pile {pid}: {self._u().fmt_area(c.area_m2)}"
        self._changes_timer.start()
        self._tell(f"{msg}. Note: {note}." if note else msg, tip=bool(note))

    def detect_area(self, area):
        """Detect tool: every pile in a box dragged on the map or in 3D."""
        if not self._detect_ready():
            return
        proj = self.p
        dsm_path, ortho = proj.dsm_path, proj.ortho_path or None
        photos = list(proj.images)

        ask, method = ask_outlines(), self._base_for_new()
        ignored = list(proj.ignored)

        def job(progress):
            from ..core.detect import detect_in_area
            from ..core.project import is_ignored
            from ..core.surface import Surface
            dsm = Surface(dsm_path)
            try:
                _sun(dsm, ortho, photos)
                cands = detect_in_area(dsm, area, ortho,
                                       progress=lambda v: progress(int(v * (0.5 if ask else 0.7)),
                                                                   "Finding the piles in the box"))
                cands = [c for c in cands if not is_ignored(ignored, c.polygon)]
                piles = [c for c in cands if c.kind == "pile"]
                aside = [c for c in cands if c.kind != "pile"]
                found = self._check_found(dsm, ortho, method, piles, progress, 50, 75) if ask \
                    else [(c, None) for c in piles]
                previews = self._previews(dsm, ortho, method, [c for c, _d in found], progress, 75 if ask else 70)
                return found, previews, aside
            finally:
                dsm.close()

        def finish(res):
            if self.p is not proj:
                return
            found, previews, aside = res
            if not found:
                self._add_detected_area(aside)
                return
            from .review_found import ADD, IGNORE, FoundPilesDialog
            d = FoundPilesDialog(previews, self, measure=self._measure_outline(method))
            if d.exec() != QtWidgets.QDialog.Accepted:
                self.state.status.emit("Nothing added.")
                return
            found = self._take_edits(found, d)
            for (c, _dbt), st in zip(found, d.states):
                if st == IGNORE:
                    self._ignore(c.polygon)
            self._update_ignored_action()
            approved = [fd for fd, st in zip(found, d.states) if st == ADD]
            cands = self._resolve(approved) if ask else [c for c, _d in approved]
            if cands is not None:
                self._add_detected_area(list(cands) + aside)

        self.state.status.emit("Finding the piles in the box…")
        self._detect_job = run_task(self, job, finish, "Finding piles", modal=True)

    def find_in_area(self):
        """Find piles: turn on the Detect tool so a box can be dragged over the piles."""
        if not self._detect_ready():
            return
        self.act_detect.setChecked(True)
        self._tell("Drag a box over the piles to find (over the whole site for all of them). "
                   "In 3D, Shift-drag.")

    def _add_detected_area(self, cands):
        from shapely.ops import unary_union
        piles = [c for c in cands if c.kind == "pile"]
        aside = [c for c in cands if c.kind != "pile"]
        existing = [q for q in (_poly(p.polygon) for p in self.p.stockpiles) if q is not None]
        base = self._base_for_new()
        added, known, notes = [], 0, []
        for c in piles:
            new = _poly(c.polygon)
            if new is None:
                continue
            if any(new.intersection(e).area > 0.3 * min(new.area, e.area) for e in existing):
                known += 1                              # already outlined
                continue
            poly = _largest(new.difference(unary_union(existing))) if existing else new
            if poly is None or poly.area < 0.5 * new.area:
                known += 1
                continue
            pid = self.p.next_pile_id()
            pile = Stockpile(id=pid, name=str(pid), polygon=_coords(poly), material="Unassigned",
                             base_method=base, bunker=[tuple(p) for p in c.metrics.get("bunker") or []])
            pile.hidden_toe = _hidden(self.p, c, pile.polygon)
            self.p.stockpiles.append(pile)
            existing.append(poly)
            added.append(pile)
            self._forget_aside(poly)
            if c.metrics.get("note"):
                notes.append(f"pile {pid} {c.metrics['note']}")
        if added:
            from ..core import activity
            activity.log(self.p, activity.PILES, f"{len(added)} found")
            self.state.mark_dirty()
        self.refresh_all()
        self._show_set_aside(aside)
        self.compute(added)
        self._changes_timer.start()
        parts = []
        if added:
            parts.append(f"Added {len(added)} pile{'s' if len(added) != 1 else ''}")
        if known:
            parts.append(f"{known} {'was' if known == 1 else 'were'} already outlined")
        msg = "; ".join(parts) if parts else "No piles found in that box"
        msg = msg[0].upper() + msg[1:] + "."
        if notes:
            msg += " Note: " + "; ".join(notes) + "."
        self._tell(msg)

    # ----------------------------------------------------- point clouds
    def load_point_cloud(self, path: str = ""):
        """Show a point cloud made before; build the surface from it if there is none."""
        f = path if isinstance(path, str) else ""
        if not f:
            f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Point cloud", self.p.folder if self.p.path else "",
                                                         CLOUD_FILTER)
        if not f:
            return
        p = self.p
        if p.dsm_path and os.path.exists(p.dsm_path):
            p.cloud_path = os.path.abspath(f)
            self.state.mark_dirty()
            if self._view_key() == "2d":
                self.show_view("both")
            self.view3d.set_project(p)
            self.view3d.show_cloud(reload=True)
            return
        from ..core.pointcloud import cloud_info
        crs = None
        if os.path.splitext(f)[1].lower() in (".las", ".laz"):
            try:
                has_crs = cloud_info(f).get("crs") is not None
            except Exception as exc:  # noqa: BLE001
                QtWidgets.QMessageBox.warning(self, "Point cloud", str(exc))
                return
        else:
            has_crs = False
        if not has_crs:
            epsg, ok = QtWidgets.QInputDialog.getInt(self, "Coordinate system",
                                                     "The point cloud has no coordinate system. EPSG code "
                                                     "(e.g. 32617 = UTM 17N, 6494 = Michigan South ft):",
                                                     32617, 1000, 999999)
            if not ok:
                return
            from rasterio.crs import CRS
            crs = CRS.from_epsg(epsg)
        folder = os.path.join(p.folder, "surfaces") if p.path else os.path.dirname(f)
        out = os.path.join(folder, os.path.splitext(os.path.basename(f))[0] + "_dsm.tif")

        def job(progress):
            from ..core.library import auto_cloud_cell
            from ..core.pointcloud import rasterize_cloud
            os.makedirs(folder, exist_ok=True)
            cell = auto_cloud_cell(cloud_info(f))
            return rasterize_cloud(f, out, cell, "mean", crs,
                                   progress=lambda v: progress(v, "Building the surface (DSM) from the point cloud"))

        def done(path):
            p.dsm_path, p.cloud_path = path, os.path.abspath(f)
            for pile in p.stockpiles:
                pile.stale = True
            self.state.mark_dirty()
            self.state.surfacesChanged.emit()
            if self._view_key() == "2d":
                self.show_view("both")
            self.view3d.show_cloud()

        run_task(self, job, done, "Point cloud")

    # ------------------------------------------------------- last survey
    def _surveys_of_site(self):
        """This site's other surveys from the library, newest first (best effort)."""
        lib = self.library()
        if lib is None:
            return []
        if not lib.surveys:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            try:
                lib.scan()
            except Exception:  # noqa: BLE001
                pass
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
        from ..core.library import norm
        cust, site = self.p.customer_site()
        me = os.path.normcase(os.path.abspath(self.p.path)) if self.p.path else ""
        day = self.p.survey_date()
        out = [s for s in lib.surveys if norm(s.site_label) == norm(site)
               and (not cust or not s.customer or norm(s.customer) == norm(cust))
               and os.path.normcase(s.path) != me and (not s.date or s.date <= day)]
        return sorted(out, key=lambda s: (s.date, s.mtime), reverse=True)

    def _update_banner(self):
        p = self.p
        self._banner_prev = None
        show = False
        if p.dsm() is not None and not p.stockpiles and self._banner_dismissed != p.path:
            prev = p.previous_survey if p.previous_survey and os.path.exists(p.previous_survey) else ""
            info = None
            if not prev:
                cands = [s for s in self._surveys_of_site() if s.piles]
                if cands:
                    info = cands[0]
                    prev = info.path
            if prev:
                n, day = self._prev_summary(prev, info)
                if n:
                    self._banner_prev = prev
                    self.banner_text.setText(
                        f"<b>This site was surveyed before</b> ({day}, {n} pile{'s' * (n != 1)}). {APP_NAME} can find "
                        "this survey's piles where those were, keep their names, materials and colours, and note "
                        "what changed.")
                    show = True
        self.banner.setVisible(show)

    def _prev_summary(self, path, info=None):
        if info is not None:
            return len(info.piles), info.date
        prev = self._previous_project(path)
        return (len(prev.stockpiles), prev.survey_date()) if prev is not None else (0, "")

    def _dismiss_banner(self):
        self._banner_dismissed = self.p.path
        self.banner.hide()

    def _previous_project(self, path=None):
        """The previous survey as a Project (kept loaded while unchanged)."""
        from ..core.project import Project
        path = path or self.p.previous_survey
        if not path or not os.path.exists(path):
            return None
        mt = os.path.getmtime(path)
        cp, cm, proj = self._prev_cache
        if cp == path and cm == mt and proj is not None:
            return proj
        try:
            proj = Project.load(path)
        except Exception:  # noqa: BLE001
            return None
        if self._prev_cache[2] is not None:
            self._prev_cache[2].close()
        self._prev_cache = (path, mt, proj)
        return proj

    def from_last_survey(self):
        if self.p.dsm() is None:
            QtWidgets.QMessageBox.information(self, "Last survey", "Load or process this survey's surface (DSM) "
                                              "first.")
            return
        d = PreviousSurveyDialog(self.p, self._surveys_of_site(), len(self.p.stockpiles), self)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        path, find, toe = d.values()
        if find:
            if self.p.stockpiles and QtWidgets.QMessageBox.question(
                    self, "Last survey", f"Replace the {len(self.p.stockpiles)} piles here with the ones found from "
                                         "the previous survey?") != QtWidgets.QMessageBox.Yes:
                return
            self._run_find(path, toe)
        else:
            self.p.previous_survey = os.path.abspath(path)
            self.state.mark_dirty()
            self.refresh_changes()
            self.tabs.setCurrentIndex(1)
            if self.ch_outlines.isChecked():
                self._draw_prev_outlines()
            else:
                self.ch_outlines.setChecked(True)

    def _run_find(self, path, toe_mode="auto"):
        if not path:
            return
        prev = self._previous_project(path)
        if prev is None:
            QtWidgets.QMessageBox.warning(self, "Last survey", f"Could not open {path}")
            return
        proj = self.p

        def job(progress):
            from ..core.changes import find_piles
            return find_piles(proj, prev, toe_mode, progress=progress)

        def done(out):
            from ..core.changes import carry_notes
            res, vols = out
            if self.p is not proj:
                return
            proj.stockpiles = res.piles
            proj.apply_results(vols)
            proj.previous_survey = os.path.abspath(path)
            self.selected = None
            self.state.mark_dirty()
            self.banner.hide()
            self.map.canvas.clear_overlays()
            self.refresh_all()
            self.refresh_changes()
            self.tabs.setCurrentIndex(1)
            self.state.pileUpdated.emit(-1)
            notes = carry_notes(len(res.piles), res.counts, with_pile_lines=True) + res.lines[1:]
            QtWidgets.QMessageBox.information(self, "Piles found from the last survey", "\n\n".join(notes[:14]) + (
                "\n\nEach change is listed on the Changes tab. Check the outlines (dashed: last survey's toes)."))
            self.ch_outlines.setChecked(True)

        run_task(self, job, done, "Finding this survey's piles")

    # ------------------------------------------------------------- changes
    def _changeset(self):
        if not self.p.previous_survey:
            return None
        prev = self._previous_project()
        if prev is None:
            return None
        from ..core.changes import changes_for
        try:
            return changes_for(self.p, prev)
        except Exception:  # noqa: BLE001
            return None

    def _change_for(self, pid):
        cs = getattr(self, "_cs", None)
        if cs is None:
            return None
        return next((r for r in cs.rows if r.cur_id == pid), None)

    def refresh_changes(self):
        from .page_projects import fill_change_table
        u = self._u()
        p = self.p
        prev_path = p.previous_survey
        self._cs = None
        if not prev_path:
            self.ch_head.setText("No previous survey is linked to this one. Use <b>Previous survey…</b> (or "
                                 "<b>⟲ From last survey…</b>) to pick the site's last survey.")
            self.ch_summary.setText("")
            self.ch_table.setRowCount(0)
            self.tabs.setTabText(1, "Changes")
            return
        prev = self._previous_project()
        if prev is None:
            self.ch_head.setText(f"Previous survey not found: {prev_path}")
            self.ch_summary.setText("")
            self.ch_table.setRowCount(0)
            self.tabs.setTabText(1, "Changes")
            return
        self.ch_head.setText(f"Compared with <b>{prev.survey_date()}</b> · {os.path.basename(prev_path)}")
        self.ch_head.setToolTip(prev_path)
        if not p.stockpiles:
            self.ch_summary.setText("This survey has no piles yet. <b>⟲ From last survey…</b> finds them where "
                                    f"the {len(prev.stockpiles)} piles of {prev.survey_date()} were.")
            self.ch_table.setRowCount(0)
            self.tabs.setTabText(1, "Changes")
            return
        cs = self._changeset()
        self._cs = cs
        if cs is None or not cs.rows:
            self.ch_summary.setText("No piles to compare yet.")
            self.ch_table.setRowCount(0)
            self.tabs.setTabText(1, "Changes")
            return
        self.ch_summary.setText(cs.summary(u))
        fill_change_table(self.ch_table, cs, u, compact=True)
        n = sum(1 for r in cs.rows if r.status not in ("same", "outside"))
        self.tabs.setTabText(1, f"Changes ({n})" if n else "Changes")
        if self.selected is not None and self.p.pile(self.selected) is not None:
            self._show_result(self.p.pile(self.selected))

    def _change_row_selected(self):
        rows = {i.row() for i in self.ch_table.selectedIndexes()}
        if not rows:
            return
        it = self.ch_table.item(rows.pop(), 0)
        pid = it.data(QtCore.Qt.UserRole) if it is not None else None
        if pid is not None and self.p.pile(int(pid)) is not None:
            self.select(int(pid))

    def _draw_prev_outlines(self, _checked=None, clear=True):
        """Last survey's toes, dashed, on the map (with the other overlays redrawn)."""
        c = self.map.canvas
        if clear:
            if self.act_heights.isChecked():
                self._heights_toggled(True)     # clears, redraws these outlines and the height maps
                return
            c.clear_overlays()
        if not self.ch_outlines.isChecked():
            return
        prev = self._previous_project()
        if prev is None:
            return
        from ..core.changes import previous_outlines
        try:
            polys = previous_outlines(prev, self.p)
        except Exception:  # noqa: BLE001
            polys = [q.polygon for q in sorted(prev.stockpiles, key=lambda q: q.id)]
        for poly in polys:
            if len(poly) >= 3:
                c.add_overlay_polygon(poly, "#ffffff", 1.6, dashed=True)

    # ------------------------------------------------------------- compute
    def compute_all(self):
        for pile in self.p.stockpiles:
            pile.stale = True
        self.compute(list(self.p.stockpiles))

    def compute(self, piles, modal=None):
        if not piles:
            return
        if self.p.dsm() is None:
            return
        # where piles touch, each one's base depends on the other's outline
        ids = {q.id for q in piles}
        for q in list(piles):
            for n in self.p.touching(q):
                if n.id not in ids:
                    ids.add(n.id)
                    n.stale = True
                    piles.append(n)
        self._refresh_table()
        if self.selected is not None:
            sp = self.p.pile(self.selected)
            if sp is not None:
                self._show_result(sp)
        proj = self.p
        modal = len(piles) > 3 if modal is None else modal

        def sig(q):
            return (repr(q.polygon), repr(q.bunker), repr(q.hidden_toe), q.base_method, q.base_elevation)
        asked = {q.id: sig(q) for q in piles}

        def done(results):
            if self.p is not proj:
                return
            # a pile changed while this ran (squared, redrawn…): its newer job brings its result
            results = [r for r in results if proj.pile(r[0]) is None or sig(proj.pile(r[0])) == asked.get(r[0])]
            proj.apply_results(results)
            errs = [f"Pile {pid}: {e}" for pid, _r, e in results if e]
            for pid, _r, _e in results:
                pile = proj.pile(pid)
                if pile:
                    self._draw_pile(pile)
            self._refresh_table()
            self._load_form()
            if self.act_heights.isChecked():
                self._heights_toggled(True)
            self.state.pileUpdated.emit(-1)
            if errs:
                QtWidgets.QMessageBox.warning(self, "Volumes", "\n".join(errs[:10]))

        self._jobs.append(run_task(self, lambda prog: proj.compute_piles(piles, prog), done,
                                   "Computing volumes", modal=modal))
