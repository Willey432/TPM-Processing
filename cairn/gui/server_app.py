"""TPM Processing Server: the processing PC's app. No window: a tray icon by the clock.

It runs everything the laptops and phones use, by itself from sign-in:
  * processing (NodeODM in Docker), started and kept running;
  * the projects library, the live feed and the web portal for phones and tablets (port 8765);
  * bringing finished runs into the library;
  * its own updates, from GitHub, installed when it isn't busy.
The tray menu shows how it is doing and the address for phones.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser

from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_NAME, __version__

NAME = f"{APP_NAME} Server"
PORT = 8765


def _icon() -> QtGui.QIcon:
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p = os.path.join(here, "packaging", "tpm.ico")
    return QtGui.QIcon(p) if os.path.isfile(p) else QtGui.QIcon()


def phone_addresses(port: int = PORT) -> list[tuple[str, str]]:
    """[(label, address)] to open on a phone: Tailscale (anywhere) first, then this network."""
    from ..web.server import local_addresses
    out = []
    for ip in local_addresses():
        label = "From anywhere (Tailscale)" if ip.startswith("100.") else "At the office (same Wi-Fi)"
        out.append((label, f"http://{ip}:{port}"))
    out.append(("This PC's name (same network)", f"http://{socket.gethostname()}:{port}"))
    out.sort(key=lambda x: 0 if "Tailscale" in x[0] else 1)
    return out



UPDATE_TASK = "TPM Processing Server Update"


def _run_update_task(setup: str) -> bool:
    """Install through the scheduled task the installer made (it has administrator rights, so nobody needs
    to be at the computer): the setup goes where the task looks for it. False: no such task."""
    import shutil
    import subprocess
    flags = 0x08000000                      # no console window
    try:
        if subprocess.run(["schtasks", "/Query", "/TN", UPDATE_TASK], capture_output=True,
                          creationflags=flags).returncode != 0:
            return False
        dest = os.path.join(os.path.dirname(setup), "server-setup.exe")
        if os.path.abspath(dest) != os.path.abspath(setup):
            shutil.copyfile(setup, dest)
        return subprocess.run(["schtasks", "/Run", "/TN", UPDATE_TASK], capture_output=True,
                              creationflags=flags).returncode == 0
    except OSError:
        return False

class ServerApp(QtCore.QObject):
    status_changed = QtCore.Signal()
    update_ready = QtCore.Signal(object, str)
    install_asked = QtCore.Signal()

    def __init__(self, app: QtWidgets.QApplication):
        super().__init__()
        from ..core import releases
        self.app = app
        self.srv = None
        self.web_status = "Starting…"
        self.odm_status = "Checking processing…"
        self.update_status = ""
        self.archive_status = ""
        self.pending = None                  # (info, setup) waiting for a quiet moment
        self.tray = QtWidgets.QSystemTrayIcon(_icon(), app)
        self.tray.setToolTip(NAME)
        self.menu = QtWidgets.QMenu()
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(lambda r: self.open_portal()
                                    if r == QtWidgets.QSystemTrayIcon.DoubleClick else None)
        self.status_changed.connect(self._build_menu)
        self.update_ready.connect(self._got_update)
        self.install_asked.connect(self.install_now)
        self.updater = releases.AutoUpdater("server", __version__, on_ready=lambda i, p: self.update_ready.emit(i, p),
                                            on_status=self._set_update_status)
        self._build_menu()
        self.tray.show()
        self.timer = QtCore.QTimer(self, interval=120_000, timeout=self._watch)
        self.archive_timer = QtCore.QTimer(self, interval=3 * 3600_000, timeout=self.archive_now)
        self.trash_timer = QtCore.QTimer(self, interval=3600_000, timeout=lambda: self.empty_trash(now=False))

    # ---- starting
    def start(self):
        threading.Thread(target=self._start_web, daemon=True).start()
        threading.Thread(target=self._check_odm, daemon=True).start()
        self.timer.start()
        self.archive_timer.start()
        self.trash_timer.start()
        QtCore.QTimer.singleShot(5 * 60_000, lambda: self.empty_trash(now=False))
        QtCore.QTimer.singleShot(10 * 60_000, self.archive_now)
        from ..core import archive as AR
        a = AR.load()
        self.archive_status = (f"Archive: {a.last_result}" if a.last_result else
                               "Archive: on" if a.folder else "Archive: off (no archive drive chosen)")
        if getattr(sys, "frozen", False):
            self.updater.start(first_delay=120)
        else:
            self.update_status = "Updates: this copy runs from its program folder (updated with update zips)."

    def _start_web(self):
        from ..web.server import make_server, running
        from .page_projects import library_roots, save_root
        if running(PORT):
            self.web_status = ("Another copy is already sharing the library on port 8765 (processing_server.bat "
                               "or the TPM Processing window). Close it, then Restart here.")
            self.status_changed.emit()
            return
        root = save_root()
        extra = [r for r in library_roots() if os.path.isdir(r)]
        from ..core import archive as AR
        a = AR.load()
        if AR.connected(a):
            extra.append(a.surveys_dir)                # older surveys on the archive drive: still in the library
        try:
            os.makedirs(root, exist_ok=True)
            self.srv = make_server(root, PORT, "0.0.0.0", extra)
        except OSError as exc:
            self.web_status = f"The library could not start on port {PORT}: {exc}"
            self.status_changed.emit()
            return
        self.srv.app.port = PORT
        if getattr(sys, "frozen", False):          # devices ask "check now" instead of sending zips
            self.srv.app.release_check = self.updater.check_now
            self.srv.app.release_status = lambda: self.update_status or "Checks GitHub for updates by itself."
            self.srv.app.release_info = self.release_info
            self.srv.app.release_install = self.install_asked.emit     # (from the web thread: runs on this one)
        threading.Thread(target=self.srv.serve_forever, daemon=True, name="tpm-web").start()
        threading.Thread(target=self.srv.app.surveys, kwargs={"fresh": True}, daemon=True).start()
        self.srv.app.collector().start()
        self.web_status = f"Sharing the projects in {root}"
        self.status_changed.emit()

    def _check_odm(self):
        from ..core import nodeodm_docker as ND
        try:
            self.odm_status = ND.ensure(log=lambda m: None)
        except Exception as exc:  # noqa: BLE001
            self.odm_status = str(exc)
        self.status_changed.emit()

    def _watch(self):
        threading.Thread(target=self._check_odm, daemon=True).start()
        if self.pending:
            self._install_when_quiet()

    # ---- updates
    def _set_update_status(self, text):
        self.update_status = text
        self.status_changed.emit()

    def _got_update(self, info, path):
        self.pending = (info, path)
        self.tray.showMessage(NAME, f"Version {info['version']} downloaded. It installs by itself when the "
                                    "server isn't busy (processing in Docker carries on).", _icon(), 8000)
        self._install_when_quiet()

    def _busy(self) -> str:
        return self.srv.app._busy_why() if self.srv is not None else ""

    def release_info(self) -> dict:
        """For the portal's Update pop-up: a check under way, a version waiting, an install started."""
        u = self.updater
        w = getattr(self, "_install_wait", None)
        got, total = u.got
        return {"checking": u.busy(), "state": u.state,
                "progress": round(100 * got / total) if u.checking and total else None,
                "ready": self.pending[0]["version"] if self.pending else "",
                "installing": bool(w is not None and w.isActive()),
                "busy": self._busy() if self.pending else ""}

    def install_now(self):
        """Install the downloaded version now, without waiting for the server to be free (Install Now)."""
        self._install_when_quiet(now=True)

    def _install_when_quiet(self, now=False):
        w = getattr(self, "_install_wait", None)
        if not self.pending or (w is not None and w.isActive()):
            return
        why = "" if now else self._busy()
        if why:
            self.update_status = f"Version {self.pending[0]['version']} waits until {why} finishes."
            self.status_changed.emit()
            return
        from ..core import releases
        setup = self.pending[1]
        if os.name != "nt":
            releases.run_installer(setup)
            self.quit()
            return
        # The server installer asks Windows for administrator rights first. Keep serving until it really
        # starts (its log appears once someone clicks Yes); the installer then closes this app itself.
        log = os.path.join(os.path.dirname(setup), "install.log")
        try:
            os.remove(log)
        except OSError:
            pass
        if _run_update_task(setup):
            self.update_status = f"Installing version {self.pending[0]['version']}…"
        else:                                   # installed before 0.50.2: Windows asks for Yes
            releases.run_installer(setup)
            self.update_status = (f"Version {self.pending[0]['version']} is ready: someone at this computer needs to "
                                  "click Yes on the Windows prompt to install it.")
        self._install_started = time.time()
        self.status_changed.emit()
        self._install_wait = QtCore.QTimer(self, interval=2000, timeout=lambda: self._installing(log))
        self._install_wait.start()

    def _installing(self, log):
        if os.path.exists(log):
            self._install_wait.stop()
            self.quit()
        elif time.time() - self._install_started > 15 * 60:
            self._install_wait.stop()          # nobody clicked Yes: keep running; try again at the next check
            self.update_status = (f"Version {self.pending[0]['version']} wasn't installed: nobody clicked Yes on the "
                                  "Windows prompt at this computer. Use the tray menu to install it.")
            self.status_changed.emit()

    # ---- the menu
    def _build_menu(self):
        m = self.menu
        m.clear()
        t = m.addAction(f"{NAME} {__version__}")
        t.setEnabled(False)
        for text in (self.odm_status, self.web_status, self.archive_status, self.update_status):
            if text:
                a = m.addAction(text if len(text) < 90 else text[:87] + "…")
                a.setEnabled(False)
        m.addSeparator()
        m.addAction("Open the web portal", self.open_portal)
        m.addAction("Addresses for phones and tablets…", self.show_addresses)
        m.addSeparator()
        m.addAction("Restart processing (NodeODM)", self.restart_odm)
        m.addAction("Use all of this PC for processing…", self.full_power)
        m.addAction("Projects folder…", self.pick_folder)
        m.addAction("Archive drive (older surveys and photos)…", self.archive_settings)
        m.addAction("Move to the archive now", self.archive_now)
        m.addAction("Empty deleted surveys now…", lambda: self.empty_trash(now=True))
        m.addSeparator()
        m.addAction("Check for updates now", self.updater.check_now)
        m.addAction("GitHub access token…", self.set_token)
        auto = m.addAction("Start when Windows starts")
        auto.setCheckable(True)
        auto.setChecked(startup_enabled())
        auto.toggled.connect(set_startup)
        m.addSeparator()
        m.addAction("Quit (phones and laptops lose the server)", self.quit)
        tip = f"{NAME} {__version__}\n{self.odm_status}"
        self.tray.setToolTip(tip[:120])

    def open_portal(self):
        webbrowser.open(f"http://localhost:{PORT}")

    def show_addresses(self):
        from ..core import serverhost as SH
        rows = "".join(f"<tr><td>{lab}</td><td><b>{url}</b></td></tr>" for lab, url in phone_addresses())
        tok = SH.local_token()
        QtWidgets.QMessageBox.information(
            None, NAME,
            f"<p>Open one of these in Safari (iPhone, iPad) or any browser:</p><table cellpadding=4>{rows}</table>"
            "<p>On an iPhone: Share &gt; <i>Add to Home Screen</i> makes it an app icon.</p>"
            f"<p>Laptops: Processing queue &gt; Add… with the address <b>http://&lt;address&gt;:3000</b> and the "
            f"token <b>{tok or '(start processing first)'}</b>.</p>")

    def restart_odm(self):
        from ..core import nodeodm_docker as ND
        app = self.srv.app if self.srv is not None else None
        running = [t for t in (app.server_tasks() if app else []) if t.get("status") == "processing"]
        if running and QtWidgets.QMessageBox.question(
                None, NAME, f"{running[0].get('site') or 'A survey'} is processing right now. Restarting stops it, "
                            "and it starts over from the beginning. Restart anyway?") \
                != QtWidgets.QMessageBox.StandardButton.Yes:
            return

        def go():
            try:
                self.odm_status = "Restarting processing…"
                self.status_changed.emit()
                ND.start(log=lambda m: None)
                self.odm_status = ND.ensure(log=lambda m: None)
            except Exception as exc:  # noqa: BLE001
                self.odm_status = str(exc)
            self.status_changed.emit()
        threading.Thread(target=go, daemon=True).start()

    def full_power(self):
        from ..core import fullpower
        if QtWidgets.QMessageBox.question(
                None, NAME, "Let processing use nearly all of this PC's memory and every CPU thread, and stop it "
                            "sleeping mid-run? Docker may restart once (a survey processing right now would start "
                            "again).") != QtWidgets.QMessageBox.Yes:
            return
        threading.Thread(target=lambda: fullpower.apply(restart=True, log=lambda m: None), daemon=True).start()

    def pick_folder(self):
        from .page_projects import library_roots
        from .common import settings
        cur = library_roots()[0]
        d = QtWidgets.QFileDialog.getExistingDirectory(None, "The projects folder this server shares", cur)
        if not d:
            return
        settings().setValue("library_roots", [d] + [r for r in library_roots() if r != d])
        QtWidgets.QMessageBox.information(None, NAME, "Saved. Quit and start the server again to share it.")

    # ---- the archive drive (core/archive)
    def archive_now(self):
        from ..core import archive as AR
        if self.srv is None or getattr(self, "_archiving", False):
            return
        a = AR.load()
        if not a.folder:
            return
        self._archiving = True
        self.archive_status = "Archive: moving older surveys and photos…"
        self.status_changed.emit()

        def go():
            try:
                app = self.srv.app
                if AR.connected(a):
                    app.add_root(a.surveys_dir)
                msg = AR.run_once(app.root, a, extra_roots=[r for r in app.extra_roots
                                                             if os.path.normcase(r) != os.path.normcase(a.surveys_dir)])
                app.hub_changed()
                threading.Thread(target=app.surveys, kwargs={"fresh": True}, daemon=True).start()
            except Exception as exc:  # noqa: BLE001
                msg = f"The archive round stopped: {exc}"
            self.archive_status = f"Archive: {msg}"
            self._archiving = False
            self.status_changed.emit()
        threading.Thread(target=go, daemon=True, name="tpm-archive").start()

    def _trash_roots(self) -> list[str]:
        if self.srv is None:
            return []
        roots = [self.srv.app.root] + list(self.srv.app.extra_roots)
        from ..core import archive as AR
        a = AR.load()
        if a.folder:
            roots.append(a.photos_dir)
        return roots

    def empty_trash(self, now: bool = False):
        """Surveys deleted on the computers wait 7 days in the server's trash (in case one was deleted by
        mistake), then go for good. ``now``: ask, then empty it at once."""
        from ..core import hub as H
        roots = self._trash_roots()
        if now:
            size = H.trash_size(roots)
            if not size:
                QtWidgets.QMessageBox.information(None, NAME, "Nothing deleted is waiting: the trash is empty.")
                return
            if QtWidgets.QMessageBox.question(
                    None, NAME, f"Deleted surveys take {size / 1e9:,.1f} GB on this PC. Delete them for good "
                                "now? They can't be brought back after this.") != QtWidgets.QMessageBox.Yes:
                return

        def go():
            freed = H.empty_trash(roots, keep_s=0 if now else H.TRASH_KEEP_S)
            if freed:
                self.archive_status = f"Freed {freed / 1e9:,.1f} GB of deleted surveys."
                self.status_changed.emit()
        threading.Thread(target=go, daemon=True, name="tpm-trash").start()

    def archive_settings(self):
        from ..core import archive as AR
        a = AR.load()
        d = QtWidgets.QDialog()
        d.setWindowTitle(f"{NAME}: archive drive")
        lay = QtWidgets.QFormLayout(d)
        info = QtWidgets.QLabel(
            "Older surveys and used photos move to this folder (an external drive) to keep the main drive free "
            "for processing. They stay in the library: laptops and phones still open them while the drive is "
            "connected.")
        info.setWordWrap(True)
        lay.addRow(info)
        row = QtWidgets.QHBoxLayout()
        path = QtWidgets.QLineEdit(a.folder)
        path.setReadOnly(True)
        path.setPlaceholderText("Not set: nothing is moved")
        pick = QtWidgets.QPushButton("Choose…")
        pick.clicked.connect(lambda: path.setText(QtWidgets.QFileDialog.getExistingDirectory(
            d, "Archive folder (on the external drive)", a.folder or "") or path.text()))
        off = QtWidgets.QPushButton("Turn off")
        off.clicked.connect(lambda: path.setText(""))
        row.addWidget(path, 1)
        row.addWidget(pick)
        row.addWidget(off)
        lay.addRow("Archive folder", row)
        keep = QtWidgets.QComboBox()
        for n in (1, 2, 3, 4, 6, 12):
            keep.addItem(f"The newest {n} survey{'s' if n > 1 else ''} of each site", n)
        keep.setCurrentIndex(max(0, keep.findData(a.keep)))
        lay.addRow("Keep on the main drive", keep)
        photos = QtWidgets.QPushButton()
        photos.setCheckable(True)
        photos.setChecked(a.photos)
        photos.toggled.connect(lambda on: photos.setText("On: once the point cloud is made" if on else "Off"))
        photos.toggled.emit(photos.isChecked())
        lay.addRow("Move photos", photos)
        if a.moved:
            last = "<br>".join(f"{time.strftime('%d %b %H:%M', time.localtime(t))}: {w}" for t, w in a.moved[:6])
            lay.addRow("Moved lately", QtWidgets.QLabel(last))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        lay.addRow(bb)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        a.folder, a.keep, a.photos = path.text().strip(), int(keep.currentData()), photos.isChecked()
        AR.save(a)
        if a.folder and not AR.connected(a):
            QtWidgets.QMessageBox.warning(None, NAME, "That folder can't be reached. Is the drive plugged in?")
        self.archive_status = "Archive: on" if a.folder else "Archive: off (no archive drive chosen)"
        self.status_changed.emit()
        if a.folder:
            self.archive_now()

    def set_token(self):
        from ..core import releases
        tok, ok = QtWidgets.QInputDialog.getText(
            None, NAME, "GitHub access token (read-only, for updates).\nMake one at github.com > Settings > "
                        "Developer settings > Fine-grained tokens:\nonly the TPM-Processing repository, "
                        "Contents: Read-only.", QtWidgets.QLineEdit.Password, releases.get_token())
        if ok:
            releases.set_token(tok)
            self.updater.check_now()

    def quit(self):
        self.tray.hide()
        if self.srv is not None:
            try:
                self.srv.shutdown()
            except Exception:  # noqa: BLE001
                pass
        self.app.quit()


