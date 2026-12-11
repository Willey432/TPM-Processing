"""Keeps this computer's surveys in the shared library (core/libsync) and sets the library up.

* LibrarySync: in the background, every few minutes (and when asked), copies surveys that are only in this
  computer's own projects folder up to the shared library on the server.
* SharedLibraryDialog: the Projects folder dialog: share this computer's folder (on the server), or use
  the server's library (on every other computer), with the server's Windows sign-in saved if it asks."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading

from PySide6 import QtCore, QtWidgets

from ..core import libsync as LSY
from ..core import remotecache as RC
from ..core import serverhost as SH
from .common import STATUS, T, fit_wrapped, muted, settings

SHARE_NAME = "TPM Projects"
SYNC_MS = 3 * 60 * 1000
FIND_MS = 5 * 60 * 1000


def shared_library() -> str:
    return str(settings().value("shared_library", "") or "")


def set_shared_library(path: str):
    settings().setValue("shared_library", path or "")


def reachable(path: str) -> bool:
    try:
        return bool(path) and os.path.isdir(path)
    except OSError:
        return False


class LibrarySync(QtCore.QObject):
    """Copies this computer's own surveys up to the shared library, in a background thread."""
    status = QtCore.Signal(str)
    synced = QtCore.Signal(list)          # project files now in the library
    connected = QtCore.Signal(str)        # joined the server's library by itself (its address)
    _done = QtCore.Signal(object)
    _found = QtCore.Signal(str)

    def __init__(self, roots_fn, skip_fn=lambda: (), parent=None):
        super().__init__(parent)
        self.roots_fn, self.skip_fn = roots_fn, skip_fn
        self.busy = False
        self.last = ""                    # what the last run did, for the dialog
        self._done.connect(self._finish)
        self._found.connect(self._join)
        self._looking = False
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.run)
        self.timer.start(SYNC_MS)
        QtCore.QTimer.singleShot(4000, self.run)
        # a computer that hasn't joined the server's library yet looks for it by itself (the processing
        # servers in its queue), at start and every few minutes until it finds it
        self.find_timer = QtCore.QTimer(self)
        self.find_timer.timeout.connect(self.auto_connect)
        self.find_timer.start(FIND_MS)
        QtCore.QTimer.singleShot(2500, self.auto_connect)

    def auto_connect(self, addresses=None):
        r"""Not the server and no shared library yet: join \\<server>\TPM Projects if it can be reached."""
        if self._looking or shared_library():
            return
        try:
            from .server_panel import server_mode
            if server_mode():
                return                      # the server holds the library itself
        except Exception:  # noqa: BLE001
            pass
        cands = list(addresses) if addresses is not None else guess_addresses()
        if not cands:
            return
        self._looking = True

        def look():
            hit = ""
            for a in cands:
                if reachable(a):
                    hit = a
                    break
            self._found.emit(hit)
        threading.Thread(target=look, daemon=True).start()

    def _join(self, address):
        self._looking = False
        if not address or shared_library():
            return
        from .page_projects import library_roots, set_library_roots
        set_shared_library(address)
        roots = library_roots()
        set_library_roots([address] + [r for r in roots if not _same(r, address)])
        self.last = (f"Joined the shared library on the processing server ({address}): new surveys are saved "
                     "there and this computer's own surveys are being copied up, so every computer has them.")
        self.status.emit(self.last)
        self.connected.emit(address)
        self.run()

    def run(self):
        shared = shared_library()
        if self.busy or not shared:
            return
        others = [r for r in self.roots_fn() if r and os.path.normcase(os.path.abspath(r)) !=
                  os.path.normcase(os.path.abspath(shared))]
        if not others:
            return
        self.busy = True
        skip = list(self.skip_fn())

        def work():
            done, err = [], ""
            try:
                if not reachable(shared):
                    self._done.emit(([], "offline"))
                    return
                for root in others:
                    LSY.places(root, shared)
                    todo = LSY.pending(root, shared, skip)
                    for k, item in enumerate(todo):
                        self.status.emit(f"Copying {item.rel} to the shared library ({k + 1} of {len(todo)})…")
                        try:
                            done.append(LSY.copy_up(item, root, shared))
                        except Exception as exc:  # noqa: BLE001
                            err = f"{item.rel}: {exc}"
            except Exception as exc:  # noqa: BLE001
                err = str(exc)
            self._done.emit((done, err))

        threading.Thread(target=work, daemon=True).start()

    def _finish(self, res):
        self.busy = False
        done, err = res
        if err == "offline":
            self.last = "The shared library can't be reached right now; new surveys are kept on this computer " \
                        "and go up when it can."
            return
        if done:
            self.last = f"Copied {len(done)} survey(s) from this computer to the shared library."
            self.status.emit(self.last)
            self.synced.emit(done)
        if err:
            self.last = f"Couldn't copy {err}"
            self.status.emit(self.last)


