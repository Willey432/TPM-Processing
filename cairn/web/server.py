"""TPM Processing on a phone or tablet: a small web server that runs on the processing server.

It serves the same projects folder the desktop program uses (Customer/Site/Section/date), with the
same people and passwords, the same edit lock and the same history. The heavy work (finding piles,
volumes, reports) runs here; the phone only shows the map and sends taps.

    python -m cairn --web [--root "C:\\TPM Projects"] [--port 8765]

Only plain Python is used (no extra packages), so it runs wherever the desktop program runs.
Reach it from the phone over the local network or Tailscale; do not open the port to the internet."""
from __future__ import annotations

import functools
import gzip
import hashlib
import io
import json
import math
import mimetypes
import os
import urllib.parse
import secrets
import socket
import sys
import threading
import time
import traceback
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/javascript", ".js")         # (Windows' own list sometimes says text/plain)
mimetypes.add_type("application/manifest+json", ".webmanifest")   # pdf.js (Windows may not know .mjs)

from .. import APP_NAME, __version__
from ..core import activity as A
from ..core import stages as G
from ..core import users as U

STATIC = os.path.join(os.path.dirname(__file__), "static")
FONTS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "gui", "fonts")
TILE = 256
SESSION_S = 30 * 24 * 3600


class HttpError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------------- state
class App:
    """Everything the handlers share: the projects folder, sessions, open surveys."""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.users_path = U.users_path(self.root)
        self.sessions_path = os.path.join(os.path.expanduser("~"), ".tpm-web-sessions.json")
        self.sessions: dict[str, tuple[str, float]] = self._load_sessions()
        self._fails: dict[str, tuple[int, float]] = {}
        self.lock = threading.RLock()
        self._holds: dict[str, dict] = {}
        self._holds_lock = threading.Lock()
        self._survey_locks: dict[str, threading.RLock] = {}
        self._projects: dict[str, tuple[float, object]] = {}
        self._rasters: dict[str, dict] = {}
        self._elevs: dict[tuple, dict] = {}         # (surface, its time) -> the elevation map's colours
        self._checks: dict[str, tuple] = {}         # survey -> (file times, its toe check)
        self._checks_lock = threading.Lock()
        from ..core.library import Library
        self.lib = Library([self.root], index_path=os.path.join(self.root, ".tpm-web-index.json"))
        self._scanned = 0.0
        self._scanning = threading.Lock()
        self.extra_roots: list[str] = []        # the server's other library folders (shared to the computers too)

    # ---- people
    def login(self, name: str, password: str) -> str:
        key = (name or "").strip().lower()
        with self.lock:
            n, until = self._fails.get(key, (0, 0.0))
        if until > time.time():
            raise HttpError(429, f"Too many wrong passwords: try again in {int(until - time.time()) + 1} seconds.")
        who = U.check(self.users_path, name, password)
        if not who:
            n += 1
            with self.lock:
                self._fails[key] = (n, time.time() + (min(900, 30 * 2 ** (n - 5)) if n >= 5 else 0))
            time.sleep(0.5)
            raise HttpError(403, "That password is not right.")
        with self.lock:
            self._fails.pop(key, None)
        tok = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[self._h(tok)] = (who, time.time() + SESSION_S)
            self._save_sessions()
        return tok

    # sessions are kept by a hash of the cookie, so phones stay signed in when the server restarts
    @staticmethod
    def _h(tok: str) -> str:
        import hashlib
        return hashlib.sha256((tok or "").encode()).hexdigest()

    def _load_sessions(self) -> dict:
        try:
            with open(self.sessions_path, encoding="utf-8") as f:
                d = json.load(f)
            now = time.time()
            return {k: (v[0], float(v[1])) for k, v in d.items() if float(v[1]) > now}
        except (OSError, ValueError, TypeError, IndexError):
            return {}

    def _save_sessions(self):
        try:
            tmp = self.sessions_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.sessions, f)
            os.replace(tmp, self.sessions_path)
        except OSError:
            pass

    def logout(self, tok: str):
        with self.lock:
            if self.sessions.pop(self._h(tok), None):
                self._save_sessions()

    def user(self, tok: str | None) -> str:
        with self.lock:
            s = self.sessions.get(self._h(tok or ""))
            if not s or s[1] < time.time():
                return ""
            return s[0]

    # ---- the hub: the library and the live feed for the other computers (core/hub)
    @staticmethod
    def hub_token() -> str:
        """The processing server's token: a computer that can send it surveys can use its library."""
        from ..core import serverhost as SH
        return SH.local_token()

    def hub_listing(self) -> dict:
        from ..core import hub as H
        with self.lock:
            hit = getattr(self, "_listing", None)
            if hit and time.time() - hit[0] < 3:
                return hit[1]
        lst = H.listing(self.root, self.extra_roots)
        with self.lock:
            self._listing = (time.time(), lst)
        return lst

    def hub_changed(self, files: bool = True):
        """Something came in from another computer: a file (the library is read again) or a run's note."""
        with self.lock:
            if files:
                self._listing = None
                self._scanned = 0.0
            self._live_t = 0

    # ---- results of every run, whoever sent it (core/collect)
    def collector(self):
        with self.lock:
            c = getattr(self, "_collector", None)
            if c is None:
                from ..core import collect as C
                c = self._collector = C.Collector(roots_fn=lambda: [self.root] + list(self.extra_roots),
                                                  client_fn=self._local_node, on_change=self.hub_changed,
                                                  busy_fn=self._sender_busy,
                                                  resend_fn=lambda proj, key, extra: self.uploads().resend(
                                                      proj, key, extra))
            return c

    def uploads(self):
        """Photos sent from phones (core/phone_send)."""
        with self.lock:
            u = getattr(self, "_uploads", None)
            if u is None:
                from ..core import phone_send as PS
                u = self._uploads = PS.Uploads(self.root, self._local_node, self.collector(),
                                               node_url=f"http://{socket.gethostname()}:3000")
            return u

    def _local_node(self):
        from ..core import serverhost as SH
        from ..engine.odm import NodeOdmClient
        tok = self.hub_token()
        return NodeOdmClient(SH.LOCAL_URL, tok, retries=0) if tok else None

    can_restart = False                   # serving on its own (processing_server.bat), not inside a window

    def updater(self):
        """Updates sent from another device (core/selfupdate)."""
        with self.lock:
            u = getattr(self, "_updater", None)
            if u is None:
                from ..core import selfupdate as SU
                u = self._updater = SU.Updater(busy_fn=self._busy_why, port=getattr(self, "port", 8765),
                                               can_restart=self.can_restart)
            return u

    def _busy_why(self) -> str:
        """What the server is in the middle of (an update waits for it), or ""."""
        up = getattr(self, "_uploads", None)
        if up is not None:
            with up.lock:
                if any((s or {}).get("state") in ("preparing", "sending") for s in up.state.values()):
                    return "photos sent from a phone are handed to processing"
            base = os.path.join(up.root, ".tpm-uploads")
            try:
                if any(time.time() - e.stat().st_mtime < 120 for e in os.scandir(base) if e.is_dir()):
                    return "a phone finishes sending its photos"
            except OSError:
                pass
        col = getattr(self, "_collector", None)
        if col is not None:
            with col.lock:
                if any(s.get("state") in ("working", "looking") and time.time() - s.get("t", 0) < 3600
                       for s in col.state.values()):
                    return "results are brought into the library"
        return ""

    def _sender_busy(self, uuid: str) -> bool:
        """A computer says it is downloading this run's results right now."""
        from ..core import livestatus as LS
        for n in LS.read_all([self.root]).values():
            if n.get("task") == uuid and n.get("status") in ("downloading", "reporting") and LS.age_s(n) < 600:
                return True
        return False

    def server_tasks(self) -> list:
        """Live notes for what this computer's NodeODM is running or holding (every computer's tasks)."""
        from ..core import hub as H
        from ..core import serverhost as SH
        with self.lock:
            hit = getattr(self, "_tasks", None)
            if hit and time.time() - hit[0] < 3:
                return hit[1]
        try:
            from ..engine.odm import NodeOdmClient
            tok = self.hub_token()
            client = NodeOdmClient(SH.LOCAL_URL, tok, retries=0) if tok else None
            jobs = SH.list_jobs(client) if client else []
            out = H.task_notes(jobs, socket.gethostname())
            self._task_stages(client, out)
        except Exception:  # noqa: BLE001  (NodeODM not running)
            out = []
        with self.lock:
            self._tasks = (time.time(), out)
        return out

    def _task_stages(self, client, notes: list):
        """Which step each running task is on (its "stage"), from its processing log: only the lines
        written since the last look are fetched."""
        seen = getattr(self, "_logs", {})
        keep = {}
        for n in notes:
            if n.get("status") != "processing":
                continue
            uuid = n["task"]
            line, stage = seen.get(uuid, (0, ""))
            try:
                lines = client.output(uuid, line)
            except Exception:  # noqa: BLE001  (try again next time)
                lines = []
            stage = G.stage_of_log(lines, stage)
            keep[uuid] = (line + len(lines), stage)
            if stage:
                n["stage"] = stage
        self._logs = keep

    # ---- every device's runs (core/livestatus), read at most every 10 s
    def live(self, fresh: bool = False) -> dict:
        from ..core import livestatus as LS
        if fresh or time.time() - getattr(self, "_live_t", 0) > 10:
            live = LS.read_all([self.root])
            with self._holds_lock:
                self._holds = LS.settle_holds(self.root, live)
            self._live, self._live_t = live, time.time()
        return self._live

    def holds(self) -> dict:
        """The pauses and resumes asked for from the portal that the computers haven't picked up yet."""
        self.live()
        return self._holds

    def ask_hold(self, path: str, hold: bool, who: str = "") -> dict:
        """Pause (hold) or resume a survey waiting in some computer's queue: returns its note."""
        from ..core import livestatus as LS
        note = self.live(fresh=True).get(os.path.normcase(os.path.abspath(path)))
        if note is None:
            raise ValueError("This survey isn't waiting in any computer's queue.")
        with self._holds_lock:
            self._holds = LS.ask_hold(self.root, note, hold, who)
        self._live_t = 0
        return note

    # ---- library
    def surveys(self, fresh: bool = False):
        if fresh or time.time() - self._scanned > 20:
            with self._scanning:
                if fresh or time.time() - self._scanned > 20:
                    self.lib.scan()
                    self._scanned = time.time()
        return list(self.lib.surveys)

    def path_of(self, sid: str) -> str:
        """A survey id (its path relative to the projects folder) -> its file, never outside the folder."""
        if not sid:
            raise HttpError(400, "No survey given.")
        for root in [self.root] + list(self.extra_roots):      # (older surveys may be on the archive drive)
            p = os.path.abspath(os.path.join(root, sid.replace("/", os.sep)))
            if os.path.commonpath([p, root]) == root and p.lower().endswith((".tpm", ".cairn")) \
                    and os.path.isfile(p):
                return p
        raise HttpError(404, "That survey was not found.")

    def sid(self, path: str) -> str:
        ap = os.path.abspath(path)
        for root in [self.root] + list(self.extra_roots):
            if os.path.normcase(ap).startswith(os.path.normcase(root) + os.sep):
                return os.path.relpath(ap, root).replace(os.sep, "/")
        return os.path.relpath(ap, self.root).replace(os.sep, "/")

    def add_root(self, root: str):
        """Another library folder (the archive drive's surveys) while serving."""
        root = os.path.abspath(root)
        if root not in self.extra_roots and os.path.normcase(root) != os.path.normcase(self.root):
            self.extra_roots.append(root)
            self.lib.roots = [self.root] + list(self.extra_roots)

    def survey_lock(self, path: str) -> threading.RLock:
        with self.lock:
            return self._survey_locks.setdefault(os.path.normcase(path), threading.RLock())

    def project(self, path: str):
        """The survey, loaded (and reloaded when its file changed on disk)."""
        from ..core.project import Project
        mt = os.path.getmtime(path)
        key = os.path.normcase(path)
        hit = self._projects.get(key)
        if hit and abs(hit[0] - mt) < 1e-6:
            return hit[1]
        if hit:
            try:
                hit[1].close()
            except Exception:  # noqa: BLE001
                pass
        p = Project.load(path)
        self._projects[key] = (mt, p)
        self._rasters.pop(key, None)
        return p

    def save(self, p, who: str, what: str, detail: str = ""):
        A.log(p, what, detail, who=who)
        p.save()
        self._projects[os.path.normcase(p.path)] = (os.path.getmtime(p.path), p)
        self.web_lock(p.path, who)
        try:
            self.lib.refresh_one(p.path)
        except Exception:  # noqa: BLE001
            pass

    # ---- edit lock (shared with the desktop program)
    @staticmethod
    def _note(path):
        return path + ".editing"

    def lock_holder(self, path: str, who: str) -> dict | None:
        """Someone else editing the survey now (desktop or another phone), or None."""
        from ..core import editlock
        try:
            with open(self._note(path), encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            return None
        age = time.time() - float(info.get("time", 0))
        if info.get("web"):
            if info.get("user") == who or age > editlock.WEB_STALE_S:
                return None
            return info
        return info if age <= editlock.STALE_S else None

    def web_lock(self, path: str, who: str):
        try:
            with open(self._note(path), "w", encoding="utf-8") as f:
                json.dump({"computer": "phone or tablet", "user": who, "web": True, "time": time.time(),
                           "pid": 0}, f)
        except OSError:
            pass

    def web_unlock(self, path: str, who: str):
        try:
            with open(self._note(path), encoding="utf-8") as f:
                info = json.load(f)
            if info.get("web") and info.get("user") == who:
                os.remove(self._note(path))
        except (OSError, ValueError):
            pass

    # ---- map tiles
    def raster(self, p) -> dict:
        """What the map is drawn from: the orthomosaic (else a shaded DSM), its extent and zoom levels."""
        key = os.path.normcase(p.path)
        r = self._rasters.get(key)
        if r:
            return r
        from ..core.surface import Ortho, Surface
        if p.ortho_path and os.path.exists(p.ortho_path):
            src = Ortho(p.ortho_path)
            kind, res = "ortho", abs(src._src.transform.a)
        elif p.dsm_path and os.path.exists(p.dsm_path):
            src = Surface(p.dsm_path)
            kind, res = "dsm", src.res
        else:
            raise HttpError(404, "This survey has no map yet: it needs processing first.")
        x0, y0, x1, y1 = src.bounds
        side = max(x1 - x0, y1 - y0)
        zmax = max(0, int(math.ceil(math.log2(max(side / (TILE * res), 1)))))
        r = {"src": src, "kind": kind, "bounds": (x0, y0, x1, y1), "side": side, "zmax": zmax,
             "lock": threading.Lock(), "dsm_range": None}
        if kind == "dsm":
            st = src.stats()
            r["dsm_range"] = (st["min"], st["max"])
        self._rasters[key] = r
        return r

    def elevation(self, p) -> dict:
        """The elevation map of a survey's surface: its colours, worked out once from the whole surface (the
        desktop's default: equalized, so a flat yard's small rises show, Viridis, with relief shading)."""
        from ..core.elevation import ElevationRamp, ElevationStyle
        from ..core.surface import Surface
        if not (p.dsm_path and os.path.exists(p.dsm_path)):
            raise HttpError(404, "This survey has no surface yet: it needs processing first.")
        key = (os.path.normcase(os.path.abspath(p.dsm_path)), os.path.getmtime(p.dsm_path))
        with self.lock:
            e = self._elevs.get(key)
            if e:
                return e
        src = Surface(p.dsm_path)
        style = ElevationStyle()
        e = {"src": src, "style": style, "ramp": ElevationRamp(src.overview(1024).data, style),
             "lock": threading.Lock()}
        with self.lock:
            if len(self._elevs) >= 8:
                for old in list(self._elevs.values()):
                    try:
                        old["src"].close()
                    except Exception:  # noqa: BLE001
                        pass
                self._elevs.clear()
            self._elevs[key] = e
        return e

    def tile(self, p, z: int, x: int, y: int, webp: bool = False, layer: str = "") -> bytes:
        """One map tile, as PNG, or as WebP (photo tiles about 7 times smaller: a map that fills in quickly
        over a phone's connection). ``layer`` "elev": the coloured elevation map instead of the photo."""
        import numpy as np
        from PIL import Image
        r = self.raster(p)
        x0, y0, x1, y1 = r["bounds"]
        ts = r["side"] / (2 ** z)
        b = (x0 + x * ts, y1 - (y + 1) * ts, x0 + (x + 1) * ts, y1 - y * ts)
        if b[0] >= x1 or b[2] <= x0 or b[1] >= y1 or b[3] <= y0:
            return b""
        if layer == "elev":
            from ..core.elevation import elevation_rgba
            e = self.elevation(p)
            with e["lock"]:
                g = e["src"].read(b, ts / TILE)
            if not np.isfinite(g.data).any():
                return b""
            rgba, _ = elevation_rgba(g.data, g.cell, e["style"], ramp=e["ramp"])
            img = Image.fromarray(rgba, "RGBA").resize((TILE, TILE))
            out = io.BytesIO()
            if webp:
                img.save(out, "WEBP", quality=85, method=4)
            else:
                img.save(out, "PNG", optimize=False)
            return out.getvalue()
        with r["lock"]:
            if r["kind"] == "ortho":
                rgb = r["src"].read_rgb(b, (TILE, TILE))
                if rgb is None:
                    return b""
                a = np.where(rgb.max(axis=2) > 0, 255, 0).astype(np.uint8)
                img = Image.fromarray(np.dstack([rgb, a]), "RGBA")
            else:
                from ..core.surface import hillshade
                g = r["src"].read(b, ts / TILE)
                z_ = g.data
                lo, hi = r["dsm_range"]
                t = np.clip((z_ - lo) / max(hi - lo, 1e-6), 0, 1)
                hs = hillshade(z_, g.cell)
                base = np.dstack([0.35 + 0.5 * t, 0.42 + 0.3 * (1 - abs(t - 0.5) * 2), 0.55 - 0.3 * t])
                rgb = (np.clip(base * (0.45 + 0.55 * hs[..., None]), 0, 1) * 255).astype(np.uint8)
                a = np.where(np.isnan(z_), 0, 255).astype(np.uint8)
                img = Image.fromarray(np.dstack([rgb, a]), "RGBA").resize((TILE, TILE))
        out = io.BytesIO()
        if webp:
            img.save(out, "WEBP", quality=85, method=4)
        else:
            img.save(out, "PNG", optimize=False)
        return out.getvalue()


# ---------------------------------------------------------------------- json views
def _survey_row(app: App, s, jobs) -> dict:
    from ..core import livestatus as LS
    note = app.live().get(os.path.normcase(os.path.abspath(s.path)))
    st = G.stage(s, G.job_status_for(jobs, s.path, app.live()))
    row = {"id": app.sid(s.path), "name": s.name, "customer": s.customer, "site": s.site,
            "section": s.section_label, "date": s.date, "stage": st, "stage_label": G.LABEL.get(st, st),
            "tone": G.TONE.get(st, "muted"), "work": G.work_of(s), "work_label": G.WORKS.get(G.work_of(s), ""),
            "n_piles": len(s.piles), "n_images": s.n_images, "last": G.last_line(s),
            "report_time": G.report_time(s.path), "reports": [os.path.basename(f) for f in G.report_files(s.path)],
            "sent": G.sent_info(s.path),
            "live": LS.describe(note) if note and st in (G.QUEUED, G.PROCESSING, G.NEEDS_PROCESSING) else "",
            "live_progress": note.get("progress") if note and note.get("status") in LS.ACTIVE else None,
            "queue": _queue_info(app, note),
            "step": G.step_text(note.get("stage", "")) if note and note.get("status") == "processing" else ""}
    if row["step"] == "" and note and note.get("status") == "processing" and note.get("task"):
        t = next((t for t in app.server_tasks() if t.get("task") == note["task"]), None)
        row["step"] = G.step_text(t.get("stage", "")) if t else ""
    if row["queue"] and row["queue"]["status"] == "held":
        row["stage_label"] = "On hold"
    if not row["live"]:
        _server_progress(app, s, row)
    return row


def _queue_info(app: App, note: dict | None) -> dict | None:
    """A survey waiting in a computer's queue: whether it is on hold, and a pause/resume asked for here
    that the computer hasn't picked up yet (the portal can pause and resume it: /api/queue/hold)."""
    from ..core import livestatus as LS
    if not note or note.get("status") not in LS.WAITING or not note.get("job"):
        return None
    req = app.holds().get(note.get("rel", ""))
    want = req["want"] if req and req.get("job") == str(note["job"]) and req["want"] != note["status"] else ""
    return {"status": note["status"], "device": note.get("device") or "", "want": want}


def _server_progress(app: App, s, row: dict):
    """No device has said how this survey's run is going: ask this computer's own NodeODM (runs sent
    from phones, or ones whose sender is switched off)."""
    from ..core import collect as C
    key = C.survey_key(s.path, [app.root] + list(getattr(app, "extra_roots", [])))
    if not key:
        return
    for t in app.server_tasks():
        if t.get("key") != key:
            continue
        if t["status"] == "processing":
            mins = int(t.get("run_s") or 0) // 60
            took = f"{mins // 60} h {mins % 60} min" if mins >= 60 else f"{mins} min"
            row["live"] = f"Processing on {t.get('where') or 'the server'}: {t['progress']}% ({took} so far)"
            row["live_progress"] = t["progress"]
            row["step"] = G.step_text(t.get("stage", ""))
        else:
            row["live"] = f"Waiting its turn on {t.get('where') or 'the server'}"
        if row["stage"] == G.NEEDS_PROCESSING:
            row["stage"] = G.PROCESSING if t["status"] == "processing" else G.QUEUED
            row["stage_label"] = G.LABEL.get(row["stage"], row["stage"])
            row["tone"] = G.TONE.get(row["stage"], "muted")
        return


def _xy_digits(polys) -> int:
    """Decimals that keep coordinates exact to a tenth of a millimetre (or foot), and no more: map
    coordinates (hundreds of thousands of units) need no 17 digits. (Degrees keep many more.)"""
    big = any(abs(float(c)) > 360 for poly in polys for pt in poly[:1] for c in pt)
    return 4 if big else 9


def _pile_json(p, q, nd: int = 4) -> dict:
    u = p.unit_system
    r = q.result
    return {"id": q.id, "name": q.name, "material": q.material, "color": p.pile_color(q),
            "polygon": [[round(float(x), nd), round(float(y), nd)] for x, y in q.polygon],
            "stale": bool(q.stale or r is None),
            "volume": u.fmt_volume(r.cut_m3) if r else "", "mass": u.fmt_mass(p.tonnage_kg(q)) if r else "",
            "m3": r.cut_m3 if r else None, "base": q.base_method,
            "base_used": (r.method if r else ""), "touching": [n.id for n in p.touching(q)] if q.polygon else [],
            "hidden": [[[round(float(x), nd), round(float(y), nd)] for x, y in h] for h in q.hidden_toe],
            "bunker": [[round(float(x), nd), round(float(y), nd)] for x, y in q.bunker],
            "assumed": u.fmt_volume(r.assumed_m3) if r and r.assumed_m3 > 0 else ""}


def _survey_json(app: App, p, who: str) -> dict:
    u = p.unit_system
    nd = _xy_digits([q.polygon for q in p.stockpiles])
    out = {"id": app.sid(p.path), "name": p.name, "customer": p.report.customer, "site": p.report.site,
           "section": p.report.section or "Stockpiles", "date": p.survey_date(), "work": p.report.work,
           "piles_checked": p.report.piles_checked,
           "units": {"volume": u.volume, "mass": u.mass, "length": u.length, "m_per_length": u.m_per_length},
           "materials": [m.name for m in p.materials], "bases": BASES,
           "piles": [_pile_json(p, q, nd) for q in sorted(p.stockpiles, key=lambda q: q.id)],
           "history": list(reversed(p.history[-40:])), "reports": [os.path.basename(f) for f in G.report_files(p.path)],
           "sent": G.sent_info(p.path), "map": None}
    tot = sum(q.result.cut_m3 for q in p.stockpiles if q.result)
    out["total"] = u.fmt_volume(tot)
    try:
        r = app.raster(p)
        out["map"] = {"bounds": r["bounds"], "side": r["side"], "zmax": r["zmax"], "kind": r["kind"],
                      "elev": bool(p.dsm_path and os.path.exists(p.dsm_path))}
    except HttpError:
        pass
    pr = p.processing or {}
    if pr.get("pending"):
        from ..core.collect import survey_key
        st = app.collector().status(survey_key(p.path, [app.root] + list(app.extra_roots)))
        out["reprocessing"] = {"since": pr.get("sent"), "careful": "incremental" in str(pr.get("extra_args", "")),
                               "message": st.get("message") or "Processing again on the server. The new point "
                               "cloud replaces this one by itself when it is done."}
    h = app.lock_holder(p.path, who)
    if h:
        from ..core import editlock
        out["locked_by"] = editlock.describe(h)
    return out


# ---------------------------------------------------------------------- handler
class Handler(BaseHTTPRequestHandler):
    app: App = None            # set by serve()
    server_version = f"TPMProcessing/{__version__}"

    def log_message(self, fmt, *args):      # quiet
        pass

    # ---- plumbing
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None, gz: bytes | None = None):
        extra = dict(extra or {})
        if ctype.startswith(_PACKABLE) and len(body) >= 1024:
            # text, scripts and JSON go over the phone's connection compressed (a few times smaller)
            extra["Vary"] = "Accept-Encoding"
            if "gzip" in self.headers.get("Accept-Encoding", ""):
                body = gz if gz is not None else gzip.compress(body, 5, mtime=0)
                extra["Content-Encoding"] = "gzip"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200, extra=None):
        self._send(code, json.dumps(obj, default=str).encode("utf-8"), "application/json; charset=utf-8",
                   dict({"Cache-Control": "no-store"}, **(extra or {})))

    def _token(self) -> str:
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c["tpm_session"].value if "tpm_session" in c else ""

    def _who(self) -> str:
        who = self.app.user(self._token())
        if not who:
            raise HttpError(401, "Please sign in.")
        return who

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 5_000_000:
            raise HttpError(413, "Too much data.")
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            raise HttpError(400, "Bad request.") from None

    def _query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        if self.headers.get("X-TPM") != "1":          # (a page on another site can't add this header)
            return self._json({"error": "Bad request."}, 400)
        self._route("POST")

    def _route(self, method: str):
        path = urlparse(self.path).path
        try:
            fn = ROUTES.get((method, path))
            if fn is None and method == "GET" and not path.startswith("/api/"):
                return self._static(path)
            if fn is None:
                raise HttpError(404, "Not found.")
            fn(self)
        except HttpError as e:
            self._json({"error": str(e)}, e.code)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._json({"error": f"Something went wrong: {e}"}, 500)
            except Exception:  # noqa: BLE001
                pass

    def _static(self, path: str):
        if path == "/theme.css":
            data = theme_css().encode("utf-8")
            return self._send_static(data, "text/css; charset=utf-8", '"%s"' % hashlib.sha1(data).hexdigest()[:16],
                                     "no-cache")
        if path in ("/", "/index.html") or not os.path.splitext(path)[1]:
            f = os.path.join(STATIC, "index.html")
        elif path.startswith("/fonts/"):
            f = os.path.join(FONTS, os.path.basename(path))
        else:
            f = os.path.join(STATIC, os.path.basename(path))
        try:
            st = os.stat(f)
        except OSError:
            raise HttpError(404, "Not found.") from None
        stamp = (st.st_mtime_ns, st.st_size)
        hit = _STATIC.get(f)
        if not hit or hit[0] != stamp:
            with open(f, "rb") as fh:
                data = fh.read()
            ctype = "font/otf" if f.endswith(".otf") else (mimetypes.guess_type(f)[0] or "application/octet-stream")
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            gz = gzip.compress(data, 9, mtime=0) if ctype.startswith(_PACKABLE) and len(data) >= 1024 else None
            hit = _STATIC[f] = (stamp, data, ctype, gz, '"%x-%x"' % stamp)
        _, data, ctype, gz, etag = hit
        # Fonts never change between versions: keep them, so text never blanks out while they are fetched again.
        # The rest is checked each time, and only sent again when it has changed (an update).
        cache = "public, max-age=31536000, immutable" if f.endswith(".otf") else "no-cache"
        self._send_static(data, ctype, etag, cache, gz)

    def _send_static(self, data: bytes, ctype: str, etag: str, cache: str, gz: bytes | None = None):
        if etag in self.headers.get("If-None-Match", ""):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            return
        self._send(200, data, ctype, {"Cache-Control": cache, "ETag": etag}, gz)


