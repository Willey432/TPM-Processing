"""This computer's link to the processing server's hub (core/hub): the library every computer shares and
the live feed of every run.

It needs nothing set up: the processing servers in the queue (their address and token, the same ones
surveys are sent with) are asked whether they share their library. The first that does becomes this
computer's library: a copy of it is kept in step in the background (small files at once, surfaces and point
clouds when a survey is opened), this computer's own surveys go up to it, and new surveys are saved in it.
The computer that runs the server is the library itself and needs no link."""
from __future__ import annotations

import os
import threading
import time

from PySide6 import QtCore

from ..core import hub as H

SYNC_MS = 45_000          # the library is brought in step this often (and after a save)
FIND_MS = 60_000          # until a server answers, it is looked for this often


def _servers() -> list[tuple[str, str, str]]:
    """[(name, NodeODM address, token)] of the enabled processing servers in the queue, not this computer."""
    out = []
    try:
        from ..core import batch as B
        from ..core import serverhost as SH
        from .common import settings
        from .page_batch import default_queue_path
        q = B.BatchQueue.load(settings().value("batch_queue", default_queue_path()))
        for n in q.nodes:
            if n.enabled and n.url and not SH.is_this_computer(n.url):
                out.append((n.label or n.url.split("://", 1)[-1], n.url, n.token))
    except Exception:  # noqa: BLE001
        pass
    return out


def _server_mode() -> bool:
    try:
        from .server_panel import server_mode
        return server_mode()
    except Exception:  # noqa: BLE001
        return False


