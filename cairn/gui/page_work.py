"""Work in progress, so no survey is missed:

* **Status** – every survey on a board by what it needs next: in the processing queue, point cloud done
  (needs stockpiles), stockpiles done (needs report), report ready to send.
* **Reports** – the recently finished reports, to send out to customers (tick each one off as sent)."""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime

from PySide6 import QtCore, QtGui, QtWidgets

from ..core import activity as A
from ..core import stages as G
from ..core.stages import last_line, survey_history  # noqa: F401  (used here and by Projects)
from .common import ClickCard, STATUS, T, h1, muted, nav_icon, open_path, theme_bus


def _tone(stage: str) -> str:
    t = G.TONE.get(stage, "muted")
    if t == "accent":
        return T["accent"]
    if t == "muted":
        return T["ink2"]
    return STATUS.get(t, T["ink2"])


def _rgba(hex_color: str, a: float) -> str:
    c = QtGui.QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{a})"


def stage_pill(stage: str) -> QtWidgets.QLabel:
    tone = _tone(stage)
    ink = QtGui.QColor(tone)
    if QtGui.QColor(T["surface"]).lightness() > 128:
        ink = ink.darker(150)
    lab = QtWidgets.QLabel(G.LABEL.get(stage, stage))
    lab.setStyleSheet(f"background:{_rgba(tone, 0.16)}; color:{ink.name()}; border-radius:9px; "
                      "padding:1px 9px; font-weight:600;")
    return lab


B_ACTIVE = ("uploading", "processing", "downloading", "reporting")


def _note_survey(note: dict):
    """A survey known only from its run's note (still on the computer that started it, or a task the
    processing server is running): customer, site and date from the note, or from its place in the library
    ("Customer/Site/Section/date/Name.tpm")."""
    import re
    from ..core.library import SurveyInfo
    rel = str(note.get("rel", ""))
    parts = [] if rel.startswith("task:") else [p for p in rel.split("/") if p]
    day = next((p for p in reversed(parts[:-1]) if re.match(r"\d{4}-\d{2}-\d{2}", p)), "")
    nd = str(note.get("date") or "")
    if re.match(r"\d{4}-\d{2}-\d{2}", nd):
        day = nd
    site = note.get("site") or (parts[1] if len(parts) > 3 else "")
    name = note.get("name") or (os.path.splitext(parts[-1])[0] if parts else "") or site or "Survey"
    return SurveyInfo(path=note.get("path", ""), name=name,
                      customer=note.get("customer") or (parts[0] if len(parts) > 2 else ""),
                      site=site, date=day[:10])


@contextmanager
def frozen(w):
    """Rebuild a page without it being painted half-done: the new contents appear in one go."""
    top = w.window()
    top.setUpdatesEnabled(False)
    try:
        yield
    finally:
        top.setUpdatesEnabled(True)


class _WorkBase(QtWidgets.QWidget):
    """Reads the survey library (Projects page) and the batch queue, and refreshes while shown."""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._auto)
        self.timer.start(15_000)
        theme_bus().changed.connect(self.refresh)
        from .liveboard import board
        board().changed.connect(self._auto)

    def _pages(self) -> dict:
        return getattr(self.window(), "pages", {}) or {}

    def surveys(self) -> list:
        pr = self._pages().get("projects")
        if pr is not None and not getattr(pr, "_scanned", True):
            pr._scanned = True                     # the library is read when first needed
            QtCore.QTimer.singleShot(0, pr.scan)
        lib = getattr(pr, "lib", None)
        return list(getattr(lib, "surveys", []) or [])

    def staged(self) -> list[tuple[str, object, object]]:
        """[(stage, SurveyInfo, batch job or None)] for every survey in the library."""
        b = self._pages().get("batch")
        q = getattr(b, "q", None)
        jobs = {}
        if q is not None:
            for j in list(q.jobs):
                if j.project_path:
                    jobs[os.path.normcase(os.path.abspath(j.project_path))] = j
        proc = self._pages().get("process")
        local = None
        if proc is not None and getattr(proc, "_run_info", None) and self.state.project.path:
            local = os.path.normcase(os.path.abspath(self.state.project.path))
        from ..core import livestatus as LS
        from .liveboard import board
        notes = board().notes
        out = []
        for s in self.surveys():
            if s.error:
                continue
            key = os.path.normcase(os.path.abspath(s.path))
            j = jobs.get(key)
            js = j.status if j and j.status in ("queued", "held") + B_ACTIVE else ""
            st = G.stage(s, js or LS.job_status(notes.get(key)))
            if key == local:
                st = G.PROCESSING
            out.append((st, s, j))
        # runs of surveys this computer doesn't have yet (still on the computer that started them, copied up
        # to the shared library when they're done): shown from their notes
        have = {os.path.normcase(os.path.abspath(s.path)) for s in self.surveys()} | set(jobs)
        for key, note in notes.items():
            if key in have or not LS.job_status(note):
                continue
            out.append((G.PROCESSING if note.get("status") in LS.ACTIVE else G.QUEUED, _note_survey(note), None))
        return out

    def open(self, path, page=None):
        from .liveboard import board
        note = board().note(path) if path else None
        if path and note and not os.path.exists(path):
            from .hub_link import hub_link
            where = note.get("where") or "the processing server"
            sender = note.get("device") or "another computer"
            if path.startswith("task:"):
                msg = (f"This survey is being processed on {where}, sent from {sender}. It shows in the "
                       "library once that computer has brought its results back.")
            elif hub_link().folder_of(path):
                msg = (f"This survey is being processed by {sender}. It comes into the library by itself "
                       "when it is done, and opens from here then.")
            else:
                msg = (f"This survey is still on {sender} while it is processed. It comes into the shared "
                       "library by itself when it is done, and opens from here then.")
            QtWidgets.QMessageBox.information(self, "Status", msg)
            return
        win = self.window()
        if hasattr(win, "open_survey"):
            win.open_survey(path, page=page)

    def _auto(self):
        if self.isVisible():
            self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        QtCore.QTimer.singleShot(0, self.refresh)

    def refresh(self):
        raise NotImplementedError


