"""Batch queue: process many sites unattended, then build each project and report.

Every job is one site flight. The runner sends jobs to one or more NodeODM
servers (or a ClusterODM load balancer, which looks like one big NodeODM),
downloads the results and then, on this PC:

1. builds a TPM Processing project for the site,
2. brings in the stockpiles: the toes from the site's previous survey (the
   job's *template* project) or, without one, auto-detected piles,
3. computes every volume,
4. writes the stockpile report (CSV / Excel / PDF / PNG) and, when there is a
   previous survey, a cut/fill change report against it,
5. lists anything a person should check ("review notes").

A finished job stops at *Ready for review*. Nothing is sent to a customer
until someone opens the project, checks it and approves it; approving copies
the report files to the delivery folder.

The queue is a JSON file saved after every change, so closing the program (or
a power cut) loses nothing: tasks keep running on the servers and the runner
picks them up again when it is restarted.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
import uuid as _uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime

from .. import APP_NAME, PROJECT_EXT
from ..engine import odm

ACTIVE = ("uploading", "processing", "downloading", "reporting")
ON_NODE = ("uploading", "processing", "downloading")
FINISHED = ("review", "delivered", "failed", "cancelled")
STATUS_LABELS = {
    "queued": "Queued", "held": "On hold", "uploading": "Uploading", "processing": "Processing",
    "downloading": "Downloading", "reporting": "Building report", "review": "Ready for review",
    "delivered": "Delivered", "failed": "Failed", "cancelled": "Cancelled",
}
OFFLINE_WAIT_MAX_S = 300       # longest wait between tries while a server can't be reached


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _size(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit == "bytes" else f"{n:,.1f} {unit}"
        n /= 1024.0
    return ""


def _duration(sec: float) -> str:
    sec = max(0, int(sec))
    if sec < 90:
        return f"{sec} s"
    if sec < 5400:
        return f"{round(sec / 60)} min"
    return f"{sec // 3600} h {sec % 3600 // 60:02d} min"


class Cancelled(Exception):
    pass


class Stopped(Exception):
    """The runner is shutting down; the job resumes next time."""


@dataclass
class Node:
    url: str
    token: str = ""
    slots: int = 1             # jobs processed at the same time on this server
    enabled: bool = True
    label: str = ""

    @property
    def name(self) -> str:
        return self.label or self.url


@dataclass
class BatchSettings:
    preset: str = "standard"
    output_root: str = ""          # survey library: each site gets <root>/<customer>/<site>/<date>/
    delivery_root: str = ""        # approved reports are copied to <root>/<customer>/<site>_<date>/
    split_threshold: int = 1500    # sites with more images are processed in sub-models (0 = never)
    split_size: int = 400
    split_overlap_m: int = 100
    prefetch: bool = True          # upload the next site while the server is still busy
    remove_from_node: bool = True  # delete the task on the server after downloading it
    units: str = "us"
    company: str = ""
    company_contact: str = ""
    prepared_by: str = ""
    logo_path: str = ""
    csv: bool = True
    xlsx: bool = True
    pdf: bool = True
    png: bool = True
    min_rtk_fixed_pct: float = 95.0


@dataclass
class BatchJob:
    id: str
    site: str
    images_dir: str
    out_dir: str
    customer: str = ""
    template: str = ""             # previous survey of this site (its project file)
    preset: str = ""               # "" = the queue's default
    extra_args: str = ""
    gcp_file: str = ""
    auto_detect: bool = True       # detect piles when there is no template
    change_report: bool = True     # cut/fill change report vs the template's surface
    status: str = "queued"
    progress: float = 0.0
    message: str = ""
    node: str = ""
    node_pref: str = ""            # send it to this server (its address) when there are several
    task_uuid: str = ""
    uploaded: int = 0              # photos already on the server (an interrupted upload resumes here)
    log_line: int = 0
    image_count: int = 0
    offline_since: str = ""        # the server couldn't be reached since then (the job waits)
    added: str = field(default_factory=_now)
    started: str = ""
    finished: str = ""
    project_path: str = ""
    report_dir: str = ""
    report_files: list = field(default_factory=list)
    summary: str = ""
    review_notes: list = field(default_factory=list)
    delivered_to: str = ""
    added_by: str = ""             # who sent it (the person signed in)
    survey_key: str = ""           # the survey's folder in the projects library (the server collects it too)

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)

    @property
    def log_path(self) -> str:
        return os.path.join(self.out_dir, "processing_log.txt")

    @property
    def processing_dir(self) -> str:
        return os.path.join(self.out_dir, "processing")


def _secs_since(iso: str) -> float:
    try:
        return max(0.0, (datetime.now() - datetime.fromisoformat(iso)).total_seconds())
    except (TypeError, ValueError):
        return 0.0


LIGHTER_ARGS = "--max-concurrency 4 --mesh-size 100000"     # the retry after running out of memory


# --------------------------------------------------------------------- queue
def overall_progress(server_pct: float) -> float:
    """A survey's progress, the same on every page and device: photos up 0–10 %, the server's processing
    10–90 %, results down 90–95 %, project and report 95–100 %. ``server_pct`` is NodeODM's own 0–100."""
    return 10.0 + 0.8 * max(0.0, min(100.0, float(server_pct or 0)))