_sync: LibrarySync | None = None


def library_sync() -> LibrarySync:
    global _sync
    if _sync is None:
        from .page_projects import library_roots
        _sync = LibrarySync(library_roots)
    return _sync


# ------------------------------------------------------------------ setting it up
def share_folder(folder: str) -> bool:
    """Run processing_server.bat projects "<folder>" as administrator (Windows asks first)."""
    bat = SH.server_script()
    if not bat or sys.platform != "win32":
        return False
    import ctypes
    args = f'/k ""{bat}" projects "{folder}""'
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", args, os.path.dirname(bat), 1) > 32


def save_sign_in(host: str, user: str, password: str) -> str:
    """Store the server's Windows sign-in for this computer (Windows Credential Manager); '' if fine."""
    if sys.platform != "win32":
        return "Only on Windows."
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(["cmdkey", f"/add:{host}", f"/user:{user}", f"/pass:{password}"],
                           capture_output=True, text=True, timeout=15, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    return "" if r.returncode == 0 else (r.stdout or r.stderr or "cmdkey failed").strip()


def share_host(address: str) -> str:
    a = address.strip().lstrip("\\/")
    return a.split("\\")[0].split("/")[0]


def guess_addresses() -> list[str]:
    """\\\\server\\TPM Projects for each processing server in the queue (its name or Tailscale address)."""
    out = []
    try:
        from ..core import batch as B
        from .page_batch import default_queue_path
        q = B.BatchQueue.load(settings().value("batch_queue", default_queue_path()))
        for n in q.nodes:
            host = n.url.split("://", 1)[-1].split("/")[0].split(":")[0]
            if host and host not in ("localhost", "127.0.0.1"):
                a = f"\\\\{host}\\{SHARE_NAME}"
                if a not in out:
                    out.append(a)
    except Exception:  # noqa: BLE001
        pass
    return out


class SharedLibraryDialog(QtWidgets.QDialog):
    """Projects folder: one library on the server for every computer."""

    _tested = QtCore.Signal(str, str)      # (address, error or "")
    _checked = QtCore.Signal(object)

    def check_hub(self):
        """Ask each processing server this computer knows for its library, and say what is wrong."""
        from .hub_link import check, hub_link
        self.btn_check.setEnabled(False)
        self.hub_msg.setText("Checking…")
        threading.Thread(target=lambda: self._checked.emit(check()), daemon=True).start()
        hub_link().retry()

    def _show_check(self, rows):
        self.btn_check.setEnabled(True)
        if not rows:
            self.hub_msg.setText("No processing server is set up on this computer: add it on the Processing queue "
                                 "page (＋ Server), with the address and token processing_server.bat shows.")
            return
        lines = []
        for name, base, ok, text in rows:
            mark = f"<span style='color:{STATUS['good']}'>✓</span>" if ok else \
                f"<span style='color:{STATUS['critical']}'>✗</span>"
            lines.append(f"{mark} <b>{name}</b> ({base}): {text}")
        if any(ok for _n, _b, ok, _t in rows):
            lines.append("This computer joins that library by itself within a minute; its surveys then show "
                         "in Projects.")
        self.hub_msg.setText("<br>".join(lines))

    def __init__(self, roots, server_mode: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Projects library")
        self.setMinimumWidth(640)
        self.roots = list(roots)
        self.chosen = ""
        self._tested.connect(self._test_done)
        self._checked.connect(self._show_check)
        lay = QtWidgets.QVBoxLayout(self)
        shared = shared_library()
        cur = self.roots[0] if self.roots else ""
        from ..core import hub as H
        from .hub_link import hub_link
        link = hub_link()
        if shared and _same(cur, shared) and H.is_mirror(shared):
            head = muted(f"This computer uses the <b>library on {link.name or 'the processing server'}</b>: every "
                         "survey on it shows in Projects, and what is saved here goes up to it by itself. Surfaces "
                         "and point clouds come down when a survey is opened.")
        else:
            where = ("the <b>shared library</b>, so every computer has them" if shared and _same(cur, shared)
                     else "a folder on <b>this computer only</b>")
            head = muted(f"New surveys are saved in <b>{cur}</b>, {where}.")
        fit_wrapped(head)
        lay.addWidget(head)
        if not server_mode:
            self.hub_msg = muted(link.last)
            fit_wrapped(self.hub_msg)
            self.hub_msg.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            lay.addWidget(self.hub_msg)
            row = QtWidgets.QHBoxLayout()
            self.btn_check = QtWidgets.QPushButton("Check the connection to the server's library")
            self.btn_check.clicked.connect(self.check_hub)
            row.addWidget(self.btn_check)
            row.addStretch(1)
            lay.addLayout(row)

        if server_mode:
            g = QtWidgets.QGroupBox("This computer is the processing server: its library is every computer's")
            gl = QtWidgets.QVBoxLayout(g)
            t = muted("Every other computer with this server in its processing queue uses this library by itself "
                      "(through TPM Processing on port 8765): nothing to set up. Sharing the folder in Windows as "
                      "well is optional (to open it in File Explorer on the other computers). Windows asks for "
                      "permission first.")
            fit_wrapped(t)
            gl.addWidget(t)
            row = QtWidgets.QHBoxLayout()
            b = QtWidgets.QPushButton("Share the folder in Windows too")
            b.setObjectName("primary")
            b.clicked.connect(lambda: self._share(cur))
            row.addWidget(b)
            row.addStretch(1)
            gl.addLayout(row)
            addrs = [f"\\\\{socket.gethostname()}\\{SHARE_NAME}"]
            ip = SH.tailscale_ip()
            if ip:
                addrs.append(f"\\\\{ip}\\{SHARE_NAME}")
            self.share_lbl = muted("Then, on each other computer, use: " + " or ".join(f"<b>{a}</b>" for a in addrs)
                                   + " (the second one works from anywhere with Tailscale).")
            fit_wrapped(self.share_lbl)
            self.share_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            gl.addWidget(self.share_lbl)
            lay.addWidget(g)

        g = QtWidgets.QGroupBox("Use the server's library")
        gl = QtWidgets.QVBoxLayout(g)
        t = muted("This computer joins the processing server's library by itself, through the server in its "
                  "processing queue. Only if that can't work: connect to the server's shared Windows folder here. "
                  "Surveys this computer already has are copied there by themselves, so every computer has them.")
        fit_wrapped(t)
        gl.addWidget(t)
        row = QtWidgets.QHBoxLayout()
        self.addr = QtWidgets.QComboBox()
        self.addr.setEditable(True)
        for a in ([shared] if shared else []) + guess_addresses():
            if a and self.addr.findText(a) < 0:
                self.addr.addItem(a)
        self.addr.lineEdit().setPlaceholderText(r"\\DESKTOP\TPM Projects")
        row.addWidget(self.addr, 1)
        self.btn_connect = QtWidgets.QPushButton("Connect")
        self.btn_connect.setObjectName("primary")
        self.btn_connect.clicked.connect(self.connect_library)
        row.addWidget(self.btn_connect)
        gl.addLayout(row)
        self.sign = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(self.sign)
        fl.setContentsMargins(0, 0, 0, 0)
        self.user = QtWidgets.QLineEdit()
        self.user.setPlaceholderText("the server's Windows user, e.g. testbench1 (or its Microsoft account email)")
        self.pw = QtWidgets.QLineEdit()
        self.pw.setEchoMode(QtWidgets.QLineEdit.Password)
        fl.addRow("Server user", self.user)
        fl.addRow("Password", self.pw)
        sb = QtWidgets.QPushButton("Save sign-in and connect")
        sb.clicked.connect(self._sign_in)
        fl.addRow("", sb)
        self.sign.hide()
        gl.addWidget(self.sign)
        self.msg = muted("")
        fit_wrapped(self.msg)
        gl.addWidget(self.msg)
        lay.addWidget(g)
        g.setVisible(not server_mode)       # (the server holds the library itself)

        g = QtWidgets.QGroupBox("Another folder")
        gl = QtWidgets.QHBoxLayout(g)
        self.other = QtWidgets.QLineEdit(cur)
        gl.addWidget(self.other, 1)
        br = QtWidgets.QPushButton("Browse…")
        br.clicked.connect(lambda: self.other.setText(QtWidgets.QFileDialog.getExistingDirectory(
            self, "Projects folder", self.other.text()) or self.other.text()))
        gl.addWidget(br)
        use = QtWidgets.QPushButton("Use this folder")
        use.clicked.connect(self._use_other)
        gl.addWidget(use)
        lay.addWidget(g)

        try:
            used = sum(os.path.getsize(os.path.join(c, f)) for c, _d, fs in os.walk(RC.cache_dir()) for f in fs)
        except OSError:
            used = 0
        row = QtWidgets.QHBoxLayout()
        self.cache_lbl = muted(f"Point clouds and surfaces from the server kept on this computer: {RC.human(used)}")
        row.addWidget(self.cache_lbl, 1)
        cb = QtWidgets.QPushButton("Clear")
        cb.setToolTip("They are fetched again the next time a survey needs them")
        cb.clicked.connect(lambda: (RC.clear(), self.cache_lbl.setText(
            "Point clouds and surfaces from the server kept on this computer: 0 B")))
        row.addWidget(cb)
        lay.addLayout(row)
        sync = library_sync().last
        if sync:
            lay.addWidget(muted(sync))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    # ---- server
    def _share(self, folder):
        if share_folder(folder):
            self.share_lbl.setText(self.share_lbl.text().replace("Then, on", "Once the window says it is shared, on"))
            set_shared_library(folder)
        else:
            QtWidgets.QMessageBox.information(
                self, "Share", "Run processing_server.bat projects as administrator from the TPM Processing folder.")

    # ---- other computers
    def connect_library(self):
        a = self.addr.currentText().strip()
        if not a:
            return
        self.btn_connect.setEnabled(False)
        self.msg.setText("Connecting…")

        def test():
            try:
                os.listdir(a)
                self._tested.emit(a, "")
            except PermissionError as exc:
                self._tested.emit(a, f"denied: {exc}")
            except OSError as exc:
                self._tested.emit(a, str(exc))
        threading.Thread(target=test, daemon=True).start()

    def _test_done(self, a, err):
        self.btn_connect.setEnabled(True)
        if not err:
            self.chosen = a
            set_shared_library(a)
            self.msg.setText(f"<span style='color:{STATUS['good']}'>✓ Connected.</span> New surveys are saved in "
                             "the library; this computer's own surveys are being copied there.")
            self.accept()
            return
        low = err.lower()
        if "denied" in low or "1326" in low or "password" in low or "credential" in low or "5]" in low:
            self.sign.show()
            self.msg.setText("The server wants its Windows sign-in (the user and password of the server computer). "
                             "It is saved on this computer, so it is asked only once.")
            return
        self.msg.setText(f"<span style='color:{STATUS['critical']}'>✖ Can't reach {a}.</span> Is the server on and "
                         "its folder shared (on the server: Projects folder › Share)? Away from the office, is "
                         f"Tailscale connected?<br><span style='color:{T['ink2']}'>{err[:200]}</span>")

    def _sign_in(self):
        a = self.addr.currentText().strip()
        err = save_sign_in(share_host(a), self.user.text().strip(), self.pw.text())
        self.pw.clear()
        if err:
            self.msg.setText(f"<span style='color:{STATUS['critical']}'>✖ {err}</span>")
            return
        self.connect_library()

    def _use_other(self):
        d = os.path.normpath(self.other.text().strip()) if self.other.text().strip() else ""
        if not d:
            return
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "Projects folder", f"Can't use {d}:\n{exc}")
            return
        self.chosen = d
        self.accept()


def _same(a, b) -> bool:
    return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