class HistoryDialog(QtWidgets.QDialog):
    """Who did what on one survey, and when."""

    def __init__(self, s, parent=None):
        super().__init__(parent)
        self.setWindowTitle("History")
        self.resize(640, 460)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        t = QtWidgets.QLabel(f"{_place(s)}  ·  {s.section_label}  ·  {s.date}")
        t.setObjectName("emptytitle")
        lay.addWidget(t)
        h = list(reversed(survey_history(s)))
        lay.addWidget(muted("Newest first. Each step is credited to the person signed in when it was done."
                            if h else "Nothing recorded yet: steps are recorded from this update on."))
        tb = QtWidgets.QTableWidget(len(h), 3)
        tb.setHorizontalHeaderLabels(["When", "Who", "What"])
        tb.verticalHeader().setVisible(False)
        tb.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        tb.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        tb.setShowGrid(False)
        tb.setColumnWidth(0, 170)
        tb.setColumnWidth(1, 140)
        tb.horizontalHeader().setStretchLastSection(True)
        for r, e in enumerate(h):
            tb.setItem(r, 0, QtWidgets.QTableWidgetItem(A.when_text(e.get("when", ""))))
            tb.setItem(r, 1, QtWidgets.QTableWidgetItem(e.get("who", "")))
            tb.setItem(r, 2, QtWidgets.QTableWidgetItem(A.describe(e)))
        lay.addWidget(tb, 1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def _place(s) -> str:
    return " › ".join(x for x in (s.customer, s.site) if x) or s.name


class StatusPage(_WorkBase):
    COLUMNS = [
        ("queue", "In the queue", (G.NEEDS_PROCESSING, G.QUEUED, G.PROCESSING), "process",
         "Photos waiting to be made into point clouds"),
        ("piles", "Needs measuring", (G.NEEDS_PILES,), "piles",
         "Point cloud done: measure it (stockpiles, cut/fill, contours…)"),
        ("report", "Needs report", (G.NEEDS_REPORT,), "report", "Measured: make the report"),
        ("ready", "Ready to send", (G.READY,), "report", "Report made: send it to the customer"),
    ]

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(h1("Status"))
        top.addSpacing(12)
        self.summary = muted("")
        top.addWidget(self.summary, 1)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Filter by customer or site…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self.refresh)
        top.addWidget(self.search)
        b = QtWidgets.QPushButton("Refresh")
        b.clicked.connect(self._rescan)
        top.addWidget(b)
        root.addLayout(top)
        root.addWidget(muted("Every survey, by what it needs next. Click one to open it on the page where the work "
                             "is done. Sent reports drop off the board (they stay on the Reports page)."))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(12)
        self.cols = {}
        for key, title, _st, _pg, tip in self.COLUMNS:
            fr = QtWidgets.QFrame()
            fr.setObjectName("boardcol")
            fl = QtWidgets.QVBoxLayout(fr)
            fl.setContentsMargins(10, 10, 10, 10)
            fl.setSpacing(6)
            hd = QtWidgets.QHBoxLayout()
            t = QtWidgets.QLabel(title)
            t.setStyleSheet("font-weight:600; font-size:15px; background:transparent")
            t.setToolTip(tip)
            hd.addWidget(t)
            hd.addStretch(1)
            n = QtWidgets.QLabel("0")
            n.setStyleSheet("font-weight:600; background:transparent")
            hd.addWidget(n)
            fl.addLayout(hd)
            sc = QtWidgets.QScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QtWidgets.QFrame.NoFrame)
            sc.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
            box = QtWidgets.QWidget()
            bl = QtWidgets.QVBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(6)
            sc.setWidget(box)
            fl.addWidget(sc, 1)
            row.addWidget(fr, 1)
            self.cols[key] = (fr, n, bl)
        root.addLayout(row, 1)
        self._sig = None

    def _rescan(self):
        pr = self._pages().get("projects")
        if pr is not None and hasattr(pr, "scan"):
            pr.scan(force=True)
        self._sig = None
        self.refresh()

    def refresh(self):
        if not hasattr(self, "cols"):
            return
        flt = self.search.text().strip().lower()
        items = self.staged()
        if flt:
            items = [x for x in items if flt in f"{x[1].customer} {x[1].site} {x[1].name}".lower()]
        groups = {k: [] for k, *_ in self.COLUMNS}
        for st, s, j in items:
            for key, _t, sts, _pg, _tip in self.COLUMNS:
                if st in sts:
                    groups[key].append((st, s, j))
        from .liveboard import board as _b
        sig = (T.get("surface"), tuple(sorted((k, v.get("status"), v.get("progress"), v.get("updated"))
                                              for k, v in _b().notes.items())),
               tuple((k, tuple((st, s.path, s.mtime, int(j.progress) if j else -1)
                                                for st, s, j in v)) for k, v in groups.items()))
        if sig == self._sig:
            return
        self._sig = sig
        with frozen(self):
            self._rebuild(groups)

    def _rebuild(self, groups):
        for key, _t, _sts, page, _tip in self.COLUMNS:
            fr, n, bl = self.cols[key]
            fr.setStyleSheet(f"QFrame#boardcol {{ background:{T['surface']}; border:1px solid {T['border']}; "
                             "border-radius:14px; }")
            while bl.count():
                it = bl.takeAt(0)
                if it.widget():
                    it.widget().hide()
                    it.widget().deleteLater()
            lst = sorted(groups[key], key=lambda x: (G.ORDER.index(x[0]), x[1].date or ""), reverse=key != "queue")
            n.setText(str(len(lst)))
            for st, s, j in lst:
                bl.addWidget(self._card(st, s, j, page))
            if not lst:
                bl.addWidget(muted("Nothing here."))
            bl.addStretch(1)
        c = {k: len(v) for k, v in groups.items()}
        self.summary.setText(f"{c['queue']} in the queue · {c['piles']} need measuring · {c['report']} need a "
                             f"report · {c['ready']} to send")

    def _card(self, st, s, j, page):
        b = ClickCard()
        b.setObjectName("workcard")
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setToolTip(s.path)
        lay = QtWidgets.QVBoxLayout(b)
        lay.setContentsMargins(12, 8, 12, 9)
        lay.setSpacing(2)
        t = QtWidgets.QLabel(_place(s))
        t.setStyleSheet("font-weight:600; background:transparent")
        t.setWordWrap(True)
        lay.addWidget(t)
        w_ = G.work_of(s)
        sub = f"{G.WORKS.get(w_, s.section_label)} · {s.date or 'no date'}"
        if st in (G.QUEUED, G.PROCESSING, G.NEEDS_PROCESSING):
            sub += f" · {s.n_images:,} photos"
        elif s.piles:
            sub += f" · {len(s.piles)} pile{'s' * (len(s.piles) != 1)}"
        m = muted(sub)
        m.setWordWrap(True)
        m.setStyleSheet(m.styleSheet() + ";background:transparent")
        lay.addWidget(m)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(stage_pill(st))
        from .liveboard import board
        note = board().note(s.path)
        if j is not None and j.status in B_ACTIVE:
            # this computer's own job: its figure now (the note is the same, a few seconds old), once
            note = dict(note or {}, status=j.status, progress=round(j.progress or 0))
            if not note.get("where"):
                row.addWidget(muted(f"{j.progress:.0f}%"))
        row.addStretch(1)
        lay.addLayout(row)
        if note and st in (G.QUEUED, G.PROCESSING, G.NEEDS_PROCESSING):
            from ..core import livestatus as LS
            lv = muted(LS.describe(note))
            lv.setWordWrap(True)
            lv.setStyleSheet(lv.styleSheet() + f";background:transparent; font-size:12px; color:{T['accent_text']}")
            lay.addWidget(lv)
            if note.get("status") in B_ACTIVE:
                bar = QtWidgets.QProgressBar()
                bar.setRange(0, 100)
                bar.setValue(int(note.get("progress") or 0))
                bar.setTextVisible(False)
                bar.setFixedHeight(4)
                bar.setStyleSheet("QProgressBar{min-height:4px;max-height:4px;}")
                lay.addWidget(bar)
        ll = last_line(s)
        if ll:
            who = muted(ll)
            who.setWordWrap(True)
            who.setStyleSheet(who.styleSheet() + ";background:transparent; font-size:12px")
            lay.addWidget(who)
        b.setStyleSheet(f"QFrame#workcard {{ background:{T['surface2']}; "
                        f"border:1px solid {T['border']}; border-radius:10px; }}"
                        f"QFrame#workcard:hover {{ border-color:{T['accent']}; }}"
                        "QFrame#workcard QLabel { border: none; }")
        if st in (G.NEEDS_PROCESSING, G.QUEUED, G.PROCESSING):
            b.clicked.connect(lambda _=False, p=s.path: self.open(p, "process"))
        elif st == G.READY:
            b.clicked.connect(lambda: self.window().show_page("reports"))
        elif st == G.NEEDS_PILES:
            b.clicked.connect(lambda _=False, s_=s, w=b: self._measure(s_, w))
        elif st == G.NEEDS_REPORT:
            b.clicked.connect(lambda _=False, p=s.path, w_=w_: self.open(p, "report" if w_ in ("", "stockpiles")
                                                                     else G.WORK_PAGE[w_]))
        return b

    def _measure(self, s, w):
        """Open a processed survey on the page for its work, asking what the work is if not chosen yet."""
        work = s.work if s.work in G.WORKS else ""
        if not work:
            m = QtWidgets.QMenu(self)
            m.addSection("What is this point cloud for?")
            acts = {m.addAction(label): key for key, label in G.WORKS.items()}
            a = m.exec(w.mapToGlobal(w.rect().bottomLeft()))
            if a is None:
                return
            work = acts[a]
        self.open(s.path, G.WORK_PAGE[work])
        p = self.state.project
        if os.path.normcase(os.path.abspath(p.path or "")) == os.path.normcase(os.path.abspath(s.path)) \
                and p.report.work != work:
            p.report.work = work
            self.state.mark_dirty()
            win = self.window()
            if hasattr(win, "save_project"):
                win.save_project()