_PACKABLE = ("text/", "application/json", "application/javascript", "image/svg+xml")
_STATIC: dict = {}              # file -> (stamp, bytes, content type, gzipped bytes, ETag)


def theme_css() -> str:
    """The desktop program's two themes as CSS variables (the same colours everywhere)."""
    from ..core.theme import STATUS_SETS, THEMES
    out = []
    for name, sel in (("dark", ":root, :root[data-theme=dark]"), ("light", ":root[data-theme=light]")):
        c = dict(THEMES[name])
        c.update({f"status_{k}": v for k, v in STATUS_SETS[name].items()})
        out.append(sel + " {\n" + "".join(f"  --{k.replace('_', '-')}: {v};\n" for k, v in c.items()
                                          if isinstance(v, str) and v.startswith("#")) +
                   f"  color-scheme: {name};\n}}\n")
    return "\n".join(out)


# ---------------------------------------------------------------------- API
ROUTES: dict = {}


def route(method, path):
    def deco(fn):
        ROUTES[(method, path)] = fn
        return fn
    return deco


@route("GET", "/api/hello")
def _hello(h: Handler):
    names = U.names(h.app.users_path)
    h._json({"app": APP_NAME, "version": __version__, "users": names, "me": h.app.user(h._token()),
             "first": not names})