# ---- start with Windows (a Run entry for this user)
RUN_KEY = r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run"


def _cmd() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --server-app'
    return f'"{sys.executable}" -m cairn --server-app'


def startup_enabled() -> bool:
    if sys.platform != "win32":
        return False
    s = QtCore.QSettings(RUN_KEY, QtCore.QSettings.NativeFormat)
    return bool(s.value(NAME))


def set_startup(on: bool):
    if sys.platform != "win32":
        return
    s = QtCore.QSettings(RUN_KEY, QtCore.QSettings.NativeFormat)
    if on:
        s.setValue(NAME, _cmd())
    else:
        s.remove(NAME)


def main(argv) -> int:
    from ..core import winshell
    winshell.set_process_app_id()
    app = QtWidgets.QApplication(argv)
    app.setApplicationName(NAME)
    app.setQuitOnLastWindowClosed(False)
    if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
        QtWidgets.QMessageBox.warning(None, NAME, "This PC has no notification area for the server's icon.")
    from ..web.server import running
    if running(PORT) and "--force" not in argv:
        QtWidgets.QMessageBox.information(
            None, NAME, f"{NAME} (or processing_server.bat) is already running on this PC: look for its icon "
                        "by the clock.")
        return 0
    s = ServerApp(app)
    s.start()
    return app.exec()
