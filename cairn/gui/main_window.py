"""Main window: navigation, menus, project lifecycle."""
from __future__ import annotations

import os
import threading
import sys

from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_NAME, APP_TAGLINE, PROJECT_EXT, PROJECT_EXTS, __version__, documents_folder, is_project_file, project_filter
from ..core.project import Project
from .common import (T, THEME_CHOICES, AppState, apply_theme, nav_icon, open_path, resolve_theme, run_task, settings,
                     theme_bus, theme_choice)
from .dialogs import MaterialsDialog, ProjectSettingsDialog
from .page_batch import BatchPage
from .page_work import ReportsPage, StatusPage
from .page_cutfill import CutFillPage
from .page_piles import PilesPage
from .page_process import ProcessPage
from .page_projects import ProjectsPage
from .page_qa import QAPage
from .page_report import ReportPage
from .page_timeline import TimelinePage

# side bar: (key, label, icon); a header line goes before the keys in SECTIONS
PAGES = [("status", "Status"), ("projects", "Projects"), ("process", "Photos & processing"), ("piles", "Stockpiles"),
         ("cutfill", "Cut / fill"), ("contours", "Contours"), ("report", "Report"), ("reports", "Check & export"),
         ("timeline", "Month to month"), ("batch", "Processing queue")]
SECTIONS = {"process": "SURVEY", "timeline": "OVER TIME", "batch": "WORK"}


class _PageFrame(QtWidgets.QScrollArea):
    """A page in a frame that scrolls only when the window is smaller than the page's minimum size, so on a
    small or zoomed screen nothing is drawn over anything else (Qt squeezes widgets on top of each other when
    a layout gets less room than its minimum). The page always fills the frame otherwise."""

    def __init__(self, page):
        super().__init__()
        self.setObjectName("pageframe")
        self.setWidgetResizable(False)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setStyleSheet("QScrollArea#pageframe, QScrollArea#pageframe > QWidget { background: transparent; }")
        self.setWidget(page)
        page.installEventFilter(self)

    def _fit(self):
        page = self.widget()
        m = page.minimumSizeHint().expandedTo(page.minimumSize())
        vp = self.maximumViewportSize()
        w = max(vp.width(), m.width())
        h = max(vp.height(), m.height())
        if w > vp.width():                    # a horizontal bar takes room from the height
            h = max(vp.height() - self.horizontalScrollBar().sizeHint().height(), m.height())
        if h > vp.height() and w == vp.width():
            w = max(vp.width() - self.verticalScrollBar().sizeHint().width(), m.width())
        if page.size() != QtCore.QSize(w, h):
            page.resize(w, h)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def eventFilter(self, obj, e):  # noqa: N802
        if e.type() == QtCore.QEvent.LayoutRequest:
            QtCore.QTimer.singleShot(0, self._fit)
        return False

    def sizeHint(self):  # noqa: N802
        return self.widget().sizeHint()