@route("POST", "/api/login")
def _login(h: Handler):
    b = h._body()
    tok = h.app.login(b.get("name", ""), b.get("password", ""))
    h._json({"me": h.app.user(tok)}, extra={
        "Set-Cookie": f"tpm_session={tok}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_S}"})


@route("POST", "/api/users")
def _add_user(h: Handler):
    b = h._body()
    try:
        name = U.add_user(h.app.users_path, b.get("name", ""), b.get("password", ""))
    except ValueError as e:
        raise HttpError(400, str(e)) from None
    tok = h.app.login(name, b.get("password", ""))
    h._json({"me": name}, extra={
        "Set-Cookie": f"tpm_session={tok}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_S}"})


@route("POST", "/api/password")
def _password(h: Handler):
    who = h._who()
    b = h._body()
    try:
        U.set_password(h.app.users_path, who, b.get("old", ""), b.get("new", ""))
    except ValueError as e:
        raise HttpError(400, str(e)) from None
    h._json({"ok": True})


@route("POST", "/api/logout")
def _logout(h: Handler):
    h.app.logout(h._token())
    h._json({"ok": True}, extra={"Set-Cookie": "tpm_session=; Path=/; Max-Age=0"})


def _jobs(app: App) -> dict:
    """The processing queue's survey jobs, from the desktop program's queue file if it is on this computer."""
    try:
        from .. import documents_folder
        from ..core.batch import BatchQueue
        qp = os.path.join(documents_folder("Batch"), "queue.json")
        if os.path.exists(qp):
            return G.jobs_by_path(BatchQueue.load(qp))
    except Exception:  # noqa: BLE001
        pass
    return {}