class ReportsPage(_WorkBase):
    """Recently finished reports, newest first, to send out to customers."""

    COLS = ["", "Customer", "Site", "Work", "Survey date", "Report made", "Made by", "Files", "Sent"]

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(h1("Check & export"))
        top.addSpacing(12)
        self.summary = muted("")
        top.addWidget(self.summary, 1)
        self.show_sent = QtWidgets.QPushButton("Show sent")
        self.show_sent.setCheckable(True)
        self.show_sent.setToolTip("Also list the reports already sent")
        self.show_sent.toggled.connect(self.refresh)
        top.addWidget(self.show_sent)
        root.addLayout(top)
        root.addWidget(muted("Finished reports waiting to go out to customers: stockpile reports, cut / fill "
                             "reports and contour maps, newest first. Open one to check it, send it to the customer, "
                             "then mark it as sent."))
        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        for i, w in enumerate((26, 160, 160, 110, 100, 140, 120, 120, 200)):
            self.table.setColumnWidth(i, w)
        hh.setStretchLastSection(True)
        self.table.doubleClicked.connect(lambda *_: self.open_pdf())
        self.table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        root.addWidget(self.table, 1)
        bar = QtWidgets.QHBoxLayout()
        self.b_pdf = QtWidgets.QPushButton("Open report")
        self.b_pdf.clicked.connect(self.open_pdf)
        self.b_dir = QtWidgets.QPushButton("Open folder")
        self.b_dir.clicked.connect(self.open_folder)
        self.b_survey = QtWidgets.QPushButton("Open survey")
        self.b_survey.clicked.connect(lambda: self.selected() and self.open(self.selected().path, "report"))
        self.b_sent = QtWidgets.QPushButton("Mark as sent")
        self.b_sent.setObjectName("primary")
        self.b_sent.clicked.connect(self.toggle_sent)
        for b in (self.b_pdf, self.b_dir, self.b_survey):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(self.b_sent)
        root.addLayout(bar)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.rows: list = []
        self._update_buttons()

    def refresh(self):
        if not hasattr(self, "table"):
            return
        sel = self.selected()
        sel_path = sel.path if sel else None
        rows = []
        for st, s, _j in self.staged():
            if st not in (G.READY, G.SENT):
                continue
            if st == G.SENT and not self.show_sent.isChecked():
                continue
            rows.append((G.report_time(s.path), st, s, G.report_files(s.path)))
        rows.sort(key=lambda r: r[0], reverse=True)
        sig = (T.get("surface"), sel_path, tuple((t, st, s.path, s.mtime, tuple(f), repr(G.sent_info(s.path))) for t, st, s, f in rows))
        if sig == getattr(self, "_rsig", None):
            return                       # nothing changed: leave the table as it is (no flicker)
        self._rsig = sig
        with frozen(self):
            self._fill(rows, sel_path)

    def _fill(self, rows, sel_path):
        self.rows = rows
        self.table.setRowCount(len(rows))
        for r, (t, st, s, files) in enumerate(rows):
            made = datetime.fromtimestamp(t) if t else None
            kinds = sorted({os.path.splitext(f)[1][1:].upper() for f in files})
            rep = A.last(s.history, A.REPORT)
            sent = G.sent_info(s.path)
            vals = ["", s.customer, s.site, G.WORKS.get(G.work_of(s), s.section_label), s.date,
                    f"{made:%a %d %b %H:%M}" if made else "", (rep or {}).get("who", ""), ", ".join(kinds),
                    (f"Sent by {sent.get('by') or 'someone'}, {A.when_text(sent.get('sent_on', ''))}"
                     if st == G.SENT else "Not yet")]
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                if c == 0:
                    it.setData(QtCore.Qt.UserRole, s.path)
                    it.setText("●")
                    it.setForeground(QtGui.QColor(_tone(st)))
                if c == 8:
                    it.setForeground(QtGui.QColor(STATUS["good"] if st == G.SENT else T["ink"]))
                elif st == G.SENT and c:
                    it.setForeground(QtGui.QColor(T["ink2"]))
                self.table.setItem(r, c, it)
            if s.path == sel_path:
                self.table.selectRow(r)
        n_new = sum(1 for r in rows if r[1] == G.READY)
        self.summary.setText(f"{n_new} report{'s' * (n_new != 1)} to send" if n_new else "All reports sent.")
        self._update_buttons()

    def selected(self):
        r = self.table.currentRow()
        if r < 0 or r >= len(self.rows) or not self.table.selectionModel().hasSelection():
            return None
        return self.rows[r][2]

    def _row(self):
        r = self.table.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _update_buttons(self):
        s = self.selected()
        for b in (self.b_pdf, self.b_dir, self.b_survey, self.b_sent):
            b.setEnabled(s is not None)
        row = self._row()
        self.b_sent.setText("Mark as not sent" if row and row[1] == G.SENT and s else "Mark as sent")

    def open_pdf(self):
        row = self._row()
        if not row:
            return
        files = row[3]
        pdf = next((f for f in files if f.lower().endswith(".pdf")), files[0] if files else "")
        if pdf:
            open_path(pdf)

    def open_folder(self):
        s = self.selected()
        if s:
            open_path(G.report_dir(s.path))

    def toggle_sent(self):
        row = self._row()
        if not row:
            return
        G.mark_sent(row[2].path, row[1] != G.SENT)
        self.refresh()
        for p in ("status", "projects"):
            pg = self._pages().get(p)
            if pg is not None and hasattr(pg, "refresh_stages"):
                pg.refresh_stages()
            elif pg is not None and hasattr(pg, "refresh") and pg is not self:
                pg.refresh()

    def _menu(self, pos):
        r = self.table.rowAt(pos.y())
        if r < 0:
            return
        self.table.selectRow(r)
        row = self._row()
        m = QtWidgets.QMenu(self)
        for f in row[3]:
            m.addAction(nav_icon("report", T["ink2"]), f"Open {os.path.basename(f)}", lambda f=f: open_path(f))
        m.addSeparator()
        m.addAction("Open folder", self.open_folder)
        m.addAction("Open survey", lambda: self.open(row[2].path, "report"))
        m.addAction("History…", lambda: HistoryDialog(row[2], self).exec())
        m.addSeparator()
        m.addAction(self.b_sent.text(), self.toggle_sent)
        m.exec(self.table.viewport().mapToGlobal(pos))