class BatchQueue:
    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.jobs: list[BatchJob] = []
        self.nodes: list[Node] = []
        self.settings = BatchSettings()
        self.site_history: dict[str, dict] = {}   # site -> {"customer", "project"}
        self.lock = threading.RLock()
        self.save_error = ""                       # why the last save didn't work ("" when it did)

    @classmethod
    def load(cls, path: str) -> "BatchQueue":
        q = cls(path)
        if not os.path.exists(path):
            return q
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        q.settings = BatchSettings(**{k: v for k, v in d.get("settings", {}).items()
                                      if k in BatchSettings.__dataclass_fields__})
        q.nodes = [Node(**{k: v for k, v in n.items() if k in Node.__dataclass_fields__})
                   for n in d.get("nodes", [])]
        q.jobs = [BatchJob(**{k: v for k, v in j.items() if k in BatchJob.__dataclass_fields__})
                  for j in d.get("jobs", [])]
        q.site_history = d.get("site_history", {})
        return q

    def save(self):
        with self.lock:
            d = {"app": f"{APP_NAME} batch queue", "format": 1, "settings": asdict(self.settings),
                 "nodes": [asdict(n) for n in self.nodes], "jobs": [asdict(j) for j in self.jobs],
                 "site_history": self.site_history}
            from .fileio import write_json
            try:
                write_json(self.path, d, indent=1)
                self.save_error = ""
            except OSError as exc:      # (kept in memory: saved with the next change; a run carries on)
                self.save_error = str(exc)
                return False
            return True

    def job(self, job_id: str) -> BatchJob | None:
        return next((j for j in self.jobs if j.id == job_id), None)

    def default_out_dir(self, site: str, day: str | None = None, customer: str = "") -> str:
        """<library>/<Customer>/<Site>/<date>, the same layout as the Projects page."""
        from .library import folder_name
        root = self.settings.output_root or os.path.join(os.path.dirname(self.path), "Sites")
        base = os.path.join(root, folder_name(customer, "No customer"), folder_name(site, "Site"),
                            day or datetime.now().date().isoformat())
        out, n = base, 2
        taken = {os.path.normcase(j.out_dir) for j in self.jobs}
        while os.path.normcase(out) in taken or (os.path.exists(out) and os.listdir(out)):
            out = f"{base}_{n}"
            n += 1
        return out

    def add_job(self, site: str, images_dir: str, **kw) -> BatchJob:
        with self.lock:
            hist = self.site_history.get(site, {})
            kw.setdefault("customer", hist.get("customer", ""))
            if "template" not in kw and hist.get("project") and os.path.exists(hist["project"]):
                kw["template"] = hist["project"]
            if "template" not in kw and self.settings.output_root and os.path.isdir(self.settings.output_root):
                try:    # the site's latest survey in the library (e.g. one made by hand)
                    from .library import Library
                    lib = Library([self.settings.output_root])
                    lib.scan()
                    prev = lib.previous_of(kw.get("customer", ""), site, "9999-12-31")
                    if prev is not None:
                        kw["template"] = prev.path
                        kw["customer"] = kw.get("customer") or prev.customer
                except Exception:  # noqa: BLE001
                    pass
            out_dir = kw.pop("out_dir", "") or self.default_out_dir(site, customer=kw.get("customer", ""))
            j = BatchJob(id=_uuid.uuid4().hex[:10], site=site, images_dir=os.path.abspath(images_dir),
                         out_dir=os.path.abspath(out_dir), **kw)
            self.jobs.append(j)
            self.save()
            return j

    def add_survey(self, project_path: str, node_url: str = "", **kw) -> BatchJob:
        """Process a survey made beforehand (Projects › New survey…) on a server: its photos are
        uploaded, and the results, piles and reports come back into its own folder and project."""
        path = os.path.abspath(project_path)
        with self.lock:
            for j in self.jobs:
                if j.project_path and os.path.normcase(j.project_path) == os.path.normcase(path) and (
                        j.status in ("queued", "held") + ACTIVE):
                    return j                                   # already on its way
        info = survey_job_info(path)
        if not info["images_dir"]:
            raise RuntimeError("This survey has no photos. Add the flight's photos on the Photos & processing page first.")
        # piles are found only from the site's previous survey (where they were last time); with no
        # previous survey nothing is auto-detected: the piles are outlined on the Stockpiles page
        kw.setdefault("auto_detect", False)
        from .activity import current_user
        kw.setdefault("added_by", current_user())
        return self.add_job(info["site"], info["images_dir"], customer=info["customer"], template=info["previous"],
                            out_dir=os.path.dirname(path), project_path=path, node_pref=node_url, **kw)

    def remove_job(self, job_id: str):
        with self.lock:
            self.jobs = [j for j in self.jobs if j.id != job_id or j.status in ACTIVE]
            self.save()

    def move_job(self, job_id: str, delta: int):
        with self.lock:
            i = next((k for k, j in enumerate(self.jobs) if j.id == job_id), None)
            if i is None:
                return
            k = max(0, min(len(self.jobs) - 1, i + delta))
            self.jobs.insert(k, self.jobs.pop(i))
            self.save()

    def move_to(self, job_id: str, index: int):
        """Put a job at ``index`` in the queue (0 = first)."""
        with self.lock:
            i = next((k for k, j in enumerate(self.jobs) if j.id == job_id), None)
            if i is None:
                return
            j = self.jobs.pop(i)
            self.jobs.insert(max(0, min(len(self.jobs), index)), j)
            self.save()

    def prioritize(self, job_id: str):
        """Process this job next: ahead of every other waiting job."""
        with self.lock:
            first = next((k for k, j in enumerate(self.jobs) if j.status in ("queued", "held")), None)
        if first is not None:
            self.move_to(job_id, first)

    def send_to(self, job_id: str, node_url: str):
        """Ask for a waiting job to run on one server ("" = whichever is free first)."""
        with self.lock:
            j = self.job(job_id)
            if j and j.status in ("queued", "held"):
                j.node_pref = node_url
                self.save()

    def hold_job(self, job_id: str, on: bool, why: str = "") -> bool:
        """Put a waiting job on hold (on) or back in line. Only a job that is waiting or held moves: one that
        has started can only be cancelled. True when it moved."""
        with self.lock:
            j = self.job(job_id)
            if j is None:
                return False
            if on and j.status == "queued":
                j.status, j.message = "held", "On hold" + (f" ({why})" if why else "")
            elif not on and j.status == "held":
                j.status, j.message = "queued", ""
            else:
                return False
            self.save()
            return True

    def retry_job(self, job_id: str):
        with self.lock:
            j = self.job(job_id)
            if j and j.status in ("failed", "cancelled", "held"):
                # A failure after the download only needs the report rebuilt.
                if j.status == "failed" and "dsm" in odm.collect_outputs(j.processing_dir):
                    j.status = "reporting"
                else:
                    j.status, j.task_uuid, j.log_line, j.node, j.uploaded = "queued", "", 0, "", 0
                j.progress, j.message, j.offline_since = 0.0, "", ""
                self.save()

    def counts(self) -> dict:
        c: dict = {}
        for j in self.jobs:
            c[j.status] = c.get(j.status, 0) + 1
        return c

    def images_waiting(self) -> int:
        return sum(j.image_count or 0 for j in self.jobs if j.status in ("queued",) + ACTIVE)


