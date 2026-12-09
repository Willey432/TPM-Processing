"""'Which outline is right?': when finding a pile leaves a real doubt (two humps that may be one
pile or two, a pile that may carry on past higher ground…), every reasonable outline is drawn
over the photo and the user picks one."""
from __future__ import annotations

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .common import T, muted

# line colours over aerial photos: bright, far apart, each with a dark halo; every line also
# carries its number, so the colour is never the only way to tell them apart
LINE_COLORS = ["#22D3EE", "#FACC15", "#F472B6", "#A3E635", "#FB923C"]


def option_background(dsm, ortho_path, polys, max_px: int = 900):
    """(rgb uint8 array, (x0, y0, x1, y1)) around the outlines: the orthomosaic, or a shaded
    relief of the surface when there is none. Runs in a worker thread."""
    import rasterio
    from rasterio.windows import from_bounds
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    u = unary_union([Polygon(p).buffer(0) for p in polys])
    x0, y0, x1, y1 = u.bounds
    m = 0.25 * max(x1 - x0, y1 - y0) + 2.0 / max(dsm.unit_m, 1e-9)
    x0, y0, x1, y1 = x0 - m, y0 - m, x1 + m, y1 + m
    w = x1 - x0
    h = y1 - y0
    k = max_px / max(w, h)
    shape = (max(2, int(h * k)), max(2, int(w * k)))
    if ortho_path:
        try:
            with rasterio.open(ortho_path) as ds:
                win = from_bounds(x0, y0, x1, y1, ds.transform)
                bands = [1, 2, 3] if ds.count >= 3 else [1, 1, 1]
                a = ds.read(bands, window=win, out_shape=(3,) + shape, boundless=True, fill_value=0)
                rgb = np.moveaxis(a, 0, -1)
                if rgb.dtype != np.uint8:
                    hi = float(np.percentile(rgb, 99.5)) or 1.0
                    rgb = np.clip(rgb / hi * 255, 0, 255).astype(np.uint8)
                if rgb.any():
                    return np.ascontiguousarray(rgb), (x0, y0, x1, y1)
        except Exception:  # noqa: BLE001
            pass
    with rasterio.open(dsm.path) as ds:
        win = from_bounds(x0, y0, x1, y1, ds.transform)
        z = ds.read(1, window=win, out_shape=shape, boundless=True, masked=True).astype(float)
    z = z.filled(np.nan) if np.ma.isMaskedArray(z) else z
    ok = np.isfinite(z)
    if not ok.any():
        return np.full(shape + (3,), 60, np.uint8), (x0, y0, x1, y1)
    z = np.where(ok, z, np.nanmedian(z))
    gy, gx = np.gradient(z, h / shape[0], w / shape[1])
    az, alt = np.radians(315), np.radians(40)
    slope = np.arctan(np.hypot(gx, gy) * 2.0)
    aspect = np.arctan2(-gx, gy)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    zn = (z - np.percentile(z, 2)) / max(np.percentile(z, 98) - np.percentile(z, 2), 1e-9)
    base = np.stack([150 + 70 * zn, 140 + 50 * zn, 120 + 30 * zn], -1)
    rgb = np.clip(base * (0.45 + 0.6 * np.clip(shade, 0, 1))[..., None], 0, 255)
    rgb[~ok] = 45
    return rgb.astype(np.uint8), (x0, y0, x1, y1)