def _fit_page(page: QtWidgets.QWidget) -> QtWidgets.QScrollArea:
    return _PageFrame(page)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.state = AppState()
        self.resize(1440, 900)
        scr = QtGui.QGuiApplication.primaryScreen()
        if scr is not None:      # laptops: never open bigger than the screen
            g = scr.availableGeometry()
            if g.width() < 1500 or g.height() < 950:
                self.resize(min(1440, int(g.width() * 0.96)), min(900, int(g.height() * 0.92)))
                self._start_maximized = True
        root = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(root)
        hl.setContentsMargins(10, 10, 0, 10)
        hl.setSpacing(10)
        side = QtWidgets.QWidget()
        side.setObjectName("side")
        side.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        side.setFixedWidth(220)
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 6)
        sl.setSpacing(0)
        brand = QtWidgets.QLabel(APP_NAME)
        brand.setObjectName("brand")
        brand.ensurePolished()                  # (the style sheet's font) - then shrink it if the name
        bf, room = QtGui.QFont(brand.font()), side.width() - 2 * 16 - 4     # doesn't fit the sidebar
        while bf.pointSizeF() > 9 and QtGui.QFontMetrics(bf).horizontalAdvance(APP_NAME) > room:
            bf.setPointSizeF(bf.pointSizeF() - 0.5)
        if bf.pointSizeF() < brand.font().pointSizeF():
            brand.setStyleSheet(f"font-size: {bf.pointSizeF():g}pt;")
        sub = QtWidgets.QLabel(APP_TAGLINE)
        sub.setObjectName("brandsub")
        sub.setWordWrap(True)
        sl.addWidget(brand)
        sl.addWidget(sub)
        self.nav = QtWidgets.QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setIconSize(QtCore.QSize(18, 18))
        self.nav.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._nav_items = {}
        self._headers = []
        for key, label in PAGES:
            if key in SECTIONS:
                hd = QtWidgets.QListWidgetItem(SECTIONS[key])
                hd.setFlags(QtCore.Qt.NoItemFlags)
                f = hd.font()
                f.setPointSizeF(7.5)
                f.setBold(True)
                f.setLetterSpacing(QtGui.QFont.PercentageSpacing, 106)
                hd.setFont(f)
                hd.setSizeHint(QtCore.QSize(10, 32))
                self.nav.addItem(hd)
                self._headers.append(hd)
            it = QtWidgets.QListWidgetItem(label)
            self.nav.addItem(it)
            self._nav_items[key] = it
        sl.addWidget(self.nav, 1)
        self.user_btn = QtWidgets.QToolButton()
        self.user_btn.setObjectName("userbtn")
        self.user_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.user_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        um = QtWidgets.QMenu(self.user_btn)
        um.addAction("Switch user…", self.switch_user)
        um.addAction("Change password…", self.change_password)
        self.user_btn.setMenu(um)
        sl.addWidget(self.user_btn)
        self.proj_label = QtWidgets.QLabel("")
        self.proj_label.setObjectName("projlabel")
        self.proj_label.setWordWrap(True)
        sl.addWidget(self.proj_label)
        # the version, and updates: always in view (also Help › Check for updates)
        self.update_btn = QtWidgets.QToolButton()
        self.update_btn.setObjectName("updatebtn")
        self.update_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        self.update_btn.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.update_btn.setText(f"Check for updates\nVersion {__version__}")
        self.update_btn.setToolTip("Check GitHub for a newer version of " + APP_NAME)
        self.update_btn.clicked.connect(lambda: self.check_updates())
        sl.addWidget(self.update_btn)
        hl.addWidget(side)
        self.stack = QtWidgets.QStackedWidget()
        hl.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self._paint_nav()
        self._show_user()
        theme_bus().changed.connect(self._retheme)

        s = self.state
        self.pages = {
            "projects": ProjectsPage(s, self.open_survey, self._batch_library,
                                     batch=lambda: getattr(self, "pages", {}).get("batch")),
            "process": ProcessPage(s),
            "piles": PilesPage(s, library=lambda: self.pages["projects"].lib),
            "cutfill": CutFillPage(s), "report": ReportPage(s), "contours": QAPage(s),
            "timeline": TimelinePage(s, library=lambda: self.pages["projects"].lib, open_survey=self.open_survey),
            "batch": BatchPage(s, self.open_from_batch),
            "status": StatusPage(s), "reports": ReportsPage(s),
        }
        self._row_page = {}
        for key, _label in PAGES:
            self._row_page[self.nav.row(self._nav_items[key])] = self.stack.count()
            self.stack.addWidget(_fit_page(self.pages[key]))
        self.nav.currentRowChanged.connect(
            lambda r: self.stack.setCurrentIndex(self._row_page[r]) if r in self._row_page else None)

        self.status_lbl = QtWidgets.QLabel("")
        self.statusBar().addWidget(self.status_lbl, 1)
        self.units_lbl = QtWidgets.QLabel("")
        self.statusBar().addPermanentWidget(self.units_lbl)
        s.status.connect(self.status_lbl.setText)
        s.projectLoaded.connect(self._update_title)
        s.unitsChanged.connect(self._update_title)
        s.surfacesChanged.connect(self._update_title)
        self._title_timer = QtCore.QTimer(self, singleShot=True, interval=250, timeout=self._update_title)
        for sig in (s.edited, s.pilesChanged, s.imagesChanged):
            sig.connect(self._title_timer.start)       # pile and photo counts in the sidebar
        self._build_menus()
        self._prime_opengl()
        self.state.set_project(Project())
        self.nav.setCurrentRow(0)
        from .library_sync import library_sync
        sync = library_sync()
        sync.skip_fn = self._sync_skip
        sync.status.connect(self.status_lbl.setText)
        sync.synced.connect(lambda _done: self.pages["projects"].scan(force=True))
        sync.connected.connect(lambda _a: self.pages["projects"].scan(force=True))
        # the processing server's library and live feed, through its hub (core/hub): on the server it runs
        # here (and from processing_server.bat); every other computer joins it by itself
        from .hub_link import hub_link
        link = hub_link()
        link.status.connect(self.status_lbl.setText)
        link.joined.connect(lambda _r: (self.pages["projects"].scan(force=True), sync.run()))
        link.synced.connect(lambda res: self.pages["projects"].scan(force=True) if res.changed else None)
        link.start()
        self._hub = None
        QtCore.QTimer.singleShot(3000, self._start_hub)

    def _start_hub(self):
        """On the processing server (server mode, or NodeODM running on this PC): share its library and live
        feed with every other computer and phone (port 8765), unless processing_server.bat already does."""
        from .page_projects import library_roots, save_root
        from .server_panel import server_mode
        root, roots, mode = save_root(), [r for r in library_roots() if os.path.isdir(r)], server_mode()

        def run():                           # (asking Docker can take a few seconds: not on the screen's time)
            try:
                from ..core import serverhost as SH
                if not mode:
                    from ..engine import odm
                    odm.NodeOdmClient(SH.LOCAL_URL, SH.local_token(), retries=0).info()
                from ..web import server as WS
                self._hub = WS.start_background(root, extra_roots=roots)
            except Exception:  # noqa: BLE001  (not a processing server)
                self._hub = None
        threading.Thread(target=run, daemon=True).start()

    def _sync_skip(self):
        """Surveys not to copy up yet: the one open here, and any being processed."""
        out = [self.state.project.path] if self.state.project.path else []
        pr = self.pages.get("process")
        if pr is not None and getattr(pr, "_live_path", ""):
            out.append(pr._live_path)
        try:
            from ..core import batch as B
            out += [j.project_path for j in self.pages["batch"].q.jobs
                    if j.project_path and j.status in ("queued", "held") + B.ACTIVE]
        except Exception:  # noqa: BLE001
            pass
        return out

    # ------------------------------------------------------------- menus
    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&File")
        m.addAction("&New survey (add photos)", self.new_project, QtGui.QKeySequence.New)
        m.addAction("&Open project…", self.open_project, QtGui.QKeySequence.Open)
        m.addAction("&Projects", lambda: self.show_page("projects"), QtGui.QKeySequence("Ctrl+P"))
        m.addAction("Open point &cloud…", self.open_point_cloud)
        self.recent_menu = m.addMenu("Open recent")
        self._fill_recent()
        m.addSeparator()
        m.addAction("&Save", self.save_project, QtGui.QKeySequence.Save)
        m.addAction("Save &as…", self.save_project_as, QtGui.QKeySequence.SaveAs)
        m.addSeparator()
        m.addAction("Put surveys in their own site folders…", self.tidy_library)
        m.addAction("Open demo project (simulated quarry)", self.open_demo)
        m.addAction("Processing queue", lambda: self.show_page("batch"), QtGui.QKeySequence("Ctrl+B"))
        m.addSeparator()
        m.addAction("Switch user…", self.switch_user)
        m.addAction("Change password…", self.change_password)
        m.addSeparator()
        m.addAction("E&xit", self.close, QtGui.QKeySequence.Quit)
        t = mb.addMenu("&Project")
        t.addAction("Materials && densities…", self.edit_materials)
        t.addAction("Project settings && units…", self.edit_settings)
        t.addAction("Open project folder", lambda: open_path(self.state.project.folder))
        v = mb.addMenu("&View")
        tm = v.addMenu("Appearance")
        grp = QtGui.QActionGroup(self)
        cur = theme_choice()
        for key, label in THEME_CHOICES:
            a = tm.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == cur)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_theme(k))
        from .toe3d import mouse_bus
        bus = mouse_bus()
        self.act_left_pans = v.addAction("3D view: left-drag pans, right-drag turns")
        self.act_left_pans.setCheckable(True)
        self.act_left_pans.setChecked(bus.left_pans)
        self.act_left_pans.setToolTip("Off: left-drag turns the 3D view and right-drag pans it. On: the other way round.")
        self.act_left_pans.toggled.connect(bus.set_left_pans)
        bus.changed.connect(lambda on: self.act_left_pans.setChecked(on))
        h = mb.addMenu("&Help")
        h.addAction("Quick start", self.quick_start)
        h.addAction("Check for updates…", self.check_updates)
        h.addAction("GitHub access token (updates)…", self.set_update_token)
        h.addAction("About", self.about)
        self._start_updates()

    # ---- updates from GitHub (the installed app)
    _update_found = QtCore.Signal(object, str)

    def _start_updates(self):
        from ..core import releases
        from .. import __version__
        self._update_found.connect(self._offer_update)
        self.updater = releases.AutoUpdater("app", __version__,
                                            on_ready=lambda i, p: self._update_found.emit(i, p))
        if releases.installed():
            self.updater.start(first_delay=30)

    def _offer_update(self, info, path):
        """Downloaded in the background: it installs by itself when TPM Processing is closed (nothing to
        click, no browser download). The sidebar's button (or Help › Check for updates) installs it now."""
        self._pending_update = (info, path)
        self.update_btn.setText(f"⬆  Install version {info['version']}")
        self.update_btn.setToolTip(f"Version {info['version']} is downloaded: install it now, or it installs by "
                                   f"itself when you close {APP_NAME}.")
        self.update_btn.setProperty("ready", True)
        self.update_btn.style().unpolish(self.update_btn)
        self.update_btn.style().polish(self.update_btn)
        self.state.status.emit(f"Version {info['version']} is downloaded: it installs by itself when you close "
                               f"{APP_NAME}.")

    def _install_pending(self, relaunch: bool):
        from ..core import releases
        if getattr(self, "_pending_update", None):
            releases.run_installer(self._pending_update[1], relaunch=relaunch)
            self._pending_update = None
            return True
        return False

    def check_updates(self):
        """Check GitHub for a newer version now, show it coming down, and offer to install it."""
        from ..core import releases
        from .updates import UpdateDialog
        if not releases.installed():
            QtWidgets.QMessageBox.information(
                self, APP_NAME, f"This copy ({__version__}) runs from its program folder: update it with the update "
                                "zip. Installed copies (the Windows setup or the Mac app) update themselves from "
                                "GitHub.")
            return
        if not releases.get_token():
            self.set_update_token()
            if not releases.get_token():
                return
        dlg = UpdateDialog(self.updater, self, pending=getattr(self, "_pending_update", None))
        self._update_dlg = dlg                    # (kept: a download carries on if the window is closed)
        dlg.exec()
        if dlg.install_now and getattr(self, "_pending_update", None):
            self._relaunch_after_update = True
            if not self.close():
                self._relaunch_after_update = False

    def set_update_token(self):
        from ..core import releases
        tok, ok = QtWidgets.QInputDialog.getText(
            self, APP_NAME, "GitHub access token (read-only, for updates).\nMake one at github.com > Settings > "
                            "Developer settings > Fine-grained tokens:\nonly the TPM-Processing repository, "
                            "Contents: Read-only.", QtWidgets.QLineEdit.Password, releases.get_token())
        if ok:
            releases.set_token(tok)

    def _fill_recent(self):
        self.recent_menu.clear()
        for p in settings().value("recent", []) or []:
            if os.path.exists(p):
                self.recent_menu.addAction(p, lambda path=p: self.load(path))

    def _push_recent(self, path):
        s = settings()
        rec = [p for p in (s.value("recent", []) or []) if p != path]
        s.setValue("recent", [path] + rec[:9])
        self._fill_recent()

    def _show_user(self):
        from ..core.activity import current_user
        name = current_user()
        self.user_btn.setText(f"👤  {name}" if name else "👤  Sign in")
        self.user_btn.setToolTip("Signed in as " + name if name else "")

    def switch_user(self):
        from .signin import sign_in
        if sign_in(self, switching=True):
            self._show_user()
            self.state.status.emit("Signed in.")

    def change_password(self):
        from ..core.activity import current_user
        from .signin import ChangePasswordDialog
        if current_user() and ChangePasswordDialog(current_user(), self).exec():
            self.state.status.emit("Password changed.")

    def _update_title(self):
        p = self.state.project
        name = os.path.basename(p.path) if p.path else "unsaved project"
        self.setWindowTitle(f"{p.name} — {name} — {APP_NAME}")
        u = p.unit_system
        self.units_lbl.setText(f"Units: {u.length}, {u.volume}, {u.mass}  ")
        dsm = p.dsm()
        from ..core.surface import crs_label
        self.proj_label.setText(f"<b style='color:{T['nav_text']}'>{p.name}</b><br>{len(p.images)} images · "
                                f"{len(p.stockpiles)} piles<br>{crs_label(dsm.crs) if dsm else 'no surface'}")

    # ----------------------------------------------------------- lifecycle
    def _confirm_discard(self) -> bool:
        if not self.state.dirty:
            return True
        r = QtWidgets.QMessageBox.question(self, APP_NAME, "Save changes to the current project?",
                                           QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Discard |
                                           QtWidgets.QMessageBox.Cancel)
        if r == QtWidgets.QMessageBox.Save:
            return self.save_project()
        return r == QtWidgets.QMessageBox.Discard

    def _prime_opengl(self):
        """The 3D views draw with OpenGL. When the first one appears in a window that is already open,
        Qt has to rebuild the whole window for it, which on Windows looks like the program closing and
        opening again. A 1-pixel OpenGL widget from the start makes the window OpenGL-ready, so
        switching pages never rebuilds it."""
        if os.environ.get("TPM_NO_GL_PRIME"):
            return
        try:
            from PySide6.QtOpenGLWidgets import QOpenGLWidget
        except ImportError:
            return
        gl = QOpenGLWidget(self)
        gl.setFixedSize(1, 1)
        gl.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        gl.setFocusPolicy(QtCore.Qt.NoFocus)
        self.statusBar().addPermanentWidget(gl)
        self._gl_prime = gl

    def new_project(self):
        if not self._confirm_discard():
            return
        p = Project()
        p.units = settings().value("default_units", "us")
        self.state.set_project(p)
        self.show_page("process")

    def open_project(self):
        if not self._confirm_discard():
            return
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open project", "", project_filter())
        if f:
            self.load(f)

    def load(self, path):
        from ..core import editlock, libsync
        moved = libsync.synced_target(path)
        if moved:                       # this computer's old copy: the survey now lives in the shared library
            path = moved
        other = editlock.holder(path)
        if other is not None:
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, APP_NAME,
                                        f"{os.path.basename(path)} is open on {editlock.describe(other)}.", parent=self)
            box.setInformativeText("If you both change it, the last one to save wins and the other's changes are "
                                   "lost. Ask them to close it first, or open it anyway (for example if that "
                                   "computer crashed).")
            go = box.addButton("Open anyway", QtWidgets.QMessageBox.AcceptRole)
            box.addButton(QtWidgets.QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is not go:
                return
        self._fetch_from_hub(path)
        try:
            p = Project.load(path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, APP_NAME, f"Could not open project:\n{exc}")
            return
        missing = [x for x in (p.dsm_path, p.ortho_path) if x and not os.path.exists(x)]
        if not self._fetch_from_server(p):
            p.close()
            return
        self.state.set_project(p)
        self._push_recent(os.path.abspath(path))
        self.show_page("piles" if p.stockpiles or p.dsm_path else "process")
        if missing:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "These files were not found (moved?):\n" + "\n".join(missing))

    def _fetch_from_hub(self, path) -> bool:
        """A survey in this computer's copy of the server's library: bring its surfaces, photo map and
        point cloud down first (only what changed). Opens with what is here when the server can't be
        reached or the user doesn't wait."""
        from .common import Worker
        from .hub_link import hub_link
        link = hub_link()
        if link.client is None or not link.folder_of(path):
            return True
        name = os.path.splitext(os.path.basename(path))[0]
        dlg = QtWidgets.QProgressDialog(f"Getting {name} from {link.name or 'the server'}…", "Open without them",
                                        0, 100, self)
        dlg.setWindowTitle("Projects library")
        dlg.setWindowModality(QtCore.Qt.WindowModal)
        dlg.setMinimumDuration(400)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)
        res = {}
        w = Worker(lambda progress: link.fetch(path, progress, lambda: w.cancelled), self)
        w.progress.connect(lambda v, t: (dlg.setValue(max(0, min(100, v))), dlg.setLabelText(
            f"Getting {name} from {link.name or 'the server'}…\n{os.path.basename(t)}")))
        w.done.connect(lambda r: res.setdefault("res", r))
        w.failed.connect(lambda msg: res.setdefault("err", msg))
        w.finished.connect(dlg.reset)
        loop = QtCore.QEventLoop()
        dlg.canceled.connect(lambda: (w.cancel(), loop.quit()))     # (a server that is slow to answer)
        w.start()
        w.finished.connect(loop.quit)
        if w.isRunning():
            loop.exec()
        dlg.close()
        r = res.get("res")
        err = res.get("err") or (r.errors[0] if r is not None and r.errors else "")
        if err and "cancel" not in err.lower():
            self.state.status.emit(f"Some of {name}'s files couldn't be brought from {link.name or 'the server'} "
                                   f"({err[:160]}); opened with what this computer has.")
        if r is not None and r.conflicts:
            self.state.status.emit(f"{name} was changed on another computer too: its version is open, this "
                                   "computer's is kept in the library's .tpm-conflicts folder.")
        return True

    def _fetch_from_server(self, p) -> bool:
        """A survey in the shared library: bring its point cloud and surfaces to this computer first (only
        what changed since last time). False if the user stopped it."""
        from ..core import remotecache as RC
        from .common import Worker
        files = RC.survey_files(p)
        todo = RC.to_fetch(files)
        if not todo:
            return True
        size = sum(s_ for _f, s_ in todo)
        dlg = QtWidgets.QProgressDialog(f"Getting {p.name} from the server ({RC.human(size)})…", "Open without them",
                                        0, 100, self)
        dlg.setWindowTitle("Shared library")
        dlg.setWindowModality(QtCore.Qt.WindowModal)
        dlg.setMinimumDuration(300)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)
        res = {}
        w = Worker(lambda progress: RC.fetch_all(files, progress, lambda: w.cancelled), self)
        w.progress.connect(lambda v, t: (dlg.setValue(max(0, min(100, v))), dlg.setLabelText(
            f"Getting {p.name} from the server…\n{t}")))
        w.done.connect(lambda _n: res.setdefault("ok", True))
        w.failed.connect(lambda msg: res.setdefault("err", msg))
        w.finished.connect(dlg.reset)
        dlg.canceled.connect(lambda: (w.cancel(), RC.SKIP.update(os.path.normcase(os.path.abspath(f))
                                                                for f, _s in todo)))
        w.start()
        loop = QtCore.QEventLoop()
        w.finished.connect(loop.quit)
        if w.isRunning():
            loop.exec()
        dlg.close()
        if "err" in res and "cancel" not in res["err"].lower():
            QtWidgets.QMessageBox.warning(self, "Shared library", "Some files couldn't be brought from the server; "
                                          f"they are read from it directly.\n\n{res['err'][:300]}")
        return True

    def save_project(self) -> bool:
        p = self.state.project
        if not p.path:
            cust, site = p.report.customer.strip(), p.report.site.strip()
            if not (cust and site):
                return self.save_project_as()
            # filed by itself: <library>/<Customer>/<Site>/<Section>/<date>/<Site> <date>.tpm
            from ..core import library as L
            from .page_projects import save_root
            try:
                L.add_site(save_root(), cust, site)
            except OSError:
                return self.save_project_as()
            path = self.pages["projects"].default_save_path(p)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            p.path = os.path.abspath(path)
        if self.state.changed_on_disk():
            r = QtWidgets.QMessageBox.warning(
                self, APP_NAME, f"{os.path.basename(self.state.project.path)} was changed by something else since "
                "you opened it (for example the batch queue brought in processing results).\n\nSave your version "
                "over it? (Cancel, then reopen the survey, to see the other version.)",
                QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Cancel, QtWidgets.QMessageBox.Cancel)
            if r != QtWidgets.QMessageBox.Save:
                return False
        try:
            if self.state.dirty:
                from ..core import activity
                activity.log(self.state.project, activity.EDITED)      # who last changed it, and when
            self.state.project.save()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, APP_NAME, f"Save failed:\n{exc}")
            return False
        self._refile_open_survey()
        self.state.note_disk()
        from ..core import editlock
        editlock.acquire(self.state.project.path)
        self.state.dirty = False
        self._push_recent(self.state.project.path)
        self.state.status.emit(f"Saved {self.state.project.path}")
        self._update_title()
        self.pages["projects"].note_saved(self.state.project.path)
        from .hub_link import hub_link
        hub_link().kick()                 # every other computer gets it within seconds
        return True

    def _refile_open_survey(self):
        """A survey whose customer or site was changed after it was saved (or that was saved into another
        site's folder) moves into its own site's folder, so it never shares a folder and its files with
        another site's survey."""
        from ..core import editlock, library as L
        p = self.state.project
        roots = self.pages["projects"]._roots()
        try:
            if not L.misfiled_target(L.read_survey(p.path), roots):
                return
            old = p.path
            editlock.release(old)
            p.close()                                  # let go of its surfaces (Windows can't move open files)
            new = L.refile(old, roots)
        except Exception as exc:  # noqa: BLE001
            self.state.status.emit(f"Saved, but could not move it into its site's folder: {exc}")
            return
        if new == old:
            return
        if getattr(self, "_closing", False):
            p.path = new
        else:
            self.state.dirty = False
            self.load(new)                             # everything open now reads the moved files
        self.state.status.emit(f"Moved into its site's folder: {os.path.dirname(new)}")
        self.pages["projects"].scan()

    def tidy_library(self):
        """Move every survey that sits in another customer's or site's folder into its own."""
        from ..core import editlock, library as L
        page = self.pages["projects"]
        roots = page._roots()
        cur = os.path.normcase(os.path.abspath(self.state.project.path)) if self.state.project.path else ""
        wrong = [s_ for s_ in page.lib.surveys if L.misfiled_target(s_, roots)]
        if not wrong:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Every survey is already in its own site's folder.")
            return
        rows = "".join(f"<li><b>{s_.customer} › {s_.site}</b> ({s_.date}) is in "
                       f"<i>{os.path.relpath(s_.folder, L._root_of(s_.path, roots))}</i></li>" for s_ in wrong[:30])
        more = f"<p>…and {len(wrong) - 30} more.</p>" if len(wrong) > 30 else ""
        if QtWidgets.QMessageBox.question(
                self, APP_NAME, f"<p>{len(wrong)} survey{'s' * (len(wrong) != 1)} sit in another site's folder:"
                                f"</p><ul>{rows}</ul>{more}<p>Move each into its own site's folder? A survey that "
                                "shares its folder with another one gets its own copy of its surface, photo map "
                                "and point cloud; photos stay where they are.</p>") != QtWidgets.QMessageBox.Yes:
            return
        if cur and any(os.path.normcase(s_.path) == cur for s_ in wrong):
            if self.state.dirty and not self.save_project():
                return
        done, skipped = 0, []
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            for s_ in wrong:
                if os.path.normcase(s_.path) == cur:
                    self._refile_open_survey()
                    done += 1
                    continue
                who = editlock.holder(s_.path)
                if who:
                    skipped.append(f"{s_.site} ({s_.date}): open on {editlock.describe(who)}")
                    continue
                try:
                    L.refile(s_.path, roots)
                    done += 1
                except Exception as exc:  # noqa: BLE001
                    skipped.append(f"{s_.site} ({s_.date}): {exc}")
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        page.scan()
        from .hub_link import hub_link
        hub_link().kick()
        msg = f"Moved {done} survey{'s' * (done != 1)} into {'their' if done != 1 else 'its'} site's folder."
        if skipped:
            msg += "\n\nLeft where they are:\n" + "\n".join(skipped)
        QtWidgets.QMessageBox.information(self, APP_NAME, msg)

    def save_project_as(self) -> bool:
        p = self.state.project
        start = p.path or self.pages["projects"].default_save_path(p)
        if not p.path:
            os.makedirs(os.path.dirname(start), exist_ok=True)
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save project", start, project_filter())
        if not f:
            return False
        if not is_project_file(f):
            f += PROJECT_EXT
        p.path = os.path.abspath(f)
        return self.save_project()

    def set_theme(self, key):
        """Dark / Light / Follow Windows - switches at once, nothing restarts."""
        settings().setValue("appearance", key)
        settings().sync()
        apply_theme(QtWidgets.QApplication.instance(), resolve_theme(key))

    def _paint_nav(self):
        for key, it in self._nav_items.items():
            ic = nav_icon(key, T["ink2"])
            ic.addPixmap(nav_icon(key, "#ffffff").pixmap(40, 40), QtGui.QIcon.Selected)
            it.setIcon(ic)
        for hd in self._headers:
            hd.setForeground(QtGui.QColor(T["nav_muted"]))

    def _retheme(self):
        self._paint_nav()
        self._update_title()

    def show_page(self, key):
        idx = self.stack.indexOf(self.pages[key].parentWidget().parentWidget())     # (its scroll frame)
        for r, i in self._row_page.items():
            if i == idx:
                self.nav.setCurrentRow(r)

    def open_from_batch(self, path):
        if self._confirm_discard():
            self.load(path)

    def open_survey(self, path, page=None, view3d=False, cloud=False):
        """Open a survey from the Projects page (unless it is already open)."""
        cur = self.state.project.path
        same = cur and os.path.normcase(os.path.abspath(cur)) == os.path.normcase(os.path.abspath(path))
        if not same:
            if not self._confirm_discard():
                return
            self.load(path)
            now = self.state.project.path
            if not now or os.path.normcase(now) != os.path.normcase(os.path.abspath(path)):
                return                      # could not be opened
        if page:
            self.show_page(page)
        elif same:
            self.show_page("piles" if self.state.project.stockpiles or self.state.project.dsm_path else "process")
        if view3d or cloud:
            piles = self.pages["piles"]
            piles.show_view("3d" if piles._view_key() == "3d" else "both", cloud=cloud)

    def open_point_cloud(self):
        """A point cloud made before (by TPM Processing, ODM, Pix4D, DJI Terra…), shown in 3D on the Stockpiles page.

        A survey without a surface yet takes it (its surface is built from the cloud);
        otherwise it starts a new survey, filed in the library like any other."""
        from .page_piles import CLOUD_FILTER
        p = self.state.project
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open point cloud", p.folder if p.path else "",
                                                     CLOUD_FILTER)
        if not f:
            return
        has_surface = bool(p.dsm_path and os.path.exists(p.dsm_path))
        if has_surface:
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, "Open point cloud",
                                        f"<b>{os.path.basename(f)}</b><br><br>The open survey "
                                        f"({p.name}) already has a surface. Start a new survey from this point "
                                        "cloud (filed under its customer and site), or view it with the open "
                                        "survey?", parent=self)
            new = box.addButton("New survey…", QtWidgets.QMessageBox.AcceptRole)
            here = box.addButton("View with this survey", QtWidgets.QMessageBox.ActionRole)
            box.addButton(QtWidgets.QMessageBox.Cancel)
            box.setDefaultButton(new)
            box.exec()
            if box.clickedButton() is new:
                self.show_page("projects")
                self.pages["projects"].new_survey(results=f)
                return
            if box.clickedButton() is not here:
                return
        self.show_page("piles")
        self.pages["piles"].load_point_cloud(f)

    def send_open_to_server(self):
        """Process the open survey's photos on a processing server (batch queue)."""
        p = self.state.project
        if not p.images:
            QtWidgets.QMessageBox.information(self, "Process on a server", "Add the flight's photos on the Photos & "
                                                                           "processing page first.")
            return
        if (not p.path or self.state.dirty) and not self.save_project():
            return
        self.pages["projects"].send_to_server(p.path)

    def _batch_library(self):
        """The batch queue's output folder is part of the survey library too."""
        b = getattr(self, "pages", {}).get("batch")
        return [b.q.settings.output_root] if b is not None and b.q.settings.output_root else []

    def open_demo(self):
        if not self._confirm_discard():
            return
        dest = documents_folder("Demo")
        path = next((q for q in (os.path.join(dest, "Demo Quarry" + e) for e in PROJECT_EXTS) if os.path.exists(q)),
                    os.path.join(dest, "Demo Quarry" + PROJECT_EXT))
        if os.path.exists(path):
            self.load(path)
            return

        def job(progress):
            from ..demo import make_demo
            progress(10, "Building a simulated quarry (about 20 seconds)…")
            return make_demo(dest)

        run_task(self, job, self.load, "Demo project")

    def edit_materials(self):
        d = MaterialsDialog(self.state.project, self)
        if d.exec() == QtWidgets.QDialog.Accepted:
            d.apply()
            self.state.mark_dirty()
            self.state.pilesChanged.emit()

    def edit_settings(self):
        d = ProjectSettingsDialog(self.state.project, self)
        if d.exec() == QtWidgets.QDialog.Accepted:
            recompute = d.apply()
            self.state.mark_dirty()
            self.state.unitsChanged.emit()
            self._update_title()
            if recompute:
                self.pages["piles"].compute_all()

    def quick_start(self):
        QtWidgets.QMessageBox.information(self, "Quick start", (
            "Projects - every survey by customer, site and month. New survey… files it as "
            "Customer \\ Site \\ date and links it to the site's previous survey.\n"
            "1. Photos & processing - drag in the photos from your RTK flight, check the flight path and RTK "
            "fix rate, set the survey date (it decides the report month), add ground control points if you have "
            "them (they are found in the photos for you), pick the quality and where to process - this computer "
            "or a server, with how busy each one is and when it would finish - then press Start. "
            "Or import an existing DSM / point cloud.\n"
            "3. Stockpiles - 2D map and 3D view side by side. Find this month's piles from last survey's, "
            "auto-detect, or draw each toe (D) on the map or in 3D; set the material; see what changed.\n"
            "4. Cut / fill - compare against a design LandXML, a flat grade, or last month's survey.\n"
            "5. Report - fill in the customer details and export CSV / Excel / PDF / PNG.\n"
            "6. Check & export - checkpoint accuracy, contour maps and CAD/GIS boundaries.\n"
            "Month to month - two months of a site laid over each other in 3D; slide the split between them.\n"
            f"View → Appearance - Dark, Light or {THEME_CHOICES[2][1]}.\n\n"
            "Try File → Open demo project to explore with simulated data."))

    def about(self):
        QtWidgets.QMessageBox.about(self, f"About {APP_NAME}", (
            f"<b>{APP_NAME}</b> {__version__}<br>{APP_TAGLINE}<br><br>"
            "Photogrammetry engine: OpenDroneMap (AGPL-3.0), run as a separate program.<br>"
            "Built with Qt for Python (LGPL), NumPy, SciPy, GDAL/rasterio, PROJ, shapely, "
            "matplotlib, pyqtgraph, laspy, ReportLab and openpyxl. Typeface: Inter (SIL Open Font License)."))

    def closeEvent(self, ev):
        self._closing = True
        try:
            self._close_event(ev)
        finally:
            self._closing = False

    def _close_event(self, ev):
        proc = self.pages["process"]
        if proc.is_processing():
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setIcon(QtWidgets.QMessageBox.Question)
            box.setText("Processing is still running.")
            box.setInformativeText(f"It can carry on in the background while {APP_NAME} is closed. Open this project "
                                   f"again later and {APP_NAME} picks it up (or loads the results if it has finished).")
            keep = box.addButton("Keep processing", QtWidgets.QMessageBox.AcceptRole)
            stop = box.addButton("Stop processing", QtWidgets.QMessageBox.DestructiveRole)
            box.addButton(QtWidgets.QMessageBox.Cancel)
            box.setDefaultButton(keep)
            box.exec()
            if box.clickedButton() is stop:
                proc.stop_processing()
            elif box.clickedButton() is keep:
                if proc.engine.currentData() == "docker" or proc._attached:
                    proc.detach()
                else:   # a native run is a child of TPM Processing and cannot outlive it
                    QtWidgets.QMessageBox.information(self, APP_NAME, f"This engine stops when {APP_NAME} closes. "
                                                      "It carries on from the last finished stage next time.")
                    proc.detach()
            else:
                ev.ignore()
                return
        if self._save_before_closing():
            from ..core import editlock
            editlock.release(self.state.project.path)
            self.state.project.close()
            self.pages["batch"].shutdown()
            self._install_pending(relaunch=getattr(self, "_relaunch_after_update", False))
            ev.accept()
        else:
            ev.ignore()

    def _save_before_closing(self) -> bool:
        """Closing saves the survey by itself (into the projects folder: on the server when it's shared
        from there), so every computer sees the changes. Asks only for a survey that has nowhere to go yet."""
        p = self.state.project
        if not self.state.dirty:
            return True
        if p.path or (p.report.customer.strip() and p.report.site.strip()):
            self.state.status.emit("Saving before closing…")
            if self.save_project():
                return True
        return self._confirm_discard()


