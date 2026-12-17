"""3D view of the whole site (Stockpiles page).

The surface (DSM, coloured with the orthomosaic or by elevation) or the point
cloud, with every pile's toe draped on it. Piles can be drawn and their toes
edited right in 3D, where the break in slope at the toe is easy to see:

* Draw: click around the toe; each click drops a point on the ground.
  Double-click, right-click or Enter finishes; Backspace removes the last
  point; Esc cancels. Dragging still turns the view, so you can look around
  the pile while you draw.
* Edit (the selected pile): drag a white handle along the ground; double-click
  the ground to add a point on the nearest edge; right-click a handle to
  remove it.
* Click a pile to select it. Left-drag turns the view and right-drag pans it
  (or the other way round: "Left-drag pans" in the toolbar or the View menu);
  Ctrl-drag or middle-drag also pans; the wheel zooms toward the point under
  the mouse.

The whole site is drawn at a coarse resolution; the part you zoom into is
re-drawn in full detail a moment after the view stops moving.
"""
from __future__ import annotations

import math
import os

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..core.surface import hillshade
from .common import T, ValueCombo, WrapBar, Worker, muted, settings

PICK_PX = 11          # how close (screen pixels) a click must be to grab a handle
CLICK_PX = 5          # a press and release closer than this is a click, not a drag
SITE_CELLS = 800      # whole-site mesh: points per side (at most)
PATCH_CELLS = 520     # detail patch: points per side (at most)
BG = (32, 35, 40)
MODES = [("photo", "Surface · photo"), ("elev", "Surface · elevation"),
         ("cloud", "Point cloud · colour"), ("cloud_elev", "Point cloud · elevation")]


def _gl():
    import pyqtgraph.opengl as gl
    return gl


def densify(pts: np.ndarray, step: float, closed: bool = True) -> np.ndarray:
    """Points every ``step`` along a polyline (so a line can follow the ground)."""
    pts = np.asarray(pts, float)
    n = len(pts)
    if n < 2:
        return pts.copy()
    out = []
    segs = n if closed else n - 1
    for i in range(segs):
        a, b = pts[i], pts[(i + 1) % n]
        k = max(1, int(np.hypot(*(b - a)) / max(step, 1e-9)))
        k = min(k, 2000)
        for t in np.arange(k) / k:
            out.append(a + (b - a) * t)
    out.append(pts[0] if closed else pts[-1])
    return np.array(out)


def seg_dist(p, a, b) -> float:
    ab = b - a
    t = np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-12), 0, 1)
    return float(np.hypot(*(a + t * ab - p)))


class Lattice:
    """Heights on a square lattice: point (i, j) is at (x0 + j * cell, y1 - i * cell)."""

    def __init__(self, x0, y1, cell, z, valid):
        self.x0, self.y1, self.cell = float(x0), float(y1), float(cell)
        self.z, self.valid = z, valid

    @property
    def shape(self):
        return self.z.shape

    @property
    def bounds(self):
        r, c = self.z.shape
        return self.x0, self.y1 - (r - 1) * self.cell, self.x0 + (c - 1) * self.cell, self.y1

    def xy(self):
        r, c = self.z.shape
        return self.x0 + np.arange(c) * self.cell, self.y1 - np.arange(r) * self.cell

    def inside(self, x, y):
        x0, y0, x1, y1 = self.bounds
        return (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)

    def sample(self, x, y) -> np.ndarray:
        from scipy import ndimage
        x = np.atleast_1d(np.asarray(x, float))
        y = np.atleast_1d(np.asarray(y, float))
        return ndimage.map_coordinates(self.z, [(self.y1 - y) / self.cell, (x - self.x0) / self.cell],
                                       order=1, mode="nearest")

    @classmethod
    def from_grid(cls, g, x0, y1, cell, rows, cols) -> "Lattice":
        """Sample a core.surface.Grid on a lattice (holes filled for the heights,
        kept in ``valid``)."""
        from scipy import ndimage
        nan = np.isnan(g.data)
        zf = g.filled() if nan.any() and not nan.all() else g.data
        if nan.all():
            zf = np.zeros_like(g.data)
        xs = x0 + np.arange(cols) * cell
        ys = y1 - np.arange(rows) * cell
        X, Y = np.meshgrid(xs, ys)
        r, c = g.rowcol(X.ravel(), Y.ravel())
        z = ndimage.map_coordinates(zf, [r - 0.5, c - 0.5], order=1, mode="nearest").reshape(rows, cols)
        ri = np.clip(np.floor(r).astype(np.int64), 0, g.data.shape[0] - 1)
        ci = np.clip(np.floor(c).astype(np.int64), 0, g.data.shape[1] - 1)
        out = (r < 0) | (c < 0) | (r > g.data.shape[0]) | (c > g.data.shape[1])
        valid = (~nan[ri, ci] & ~out).reshape(rows, cols)
        return cls(x0, y1, cell, z, valid)


def lattice_faces(rows, cols, valid, hole=None) -> np.ndarray:
    """Two triangles per lattice square whose corners all have data (minus ``hole``:
    (i0, i1, j0, j1) squares left out for the detail patch)."""
    i, j = np.mgrid[0:rows - 1, 0:cols - 1]
    ok = valid[:-1, :-1] & valid[:-1, 1:] & valid[1:, :-1] & valid[1:, 1:]
    if hole is not None:
        i0, i1, j0, j1 = hole
        ok &= ~((i >= i0) & (i < i1) & (j >= j0) & (j < j1))
    a = (i * cols + j)[ok]
    b, c = a + 1, a + cols
    d = c + 1
    return np.concatenate([np.c_[a, c, b], np.c_[b, c, d]]).astype(np.uint32)


def ring_indices(rows, cols) -> np.ndarray:
    """Lattice border, in order around the outside."""
    top = np.arange(cols)
    right = np.arange(1, rows) * cols + cols - 1
    bottom = (rows - 1) * cols + np.arange(cols - 2, -1, -1)
    left = np.arange(rows - 2, 0, -1) * cols
    return np.concatenate([top, right, bottom, left])


class _MouseBus(QtCore.QObject):
    """Which mouse button turns the 3D view: shared by every 3D view, kept in the settings."""
    changed = QtCore.Signal(bool)

    def __init__(self):
        super().__init__()
        self.left_pans = bool(settings().value("view3d_left_pans", False, type=bool))

    def set_left_pans(self, on: bool):
        on = bool(on)
        settings().setValue("view3d_left_pans", on)
        if on != self.left_pans:
            self.left_pans = on
            self.changed.emit(on)


_mouse_bus = None


def mouse_bus() -> _MouseBus:
    """left_pans False (the default): left-drag turns the view, right-drag pans it.
    True: left-drag pans, right-drag turns. Ctrl-drag and middle-drag always pan."""
    global _mouse_bus
    if _mouse_bus is None:
        _mouse_bus = _MouseBus()
    return _mouse_bus


def drag_words() -> tuple[str, str]:
    """('left-drag', 'right-drag') as (turns, pans) for the hints."""
    return ("right-drag", "left-drag") if mouse_bus().left_pans else ("drag", "right-drag")