class HubLink(QtCore.QObject):
    status = QtCore.Signal(str)
    joined = QtCore.Signal(str)              # the library is now the server's (the copy's folder)
    synced = QtCore.Signal(object)           # core.hub.SyncResult of a round
    _found = QtCore.Signal(object)
    _done = QtCore.Signal(object)

    def __init__(self, servers_fn=_servers, server_mode_fn=_server_mode, parent=None):
        super().__init__(parent)
        self.servers_fn, self.server_mode_fn = servers_fn, server_mode_fn
        self.client: H.HubClient | None = None
        self.host = ""
        self.name = ""
        self.mirror: H.Mirror | None = None
        self.last = ""                       # what the last round did
        self.error = ""
        self._looking = False
        self._busy = False
        self._again = False
        self._found.connect(self._take)
        self._done.connect(self._finish)
        self.find_timer = QtCore.QTimer(self)
        self.find_timer.timeout.connect(self.find)
        self.find_timer.start(FIND_MS)
        self.sync_timer = QtCore.QTimer(self)
        self.sync_timer.timeout.connect(self.sync)
        self.kick_timer = QtCore.QTimer(self, singleShot=True, interval=1500, timeout=self.sync)

    # ---- finding the server
    def start(self):
        QtCore.QTimer.singleShot(1500, self.find)

    def find(self):
        if self._looking or self.server_mode_fn():
            return
        cands = self.servers_fn()
        if not cands:
            return
        self._looking = True

        def look():
            hit, err = None, ""
            for name, url, token in cands:
                c = H.HubClient(H.hub_base(url), token, timeout=6)
                try:
                    info = c.hello()
                except Exception as exc:  # noqa: BLE001
                    err = err or f"{name}: {str(exc).splitlines()[0][:120] if str(exc) else type(exc).__name__}"
                    continue
                hit = (name, c, info)
                break
            self._found.emit(hit or err)
        threading.Thread(target=look, daemon=True).start()

    def _take(self, hit):
        self._looking = False
        if not isinstance(hit, tuple):
            self.error = str(hit or "")
            if self.client is None and self.error:
                self.last = (f"The server's library can't be reached ({self.error}). On the server, run "
                             "processing_server.bat (right-click › Run as administrator once, so your computers "
                             "get through its firewall).")
            return
        name, c, info = hit
        first = self.client is None or self.client.base != c.base
        self.client, self.name = c, name
        self.host = str(info.get("server") or H.host_of(c.base))
        self.error = ""
        if first:
            self.find_timer.setInterval(5 * FIND_MS)        # found: only check it's still the right one
            self._join()
            self.sync_timer.start(SYNC_MS)
            self.sync()

    def _join(self):
        """Make the server's library this computer's library (unless it already uses the server's shared
        Windows folder, which works as well)."""
        from .library_sync import reachable, set_shared_library, shared_library
        from .page_projects import library_roots, set_library_roots
        shared = shared_library()
        if shared and not H.is_mirror(shared) and reachable(shared):
            self.mirror = None
            return
        root = H.mirror_root(self.host)
        self.mirror = H.Mirror(root)
        self.mirror.save()
        if shared and os.path.normcase(os.path.abspath(shared)) == os.path.normcase(root):
            return
        roots = [r for r in library_roots() if not H.is_mirror(r) and not (
            shared and os.path.normcase(os.path.abspath(r)) == os.path.normcase(os.path.abspath(shared)))]
        set_shared_library(root)
        set_library_roots([root] + roots)
        self.last = (f"This computer now uses the library on {self.name}: every survey on it shows here, "
                     "and this computer's own surveys are going up to it.")
        self.status.emit(self.last)
        self.joined.emit(root)

    # ---- keeping the copy in step
    def kick(self):
        """Something changed here (a save): bring the library in step shortly."""
        if self.client is not None and self.mirror is not None:
            self.kick_timer.start()

    def sync(self):
        if self.client is None or self.mirror is None:
            return
        if self._busy:
            self._again = True
            return
        self._busy = True
        c, m = self.client, self.mirror

        def work():
            try:
                res = m.sync(c)
            except Exception as exc:  # noqa: BLE001
                res = H.SyncResult(errors=[str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__])
            self._done.emit(res)
        threading.Thread(target=work, daemon=True).start()

    def _finish(self, res):
        self._busy = False
        bits = []
        if res.down:
            bits.append(f"{len(res.down)} file(s) brought from {self.name}")
        if res.up:
            bits.append(f"{len(res.up)} sent to it")
        if res.removed:
            bits.append(f"{len(res.removed)} deleted")
        if res.conflicts:
            bits.append(f"{len(res.conflicts)} kept aside (changed on both)")
        if res.errors and not (res.down or res.up):
            self.last = f"The library on {self.name} couldn't be brought in step: {res.errors[0]}"
        else:
            self.last = f"Library in step with {self.name}" + (": " + ", ".join(bits) if bits else "") + \
                f" · {time.strftime('%H:%M')}"
        if bits:
            self.status.emit(self.last)
        self.synced.emit(res)
        if self._again:
            self._again = False
            QtCore.QTimer.singleShot(0, self.sync)

    # ---- for opening a survey and for the live board
    def folder_of(self, path: str) -> str:
        """The survey's folder in the library copy ('' if it isn't in it)."""
        if self.mirror is None or not path:
            return ""
        p = os.path.normcase(os.path.abspath(path))
        r = os.path.normcase(self.mirror.root.rstrip(os.sep) + os.sep)
        return H.folder_rel_of(path, self.mirror.root) if p.startswith(r) else ""

    def fetch(self, path: str, progress=None, cancelled=lambda: False) -> H.SyncResult | None:
        """Bring every file of the survey ``path`` from the server (surfaces, photo map, point cloud).
        Runs in a worker thread. None when the survey isn't in the server's library."""
        folder = self.folder_of(path)
        if not folder or self.client is None:
            return None
        lst = self.client.listing()
        return self.mirror.pull(self.client, lst, only=folder, cancelled=cancelled, progress=progress)

    def needs_fetch(self, path: str) -> int:
        """Bytes still to bring for the survey ``path`` (from the last listing; 0 if none or unknown)."""
        folder = self.folder_of(path)
        if not folder or self.mirror is None:
            return 0
        return sum(n for _r, n in self.mirror.missing(folder))

    def clients(self) -> list[tuple]:
        """[(client, server name, library folder here)] of the hub to read the live feed from."""
        if self.client is None:
            return []
        if self.mirror is not None:
            root = self.mirror.root
        else:                              # the server's shared Windows folder, used directly
            from .library_sync import shared_library
            root = shared_library() or H.mirror_root(self.host)
        return [(self.client, self.name, root)]


_link: HubLink | None = None


def hub_link() -> HubLink:
    global _link
    if _link is None:
        _link = HubLink()
    return _link