def cli(argv) -> int | None:
    """Headless commands (also work in the frozen .exe, "TPM Processing.exe --report …"):
         python -m cairn --report <project file> <output folder>   recompute piles + write CSV/XLSX/PDF/PNG
         python -m cairn --demo <folder>                           build the simulated demo project
         python -m cairn --batch [queue.json]                      run the batch queue until it is empty
                                                                   (default: Documents/TPM Processing Batch/queue.json)
         python -m cairn --web [--root <projects folder>] [--port 8765] [--background]
                                                                   serve the projects to the other computers
                                                                   (library, live feed), phones and tablets
         python -m cairn --self-test                               check a built copy works (no screen needed)
         python -m cairn --full-power [--restart-docker]           let the processing server use all of this PC
                                                                   (exit code 3: Docker must restart to take it)
    Returns an exit code, or None when no CLI command was given."""
    if len(argv) >= 2 and argv[1] in ("--help", "-h"):
        print(f"{APP_NAME} {__version__}\n" + cli.__doc__)
        return 0
    if len(argv) >= 4 and argv[1] == "--report":
        from ..core.reports import export_stockpile_report
        p = Project.load(argv[2])
        p.apply_results(p.compute_piles(list(p.stockpiles)))
        for f in export_stockpile_report(p, argv[3]):
            print(f)
        p.save()
        p.close()
        return 0
    if len(argv) >= 2 and argv[1] == "--fix-shortcuts":
        from ..core import winshell
        winshell.fix_shortcuts()
        return 0
    if len(argv) >= 2 and argv[1] == "--full-power":
        from ..core import fullpower
        return fullpower.apply(restart="--restart-docker" in argv[2:])
    if len(argv) >= 2 and argv[1] == "--batch":
        from ..core.batch import BatchQueue, BatchRunner
        path = argv[2] if len(argv) >= 3 else os.path.join(documents_folder("Batch"), "queue.json")
        q = BatchQueue.load(path)
        if not any(n.enabled for n in q.nodes):
            print(f"No processing servers in {path}. Add one on the Processing queue page.")
            return 1
        BatchRunner(q).run_until_idle()
        for j in q.jobs:
            print(f"{j.status_label:18} {j.site:30} {j.summary or j.message}")
        return 0
    if len(argv) >= 2 and argv[1] == "--web":
        from ..web.server import serve
        args = argv[2:]

        def opt(name, default):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        root = opt("--root", "")
        extra = []
        if not root:
            from .page_projects import library_roots, save_root
            root = save_root()
            extra = [r for r in library_roots() if os.path.isdir(r)]     # every library folder of this PC
        serve(root, int(opt("--port", "8765")), quiet="--background" in args, extra_roots=extra)
        return 0
    if len(argv) >= 3 and argv[1] == "--demo":
        from ..demo import make_demo
        print(make_demo(argv[2]))
        return 0
    if len(argv) >= 2 and argv[1] == "--self-test":
        return self_test()
    return None


