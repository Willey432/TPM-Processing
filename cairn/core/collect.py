"""Results for every device: a survey's finished run on the processing server is brought into the library
whoever sent it.

Before, only the computer that sent a survey downloaded its results (into its own copy of the survey) and
then deleted the run from the server. Another computer, or the server's own copy, kept saying "Not
processed yet". Now:

* **The run says which survey it is for.** A survey sent from a projects library names its NodeODM task
  "<site> <date> [<Customer/Site/…/date>] · from <computer>", the survey's place in the library, which is
  the same on every device.
* **The server collects.** The program on the processing server (the hub) looks at its NodeODM's finished
  runs. When its own copy of the survey still lacks a run's results some time after the run finished
  (``GRACE_S``: the sender gets the first go, and its copy comes up through the library), it downloads the
  results into its library, measures the survey's piles on them, and every device gets them from there.
  Once its copy has them, it deletes the run from NodeODM (the sender leaves that to it).
* **Get results from server.** Any device can ask for a survey's results now: the server collects them at
  once (no waiting), or, with no hub, the device downloads them from NodeODM itself.

NodeODM deletes runs on its own after a while (processing_server.bat: 14 days), so results not collected by
then are gone and the survey has to be processed again. Qt-free."""
from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
from dataclasses import dataclass, field

GRACE_S = 30 * 60              # the sender's head start before the server collects a finished run itself
POLL_S = 60.0                  # how often the server looks at its finished runs
KEY_RE = re.compile(r"\s*\[([^\[\]]+)\]\s*$")
PROJECT_EXTS = (".tpm", ".cairn")


# ------------------------------------------------------------------ the survey a run is for
def survey_key(project_path: str, roots) -> str:
    """The survey's folder inside its projects library ("Acme/North Pit/2026-12-01"), the same on every
    device, or "" when the survey isn't in one of ``roots``."""
    from .livestatus import root_of
    if not project_path:
        return ""
    folder = os.path.dirname(os.path.abspath(project_path))
    root = root_of(folder, roots)
    if not root or os.path.normcase(root) == os.path.normcase(folder):
        return ""
    return os.path.relpath(folder, root).replace(os.sep, "/")


def tag(name: str, key: str) -> str:
    """A task name with the survey's key on it."""
    key = (key or "").replace("[", "(").replace("]", ")").strip("/ ")
    return f"{name} [{key}]" if key else name


def split_key(name: str) -> tuple[str, str]:
    """'Conroe 2026-12-09 [Acme/Conroe/2026-12-01]' -> ('Conroe 2026-12-09', 'Acme/Conroe/2026-12-01')."""
    name = name or ""
    m = KEY_RE.search(name)
    if not m:
        return name.strip(), ""
    return name[:m.start()].strip(), m.group(1).strip().strip("/")


def project_in(folder: str) -> str:
    """The project file in a survey folder ('' if none)."""
    try:
        return next((os.path.join(folder, f) for f in sorted(os.listdir(folder))
                     if f.lower().endswith(PROJECT_EXTS)), "")
    except OSError:
        return ""


