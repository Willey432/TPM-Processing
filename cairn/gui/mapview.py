"""Interactive 2D map: backdrop layers, pile polygons, drawing/editing tools."""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets
from shapely.geometry import Point, Polygon

from ..core.surface import hillshade
from ..core.elevation import SCALES, STRETCHES, ElevationStyle, colormap, elevation_rgba

from .common import T as _T, WrapBar
pg.setConfigOptions(imageAxisOrder="row-major", antialias=True, background=_T["plot_bg"], foreground=_T["plot_fg"])

INK = "#191919"


def _qcolor(hexstr, alpha=255):
    c = QtGui.QColor(hexstr)
    c.setAlpha(alpha)
    return c


def _pen(color, width=2.0, style=QtCore.Qt.SolidLine):
    p = pg.mkPen(color, width=width, style=style)
    p.setCosmetic(True)
    return p


class _ElevationBus(QtCore.QObject):
    """Shared elevation colouring for every map in the app (saved between sessions)."""
    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        import json
        from .common import settings
        try:
            d = json.loads(settings().value("elevation_style", "") or "{}")
        except Exception:
            d = {}
        self.style = ElevationStyle.from_dict(d)

    def set(self, style: ElevationStyle):
        import json
        from .common import settings
        self.style = style
        settings().setValue("elevation_style", json.dumps(style.to_dict()))
        self.changed.emit()


_bus = None


def elevation_bus() -> _ElevationBus:
    global _bus
    if _bus is None:
        _bus = _ElevationBus()
    return _bus


def rgba_from_cmap(values, cmap, vmin, vmax, alpha=0.9):
    norm = np.clip((values - vmin) / max(vmax - vmin, 1e-12), 0, 1)
    rgba = (cmap(norm) * 255).astype(np.uint8)
    rgba[..., 3] = np.where(np.isnan(values), 0, int(alpha * 255))
    return rgba


