"""'Process on': this computer or one of the processing servers, with what each
is busy with and how long this survey would take there."""
from __future__ import annotations

from datetime import datetime, timedelta

from PySide6 import QtCore, QtGui, QtWidgets

from ..core import batch as B
from ..core import workload as W
from .common import STATUS, T, Worker, muted, settings, theme_bus


def _rgba(hex_color: str, alpha: float) -> str:
    c = QtGui.QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{int(alpha * 255)})"


class _Dot(QtWidgets.QWidget):
    """The round 'chosen' marker at the left of a device card."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on = False
        self.setFixedSize(18, 18)

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        r = QtCore.QRectF(1.5, 1.5, 15, 15)
        if self.on:
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(T["accent"]))
            p.drawEllipse(r)
            p.setBrush(QtGui.QColor(T["accent_ink"]))
            p.drawEllipse(r.center(), 3.2, 3.2)
        else:
            p.setPen(QtGui.QPen(QtGui.QColor(T["border2"]), 1.6))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(r)
        p.end()


class DeviceCard(QtWidgets.QFrame):
    """One device: name and status, what it is busy with, and this survey's time there. Click to choose it."""
    clicked = QtCore.Signal(str)

    def __init__(self, d: W.DeviceLoad, images: int, preset: str, selected: bool, parent=None):
        super().__init__(parent)
        self.key = d.key
        self.selected = selected
        self.setObjectName("devcard")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 10)
        lay.setSpacing(3)
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        self.dot = _Dot()
        self.dot.on = selected
        top.addWidget(self.dot)
        name = QtWidgets.QLabel(d.name)
        name.setStyleSheet("font-weight:600")
        top.addWidget(name)
        top.addStretch(1)
        tone, word = ((STATUS["critical"], "Offline") if not d.online else
                      (STATUS["good"], "Free") if not d.tasks else (STATUS["warning"], "Busy"))
        pill = QtWidgets.QLabel(word)
        ink = QtGui.QColor(tone)
        if QtGui.QColor(T["surface"]).lightness() > 128:        # light theme: darker text for contrast
            ink = ink.darker(150)
        pill.setStyleSheet(f"background:{_rgba(tone, 0.16)}; color:{ink.name()}; border-radius:9px; "
                           "padding:1px 9px; font-weight:600;")
        top.addWidget(pill)
        lay.addLayout(top)
        sub = muted(d.summary() if d.online or not d.error else f"Can't be reached ({d.error})")
        if d.detail:
            sub.setText(sub.text() + f"  ·  {d.detail}")
        sub.setContentsMargins(26, 0, 0, 0)
        lay.addWidget(sub)
        for t in d.tasks[:4]:
            row = QtWidgets.QHBoxLayout()
            row.setContentsMargins(26, 2, 0, 0)
            what = {"running": f"running · {B.overall_progress(t.progress):.0f}%", "waiting": "waiting",
                    "uploading": "uploading", "queued here": "in your batch queue"}.get(t.status, t.status)
            a = QtWidgets.QLabel(f"{t.name}  <span style='color:{T['ink2']}'>{t.images:,} photos · {what}</span>")
            a.setTextFormat(QtCore.Qt.RichText)
            a.setWordWrap(True)
            row.addWidget(a, 1)
            if t.left_s:
                b = muted(W.short_duration(t.left_s) + (" left" if t.status == "running" else ""))
                b.setWordWrap(False)
                row.addWidget(b)
            lay.addLayout(row)
            if t.status == "running":
                bar = QtWidgets.QProgressBar()
                bar.setRange(0, 100)
                bar.setValue(int(t.progress))
                bar.setTextVisible(False)
                bar.setFixedHeight(4)
                bar.setStyleSheet("QProgressBar{min-height:4px;max-height:4px;margin-left:26px;}")
                lay.addWidget(bar)
        if len(d.tasks) > 4:
            more = muted(f"and {len(d.tasks) - 4} more")
            more.setContentsMargins(26, 0, 0, 0)
            lay.addWidget(more)
        if images and d.online:
            est = d.job_s(images, preset)
            learnt = (f"learnt from {d.learnt_from} run{'s' if d.learnt_from != 1 else ''}"
                      if d.learnt_from else "rough guess")
            wait = d.wait_s()
            ahead = len(d.tasks)
            done = datetime.now() + timedelta(seconds=wait + est)
            queue = (f"after {ahead} ahead ({W.short_duration(wait)}), " if ahead and wait >= 60 else "starts now, ")
            e = QtWidgets.QLabel(f"This survey: <b>{W.duration_text(est)}</b>"
                                 f"  <span style='color:{T['ink2']}'>({learnt})</span><br>"
                                 f"{queue}done <b>{W.when_text(done)}</b>")
            e.setStyleSheet(f"color:{T['accent_text']}")
            e.setWordWrap(True)
            e.setContentsMargins(26, 4, 0, 0)
            e.setToolTip("Estimated from the number of photos and the quality. It gets closer with every survey "
                         "processed on this device." if not d.learnt_from else
                         f"Learnt from {d.learnt_from} surveys processed on this device.")
            lay.addWidget(e)
        self._paint()

    def _paint(self):
        if self.selected:
            self.setStyleSheet(f"QFrame#devcard {{ background:{_rgba(T['accent'], 0.10)}; "
                               f"border:2px solid {T['accent']}; border-radius:12px; }}"
                               "QFrame#devcard QLabel { background: transparent; }")
        else:
            self.setStyleSheet(f"QFrame#devcard {{ background:{T['surface2']}; border:1px solid {T['border']}; "
                               "border-radius:12px; margin:1px; }"
                               f"QFrame#devcard:hover {{ border-color:{T['border2']}; }}"
                               "QFrame#devcard QLabel { background: transparent; }")

    def mouseReleaseEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(e)


