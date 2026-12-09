"""'Review the piles found': after a search, every pile found is shown over the photo. Nothing is
added unless the user picks it: click a pile's outline (or press A) to add it, click again to leave it
out; Not a pile (N) also keeps later searches away from that spot."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .common import T, muted

ADD, SKIP, IGNORE = "add", "skip", "ignore"
STATE_TEXT = {ADD: "✓  Add", SKIP: "Not added", IGNORE: "✕  Not a pile"}
STATE_COLOR = {ADD: "#34D399", SKIP: "#9CA3AF", IGNORE: "#F87171"}


class _PileView(QtWidgets.QWidget):
    """The photo around one pile: every pile found there outlined in its state's colour (the current one
    bold). Clicking inside an outline emits its index."""
    clicked = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.img, self.extent, self.cur, self.polys, self.states = None, None, -1, {}, []
        self.setMinimumSize(460, 420)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def show_pile(self, rgb, extent, cur, polys, states):
        h, w = rgb.shape[:2]
        self.img = QtGui.QImage(rgb.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()
        self.extent, self.cur, self.polys, self.states = extent, cur, polys, states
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
        if self.img is None or e.button() != QtCore.Qt.LeftButton:
            return
        pt = e.position()
        order = [self.cur] + [i for i in self.polys if i != self.cur]
        hits = [i for i in order if i in self.polys and self._path(self.polys[i]).contains(pt)]
        if hits:                                    # the smallest outline under the click
            hits.sort(key=lambda i: (i != self.cur and False, self._path(self.polys[i]).boundingRect().width()
                                     * self._path(self.polys[i]).boundingRect().height()))
            self.clicked.emit(hits[0])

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
        p.end()


class FoundPilesDialog(QtWidgets.QDialog):
    """items: [{"polygon", "rgb", "extent", "lines": [str], "others": [polygon]}].
    After exec(): .states, one of ADD / SKIP / IGNORE per item."""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.items = items
        self.states = [SKIP] * len(items)          # nothing is added unless picked
        self.setWindowTitle("Review the piles found")
        self.resize(1120, 700)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setSpacing(14)
        self.view = _PileView()
        self.view.clicked.connect(self.toggle)
        lay.addWidget(self.view, 1)

        right = QtWidgets.QVBoxLayout()
        right.setSpacing(8)
        h = QtWidgets.QLabel(f"{len(items)} pile{'s' * (len(items) != 1)} found")
        h.setObjectName("emptytitle")
        right.addWidget(h)
        right.addWidget(muted("<b>Click a pile</b> on the picture to add it (click again to leave it out). Piles "
                              "you don't pick are not added. <b>Not a pile</b> (a truck, building, brush…) also "
                              "keeps later searches away from that spot."))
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
            b = QtWidgets.QPushButton(f"{STATE_TEXT[state]}  ({key})")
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
        self.view.show_pile(it["rgb"], it["extent"], i, near, self.states)
        self.info.setText(f"<b>Pile {i + 1} of {len(self.items)}</b><br>" + "<br>".join(it["lines"]))
        for s, b in self.btns.items():
            b.setChecked(s == self.states[i])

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