class _ToolViewBox(pg.ViewBox):
    """A ViewBox whose mouse drags a tool can take before they pan the map, and whose map can be
    turned: everything added to it hangs from one 'rotor' item, in CRS (data) coordinates, and the
    rotor turns them about a point. Items added with ``turn=False`` (the Detect box) stay in the
    view's own, screen-aligned coordinates."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.drag_hook = None
        self.rotor = QtWidgets.QGraphicsRectItem()
        self.rotor.setPen(QtGui.QPen(QtCore.Qt.NoPen))
        self.rotor.setFlag(QtWidgets.QGraphicsItem.ItemHasNoContents, True)
        super().addItem(self.rotor, ignoreBounds=True)
        self.angle = 0.0

    def addItem(self, item, ignoreBounds=False, turn=True):
        super().addItem(item, ignoreBounds)
        if turn:
            item.setParentItem(self.rotor)

    # data (CRS) <-> view (screen-aligned, what setRange works in)
    def data_to_view(self, x, y) -> QtCore.QPointF:
        return self.rotor.mapToParent(QtCore.QPointF(x, y))

    def view_to_data(self, p: QtCore.QPointF) -> QtCore.QPointF:
        return self.rotor.mapFromParent(p)

    def scene_to_data(self, p) -> QtCore.QPointF:
        return self.view_to_data(self.mapSceneToView(p))

    def data_to_scene(self, x, y) -> QtCore.QPointF:
        return self.mapViewToScene(self.data_to_view(x, y))

    def set_angle(self, deg: float):
        """Turn the map ``deg`` clockwise (0 = north up), about the middle of the screen."""
        deg = float(deg) % 360.0
        (x0, x1), (y0, y1) = self.viewRange()
        mid = self.view_to_data(QtCore.QPointF((x0 + x1) / 2, (y0 + y1) / 2))
        cx, cy = mid.x(), mid.y()
        t = QtGui.QTransform()
        t.translate(cx, cy)
        t.rotate(-deg)                       # (the view's y axis points up: negative turns clockwise)
        t.translate(-cx, -cy)
        self.rotor.setTransform(t)
        self.angle = deg
        hw, hh = (x1 - x0) / 2, (y1 - y0) / 2
        self.setRange(xRange=(cx - hw, cx + hw), yRange=(cy - hh, cy + hh), padding=0)

    def mouseDragEvent(self, ev, axis=None):
        if self.drag_hook is not None and axis is None and self.drag_hook(ev):
            return
        super().mouseDragEvent(ev, axis)


class NorthArrow(QtWidgets.QWidget):
    """A small compass needle in the map's corner, shown while the map is turned; click it to
    put north back up."""
    clicked = QtCore.Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(46, 46)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip("North. Click to put north back up.")
        self.angle = 0.0

    def set_angle(self, deg: float):
        self.angle = deg
        self.update()

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            self.clicked.emit()
            ev.accept()

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(_pen("#c2c2c2", 1))
        p.setBrush(QtGui.QBrush(_qcolor("#ffffff", 225)))
        p.drawEllipse(QtCore.QRectF(1, 1, 44, 44))
        p.translate(23, 23)
        p.rotate(self.angle)                        # north turns with the map
        p.setPen(QtGui.QPen(QtCore.Qt.NoPen))
        p.setBrush(QtGui.QBrush(_qcolor("#d0302f")))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(0, -15), QtCore.QPointF(5, 0), QtCore.QPointF(-5, 0)]))
        p.setBrush(QtGui.QBrush(_qcolor("#8a8a8a")))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(0, 15), QtCore.QPointF(5, 0), QtCore.QPointF(-5, 0)]))
        p.setPen(_pen(INK, 1))
        f = p.font()
        f.setPointSizeF(7.5)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QtCore.QRectF(-8, -23, 16, 9), QtCore.Qt.AlignCenter, "N")
        p.end()


class _ToeROI(pg.PolyLineROI):
    """The toe being edited: its points can be selected (click, Shift-click for all between) and deleted."""

    def __init__(self, coords, canvas, **kw):
        self._canvas = canvas
        super().__init__(coords, **kw)

    def addHandle(self, info, index=None):
        h = super().addHandle(info, index=index)
        h.sigClicked.connect(self._canvas._handle_clicked)
        menu = h.getMenu()
        act = menu.addAction("Delete the selected points")
        act.triggered.connect(lambda _=False, h=h: self._canvas._delete_from_menu(h))
        return h


class MapCanvas(pg.PlotWidget):
    """A pyqtgraph plot in CRS coordinates with an equal aspect ratio."""
    mouseMovedData = QtCore.Signal(float, float)
    clickedData = QtCore.Signal(float, float, int)   # x, y, button
    groundClicked = QtCore.Signal(float, float)      # a left click on no pile, with no tool on
    polygonFinished = QtCore.Signal(list)            # [(x, y), ...]
    polylineChanged = QtCore.Signal(list)
    pileClicked = QtCore.Signal(int)
    pileEdited = QtCore.Signal(int, list)
    editSelection = QtCore.Signal(int)               # toe points selected while editing (0: none)
    detectAt = QtCore.Signal(float, float)           # Detect tool: a click
    areaSelected = QtCore.Signal(list)               # Detect tool: a box dragged [(x, y), ...]
    toolEnded = QtCore.Signal()                      # Esc left the current tool
    rotated = QtCore.Signal(float)                   # the map was turned: degrees clockwise, 0 = north up

    MODE_NONE, MODE_DRAW, MODE_MEASURE, MODE_DETECT = 0, 1, 2, 3

    def __init__(self, parent=None):
        super().__init__(parent, viewBox=_ToolViewBox())
        self.plotItem.hideAxis("left")
        self.plotItem.hideAxis("bottom")
        self.plotItem.setMenuEnabled(False)
        self.vb = self.plotItem.getViewBox()
        self.vb.setAspectLocked(True)
        self.vb.setMouseMode(pg.ViewBox.PanMode)
        self.setMouseTracking(True)
        self.layers: dict[str, pg.ImageItem] = {}
        self.pile_items: dict[int, tuple] = {}
        self.overlay_items: list = []
        self.mode = self.MODE_NONE
        self.draw_pts: list[tuple[float, float]] = []
        self.draw_item = pg.PlotDataItem(pen=_pen("#ff3b30", 2), symbol="o", symbolSize=7,
                                         symbolBrush="#ffffff", symbolPen=_pen("#ff3b30", 1.5))
        self.draw_item.setZValue(100)
        self.vb.addItem(self.draw_item)
        self.measure_label = pg.TextItem("", anchor=(0, 1), color=INK, fill=pg.mkBrush(255, 255, 255, 225),
                                         border=_pen("#c2c2c2", 1))
        self.measure_label.setZValue(110)
        self.vb.addItem(self.measure_label)
        self.measure_label.hide()
        self.box_item = QtWidgets.QGraphicsRectItem()
        self.box_item.setPen(_pen("#ffcc00", 2, QtCore.Qt.DashLine))
        self.box_item.setBrush(QtGui.QBrush(_qcolor("#ffcc00", 40)))
        self.box_item.setZValue(120)
        self.box_item.hide()
        self.vb.addItem(self.box_item, turn=False)
        self.vb.drag_hook = self._tool_drag
        self.edit_roi: pg.PolyLineROI | None = None
        self.edit_id: int | None = None
        self.edit_sel: list = []                         # selected handles of the toe being edited
        self._edit_anchor = None                         # (the point a Shift-click selects from)
        self.scene().sigMouseMoved.connect(self._moved)
        self.scene().sigMouseClicked.connect(self._clicked)
        self.unit_m = 1.0
        # live readout beside the mouse (elevation, cut / fill…), filled in by the page
        self.readout = QtWidgets.QLabel(self)
        self.readout.setObjectName("mapreadout")
        self.readout.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.readout.setTextFormat(QtCore.Qt.RichText)
        self.readout.setStyleSheet("QLabel#mapreadout { background: rgba(20, 22, 26, 225); color: #f2f4f7; "
                                   "border: 1px solid rgba(255, 255, 255, 60); border-radius: 7px; "
                                   "padding: 4px 8px; font-size: 12px; }")
        self.readout.hide()
        self._mouse_px = None
        self.measure_fmt = None   # callable(length_m, area_m2) -> str
        self.north = NorthArrow(self)
        self.north.clicked.connect(lambda: self.set_rotation(0.0))
        self.north.hide()

    # ----------------------------------------------------------- backdrops
    def clear_layers(self):
        for it in self.layers.values():
            self.vb.removeItem(it)
        self.layers.clear()
        self._elev_src = None

    def set_rgba_layer(self, name: str, rgba: np.ndarray, bounds, z=-100, visible=True):
        """rgba rows are north-up; bounds = (xmin, ymin, xmax, ymax)."""
        if name in self.layers:
            self.vb.removeItem(self.layers.pop(name))
        img = pg.ImageItem(np.ascontiguousarray(np.flipud(rgba)))
        x0, y0, x1, y1 = bounds
        img.setRect(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
        img.setZValue(z)
        img.setVisible(visible)
        self.vb.addItem(img)
        self.layers[name] = img
        return img

    def show_layer(self, name: str, visible: bool = True):
        if name in self.layers:
            self.layers[name].setVisible(visible)

    def set_dsm_layers(self, grid):
        """Hillshade + colored elevation from a DSM overview grid."""
        z = grid.data
        hs = hillshade(z, grid.cell)
        valid = ~np.isnan(z)
        a = np.where(valid, 255, 0).astype(np.uint8)
        g = (np.nan_to_num(0.2 + 0.75 * hs, nan=1.0) * 255).astype(np.uint8)
        self.set_rgba_layer("hillshade", np.dstack([g, g, g, a]), grid.bounds, z=-90, visible=False)
        self._elev_src = (grid, hs)
        self.restyle_elevation(elevation_bus().style)

    def restyle_elevation(self, style: ElevationStyle):
        """(Re)colour the elevation layer; returns the ramp for the legend."""
        if getattr(self, "_elev_src", None) is None:
            return None
        grid, hs = self._elev_src
        rgba, self.elev_ramp = elevation_rgba(grid.data, grid.cell, style, hs)
        visible = "elevation" in self.layers and self.layers["elevation"].isVisible()
        self.set_rgba_layer("elevation", rgba, grid.bounds, z=-89, visible=visible)
        return self.elev_ramp

    def fit(self, bounds=None):
        if bounds is None:
            items = list(self.layers.values())
            if not items:
                return
            r = items[0].mapRectToParent(items[0].boundingRect())
            for it in items[1:]:
                r = r.united(it.mapRectToParent(it.boundingRect()))
            self.vb.setRange(rect=self.vb.rotor.mapRectToParent(r), padding=0.02)
        else:
            x0, y0, x1, y1 = bounds
            r = self.vb.rotor.mapRectToParent(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
            self.vb.setRange(xRange=(r.left(), r.right()), yRange=(r.top(), r.bottom()), padding=0.05)

    def visible_bounds(self):
        """The CRS box around what the map shows now (all of it, when the map is turned)."""
        r = self.vb.rotor.mapRectFromParent(self.vb.viewRect())
        return (r.left(), r.top(), r.right(), r.bottom()) if r.top() < r.bottom() else \
            (r.left(), r.bottom(), r.right(), r.top())

    # ----------------------------------------------------------- rotation

    @property
    def rotation(self) -> float:
        return self.vb.angle

    def set_rotation(self, deg: float):
        """Turn the map ``deg`` degrees clockwise (0 = north up) about the middle of the view."""
        deg = float(deg) % 360.0
        if abs(((deg - self.vb.angle) + 180) % 360 - 180) < 1e-9:
            return
        self.vb.set_angle(deg)
        self._place_north()
        self.rotated.emit(self.vb.angle)

    def rotate_by(self, step: float):
        self.set_rotation(self.vb.angle + step)

    def data_to_widget(self, x, y) -> QtCore.QPoint:
        """Widget pixel of a CRS point (tests, tool hints)."""
        return self.mapFromScene(self.vb.data_to_scene(x, y))

    def _place_north(self):
        a = self.vb.angle
        self.north.setVisible(a != 0.0)
        self.north.set_angle(a)
        self.north.move(self.width() - self.north.width() - 10, 10)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "north"):
            self._place_north()

    # ----------------------------------------------------------- overlays
    def clear_overlays(self):
        for it in self.overlay_items:
            self.vb.removeItem(it)
        self.overlay_items = []

    def add_overlay_image(self, rgba, bounds, z=-10):
        img = pg.ImageItem(np.ascontiguousarray(np.flipud(rgba)))
        x0, y0, x1, y1 = bounds
        img.setRect(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
        img.setZValue(z)
        self.vb.addItem(img)
        self.overlay_items.append(img)
        return img

    def add_overlay_polygon(self, coords, color=INK, width=1.5, dashed=False, fill=None):
        poly = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in coords])
        it = QtWidgets.QGraphicsPolygonItem(poly)
        it.setPen(_pen(color, width, QtCore.Qt.DashLine if dashed else QtCore.Qt.SolidLine))
        it.setBrush(QtGui.QBrush(_qcolor(fill, 60)) if fill else QtGui.QBrush(QtCore.Qt.NoBrush))
        it.setZValue(20)
        self.vb.addItem(it)
        self.overlay_items.append(it)
        return it

    def add_overlay_text(self, x, y, text, color="#ffffff"):
        """Small boxed note on the map (e.g. 'ignored: tree')."""
        t = pg.TextItem(html=f"<span style='font-size:8pt;color:{color}'>{text}</span>", anchor=(0.5, 0.5),
                        fill=pg.mkBrush(25, 25, 25, 170))
        t.setPos(x, y)
        t.setZValue(21)
        self.vb.addItem(t)
        self.overlay_items.append(t)
        return t

    # -------------------------------------------------------------- piles
    def clear_piles(self):
        for pid in list(self.pile_items):
            self.remove_pile(pid)
        self.end_edit()

    def remove_pile(self, pid: int):
        items = self.pile_items.pop(pid, None)
        if items:
            for it in items[:2]:   # polygon item, label item (3rd entry is the coordinate list)
                self.vb.removeItem(it)
        for it in getattr(self, "hidden_items", {}).pop(pid, []):
            self.vb.removeItem(it)

    def set_pile(self, pid: int, coords, color: str, label: str, selected=False, fill_alpha=70, hidden=(),
                 bunker=()):
        self.remove_pile(pid)
        self.hidden_items = getattr(self, "hidden_items", {})
        if bunker and len(bunker) == 4:
            # its bunker's three walls: a heavy grey line
            path = QtGui.QPainterPath(QtCore.QPointF(*bunker[0]))
            for x, y in bunker[1:]:
                path.lineTo(x, y)
            for col, w in (("#000000", 7.0), ("#c9ccd1", 4.0)):
                li = QtWidgets.QGraphicsPathItem(path)
                li.setPen(_pen(col, w))
                li.setZValue(61)
                self.vb.addItem(li)
                self.hidden_items.setdefault(pid, []).append(li)
        # the toe a tree hides (assumed, not measured): dashed white along the outline
        self.hidden_items = getattr(self, "hidden_items", {})
        for h in hidden or ():
            path = QtGui.QPainterPath(QtCore.QPointF(*h[0]))
            for x, y in h[1:]:
                path.lineTo(x, y)
            for col, w, dash in (("#000000", 5.0, False), ("#ffffff", 3.0, True)):
                li = QtWidgets.QGraphicsPathItem(path)
                pen = _pen(col, w)
                if dash:
                    pen.setStyle(QtCore.Qt.DashLine)
                li.setPen(pen)
                li.setZValue(62)         # (over the edit outline too)
                self.vb.addItem(li)
                self.hidden_items.setdefault(pid, []).append(li)
        poly = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in coords])
        it = QtWidgets.QGraphicsPolygonItem(poly)
        it.setPen(_pen("#ffffff" if selected else color, 3.0 if selected else 2.0))
        it.setBrush(QtGui.QBrush(_qcolor(color, fill_alpha)))
        it.setZValue(30 if selected else 25)
        self.vb.addItem(it)
        c = Polygon(coords).representative_point()
        txt = pg.TextItem(html=f"<div style='font-weight:600;color:{INK};padding:0 3px'>{label}</div>",
                          anchor=(0.5, 0.5), fill=pg.mkBrush(255, 255, 255, 230), border=_pen(INK, 1))
        txt.setPos(c.x, c.y)
        txt.setZValue(40)
        self.vb.addItem(txt)
        self.pile_items[pid] = (it, txt, list(coords))

    def pile_at(self, x, y):
        pt = Point(x, y)
        hits = []
        for pid, (_it, _t, coords) in self.pile_items.items():
            try:
                pg_ = Polygon(coords)
                if pg_.contains(pt):
                    hits.append((pg_.area, pid))
            except Exception:
                continue
        return min(hits)[1] if hits else None

    # ------------------------------------------------------------ editing
    def begin_edit(self, pid: int):
        self.end_edit()
        if pid not in self.pile_items:
            return
        from ..core.volumes import edit_points
        coords = edit_points(self.pile_items[pid][2])      # few enough points to grab (shape kept)
        roi = _ToeROI(coords, self, closed=True, pen=_pen("#ffcc00", 2.5), movable=False,
                      handlePen=_pen("#191919", 1.5), handleHoverPen=_pen("#5bc0eb", 2.5))
        roi.setZValue(60)
        self.vb.addItem(roi)
        roi.sigRegionChangeFinished.connect(self._roi_changed)
        self.edit_roi, self.edit_id = roi, pid

    def end_edit(self):
        if self.edit_roi is not None:
            self.vb.removeItem(self.edit_roi)
        self.edit_roi, self.edit_id = None, None
        self._select_points([])

    # selecting toe points to delete: a click selects one, a Shift-click every point from the last one
    # clicked to this one, the shorter way round; Delete removes them
    def _handle_clicked(self, h, ev):
        if self.edit_roi is None or ev.button() != QtCore.Qt.LeftButton:
            return
        self.setFocus()
        hs = self.edit_roi.getHandles()
        if h not in hs:
            return
        if ev.modifiers() & QtCore.Qt.ShiftModifier and self._edit_anchor in hs:
            from ..core.volumes import ring_between
            pts = [(p.x(), p.y()) for p in (self.edit_roi.mapToParent(x.pos()) for x in hs)]
            idx = ring_between(pts, hs.index(self._edit_anchor), hs.index(h))
            self._select_points([hs[k] for k in idx])
        elif ev.modifiers() & QtCore.Qt.ControlModifier:
            sel = [x for x in self.edit_sel if x is not h] if h in self.edit_sel else self.edit_sel + [h]
            self._select_points(sel)
            self._edit_anchor = h
        else:
            self._select_points([h])
            self._edit_anchor = h

    def _on_edit_point(self, scene_pos) -> bool:
        hs = self.edit_roi.getHandles()
        return any(it in hs for it in self.scene().items(scene_pos))

    def _select_points(self, sel):
        for h in self.edit_sel:
            try:
                h.pen = _pen("#191919", 1.5)
                h.currentPen = h.pen
                h.update()
            except RuntimeError:                        # (removed with its ROI)
                pass
        self.edit_sel = list(sel)
        for h in self.edit_sel:
            h.pen = _pen("#ff3b30", 4.0)
            h.currentPen = h.pen
            h.update()
        if not sel:
            self._edit_anchor = None
        self.editSelection.emit(len(self.edit_sel))

    def _delete_from_menu(self, h):
        if h not in self.edit_sel:
            self._select_points([h])
        self.delete_selected_points()

    def delete_selected_points(self) -> bool:
        """Delete the selected toe points (the outline must keep three). True if any were deleted."""
        roi = self.edit_roi
        if roi is None or not self.edit_sel:
            return False
        hs = roi.getHandles()
        keep = [h for h in hs if h not in self.edit_sel]
        if len(keep) < 3:
            self.editSelection.emit(-1)                  # (too many: an outline needs three points)
            return False
        pts = [(float(h.pos().x()), float(h.pos().y())) for h in keep]
        self.edit_sel, self._edit_anchor = [], None
        roi.blockSignals(True)
        try:
            roi.setPoints(pts)
        finally:
            roi.blockSignals(False)
        self.editSelection.emit(0)
        self._roi_changed(roi)
        return True

    def _roi_changed(self, roi):
        pts = []
        for h in roi.getHandles():
            p = roi.mapToParent(h.pos())
            pts.append((float(p.x()), float(p.y())))
        if len(pts) >= 3 and self.edit_id is not None:
            self.pileEdited.emit(self.edit_id, pts)

    # ------------------------------------------------------------- tools
    def set_mode(self, mode: int):
        self.mode = mode
        self.draw_pts = []
        self.draw_item.setData([], [])
        self.measure_label.hide()
        self.box_item.hide()
        self.setCursor(QtCore.Qt.CrossCursor if mode else QtCore.Qt.ArrowCursor)

    def keyPressEvent(self, ev):
        if ev.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace) and self.edit_sel and not self.draw_pts:
            self.delete_selected_points()
            return
        if ev.key() == QtCore.Qt.Key_Escape and self.edit_sel:
            self._select_points([])
            return
        if ev.key() == QtCore.Qt.Key_Escape:
            if self.draw_pts:
                self.draw_pts = []
                self.draw_item.setData([], [])
                self.measure_label.hide()
            elif self.mode:
                self.set_mode(self.MODE_NONE)
                self.toolEnded.emit()
            return
        if ev.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and self.mode == self.MODE_DRAW:
            self._finish_polygon()
            return
        if ev.key() in (QtCore.Qt.Key_BracketLeft, QtCore.Qt.Key_BracketRight) and not ev.modifiers():
            self.rotate_by(-15.0 if ev.key() == QtCore.Qt.Key_BracketLeft else 15.0)
            return
        if ev.key() == QtCore.Qt.Key_Backspace and self.draw_pts:
            self.draw_pts.pop()
            self._update_draw()
            return
        super().keyPressEvent(ev)

    def set_readout(self, html: str):
        """Show ``html`` beside the mouse (hidden when empty or the mouse is off the map)."""
        if not html or self._mouse_px is None:
            self.readout.hide()
            return
        self.readout.setText(html)
        self.readout.adjustSize()
        m = self._mouse_px
        w, h = self.readout.width(), self.readout.height()
        x = m.x() + 18 if m.x() + 18 + w < self.width() - 4 else m.x() - 14 - w
        y = m.y() + 18 if m.y() + 18 + h < self.height() - 4 else m.y() - 14 - h
        self.readout.move(int(max(4, x)), int(max(4, y)))
        self.readout.show()
        self.readout.raise_()

    def leaveEvent(self, ev):
        self._mouse_px = None
        self.readout.hide()
        super().leaveEvent(ev)

    def _moved(self, pos):
        if not self.vb.sceneBoundingRect().contains(pos):
            self._mouse_px = None
            self.readout.hide()
            return
        self._mouse_px = self.viewport().mapTo(self, self.mapFromScene(pos))
        p = self.vb.scene_to_data(pos)
        self.mouseMovedData.emit(p.x(), p.y())
        if self.mode and self.draw_pts:
            self._update_draw((p.x(), p.y()))

    def _tool_drag(self, ev) -> bool:
        """Detect tool: a left drag draws a box (Ctrl-drag and middle-drag still pan)."""
        if (self.mode != self.MODE_DETECT or ev.button() != QtCore.Qt.LeftButton
                or ev.modifiers() & QtCore.Qt.ControlModifier):
            return False
        ev.accept()
        a = self.vb.mapSceneToView(ev.buttonDownScenePos())
        b = self.vb.mapSceneToView(ev.scenePos())
        rect = QtCore.QRectF(a, b).normalized()          # (on screen: turned with the map, if it is)
        if ev.isFinish():
            self.box_item.hide()
            if rect.width() > 0 and rect.height() > 0:
                corners = [rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()]
                pts = [self.vb.view_to_data(c) for c in corners]
                self.areaSelected.emit([(p.x(), p.y()) for p in pts])
        else:
            self.box_item.setRect(rect)
            self.box_item.show()
        return True

    def _clicked(self, ev):
        p = self.vb.scene_to_data(ev.scenePos())
        x, y = p.x(), p.y()
        btn = ev.button()
        if self.mode == self.MODE_DETECT:
            if btn == QtCore.Qt.LeftButton and not ev.double():
                self.detectAt.emit(x, y)
                ev.accept()
            return
        if self.mode in (self.MODE_DRAW, self.MODE_MEASURE):
            if btn == QtCore.Qt.LeftButton:
                if ev.double():
                    if self.mode == self.MODE_DRAW:
                        self._finish_polygon()
                    return
                self.draw_pts.append((x, y))
                self._update_draw()
                ev.accept()
            elif btn == QtCore.Qt.RightButton:
                if self.mode == self.MODE_DRAW:
                    self._finish_polygon()
                else:
                    self.draw_pts = []
                    self._update_draw()
                ev.accept()
            return
        if self.edit_roi is not None and self._on_edit_point(ev.scenePos()):
            return                       # (a click on a toe point being edited selects it: see _handle_clicked)
        if btn == QtCore.Qt.LeftButton and not ev.double():
            pid = self.pile_at(x, y)
            if pid is not None:
                self.pileClicked.emit(pid)
            elif self.mode == self.MODE_NONE:
                self.groundClicked.emit(x, y)
        self.clickedData.emit(x, y, int(btn.value) if hasattr(btn, "value") else int(btn))

    def _update_draw(self, hover=None):
        pts = list(self.draw_pts)
        if hover is not None:
            pts.append(hover)
        if self.mode == self.MODE_DRAW and len(pts) >= 3 and getattr(self, "min_points", 3) >= 3:
            pts_closed = pts + [pts[0]]
        else:
            pts_closed = pts
        if pts_closed:
            xs, ys = zip(*pts_closed)
            self.draw_item.setData(list(xs), list(ys))
        else:
            self.draw_item.setData([], [])
        if self.mode == self.MODE_MEASURE and len(pts) >= 2:
            a = np.array(pts)
            length = float(np.hypot(*np.diff(a, axis=0).T).sum()) * self.unit_m
            area = Polygon(pts).area * self.unit_m ** 2 if len(pts) >= 3 else 0.0
            txt = self.measure_fmt(length, area) if self.measure_fmt else f"{length:.2f} m"
            self.measure_label.setText(txt)
            self.measure_label.setPos(*pts[-1])
            self.measure_label.show()
        elif self.mode == self.MODE_MEASURE:
            self.measure_label.hide()

    def _finish_polygon(self):
        pts = self.draw_pts
        # a double-click adds the same point twice; drop near-duplicates
        clean = []
        for p in pts:
            if not clean or np.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-6 * max(1.0, abs(p[0])):
                clean.append(p)
        self.draw_pts = []
        self.draw_item.setData([], [])
        if len(clean) >= getattr(self, "min_points", 3):
            self.polygonFinished.emit(clean)


class ElevationLegend(QtWidgets.QWidget):
    """Colour bar drawn over the map's lower-left corner while Elevation is shown."""

    def __init__(self, parent):
        super().__init__(parent)
        self.ramp, self.style, self.fmt, self.title = None, None, str, ""
        self.setFixedSize(150, 205)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip("Click to change the elevation colours")
        self.on_click = None

    def mousePressEvent(self, ev):
        if self.on_click:
            self.on_click()

    def set_ramp(self, ramp, style, fmt, title):
        self.ramp, self.style, self.fmt, self.title = ramp, style, fmt, title
        self.update()

    def paintEvent(self, ev):
        if self.ramp is None:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(_T["surface"]))
        p.setOpacity(0.92)
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 6, 6)
        p.setOpacity(1.0)
        f = p.font()
        f.setPointSizeF(8.0)
        p.setFont(f)
        p.setPen(QtGui.QColor(_T["ink"]))
        p.drawText(QtCore.QRect(10, 6, self.width() - 16, 16), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                   self.title)
        x0, y0, bw, bh = 12, 32, 16, self.height() - 66
        cm = colormap(self.style.scale)
        grad = QtGui.QLinearGradient(0, y0 + bh, 0, y0)
        for k in range(17):
            r, g, b, _ = cm(k / 16)
            grad.setColorAt(k / 16, QtGui.QColor.fromRgbF(r, g, b))
        p.setBrush(grad)
        p.setPen(QtGui.QPen(QtGui.QColor(_T["border"]), 1))
        p.drawRect(x0, y0, bw, bh)
        p.setPen(QtGui.QColor(_T["ink"]))
        for pos, val in self.ramp.ticks(6):
            y = y0 + bh - pos * bh
            p.drawLine(QtCore.QPointF(x0 + bw, y), QtCore.QPointF(x0 + bw + 4, y))
            p.drawText(QtCore.QRectF(x0 + bw + 8, y - 8, self.width() - x0 - bw - 12, 16),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self.fmt(val))
        p.setPen(QtGui.QColor(_T["ink2"]))
        note = {"equalize": "equalized", "percentile": "2–98 %", "manual": "custom range"}[self.style.stretch]
        p.drawText(QtCore.QRect(10, self.height() - 22, self.width() - 16, 16),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, note + (" · tilt removed" if self.style.detrend else ""))
        p.end()