def self_test() -> int:
    """Check a built copy works end to end, without a screen: the demo survey (surfaces and coordinates),
    its volumes and report (PDF, spreadsheet), and the main window opening it. Exit code 0 = all good."""
    import tempfile
    import traceback
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        with tempfile.TemporaryDirectory() as d:
            from ..core.reports import export_stockpile_report
            from ..demo import make_demo
            path = make_demo(os.path.join(d, "demo"))
            p = Project.load(path)
            p.apply_results(p.compute_piles(list(p.stockpiles)))
            files = export_stockpile_report(p, os.path.join(d, "report"))
            p.close()
            assert any(f.lower().endswith(".pdf") for f in files), files
            import laspy  # noqa: F401
            import pyproj
            pyproj.Transformer.from_crs(4326, 32615, always_xy=True).transform(-95.0, 30.0)
            app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([APP_NAME])
            apply_theme(app)
            w = MainWindow()
            w.load(path)
            for _ in range(20):
                app.processEvents()
            ok = w.state.project.path == os.path.abspath(path)
            w.state.dirty = False
            w.close()
            app.processEvents()
        print(f"{APP_NAME} {__version__}: self-test " + ("passed" if ok else "FAILED (the survey didn't open)"))
        return 0 if ok else 1
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print(f"{APP_NAME} {__version__}: self-test FAILED")
        return 1


