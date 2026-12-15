"""Where each survey is in the work: queued → point cloud → measuring (stockpiles, cut/fill, contours) → report → sent.

Worked out from what is on disk (the survey's outputs, its piles, the files in its Report folder)
plus the batch queue, so nothing has to be ticked off by hand except "sent to the customer"."""
from __future__ import annotations

import json
import os
from datetime import datetime

REPORT_DIR = "Report"
SENT_FILE = ".sent.json"
REPORT_EXT = (".pdf", ".xlsx", ".csv", ".png", ".dxf", ".geojson", ".kml", ".tif")

QUEUED, PROCESSING, NEEDS_PROCESSING, NEEDS_PILES, NEEDS_REPORT, READY, SENT, NO_DATA = (
    "queued", "processing", "needs_processing", "needs_piles", "needs_report", "ready", "sent", "no_data")

LABEL = {
    QUEUED: "In the queue", PROCESSING: "Processing", NEEDS_PROCESSING: "Not processed yet",
    NEEDS_PILES: "Needs measuring", NEEDS_REPORT: "Needs report", READY: "Report ready to send",
    SENT: "Sent", NO_DATA: "No photos yet",
}
# colour role per stage (keys of the theme's STATUS palette, or "accent"/"muted")
TONE = {QUEUED: "muted", PROCESSING: "accent", NEEDS_PROCESSING: "warning", NEEDS_PILES: "warning",
        NEEDS_REPORT: "serious", READY: "good", SENT: "muted", NO_DATA: "muted"}
ORDER = [NO_DATA, NEEDS_PROCESSING, QUEUED, PROCESSING, NEEDS_PILES, NEEDS_REPORT, READY, SENT]


def report_dir(survey_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(survey_path)), REPORT_DIR)


def report_files(survey_path: str) -> list[str]:
    """The survey's report files (newest first)."""
    d = report_dir(survey_path)
    try:
        names = [os.path.join(d, n) for n in os.listdir(d)
                 if n.lower().endswith(REPORT_EXT) and not n.startswith(".")]
    except OSError:
        return []
    return sorted(names, key=lambda f: os.path.getmtime(f), reverse=True)


def report_time(survey_path: str) -> float:
    files = report_files(survey_path)
    return os.path.getmtime(files[0]) if files else 0.0