@route("GET", "/api/surveys")
def _surveys(h: Handler):
    h._who()
    fresh = h._query().get("fresh") == "1"
    jobs = _jobs(h.app)
    rows = [_survey_row(h.app, s, jobs) for s in h.app.surveys(fresh) if not s.error]
    h._json({"surveys": rows})


@route("GET", "/api/survey")
def _survey(h: Handler):
    who = h._who()
    path = h.app.path_of(h._query().get("id", ""))
    with h.app.survey_lock(path):
        h._json(_survey_json(h.app, h.app.project(path), who))


@route("GET", "/api/tile")
def _tile(h: Handler):
    h._who()
    q = h._query()
    path = h.app.path_of(q.get("id", ""))
    try:
        z, x, y = int(q["z"]), int(q["x"]), int(q["y"])
    except (KeyError, ValueError):
        raise HttpError(400, "Bad tile.") from None
    if not (0 <= z <= 24):
        raise HttpError(400, "Bad tile.")
    with h.app.survey_lock(path):
        p = h.app.project(path)
    webp = "image/webp" in h.headers.get("Accept", "") and _has_webp()
    data = h.app.tile(p, z, x, y, webp, "elev" if q.get("layer") == "elev" else "")
    if not data:
        return h._send(204, b"", "image/png", {"Cache-Control": "max-age=600"})
    h._send(200, data, "image/webp" if webp else "image/png", {"Cache-Control": "private, max-age=600", "Vary": "Accept"})


@route("GET", "/api/elevation")
def _elevation(h: Handler):
    """The elevation map's legend: its colours bottom to top, and the elevation at a few places along it."""
    from ..core.elevation import colormap
    h._who()
    path = h.app.path_of(h._query().get("id", ""))
    with h.app.survey_lock(path):
        p = h.app.project(path)
        u = p.unit_system
    e = h.app.elevation(p)
    um = float(e["src"].unit_m or 1.0)
    cmap = colormap(e["style"].scale)
    colors = ["#%02x%02x%02x" % tuple(int(round(v * 255)) for v in cmap(t)[:3]) for t in [i / 10 for i in range(11)]]
    ticks = [[float(pos), f"{u.length_from_m(v * um):,.0f}"] for pos, v in e["ramp"].ticks(5)]
    h._json({"colors": colors, "ticks": ticks, "title": f"Elevation ({u.length})"})


@functools.lru_cache(maxsize=1)
def _has_webp() -> bool:
    try:
        from PIL import features
        return bool(features.check("webp"))
    except Exception:  # noqa: BLE001
        return False


TERRAIN_CELLS = 320          # the 3D view's surface is at most this many cells a side (phones and tablets)
TERRAIN_TEX = 2048           # and the map draped over it this many pixels


def _terrain_box(p, pile_id):
    dsm = p.dsm()
    if dsm is None:
        raise HttpError(404, "This survey has no surface yet: it needs processing first.")
    x0, y0, x1, y1 = dsm.bounds
    if pile_id is not None:
        q = p.pile(pile_id)
        if q is None:
            raise HttpError(404, "That pile is no longer there.")
        xs, ys = zip(*q.polygon)
        m = 1.0 / (dsm.unit_m or 1.0)
        pad = max(8.0 * m, 0.25 * max(max(xs) - min(xs), max(ys) - min(ys)))
        x0, y0 = max(x0, min(xs) - pad), max(y0, min(ys) - pad)
        x1, y1 = min(x1, max(xs) + pad), min(y1, max(ys) + pad)
    return dsm, (x0, y0, x1, y1)