class ElevationStyleDialog(QtWidgets.QDialog):
    """Live controls for the elevation colours (applies to every map)."""

    def __init__(self, fmt_unit, to_dsm, from_dsm, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Elevation colours")
        self.to_dsm, self.from_dsm = to_dsm, from_dsm
        st = elevation_bus().style
        lay = QtWidgets.QFormLayout(self)
        tip = QtWidgets.QLabel("Equalized spreads the colours over the elevations the site actually has, so "
                               "small differences on a flat yard show up. Remove tilt helps on sites that "
                               "slope gently from one end to the other.")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        lay.addRow(tip)
        self.stretch = QtWidgets.QComboBox()
        for k, v in STRETCHES.items():
            self.stretch.addItem(v, k)
        self.stretch.setCurrentIndex(self.stretch.findData(st.stretch))
        self.scale = QtWidgets.QComboBox()
        self.scale.addItems(SCALES)
        self.scale.setCurrentText(st.scale)
        self.relief = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.relief.setRange(0, 100)
        self.relief.setValue(int(round(st.relief * 100)))
        self.detrend = QtWidgets.QCheckBox("Remove the site's overall tilt")
        self.detrend.setChecked(st.detrend)
        self.lo, self.hi = QtWidgets.QDoubleSpinBox(), QtWidgets.QDoubleSpinBox()
        for s in (self.lo, self.hi):
            s.setRange(-1e6, 1e6)
            s.setDecimals(2)
            s.setSuffix(f" {fmt_unit}")
            s.setKeyboardTracking(False)
        if st.lo is not None:
            self.lo.setValue(from_dsm(st.lo))
        if st.hi is not None:
            self.hi.setValue(from_dsm(st.hi))
        rng = QtWidgets.QHBoxLayout()
        rng.addWidget(self.lo)
        rng.addWidget(QtWidgets.QLabel("to"))
        rng.addWidget(self.hi)
        self.rng_w = QtWidgets.QWidget()
        self.rng_w.setLayout(rng)
        rng.setContentsMargins(0, 0, 0, 0)
        lay.addRow("Stretch", self.stretch)
        lay.addRow("Range", self.rng_w)
        lay.addRow("Colours", self.scale)
        lay.addRow("Relief shading", self.relief)
        lay.addRow(self.detrend)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close | QtWidgets.QDialogButtonBox.RestoreDefaults)
        bb.rejected.connect(self.close)
        bb.button(QtWidgets.QDialogButtonBox.RestoreDefaults).clicked.connect(self._defaults)
        lay.addRow(bb)
        self.stretch.currentIndexChanged.connect(self._apply)
        self.scale.currentTextChanged.connect(self._apply)
        self.relief.valueChanged.connect(self._apply)
        self.detrend.toggled.connect(self._apply)
        self.lo.valueChanged.connect(self._apply)
        self.hi.valueChanged.connect(self._apply)
        self.rng_w.setEnabled(st.stretch == "manual")

    def seed_range(self, lo, hi):
        """Fill the custom range from the current colours the first time it is used."""
        if elevation_bus().style.lo is None:
            for s, v in ((self.lo, lo), (self.hi, hi)):
                s.blockSignals(True)
                s.setValue(self.from_dsm(v))
                s.blockSignals(False)

    def _defaults(self):
        d = ElevationStyle()
        self.stretch.setCurrentIndex(self.stretch.findData(d.stretch))
        self.scale.setCurrentText(d.scale)
        self.relief.setValue(int(d.relief * 100))
        self.detrend.setChecked(d.detrend)

    def _apply(self, *_):
        manual = self.stretch.currentData() == "manual"
        self.rng_w.setEnabled(manual)
        st = ElevationStyle(stretch=self.stretch.currentData(), scale=self.scale.currentText(),
                            relief=self.relief.value() / 100.0, detrend=self.detrend.isChecked(),
                            lo=self.to_dsm(self.lo.value()) if manual or elevation_bus().style.lo is not None else None,
                            hi=self.to_dsm(self.hi.value()) if manual or elevation_bus().style.hi is not None else None)
        elevation_bus().set(st)