def sent_info(survey_path: str) -> dict:
    try:
        with open(os.path.join(report_dir(survey_path), SENT_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def mark_sent(survey_path: str, sent: bool = True, note: str = "", by: str = ""):
    """Tick (or untick) the survey's report as sent to the customer."""
    p = os.path.join(report_dir(survey_path), SENT_FILE)
    if not sent:
        try:
            os.remove(p)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        from .activity import current_user
        json.dump({"sent_on": datetime.now().isoformat(timespec="minutes"), "report_time": report_time(survey_path),
                   "note": note, "by": by or current_user()}, f)


def is_sent(survey_path: str) -> bool:
    """Sent, and no newer report has been made since."""
    d = sent_info(survey_path)
    if not d:
        return False
    return report_time(survey_path) <= float(d.get("report_time") or 0) + 1


def stage(info, job_status: str = "") -> str:
    """The stage of one library survey (a SurveyInfo); ``job_status`` is its batch-queue status, if any."""
    if job_status in ("queued", "held"):
        return QUEUED
    if job_status in ("uploading", "processing", "downloading", "reporting"):
        return PROCESSING
    from .hub import exists           # (a surface still only on the server counts: it comes when opened)
    has_surface = bool(info.dsm_path and exists(info.dsm_path)) or bool(info.cloud_path and exists(info.cloud_path))
    if not has_surface:
        return NEEDS_PROCESSING if info.n_images else NO_DATA
    has_report = bool(report_time(info.path))
    measured = any(p.get("m3") is not None for p in info.piles)
    checked = getattr(info, "piles_checked", "")
    if not has_report and work_of(info) in ("cutfill", "contours"):
        return NEEDS_PILES               # measured = its cut/fill or contour report is made
    if not has_report and (not measured or checked == "no"):
        return NEEDS_PILES
    if not has_report:
        return NEEDS_REPORT
    return SENT if is_sent(info.path) else READY


def jobs_by_path(queue) -> dict:
    """{normcased project path: status} of the batch queue's survey jobs (the latest per survey)."""
    out = {}
    if queue is None:
        return out
    for j in list(queue.jobs):
        if j.project_path:
            out[os.path.normcase(os.path.abspath(j.project_path))] = j.status
    return out


def job_status_for(jobs: dict, path: str, live: dict | None = None) -> str:
    """The survey's status in this computer's queue, else in any device's live note (livestatus)."""
    if not path:
        return ""
    key = os.path.normcase(os.path.abspath(path))
    st = jobs.get(key, "")
    if st in ("queued", "held", "uploading", "processing", "downloading", "reporting"):
        return st
    if live:
        from .livestatus import job_status
        return job_status(live.get(key)) or st
    return st


# ---------------------------------------------------------------- what the survey is for
WORKS = {"stockpiles": "Stockpiles", "cutfill": "Cut / fill", "contours": "Contour map"}
WORK_PAGE = {"stockpiles": "piles", "cutfill": "cutfill", "contours": "contours"}


def work_of(info) -> str:
    """What the survey's point cloud is for: as chosen, else from its section (Site Maps: contours)."""
    w = getattr(info, "work", "") or ""
    if w in WORKS:
        return w
    sec = getattr(info, "section_label", "") or ""
    return {"Stockpiles": "stockpiles", "Site Maps": "contours"}.get(sec, "")


def survey_history(s) -> list[dict]:
    """The survey's history plus its "sent" tick (kept beside the reports), oldest first."""
    h = list(getattr(s, "history", []) or [])
    sent = sent_info(s.path)
    if sent.get("sent_on"):
        h.append({"who": sent.get("by") or "Unknown", "what": "sent", "detail": sent.get("note", ""),
                  "when": sent["sent_on"]})
    return sorted(h, key=lambda e: e.get("when", ""))


def last_line(s) -> str:
    """'Report made · Sam · today 2:40 pm' for the newest step."""
    from . import activity as _A
    h = survey_history(s)
    if not h:
        return ""
    e = h[-1]
    return f"{_A.LABEL.get(e.get('what'), e.get('what', ''))} · {e.get('who', '')} · {_A.when_text(e.get('when', ''))}"


# ---------------------------------------------------------------- the processing step, in plain words
# The run's stage as its notes give it (engine/odm.STAGES labels, from the processing log) -> what the
# Status board says it is doing.
STEPS = {
    "Loading images": "Reading the photos",
    "Planning": "Splitting the job into parts",
    "Aligning cameras": "Aligning the photos",
    "Densifying point cloud": "Generating points",
    "Filtering points": "Cleaning up the points",
    "Meshing": "Building the 3D mesh",
    "Texturing": "Colouring the 3D mesh",
    "Georeferencing": "Placing it on the map",
    "Building DSM / DTM": "Making the elevation surface",
    "Building orthomosaic": "Making the photo map",
    "Writing processing report": "Writing the processing report",
    "Finishing": "Finishing up",
}


def step_text(stage: str) -> str:
    """'Aligning the photos' for a run's stage ("" when it doesn't say one: 'Processing', 'Queued…')."""
    s = (stage or "").strip()
    if s in STEPS:
        return STEPS[s]
    for k, v in STEPS.items():          # ('Densifying point cloud 40%' and the like)
        if s.startswith(k):
            return v
    return ""


def stage_of_log(lines, last: str = "") -> str:
    """The stage the newest of these processing-log lines started ('' kept as ``last``)."""
    from ..engine.odm import stage_from_line
    for ln in lines:
        sl = stage_from_line(ln)
        if sl:
            last = sl[1]
    return last