@route("GET", "/api/terrain")
def _terrain(h: Handler):
    """The surface for the 3D view: a grid of heights (base64 float32, NaN = no data) over the site or
    around one pile, and where to get the map draped over it."""
    import base64
    import numpy as np
    h._who()
    q = h._query()
    path = h.app.path_of(q.get("id", ""))
    pile = int(q["pile"]) if q.get("pile", "").lstrip("-").isdigit() else None
    with h.app.survey_lock(path):
        p = h.app.project(path)
        dsm, b = _terrain_box(p, pile)
        cell = max(dsm.res, max(b[2] - b[0], b[3] - b[1]) / TERRAIN_CELLS)
        g = dsm.read(b, cell)
        has_ortho = bool(p.ortho_path and os.path.exists(p.ortho_path))
    z = g.data.astype(np.float32)
    gb = g.bounds
    fin = z[np.isfinite(z)]
    h._json({"bounds": list(gb), "rows": int(z.shape[0]), "cols": int(z.shape[1]),
             "z": base64.b64encode(z.tobytes()).decode("ascii"),
             "zmin": float(fin.min()) if fin.size else 0.0, "zmax": float(fin.max()) if fin.size else 1.0,
             "unit_m": float(dsm.unit_m or 1.0),
             "texture": ("/api/terrain.png?id=" + urllib.parse.quote(h.app.sid(path), safe="") + (f"&pile={pile}" if pile is not None else "")
                         + "&b=" + ",".join(f"{v:.3f}" for v in gb)) if has_ortho else None})


@route("GET", "/api/terrain.png")
def _terrain_png(h: Handler):
    import numpy as np
    from PIL import Image
    h._who()
    q = h._query()
    path = h.app.path_of(q.get("id", ""))
    try:
        b = tuple(float(v) for v in q.get("b", "").split(","))
        assert len(b) == 4 and b[2] > b[0] and b[3] > b[1]
    except (ValueError, AssertionError):
        raise HttpError(400, "Bad area.") from None
    w = b[2] - b[0]
    hgt = b[3] - b[1]
    k = TERRAIN_TEX / max(w, hgt)
    shape = (max(1, int(hgt * k)), max(1, int(w * k)))
    with h.app.survey_lock(path):
        p = h.app.project(path)
        o = p.ortho()
        rgb = o.read_rgb(b, shape) if o is not None else None
    if rgb is None:
        raise HttpError(404, "This survey has no map.")
    out = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(rgb[..., :3]).astype(np.uint8), "RGB").save(out, "JPEG", quality=82)
    h._send(200, out.getvalue(), "image/jpeg", {"Cache-Control": "private, max-age=600"})


@route("GET", "/api/sample")
def _sample(h: Handler):
    """A survey's surface, photo map and pile outlines as one zip (core/exports.export_sample), to send in
    as an example: the whole site, or around one pile."""
    import tempfile
    import urllib.parse as up
    from ..core.exports import export_sample
    h._who()
    q = h._query()
    path = h.app.path_of(q.get("id", ""))
    pile = int(q["pile"]) if q.get("pile", "").lstrip("-").isdigit() else None
    with h.app.survey_lock(path):
        p = h.app.project(path)
        dsm, b = _terrain_box(p, pile)
        piles = [p.pile(pile)] if pile is not None else list(p.stockpiles)
        vols = "\n".join(f"Pile {x.id} {x.name}: {x.result.cut_m3:.1f} m3 ({x.base_method})"
                          for x in p.stockpiles if x.result is not None)
        note = (f"Survey: {p.report.customer} / {p.report.site} / {p.survey_date()}\n"
                f"Units: {p.unit_system.label}\n\nVolumes:\n{vols}")
        with tempfile.TemporaryDirectory() as tmp:
            zp = os.path.join(tmp, "sample.zip")
            try:
                export_sample(dsm, b, zp, piles, note=note, ortho_path=p.ortho_path or None)
            except ValueError as exc:
                raise HttpError(400, str(exc)) from None
            with open(zp, "rb") as f:
                data = f.read()
        name = " ".join(t for t in (p.report.site or p.name, p.survey_date(),
                                    f"pile {pile}" if pile is not None else "", "sample") if t)
    name = "".join(ch for ch in name if ch.isalnum() or ch in " -_.").strip() + ".zip"
    h._send(200, data, "application/zip", {"Content-Disposition": f"attachment; filename=\"{name}\"; "
                                                                  f"filename*=UTF-8''{up.quote(name)}",
                                           "Cache-Control": "no-store"})


@route("GET", "/api/groundcheck")
def _groundcheck(h: Handler):
    """Each pile's toe points against the ground around them (core/groundcheck)."""
    from ..core import groundcheck as GC
    h._who()
    q = h._query()
    path = h.app.path_of(q.get("id", ""))
    with h.app.survey_lock(path):
        p = h.app.project(path)
        # the same survey, unchanged since it was last checked: the same answer (opening 3D again is instant)
        stamp = tuple(_stamp(f) for f in (path, p.dsm_path))
        key = os.path.normcase(path)
        with h.app._checks_lock:
            hit = h.app._checks.get(key)
        if hit and hit[0] == stamp:
            out = hit[1]
        else:
            try:
                res = GC.check_project(p)
            except ValueError as exc:
                raise HttpError(404, str(exc)) from None
            nd = _xy_digits([q.polygon for q in p.stockpiles])
            out = {"tol_m": GC.TOL_M, "piles": {str(k): _rounded(v, nd) for k, v in res.items()}}
            with h.app._checks_lock:
                h.app._checks.pop(key, None)
                while len(h.app._checks) >= 6:      # a few surveys' worth, the oldest dropped first
                    h.app._checks.pop(next(iter(h.app._checks)))
                h.app._checks[key] = (stamp, out)
    h._json(out)


def _stamp(f) -> tuple:
    try:
        st = os.stat(f)
    except (OSError, TypeError):
        return (0, 0)
    return (st.st_mtime_ns, st.st_size)


def _rounded(v, nd: int):
    """Floats in a result rounded for sending (coordinates and heights to a tenth of a mm or foot)."""
    if isinstance(v, float):
        return round(v, nd)
    if isinstance(v, dict):
        return {k: _rounded(x, nd) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_rounded(x, nd) for x in v]
    return v


@route("POST", "/api/pile/snap-toes")
def _snap_toes(h: Handler):
    """Move a pile's off-ground toe points to where the ground is (volume worked out again)."""
    from ..core import activity as A
    from ..core import groundcheck as GC
    b = h._body()
    who, path = _editable(h, b)
    with h.app.survey_lock(path):
        p = h.app.project(path)
        q = p.pile(int(b.get("pile", -1)))
        if q is None:
            raise HttpError(404, "That pile is no longer there.")
        dsm = p.dsm()
        if dsm is None:
            raise HttpError(404, "This survey has no surface yet.")
        poly, n = GC.snapped(q.polygon, GC.check_pile(dsm, q.polygon, hidden=q.hidden_toe, bunker=q.bunker))
        if n:
            q.polygon = poly
            q.stale = True
            _compute(p, [q])
            h.app.save(p, who, A.PILES, f"pile {q.id}: {n} toe point{'s' * (n != 1)} moved to the ground")
        out = _survey_json(h.app, p, who)
    out["moved"] = n
    h._json(out)


def _editable(h: Handler, b: dict):
    """(who, path, project) for a change, refusing while someone else edits the survey (unless forced)."""
    who = h._who()
    path = h.app.path_of(b.get("id", ""))
    holder = h.app.lock_holder(path, who)
    if holder and not b.get("force"):
        from ..core import editlock
        name = editlock.describe(holder)
        raise HttpError(409, f"{name} is editing this survey. Changes made in two places at once overwrite "
                             f"each other.")
    return who, path


def _compute(p, piles, before=()):
    """Work out these piles' volumes again, and their neighbours' (where piles touch, each one's base
    depends on the other's outline). ``before``: piles that touched them before the change."""
    if not piles and not before:
        return
    todo = {q.id: q for q in piles}
    for q in list(piles) + list(before):
        for n in p.touching(q) if p.pile(q.id) is not None else []:
            todo.setdefault(n.id, n)
    for n in before:
        if p.pile(n.id) is not None:
            todo.setdefault(n.id, n)
    p.apply_results(p.compute_piles(list(todo.values())))


def _poly(b) -> list:
    pts = b.get("polygon") or []
    try:
        poly = [(float(x), float(y)) for x, y in pts]
    except (TypeError, ValueError):
        raise HttpError(400, "Bad outline.") from None
    if len(poly) < 3:
        raise HttpError(400, "An outline needs at least three points.")
    return poly