def _bring_forward(app):
    """Someone opened TPM Processing again: show the window that is already open."""
    for w in app.topLevelWidgets():
        if isinstance(w, MainWindow):
            if w.isMinimized():
                w.showNormal()
            w.raise_()
            w.activateWindow()
            return


def _only_copy(app) -> bool:
    """One TPM Processing at a time on this computer (for this Windows user): two copies, for example
    from two folders, save the same processing queue over each other and fail each other's surveys."""
    from PySide6 import QtNetwork
    import getpass
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    name = f"tpm-processing-{user}"
    probe = QtNetwork.QLocalSocket()
    probe.connectToServer(name)
    if probe.waitForConnected(300):
        # already open (or still starting: opened twice): bring that one to the front, quietly
        probe.write(b"show\n")
        probe.flush()
        probe.waitForBytesWritten(500)
        probe.disconnectFromServer()
        return False
    QtNetwork.QLocalServer.removeServer(name)           # (left over from a copy that crashed)
    srv = QtNetwork.QLocalServer(app)
    srv.listen(name)

    def knocked():
        c = srv.nextPendingConnection()
        if c is None:
            return
        c.readyRead.connect(lambda: _bring_forward(app))
        c.disconnected.connect(c.deleteLater)
    srv.newConnection.connect(knocked)
    app._only_copy = srv
    return True