def scan_images(folder: str) -> list[str]:
    from .exif import list_images
    return list_images(folder)


def survey_job_info(project_path: str) -> dict:
    """What a batch job needs from a survey: its customer, site, photo folder and previous survey."""
    from .project import Project
    p = Project.load(project_path)
    try:
        customer, site = p.customer_site()
        images_dir = p.images_dir if p.images_dir and os.path.isdir(p.images_dir) else ""
        imgs = [m.path for m in p.images if m.path and os.path.exists(m.path)]
        if imgs and not images_dir:
            images_dir = os.path.commonpath([os.path.dirname(f) for f in imgs])
        prev = p.previous_survey if p.previous_survey and os.path.exists(p.previous_survey) else ""
        if not prev:
            prev = earlier_survey_with_piles(p)
        return {"customer": customer, "site": site or p.name, "images_dir": images_dir, "previous": prev,
                "n_images": len(imgs)}
    finally:
        p.close()


def earlier_survey_with_piles(p) -> str:
    """The same site's latest earlier survey that has piles outlined (found in the site's folder), or ''.
    A new survey's piles are found where that one's were."""
    from . import library as L
    folder = os.path.dirname(os.path.abspath(p.path))
    site_dir = ""
    for up in (os.path.dirname(folder), os.path.dirname(os.path.dirname(folder))):   # <site>/<section>/<date>
        if os.path.exists(os.path.join(up, L.SITE_MARK)):
            site_dir = up
            break
    if not site_dir:
        return ""
    customer, site = p.customer_site()
    found = []
    for f in L.find_projects(site_dir):
        if os.path.normcase(os.path.abspath(f)) == os.path.normcase(os.path.abspath(p.path)):
            continue
        try:
            info = L.read_survey(f)
        except Exception:  # noqa: BLE001
            continue
        if info.piles:
            found.append(info)
    best = L.find_previous(found, customer, site, p.survey_date(), exclude=p.path)
    return best.path if best else ""


# ----------------------------------------------------------------- delivery
def deliver(queue: BatchQueue, job: BatchJob) -> str:
    """Copy the approved report files to the delivery folder; returns it."""
    from .reports import safe_name
    root = queue.settings.delivery_root
    if not root:
        raise RuntimeError("Set a delivery folder in the batch settings first.")
    day = (job.finished or job.added or _now())[:10]
    dest = os.path.join(root, safe_name(job.customer or "No customer"), f"{safe_name(job.site)}_{day}")
    os.makedirs(dest, exist_ok=True)
    for f in job.report_files:
        if os.path.exists(f):
            shutil.copy2(f, dest)
    with queue.lock:
        job.status, job.delivered_to = "delivered", dest
        job.message = f"Delivered {datetime.now():%Y-%m-%d %H:%M}"
        queue.save()
    return dest