class DevicePicker(QtWidgets.QGroupBox):
    changed = QtCore.Signal()

    def __init__(self, page, parent=None):
        super().__init__("Process on", parent)
        self.page = page                   # the Photos & processing page
        self.history = W.History()
        self.loads: dict[str, W.DeviceLoad] = {}
        self.cards: list[DeviceCard] = []
        self._worker = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(muted("Pick where the point cloud is made. Each device shows what it is busy with now."))
        self.list = QtWidgets.QVBoxLayout()
        self.list.setSpacing(8)
        lay.addLayout(self.list)
        self.verdict = QtWidgets.QLabel("")
        self.verdict.setWordWrap(True)
        self.verdict.setObjectName("verdict")
        lay.addWidget(self.verdict)
        row = QtWidgets.QHBoxLayout()
        self.checked_at = muted("")
        row.addWidget(self.checked_at, 1)
        b = QtWidgets.QPushButton("Refresh")
        b.clicked.connect(self.refresh)
        row.addWidget(b)
        b2 = QtWidgets.QPushButton("Servers…")
        b2.setToolTip("Add or change processing servers (on the Processing queue page)")
        b2.clicked.connect(lambda: getattr(self.window(), "show_page", lambda _k: None)("batch"))
        row.addWidget(b2)
        lay.addLayout(row)
        self._selected = settings().value("process_device", W.LOCAL)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(60_000)
        theme_bus().changed.connect(self._fill)

    # ------------------------------------------------------------ data
    def _batch(self):
        win = self.window()
        return getattr(win, "pages", {}).get("batch") if win else None

    def servers(self) -> list[tuple[str, str, str]]:
        """(name, url, token) of the enabled batch-queue servers."""
        b = self._batch()
        if b is None:
            return []
        return [(n.label or n.url.split("://", 1)[-1], n.url, n.token) for n in b.q.nodes if n.enabled]

    def _queued_here(self, url):
        b = self._batch()
        if b is None:
            return []
        out = []
        dflt = b.q.settings.preset
        for j in b.q.jobs:
            if j.status in ("queued", "held", "uploading") and (j.node == url or (not j.node and j.node_pref == url)):
                out.append((j.site, j.image_count, j.preset or dflt))
        return out

    def refresh(self):
        if not self.isVisible() and self.loads:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        servers = self.servers()
        queued = {u: self._queued_here(u) for _n, u, _t in servers}
        local_running = self.page.local_running()
        engine = self.page.engine_label()
        hist = self.history
        # show the devices straight away (servers as "checking…"), then fill in
        loads = {W.LOCAL: W.local_load(hist, local_running, engine)}
        for name, url, _tok in servers:
            prev = self.loads.get(W.device_key(url))
            loads[W.device_key(url)] = prev or W.DeviceLoad(W.device_key(url), name, "server", url=url,
                                                            detail="checking…")
        self.loads = loads
        self._fill()
        if not servers:
            self.checked_at.setText("")
            return

        def job(_progress):
            return [W.server_load(n, u, t, hist, queued[u]) for n, u, t in servers]

        w = Worker(job, self)

        def done(res):
            for d in res:
                self.loads[d.key] = d
            self.checked_at.setText(f"Checked {datetime.now():%H:%M}")
            self._fill()

        w.done.connect(done)
        self._worker = w
        w.start()

    # ------------------------------------------------------------ display
    def _fill(self):
        for c in self.cards:
            self.list.removeWidget(c)
            c.hide()
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        if self._selected not in self.loads:
            self._selected = W.LOCAL
        images, preset = self.page.job_size()
        for k, d in self.loads.items():
            c = DeviceCard(d, images, preset, k == self._selected)
            c.clicked.connect(self.select)
            self.list.addWidget(c)
            self.cards.append(c)
        self._update_verdict()

    def _update_verdict(self):
        d = self.loads.get(self._selected)
        images, preset = self.page.job_size()
        if d is None:
            self.verdict.setText("")
            return
        if not d.online:
            self.verdict.setText(f"<span style='color:{STATUS['critical']}'>●</span> {d.name} can't be reached "
                                 "right now. The survey would wait in the batch queue until it can.")
            return
        if not images:
            self.verdict.setText(f"<b>{d.name}</b>: {d.summary().lower()}.")
            return
        est = d.job_s(images, preset)
        wait = d.wait_s()
        end = datetime.now() + timedelta(seconds=wait + est)
        when = f"{end:%H:%M}" if end.date() == datetime.now().date() else f"{end:%a %H:%M}"
        starts = "starts now" if wait < 60 else f"starts in {W.duration_text(wait)}"
        self.verdict.setText(f"<b>{d.name}</b>: this survey takes {W.duration_text(est)}, {starts}, "
                             f"done around <b>{when}</b>.")
        best = min((x for x in self.loads.values() if x.online),
                   key=lambda x: x.wait_s() + x.job_s(images, preset), default=None)
        if best is not None and best.key != d.key:
            gain = (wait + est) - (best.wait_s() + best.job_s(images, preset))
            if gain > 15 * 60:
                self.verdict.setText(self.verdict.text() + f"<br><span style='color:{T['ink2']}'>{best.name} would "
                                     f"finish {W.duration_text(gain)} sooner.</span>")

    def select(self, key: str):
        self._selected = key
        settings().setValue("process_device", key)
        for c in self.cards:
            c.selected = c.key == key
            c.dot.on = c.selected
            c.dot.update()
            c._paint()
        self._update_verdict()
        self.changed.emit()

    def selected(self) -> W.DeviceLoad | None:
        return self.loads.get(self._selected)

    def is_local(self) -> bool:
        return self._selected == W.LOCAL

    def showEvent(self, e):
        super().showEvent(e)
        QtCore.QTimer.singleShot(0, self.refresh)