def main(argv=None):
    argv = argv if argv is not None else sys.argv
    if "--server-app" in argv[1:]:
        from .server_app import main as server_main
        return server_main(argv)
    code = cli(argv)
    if code is not None:
        return code
    if hasattr(QtCore.Qt, "HighDpiScaleFactorRoundingPolicy"):
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_ShareOpenGLContexts)   # one GL context for all 3D views
    from ..core import winshell
    winshell.set_process_app_id()            # the taskbar shows TPM Processing (its icon), not Python
    app = QtWidgets.QApplication(argv)
    app.setApplicationName(APP_NAME)
    ico = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "packaging", "tpm.ico")
    if os.path.isfile(ico):                 # the taskbar and title bar show TPM Processing's own icon
        app.setWindowIcon(QtGui.QIcon(ico))
    apply_theme(app)
    if sys.platform == "darwin":
        app._file_opener = _FileOpener(app)
    if not _only_copy(app):
        return 0
    import threading
    threading.Thread(target=winshell.fix_shortcuts, daemon=True).start()
    from .signin import sign_in
    if not sign_in():
        return 0
    w = MainWindow()
    if getattr(w, "_start_maximized", False):
        w.showMaximized()
    else:
        w.show()
    if len(argv) > 1 and is_project_file(argv[1]) and os.path.exists(argv[1]):
        w.load(argv[1])
    opener = getattr(app, "_file_opener", None)
    if opener is not None:                  # a Mac: a survey double-clicked in the Finder
        opener.window = w
        for f in opener.pending:
            w.open_survey(f)
        opener.pending.clear()
    return app.exec()


class _FileOpener(QtCore.QObject):
    """macOS hands a double-clicked .tpm to the running app as an event (not on the command line)."""

    def __init__(self, app):
        super().__init__(app)
        self.window = None
        self.pending: list[str] = []
        app.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.FileOpen:
            f = ev.file()
            if f and is_project_file(f) and os.path.exists(f):
                if self.window is None:
                    self.pending.append(f)
                else:
                    self.window.open_survey(f)
                    self.window.raise_()
                    self.window.activateWindow()
            return True
        return False