# ------------------------------------------------- project + report building
def build_site_project(job: BatchJob, st: BatchSettings, outs: dict, log=print) -> dict:
    """Make the site's project from processed outputs, compute volumes and
    write the reports. Returns {project, files, report_dir, summary, notes}."""
    from .exif import summarize
    from .project import Project, Stockpile
    from .reports import export_cutfill_report, export_stockpile_report, safe_name, totals
    from .surface import Surface

    notes: list[str] = []
    os.makedirs(job.out_dir, exist_ok=True)
    existing = job.project_path if job.project_path and os.path.exists(job.project_path) else ""
    if existing:        # a survey made beforehand (Projects › New survey…): fill that one in
        p = Project.load(existing)
    else:
        p = Project(path=os.path.join(job.out_dir, safe_name(job.site) + PROJECT_EXT), name=job.site,
                    units=st.units)
    p.dsm_path, p.dtm_path = outs.get("dsm", ""), outs.get("dtm", "")
    p.ortho_path, p.cloud_path = outs.get("ortho", ""), outs.get("cloud", "")
    p.odm_dir = job.processing_dir
    p.images_dir = job.images_dir or p.images_dir      # (none on the server when it collects the results)
    p.processing = {"engine": "nodeodm", "node": job.node, "task": job.task_uuid, "batch_job": job.id,
                    "preset": job.preset or st.preset, "gcp_file": job.gcp_file, "applied": time.time()}
    run_s = outs.get("run_s") or (_secs_since(job.started) if job.started else 0)
    if run_s:
        p.processing["run_s"] = round(float(run_s))     # how long the run took (shown on its cards)

    # images (RTK quality check) -----------------------------------------------
    paths = scan_images(job.images_dir) if job.images_dir and os.path.isdir(job.images_dir) else []
    if paths and not (existing and len(p.images) == len(paths)):
        log("Reading image tags")
        from .exif import read_many
        p.images = read_many(paths)
    fs = summarize(p.images)
    if fs.count and fs.rtk_fixed + fs.rtk_float > 0 and fs.rtk_fixed_pct < st.min_rtk_fixed_pct:
        notes.append(f"Only {fs.rtk_fixed_pct:.0f}% of images have an RTK fixed solution; check accuracy "
                     "with checkpoints.")
    if "stats" in outs:
        s = odm.read_stats(outs["stats"])
        a, t = s.get("images_aligned"), s.get("images_total")
        if a and t and a < 0.95 * t:
            notes.append(f"Only {a} of {t} images were aligned; part of the site may be missing.")
    try:
        from .quality import assess
        p.processing["quality"] = assess(p, outs.get("stats", ""))
    except Exception:  # noqa: BLE001
        pass

    # settings & piles from the previous survey ---------------------------------
    template = None
    if job.template and os.path.exists(job.template):
        template = Project.load(job.template)
        if not existing:                # (a survey made beforehand already has them)
            p.inherit_settings(template)
        p.previous_survey = template.path
    elif job.template:
        notes.append(f"Previous survey not found: {job.template}")
    r = p.report
    r.site = job.site
    r.customer = job.customer or r.customer
    r.company = r.company or st.company
    r.company_contact = r.company_contact or st.company_contact
    r.prepared_by = r.prepared_by or st.prepared_by
    r.logo_path = r.logo_path or st.logo_path

    dsm = Surface(p.dsm_path, "DSM")
    try:
        same_crs = template is not None and template.dsm() is not None and template.dsm().crs == dsm.crs
        if existing and p.stockpiles:
            # the survey already has its piles (processed again, e.g. at a higher quality): keep its own
            # outlines, names and materials; only their volumes are worked out again on the new surface
            log(f"Keeping the survey's {len(p.stockpiles)} piles; measuring them on the new surface")
            for q in p.stockpiles:
                q.stale = True
            notes.append("Processed again: the survey's own pile outlines were kept and measured on the new "
                         "point cloud. Check the toes, then the volumes.")
        elif template is not None and template.stockpiles:
            # Find this survey's piles from the previous survey's: detect the mounds, match them to
            # last survey's piles by position, keep names / materials / colours, note what changed.
            from .changes import carry_forward, carry_notes, previous_outlines
            from .detect import detect_candidates
            if template.dsm() is not None and not same_crs:
                notes.append("The previous survey uses a different coordinate system; its pile outlines were "
                             "converted to this one.")
            log("Finding this survey's piles from the previous survey")
            polys = previous_outlines(template, p) if template.dsm() is not None else None
            from . import sun as SU
            SU.for_survey(dsm, p.ortho_path or None, p.images)
            cands = detect_candidates(dsm, ortho_path=p.ortho_path or None)
            cf = carry_forward(template, dsm, cands, prev_polys=polys)
            p.stockpiles = cf.piles
            notes += carry_notes(len(p.stockpiles), cf.counts)
        if not p.stockpiles and job.auto_detect:
            from .detect import detect_site
            log("Detecting stockpiles")
            from . import sun as SU
            SU.for_survey(dsm, p.ortho_path or None, p.images)
            from .detect import hidden_of
            found = [c for c in detect_site(dsm, p.ortho_path or None) if c.is_pile]
            polys = [c.polygon for c in found]
            for c in found:
                pid = p.next_pile_id()
                p.stockpiles.append(Stockpile(id=pid, name=str(pid), polygon=c.polygon, material="Unassigned",
                                              bunker=[tuple(q) for q in c.metrics.get("bunker") or []],
                                              hidden_toe=hidden_of(c)))
            notes.append(f"{len(polys)} piles were auto-detected: check each toe, delete false detections "
                         "and set the materials." if polys else "No stockpiles were detected.")
    finally:
        dsm.close()

    # volumes & reports -----------------------------------------------------------
    files: list[str] = []
    report_dir = os.path.join(job.out_dir, "Report")
    survey_job = bool(existing)
    if survey_job:
        from . import activity
        activity.log(p, activity.PROCESSED, "on the processing server", who=job.added_by or "Server")      # a survey from Photos & processing: the piles still need checking by a
    if survey_job:                   # person and the report is made on the Report page, so none is written
        p.report.piles_checked = "no"
    if p.stockpiles:
        log(f"Computing {len(p.stockpiles)} stockpile volumes")
        p.apply_results(p.compute_piles(list(p.stockpiles)))
        warned = [q for q in p.stockpiles if q.result and q.result.warnings]
        if warned:
            notes.append("Warnings on pile(s) " + ", ".join(f"{q.id}. {q.name}" for q in warned[:12]) +
                         (" …" if len(warned) > 12 else ""))
        if not survey_job:
            log("Writing stockpile report")
            files += export_stockpile_report(p, report_dir, st.csv, st.xlsx, st.pdf, st.png)

    if (not survey_job and job.change_report and template is not None and template.dsm_path
            and os.path.exists(template.dsm_path) and (same_crs or template.dsm() is None)):
        from .cutfill import compute_cutfill
        log("Comparing with the previous survey")
        cur = Surface(p.dsm_path, "DSM")
        prev = Surface(template.dsm_path, "Previous", target_crs=cur.crs)
        try:
            regions = [(f"{q.id}. {q.name}", q.polygon) for q in p.stockpiles] or None
            res = compute_cutfill(cur, prev, "change", p.cutfill.boundary or None,
                                  (p.cutfill.cell_m or 0.25) / cur.unit_m, p.cutfill.tolerance_m, regions,
                                  f"Previous survey {template.survey_date()}")
            res._region_polys = [(q.name, q.polygon) for q in p.stockpiles] if regions else []
            files += export_cutfill_report(p, res, report_dir)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"Change report failed: {exc}")
        finally:
            cur.close()
            prev.close()
    if template is not None:
        template.close()

    p.save()
    u = p.unit_system
    if p.stockpiles:
        t = totals(p)
        summary = f"{len(p.stockpiles)} piles · {t['volume']:,.0f} {u.volume} · {t['tons']:,.0f} {u.mass}"
    else:
        summary = "No piles"
    p.close()
    return {"project": p.path, "files": files, "report_dir": report_dir, "summary": summary, "notes": notes}