@route("POST", "/api/pile")
def _pile_update(h: Handler):
    """Change one pile: its outline, name or material (volume recomputed)."""
    b = h._body()
    who, path = _editable(h, b)
    with h.app.survey_lock(path):
        p = h.app.project(path)
        q = p.pile(int(b.get("pile", -1)))
        if q is None:
            raise HttpError(404, "That pile is no longer there.")
        what = []
        before = p.touching(q) if "polygon" in b else []
        if "polygon" in b:
            q.polygon = _poly(b)
            if q.hidden_toe:
                from ..core.volumes import hidden_toe_after
                q.hidden_toe = hidden_toe_after(q.hidden_toe, q.polygon, 0.3 / p.dsm().unit_m)
            q.stale = True
            what.append("outline")
        if "hidden" in b:
            # the toe a tree hides: {"from": [x, y], "to": [x, y]} marks that stretch of the outline, null
            # clears them all
            if b["hidden"] is None:
                q.hidden_toe = []
                what.append("no hidden toe")
            else:
                from ..core.volumes import outline_stretch
                try:
                    a, c = [(float(v[0]), float(v[1])) for v in (b["hidden"]["from"], b["hidden"]["to"])]
                except (KeyError, TypeError, ValueError, IndexError):
                    raise HttpError(400, "Bad hidden toe.") from None
                q.hidden_toe = q.hidden_toe + [outline_stretch(q.polygon, a, c)]
                what.append("hidden toe")
            q.stale = True
        if "bunker" in b:
            # in a bunker: "find" its walls, or the four points tapped along them; null: not in a bunker
            if b["bunker"] is None:
                q.bunker = []
                what.append("not in a bunker")
            else:
                _square(p, q, b["bunker"])
                what.append("squared to its bunker")
            q.stale = True
        if "name" in b:
            q.name = str(b["name"]).strip() or str(q.id)
            what.append("name")
        if "material" in b and b["material"] in [m.name for m in p.materials]:
            q.material = b["material"]
            what.append("material")
        if "base" in b and b["base"] in BASES:
            q.base_method = b["base"]
            q.stale = True
            what.append("base")
        if q.stale:
            _compute(p, [q], before)
        if "hidden" in b and b["hidden"] is not None and q.result is None:
            try:
                p.compute_pile(q)
            except ValueError as exc:            # (most of the toe marked hidden: nothing left to go by)
                q.hidden_toe = q.hidden_toe[:-1]
                _compute(p, [q])
                raise HttpError(400, str(exc)) from None
        h.app.save(p, who, A.PILES, f"pile {q.id}: {', '.join(what)}")
        h._json(_survey_json(h.app, p, who))


# the bases a pile can be measured from on a phone (the desktop has them all)
BASES = {"auto": "Automatic", "ground": "Ground around the pile", "tin": "Along the outline",
         "plane": "Flat, through the outline", "lowest": "Level, at the lowest point of the outline"}


@route("POST", "/api/pile/merge")
def _pile_merge(h: Handler):
    """Two touching piles become one."""
    b = h._body()
    who, path = _editable(h, b)
    with h.app.survey_lock(path):
        p = h.app.project(path)
        a, o = int(b.get("pile", -1)), int(b.get("other", -1))
        near = [n for q in (p.pile(a), p.pile(o)) if q is not None for n in p.touching(q)]
        try:
            q = p.merge_piles(a, o)
        except ValueError as exc:
            raise HttpError(400, str(exc)) from None
        _compute(p, [q], near)
        h.app.save(p, who, A.PILES, f"piles {a} and {o} joined into one")
        h._json(_survey_json(h.app, p, who))


@route("POST", "/api/pile/split")
def _pile_split(h: Handler):
    """One pile becomes two, divided along a line drawn across it."""
    b = h._body()
    who, path = _editable(h, b)
    try:
        line = [(float(x), float(y)) for x, y in b.get("line") or []]
    except (TypeError, ValueError):
        raise HttpError(400, "Bad line.") from None
    with h.app.survey_lock(path):
        p = h.app.project(path)
        pid = int(b.get("pile", -1))
        try:
            one, two = p.split_pile(pid, line)
        except ValueError as exc:
            raise HttpError(400, str(exc)) from None
        _compute(p, [one, two])
        h.app.save(p, who, A.PILES, f"pile {pid} split in two ({one.id} and {two.id})")
        out = _survey_json(h.app, p, who)
    out["new"] = two.id
    h._json(out)


@route("POST", "/api/pile/delete")
def _pile_delete(h: Handler):
    b = h._body()
    who, path = _editable(h, b)
    with h.app.survey_lock(path):
        p = h.app.project(path)
        pid = int(b.get("pile", -1))
        gone = p.pile(pid)
        near = p.touching(gone) if gone is not None else []
        p.stockpiles = [q for q in p.stockpiles if q.id != pid]
        _compute(p, [], near)
        h.app.save(p, who, A.PILES, f"pile {pid} deleted")
        h._json(_survey_json(h.app, p, who))


def _lines(w) -> list:
    """Assumed toe lines (under a tree's branch) sent by the phone: lists of two or more points."""
    try:
        return [[(float(v[0]), float(v[1])) for v in ln] for ln in (w or []) if len(ln) >= 2]
    except (TypeError, ValueError, IndexError):
        return []


def _walls(w) -> list:
    """A bunker's walls sent by the phone: four points, or none."""
    try:
        return [(float(v[0]), float(v[1])) for v in w] if w and len(w) == 4 else []
    except (TypeError, ValueError, IndexError):
        return []


def _square(p, q, how):
    """Square a pile's outline to its bunker's three walls (found, or tapped) and keep the walls with it."""
    from ..core import bunkers as BK
    dsm = p.dsm()
    if dsm is None:
        raise HttpError(400, "This survey has no surface yet.")
    if how == "find":
        got = BK.square_pile(dsm, q.polygon)
        if got is None:
            raise HttpError(400, "Couldn't find three straight walls round this pile (they may be buried or too low "
                                 "to see). Tap them instead.")
        q.polygon, q.bunker = got
    else:
        try:
            walls = BK.from_taps([(float(v[0]), float(v[1])) for v in how])
            q.polygon = BK.squared(q.polygon, walls, dsm.unit_m)
        except (TypeError, ValueError, IndexError) as exc:
            raise HttpError(400, str(exc) or "Bad walls.") from None
        q.bunker = walls
    q.hidden_toe = []


@route("POST", "/api/piles/add")
def _piles_add(h: Handler):
    """Add piles: outlines drawn, or picked from a search."""
    from ..core.project import Stockpile
    b = h._body()
    who, path = _editable(h, b)
    polys = b.get("polygons") or []
    walls_of = b.get("bunkers") or []       # (each new pile's bunker walls, when found in one)
    hidden_of = b.get("hidden") or []       # (each new pile's assumed toe under a tree's branch)
    swaps = b.get("replace") or []          # [[pile id, outline], ...]: a pile found where one was outlined
    with h.app.survey_lock(path):
        p = h.app.project(path)
        base = "auto"
        added = []
        changed, before = [], []
        for item in swaps:
            pid, pts = item[0], item[1]
            q = p.pile(int(pid))
            if q is None:
                continue
            q.bunker = _walls(item[2] if len(item) > 2 else None)
            before += p.touching(q)
            q.polygon = _poly({"polygon": pts})
            if len(item) > 3:
                q.hidden_toe = _lines(item[3])          # (found again: its own assumed toe, if any)
            if q.hidden_toe:
                from ..core.volumes import hidden_toe_after
                q.hidden_toe = hidden_toe_after(q.hidden_toe, q.polygon, 0.3 / p.dsm().unit_m)
            q.stale = True
            changed.append(q)
        for i, pts in enumerate(polys):
            poly = _poly({"polygon": pts})
            pid = p.next_pile_id()
            q = Stockpile(id=pid, name=str(pid), polygon=poly, material="Unassigned", base_method=base,
                          bunker=_walls(walls_of[i] if i < len(walls_of) else None),
                          hidden_toe=_lines(hidden_of[i] if i < len(hidden_of) else None))
            p.stockpiles.append(q)
            added.append(q)
        _compute(p, added + changed, before)
        if added or changed:
            h.app.save(p, who, A.PILES, "; ".join(t for t in (
                f"{len(added)} added" if added else "",
                ", ".join(f"pile {q.name} outlined again" for q in changed)) if t))
        h._json(_survey_json(h.app, p, who))


