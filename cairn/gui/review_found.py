"""'Review the piles found': after a whole-site search, every pile found is shown over the photo,
one at a time, and the user approves it (Add), leaves it out this time (Skip), or says it is not
a pile (Not a pile: later searches leave that spot out too). Nothing is added until they confirm."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .common import T, muted

ADD, SKIP, IGNORE = "add", "skip", "ignore"
STATE_TEXT = {ADD: "✓  Add", SKIP: "Skip", IGNORE: "✕  Not a pile"}
STATE_COLOR = {ADD: "#34D399", SKIP: "#9CA3AF", IGNORE: "#F87171"}


class _PileView(QtWidgets.QWidget):
    """The photo around one pile: its outline bold (in its state's colour), the others found nearby thin."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.img, self.extent, self.poly, self.others, self.state = None, None, None, [], ADD
        self.setMinimumSize(460, 420)

    def show_pile(self, rgb, extent, poly, others, state):
        h, w = rgb.shape[:2]
        self.img = QtGui.QImage(rgb.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()
        self.extent, self.poly, self.others, self.state = extent, poly, others, state
        self.update()

    def set_state(self, state):
        self.state = state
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
        p.setBrush(QtCore.Qt.NoBrush)
        for poly in self.others:
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 140), 1.4, QtCore.Qt.DashLine))
            p.drawPath(self._path(poly))
        path = self._path(self.poly)
        col = QtGui.QColor(STATE_COLOR[self.state])
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 5.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap,
                            QtCore.Qt.RoundJoin))
        p.drawPath(path)
        fill = QtGui.QColor(col)
        fill.setAlphaF(0.16 if self.state == ADD else 0.08)
        p.setBrush(fill)
        p.setPen(QtGui.QPen(col, 3.2, QtCore.Qt.SolidLine if self.state == ADD else QtCore.Qt.DashLine,
                            QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPath(path)
        p.end()


class FoundPilesDialog(QtWidgets.QDialog):
    """items: [{"polygon", "rgb", "extent", "lines": [str], "others": [polygon]}].
    After exec(): .states, one of ADD / SKIP / IGNORE per item."""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.items = items
        self.states = [ADD] * len(items)
        self.setWindowTitle("Review the piles found")
        self.resize(1120, 700)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setSpacing(14)
        self.view = _PileView()
        lay.addWidget(self.view, 1)

        right = QtWidgets.QVBoxLayout()
        right.setSpacing(8)
        h = QtWidgets.QLabel(f"{len(items)} pile{'s' * (len(items) != 1)} found")
        h.setObjectName("emptytitle")
        right.addWidget(h)
        right.addWidget(muted("Go through each one and choose: <b>Add</b> it, <b>Skip</b> it this time, or mark "
                              "it <b>Not a pile</b> (a truck, building, brush…) so searches leave that spot out. "
                              "Nothing is added until you press the button at the bottom."))
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName("foundlist")
        self.list.setStyleSheet("QListWidget#foundlist::item { min-height: 30px; padding: 0 6px; }")
        for i, it in enumerate(items):
            row = QtWidgets.QListWidgetItem()
            self.list.addItem(row)
            self._label(i)
        self.list.currentRowChanged.connect(self._show)
        right.addWidget(self.list, 1)

        self.info = muted("")
        self.info.setWordWrap(True)
        right.addWidget(self.info)
        act = QtWidgets.QHBoxLayout()
        self.btns = {}
        for state, key, tip in ((ADD, "A", "Add this pile (A)"), (SKIP, "S", "Leave it out this time (S)"),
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
        for text, state in (("Add all", ADD), ("Skip all", SKIP)):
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
        self.view.show_pile(it["rgb"], it["extent"], it["polygon"], it.get("others", []), self.states[i])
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
        self.view.set_state(state)
        for s, b in self.btns.items():
            b.setChecked(s == state)
        if i + 1 < len(self.items):            # on to the next one
            self.list.setCurrentRow(i + 1)

    def set_all(self, state):
        self.states = [state] * len(self.items)
        for i in range(len(self.items)):
            self._label(i)
        self._count()
        self._show(self.list.currentRow())

    def _count(self):
        n = self.states.count(ADD)
        self.ok.setText(f"Add {n} pile{'s' * (n != 1)}" if n else "Add none")