def _make_view_class():
    gl = _gl()

    class SiteGLView(gl.GLViewWidget):
        """GLViewWidget that lets the 3D view pick, draw and drag before orbiting."""

        def __init__(self, owner):
            super().__init__()
            self.owner = owner
            self.setMouseTracking(True)
            self.setFocusPolicy(QtCore.Qt.StrongFocus)

        def mousePressEvent(self, ev):
            self.setFocus()
            if self.owner._press(ev):
                return
            super().mousePressEvent(ev)

        def mouseMoveEvent(self, ev):
            if self.owner._move(ev):
                return
            lpos = ev.position()
            if not hasattr(self, "mousePos"):
                self.mousePos = lpos
            diff = lpos - self.mousePos
            self.mousePos = lpos
            b = ev.buttons()
            ctrl = bool(ev.modifiers() & QtCore.Qt.ControlModifier)
            left_pans = mouse_bus().left_pans
            turn_btn = QtCore.Qt.RightButton if left_pans else QtCore.Qt.LeftButton
            pan_btn = QtCore.Qt.LeftButton if left_pans else QtCore.Qt.RightButton
            if b == turn_btn and not ctrl:
                self.orbit(-diff.x(), diff.y())
            elif b in (turn_btn, pan_btn) or b == QtCore.Qt.MiddleButton:
                if b == QtCore.Qt.MiddleButton and ctrl:
                    self.pan(diff.x(), 0, diff.y(), relative="view-upright")
                else:
                    self.pan(diff.x(), diff.y(), 0, relative="view-upright")

        def mouseReleaseEvent(self, ev):
            self.owner._release(ev)
            super().mouseReleaseEvent(ev)

        def mouseDoubleClickEvent(self, ev):
            self.owner._double(ev)

        def wheelEvent(self, ev):
            if not self.owner._wheel(ev):
                super().wheelEvent(ev)

        def keyPressEvent(self, ev):
            if not self.owner._key(ev):
                super().keyPressEvent(ev)

    return SiteGLView