class _Canvas(QtWidgets.QWidget):
    picked = QtCore.Signal(int)

    def __init__(self, rgb, extent, polys, parent=None):
        super().__init__(parent)
        h, w = rgb.shape[:2]
        self.img = QtGui.QImage(rgb.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()
        self.extent, self.polys = extent, polys
        self.current = 0
        self.hover = -1
        self.setMinimumSize(420, 380)
        self.setMouseTracking(True)

    def _frame(self):
        iw, ih = self.img.width(), self.img.height()
        s = min(self.width() / iw, self.height() / ih)
        ox, oy = (self.width() - iw * s) / 2, (self.height() - ih * s) / 2
        return s, ox, oy

    def _to_px(self, x, y):
        x0, y0, x1, y1 = self.extent
        s, ox, oy = self._frame()
        return (QtCore.QPointF(ox + (x - x0) / (x1 - x0) * self.img.width() * s,
                               oy + (y1 - y) / (y1 - y0) * self.img.height() * s))

    def _path(self, poly):
        path = QtGui.QPainterPath()
        pts = [self._to_px(x, y) for x, y in poly]
        path.moveTo(pts[0])
        for p in pts[1:]:
            path.lineTo(p)
        path.closeSubpath()
        return path

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        s, ox, oy = self._frame()
        target = QtCore.QRectF(ox, oy, self.img.width() * s, self.img.height() * s)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(target, 12, 12)
        p.setClipPath(clip)
        p.drawImage(target, self.img)
        order = [i for i in range(len(self.polys)) if i != self.current] + [self.current]
        for i in order:
            path = self._path(self.polys[i])
            on = i == self.current
            col = QtGui.QColor(LINE_COLORS[i % len(LINE_COLORS)])
            if not on and i != self.hover:
                col.setAlphaF(0.75)
            width = 3.4 if on else (2.6 if i == self.hover else 1.8)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 150), width + 2.4, QtCore.Qt.SolidLine,
                                QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawPath(path)
            pen = QtGui.QPen(col, width, QtCore.Qt.SolidLine if on else QtCore.Qt.DashLine,
                             QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            p.setPen(pen)
            if on:
                fill = QtGui.QColor(col)
                fill.setAlphaF(0.14)
                p.setBrush(fill)
            else:
                p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
        # number badges, each at its outline's top-most point (nudged apart)
        p.setClipping(False)
        used = []
        f = p.font()
        f.setBold(True)
        f.setPointSizeF(f.pointSizeF() + 0.5)
        p.setFont(f)
        for i, poly in enumerate(self.polys):
            pts = [self._to_px(x, y) for x, y in poly]
            top = min(pts, key=lambda q: q.y())
            c = QtCore.QPointF(top.x(), top.y() - 2)
            for _ in range(8):
                if all((c - q).manhattanLength() > 26 for q in used):
                    break
                c += QtCore.QPointF(22, 0)
            used.append(c)
            r = QtCore.QRectF(c.x() - 11, c.y() - 11, 22, 22)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 170), 1.5))
            p.setBrush(QtGui.QColor(LINE_COLORS[i % len(LINE_COLORS)]))
            p.drawEllipse(r)
            p.setPen(QtGui.QColor("#111111"))
            p.drawText(r, QtCore.Qt.AlignCenter, str(i + 1))
        p.end()

    def _hit(self, pos):
        from shapely.geometry import Point, Polygon
        s, ox, oy = self._frame()
        x0, y0, x1, y1 = self.extent
        x = x0 + (pos.x() - ox) / (self.img.width() * s) * (x1 - x0)
        y = y1 - (pos.y() - oy) / (self.img.height() * s) * (y1 - y0)
        pt = Point(x, y)
        best, d = -1, None
        for i, poly in enumerate(self.polys):          # the outline whose line is nearest the click
            dd = Polygon(poly).exterior.distance(pt)
            if d is None or dd < d:
                best, d = i, dd
        return best

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self.hover:
            self.hover = h
            self.update()

    def leaveEvent(self, _e):
        self.hover = -1
        self.update()

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            i = self._hit(e.position())
            if i >= 0:
                self.picked.emit(i)


class _Option(QtWidgets.QFrame):
    clicked = QtCore.Signal(int)

    def __init__(self, i, title, lines, parent=None):
        super().__init__(parent)
        self.i = i
        self.setObjectName("optcard")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 12, 8)
        lay.setSpacing(10)
        self.badge = QtWidgets.QLabel(str(i + 1))
        self.badge.setFixedSize(24, 24)
        self.badge.setAlignment(QtCore.Qt.AlignCenter)
        self.badge.setStyleSheet(f"background:{LINE_COLORS[i % len(LINE_COLORS)]}; color:#111111; "
                                 "border-radius:12px; font-weight:700;")
        lay.addWidget(self.badge, 0, QtCore.Qt.AlignTop)
        col = QtWidgets.QVBoxLayout()
        col.setSpacing(1)
        t = QtWidgets.QLabel(title)
        t.setStyleSheet("font-weight:600")
        col.addWidget(t)
        for ln in lines:
            m = muted(ln)
            col.addWidget(m)
        lay.addLayout(col, 1)
        self.set_selected(False)

    def set_selected(self, on):
        if on:
            self.setStyleSheet(f"QFrame#optcard {{ background:{T['selection']}; border:2px solid {T['accent']}; "
                               "border-radius:12px; } QFrame#optcard QLabel { background:transparent; }")
        else:
            self.setStyleSheet(f"QFrame#optcard {{ background:{T['surface2']}; border:1px solid {T['border']}; "
                               f"border-radius:12px; margin:1px; }} QFrame#optcard:hover {{ border-color:"
                               f"{T['border2']}; }} QFrame#optcard QLabel {{ background:transparent; }}")

    def mouseReleaseEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.i)
        super().mouseReleaseEvent(e)