# -------------------------------------------------------------------- runner
class BatchRunner:
    """Feeds queued jobs to the servers and follows them to the end.

    ``on_change(job)`` is called from worker threads whenever a job changes
    (the GUI turns it into a repaint)."""

    def __init__(self, queue: BatchQueue, on_change=None, client_factory=None, poll_s: float = 5.0):
        self.q = queue
        self.on_change = on_change or (lambda job: None)
        self.client_factory = client_factory or (lambda node: odm.NodeOdmClient(node.url, node.token))
        self.poll_s = poll_s
        self._stop = threading.Event()
        self._cancel: set[str] = set()
        self._threads: dict[str, threading.Thread] = {}
        self._sched: threading.Thread | None = None

    # ---------------------------------------------------------------- control
    @property
    def running(self) -> bool:
        return self._sched is not None and self._sched.is_alive()

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self._sched = threading.Thread(target=self._schedule, name="batch-scheduler", daemon=True)
        self._sched.start()

    def stop(self, wait: bool = False, timeout: float = 30):
        """Stop feeding and following jobs. Tasks already on a server keep
        running there and are picked up again by the next start()."""
        self._stop.set()
        if wait:
            for t in [self._sched, *self._threads.values()]:
                if t is not None:
                    t.join(timeout)

    def cancel(self, job_id: str):
        with self.q.lock:
            j = self.q.job(job_id)
            if j is None:
                return
            if j.status in ("queued", "held"):
                j.status, j.message = "cancelled", "Cancelled"
                self.q.save()
                self.on_change(j)
            elif j.status in ACTIVE:
                self._cancel.add(job_id)

    def run_until_idle(self, report=print):
        """Headless: run until nothing is queued or active."""
        self._exit_when_idle = True
        self.start()
        last = None
        try:
            while self.running:
                time.sleep(1)
                c = self.q.counts()
                line = ", ".join(f"{STATUS_LABELS.get(k, k)}: {v}" for k, v in sorted(c.items()))
                if line != last:
                    report(f"[{datetime.now():%H:%M:%S}] {line}")
                    last = line
        except KeyboardInterrupt:
            report("Stopping (tasks keep running on the servers; run again to resume)")
            self.stop(wait=True)

    # -------------------------------------------------------------- scheduler
    def _launch(self, job: BatchJob, node: Node | None):
        t = threading.Thread(target=self._run_job, args=(job, node), name=f"batch-{job.id}", daemon=True)
        self._threads[job.id] = t
        t.start()

    def _node_for(self, job: BatchJob) -> Node | None:
        return next((n for n in self.q.nodes if n.url == job.node), None)

    def _schedule(self):
        while not self._stop.is_set():
            with self.q.lock:
                self._threads = {k: t for k, t in self._threads.items() if t.is_alive()}
                # jobs that were running when the program last closed, or retried reports
                for j in self.q.jobs:
                    if j.status in ACTIVE and j.id not in self._threads:
                        node = self._node_for(j)
                        if j.status in ON_NODE and node is None:
                            j.status, j.task_uuid, j.node, j.message = "queued", "", "", "Server removed; re-queued"
                            self.q.save()
                            continue
                        self._launch(j, node)
                for node in self.q.nodes:
                    if not node.enabled:
                        continue
                    cap = max(1, int(node.slots)) + (1 if self.q.settings.prefetch else 0)
                    busy = sum(1 for j in self.q.jobs if j.node == node.url and j.status in ON_NODE)
                    usable = {n.url for n in self.q.nodes if n.enabled}
                    while busy < cap:
                        j = next((x for x in self.q.jobs if x.status == "queued" and (
                            not x.node_pref or x.node_pref == node.url or x.node_pref not in usable)), None)
                        if j is None:
                            break
                        j.status, j.node, j.progress, j.message = "uploading", node.url, 0.0, "Starting"
                        j.started, j.finished = _now(), ""
                        self.q.save()
                        self.on_change(j)
                        self._launch(j, node)
                        busy += 1
                idle = not self._threads and not any(j.status == "queued" for j in self.q.jobs)
            if idle and getattr(self, "_exit_when_idle", False):
                break
            self._stop.wait(1.0)

    # ----------------------------------------------------------------- job
    def _update(self, job: BatchJob, **kw):
        with self.q.lock:
            for k, v in kw.items():
                setattr(job, k, v)
            self.q.save()
        self.on_change(job)

    def _check(self, job: BatchJob):
        if job.id in self._cancel:
            raise Cancelled()
        if self._stop.is_set():
            raise Stopped()

    def _log(self, job: BatchJob, lines):
        os.makedirs(job.out_dir, exist_ok=True)
        with open(job.log_path, "a", encoding="utf-8") as f:
            for ln in ([lines] if isinstance(lines, str) else lines):
                f.write(ln.rstrip("\n") + "\n")

    def options(self, job: BatchJob, n_images: int) -> odm.OdmOptions:
        st = self.q.settings
        preset = job.preset or st.preset
        res = odm.PRESETS.get(preset, odm.PRESETS["standard"])
        extra = job.extra_args
        if st.split_threshold and n_images > st.split_threshold and "--split" not in extra:
            extra = f"--split {st.split_size} --split-overlap {st.split_overlap_m} {extra}".strip()
        return odm.OdmOptions(preset=preset, dem_resolution_cm=res["dem"], ortho_resolution_cm=res["ortho"],
                              dtm=True, auto_boundary=True, skip_3dmodel=True, gcp_file=job.gcp_file,
                              extra_args=extra)

    def _run_job(self, job: BatchJob, node: Node | None):
        client = self.client_factory(node) if node else None
        try:
            if job.status == "uploading":
                self._upload(job, client)
            if job.status == "processing":
                self._follow(job, client)
            if job.status == "downloading":
                self._download(job, client)
            if job.status == "reporting":
                self._report(job)
        except Stopped:
            self._log(job, f"[{_now()}] Paused (program closed); resumes on next start")
        except Cancelled:
            if client and job.task_uuid:
                try:
                    client.cancel(job.task_uuid)
                    client.remove(job.task_uuid)
                except Exception:
                    pass
            self._cancel.discard(job.id)
            self._log(job, f"[{_now()}] Cancelled")
            self._update(job, status="cancelled", message="Cancelled", finished=_now())
        except Exception as exc:  # noqa: BLE001
            self._log(job, traceback.format_exc())
            if isinstance(exc, odm.FlippedRun):
                if client and job.task_uuid:
                    try:
                        client.remove(job.task_uuid)
                    except Exception:  # noqa: BLE001
                        pass
                self._log(job, f"[{_now()}] {exc}: sending it again with the careful alignment "
                               f"({odm.FLIP_RETRY_ARGS})")
                self._update(job, status="queued", task_uuid="", uploaded=0, log_line=0, node="", progress=0.0,
                             extra_args=f"{job.extra_args or ''} {odm.FLIP_RETRY_ARGS}".strip(),
                             message="Came out upside down; processing it again with the careful alignment")
                return
            if "memory" in str(exc).lower() and LIGHTER_ARGS.split()[0] not in (job.extra_args or ""):
                # ran out of memory: once more, with fewer steps at a time and a lighter mesh to texture
                if client and job.task_uuid:
                    try:
                        client.remove(job.task_uuid)
                    except Exception:  # noqa: BLE001
                        pass
                self._log(job, f"[{_now()}] Out of memory: sending it again with lighter settings ({LIGHTER_ARGS})")
                self._update(job, status="queued", task_uuid="", uploaded=0, log_line=0, node="", progress=0.0,
                             extra_args=f"{job.extra_args or ''} {LIGHTER_ARGS}".strip(),
                             message="Ran out of memory; sending it again with lighter settings")
                return
            self._update(job, status="failed", message=str(exc) or exc.__class__.__name__, finished=_now())

    def _wait_offline(self, job: BatchJob, exc: Exception, doing: str, tries: int) -> int:
        """The server can't be reached (laptop offline, desktop asleep or restarting…): wait and try
        again, for as long as it takes. Work already on the server carries on there. Returns tries + 1."""
        since = job.offline_since or _now()
        if self.poll_s < 1:                      # (tests)
            wait = self.poll_s * 4
        else:                                    # 20 s, 40 s, 80 s … up to 5 min
            wait = min(OFFLINE_WAIT_MAX_S, self.poll_s * 4 * 2 ** min(tries, 6))
        node = self._node_for(job)
        who = node.name if node else "The server"
        self._update(job, offline_since=since,
                     message=f"{who} not reachable since {since[11:16]}; {doing} carries on when it is back "
                             f"(next try in {wait:.0f} s)")
        if tries == 0:
            self._log(job, f"[{_now()}] {who} not reachable ({exc.__class__.__name__}: {str(exc)[:200]}); "
                           f"waiting")
        self._stop.wait(wait)
        self._check(job)
        return tries + 1

    def _back_online(self, job: BatchJob):
        if job.offline_since:
            self._log(job, f"[{_now()}] Server reachable again")
            self._update(job, offline_since="")

    def _skip_damaged(self, job, images: list) -> list:
        """Leave out photos that can't be read whole: one would stop OpenDroneMap's whole run."""
        from .exif import damaged_photos
        if not job.task_uuid:
            self._update(job, message=f"Checking {len(images):,} photos")
        bad = set(damaged_photos(images, progress=lambda i, n: None if job.task_uuid else self._update(
            job, message=f"Checking photos {i:,}/{n:,}")))
        if not bad:
            return images
        names = ", ".join(sorted(os.path.basename(b) for b in bad))
        if len(bad) > max(3, 0.1 * len(images)):
            raise RuntimeError(f"{len(bad)} of {len(images)} photos are damaged and can't be read ({names}). "
                               "Copy them from the drone's SD card again.")
        if not job.task_uuid:
            self._log(job, f"[{_now()}] Left out {len(bad)} damaged photo(s) that can't be read: {names}")
        return [p for p in images if p not in bad]

    def _upload(self, job, client):
        images = scan_images(job.images_dir)
        if not images:
            raise RuntimeError(f"No images found in {job.images_dir}")
        images = self._skip_damaged(job, images)
        opt = self.options(job, len(images))
        if job.task_uuid and (job.image_count != len(images) or job.uploaded > len(images)):
            client.remove(job.task_uuid)          # the photos changed since: start again
            self._update(job, task_uuid="", uploaded=0, log_line=0)
        if not job.task_uuid:
            self._log(job, [f"[{_now()}] Site {job.site}: {len(images)} images -> {job.node}",
                            f"Options: {json.dumps(odm.nodeodm_options(opt))}"])
        self._update(job, image_count=len(images))
        t0, b0 = time.time(), None

        def on_upload(done, total, b_done, b_total):
            nonlocal b0
            if b0 is None:
                b0 = b_done
            rate = (b_done - b0) / max(time.time() - t0, 1e-3)
            msg = f"Uploading {done:,}/{total:,} photos · {_size(b_done)} of {_size(b_total)}"
            if rate > 0 and done < total:
                msg += f" · {_size(rate)}/s · about {_duration((b_total - b_done) / rate)} left"
            self._update(job, uploaded=done, progress=10.0 * done / total, message=msg)

        tries = restarts = 0
        while True:
            self._check(job)
            try:
                if not job.task_uuid:
                    from .serverhost import task_name
                    uuid = client.init_task(task_name(job.site, f"{datetime.now():%Y-%m-%d}", job.survey_key),
                                              opt)
                    self._log(job, f"[{_now()}] Task {uuid} created; uploading")
                    self._update(job, task_uuid=uuid, uploaded=0, message=f"Uploading 0/{len(images):,} photos")
                elif job.uploaded:
                    self._log(job, f"[{_now()}] Resuming the upload at photo {job.uploaded + 1}")
                client.upload(job.task_uuid, images, job.uploaded, gcp_file=opt.gcp_file, on_upload=on_upload,
                              cancelled=lambda: job.id in self._cancel or self._stop.is_set())
                client.commit(job.task_uuid)
                client.check_settings(job.task_uuid)
                break
            except odm.TaskGone as exc:
                # the server no longer has the half-sent task (e.g. it was reset): send everything again
                restarts += 1
                if restarts > 3:
                    raise RuntimeError(f"The server keeps losing the uploaded photos ({exc}).") from exc
                self._log(job, f"[{_now()}] The server lost the partly uploaded task ({exc}); "
                               f"starting the upload again")
                self._update(job, task_uuid="", uploaded=0, message="Starting the upload again")
            except RuntimeError as exc:
                if str(exc) == "Cancelled":
                    self._check(job)
                if not odm.is_network_error(exc):
                    raise
                tries = self._wait_offline(job, exc, "the upload", tries)
            except Exception as exc:  # noqa: BLE001
                if not odm.is_network_error(exc):
                    raise
                tries = self._wait_offline(job, exc, "the upload", tries)
            else:
                tries = 0
        self._back_online(job)
        self._log(job, f"[{_now()}] Upload finished ({len(images)} photos); processing on the server")
        self._update(job, status="processing", progress=10.0, message="Waiting for the server")

    def _follow(self, job, client):
        tries = 0
        while True:
            self._check(job)
            try:
                ti = client.task_info(job.task_uuid)
                lines = client.output(job.task_uuid, job.log_line)
            except odm.TaskGone as exc:
                raise RuntimeError("The server no longer has this task (it was removed, or cleaned up after a "
                                   "few days). Retry to send the photos again.") from exc
            except Exception as exc:  # noqa: BLE001  (offline laptop, server rebooting, network blip …)
                if not odm.is_network_error(exc):
                    raise
                tries = self._wait_offline(job, exc, "processing", tries)
                continue
            tries = 0
            self._back_online(job)
            if lines:
                self._log(job, lines)
            code = ti.get("status", {}).get("code")
            pct = float(ti.get("progress", 0) or 0)
            stage = ""
            for ln in lines:
                sl = odm.stage_from_line(ln)
                if sl:
                    stage = sl[1]
            if code == 10 and job.progress > 15:
                # it had got somewhere and is waiting again: the server's processing was restarted under it
                self._log(job, f"[{_now()}] The server started this survey over (its processing was restarted "
                               f"at {job.progress:.0f}%)")
                msg = "Started over on the server (its processing was restarted)"
                job.log_line, lines = 0, []          # (its log starts again too)
            else:
                msg = {10: "Queued on the server", 20: stage or job.message or "Processing"}.get(code, job.message)
            if code == 20 and msg.startswith(("Waiting", "Queued", "Uploading")) or " not reachable " in msg:
                msg = "Processing"
            self._update(job, log_line=job.log_line + len(lines), progress=overall_progress(pct), message=msg)
            if code == 40:
                self._update(job, status="downloading", progress=90.0, message="Downloading results")
                return
            if code in (30, 50):
                err = ti.get("status", {}).get("errorMessage") or "Processing failed on the server"
                raise RuntimeError(f"{err} (see processing_log.txt)")
            self._stop.wait(self.poll_s)

    def _download(self, job, client):
        dest = job.processing_dir
        from .collect import already_applied
        if job.project_path and already_applied(job.project_path, job.task_uuid):
            # the processing server brought them into the library while this computer was away
            self._log(job, f"[{_now()}] The server already brought the results into the library")
            self._update(job, status="review", progress=100.0, message="Results brought in by the server",
                         summary="Results brought in by the server", finished=_now())
            return
        odm.check_not_flipped(client, job.task_uuid, job.extra_args)
        tries = 0
        while True:
            self._check(job)
            try:
                client.download(job.task_uuid, dest,
                                lambda pc, done, total: self._update(
                                    job, progress=90 + 0.05 * pc,
                                    message=f"Downloading results {pc}%" + (
                                        f" · {_size(done)} of {_size(total)}" if total else "")),
                                cancelled=lambda: job.id in self._cancel or self._stop.is_set())
                break
            except odm.TaskGone as exc:
                raise RuntimeError("The server no longer has this task's results (removed or cleaned up). "
                                   "Retry to process the photos again.") from exc
            except RuntimeError as exc:
                if str(exc) == "Cancelled":
                    self._check(job)
                if not odm.is_network_error(exc):
                    raise
                tries = self._wait_offline(job, exc, "the download", tries)
            except Exception as exc:  # noqa: BLE001
                if not odm.is_network_error(exc):
                    raise
                tries = self._wait_offline(job, exc, "the download", tries)
        self._back_online(job)
        if "dsm" not in odm.collect_outputs(dest):
            raise RuntimeError("The server finished but produced no surface (DSM). "
                               + odm.why_no_surface(dest, job.log_path) + " Full details: processing_log.txt.")
        if self.q.settings.remove_from_node and not job.survey_key:
            client.remove(job.task_uuid)    # (a library survey's run: the server removes it once it has it)
        self._log(job, f"[{_now()}] Downloaded to {dest}")
        self._update(job, status="reporting", progress=95.0, message="Building project and report")

    def _report(self, job):
        self._check(job)
        outs = odm.collect_outputs(job.processing_dir)
        if "dsm" not in outs:
            raise RuntimeError("No processed surface found in " + job.processing_dir)
        r = build_site_project(job, self.q.settings, outs,
                               log=lambda m: (self._log(job, f"[{_now()}] {m}"), self._update(job, message=m)))
        with self.q.lock:
            self.q.site_history[job.site] = {"customer": job.customer, "project": r["project"]}
        self._log(job, [f"[{_now()}] Ready for review: {r['summary']}"] + [f"  - {n}" for n in r["notes"]])
        self._update(job, status="review", progress=100.0, project_path=r["project"], report_files=r["files"],
                     report_dir=r["report_dir"], summary=r["summary"], review_notes=r["notes"],
                     message=r["summary"], finished=_now())