class MapPanel(QtWidgets.QWidget):
    """MapCanvas + a toolbar for layer switching, used by several pages."""
    layerChanged = QtCore.Signal(str)

    def __init__(self, state, parent=None, tools=True):
        super().__init__(parent)
        self.state = state
        self.canvas = MapCanvas(self)
        self.toolbar = WrapBar()
        self.toolbar.setIconSize(QtCore.QSize(16, 16))
        self.layer_combo = QtWidgets.QComboBox()
        self.layer_combo.addItems(["Orthomosaic", "Elevation", "Hillshade"])
        self.layer_combo.currentTextChanged.connect(self._layer)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.toolbar)
        lay.addWidget(self.canvas, 1)
        self._loaded_for = None
        self.legend = ElevationLegend(self.canvas)
        self.legend.hide()
        self.legend.on_click = self.edit_elevation_colours
        self.canvas.installEventFilter(self)
        self.canvas.rotated.connect(self._rotated)
        self.act_colours = QtGui.QAction("Colours…", self)
        self.act_colours.setToolTip("Elevation colours: contrast stretch, colour scale, relief shading")
        self.act_colours.triggered.connect(self.edit_elevation_colours)
        self.act_colours.setVisible(False)
        self._style_dlg = None
        elevation_bus().changed.connect(self._restyle)

    def eventFilter(self, obj, ev):
        if obj is self.canvas and ev.type() == QtCore.QEvent.Resize:
            self._place_legend()
        return False

    def _place_legend(self):
        self.legend.move(10, max(0, self.canvas.height() - self.legend.height() - 10))

    def _units(self):
        p = self.state.project
        dsm = p.dsm()
        um = dsm.unit_m if dsm else 1.0
        u = p.unit_system
        return u, (lambda v: u.length_from_m(v * um)), (lambda v: u.length_to_m(v) / um)

    def _restyle(self):
        try:
            ramp = self.canvas.restyle_elevation(elevation_bus().style)
        except RuntimeError:          # widget already deleted
            return
        self._update_legend(ramp)

    def _update_legend(self, ramp=None):
        ramp = ramp or getattr(self.canvas, "elev_ramp", None)
        show = (ramp is not None and "elevation" in self.canvas.layers
                and self.canvas.layers["elevation"].isVisible())
        self.legend.setVisible(show)
        if show:
            u, from_dsm, _ = self._units()
            st = elevation_bus().style
            title = f"Elevation ({u.length})" if not st.detrend else f"Relative elev. ({u.length})"
            self.legend.set_ramp(ramp, st, lambda v: f"{from_dsm(v):,.1f}", title)
            self._place_legend()
            self.legend.raise_()

    def edit_elevation_colours(self):
        if self._style_dlg is None:
            u, from_dsm, to_dsm = self._units()
            self._style_dlg = ElevationStyleDialog(u.length, to_dsm, from_dsm, self)
        ramp = getattr(self.canvas, "elev_ramp", None)
        if ramp is not None:
            self._style_dlg.seed_range(float(ramp.xp[0]), float(ramp.xp[-1]))
        self._style_dlg.show()
        self._style_dlg.raise_()

    def add_layer_selector(self):
        self.toolbar.addSeparator()
        self.toolbar.addWidget(QtWidgets.QLabel(" Background: "))
        self.toolbar.addWidget(self.layer_combo)
        self.toolbar.addAction(self.act_colours)
        fit = QtGui.QAction("Fit", self)
        fit.setToolTip("Zoom to the whole site")
        fit.triggered.connect(lambda: self.canvas.fit())
        self.toolbar.addAction(fit)
        self.add_rotation_tools()

    ROTATE_STEP = 15.0

    def add_rotation_tools(self):
        """↺ [angle] ↻ and North up: turn the map in 2D (saved with the project)."""
        self.toolbar.addSeparator()
        self.toolbar.addWidget(QtWidgets.QLabel(" Turn: "))
        left = QtGui.QAction("↺", self)
        left.setToolTip(f"Turn the map {self.ROTATE_STEP:.0f}° anticlockwise  ( [ )")
        left.triggered.connect(lambda: self.canvas.rotate_by(-self.ROTATE_STEP))
        self.toolbar.addAction(left)
        from .common import ValueCombo
        self.angle_box = ValueCombo(range(0, 360, 15), "{:g}°", 0, exact=True)
        self.angle_box.setToolTip("How far the map is turned clockwise from north up")
        self.angle_box.valueChanged.connect(lambda v: self.canvas.set_rotation(v % 360))
        self.toolbar.addWidget(self.angle_box)
        right = QtGui.QAction("↻", self)
        right.setToolTip(f"Turn the map {self.ROTATE_STEP:.0f}° clockwise  ( ] )")
        right.triggered.connect(lambda: self.canvas.rotate_by(self.ROTATE_STEP))
        self.toolbar.addAction(right)
        north = QtGui.QAction("North up", self)
        north.setToolTip("Put north back at the top of the map")
        north.triggered.connect(lambda: self.canvas.set_rotation(0.0))
        self.toolbar.addAction(north)
        self.rot_actions = (left, right, north)

    def _rotated(self, deg: float):
        box = getattr(self, "angle_box", None)
        if box is not None and box.value() != int(round(deg)) % 360:
            box.blockSignals(True)
            box.setValue(int(round(deg)) % 360)
            box.blockSignals(False)
        p = self.state.project
        if p is not None and abs(getattr(p, "map_rotation", 0.0) - deg) > 1e-9:
            p.map_rotation = deg
            if hasattr(self.state, "mark_dirty"):
                self.state.mark_dirty()

    def load_backdrops(self, force=False):
        p = self.state.project
        key = (p.dsm_path, p.ortho_path)
        if key == self._loaded_for and not force:
            if abs(self.canvas.rotation - p.map_rotation) > 1e-9:
                self.canvas.set_rotation(p.map_rotation)          # (turned on another page)
            return
        self._loaded_for = key
        self.canvas.clear_layers()
        dsm = p.dsm()
        if dsm is not None:
            self.canvas.unit_m = dsm.unit_m
            self.canvas.set_dsm_layers(dsm.overview(2048))
        ortho = p.ortho()
        if ortho is not None:
            img, b = ortho.overview(3000)
            self.canvas.set_rgba_layer("ortho", img, b, z=-80)
        self._layer(self.layer_combo.currentText())
        self.canvas.set_rotation(p.map_rotation)
        self.canvas.fit()

    def _layer(self, text):
        name = {"Orthomosaic": "ortho", "Elevation": "elevation", "Hillshade": "hillshade"}[text]
        if name == "ortho" and "ortho" not in self.canvas.layers:
            name = "hillshade"
        for k in ("ortho", "elevation", "hillshade"):
            self.canvas.show_layer(k, k == name)
        self.act_colours.setVisible(name == "elevation")
        self._update_legend()
        self.layerChanged.emit(name)
