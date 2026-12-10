"""'Review the piles found': after a search, every pile found is shown over the photo. Nothing is
added unless the user picks it: click a pile's outline (or press A) to add it, click again to leave it
out; Not a pile (N) also keeps later searches away from that spot. The pile shown can have its toe edited
before it is added: drag its points, click the ground just outside it to take the toe out to there,
right-click a point to remove it."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .common import T, muted

ADD, SKIP, IGNORE = "add", "skip", "ignore"
STATE_TEXT = {ADD: "✓  Add", SKIP: "Not added", IGNORE: "✕  Not a pile"}
BUTTON_TEXT = {ADD: "✓ Add", SKIP: "Skip", IGNORE: "✕ Not a pile"}
STATE_COLOR = {ADD: "#34D399", SKIP: "#9CA3AF", IGNORE: "#F87171"}


HANDLE_PX = 9          # a press this close to a toe point grabs it


class _PileView(QtWidgets.QWidget):
    """The photo around one pile: every pile found there outlined in its state's colour (the current one
    bold, with its toe points to drag). Clicking inside an outline emits its index; editing the current
    pile's toe emits ``edited(index, points)``."""
    clicked = QtCore.Signal(int)
    edited = QtCore.Signal(int, list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.img, self.extent, self.cur, self.polys, self.states = None, None, -1, {}, []
        self.handles: list = []          # the current pile's toe points (world x, y) to drag
        self._drag = None
        self._hover = None
        self.setMinimumSize(460, 420)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def show_pile(self, rgb, extent, cur, polys, states, handles=None):
        h, w = rgb.shape[:2]
        self.img = QtGui.QImage(rgb.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()
        self.extent, self.cur, self.polys, self.states = extent, cur, polys, states
        self.handles = [tuple(map(float, q)) for q in (handles or [])]
        self._drag = self._hover = None
        self.update()

    def _editable(self) -> bool:
        return self.cur in self.polys and len(self.handles) >= 3 and self.states[self.cur] != IGNORE

    def _to_view(self, x, y) -> QtCore.QPointF:
        x0, y0, x1, y1 = self.extent
        s, ox, oy = self._frame()
        return QtCore.QPointF(ox + (x - x0) / (x1 - x0) * self.img.width() * s,
                              oy + (y1 - y) / (y1 - y0) * self.img.height() * s)

    def _to_world(self, pt) -> tuple[float, float]:
        x0, y0, x1, y1 = self.extent
        s, ox, oy = self._frame()
        return (x0 + (pt.x() - ox) / (self.img.width() * s) * (x1 - x0),
                y1 - (pt.y() - oy) / (self.img.height() * s) * (y1 - y0))

    def _inside_image(self, pt) -> bool:
        s, ox, oy = self._frame()
        return ox <= pt.x() <= ox + self.img.width() * s and oy <= pt.y() <= oy + self.img.height() * s

    def _handle_at(self, pt):
        if not self._editable():
            return None
        best, bd = None, HANDLE_PX
        for k, (x, y) in enumerate(self.handles):
            q = self._to_view(x, y)
            d = ((q.x() - pt.x()) ** 2 + (q.y() - pt.y()) ** 2) ** 0.5
            if d <= bd:
                best, bd = k, d
        return best

    def _emit_edit(self):
        self.polys[self.cur] = list(self.handles)
        self.edited.emit(self.cur, list(self.handles))
        self.update()

    def _frame(self):
        iw, ih = self.img.width(), self.img.height()
        s = min(self.width() / iw, self.height() / ih)
        return s, (self.width() - iw * s) / 2, (self.height() - ih * s) / 2

    def _path(self, poly):
        x0, y0, x1, y1 = self.extent
        s, ox, oy = self._frame()
        pts = [QtCore.QPointF(ox + (x - x0) / (x1 - x0) * self.img.width() * s,
                              oy + (y1 - y) / (y1 - y0) * self.img.height() * s) for x, y in poly]
        path = QtGui.QPainterPath(pts[0])
        for q in pts[1:]:
            path.lineTo(q)
        path.closeSubpath()
        return path

    def mousePressEvent(self, e):
        if self.img is None:
            return
        pt = e.position()
        h = self._handle_at(pt)
        if h is not None:
            if e.button() == QtCore.Qt.RightButton:          # take a toe point out
                if len(self.handles) > 3:
                    del self.handles[h]
                    self._hover = None
                    self._emit_edit()
            elif e.button() == QtCore.Qt.LeftButton:
                self._drag = h
                self.update()
            return
        if e.button() != QtCore.Qt.LeftButton:
            return
        order = [self.cur] + [i for i in self.polys if i != self.cur]
        hits = [i for i in order if i in self.polys and self._path(self.polys[i]).contains(pt)]
        if hits:                                    # the smallest outline under the click
            hits.sort(key=lambda i: (i != self.cur and False, self._path(self.polys[i]).boundingRect().width()
                                     * self._path(self.polys[i]).boundingRect().height()))
            self.clicked.emit(hits[0])
            return
        if self._editable() and self._inside_image(pt):   # the ground just outside: take the toe out to it
            from ..core.volumes import extend_outline, extend_reach
            pts = extend_outline(self.handles, self._to_world(pt), extend_reach(self.handles))
            if pts is not None:
                self.handles = pts
                self._emit_edit()

    def mouseMoveEvent(self, e):
        if self.img is None:
            return
        pt = e.position()
        if self._drag is not None:
            if self._inside_image(pt):
                self.handles[self._drag] = self._to_world(pt)
                self.polys[self.cur] = list(self.handles)
                self.update()
            return
        h = self._handle_at(pt)
        if h != self._hover:
            self._hover = h
            self.setCursor(QtCore.Qt.SizeAllCursor if h is not None else QtCore.Qt.PointingHandCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self._emit_edit()

    def paintEvent(self, _e):
        if self.img is None:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        s, ox, oy = self._frame()
        target = QtCore.QRectF(ox, oy, self.img.width() * s, self.img.height() * s)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(target, 12, 12)
        p.setClipPath(clip)
        p.drawImage(target, self.img)
        for i in sorted(self.polys, key=lambda i: i == self.cur):     # the current pile on top
            path = self._path(self.polys[i])
            st = self.states[i]
            col = QtGui.QColor(STATE_COLOR[st])
            bold = i == self.cur
            p.setBrush(QtCore.Qt.NoBrush)
            if bold:
                p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 5.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap,
                                    QtCore.Qt.RoundJoin))
                p.drawPath(path)
            fill = QtGui.QColor(col)
            fill.setAlphaF((0.22 if st == ADD else 0.06) if bold else (0.16 if st == ADD else 0.0))
            p.setBrush(fill)
            p.setPen(QtGui.QPen(col if (bold or st == ADD) else QtGui.QColor(255, 255, 255, 150),
                                3.2 if bold else 1.6,
                                QtCore.Qt.SolidLine if st == ADD else QtCore.Qt.DashLine,
                                QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawPath(path)
        if self._editable():                       # the current pile's toe points, to drag
            for k, (x, y) in enumerate(self.handles):
                q = self._to_view(x, y)
                hot = k in (self._hover, self._drag)
                p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 190), 1.6))
                p.setBrush(QtGui.QColor("#38BDF8") if hot else QtGui.QColor(255, 255, 255))
                p.drawEllipse(q, 6.5 if hot else 4.8, 6.5 if hot else 4.8)
        p.end()


