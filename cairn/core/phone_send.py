"""Send photos from a phone or tablet: the flight's photos go to the processing server through the web page,
become a survey in the server's library, and are processed on the server's NodeODM. The results come into
the survey by themselves (core/collect), for every device.

An upload is kept in ``<projects folder>/.tpm-uploads/<id>/`` until it is sent, so a phone that lost its
connection (screen locked, out of signal) picks the same photos again and only the missing ones go up.
Qt-free."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from datetime import datetime

DIR = ".tpm-uploads"
PHOTO_EXT = (".jpg", ".jpeg", ".tif", ".tiff")
MAX_PHOTO = 300 * 1024 * 1024
KEEP_S = 14 * 86400                # unfinished uploads are cleared after this
CHUNK = 1 << 20
PRESETS = ("draft", "standard", "volumetric", "max")


def _safe_name(name: str) -> str:
    name = os.path.basename((name or "").replace("\\", "/"))
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")
    if not name or not name.lower().endswith(PHOTO_EXT):
        raise ValueError("Only JPG or TIF photos can be sent.")
    return name[:120]


def _clean_text(s: str, what: str) -> str:
    s = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", " ", str(s or "")).strip(" .")
    s = re.sub(r"\s+", " ", s)
    if not s:
        raise ValueError(f"Pick or type the {what}.")
    return s[:80]


class Uploads:
    """The uploads of one projects folder, and their sending to the server's NodeODM."""

    def __init__(self, root: str, client_fn, collector=None, node_url: str = ""):
        self.root = os.path.abspath(root)
        self.client_fn = client_fn              # () -> NodeOdmClient of this computer's NodeODM (None if off)
        self.collector = collector
        self.node_url = node_url
        self.lock = threading.Lock()
        self.state: dict[str, dict] = {}        # id -> {"state", "message", "progress", "survey"}

    # ---- the upload's folder
    def _dir(self, uid: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,40}", uid or ""):
            raise ValueError("Unknown upload.")
        return os.path.join(self.root, DIR, uid)

    def _meta(self, uid: str) -> dict:
        try:
            with open(os.path.join(self._dir(uid), "upload.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            raise ValueError("Unknown upload (it was sent or cleared).") from None

    def new(self, customer: str, site: str, section: str = "", preset: str = "volumetric", who: str = "") -> str:
        from .library import DEFAULT_SECTION
        meta = {"customer": _clean_text(customer, "customer"), "site": _clean_text(site, "site"),
                "section": _clean_text(section or DEFAULT_SECTION, "section"),
                "preset": preset if preset in PRESETS else "volumetric", "who": who or "",
                "created": time.time()}
        uid = secrets.token_urlsafe(12)
        d = self._dir(uid)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "upload.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        self.cleanup()
        return uid

    def photos(self, uid: str) -> dict:
        """{name: size} received so far."""
        d = self._dir(uid)
        out = {}
        try:
            for e in os.scandir(d):
                if e.is_file() and e.name.lower().endswith(PHOTO_EXT):
                    out[e.name] = e.stat().st_size
        except OSError:
            pass
        return out

    def put(self, uid: str, name: str, stream, length: int) -> int:
        """Save one photo (through a .part file). Returns how many photos the upload has."""
        self._meta(uid)
        name = _safe_name(name)
        if length <= 0 or length > MAX_PHOTO:
            raise ValueError("That photo is empty or too big.")
        d = self._dir(uid)
        dst = os.path.join(d, name)
        part = f"{dst}.{threading.get_ident()}.part"
        left = length
        try:
            with open(part, "wb") as f:
                while left > 0:
                    b = stream.read(min(CHUNK, left))
                    if not b:
                        raise ValueError("The photo stopped part way.")
                    f.write(b)
                    left -= len(b)
            os.replace(part, dst)
        finally:
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
        return len(self.photos(uid))

    def status(self, uid: str) -> dict:
        with self.lock:
            st = dict(self.state.get(uid) or {})
        if not st:
            try:
                meta = self._meta(uid)
            except ValueError:
                return {"state": "gone", "message": "This upload was sent or cleared."}
            st = {"state": "receiving", "message": "", "progress": 0, "meta": meta}
        st["photos"] = self.photos(uid) if st.get("state") in ("receiving", None) else {}
        return st

    def _set(self, uid, **kw):
        with self.lock:
            self.state.setdefault(uid, {}).update(kw)

    def cleanup(self, now: float | None = None):
        now = now or time.time()
        base = os.path.join(self.root, DIR)
        try:
            entries = list(os.scandir(base))
        except OSError:
            return
        for e in entries:
            try:
                if e.is_dir() and now - e.stat().st_mtime > KEEP_S:
                    shutil.rmtree(e.path, ignore_errors=True)
            except OSError:
                pass

    # ---- sending
    def start(self, uid: str) -> dict:
        meta = self._meta(uid)
        if len(self.photos(uid)) < 5:
            raise ValueError("Send at least 5 photos of the flight.")
        with self.lock:
            if (self.state.get(uid) or {}).get("state") in ("preparing", "sending"):
                return dict(self.state[uid])
            self.state[uid] = {"state": "preparing", "message": "Reading the photos", "progress": 0, "meta": meta}
        threading.Thread(target=self._send, args=(uid, meta), daemon=True, name=f"phone-send-{uid}").start()
        return self.status(uid)

    def _send(self, uid: str, meta: dict):
        try:
            survey = self.send_now(uid, meta, lambda pc, msg: self._set(uid, progress=pc, message=msg,
                                                                            state="sending" if pc >= 10 else "preparing"))
            self._set(uid, state="processing", progress=100, survey=survey,
                      message="Processing on the server. The results come into the survey by themselves.")
        except Exception as exc:  # noqa: BLE001
            self._set(uid, state="failed", message=str(exc) or exc.__class__.__name__)

    def _start_run(self, p, client, key, name, preset, who, extra, on_upload=None) -> str:
        from ..engine import odm
        from .collect import tag
        from .serverhost import SENDER_MARK
        opt = odm.OdmOptions(preset=preset, extra_args=extra)
        uuid = client.init_task(f"{tag(name, key)}{SENDER_MARK}{who} (phone)", opt)
        files = [m.path for m in p.images]
        client.upload(uuid, files, 0, on_upload=lambda done, *_a: on_upload and on_upload(done))
        client.commit(uuid)
        client.check_settings(uuid)
        p.processing = {"engine": "nodeodm", "node": self.node_url, "task": uuid, "preset": preset,
                        "sent_from": f"{who} (phone)", "sent": time.time(), "extra_args": extra,
                        "pending": True}         # (its results not in yet: the old ones, if any, stay till then)
        return uuid

    @staticmethod
    def _photos_here(p, project_path: str) -> list:
        """The survey's photos on this computer (its project may have been made on another one), or []."""
        folder = os.path.dirname(os.path.abspath(project_path))
        out = []
        for m in p.images or []:
            name = os.path.basename(str(m.path).replace("\\", "/"))
            for c in (m.path, os.path.join(folder, "Images", name),
                      os.path.join(p.images_dir or "", name) if p.images_dir else ""):
                if c and os.path.isfile(c):
                    m.path = c
                    out.append(m)
                    break
            else:
                return []
        return out

    def reprocess(self, project_path: str, key: str, preset: str = "volumetric", careful: bool = True,
                  who: str = "") -> str:
        """Process a survey again on this server from its photos (asked from a phone: "doesn't look right")."""
        from ..engine import odm
        from . import serverhost as SH
        from .project import Project
        client = self.client_fn()
        if client is None:
            raise RuntimeError("The server's processing (NodeODM) is not running. Start it on the server "
                               "(processing_server.bat), then try again.")
        p = Project.load(project_path)
        try:
            pr = p.processing or {}
            if pr.get("task"):
                try:
                    live = {j.uuid: j.status for j in SH.list_jobs(client)}
                except Exception:  # noqa: BLE001
                    live = {}
                if live.get(pr["task"]) in ("waiting", "running"):
                    raise RuntimeError("This survey is already processing on the server.")
            if not p.images:
                raise RuntimeError("This survey has no photos listed.")
            if not self._photos_here(p, project_path):
                where = str(pr.get("sent_from") or "the computer that sent it")
                raise RuntimeError(f"The server doesn't have this survey's photos (they are on {where}). "
                                   "Process it again from that computer (Projects > Process again).")
            extra = odm.FLIP_RETRY_ARGS if careful else ""
            name = os.path.splitext(os.path.basename(project_path))[0]
            uuid = self._start_run(p, client, key, name, preset if preset in PRESETS else "volumetric",
                                   who or "phone", extra)
            from . import activity
            activity.log(p, activity.PROCESSING, "again on the processing server" +
                         (" (careful alignment)" if careful else ""), who=who)
            p.save()
        finally:
            p.close()
        if self.collector is not None:
            self.collector.expect(key)
        return uuid

    def resend(self, project_path: str, key: str, extra: str):
        """Process a phone-sent survey's photos again on this server (its run came out upside down)."""
        from .project import Project
        client = self.client_fn()
        if client is None:
            raise RuntimeError("the server's processing (NodeODM) is not running")
        p = Project.load(project_path)
        try:
            pr = p.processing or {}
            if "(phone)" not in str(pr.get("sent_from", "")):
                raise RuntimeError("its photos were sent from a computer: process it again from there")
            if extra in str(pr.get("extra_args", "")):
                raise RuntimeError("the careful alignment was already tried")
            if not self._photos_here(p, project_path):
                raise RuntimeError("its photos are not on the server")
            name = os.path.splitext(os.path.basename(project_path))[0]
            self._start_run(p, client, key, name, pr.get("preset") or "volumetric",
                            str(pr.get("sent_from", "phone")).replace(" (phone)", ""), extra)
            from . import activity
            activity.log(p, activity.PROCESSING, "again on the processing server: the first run came out "
                                                 "upside down")
            p.save()
        finally:
            p.close()

    def send_now(self, uid: str, meta: dict, progress=None) -> str:
        """Make the survey from the photos and start it on the server's NodeODM. Returns the survey's
        path inside the projects folder (its id on the web page)."""
        from . import library as L
        from .batch import earlier_survey_with_piles
        from .collect import survey_key
        from .exif import read_many, summarize
        from .project import Project
        say = progress or (lambda pc, msg: None)
        d = self._dir(uid)
        names = sorted(self.photos(uid))
        from .exif import damaged_photos
        say(1, "Checking the photos")
        bad = {os.path.basename(b) for b in damaged_photos([os.path.join(d, n) for n in names])}
        if len(bad) > max(3, 0.1 * len(names)):
            raise RuntimeError(f"{len(bad)} of {len(names)} photos came in damaged. Send them again.")
        names = [n for n in names if n not in bad]
        metas = read_many([os.path.join(d, n) for n in names])
        with_gps = sum(1 for m in metas if getattr(m, "lat", None) not in (None, 0, 0.0))
        if with_gps < 0.8 * len(metas):
            raise RuntimeError(
                f"Only {with_gps} of {len(metas)} photos have their GPS location. On an iPhone, pick the photos "
                "in the Files app (Browse), not from Photos: Photos takes the location off when it shares them.")
        stamps = sorted(m.timestamp for m in metas if getattr(m, "timestamp", ""))
        day = stamps[0][:10] if stamps else datetime.now().strftime("%Y-%m-%d")
        client = self.client_fn()
        if client is None:
            raise RuntimeError("The server's processing (NodeODM) is not running. Start it on the server "
                               "(processing_server.bat), then try again: the photos stay here.")
        say(4, "Making the survey")
        path = L.survey_path(self.root, meta["customer"], meta["site"], day, meta["section"])
        if os.path.exists(path):
            p = Project.load(path)
        else:
            p = L.create_survey(self.root, meta["customer"], meta["site"], day, section=meta["section"])
            prev = earlier_survey_with_piles(p)
            if prev:
                old = Project.load(prev)
                try:
                    p.inherit_settings(old)
                finally:
                    old.close()
                p.previous_survey = prev
        try:
            folder = os.path.dirname(os.path.abspath(p.path))
            imgs = os.path.join(folder, "Images")
            os.makedirs(imgs, exist_ok=True)
            for n, m in zip(names, metas):
                dst = os.path.join(imgs, n)
                os.replace(os.path.join(d, n), dst)
                m.path = dst
            p.images_dir = imgs
            p.images = metas
            key = survey_key(p.path, [self.root])
            who = meta.get("who") or "phone"
            say(8, "Starting the run on the server")
            files = [m.path for m in metas]
            self._start_run(p, client, key, meta["site"] + " " + day, meta["preset"], who, "", lambda done: say(
                10 + int(85 * done / max(len(files), 1)), f"Handing the photos to processing: {done} of {len(files)}"))
            from . import activity
            activity.log(p, activity.PROCESSING, "on the processing server, sent from a phone",
                         who=meta.get("who") or "")
            fs = summarize(metas)
            p.save()
        finally:
            p.close()
        shutil.rmtree(d, ignore_errors=True)
        if self.collector is not None:
            self.collector.expect(key)
        say(100, f"{len(files)} photos ({fs.count} read) are processing on the server")
        return os.path.relpath(path, self.root).replace(os.sep, "/")