@route("POST", "/api/detect")
def _detect(h: Handler):
    """Every pile in a box dragged on the map, or the pile at a point tapped (``at``: [x, y]). Nothing is
    added: the phone picks which to add."""
    from shapely.geometry import Polygon
    from ..core.detect import NoPileHere, detect_at, detect_in_area
    from ..core.project import is_ignored
    from ..core.surface import Surface
    who = h._who()
    b = h._body()
    path = h.app.path_of(b.get("id", ""))
    at = b.get("at")
    if at is not None:
        try:
            at = (float(at[0]), float(at[1]))
        except (TypeError, ValueError, IndexError):
            raise HttpError(400, "A point is two numbers: [x, y].") from None
        area = None
        nd = _xy_digits([[at]])
    else:
        area = _poly({"polygon": b.get("area")})
        nd = _xy_digits([area])
    with h.app.survey_lock(path):
        p = h.app.project(path)
        dsm_path, ortho = p.dsm_path, p.ortho_path or None
        photos = list(p.images)
        ignored = list(p.ignored)
        outlined = [(q.id, q.name, Polygon(q.polygon).buffer(0)) for q in p.stockpiles if len(q.polygon) >= 3]
        u = p.unit_system
    if not (dsm_path and os.path.exists(dsm_path)):
        raise HttpError(400, "This survey has no surface yet.")
    dsm = Surface(dsm_path)
    missed = ""                                      # (a tap that found nothing: why)
    try:
        from ..core import sun as SU
        SU.for_survey(dsm, ortho, photos)            # (the sun of the flight: which dark patches are shadow)
        if at is not None:
            try:
                cands = [detect_at(dsm, at[0], at[1], ortho)]
            except NoPileHere as exc:
                cands, missed = [], str(exc)
        else:
            cands = detect_in_area(dsm, area, ortho)
    finally:
        dsm.close()
    out = []
    for c in cands:
        if c.kind != "pile" or is_ignored(ignored, c.polygon):
            if at is not None:
                missed = ("That was marked Not a pile." if c.kind == "pile" else
                          f"That doesn't look like a stockpile ({c.reason})." if getattr(c, "reason", "") else
                          "That doesn't look like a stockpile.")
            continue
        g = Polygon(c.polygon).buffer(0)
        over = [(pid, name, e) for pid, name, e in outlined
                if not e.is_empty and g.intersection(e).area > 0.3 * min(g.area, e.area)]
        f = {"polygon": [[round(float(x), nd), round(float(y), nd)] for x, y in c.polygon],
             "area": u.fmt_area(c.area_m2), "note": c.metrics.get("note", ""),
             "bunker": [[round(float(x), nd), round(float(y), nd)] for x, y in c.metrics.get("bunker") or []],
             "hidden": [[[round(float(x), nd), round(float(y), nd)] for x, y in ln] for ln in c.metrics.get("hidden") or []]}
        if len(over) == 1 and g.intersection(over[0][2]).area > 0.5 * g.area:
            # a pile already outlined here (by hand, roughly): offered as its new outline
            f.update(replaces=over[0][0], replaces_name=over[0][1])
        elif over:
            missed = f"That is already outlined ({', '.join(name for _i, name, _e in over)})."
            continue
        out.append(f)
    _ = who
    h._json({"found": out, "missed": missed if at is not None and not out else ""})


@route("POST", "/api/done")
def _done(h: Handler):
    b = h._body()
    who, path = _editable(h, b)
    with h.app.survey_lock(path):
        p = h.app.project(path)
        on = bool(b.get("on"))
        p.report.piles_checked = "yes" if on else "no"
        h.app.save(p, who, A.PILES_DONE if on else A.EDITED, "" if on else "Stockpiles reopened")
        h._json(_survey_json(h.app, p, who))


@route("POST", "/api/report")
def _report(h: Handler):
    """Make the stockpile report (PDF, Excel, CSV, map) into the survey's Report folder."""
    from ..core.reports import export_stockpile_report
    b = h._body()
    who, path = _editable(h, b)
    with h.app.survey_lock(path):
        p = h.app.project(path)
        if not p.stockpiles:
            raise HttpError(400, "There are no piles to report yet.")
        _compute(p, [q for q in p.stockpiles if q.stale or q.result is None])
        p.report.piles_checked = "yes"
        if not p.report.prepared_by.strip():
            p.report.prepared_by = who
        files = export_stockpile_report(p, G.report_dir(p.path))
        kinds = ", ".join(sorted({os.path.splitext(f)[1][1:].upper() for f in files}))
        h.app.save(p, who, A.REPORT, f"Stockpile report: {kinds}")
        h._json(_survey_json(h.app, p, who))


@route("POST", "/api/sent")
def _sent(h: Handler):
    who = h._who()
    b = h._body()
    path = h.app.path_of(b.get("id", ""))
    G.mark_sent(path, bool(b.get("sent", True)), by=who)
    h._json({"ok": True, "sent": G.sent_info(path)})


@route("POST", "/api/close")
def _close(h: Handler):
    who = h._who()
    b = h._body()
    try:
        path = h.app.path_of(b.get("id", ""))
    except HttpError:
        return h._json({"ok": True})
    h.app.web_unlock(path, who)
    h._json({"ok": True})


