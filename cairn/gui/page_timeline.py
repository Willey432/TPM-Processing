"""Month to month: two surveys of the same site laid over each other in 3D,
with a split you slide across the view (earlier month on the left, later on
the right) and a month strip to step through the site's history."""
from __future__ import annotations

import os

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..core import library as L
from ..core import timeline as TL
from .common import EmptyState, FlowLayout, Segmented, T, Worker, h1, hint, settings, theme_bus

BUDGETS = [("Fast", 600_000), ("Normal", 1_200_000), ("Detailed", 2_500_000)]


def _gl():
    import pyqtgraph.opengl as gl
    return gl


# ====================================================================== 3D view
def _make_view_class():
    gl = _gl()

    class SplitGLView(gl.GLViewWidget):
        """Orbit / pan / zoom like the Stockpiles 3D view, plus dragging the split line."""

        def __init__(self, owner):
            super().__init__()
            self.owner = owner
            self.setMouseTracking(True)
            self.setFocusPolicy(QtCore.Qt.StrongFocus)
            self._drag_split = False

        def _near_split(self, x) -> bool:
            return abs(x - self.owner.split * self.width()) <= 10

        def mousePressEvent(self, ev):
            self.setFocus()
            self.mousePos = ev.position()
            if ev.button() == QtCore.Qt.LeftButton and self._near_split(ev.position().x()):
                self._drag_split = True
                return
            super().mousePressEvent(ev)

        def mouseMoveEvent(self, ev):
            from .toe3d import mouse_bus
            lpos = ev.position()
            if self._drag_split:
                self.owner.set_split(lpos.x() / max(self.width(), 1), from_view=True)
                return
            if not ev.buttons():
                self.setCursor(QtCore.Qt.SplitHCursor if self._near_split(lpos.x()) else QtCore.Qt.ArrowCursor)
                return
            if not hasattr(self, "mousePos"):
                self.mousePos = lpos
            diff = lpos - self.mousePos
            self.mousePos = lpos
            b = ev.buttons()
            left_pans = mouse_bus().left_pans
            turn_btn = QtCore.Qt.RightButton if left_pans else QtCore.Qt.LeftButton
            if b == turn_btn and not (ev.modifiers() & QtCore.Qt.ControlModifier):
                self.orbit(-diff.x(), diff.y())
            else:
                self.pan(diff.x(), diff.y(), 0, relative="view-upright")
            self.owner.camera_moved()

        def mouseReleaseEvent(self, ev):
            self._drag_split = False
            super().mouseReleaseEvent(ev)

        def wheelEvent(self, ev):
            super().wheelEvent(ev)
            self.owner.camera_moved()

        def resizeGL(self, w, h):
            super().resizeGL(w, h)
            self.owner.camera_moved()

    return SplitGLView


class _Overlay(QtWidgets.QWidget):
    """The split line, its handle and the two month labels, drawn over the 3D view."""

    def __init__(self, owner, parent):
        super().__init__(parent)
        self.owner = owner
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)

    def paintEvent(self, _ev):
        o = self.owner
        if not o.has_pair():
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        x = o.split * w
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 230), 2))
        p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
        # handle: a round knob with two arrows
        r = 17
        c = QtCore.QPointF(x, h / 2)
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 60), 1))
        p.setBrush(QtGui.QColor(255, 255, 255))
        p.drawEllipse(c, r, r)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(T["accent"]))
        for sgn in (-1, 1):
            tri = QtGui.QPolygonF([QtCore.QPointF(x + sgn * 4, h / 2 - 6), QtCore.QPointF(x + sgn * 11, h / 2),
                                   QtCore.QPointF(x + sgn * 4, h / 2 + 6)])
            p.drawPolygon(tri)
        # month chips
        f = p.font()
        f.setPointSizeF(10)
        f.setBold(True)
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        for text, right in ((o.left_label, False), (o.right_label, True)):
            tw = fm.horizontalAdvance(text) + 24
            rect = QtCore.QRectF(w - tw - 14 if right else 14, 14, tw, 28)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 150))
            p.drawRoundedRect(rect, 14, 14)
            p.setPen(QtGui.QColor("white"))
            p.drawText(rect, QtCore.Qt.AlignCenter, text)
        p.end()