def read_state(project_path: str, exists=os.path.exists) -> dict:
    """What a survey's project says about its processing, without loading it:
    {"task", "applied" (epoch s), "surface" (its DSM is on this computer)}."""
    try:
        with open(project_path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    proc = d.get("processing") or {}
    dsm = d.get("dsm_path") or ""
    if dsm and not os.path.isabs(dsm):
        dsm = os.path.normpath(os.path.join(os.path.dirname(project_path), dsm))
    try:
        applied = float(proc.get("applied") or 0)
    except (TypeError, ValueError):
        applied = 0.0
    return {"task": str(proc.get("task") or ""), "applied": applied, "has_dsm": bool(dsm),
            "surface": bool(dsm) and exists(dsm), "pending": bool(proc.get("pending"))}


def already_applied(project_path: str, uuid: str) -> bool:
    """The survey's project already has this run's results (collected by the server, come down through
    the library): the device that sent it needn't download them again."""
    if not project_path or not uuid:
        return False
    st = read_state(project_path)
    return st.get("task") == uuid and st.get("has_dsm", False) and not st.get("pending", False)


def wants(state: dict, job) -> bool:
    """Should a survey (``read_state``) get this finished run's (a serverhost.ServerJob) results?"""
    if not state:
        return False
    if state.get("task") == job.uuid:
        return not state.get("surface") or state.get("pending", False)   # (pending: processed again)          # its results, but their files never arrived here
    if not state.get("surface"):
        return True
    return job.created > state.get("applied", 0.0)     # a newer run (processed again)


def match(jobs, key: str = "", uuid: str = ""):
    """The finished run for a survey (the one its project names, or one sent for it): the newest."""
    cands = [j for j in jobs if j.status == "finished" and (
        (uuid and j.uuid == uuid) or (key and getattr(j, "key", "") == key))]
    return max(cands, key=lambda j: j.created) if cands else None


# ------------------------------------------------------------------ bringing results in
def apply(project_path: str, outs: dict, job, node_url: str = "", log=print) -> dict:
    """Fill a survey in from a finished run's outputs (``odm.collect_outputs``): its surfaces, photo map
    and point cloud, its quality, and its piles measured on them (as when the sender brings them in)."""
    from .batch import BatchJob, BatchSettings, build_site_project, survey_job_info
    try:
        info = survey_job_info(project_path)
    except Exception:  # noqa: BLE001
        info = {"customer": "", "site": "", "images_dir": "", "previous": ""}
    folder = os.path.dirname(os.path.abspath(project_path))
    bj = BatchJob(id=f"collect-{job.uuid[:8]}", site=info.get("site") or os.path.basename(folder),
                  images_dir=info.get("images_dir") or "", out_dir=folder, customer=info.get("customer") or "",
                  template=info.get("previous") or "", preset=getattr(job, "preset", "") or "",
                  node=node_url, task_uuid=job.uuid, project_path=os.path.abspath(project_path),
                  auto_detect=False, added_by=getattr(job, "sender", "") or "Server")
    outs = dict(outs, run_s=getattr(job, "run_s", 0) or 0)       # the server's own processing time
    return build_site_project(bj, BatchSettings(), outs, log=log)


def collect(project_path: str, client, job, node_url: str = "", progress=None, cancelled=lambda: False,
            log=print) -> dict:
    """Download a finished run (``job``, a serverhost.ServerJob) from NodeODM into the survey's
    processing folder and bring it into the survey. progress(percent, message)."""
    from ..engine import odm
    folder = os.path.dirname(os.path.abspath(project_path))
    dest = os.path.join(folder, "processing")
    say = progress or (lambda pc, msg: None)
    odm.check_not_flipped(client, job.uuid, getattr(job, "extra_args", ""))
    say(0, "Downloading the results")
    client.download(job.uuid, dest,
                    lambda pc, done, total: say(int(0.9 * pc), f"Downloading the results {pc}%"),
                    cancelled=cancelled)
    try:
        lines = client.output(job.uuid, 0)
        if lines:
            with open(os.path.join(folder, "processing_log.txt"), "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
    except Exception:  # noqa: BLE001  (the log is a nice-to-have)
        pass
    outs = odm.collect_outputs(dest)
    if "dsm" not in outs:
        raise RuntimeError("The run's results have no surface (DSM). " + odm.why_no_surface(dest))
    say(92, "Measuring the piles")
    r = apply(project_path, outs, job, node_url, log=log)
    say(100, "Done")
    return r


def find_and_collect(project_path: str, nodes, key: str = "", progress=None, cancelled=lambda: False,
                     client_factory=None) -> str:
    """On a device without the hub: look on every server (``nodes``: [(url, token)]) for the survey's
    finished run and download it here. Returns a message for the person."""
    from ..engine.odm import NodeOdmClient
    from . import serverhost as SH
    make = client_factory or (lambda url, tok: NodeOdmClient(url, tok, retries=1))
    st = read_state(project_path)
    errors = []
    for url, tok in nodes:
        try:
            client = make(url, tok)
            jobs = SH.list_jobs(client)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
            continue
        job = match(jobs, key, st.get("task", ""))
        if job is None:
            continue
        if not wants(st, job):
            return "This survey already has the results of its latest run."
        collect(project_path, client, job, url, progress=progress, cancelled=cancelled)
        return f"Results of the run from {SH.age(job.created)} were brought in."
    if errors and len(errors) == len(nodes):
        raise RuntimeError("The server could not be reached. " + errors[0])
    return NOT_FOUND


def get_results(project_path: str, hub=None, folder: str = "", fetch=None, nodes=(), key: str = "",
                progress=None, cancelled=lambda: False, sleep=time.sleep, wait_s: float = 3600) -> str:
    """Get results from server, on any device. With the hub (``hub``: a HubClient, ``folder``: the survey's
    folder in the library, ``fetch()``: bring the survey's files down from the library): if the server's
    library has the survey's surface it comes down; else the server brings the finished run into its
    library and it comes down from there. Without it, the device downloads the run from NodeODM itself
    (``nodes``: [(url, token)]). Returns a message for the person."""
    say = progress or (lambda pc, msg: None)
    if hub is not None and folder:
        say(0, "Looking in the server's library")
        if fetch:
            fetch()
        if read_state(project_path).get("surface"):
            return "The survey's results came down from the server's library."
        try:
            s = hub.collect(folder)
        except Exception as exc:  # noqa: BLE001
            if "older" not in str(exc) or not nodes:
                raise
            s = None                       # the server's program is older: go to NodeODM directly
        if s is not None:
            t0 = time.time()
            while s.get("state") in ("looking", "working", "idle") and time.time() - t0 < wait_s:
                if cancelled():
                    raise RuntimeError("Cancelled")
                say(int(0.8 * float(s.get("progress") or 0)), "On the server: " + (s.get("message") or "waiting"))
                sleep(2.0)
                s = hub.collect_state(folder)
            st = s.get("state")
            if st == "ready":
                say(85, "Bringing the results down")
                if fetch:
                    fetch()
                return "The results were brought into the library; they are on this computer now."
            if st == "failed":
                raise RuntimeError(s.get("message") or "The server could not bring the results in.")
            if st == "none" and not nodes:
                return s.get("message") or NOT_FOUND
            if st not in ("none",):
                return "The server is still bringing the results in; try again in a few minutes."
    return find_and_collect(project_path, nodes, key, progress=progress, cancelled=cancelled)


NOT_FOUND = ("No finished run for this survey was found on the server. It may still be processing, it may "
             "have been sent before this version of TPM Processing, or the server has cleaned it up (it keeps "
             "runs for 14 days). Process the survey again to get its results.")


# ------------------------------------------------------------------ the server's collector
@dataclass
class Collector:
    """On the processing server: brings every finished run on its NodeODM into its projects library."""
    roots_fn: object                         # () -> [projects folders]
    client_fn: object                        # () -> NodeOdmClient of this computer's NodeODM (None: not running)
    on_change: object = None                 # (files changed) -> None
    node_url: str = ""
    grace_s: float = GRACE_S
    busy_fn: object = None                   # (uuid) -> True while the sender is still bringing it in
    resend_fn: object = None                 # (project path, key, extra args) -> run it again on this server
    seen: dict = field(default_factory=dict)     # uuid -> when first seen finished
    state: dict = field(default_factory=dict)    # survey key -> {"state", "message", "progress"}
    asked: set = field(default_factory=set)      # survey keys someone asked for (no waiting)
    expected: set = field(default_factory=set)   # surveys the server sent itself (from a phone): no sender to wait for
    flipped: set = field(default_factory=set)    # runs that came out upside down (not collected)

    def __post_init__(self):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self._thread = None
        self._stop = threading.Event()
        self.node_url = self.node_url or f"http://{socket.gethostname()}:3000"

    # ---- asked by a device (Get results from server)
    def request(self, key: str) -> dict:
        key = key.strip("/")
        with self.lock:
            self.asked.add(key)
            self.state[key] = {"state": "looking", "message": "Looking for the survey's run on the server",
                               "progress": 0, "t": time.time()}
        self.wake.set()
        return self.status(key)

    def expect(self, key: str):
        """A run this server started itself (photos sent from a phone): bring it in as soon as it finishes."""
        with self.lock:
            self.expected.add(key.strip("/"))
        self.wake.set()

    def status(self, key: str) -> dict:
        with self.lock:
            s = dict(self.state.get(key.strip("/")) or {"state": "idle", "message": "", "progress": 0})
        s.pop("t", None)
        return s

    def _set(self, key, state, message="", progress=0):
        with self.lock:
            self.state[key] = {"state": state, "message": message, "progress": progress, "t": time.time()}

    # ---- the loop
    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="tpm-collect")
            self._thread.start()

    def stop(self):
        self._stop.set()
        self.wake.set()

    def _loop(self):
        time.sleep(5)
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:  # noqa: BLE001  (NodeODM not running, a survey being written …)
                pass
            self.wake.wait(POLL_S)
            self.wake.clear()

    def _resend(self, key, proj, j, client, exc) -> bool:
        """A run that came out upside down: process the survey's photos again with the careful alignment
        when this server has them (photos sent from a phone); otherwise say how to."""
        from ..engine import odm
        if self.resend_fn is None or j.uuid in self.flipped:
            if j.uuid not in self.flipped:
                self.flipped.add(j.uuid)
            self._set(key, "failed", f"{exc}. Process it again: its results were not used.")
            return False
        self.flipped.add(j.uuid)
        try:
            self.resend_fn(proj, key, odm.FLIP_RETRY_ARGS)
        except Exception as e:  # noqa: BLE001
            self._set(key, "failed", f"{exc}, and it could not be sent again: {e}")
            return False
        try:
            client.remove(j.uuid)
        except Exception:  # noqa: BLE001
            pass
        self._set(key, "working", f"{exc}: processing it again with the careful alignment", 0)
        with self.lock:
            self.expected.add(key)
        return True

    def _survey(self, key: str) -> str:
        from .hub import locate
        try:
            folder = locate(self.roots_fn(), key, folder=True)
        except ValueError:
            return ""
        return project_in(folder) if os.path.isdir(folder) else ""

    def run_once(self, now: float | None = None) -> list[str]:
        """One look at the finished runs. Returns the survey keys brought in."""
        from ..engine import odm
        from . import serverhost as SH
        now = time.time() if now is None else now
        with self.lock:
            asked = set(self.asked)
            self.asked.clear()
        client = self.client_fn()
        if client is None:
            for k in asked:
                self._set(k, "failed", "The server's processing (NodeODM) is not running.")
            return []
        jobs = SH.list_jobs(client)
        done = [j for j in jobs if j.status == "finished"]
        for j in done:
            self.seen.setdefault(j.uuid, now)
        live = {j.uuid for j in done}
        for u in [u for u in self.seen if u not in live]:
            self.seen.pop(u, None)
        brought = []
        handled = set()
        # newest run of each survey first; the ones asked for whatever their age
        for j in sorted(done, key=lambda j: -j.created):
            key = getattr(j, "key", "")
            if not key or key in handled:
                continue
            handled.add(key)
            if j.uuid in self.flipped and key not in asked:
                continue                              # upside down: not brought in (said so already)
            proj = self._survey(key)
            if not proj:
                if key in asked:
                    self._set(key, "none", "The server's library has no such survey.")
                continue
            st = read_state(proj)
            if not wants(st, j):
                if st.get("task") == j.uuid and st.get("surface") and now - self.seen[j.uuid] >= self.grace_s:
                    try:
                        client.remove(j.uuid)        # in the library for good: free the server's disk
                    except Exception:  # noqa: BLE001
                        pass
                if key in asked:
                    self._set(key, "ready", "The survey already has its results.", 100)
                continue
            if key not in asked and key not in self.expected:
                if now - self.seen[j.uuid] < self.grace_s:
                    continue                          # the sender's turn first
                if self.busy_fn and self.busy_fn(j.uuid):
                    continue                          # the sender is bringing it in now
                from .editlock import holder
                if holder(proj):
                    continue                          # open on a computer: not changed under its feet
            try:
                collect(proj, client, j, self.node_url,
                        progress=lambda pc, msg, k=key: self._set(k, "working", msg, pc), log=lambda m: None)
            except odm.FlippedRun as exc:
                if not self._resend(key, proj, j, client, exc):
                    continue
                continue
            except Exception as exc:  # noqa: BLE001
                self._set(key, "failed", str(exc) or exc.__class__.__name__)
                continue
            self._set(key, "ready", "Results brought in", 100)
            self.expected.discard(key)
            brought.append(key)
            if self.on_change:
                self.on_change()
        # a survey asked for by its own run's id (sent before runs said which survey they were for)
        for key in asked - handled:
            proj = self._survey(key)
            st = read_state(proj) if proj else {}
            if st.get("surface"):
                self._set(key, "ready", "The survey already has its results.", 100)
                continue
            j = next((x for x in done if st and x.uuid == st.get("task")), None)
            if j is None:
                self._set(key, "none", NOT_FOUND)
                continue
            try:
                collect(proj, client, j, self.node_url,
                        progress=lambda pc, msg, k=key: self._set(k, "working", msg, pc), log=lambda m: None)
            except Exception as exc:  # noqa: BLE001
                self._set(key, "failed", str(exc) or exc.__class__.__name__)
                continue
            self._set(key, "ready", "Results brought in", 100)
            brought.append(key)
            if self.on_change:
                self.on_change()
        return brought