@route("GET", "/api/file")
def _file(h: Handler):
    """A report file of a survey (opened in the phone's viewer)."""
    h._who()
    q = h._query()
    path = h.app.path_of(q.get("id", ""))
    name = os.path.basename(q.get("name", ""))
    f = os.path.join(G.report_dir(path), name)
    if not name or not os.path.isfile(f) or not name.lower().endswith(G.REPORT_EXT):
        raise HttpError(404, "That file was not found.")
    with open(f, "rb") as fh:
        data = fh.read()
    ctype = mimetypes.guess_type(f)[0] or "application/octet-stream"
    h._send(200, data, ctype, {"Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "no-store"})


# ---------------------------------------------------------------------- send photos from a phone
@route("POST", "/api/queue/hold")
def _queue_hold(h: Handler):
    """Pause a survey waiting in a computer's queue (hold: true), or let it go again (hold: false). The
    computer whose queue it is does it the next time it looks, within a few seconds."""
    who = h._who()
    b = h._body()
    path = h.app.path_of(b.get("id", ""))
    try:
        h.app.ask_hold(path, bool(b.get("hold")), who)
    except (ValueError, OSError) as exc:
        raise HttpError(400, str(exc)) from None
    h.app.hub_changed(files=False)
    s = next((x for x in h.app.surveys() if os.path.normcase(x.path) == os.path.normcase(path)), None)
    h._json({"ok": True, "survey": _survey_row(h.app, s, _jobs(h.app)) if s else None})


@route("POST", "/api/reprocess")
def _reprocess(h: Handler):
    """Process a survey again on the server (the point cloud doesn't look right)."""
    who = h._who()
    b = h._body()
    path = h.app.path_of(b.get("id", ""))
    from ..core.collect import survey_key
    key = survey_key(path, [h.app.root] + list(h.app.extra_roots))
    try:
        h.app.uploads().reprocess(path, key, str(b.get("preset") or "volumetric"), bool(b.get("careful", True)),
                                  who=who)
    except (RuntimeError, ValueError) as exc:
        raise HttpError(400, str(exc)) from None
    h.app.hub_changed()
    with h.app.survey_lock(path):
        h._json(_survey_json(h.app, h.app.project(path), who))


@route("POST", "/api/send/new")
def _send_new(h: Handler):
    who = h._who()
    b = h._body()
    try:
        uid = h.app.uploads().new(b.get("customer", ""), b.get("site", ""), b.get("section", ""),
                                  b.get("preset", "volumetric"), who)
    except ValueError as exc:
        raise HttpError(400, str(exc)) from None
    h._json({"id": uid})


@route("POST", "/api/send/photo")
def _send_photo(h: Handler):
    """One photo, as the request's body (?id=<upload>&name=<file name>)."""
    h._who()
    q = h._query()
    try:
        n = int(h.headers.get("Content-Length") or -1)
        count = h.app.uploads().put(q.get("id", ""), q.get("name", ""), h.rfile, n)
    except ValueError as exc:
        h.close_connection = True                 # (the rest of the body was not read)
        raise HttpError(400, str(exc)) from None
    h._json({"ok": True, "count": count})


@route("GET", "/api/send")
def _send_state(h: Handler):
    h._who()
    try:
        h._json(h.app.uploads().status(h._query().get("id", "")))
    except ValueError as exc:
        raise HttpError(404, str(exc)) from None


@route("POST", "/api/send/start")
def _send_start(h: Handler):
    h._who()
    try:
        h._json(h.app.uploads().start(str(h._body().get("id") or "")))
    except ValueError as exc:
        raise HttpError(400, str(exc)) from None


# ---------------------------------------------------------------------- hub (core/hub)
def _hub_auth(h: Handler):
    from ..core import hub as H
    given = h.headers.get("X-TPM-Token") or h._query().get("token", "")
    if not H.check_token(given, h.app.hub_token()):
        raise HttpError(403, "The token is not this server's.")


def _hub_rel(h: Handler, rel: str, folder: bool = False) -> str:
    from ..core import hub as H
    try:
        return H.locate([h.app.root] + list(h.app.extra_roots), rel, folder=folder)
    except ValueError as exc:
        raise HttpError(400, str(exc)) from None


@route("GET", "/api/hub/hello")
def _hub_hello(h: Handler):
    _hub_auth(h)
    h._json({"app": APP_NAME, "version": __version__, "server": socket.gethostname(),
             "library": os.path.basename(h.app.root.rstrip("\\/"))})


@route("GET", "/api/hub/live")
def _hub_live(h: Handler):
    """Every computer's runs (their notes, kept in this projects folder) and every task on this server."""
    _hub_auth(h)
    from ..core import livestatus as LS
    notes = []
    for n in LS.read_all([h.app.root]).values():
        n = dict(n)
        n.pop("path", None)
        notes.append(n)
    h._json({"notes": notes, "tasks": h.app.server_tasks(), "server": socket.gethostname(),
             "holds": h.app.holds()})


@route("POST", "/api/hub/note")
def _hub_note(h: Handler):
    """A computer says how one of its runs is going (or that it is over: note null)."""
    _hub_auth(h)
    from datetime import datetime
    from ..core import livestatus as LS
    b = h._body()
    rel = str(b.get("rel") or "").replace("\\", "/").strip("/")
    if not rel or len(rel) > 600 or ".." in rel.split("/"):
        raise HttpError(400, "Bad survey.")
    note = b.get("note")
    if note is not None:
        if not isinstance(note, dict):
            raise HttpError(400, "Bad note.")
        note = {k: v for k, v in note.items() if k != "path"}
        note["rel"] = rel
        note.setdefault("updated", datetime.now().isoformat(timespec="seconds"))
        if not os.path.exists(os.path.join(h.app.root, *rel.split("/"))):
            note["elsewhere"] = True
    LS._write(h.app.root, note, rel)
    h.app.hub_changed(files=False)
    h._json({"ok": True})


@route("GET", "/api/hub/library")
def _hub_library(h: Handler):
    _hub_auth(h)
    h._json(h.app.hub_listing())


@route("GET", "/api/hub/get")
def _hub_get(h: Handler):
    _hub_auth(h)
    f = _hub_rel(h, h._query().get("rel", ""))
    if not os.path.isfile(f):
        raise HttpError(404, "That file is not on the server.")
    st = os.stat(f)
    h.send_response(200)
    h.send_header("Content-Type", "application/octet-stream")
    h.send_header("Content-Length", str(st.st_size))
    h.send_header("X-TPM-Mtime", repr(st.st_mtime))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    with open(f, "rb") as fh:
        while True:
            b = fh.read(1024 * 1024)
            if not b:
                break
            h.wfile.write(b)


@route("POST", "/api/hub/put")
def _hub_put(h: Handler):
    """A file of a survey from another computer (a new survey, or one changed there)."""
    _hub_auth(h)
    from ..core import hub as H
    q = h._query()
    rel = q.get("rel", "")
    _hub_rel(h, rel)
    try:
        n = int(h.headers.get("Content-Length") or -1)
        mt = float(q.get("mtime") or 0) or None
    except ValueError:
        raise HttpError(400, "Bad request.") from None
    if n < 0:
        raise HttpError(411, "No length.")
    dst = _hub_rel(h, rel, folder=True)
    root = next((r for r in [h.app.root] + list(h.app.extra_roots)
                 if os.path.normcase(dst).startswith(os.path.normcase(os.path.abspath(r)) + os.sep)), h.app.root)
    try:
        st = H.save_upload(root, rel, h.rfile, n, mt)
    except ValueError as exc:
        raise HttpError(400, str(exc)) from None
    h.app.hub_changed()
    h._json({"ok": True, "file": st})


@route("POST", "/api/hub/collect")
def _hub_collect(h: Handler):
    """Get results from server: bring a survey's finished run into the library now."""
    _hub_auth(h)
    rel = str(h._body().get("rel") or "").replace("\\", "/").strip("/")
    _hub_rel(h, rel, folder=True)
    h._json(h.app.collector().request(rel))


@route("GET", "/api/hub/collect")
def _hub_collect_state(h: Handler):
    _hub_auth(h)
    rel = h._query().get("rel", "").replace("\\", "/").strip("/")
    _hub_rel(h, rel, folder=True)
    h._json(h.app.collector().status(rel))


def _take_update(h: Handler, who: str):
    try:
        n = int(h.headers.get("Content-Length") or -1)
        st = h.app.updater().receive(h.rfile, n, who=who)
    except ValueError as exc:
        h.close_connection = True
        raise HttpError(400, str(exc)) from None
    h._json(st)


def _auto_state(app) -> dict | None:
    """The Server app updates itself from GitHub: what it says (None: the program-folder server)."""
    fn = getattr(app, "release_status", None)
    if not fn:
        return None
    info = getattr(app, "release_info", None)
    return {"auto": True, "version": __version__, "message": fn(), **(info() if info else {})}


def _auto_check(h: Handler):
    fn = getattr(h.app, "release_check", None)
    if not fn:
        raise HttpError(400, "This server is updated with update zips.")
    fn()
    h._json(_auto_state(h.app))


@route("POST", "/api/hub/update/check")
def _hub_update_check(h: Handler):
    _hub_auth(h)
    _auto_check(h)


@route("POST", "/api/update/check")
def _update_check(h: Handler):
    h._who()
    _auto_check(h)


@route("POST", "/api/update/install")
def _update_install(h: Handler):
    """Install the downloaded version now (the Update pop-up's Install Now), busy or not."""
    h._who()
    fn = getattr(h.app, "release_install", None)
    st = _auto_state(h.app)
    if not fn or not st:
        raise HttpError(400, "This server is updated with update zips.")
    if not st.get("ready"):
        raise HttpError(409, "No new version has been downloaded yet. Check for updates first.")
    fn()
    h._json(st)


@route("POST", "/api/hub/update")
def _hub_update(h: Handler):
    """Update the server: the update zip as the body, from the laptop's app."""
    _hub_auth(h)
    _take_update(h, h._query().get("who", "") or "a computer")


@route("GET", "/api/hub/update")
def _hub_update_state(h: Handler):
    _hub_auth(h)
    h._json(_auto_state(h.app) or h.app.updater().status())


@route("POST", "/api/update")
def _update(h: Handler):
    """Update the server from a phone's browser (signed in)."""
    _take_update(h, h._who())


@route("GET", "/api/update")
def _update_state(h: Handler):
    h._who()
    h._json(_auto_state(h.app) or h.app.updater().status())


@route("POST", "/api/hub/delete")
def _hub_delete(h: Handler):
    """A survey (or one of its files) deleted on another computer: into this library's .tpm-trash."""
    _hub_auth(h)
    from ..core import hub as H
    rel = str(h._body().get("rel") or "")
    src = _hub_rel(h, rel)
    root = next((r for r in [h.app.root] + list(h.app.extra_roots)
                 if os.path.normcase(src).startswith(os.path.normcase(os.path.abspath(r)) + os.sep)), h.app.root)
    photo_roots = []
    try:                                     # photos moved to the archive drive go with the survey
        from ..core import archive as AR
        a = AR.load()
        if a.folder:
            photo_roots.append(a.photos_dir)
    except Exception:  # noqa: BLE001
        pass
    try:
        H.to_trash_with_photos(root, rel, photo_roots)
    except ValueError as exc:
        raise HttpError(400, str(exc)) from None
    h.app.hub_changed()
    h._json({"ok": True})


# ---------------------------------------------------------------------- run
def local_addresses() -> list[str]:
    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in out and not ip.startswith("127."):
                out.append(ip)
    except OSError:
        pass
    return out


class _Server(ThreadingHTTPServer):
    # on Windows, SO_REUSEADDR would let a second copy share the port silently: take it alone instead
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_server(root: str, port: int = 8765, host: str = "0.0.0.0", extra_roots=()) -> ThreadingHTTPServer:
    app = App(root)
    app.extra_roots = [os.path.abspath(r) for r in extra_roots or ()
                       if r and os.path.normcase(os.path.abspath(r)) != os.path.normcase(app.root)]
    app.lib.roots = [app.root] + list(app.extra_roots)
    handler = type("BoundHandler", (Handler,), {"app": app})
    srv = _Server((host, port), handler)
    srv.daemon_threads = True
    srv.app = app
    return srv


def running(port: int = 8765) -> bool:
    """Is a TPM Processing web server (and hub) already answering on this computer?"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def start_background(root: str, port: int = 8765, host: str = "0.0.0.0", extra_roots=()):
    """Serve in a background thread (the desktop program on the processing server). None when the port
    is already taken (the server's own background copy is running) or the folder is missing."""
    if not root or not os.path.isdir(root) or running(port):
        return None
    try:
        srv = make_server(root, port, host, extra_roots)
    except OSError:
        return None
    threading.Thread(target=srv.serve_forever, daemon=True, name="tpm-hub").start()
    threading.Thread(target=srv.app.surveys, kwargs={"fresh": True}, daemon=True).start()
    srv.app.collector().start()
    return srv


def serve(root: str, port: int = 8765, host: str = "0.0.0.0", quiet: bool = False, extra_roots=()):
    if not os.path.isdir(root):
        if quiet:
            return
        raise SystemExit(f"The projects folder was not found: {root}")
    try:
        srv = make_server(root, port, host, extra_roots)
    except OSError:
        if quiet:
            return                          # already running (started at sign-in, or by the program)
        if running(port):
            print(f"{APP_NAME} is already serving the projects to your other computers, phones and tablets:")
            print(f"   http://{socket.gethostname()}:{port}")
            for ip in local_addresses():
                print(f"   http://{ip}:{port}")
            return
        raise
    srv.app.can_restart = True
    srv.app.port = port
    srv.app.collector().start()
    if quiet:
        threading.Thread(target=srv.app.surveys, kwargs={"fresh": True}, daemon=True).start()
        try:
            srv.serve_forever()
        finally:
            srv.server_close()
        return
    print(f"{APP_NAME} {__version__} for your other computers, phones and tablets")
    print(f"Projects folder: {os.path.abspath(root)}")
    print("Open one of these on the phone or tablet (same network, or Tailscale):")
    print(f"   http://{socket.gethostname()}:{port}")
    for ip in local_addresses():
        print(f"   http://{ip}:{port}")
    print("Leave this window open. Press Ctrl+C to stop.")
    threading.Thread(target=srv.app.surveys, kwargs={"fresh": True}, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