class SplitView3D(QtWidgets.QWidget):
    """Two point clouds in one 3D scene; each shows only on its side of the split."""
    splitChanged = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = None
        self.items = {}
        self.clouds = [None, None]          # Cloud: earlier, later
        self.pos = [None, None]             # float32 local positions
        self.col = [None, None]             # float32 RGBA
        self.origin = np.zeros(3)
        self.split = 0.5
        self.left_label = self.right_label = ""
        self.colour_mode = "photo"
        self.point_size = 2.0
        self.zx = 1.0
        self._lay = QtWidgets.QStackedLayout(self)
        self.placeholder = QtWidgets.QLabel("")
        self.placeholder.setAlignment(QtCore.Qt.AlignCenter)
        self.placeholder.setObjectName("muted")
        self._lay.addWidget(self.placeholder)
        self.overlay = None
        self._timer = QtCore.QTimer(self, singleShot=True, interval=16, timeout=self._apply_split)
        self._last_cam = None

    def _ensure_view(self) -> bool:
        if self.view is not None:
            return True
        try:
            self.view = _make_view_class()(self)
            self.view.setBackgroundColor(T["plot_bg"])
        except Exception as exc:  # noqa: BLE001 - no OpenGL on this machine
            self.view = None
            self.placeholder.setText(f"3D view unavailable (OpenGL): {exc}")
            return False
        self._lay.addWidget(self.view)
        self.overlay = _Overlay(self, self.view)
        self.overlay.resize(self.view.size())
        self.view.installEventFilter(self)
        return True

    def eventFilter(self, obj, ev):
        if obj is self.view and ev.type() == QtCore.QEvent.Resize and self.overlay is not None:
            self.overlay.resize(self.view.size())
        return False

    def say(self, text):
        self.placeholder.setText(text)
        self._lay.setCurrentWidget(self.placeholder)

    def retheme(self):
        if self.view is not None:
            self.view.setBackgroundColor(T["plot_bg"])

    def has_pair(self) -> bool:
        return self.clouds[0] is not None and self.clouds[1] is not None

    # ----------------------------------------------------------- data
    def set_pair(self, earlier, later, left_label, right_label, keep_camera=False):
        if not self._ensure_view():
            return
        self.clouds = [earlier, later]
        self.left_label, self.right_label = left_label, right_label
        self.origin = TL.common_origin(earlier, later)
        self._make_positions()
        self._make_colours()
        gl = _gl()
        for k in (0, 1):
            it = self.items.get(k)
            if it is None:
                it = gl.GLScatterPlotItem(pxMode=True)
                it.setGLOptions("opaque")
                self.view.addItem(it)
                self.items[k] = it
        self._lay.setCurrentWidget(self.view)
        if not keep_camera or self._last_cam is None:
            self.reset_view()
        self._apply_split()

    def _make_positions(self):
        for k, c in enumerate(self.clouds):
            if c is None:
                self.pos[k] = None
                continue
            p = (c.xyz - self.origin).astype(np.float32)
            p[:, 2] *= self.zx
            self.pos[k] = p

    def _make_colours(self):
        from ..core.elevation import colormap
        from .mapview import elevation_bus
        scale = elevation_bus().style.scale
        zs = [c.xyz[:, 2] for c in self.clouds if c is not None and c.count]
        lo, hi = (np.percentile(np.concatenate(zs), [2, 98]) if zs else (0.0, 1.0))
        for k, c in enumerate(self.clouds):
            if c is None:
                self.col[k] = None
                continue
            if self.colour_mode == "photo" and c.rgb is not None:
                col = np.ones((c.count, 4), np.float32)
                col[:, :3] = c.rgb / 255.0
            else:       # heights on ONE scale for both months, so a change in height is a change in colour
                t = np.clip((c.xyz[:, 2] - lo) / max(hi - lo, 1e-9), 0, 1)
                col = colormap(scale)(t).astype(np.float32)
            self.col[k] = col

    def set_colour_mode(self, mode):
        self.colour_mode = mode
        if self.has_pair():
            self._make_colours()
            self._apply_split()

    def set_point_size(self, v):
        self.point_size = float(v)
        self._apply_split()

    def set_height_exaggeration(self, v):
        self.zx = float(v)
        if self.has_pair():
            self._make_positions()
            self._apply_split()

    # ----------------------------------------------------------- split
    def set_split(self, s, from_view=False):
        s = float(min(1.0, max(0.0, s)))
        if abs(s - self.split) < 1e-4:
            return
        self.split = s
        if self.overlay is not None:
            self.overlay.update()
        self._timer.start()
        if from_view:
            self.splitChanged.emit(s)

    def camera_moved(self):
        self._timer.start()

    def _mvp(self):
        w, h = self.view.width(), self.view.height()
        vp = (0, 0, w, h)
        m = self.view.projectionMatrix(vp, vp) * self.view.viewMatrix()
        return np.array(m.data(), float).reshape(4, 4).T

    def _apply_split(self):
        if self.view is None or not self.has_pair():
            return
        mvp = self._mvp()
        self._last_cam = mvp
        for k in (0, 1):
            pos, col = self.pos[k], self.col[k]
            if pos is None or not len(pos):
                self.items[k].setData(pos=np.zeros((0, 3), np.float32))
                continue
            left = TL.split_side(pos, mvp, self.split)
            m = left if k == 0 else ~left
            self.items[k].setData(pos=pos[m], color=col[m], size=self.point_size)
        if self.overlay is not None:
            self.overlay.raise_()
            self.overlay.update()

    def reset_view(self, top=False):
        if self.view is None or not self.has_pair():
            return
        from PySide6.QtGui import QVector3D
        pts = [p for p in self.pos if p is not None and len(p)]
        allp = np.concatenate(pts)
        lo, hi = allp.min(0), allp.max(0)
        span = float(max(hi[0] - lo[0], hi[1] - lo[1], 1.0))
        cz = float(np.median(allp[:, 2]))
        self.view.opts["center"] = QVector3D(float((lo[0] + hi[0]) / 2), float((lo[1] + hi[1]) / 2), cz)
        self.view.setCameraPosition(distance=span * (1.25 if top else 1.1), elevation=89.9 if top else 40,
                                    azimuth=-90)
        self.camera_moved()