class FoundPilesDialog(QtWidgets.QDialog):
    """items: [{"polygon", "rgb", "extent", "lines": [str], "others": [polygon]}].
    measure: optional callable(polygon) -> [str], the lines for an outline edited here.
    After exec(): .states, one of ADD / SKIP / IGNORE per item, and .polygons, each pile's outline
    (as edited here); .edited holds the indexes of the ones that were edited."""

    def __init__(self, items, parent=None, measure=None):
        super().__init__(parent)
        from ..core.volumes import edit_points
        self.items = items
        self.measure = measure
        self.states = [SKIP] * len(items)          # nothing is added unless picked
        self.polygons = [list(it["polygon"]) for it in items]
        self._original = [list(it["polygon"]) for it in items]
        self._original_lines = [list(it["lines"]) for it in items]
        self.handles = [edit_points(it["polygon"]) for it in items]
        self.edited: set = set()
        self.setWindowTitle("Review the piles found")
        self.resize(1120, 700)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setSpacing(14)
        self.view = _PileView()
        self.view.clicked.connect(self.toggle)
        self.view.edited.connect(self._edited)
        lay.addWidget(self.view, 1)

        right = QtWidgets.QVBoxLayout()
        right.setSpacing(8)
        h = QtWidgets.QLabel(f"{len(items)} pile{'s' * (len(items) != 1)} found")
        h.setObjectName("emptytitle")
        right.addWidget(h)
        right.addWidget(muted("<b>Click a pile</b> on the picture to add it (click again to leave it out). Piles "
                              "you don't pick are not added. <b>Not a pile</b> (a truck, building, brush…) also "
                              "keeps later searches away from that spot."))
        right.addWidget(muted("<b>Fix its toe first:</b> drag the white points · click the ground just outside "
                              "the pile to take the toe out to there · right-click a point to remove it. An edited "
                              "pile is added."))
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName("foundlist")
        self.list.setStyleSheet("QListWidget#foundlist::item { min-height: 30px; padding: 0 6px; }")
        for i, it in enumerate(items):
            row = QtWidgets.QListWidgetItem()
            self.list.addItem(row)
            self._label(i)
        self.list.currentRowChanged.connect(self._show)
        self.list.itemDoubleClicked.connect(lambda it: self.toggle(self.list.row(it)))
        right.addWidget(self.list, 1)

        self.info = muted("")
        self.info.setWordWrap(True)
        right.addWidget(self.info)
        act = QtWidgets.QHBoxLayout()
        self.btns = {}
        for state, key, tip in ((ADD, "A", "Add this pile (A)"), (SKIP, "S", "Don't add it (S)"),
                                (IGNORE, "N", "Not a stockpile: leave this spot out of later searches too (N)")):
            b = QtWidgets.QPushButton(f"{BUTTON_TEXT[state]} ({key})")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, s=state: self.decide(s))
            QtGui.QShortcut(QtGui.QKeySequence(key), self, activated=lambda s=state: self.decide(s))
            act.addWidget(b)
            self.btns[state] = b
        right.addLayout(act)
        allrow = QtWidgets.QHBoxLayout()
        for text, state in (("Add all", ADD), ("Clear all", SKIP)):
            b = QtWidgets.QPushButton(text)
            b.setFlat(True)
            b.clicked.connect(lambda _=False, s=state: self.set_all(s))
            allrow.addWidget(b)
        allrow.addStretch(1)
        self.btn_reset = QtWidgets.QPushButton("Undo toe changes")
        self.btn_reset.setFlat(True)
        self.btn_reset.setToolTip("Put this pile's toe back the way it was found")
        self.btn_reset.clicked.connect(self.reset_outline)
        allrow.addWidget(self.btn_reset)
        right.addLayout(allrow)

        bb = QtWidgets.QHBoxLayout()
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bb.addWidget(cancel)
        bb.addStretch(1)
        self.ok = QtWidgets.QPushButton()
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        bb.addWidget(self.ok)
        right.addLayout(bb)
        w = QtWidgets.QWidget()
        w.setLayout(right)
        w.setFixedWidth(380)
        lay.addWidget(w)
        self._count()
        if items:
            self.list.setCurrentRow(0)

    def _label(self, i):
        st = self.states[i]
        row = self.list.item(i)
        row.setText(f"Pile {i + 1}   ·   {self.items[i]['lines'][0] if self.items[i]['lines'] else ''}"
                    f"      {STATE_TEXT[st]}")
        if st == ADD:
            row.setData(QtCore.Qt.ForegroundRole, None)          # the list's own text colour
        else:
            row.setForeground(QtGui.QColor(T["ink2"]))

    def _show(self, i):
        if i < 0:
            return
        it = self.items[i]
        x0, y0, x1, y1 = it["extent"]
        near = {k: o["polygon"] for k, o in enumerate(self.items)
                if k == i or any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in o["polygon"])}
        near = {k: (self.polygons[k] if k in self.edited else v) for k, v in near.items()}
        self.view.show_pile(it["rgb"], it["extent"], i, near, self.states, self.handles[i])
        self.btn_reset.setEnabled(i in self.edited)
        self.info.setText(f"<b>Pile {i + 1} of {len(self.items)}</b><br>" + "<br>".join(it["lines"]))
        for s, b in self.btns.items():
            b.setChecked(s == self.states[i])

    def _edited(self, i, pts):
        """The toe of pile ``i`` was edited on the picture: keep it, add the pile, measure it again."""
        self.polygons[i] = [tuple(map(float, q)) for q in pts]
        self.handles[i] = list(self.polygons[i])
        self.items[i]["polygon"] = self.polygons[i]
        self.edited.add(i)
        if self.measure is not None:
            try:
                self.items[i]["lines"] = list(self.measure(self.polygons[i])) + ["Toe edited here"]
            except Exception:  # noqa: BLE001 - the numbers are a guide; the pile is measured once added
                pass
        if self.states[i] != ADD:
            self.states[i] = ADD
            self._count()
        self._label(i)
        self.info.setText(f"<b>Pile {i + 1} of {len(self.items)}</b><br>" + "<br>".join(self.items[i]["lines"]))
        for s_, b in self.btns.items():
            b.setChecked(s_ == self.states[i])
        self.btn_reset.setEnabled(True)

    def reset_outline(self):
        from ..core.volumes import edit_points
        i = self.list.currentRow()
        if i < 0 or i not in self.edited:
            return
        self.edited.discard(i)
        self.polygons[i] = list(self._original[i])
        self.items[i]["polygon"] = self.polygons[i]
        self.items[i]["lines"] = list(self._original_lines[i])
        self.handles[i] = edit_points(self.polygons[i])
        self._label(i)
        self._show(i)

    def decide(self, state):
        i = self.list.currentRow()
        if i < 0:
            return
        self.states[i] = state
        self._label(i)
        self._count()
        if i + 1 < len(self.items):            # on to the next one
            self.list.setCurrentRow(i + 1)
        else:
            self._show(i)

    def toggle(self, i):
        """A click on a pile: add it, or leave it out if it was added."""
        if not 0 <= i < len(self.items):
            return
        self.states[i] = SKIP if self.states[i] == ADD else ADD
        self._label(i)
        self._count()
        if self.list.currentRow() != i:
            self.list.setCurrentRow(i)
        else:
            self._show(i)

    def set_all(self, state):
        self.states = [state] * len(self.items)
        for i in range(len(self.items)):
            self._label(i)
        self._count()
        self._show(self.list.currentRow())

    def _count(self):
        n = self.states.count(ADD)
        self.ok.setText(f"Add {n} pile{'s' * (n != 1)}" if n else "Add none")