class OutlineChoiceDialog(QtWidgets.QDialog):
    """Pick the outline that is right, or say it is not a pile (.ignored).
    option_lines: per option, the lines under its title."""

    def __init__(self, choices, option_lines, rgb, extent, heading="", skip_text="", parent=None):
        super().__init__(parent)
        one = len(choices) == 1
        self.setWindowTitle("Is this the pile?" if one else "Which outline is right?")
        self.resize(1080, 680)
        self.choice = 0
        self.ignored = False
        lay = QtWidgets.QHBoxLayout(self)
        lay.setSpacing(14)
        self.canvas = _Canvas(rgb, extent, [c.polygon for c in choices])
        self.canvas.picked.connect(self.pick)
        lay.addWidget(self.canvas, 1)
        right = QtWidgets.QVBoxLayout()
        right.setSpacing(8)
        h = QtWidgets.QLabel(heading or ("Is this the pile?" if one else "Which outline is right?"))
        h.setObjectName("emptytitle")
        h.setWordWrap(True)
        right.addWidget(h)
        if one:
            right.addWidget(muted("The outline found is drawn on the map. Use it if it follows the pile's toe; you "
                                  "can still edit it afterwards. If it is not a stockpile (a truck, a building, "
                                  "brush…), press Not a pile and it will not be offered again."))
        else:
            right.addWidget(muted("The ground here can be read more than one way. Each possible outline is drawn on "
                                  "the map with its number: click the one that follows the pile's toe (on the map "
                                  "or here, or press its number). You can still edit it afterwards. If it is not a "
                                  "stockpile at all, press Not a pile."))
        self.cards = []
        for i, c in enumerate(choices):
            card = _Option(i, "Outline found" if one else c.title, option_lines[i])
            card.clicked.connect(self.pick)
            right.addWidget(card)
            self.cards.append(card)
            QtGui.QShortcut(QtGui.QKeySequence(str(i + 1)), self, activated=lambda i=i: self.pick(i))
        right.addStretch(1)
        nb = QtWidgets.QHBoxLayout()
        self.not_pile = QtWidgets.QPushButton("✕  Not a pile")
        self.not_pile.setToolTip("Leave it out, and leave this spot out of later searches too (N)")
        self.not_pile.clicked.connect(self._not_a_pile)
        QtGui.QShortcut(QtGui.QKeySequence("N"), self, activated=self._not_a_pile)
        nb.addWidget(self.not_pile)
        nb.addStretch(1)
        right.addLayout(nb)
        bb = QtWidgets.QHBoxLayout()
        if skip_text:
            skip = QtWidgets.QPushButton(skip_text)
            skip.clicked.connect(self._skip)
            bb.addWidget(skip)
        else:
            cancel = QtWidgets.QPushButton("Cancel")
            cancel.clicked.connect(self.reject)
            bb.addWidget(cancel)
        bb.addStretch(1)
        ok = QtWidgets.QPushButton("Use this outline")
        ok.setObjectName("primary")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        bb.addWidget(ok)
        right.addLayout(bb)
        w = QtWidgets.QWidget()
        w.setLayout(right)
        w.setFixedWidth(360)
        lay.addWidget(w)
        self.pick(0)

    def pick(self, i):
        self.choice = i
        self.canvas.current = i
        self.canvas.update()
        for c in self.cards:
            c.set_selected(c.i == i)

    def _not_a_pile(self):
        self.ignored = True
        self.accept()

    def _skip(self):
        self.choice = 0                     # keep the suggested outline
        self.accept()
