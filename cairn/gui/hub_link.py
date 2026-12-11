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
    """[(name, NodeODM address, token)] of the processing servers this computer knows, not this computer:
    the Processing queue's (switched off for processing too: the library is there all the same) and the one
    set on the Photos & processing page."""
    out, seen = [], set()

    def add(name, url, token):
        try:
            from ..core import serverhost as SH
            if not url or SH.is_this_computer(url):
                return
        except Exception:  # noqa: BLE001
            return
        base = H.hub_base(url)
        if base in seen:
            return
        seen.add(base)
        out.append((name or url.split("://", 1)[-1].split(":")[0], url, token or ""))
    try:
        from .common import settings
    except Exception:  # noqa: BLE001
        return out
    try:
        from ..core import batch as B
        from .page_batch import default_queue_path
        q = B.BatchQueue.load(settings().value("batch_queue", default_queue_path()))
        for n in sorted(q.nodes, key=lambda n: not n.enabled):
            add(n.label, n.url, n.token)
    except Exception:  # noqa: BLE001
        pass
    try:
        url = str(settings().value("nodeodm_url", "") or "").strip()
        if url:
            add("", url if "://" in url else "http://" + url, str(settings().value("nodeodm_token", "") or ""))
    except Exception:  # noqa: BLE001
        pass
    return out


def why(name: str, url: str, exc: Exception, node_ok: bool | None) -> str:
    """What to do when a server's library doesn't answer, in plain words."""
    msg = str(exc)
    low = msg.lower()
    host = H.host_of(H.hub_base(url))
    if isinstance(exc, H.HubError) and "token" in low:
        return (f"{name} refused this computer's token. On {name}, run processing_server.bat status and put "
                "the token it shows in this computer's Processing queue (✎ on the server).")
    if isinstance(exc, H.HubError) and "older" in low:
        return (f"{name} answers on port {H.PORT} with an older TPM Processing. On {name}: close any "
                "\"processing_server.bat web\" window and TPM Processing, update it there too, then run "
                "processing_server.bat again.")
    if isinstance(exc, H.HubError):
        return f"{name}'s library answered: {msg[:160]}"
    if node_ok:
        return (f"{name} is on (its processing server answers) but its library on port {H.PORT} doesn't. "
                f"On {name}: update TPM Processing there too, then right-click processing_server.bat › Run as "
                f"administrator (it starts the library and lets your computers through the firewall).")
    if node_ok is False:
        return (f"{name} ({host}) can't be reached at all from this computer: is it on, and on the same "
                "network or Tailscale?")
    return f"{name}'s library can't be reached ({msg.splitlines()[0][:120] if msg else type(exc).__name__})."


def _node_answers(url: str, token: str) -> bool:
    try:
        from ..engine import odm
        odm.NodeOdmClient(url, token, retries=0).info()
        return True
    except Exception:  # noqa: BLE001
        return False


def check(servers=None, node_answers=_node_answers) -> list[tuple[str, str, bool, str]]:
    """[(name, library address, answers, what it said or what to do)] for each server (in a thread)."""
    out = []
    for name, url, token in (servers if servers is not None else _servers()):
        base = H.hub_base(url)
        try:
            info = H.HubClient(base, token, timeout=6).hello()
            out.append((name, base, True, f"TPM Processing {info.get('version', '')} on {info.get('server', name)}"))
        except Exception as exc:  # noqa: BLE001
            out.append((name, base, False, why(name, url, exc, node_answers(url, token))))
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

    def retry(self):
        """Look for the server's library now (the Projects folder dialog's Check button)."""
        self.last = ""
        self.find()

    def find(self):
        if self._looking or self.server_mode_fn():
            return
        cands = self.servers_fn()
        if not cands:
            self._say("No processing server is set up on this computer, so it can't use the server's library: "
                      "add the server on the Processing queue page (＋ Server).")
            return
        self._looking = True

        def look():
            hit, errs = None, []
            for name, url, token in cands:
                c = H.HubClient(H.hub_base(url), token, timeout=6)
                try:
                    info = c.hello()
                except Exception as exc:  # noqa: BLE001
                    errs.append(why(name, url, exc, _node_answers(url, token)))
                    continue
                hit = (name, c, info)
                break
            self._found.emit(hit or " ".join(errs))
        threading.Thread(target=look, daemon=True).start()

    def _say(self, text: str):
        """A problem, in the status bar once (and in the Projects folder dialog)."""
        if text and text != self.last:
            self.last = text
            self.status.emit(text)

    def _take(self, hit):
        self._looking = False
        if not isinstance(hit, tuple):
            self.error = str(hit or "")
            if self.client is None and self.error:
                self._say("The server's projects library can't be used yet. " + self.error)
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
        if shared and shared.startswith(("\\\\", "//")) and not H.is_mirror(shared) and reachable(shared):
            self.mirror = None             # the server's Windows share, and it works here
            return
        root = H.mirror_root(self.host)
        self.mirror = H.Mirror(root)
        self.mirror.save()
        same = lambda a, b: os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))  # noqa: E731
        lib = library_roots()
        if shared and same(shared, root) and lib and same(lib[0], root):
            return                         # (joined before)
        roots = [r for r in lib if not H.is_mirror(r) and not same(r, root) and not (shared and same(r, shared))]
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