class SiteView3D(QtWidgets.QWidget):
    pileClicked = QtCore.Signal(int)
    groundClicked = QtCore.Signal(float, float)     # Edit toe: a click on the ground, not on a pile
    pileEdited = QtCore.Signal(int, list)          # pile id, [(x, y), ...] in CRS units
    editSelection = QtCore.Signal(int)             # toe points selected while editing (0: none; -1: too many)
    polygonFinished = QtCore.Signal(list)          # a pile drawn in 3D
    deleteRequested = QtCore.Signal()
    loadCloudRequested = QtCore.Signal()
    detectAt = QtCore.Signal(float, float)         # Detect tool: a click on the ground (CRS x, y)
    areaSelected = QtCore.Signal(list)             # Detect tool: a box, as [(x, y), ...] on the ground
    toolEnded = QtCore.Signal()                    # Esc left the Detect tool

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.view = None
        self.items: dict = {}
        self.labels: list = []
        self.site: Lattice | None = None
        self.patch: Lattice | None = None
        self.patch_key = None
        self.hole = None
        self.origin = np.zeros(3)
        self.unit_m = 1.0
        self.ramp = None
        self.site_rgb = None
        self.cloud = None
        self.cloud_for = None
        self._cloud_worker = None
        self._dirty = True
        self._built_for = None
        self.selected: int | None = None
        self.drawing = False
        self.draft = []
        self.hover_xy = None
        self.editing = False
        self.detecting = False
        self._box = None                # Detect tool: where a Shift-drag box started (screen)
        self._band = None
        self.hover_xy = None
        self.edit_pts = np.zeros((0, 2))
        self._drag = None
        self._hover = None
        self._sel: list[int] = []            # toe points selected (to delete), and the one Shift-click goes from
        self._anchor = None
        self._sel_key = None
        self._moved = False
        self._press_pos = None
        self._skip_release = False
        self._lod_key = None

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = WrapBar()
        bar.setIconSize(QtCore.QSize(16, 16))
        bar.addWidget(QtWidgets.QLabel(" 3D  "))
        self.mode = QtWidgets.QComboBox()
        for key, label in MODES:
            self.mode.addItem(label, key)
        self.mode.setToolTip("Show the surface (coloured with the orthomosaic or by elevation) or the point cloud")
        m = settings().value("view3d_mode", "photo")
        self.mode.setCurrentIndex(max(0, self.mode.findData(m)))
        self.mode.currentIndexChanged.connect(self._mode_changed)
        bar.addWidget(self.mode)
        self.zx = ValueCombo((1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10), "Vertical × {:g}",
                             float(settings().value("view3d_zx", 1.5)))
        self.zx.setToolTip("Vertical exaggeration: makes the break in slope at the toe easier to see")
        self.zx.valueChanged.connect(self._zx_changed)
        bar.addWidget(self.zx)
        self.names = QtWidgets.QCheckBox("Names")
        self.names.setChecked(True)
        self.names.toggled.connect(lambda: self.refresh_piles())
        bar.addWidget(self.names)
        self.psize = ValueCombo((1, 1.5, 2, 3, 4, 5, 6, 8), "Point size {:g}", 2.0)
        self.psize.setToolTip("How big each point of the cloud is drawn")
        self.psize.valueChanged.connect(self._restyle_cloud)
        self.act_psize = bar.addWidget(self.psize)
        self.budget = QtWidgets.QComboBox()
        for n in (1_000_000, 2_000_000, 4_000_000, 8_000_000):
            self.budget.addItem(f"{n / 1e6:g} M points", n)
        self.budget.setCurrentIndex(1)
        self.budget.setToolTip("How many points to show (more = slower to load)")
        self.budget.activated.connect(lambda: self.show_cloud(reload=True))
        self.act_budget = bar.addWidget(self.budget)
        bar.addSeparator()
        a = bar.addAction("Load point cloud…")
        a.setToolTip("Show a point cloud made before (LAS/LAZ/XYZ). If the project has no surface yet, one is "
                     "built from the cloud so volumes can be measured.")
        a.triggered.connect(self.loadCloudRequested.emit)
        a = bar.addAction("Whole site")
        a.setToolTip("Show the whole site")
        a.triggered.connect(self.reset_view)
        bar.addSeparator()
        self.drag_mode = QtWidgets.QComboBox()
        self.drag_mode.addItem("Left-drag turns", False)
        self.drag_mode.addItem("Left-drag pans", True)
        self.drag_mode.setToolTip("Mouse buttons in 3D. Left-drag turns: left turns the view, right pans it. "
                                  "Left-drag pans: left pans, right turns. (Also in the View menu.)")
        self.drag_mode.setCurrentIndex(1 if mouse_bus().left_pans else 0)
        self.drag_mode.currentIndexChanged.connect(
            lambda i: mouse_bus().set_left_pans(bool(self.drag_mode.itemData(i))))
        mouse_bus().changed.connect(self._drag_mode_changed)
        bar.addWidget(self.drag_mode)
        lay.addWidget(bar)
        self.hint = muted("")
        self.hint.setContentsMargins(8, 3, 8, 3)
        lay.addWidget(self.hint)
        self.holder = QtWidgets.QVBoxLayout()
        lay.addLayout(self.holder, 1)
        self.placeholder = muted("Load or process a surface (DSM), or load a point cloud, to see the site in 3D.")
        self.placeholder.setAlignment(QtCore.Qt.AlignCenter)
        self.holder.addWidget(self.placeholder, 1)
        self.lod_timer = QtCore.QTimer(self, interval=250)
        self.lod_timer.timeout.connect(self._check_camera)
        self._show_mode_controls()
        self._update_hint()
        try:
            from .mapview import elevation_bus
            elevation_bus().changed.connect(self._recolor)
        except Exception:  # noqa: BLE001
            pass

    # ================================================================== set-up
    def _ensure_view(self) -> bool:
        if self.view is not None:
            return True
        try:
            self.view = _make_view_class()(self)
            self.view.setBackgroundColor(BG)
        except Exception as exc:          # no OpenGL on this machine
            self.view = None
            self.placeholder.setText(f"3D view unavailable (OpenGL): {exc}")
            return False
        self.placeholder.hide()
        self.holder.addWidget(self.view, 1)
        sc = QtGui.QShortcut(QtGui.QKeySequence.Delete, self.view)
        sc.setContext(QtCore.Qt.WidgetShortcut)
        sc.activated.connect(self._delete_key)
        return True

    def _delete_key(self):
        """Delete: the selected toe points, when there are any; otherwise the pile (asked first)."""
        if not self.delete_selected_points():
            if not self._sel:
                self.deleteRequested.emit()

    def delete_selected_points(self) -> bool:
        """Delete the selected toe points (the outline keeps at least three). True if any were deleted."""
        if not self.editing or not self._sel or self.selected is None:
            return False
        keep = [k for k in range(len(self.edit_pts)) if k not in set(self._sel)]
        if len(keep) < 3:
            self.editSelection.emit(-1)
            return False
        self.edit_pts = self.edit_pts[keep]
        self._sel, self._anchor, self._hover = [], None, None
        self.editSelection.emit(0)
        self._emit_edit()
        return True

    def _select_points(self, sel, anchor=None):
        self._sel = list(dict.fromkeys(sel))
        self._anchor = anchor if self._sel else None
        self._sel_key = (self.selected, len(self.edit_pts))
        self.editSelection.emit(len(self._sel))
        self._draw_selected()

    def reset_input(self):
        """Forget any half-done mouse action (a handle being dragged, a box, a draft outline), so
        nothing from before carries on into the next click."""
        self._drag = None
        self._hover = None
        self._sel: list[int] = []            # toe points selected (to delete), and the one Shift-click goes from
        self._anchor = None
        self._sel_key = None
        self._moved = False
        self._press_pos = None
        self._skip_release = False
        self.draft = []
        self.hover_xy = None
        self._end_box()

    def set_project(self, project):
        """The project or its surfaces changed: rebuild (now if shown, else when shown)."""
        if project is not self.project:
            self.reset_input()
            self.selected = None
        self.project = project
        self._dirty = True
        if project is None or (self.cloud_for and self.cloud_for != project.cloud_path):
            self.cloud, self.cloud_for = None, None
        if self.isVisible():
            self.rebuild()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._dirty:
            QtCore.QTimer.singleShot(0, self.rebuild)
        self.lod_timer.start()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self.lod_timer.stop()

    def _clear(self):
        if self.view is not None:
            for it in list(self.items.values()) + self.labels:
                try:
                    self.view.removeItem(it)
                except ValueError:
                    pass
        self.items, self.labels = {}, []
        self.site = self.patch = None
        self.patch_key = self.hole = None

    def _say(self, text):
        """Show a message where the 3D view would be."""
        if self.view is not None:
            self.view.hide()
        self.placeholder.setText(text)
        self.placeholder.show()

    def rebuild(self):
        try:
            self._rebuild()
        except Exception as exc:  # noqa: BLE001 - say what went wrong rather than leave a black screen
            import traceback
            traceback.print_exc()
            self._clear()
            self._built_for = None
            self._say(f"The 3D view could not be drawn: {type(exc).__name__}: {exc}\n\n"
                      "The 2D map and volumes still work. Please send a screenshot of this message.")

    def _rebuild(self):
        p = self.project

        def stamp(path):
            try:
                return os.path.getmtime(path) if path else None
            except OSError:
                return None
        # (the files' times too: processing again writes new results under the same names)
        key = (p.dsm_path, stamp(p.dsm_path), p.ortho_path, stamp(p.ortho_path)) if p is not None else None
        same_ground = key == self._built_for and self.site is not None
        self._dirty = False
        if same_ground:
            self.refresh_piles()
            return
        self._clear()
        self._built_for = key
        dsm = p.dsm() if p is not None else None
        if dsm is None:
            self._built_for = None
            if p is not None and p._hold_dir:
                self._say("Processing is running. The 3D view comes back when it has finished.")
            else:
                self._say("No surface yet. Process the flight, import a DSM, or use Load point cloud… "
                          "to see the site in 3D.")
            return
        if not self._ensure_view():
            return
        g = dsm.overview(2048)
        if not np.isfinite(g.data).any():
            self._built_for = None
            self._say("This surface (DSM) has no heights in it, so there is nothing to show in 3D. If processing "
                      "stopped with an error, run it again.")
            return
        self.placeholder.hide()
        self.view.show()
        self.unit_m = dsm.unit_m
        x0b, y0b, x1b, y1b = g.bounds
        span = max(x1b - x0b, y1b - y0b)
        cell = max(g.cell, span / SITE_CELLS)
        cols = max(2, int((x1b - x0b - cell) / cell) + 1)
        rows = max(2, int((y1b - y0b - cell) / cell) + 1)
        self.site = Lattice.from_grid(g, x0b + cell / 2, y1b - cell / 2, cell, rows, cols)
        z = self.site.z[self.site.valid] if self.site.valid.any() else self.site.z.ravel()
        b = self.site.bounds
        self.origin = np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2, float(np.min(z))])
        self.zrange = (float(np.min(z)), float(np.max(z)))
        self._make_ramp()
        self.site_rgb = self._ortho_rgb_coarse()
        self._zx_last = self.zx.value()
        self._build_site_mesh()
        if self._mode_key().startswith("cloud"):
            self.show_cloud()
        self.refresh_piles()
        self.reset_view()

    def _make_ramp(self):
        from ..core.elevation import ElevationRamp
        from .mapview import elevation_bus
        st = elevation_bus().style
        z = np.where(self.site.valid, self.site.z, np.nan)
        self.ramp = ElevationRamp(z, st)
        self.scale = st.scale

    def _ortho_rgb_coarse(self):
        o = self.project.ortho() if self.project is not None else None
        if o is None:
            return None
        try:
            img, b = o.overview(3000)
        except Exception:  # noqa: BLE001
            return None
        xs, ys = self.site.xy()
        h, w = img.shape[:2]
        ci = np.clip(((xs - b[0]) / (b[2] - b[0]) * w).astype(int), 0, w - 1)
        ri = np.clip(((b[3] - ys) / (b[3] - b[1]) * h).astype(int), 0, h - 1)
        rgba = img[ri[:, None], ci[None, :]]
        rgb = rgba[..., :3].copy()
        rgb[rgba[..., 3] == 0] = (110, 110, 110)
        return rgb

    # ================================================================ meshes
    def _mode_key(self) -> str:
        return self.mode.currentData() or "photo"

    def _local_z(self, z):
        return (np.asarray(z, float) - self.origin[2]) * self.zx.value()

    def _positions(self, lat: Lattice) -> np.ndarray:
        xs, ys = lat.xy()
        X, Y = np.meshgrid(xs - self.origin[0], ys - self.origin[1])
        return np.c_[X.ravel(), Y.ravel(), self._local_z(lat.z).ravel()].astype(np.float32)

    def _colors(self, lat: Lattice, rgb) -> np.ndarray:
        from ..core.elevation import colormap
        hs = np.nan_to_num(hillshade(lat.z, lat.cell), nan=0.7)
        if self._mode_key() == "photo" and rgb is not None:
            col = rgb.astype(np.float32) / 255.0 * (0.72 + 0.42 * hs)[..., None]
        else:
            t = self.ramp(lat.z) if self.ramp is not None else np.zeros_like(lat.z)
            col = colormap(self.scale)(t)[..., :3] * (0.5 + 0.65 * hs)[..., None]
        out = np.empty(lat.z.shape + (4,), np.uint8)
        out[..., :3] = np.clip(col * 255.0, 0, 255)
        out[..., 3] = 255
        return out.reshape(-1, 4)

    def _set_mesh(self, key, verts, faces, colors):
        gl = _gl()
        md = gl.MeshData(vertexes=verts, faces=faces, vertexColors=colors)
        it = self.items.get(key)
        if it is None:
            it = gl.GLMeshItem(meshdata=md, smooth=True, computeNormals=False, shader=None, glOptions="opaque")
            self.view.addItem(it)
            self.items[key] = it
        else:
            it.setMeshData(meshdata=md, smooth=True, computeNormals=False)
        it.setVisible(not self._mode_key().startswith("cloud"))

    def _build_site_mesh(self):
        if self.view is None or self.site is None:
            return
        r, c = self.site.shape
        self._site_verts = self._positions(self.site)
        self._site_cols = self._colors(self.site, self.site_rgb)
        self._set_mesh("site", self._site_verts, lattice_faces(r, c, self.site.valid, self.hole), self._site_cols)

    def _refaces_site(self):
        r, c = self.site.shape
        self._set_mesh("site", self._site_verts, lattice_faces(r, c, self.site.valid, self.hole), self._site_cols)

    # ---------------------------------------------------------- detail patch
    def _check_camera(self):
        if self.view is None or self.site is None or not self.view.isVisible():
            return
        if QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton:
            return
        c = self.view.opts["center"]
        key = (round(c.x(), 1), round(c.y(), 1), round(self.view.opts["distance"], 1))
        if key != self._lod_key:
            self._lod_key = key
            self._update_patch()

    def _update_patch(self, force=False):
        if self.site is None or self.project is None:
            return
        dsm = self.project.dsm()
        if dsm is None:
            return
        c = self.view.opts["center"]
        dist = float(self.view.opts["distance"])
        cx, cy = c.x() + self.origin[0], c.y() + self.origin[1]
        visible = 2.0 * dist * math.tan(math.radians(self.view.opts["fov"]) / 2.0)
        half = 0.8 * visible
        site = self.site
        gcell = site.cell
        want = max(dsm.res, 2.0 * half / PATCH_CELLS)
        k = int(round(gcell / want))
        if k < 2:
            self._drop_patch()
            return
        k = min(k, 64)
        R, C = site.shape
        j0 = int(np.clip(math.floor((cx - half - site.x0) / gcell), 0, C - 1))
        j1 = int(np.clip(math.ceil((cx + half - site.x0) / gcell), 0, C - 1))
        i0 = int(np.clip(math.floor((site.y1 - (cy + half)) / gcell), 0, R - 1))
        i1 = int(np.clip(math.ceil((site.y1 - (cy - half)) / gcell), 0, R - 1))
        if j1 - j0 < 1 or i1 - i0 < 1:
            self._drop_patch()
            return
        key = (i0, i1, j0, j1, k)
        if key == self.patch_key and not force:
            return
        pcell = gcell / k
        px0, py1 = site.x0 + j0 * gcell, site.y1 - i0 * gcell
        rows, cols = (i1 - i0) * k + 1, (j1 - j0) * k + 1
        px1, py0 = px0 + (cols - 1) * pcell, py1 - (rows - 1) * pcell
        try:
            g = dsm.read((px0 - pcell, py0 - pcell, px1 + pcell, py1 + pcell), pcell)
        except Exception:  # noqa: BLE001
            self._drop_patch()
            return
        lat = Lattice.from_grid(g, px0, py1, pcell, rows, cols)
        self.patch, self.patch_key, self.hole = lat, key, (i0, i1, j0, j1)
        self.zrange = (min(self.zrange[0], float(lat.z.min())), max(self.zrange[1], float(lat.z.max())))
        if not self._mode_key().startswith("cloud"):
            self._build_patch_mesh()
            self._refaces_site()
        self.refresh_piles()

    def _patch_rgb(self, lat):
        if self._mode_key() != "photo":
            return None
        o = self.project.ortho()
        if o is None:
            return None
        x0, y0, x1, y1 = lat.bounds
        h = lat.cell / 2
        return o.read_rgb((x0 - h, y0 - h, x1 + h, y1 + h), lat.shape)

    def _build_patch_mesh(self):
        lat = self.patch
        if lat is None or self.view is None:
            return
        r, c = lat.shape
        V = self._positions(lat)
        Cc = self._colors(lat, self._patch_rgb(lat))
        F = lattice_faces(r, c, lat.valid)
        # a short skirt around the patch hides hairline gaps where it meets the coarse mesh
        ring = ring_indices(r, c)
        depth = max(0.4 / self.unit_m, 1.5 * self.site.cell) * self.zx.value()
        Vs = V[ring].copy()
        Vs[:, 2] -= depth
        n, m = len(V), len(ring)
        t = np.arange(m)
        a, b = ring, ring[(t + 1) % m]
        sa, sb = n + t, n + (t + 1) % m
        ok = lat.valid.ravel()[a] & lat.valid.ravel()[b]
        skirt = np.concatenate([np.c_[a, b, sa][ok], np.c_[b, sb, sa][ok]]).astype(np.uint32)
        Cs = Cc[ring].copy()
        Cs[:, :3] = (Cs[:, :3] * 0.8).astype(np.uint8)
        self._set_mesh("patch", np.vstack([V, Vs]), np.vstack([F, skirt]), np.vstack([Cc, Cs]))

    def _drop_patch(self):
        if self.patch is None:
            return
        self.patch, self.patch_key, self.hole = None, None, None
        it = self.items.pop("patch", None)
        if it is not None and self.view is not None:
            self.view.removeItem(it)
        if self.site is not None:
            self._refaces_site()
        self.refresh_piles()

    # ================================================================== ground
    def ground_z(self, x, y) -> np.ndarray:
        x = np.atleast_1d(np.asarray(x, float))
        y = np.atleast_1d(np.asarray(y, float))
        z = self.site.sample(x, y)
        if self.patch is not None:
            m = self.patch.inside(x, y)
            if m.any():
                z[m] = self.patch.sample(x[m], y[m])
        return z

    def _lift(self) -> float:
        cell = self.patch.cell if self.patch is not None else self.site.cell
        return (0.1 / self.unit_m + 0.3 * cell) * self.zx.value()

    def drape(self, pts: np.ndarray, closed=True) -> np.ndarray:
        """A polyline in CRS (x, y) -> local 3D points just above the ground."""
        step = min(self.site.cell, self.patch.cell if self.patch is not None else self.site.cell)
        ring = densify(np.asarray(pts, float), step, closed)
        z = self.ground_z(ring[:, 0], ring[:, 1])
        out = np.c_[ring[:, 0] - self.origin[0], ring[:, 1] - self.origin[1], self._local_z(z) + self._lift()]
        return out.astype(np.float32)

    def _points_local(self, pts: np.ndarray) -> np.ndarray:
        pts = np.asarray(pts, float).reshape(-1, 2)
        if len(pts) == 0:
            return np.zeros((0, 3), np.float32)
        z = self.ground_z(pts[:, 0], pts[:, 1])
        return np.c_[pts[:, 0] - self.origin[0], pts[:, 1] - self.origin[1],
                     self._local_z(z) + self._lift()].astype(np.float32)

    # ------------------------------------------------------------- picking
    def _mvp(self):
        w, h = self.view.width(), self.view.height()
        vp = (0, 0, w, h)
        m = self.view.projectionMatrix(vp, vp) * self.view.viewMatrix()
        return np.array(m.data(), float).reshape(4, 4).T, w, h

    def to_screen(self, local):
        M, w, h = self._mvp()
        p = np.c_[local, np.ones(len(local))] @ M.T
        ok = p[:, 3] > 1e-9
        ndc = p[:, :3] / np.where(ok, p[:, 3], 1.0)[:, None]
        return np.c_[(ndc[:, 0] + 1) / 2 * w, (1 - ndc[:, 1]) / 2 * h], ok

    def ground_at(self, pos, local=False):
        """CRS (x, y) of the ground under a screen position (or local x, y, z), or None."""
        if self.site is None or self.view is None:
            return None
        M, w, h = self._mvp()
        try:
            inv = np.linalg.inv(M)
        except np.linalg.LinAlgError:
            return None
        nx, ny = pos.x() / w * 2 - 1, 1 - pos.y() / h * 2
        a = inv @ np.array([nx, ny, -1.0, 1.0])
        b = inv @ np.array([nx, ny, 1.0, 1.0])
        a, b = a[:3] / a[3], b[:3] / b[3]
        d = b - a
        zlo = self._local_z(self.zrange[0]) - 1.0
        zhi = self._local_z(self.zrange[1]) + 1.0
        if abs(d[2]) < 1e-12:
            return None
        t0, t1 = sorted(((zhi - a[2]) / d[2], (zlo - a[2]) / d[2]))
        t0 = max(t0, 0.0)
        if t1 <= t0:
            return None
        x0, y0, x1, y1 = self.site.bounds

        def above(t):
            p = a[None, :] + np.atleast_1d(t)[:, None] * d[None, :]
            gx, gy = p[:, 0] + self.origin[0], p[:, 1] + self.origin[1]
            gz = self._local_z(self.ground_z(gx, gy))
            inside = (gx >= x0) & (gx <= x1) & (gy >= y0) & (gy <= y1)
            return p[:, 2] - gz, inside

        t = np.linspace(t0, t1, 1500)
        ab, inside = above(t)
        hit = np.nonzero((ab <= 0) & inside)[0]
        if hit.size == 0:
            return None
        k = int(hit[0])
        if k == 0:
            tt = t[0]
        else:
            lo, hi = t[k - 1], t[k]
            for _ in range(24):            # bisection to the exact crossing
                mid = 0.5 * (lo + hi)
                if above(mid)[0][0] > 0:
                    lo = mid
                else:
                    hi = mid
            tt = 0.5 * (lo + hi)
        q = a + tt * d
        if local:
            return q
        return float(q[0] + self.origin[0]), float(q[1] + self.origin[1])

    # ================================================================== piles
    def _rgb(self, color, alpha=1.0):
        q = QtGui.QColor(color)
        return (q.redF(), q.greenF(), q.blueF(), alpha)

    def _item(self, key, factory, depth=0, on_top=False):
        it = self.items.get(key)
        if it is None:
            it = factory()
            if on_top:
                from OpenGL import GL
                it.setGLOptions({GL.GL_DEPTH_TEST: False, GL.GL_BLEND: True,
                                 "glBlendFunc": (GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)})
            else:
                it.setGLOptions("opaque")
            it.setDepthValue(depth)
            self.view.addItem(it)
            self.items[key] = it
        return it

    def refresh_piles(self, selected=-1):
        """(Re)draw every pile's toe, the selected one's handles and the labels."""
        if selected != -1:
            self.selected = selected
        if self.view is None or self.site is None or self.project is None:
            return
        gl = _gl()
        segs, cols = [], []
        for p in self.project.stockpiles:
            if p.id == self.selected or len(p.polygon) < 3:
                continue
            xyz = self.drape(p.polygon)
            seg = np.repeat(xyz, 2, axis=0)[1:-1]
            segs.append(seg)
            cols.append(np.tile(np.array(self._rgb(self.project.pile_color(p)), np.float32), (len(seg), 1)))
        line = self._item("toes", lambda: gl.GLLinePlotItem(mode="lines", width=2.5, antialias=True), depth=1)
        xray = self._item("toes_xray", lambda: gl.GLLinePlotItem(mode="lines", width=1.2, antialias=True),
                          depth=5, on_top=True)
        if segs:
            pos = np.vstack(segs)
            col = np.vstack(cols)
            line.setData(pos=pos, color=col, mode="lines")
            faint = col.copy()
            faint[:, 3] = 0.3
            xray.setData(pos=pos, color=faint, mode="lines")
        line.setVisible(bool(segs))
        xray.setVisible(bool(segs))
        self._draw_selected()
        self._draw_labels()
        self._draw_draft()

    def _draw_selected(self):
        gl = _gl()
        pile = self.project.pile(self.selected) if self.selected is not None else None
        sel = self._item("sel", lambda: gl.GLLinePlotItem(width=4.5, antialias=True), depth=2)
        sel_x = self._item("sel_xray", lambda: gl.GLLinePlotItem(width=2.0, antialias=True), depth=6, on_top=True)
        handles = self._item("handles", lambda: gl.GLScatterPlotItem(pxMode=True), depth=8, on_top=True)
        if pile is None or len(pile.polygon) < 3:
            for it in (sel, sel_x, handles):
                it.setVisible(False)
            self.edit_pts = np.zeros((0, 2))
            return
        if self._drag is None:
            from ..core.volumes import edit_points
            self.edit_pts = np.array(edit_points(pile.polygon) if self.editing else pile.polygon, float)
        if self._sel and self._sel_key != (self.selected, len(self.edit_pts)):
            self._sel, self._anchor = [], None             # (another pile, or its toe changed)
            self.editSelection.emit(0)
        xyz = self.drape(self.edit_pts)
        r, g, b, _ = self._rgb(self.project.pile_color(pile))
        sel.setData(pos=xyz, color=(r, g, b, 1.0))
        sel_x.setData(pos=xyz, color=(1.0, 1.0, 1.0, 0.45))
        sel.setVisible(True)
        sel_x.setVisible(True)
        if self.editing:
            self.vertex_local = self._points_local(self.edit_pts)
            c = np.tile(np.array([[1.0, 1.0, 1.0, 1.0]], np.float32), (len(self.vertex_local), 1))
            size = np.full(len(c), 11.0, np.float32)
            for k in self._sel:
                if k < len(c):
                    c[k], size[k] = (1.0, 0.23, 0.19, 1.0), 15.0
            if self._hover is not None and self._hover < len(c):
                c[self._hover] = (0.36, 0.75, 0.92, 1.0)
            if self._drag is not None and self._drag < len(c):
                c[self._drag] = (0.2, 0.85, 1.0, 1.0)
            handles.setData(pos=self.vertex_local, color=c, size=size)
            handles.setVisible(True)
        else:
            self.vertex_local = np.zeros((0, 3), np.float32)
            handles.setVisible(False)

    def _draw_labels(self):
        gl = _gl()
        for it in self.labels:
            self.view.removeItem(it)
        self.labels = []
        if not self.names.isChecked():
            return
        from shapely.geometry import Polygon
        font = QtGui.QFont()
        font.setPointSizeF(9.5)
        font.setBold(True)
        for p in self.project.stockpiles:
            if len(p.polygon) < 3:
                continue
            try:
                poly = Polygon(p.polygon)
                pt = poly.representative_point()
                pts = np.array(p.polygon, float)
                zz = self.ground_z(np.r_[pt.x, pts[:, 0]], np.r_[pt.y, pts[:, 1]])
            except Exception:  # noqa: BLE001
                continue
            top = max(float(zz[0]), float(np.max(zz)))
            pos = (pt.x - self.origin[0], pt.y - self.origin[1],
                   self._local_z(top) + 1.0 / self.unit_m * self.zx.value())
            sel = p.id == self.selected
            it = gl.GLTextItem(pos=pos, text=f"{p.id}. {p.name}", font=font,
                               color=(255, 255, 255, 255) if sel else (235, 238, 242, 220))
            it.setDepthValue(10)
            self.view.addItem(it)
            self.labels.append(it)

    def _draw_draft(self):
        gl = _gl()
        line = self._item("draft", lambda: gl.GLLinePlotItem(width=3, antialias=True), depth=3, on_top=True)
        close = self._item("draft_close", lambda: gl.GLLinePlotItem(width=1.5, antialias=True), depth=3,
                           on_top=True)
        dots = self._item("draft_pts", lambda: gl.GLScatterPlotItem(pxMode=True), depth=9, on_top=True)
        pts = list(self.draft)
        if self.drawing and self.hover_xy is not None and pts:
            pts = pts + [self.hover_xy]
        if not self.drawing or not pts:
            for it in (line, close, dots):
                it.setVisible(False)
            return
        arr = np.array(pts, float)
        if len(arr) >= 2:
            line.setData(pos=self.drape(arr, closed=False), color=(1.0, 0.85, 0.1, 1.0))
            line.setVisible(True)
        else:
            line.setVisible(False)
        if len(arr) >= 3:
            close.setData(pos=self.drape(np.array([arr[-1], arr[0]]), closed=False), color=(1.0, 0.85, 0.1, 0.5))
            close.setVisible(True)
        else:
            close.setVisible(False)
        d = self._points_local(np.array(self.draft, float)) if self.draft else np.zeros((0, 3), np.float32)
        if len(d):
            dots.setData(pos=d, color=(1.0, 0.85, 0.1, 1.0), size=9)
            dots.setVisible(True)
        else:
            dots.setVisible(False)

    # --------------------------------------------------------------- public
    def select(self, pid):
        self.selected = pid
        self._hover = None
        if self.view is not None and self.site is not None:
            self._draw_selected()
            self._draw_labels()

    def update_pile(self, pile):
        """A pile's outline changed elsewhere (2D map / form)."""
        if self._drag is not None:
            return
        self.refresh_piles()

    def set_draw(self, on: bool):
        self.drawing = on
        self.draft = []
        self.hover_xy = None
        if on:
            self.editing = False
            self.detecting = False
        if self.view is not None:
            self.view.setCursor(QtCore.Qt.CrossCursor if on else QtCore.Qt.ArrowCursor)
            if self.site is not None:
                self._draw_draft()
                self._draw_selected()
        self._update_hint()

    def set_edit(self, on: bool):
        self.editing = on
        if on:
            self.drawing = False
            self.detecting = False
            self.draft = []
        if self.view is not None and self.site is not None:
            self._draw_selected()
            self._draw_draft()
        self._update_hint()

    def set_detect(self, on: bool):
        """Detect tool: a click finds the pile under it; Shift-drag a box to find every pile in it."""
        self.detecting = on
        if on:
            self.drawing = False
            self.editing = False
            self.draft = []
        self._end_box()
        if self.view is not None:
            self.view.setCursor(QtCore.Qt.CrossCursor if on else QtCore.Qt.ArrowCursor)
            if self.site is not None:
                self._draw_draft()
                self._draw_selected()
        self._update_hint()

    def _end_box(self):
        self._box = None
        if self._band is not None:
            self._band.hide()

    def _box_ground(self, a, b):
        """The ground under a screen rectangle, as a polygon [(x, y), ...] (None if it misses)."""
        from PySide6.QtCore import QPointF
        x0, x1 = sorted((a.x(), b.x()))
        y0, y1 = sorted((a.y(), b.y()))
        t = np.linspace(0.0, 1.0, 13)[:-1]
        edge = ([(x0 + (x1 - x0) * u, y0) for u in t] + [(x1, y0 + (y1 - y0) * u) for u in t] +
                [(x1 - (x1 - x0) * u, y1) for u in t] + [(x0, y1 - (y1 - y0) * u) for u in t])
        hits = [g for g in (self.ground_at(QPointF(x, y)) for x, y in edge) if g is not None]
        if len(hits) < 3:
            return None
        from shapely.geometry import MultiPoint
        hull = MultiPoint(hits).convex_hull
        if hull.geom_type != "Polygon" or hull.area <= 0:
            return None
        return [(float(x), float(y)) for x, y in list(hull.exterior.coords)[:-1]]

    def _drag_mode_changed(self, left_pans: bool):
        try:
            self.drag_mode.blockSignals(True)
            self.drag_mode.setCurrentIndex(1 if left_pans else 0)
            self.drag_mode.blockSignals(False)
            self._update_hint()
        except RuntimeError:                       # (this view was closed)
            pass

    def _update_hint(self):
        turn, pan = drag_words()
        if self.detecting:
            t = ("<b>Detect:</b> click a pile to outline it · Shift-drag a box to find every pile in it · "
                 f"{turn} to turn the view · {pan} to pan · Esc stops")
        elif self.drawing:
            t = ("<b>Drawing a pile:</b> click around the toe · double-click, right-click or Enter to finish · "
                 f"Backspace removes the last point · Esc cancels · {turn} to turn the view")
        elif self.editing:
            t = ("<b>Editing the toe</b> of the selected pile: drag a white handle along the ground · "
                 "click the ground just outside the pile to take its toe out to there · right-click a handle to "
                 "remove it")
        else:
            t = (f"Click a pile to select it · {turn} to turn the view · {pan}, Ctrl-drag or middle-drag "
                 "to pan · the wheel zooms to the mouse")
        self.hint.setText(t)

    def reset_view(self):
        if self.view is None or self.site is None:
            return
        from PySide6.QtGui import QVector3D
        b = self.site.bounds
        span = max(b[2] - b[0], b[3] - b[1])
        z = self.site.z[self.site.valid] if self.site.valid.any() else self.site.z
        cz = float(np.median(z))
        self.view.opts["center"] = QVector3D(0.0, 0.0, float(self._local_z(cz)))
        self.view.setCameraPosition(distance=span * 1.1, elevation=38, azimuth=-90)

    def zoom_to(self, polygon):
        if self.view is None or self.site is None or not polygon:
            return
        from PySide6.QtGui import QVector3D
        pts = np.array(polygon, float)
        c = pts.mean(axis=0)
        span = float(np.ptp(pts, axis=0).max())
        cz = float(np.median(self.ground_z(pts[:, 0], pts[:, 1])))
        self.view.opts["center"] = QVector3D(float(c[0] - self.origin[0]), float(c[1] - self.origin[1]),
                                             float(self._local_z(cz)))
        self.view.setCameraPosition(distance=span * 1.9 + 12.0 / self.unit_m, elevation=32)
        self._lod_key = None

    # ============================================================ point cloud
    def show_cloud(self, reload=False):
        """Switch to the point cloud (loading it in the background)."""
        if not self._mode_key().startswith("cloud"):
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(self.mode.findData("cloud"))
            self.mode.blockSignals(False)
            self._mode_changed()
            return
        p = self.project
        if p is None:
            return
        path = p.cloud_path
        if not path or not os.path.exists(path):
            self.loadCloudRequested.emit()
            return
        if self.cloud is not None and self.cloud_for == path and not reload:
            self._build_cloud()
            return
        if self._cloud_worker is not None and self._cloud_worker.isRunning():
            return
        budget = self.budget.currentData()
        cache = os.path.join(p.folder, ".cairn_cache") if p.path else None
        self.hint.setText(f"Loading the point cloud ({os.path.basename(path)})…")

        def job(progress):
            from ..core.pointcloud import load_cloud_cached
            return load_cloud_cached(path, budget, cache, progress=lambda v: progress(v))

        w = Worker(job, self)
        w.progress.connect(lambda v, _t: self.hint.setText(f"Loading the point cloud… {v}%"))

        def done(cloud):
            self.cloud, self.cloud_for = cloud, path
            self._update_hint()
            if cloud.count < cloud.total_points:
                self.hint.setText(self.hint.text() + f" · showing {cloud.count:,} of {cloud.total_points:,} points")
            self._build_cloud()

        def failed(msg):
            self._update_hint()
            QtWidgets.QMessageBox.warning(self, "Point cloud", f"Could not read the point cloud:\n{msg}")

        w.done.connect(done)
        w.failed.connect(failed)
        self._cloud_worker = w
        w.start()

    def _cloud_colors(self):
        c = self.cloud
        if self._mode_key() == "cloud" and c.rgb is not None:
            col = np.ones((c.count, 4), np.float32)
            col[:, :3] = c.rgb / 255.0
            return col
        from ..core.elevation import colormap
        t = self.ramp(c.xyz[:, 2]) if self.ramp is not None else np.zeros(c.count)
        return colormap(self.scale)(t).astype(np.float32)

    def _build_cloud(self):
        if self.cloud is None or self.view is None or self.site is None:
            return
        gl = _gl()
        pos = (self.cloud.xyz - self.origin).astype(np.float32)
        pos[:, 2] *= self.zx.value()
        it = self.items.get("cloud")
        if it is None:
            it = gl.GLScatterPlotItem(pxMode=True)
            it.setGLOptions("opaque")
            self.view.addItem(it)
            self.items["cloud"] = it
        it.setData(pos=pos, color=self._cloud_colors(), size=self.psize.value())
        it.setVisible(self._mode_key().startswith("cloud"))

    def _restyle_cloud(self):
        it = self.items.get("cloud")
        if it is not None and self.cloud is not None:
            it.setData(color=self._cloud_colors(), size=self.psize.value())

    # ================================================================ options
    def _show_mode_controls(self):
        cloud = self._mode_key().startswith("cloud")
        self.act_psize.setVisible(cloud)
        self.act_budget.setVisible(cloud)

    def _mode_changed(self):
        settings().setValue("view3d_mode", self._mode_key())
        self._show_mode_controls()
        cloud = self._mode_key().startswith("cloud")
        if self.site is None:
            if cloud and self.project is not None and not self.project.dsm_path:
                self.loadCloudRequested.emit()
            return
        for k in ("site", "patch"):
            if k in self.items:
                self.items[k].setVisible(not cloud)
        if cloud:
            if "cloud" in self.items and self.cloud is not None and self.cloud_for == self.project.cloud_path:
                self.items["cloud"].setVisible(True)
                self._restyle_cloud()
            else:
                self.show_cloud()
        else:
            if "cloud" in self.items:
                self.items["cloud"].setVisible(False)
            self._recolor()

    def _recolor(self):
        """Colours changed (mode or elevation style)."""
        if self.site is None:
            return
        self._make_ramp()
        if self._mode_key().startswith("cloud"):
            self._restyle_cloud()
            return
        self._site_cols = self._colors(self.site, self.site_rgb)
        self._refaces_site()
        if self.patch is not None:
            self._build_patch_mesh()
        elif "patch" in self.items:
            self.view.removeItem(self.items.pop("patch"))

    def _zx_changed(self):
        settings().setValue("view3d_zx", self.zx.value())
        if self.site is None:
            return
        old = getattr(self, "_zx_last", 1.5) or 1.5
        c = self.view.opts["center"]
        c.setZ(c.z() / old * self.zx.value())
        self.view.opts["center"] = c
        self._zx_last = self.zx.value()
        self._site_verts = self._positions(self.site)
        self._refaces_site()
        if self.patch is not None and not self._mode_key().startswith("cloud"):
            self._build_patch_mesh()
        if self.cloud is not None and "cloud" in self.items:
            self._build_cloud()
        self.refresh_piles()

    # ================================================================== mouse
    def _handle_at(self, pos):
        vl = getattr(self, "vertex_local", None)
        if not self.editing or vl is None or len(vl) == 0:
            return None
        s, ok = self.to_screen(vl)
        d = np.hypot(s[:, 0] - pos.x(), s[:, 1] - pos.y())
        d[~ok] = np.inf
        i = int(np.argmin(d))
        return i if d[i] <= PICK_PX else None

    def _press(self, ev) -> bool:
        self._press_pos = ev.position()
        if self.site is None:
            return False
        if (self.detecting and ev.button() == QtCore.Qt.LeftButton
                and ev.modifiers() & QtCore.Qt.ShiftModifier):
            self._box = ev.position()
            if self._band is None:
                self._band = QtWidgets.QRubberBand(QtWidgets.QRubberBand.Rectangle, self.view)
            self._band.setGeometry(QtCore.QRect(self._box.toPoint(), QtCore.QSize()))
            self._band.show()
            return True
        i = self._handle_at(ev.position())
        if i is None:
            return False
        if ev.button() == QtCore.Qt.RightButton:
            if i in self._sel:
                self.delete_selected_points()
                return True
            if len(self.edit_pts) > 3:
                self.edit_pts = np.delete(self.edit_pts, i, axis=0)
                self._hover = None
                self._emit_edit()
            return True
        if ev.button() == QtCore.Qt.LeftButton:
            self._drag, self._moved, self._mods = i, False, ev.modifiers()
            self._draw_selected()
            return True
        return False

    def _move(self, ev) -> bool:
        if self.site is None:
            return False
        pos = ev.position()
        if self._box is not None:
            self._band.setGeometry(QtCore.QRect(self._box.toPoint(), pos.toPoint()).normalized())
            return True
        if self._drag is not None:
            g = self.ground_at(pos)
            if g is not None:
                self.edit_pts[self._drag] = g
                self._moved = True
                self._draw_selected()
            return True
        if ev.buttons() == QtCore.Qt.NoButton:
            if self.editing:
                h = self._handle_at(pos)
                if h != self._hover:
                    self._hover = h
                    self.view.setCursor(QtCore.Qt.PointingHandCursor if h is not None else QtCore.Qt.ArrowCursor)
                    self._draw_selected()
            if self.drawing and self.draft:
                self.hover_xy = self.ground_at(pos)
                self._draw_draft()
        return False

    def _release(self, ev):
        if self._box is not None:
            a, b = self._box, ev.position()
            self._end_box()
            if abs(a.x() - b.x()) > CLICK_PX and abs(a.y() - b.y()) > CLICK_PX:
                area = self._box_ground(a, b)
                if area is not None:
                    self.areaSelected.emit(area)
                return
            g = self.ground_at(b)                     # a Shift-click: just the pile there
            if g is not None:
                self.detectAt.emit(*g)
            return
        if self._drag is not None:
            i, self._drag = self._drag, None
            if self._moved:
                self._emit_edit()
            else:
                # a click on a point: select it; Shift-click: every point from the last one clicked, the
                # shorter way round; Ctrl-click: add it or take it out
                mods = getattr(self, "_mods", QtCore.Qt.NoModifier)
                if mods & QtCore.Qt.ShiftModifier and self._anchor is not None and self._anchor < len(self.edit_pts):
                    from ..core.volumes import ring_between
                    self._select_points(ring_between(self.edit_pts.tolist(), self._anchor, i), self._anchor)
                elif mods & QtCore.Qt.ControlModifier:
                    sel = [k for k in self._sel if k != i] if i in self._sel else self._sel + [i]
                    self._select_points(sel, i)
                else:
                    self._select_points([i], i)
            return
        if self._skip_release:
            self._skip_release = False
            return
        if self.site is None or self._press_pos is None:
            return
        d = ev.position() - self._press_pos
        if math.hypot(d.x(), d.y()) > CLICK_PX:
            return                                   # it was a drag (orbit / pan)
        if self.drawing:
            if ev.button() == QtCore.Qt.LeftButton:
                g = self.ground_at(ev.position())
                if g is not None:
                    self.draft.append(g)
                    self._draw_draft()
            elif ev.button() == QtCore.Qt.RightButton:
                self._finish_draft()
            return
        if self.detecting:
            if ev.button() == QtCore.Qt.LeftButton:
                g = self.ground_at(ev.position())
                if g is not None:
                    self.detectAt.emit(*g)
            return
        if ev.button() == QtCore.Qt.LeftButton:
            g = self.ground_at(ev.position())
            if g is not None:
                pid = self.pile_at(*g)
                if pid is not None:
                    self.pileClicked.emit(pid)
                elif self.editing:
                    self.groundClicked.emit(*g)

    def _double(self, ev):
        self._skip_release = True
        if self.drawing:
            # the first click of a double-click has normally added this point already (repeats are dropped)
            g = self.ground_at(ev.position())
            if g is not None:
                self.draft.append(g)
            self._finish_draft()
            return
        if not self.editing or self.site is None or len(self.edit_pts) < 3:
            return
        g = self.ground_at(ev.position())
        if g is None or self.pile_at(*g) is None:
            return                     # outside the pile: its first click has already taken the toe out there
        p = np.array(g)
        n = len(self.edit_pts)
        best = min(range(n), key=lambda k: seg_dist(p, self.edit_pts[k], self.edit_pts[(k + 1) % n]))
        self.edit_pts = np.insert(self.edit_pts, best + 1, p, axis=0)
        self._emit_edit()

    def _wheel(self, ev) -> bool:
        """Zoom toward the ground under the mouse."""
        if self.site is None:
            return False
        delta = ev.angleDelta().y() or ev.angleDelta().x()
        if delta == 0 or (ev.modifiers() & QtCore.Qt.ControlModifier):
            return False
        f = 0.999 ** delta
        q = self.ground_at(ev.position(), local=True)
        c = self.view.opts["center"]
        if q is not None:
            from PySide6.QtGui import QVector3D
            g = QVector3D(float(q[0]), float(q[1]), float(q[2]))
            self.view.opts["center"] = g + (c - g) * f
        self.view.opts["distance"] *= f
        self.view.update()
        return True

    def _key(self, ev) -> bool:
        k = ev.key()
        if self.editing and self._sel and not self.drawing:
            if k == QtCore.Qt.Key_Backspace:
                self.delete_selected_points()
                return True
            if k == QtCore.Qt.Key_Escape:
                self._select_points([])
                return True
        if self.detecting and k == QtCore.Qt.Key_Escape:
            if self._box is not None:
                self._end_box()
            else:
                self.toolEnded.emit()
            return True
        if self.drawing:
            if k in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self._finish_draft()
                return True
            if k == QtCore.Qt.Key_Backspace and self.draft:
                self.draft.pop()
                self._draw_draft()
                return True
            if k == QtCore.Qt.Key_Escape:
                if self.draft:
                    self.draft = []
                    self._draw_draft()
                return True
        return False

    def _finish_draft(self):
        cell = self.site.cell if self.site is not None else 0.0
        if self.patch is not None:
            cell = min(cell, self.patch.cell)
        tol = max(0.5 * cell, 1e-9)
        clean = []
        for p in self.draft:
            if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > tol:
                clean.append(p)
        if len(clean) > 3 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) <= tol:
            clean.pop()                     # finished on the first point
        self.draft, self.hover_xy = [], None
        self._draw_draft()
        if len(clean) >= 3:
            self.polygonFinished.emit([(float(x), float(y)) for x, y in clean])

    def _emit_edit(self):
        if self.selected is not None:
            self.pileEdited.emit(self.selected, [(float(x), float(y)) for x, y in self.edit_pts])

    def pile_at(self, x, y):
        from shapely.geometry import Point, Polygon
        pt = Point(x, y)
        best = None
        for p in self.project.stockpiles if self.project is not None else []:
            if len(p.polygon) < 3:
                continue
            poly = Polygon(p.polygon)
            if poly.is_valid and poly.contains(pt) and (best is None or poly.area < best[1]):
                best = (p.id, poly.area)
        return best[0] if best else None


# the 2D page used to embed a single-pile editor; keep the old name importable
ToeEditor3D = SiteView3D

__all__ = ["SiteView3D", "Lattice", "densify", "T"]