# ====================================================================== month strip
class MonthStrip(QtWidgets.QWidget):
    """The site's surveys as dots on a line; the two being compared are marked.
    Click a month to compare it with the one before; Shift+click picks the earlier month."""
    picked = QtCore.Signal(int, bool)        # index, shift (= set the earlier side)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.moments: list = []
        self.a = self.b = -1
        self.setMinimumHeight(64)
        self.setMouseTracking(True)
        self._hover = -1
        self.setFocusPolicy(QtCore.Qt.StrongFocus)

    def set_moments(self, moments, a, b):
        self.moments, self.a, self.b = moments, a, b
        self.update()

    def _xs(self):
        n = len(self.moments)
        if n == 0:
            return []
        m = 50
        if n == 1:
            return [self.width() / 2]
        return [m + i * (self.width() - 2 * m) / (n - 1) for i in range(n)]

    def _hit(self, x) -> int:
        xs = self._xs()
        if not xs:
            return -1
        i = int(np.argmin([abs(x - v) for v in xs]))
        return i if abs(xs[i] - x) < 26 else -1

    def mouseMoveEvent(self, ev):
        h = self._hit(ev.position().x())
        if h != self._hover:
            self._hover = h
            self.setCursor(QtCore.Qt.PointingHandCursor if h >= 0 else QtCore.Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, _ev):
        self._hover = -1
        self.update()

    def mousePressEvent(self, ev):
        i = self._hit(ev.position().x())
        if i >= 0:
            self.picked.emit(i, bool(ev.modifiers() & QtCore.Qt.ShiftModifier)
                             or ev.button() == QtCore.Qt.RightButton)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        xs = self._xs()
        if not xs:
            p.end()
            return
        y = 20
        ink, ink2, acc = QtGui.QColor(T["ink"]), QtGui.QColor(T["ink2"]), QtGui.QColor(T["accent"])
        p.setPen(QtGui.QPen(QtGui.QColor(T["border2"]), 2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawLine(QtCore.QPointF(xs[0], y), QtCore.QPointF(xs[-1], y))
        if 0 <= self.a < len(xs) and 0 <= self.b < len(xs):
            p.setPen(QtGui.QPen(acc, 4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(xs[self.a], y), QtCore.QPointF(xs[self.b], y))
        f = p.font()
        f.setPointSizeF(8.5)
        small = QtGui.QFont(f)
        bold = QtGui.QFont(f)
        bold.setBold(True)
        # thin out the labels when the months are crowded
        step = 1
        while len(xs) > 1 and (xs[1] - xs[0]) * step < 64:
            step += 1
        for i, (x, m) in enumerate(zip(xs, self.moments)):
            chosen = i in (self.a, self.b)
            r = 7 if chosen else (6 if i == self._hover else 5)
            p.setPen(QtGui.QPen(acc if chosen else ink2, 2))
            p.setBrush(acc if i == self.b else (QtGui.QColor(T["surface"])))
            p.drawEllipse(QtCore.QPointF(x, y), r, r)
            if chosen or i == self._hover or i % step == 0 or i == len(xs) - 1:
                p.setFont(bold if chosen else small)
                p.setPen(ink if chosen else ink2)
                p.drawText(QtCore.QRectF(x - 60, y + 11, 120, 16), QtCore.Qt.AlignCenter, m.short)
                if chosen:
                    p.setFont(small)
                    p.setPen(acc)
                    p.drawText(QtCore.QRectF(x - 60, y + 26, 120, 14), QtCore.Qt.AlignCenter,
                               "earlier" if i == self.a else "later")
        p.end()


# ====================================================================== page
class TimelinePage(QtWidgets.QWidget):
    def __init__(self, state, library=None, open_survey=None):
        super().__init__()
        self.state = state
        self.library = library
        self.open_survey = open_survey
        self.groups: list = []
        self.moments: list = []
        self.a = self.b = -1
        self._cache: dict = {}
        self._worker = None
        self._scan_worker = None
        self._want = None
        self._loaded_once = False

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(8)
        top = FlowLayout()               # wraps onto a second line in a narrow window
        top.addWidget(h1("Month to month"))
        top.addSpacing(8)
        self.site = QtWidgets.QComboBox()
        self.site.setMinimumWidth(240)
        self.site.setToolTip("The site to look at. Every survey of it that has a point cloud or a surface is on "
                             "the month strip below.")
        self.site.currentIndexChanged.connect(self._site_changed)
        top.addWidget(self.site)
        top.addStretch(1)
        self.colours = Segmented([("photo", "Photo", "The photos' own colours"),
                                  ("height", "Height", "Colour by height, on one scale for both months: "
                                                       "where the colour changes, the height changed")])
        self.colours.set_current("photo")
        self.colours.changed.connect(lambda k: self.view.set_colour_mode(k))
        top.addWidget(self.colours)
        self.btn_top = QtWidgets.QPushButton("Top view")
        self.btn_top.clicked.connect(lambda: self.view.reset_view(top=True))
        self.btn_reset = QtWidgets.QPushButton("Reset view")
        self.btn_reset.clicked.connect(lambda: self.view.reset_view())
        top.addWidget(self.btn_top)
        top.addWidget(self.btn_reset)
        self.more = QtWidgets.QToolButton()
        self.more.setText("•••")
        self.more.setToolTip("Point size, detail and height exaggeration")
        self.more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(self.more)
        self._size_actions = []
        sm = menu.addMenu("Point size")
        g1 = QtGui.QActionGroup(self)
        for v in (1, 2, 3, 4, 6):
            a = sm.addAction(f"{v} px")
            a.setCheckable(True)
            a.setChecked(v == 2)
            g1.addAction(a)
            a.triggered.connect(lambda _=False, v=v: self.view.set_point_size(v))
        dm = menu.addMenu("Detail")
        g2 = QtGui.QActionGroup(self)
        cur_budget = int(settings().value("timeline_budget", BUDGETS[1][1]))
        for label, n in BUDGETS:
            a = dm.addAction(f"{label} ({n / 1e6:g} million points each)")
            a.setCheckable(True)
            a.setChecked(n == cur_budget)
            g2.addAction(a)
            a.triggered.connect(lambda _=False, n=n: self._set_budget(n))
        zm = menu.addMenu("Height exaggeration")
        g3 = QtGui.QActionGroup(self)
        for v in (1, 2, 3, 5):
            a = zm.addAction(f"{v}×")
            a.setCheckable(True)
            a.setChecked(v == 1)
            g3.addAction(a)
            a.triggered.connect(lambda _=False, v=v: self.view.set_height_exaggeration(v))
        menu.addSeparator()
        self.act_open_a = menu.addAction("Open the earlier survey", lambda: self._open(self.a))
        self.act_open_b = menu.addAction("Open the later survey", lambda: self._open(self.b))
        menu.addAction("Look for surveys again", lambda: self.scan(force=True))
        self.more.setMenu(menu)
        top.addWidget(self.more)
        lay.addLayout(top)
        self.hint = hint("")
        lay.addWidget(self.hint)

        self.stack = QtWidgets.QStackedWidget()
        self.view = SplitView3D()
        self.view.splitChanged.connect(self._view_split)
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        fl = QtWidgets.QVBoxLayout(frame)
        fl.setContentsMargins(1, 1, 1, 1)
        fl.addWidget(self.view)
        self.empty = EmptyState("Nothing to compare yet",
                                "Month to month lays two surveys of the same site over each other. "
                                "Save each month's survey under the same customer and site and they line up "
                                "here.", "Go to Projects", self._go_projects)
        self.stack.addWidget(frame)
        self.stack.addWidget(self.empty)
        lay.addWidget(self.stack, 1)

        # bottom: the split slider and the month strip
        bottom = self.bottom = QtWidgets.QFrame()
        bottom.setObjectName("card")
        bl = QtWidgets.QVBoxLayout(bottom)
        bl.setContentsMargins(16, 10, 16, 6)
        bl.setSpacing(2)
        row = QtWidgets.QHBoxLayout()
        self.lbl_a = QtWidgets.QLabel("")
        self.lbl_a.setMinimumWidth(130)
        self.lbl_b = QtWidgets.QLabel("")
        self.lbl_b.setMinimumWidth(130)
        self.lbl_b.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(500)
        self.slider.setToolTip("Slide to move the split: the earlier month shows to the left of it, "
                               "the later month to the right. You can also drag the line in the view.")
        self.slider.valueChanged.connect(lambda v: self.view.set_split(v / 1000))
        self.btn_prev = QtWidgets.QToolButton()
        self.btn_prev.setText("◀")
        self.btn_prev.setToolTip("Step both months back (Page Up)")
        self.btn_prev.clicked.connect(lambda: self.step(-1))
        self.btn_next = QtWidgets.QToolButton()
        self.btn_next.setText("▶")
        self.btn_next.setToolTip("Step both months forward (Page Down)")
        self.btn_next.clicked.connect(lambda: self.step(1))
        row.addWidget(self.btn_prev)
        row.addWidget(self.lbl_a)
        row.addWidget(self.slider, 1)
        row.addWidget(self.lbl_b)
        row.addWidget(self.btn_next)
        bl.addLayout(row)
        self.strip = MonthStrip()
        self.strip.picked.connect(self._picked)
        bl.addWidget(self.strip)
        lay.addWidget(bottom)
        for key, d in ((QtGui.QKeySequence.MoveToPreviousPage, -1), (QtGui.QKeySequence.MoveToNextPage, 1)):
            sc = QtGui.QShortcut(key, self)
            sc.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda d=d: self.step(d))

        state.projectLoaded.connect(self._project_changed)
        theme_bus().changed.connect(self._retheme)
        self._set_controls()

    # ------------------------------------------------------------- library
    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._loaded_once:
            self._loaded_once = True
            self.scan()
        elif self.moments and self.a >= 0 and not self.view.has_pair():
            self._load_pair()

    def _lib(self):
        return self.library() if self.library else None

    def scan(self, force=False):
        lib = self._lib()
        if lib is None:
            return self._fill_sites()
        if lib.surveys and not force:
            return self._fill_sites()
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return
        if not lib.roots:
            from .page_projects import library_roots
            lib.roots = [os.path.abspath(r) for r in library_roots()]
        recent = [p for p in (settings().value("recent", []) or []) if isinstance(p, str)]
        self.hint.setText("Looking for this site's surveys…")
        w = Worker(lambda prog: lib.scan(extra=recent, progress=lambda v: prog(v)), self)
        w.done.connect(lambda _s: self._fill_sites())
        w.failed.connect(lambda msg: self.hint.setText(f"Could not read the survey library: {msg}"))
        self._scan_worker = w
        w.start()

    def _surveys(self) -> list:
        lib = self._lib()
        out = list(lib.surveys) if lib is not None else []
        p = self.state.project
        if p is not None and p.path and os.path.exists(p.path):
            key = os.path.normcase(os.path.abspath(p.path))
            if not any(os.path.normcase(os.path.abspath(s.path)) == key for s in out):
                try:
                    out.append(L.read_survey(p.path))
                except Exception:  # noqa: BLE001
                    pass
        return out

    def _fill_sites(self):
        groups = [g for c in L.group(self._surveys()) for g in c.sites]
        groups = [g for g in groups if TL.moments(g.surveys)]
        groups.sort(key=lambda g: (-len(TL.moments(g.surveys)), L.norm(g.customer), L.norm(g.site)))
        self.groups = groups
        want = self._site_of_open_project()
        self.site.blockSignals(True)
        self.site.clear()
        pick = 0
        for i, g in enumerate(groups):
            n = len(TL.moments(g.surveys))
            self.site.addItem(f"{g.customer} — {g.site}   ({n} survey{'s' if n != 1 else ''})")
            if want and (L.norm(g.customer), L.norm(g.site)) == want:
                pick = i
        self.site.setCurrentIndex(pick if groups else -1)
        self.site.blockSignals(False)
        self._site_changed()

    def _site_of_open_project(self):
        p = self.state.project
        if p is None or not p.path:
            return None
        key = os.path.normcase(os.path.abspath(p.path))
        for g in L.group(self._surveys()):
            for sg in g.sites:
                if any(os.path.normcase(os.path.abspath(s.path)) == key for s in sg.surveys):
                    return L.norm(sg.customer), L.norm(sg.site)
        return None

    def _project_changed(self):
        if self._loaded_once and self.isVisible():
            self._fill_sites()
        else:
            self._loaded_once = False       # look again next time the page is shown

    def _site_changed(self, *_):
        i = self.site.currentIndex()
        if i < 0 or i >= len(self.groups):
            self.moments = []
            self.a = self.b = -1
            self._show_empty()
            return
        self.moments = TL.moments(self.groups[i].surveys)
        n = len(self.moments)
        self.b = n - 1
        self.a = max(0, n - 2)
        self._update_pair()

    def _show_empty(self):
        if not self.groups:
            self.empty.title.setText("Nothing to compare yet")
            self.empty.text.setText("Month to month lays two surveys of the same site over each other. Save each "
                                    "month's survey under the same customer and site and they line up here.")
        self.stack.setCurrentIndex(1)
        self.strip.set_moments(self.moments, self.a, self.b)
        self._set_controls()

    # ------------------------------------------------------------- choosing months
    def _picked(self, i, earlier):
        n = len(self.moments)
        if earlier:
            if i == self.b:
                return
            self.a = i
            if self.a > self.b:
                self.a, self.b = self.b, self.a
        else:
            self.b = i
            self.a = i - 1 if i > 0 else min(1, n - 1)
            if self.a > self.b:
                self.a, self.b = self.b, self.a
        self._update_pair()

    def step(self, d):
        n = len(self.moments)
        if n < 2:
            return
        gap = max(1, self.b - self.a)
        a, b = self.a + d, self.b + d
        if a < 0 or b > n - 1:
            return
        self.a, self.b = a, b
        if self.b - self.a != gap:
            self.a = max(0, self.b - gap)
        self._update_pair()

    def _update_pair(self):
        n = len(self.moments)
        self.strip.set_moments(self.moments, self.a, self.b)
        self._set_controls()
        if n == 0:
            return self._show_empty()
        if n == 1:
            m = self.moments[0]
            self.stack.setCurrentIndex(1)
            self.empty.title.setText(f"Only one survey of this site so far ({m.label})")
            self.empty.text.setText("When next month's survey of this site is processed and saved under the same "
                                    "customer and site, the two are laid over each other here.")
            self.hint.setText("Next: process next month's flight of this site.")
            return
        self.stack.setCurrentIndex(0)
        self.lbl_a.setText(f"<b>{self.moments[self.a].label}</b>")
        self.lbl_b.setText(f"<b>{self.moments[self.b].label}</b>")
        self._load_pair()

    def _set_controls(self):
        n = len(self.moments)
        pair = n >= 2
        for w in (self.slider, self.btn_top, self.btn_reset, self.colours):
            w.setEnabled(pair)
        self.bottom.setVisible(n >= 1)
        self.slider.setVisible(pair)
        self.site.setVisible(bool(self.groups))
        self.btn_prev.setEnabled(pair and self.a > 0)
        self.btn_next.setEnabled(pair and self.b < n - 1)
        if not pair:
            self.lbl_a.setText("")
            self.lbl_b.setText("")
            if not self.groups:
                self.hint.setText("Next: save two or more months of the same site, then compare them here.")

    def _budget(self) -> int:
        return int(settings().value("timeline_budget", BUDGETS[1][1]))

    def _set_budget(self, n):
        settings().setValue("timeline_budget", int(n))
        self._cache.clear()
        self._load_pair()

    def _load_pair(self):
        if not (0 <= self.a < len(self.moments) and 0 <= self.b < len(self.moments)) or self.a == self.b:
            return
        ma, mb = self.moments[self.a], self.moments[self.b]
        self._want = (ma.path, mb.path)
        if not self.isVisible():
            return
        budget = self._budget()
        need = [m for m in (ma, mb) if (m.path, budget) not in self._cache]
        if not need:
            return self._show_pair()
        if self._worker is not None and self._worker.isRunning():
            return              # the pair is looked at again when this load ends
        self.hint.setText(f"Loading {', '.join(m.label for m in need)}…")

        def job(progress):
            out = {}
            for k, m in enumerate(need):
                out[m.path] = TL.load_points(m, budget, progress=lambda v, k=k: progress(
                    int((k * 100 + v) / len(need))))
            return out

        w = Worker(job, self)
        w.progress.connect(lambda v, _t: self.hint.setText(f"Loading the point clouds… {v}%"))

        def done(res):
            for path, cloud in res.items():
                self._cache[(path, budget)] = cloud
            while len(self._cache) > 4:
                self._cache.pop(next(iter(self._cache)))
            self._show_pair()

        def failed(msg):
            self.hint.setText(f"Could not load these surveys: {msg}")

        w.done.connect(done)
        w.failed.connect(failed)
        self._worker = w
        w.start()

    def _show_pair(self):
        if not (0 <= self.a < len(self.moments) and 0 <= self.b < len(self.moments)):
            return
        ma, mb = self.moments[self.a], self.moments[self.b]
        budget = self._budget()
        ca, cb = self._cache.get((ma.path, budget)), self._cache.get((mb.path, budget))
        if ca is None or cb is None:
            return self._load_pair()       # the months were changed while loading
        keep = self.view.has_pair()
        self.view.set_pair(ca, cb, ma.label, mb.label, keep_camera=keep)
        self.view.set_split(self.slider.value() / 1000)
        msg = (f"Earlier: <b>{ma.label}</b> ({ma.source}) on the left · later: <b>{mb.label}</b> ({mb.source}) on "
               f"the right. Slide the split, or click another month below (Shift+click picks the earlier one).")
        if TL.overlap(ca, cb) < 0.2:
            msg = ("These two surveys hardly overlap: they may be in different coordinates. Check both used the "
                   "same coordinate system (Project settings).")
        self.hint.setText(msg)

    def _view_split(self, s):
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(s * 1000)))
        self.slider.blockSignals(False)

    def _open(self, i):
        if self.open_survey and 0 <= i < len(self.moments):
            self.open_survey(self.moments[i].path, page="piles")

    def _go_projects(self):
        w = self.window()
        if hasattr(w, "show_page"):
            w.show_page("projects")

    def _retheme(self):
        self.view.retheme()
        self.strip.update()
