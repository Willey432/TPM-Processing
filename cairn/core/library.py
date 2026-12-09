"""Survey library: every survey on disk, organised customer -> site -> survey.

New surveys are filed like this (projects saved anywhere else under a library
folder are found too, whatever their folders are called):

    <library>/<Customer>/<Site>/<YYYY-MM-DD>/
        <Site> <YYYY-MM-DD>.tpm       the project (.cairn: made under the earlier name)
        Images/                       the flight's photos (when copied in)
        processing/                   OpenDroneMap's working folder
        Results/                      imported point cloud / DSM / orthomosaic
        Report/                       reports for the customer

The customer, site and survey date come from each project's report details,
so the grouping is right even for older projects in other folders. A scan
reads each project file once; after that only changed files are re-read
(the index is cached in the user's app-data folder).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
from dataclasses import asdict, dataclass, field

from .. import PROJECT_EXT, SETTINGS_NAME, documents_folder, is_project_file

# folders that never hold project files (and can be huge)
SKIP_DIRS = {"processing", "opensfm", "odm_meshing", "odm_texturing", "odm_georeferencing", "odm_dem",
             "odm_orthophoto", "odm_filterpoints", "odm_report", "odm_texturing_25d", "submodels",
             "entwine_pointcloud", "3d_tiles", "images", "dcim", "results", "report", "reports",
             "surfaces", ".git", "__pycache__", ".cairn_cache", "node_modules"}
REPORT_EXTS = {".pdf", ".csv", ".xlsx", ".png", ".kml", ".kmz", ".dxf", ".geojson", ".xml"}
MAX_DEPTH = 7


def app_data_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, SETTINGS_NAME)          # (caches: the earlier name's folder is kept)
    os.makedirs(d, exist_ok=True)
    return d


def default_root() -> str:
    """Documents/TPM Processing Surveys (or the "Cairn Surveys" folder made under the earlier name)."""
    return documents_folder("Surveys")


def folder_name(s: str, fallback: str = "Unnamed") -> str:
    """Readable, Windows-safe folder name (keeps spaces)."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", s or "").strip().rstrip(". ")
    return s[:80] or fallback


def norm(s: str) -> str:
    return " ".join((s or "").casefold().split())


# ------------------------------------------------------------------ surveys
@dataclass
class SurveyInfo:
    path: str
    name: str = ""
    customer: str = ""
    site: str = ""
    date: str = ""
    mtime: float = 0.0
    n_images: int = 0
    images_dir: str = ""
    cloud_path: str = ""
    dsm_path: str = ""
    ortho_path: str = ""
    units: str = "us"
    piles: list = field(default_factory=list)     # [{id, name, material, color, m3, kg, prev_ids}]
    total_m3: float = 0.0
    total_kg: float = 0.0
    previous_survey: str = ""
    error: str = ""

    @property
    def folder(self) -> str:
        return os.path.dirname(self.path)

    @property
    def month(self) -> str:
        return self.date[:7]

    @property
    def customer_label(self) -> str:
        return self.customer.strip() or "No customer"

    @property
    def site_label(self) -> str:
        return self.site.strip() or self.name or os.path.splitext(os.path.basename(self.path))[0]

    def reports(self) -> list[str]:
        """Report-type files in the survey's folder and its Report*/ folders."""
        out = []
        folder = self.folder
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return out
        for e in entries:
            if e.is_file() and os.path.splitext(e.name)[1].lower() in REPORT_EXTS - {".xml", ".png"}:
                out.append(e.path)
            elif e.is_dir() and e.name.lower().startswith(("report", "deliver")):
                for root, _dirs, files in os.walk(e.path):
                    for fn in files:
                        if os.path.splitext(fn)[1].lower() in REPORT_EXTS:
                            out.append(os.path.join(root, fn))
        return sorted(out, key=lambda p: (os.path.splitext(p)[1] != ".pdf", os.path.basename(p).lower()))


def survey_files(info: SurveyInfo) -> list[tuple]:
    """What a survey holds, for listing: [(kind, label, path, detail, exists)].
    kind: photos, cloud, dsm, ortho, report."""
    out = []

    def add(kind, label, path, detail=""):
        out.append((kind, label, path, detail, bool(path) and os.path.exists(path)))

    if info.images_dir:
        add("photos", "Flight photos", info.images_dir, f"{info.n_images:,} photos")
    if info.cloud_path:
        add("cloud", "Point cloud", info.cloud_path, os.path.basename(info.cloud_path))
    if info.dsm_path:
        add("dsm", "Surface (DSM)", info.dsm_path, os.path.basename(info.dsm_path))
    if info.ortho_path:
        add("ortho", "Orthomosaic", info.ortho_path, os.path.basename(info.ortho_path))
    for f in info.reports():
        add("report", os.path.basename(f), f, os.path.splitext(f)[1][1:].upper())
    return out


def human_size(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit == "bytes" else f"{n:,.1f} {unit}"
        n /= 1024.0
    return ""


def read_survey(path: str) -> SurveyInfo:
    """Summary of one project file (customer, site, date, files, piles, totals)."""
    from .project import Project
    st = os.stat(path)
    info = SurveyInfo(path=os.path.abspath(path), mtime=st.st_mtime)
    try:
        p = Project.load(path)
    except Exception as exc:  # noqa: BLE001
        info.error = f"Could not read: {exc}"
        info.name = os.path.splitext(os.path.basename(path))[0]
        return info
    try:
        info.name = p.name
        info.customer, info.site = p.customer_site()
        dated = p.report.survey_date or any(m.timestamp for m in p.images)
        info.date = p.survey_date() if dated else (p.created or "")[:10]
        info.n_images = len(p.images)
        info.images_dir, info.cloud_path = p.images_dir, p.cloud_path
        info.dsm_path, info.ortho_path = p.dsm_path, p.ortho_path
        info.units = p.units
        info.previous_survey = p.previous_survey
        for q in sorted(p.stockpiles, key=lambda q: q.id):
            m3 = q.result.cut_m3 if q.result else None
            kg = p.tonnage_kg(q) if q.result else None
            info.piles.append({"id": q.id, "name": q.name, "material": q.material, "color": p.pile_color(q),
                               "m3": m3, "kg": kg, "prev_ids": q.prev_ids})
            info.total_m3 += m3 or 0.0
            info.total_kg += kg or 0.0
    finally:
        p.close()
    return info


def find_projects(root: str):
    """Yield every project file under ``root`` (skips processing and image folders)."""
    root = os.path.abspath(root)
    base_depth = root.rstrip(os.sep).count(os.sep)
    for cur, dirs, files in os.walk(root):
        depth = cur.rstrip(os.sep).count(os.sep) - base_depth
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".") and depth < MAX_DEPTH]
        for fn in files:
            if is_project_file(fn):
                yield os.path.join(cur, fn)


# ------------------------------------------------------------------ grouping
@dataclass
class SiteGroup:
    customer: str
    site: str
    surveys: list               # newest first

    @property
    def latest(self) -> SurveyInfo:
        return self.surveys[0]

    @property
    def measured(self) -> SurveyInfo | None:
        """The newest survey that has piles."""
        return next((s for s in self.surveys if s.piles), None)


@dataclass
class CustomerGroup:
    name: str
    sites: list

    @property
    def n_surveys(self) -> int:
        return sum(len(s.surveys) for s in self.sites)


def _spelling(names) -> str:
    """The most used spelling of a name (ties: the most recent, which comes first)."""
    counts: dict = {}
    for n in names:
        counts[n.strip()] = counts.get(n.strip(), 0) + 1
    return max(counts, key=lambda n: (counts[n], -list(counts).index(n)))


def group(surveys) -> list[CustomerGroup]:
    custs: dict = {}
    for s in surveys:
        c = custs.setdefault(norm(s.customer_label), {})
        c.setdefault(norm(s.site_label), []).append(s)
    out = []
    for _ck, sites in custs.items():
        groups = []
        for _sk, lst in sites.items():
            lst.sort(key=lambda s: (s.date, s.mtime), reverse=True)
            groups.append(SiteGroup(_spelling(s.customer_label for s in lst),
                                    _spelling(s.site_label for s in lst), lst))
        groups.sort(key=lambda g: norm(g.site))
        name = _spelling(s.customer_label for g in groups for s in g.surveys)
        for g in groups:
            g.customer = name
        out.append(CustomerGroup(name, groups))
    out.sort(key=lambda c: (c.name == "No customer", norm(c.name)))
    return out


@dataclass
class PileHistory:
    name: str                 # the latest name
    material: str
    color: str
    m3: list                  # one value per survey (oldest first); None = not there / not computed
    kg: list
    present: list             # True where the pile was in that survey


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)) if path else ""


def site_history(surveys, max_surveys: int = 12) -> tuple[list, list, int | None]:
    """Each pile of a site across its surveys: (surveys oldest first, [PileHistory], ref).

    Only surveys that have piles count (one not measured yet says nothing about
    what was there). Piles are followed through their links to the survey they
    were carried from (its previous survey, kept by month-to-month tracking: not
    always the survey just before it); unlinked piles continue a pile of the same
    name. ``ref`` is the index of the survey the latest one follows on from (what
    its changes are measured against), or None with fewer than two surveys."""
    seq = [s for s in sorted(surveys, key=lambda s: (s.date, s.mtime)) if s.piles][-max_surveys:]
    by_path = {_path_key(s.path): k for k, s in enumerate(seq)}
    by_name_ = {}
    for k, s in enumerate(seq):
        by_name_.setdefault(os.path.basename(_path_key(s.path)), k)

    def follows(k: int) -> int | None:
        """Index of the survey that survey k follows on from."""
        prev = seq[k].previous_survey
        if prev:
            j = by_path.get(_path_key(prev))
            if j is None:                                   # library moved: same file name
                j = by_name_.get(os.path.basename(_path_key(prev)))
            if j is not None and j < k:
                return j
        return k - 1 if k > 0 else None

    tracks: list[PileHistory] = []
    maps: list[dict] = []          # per survey: pile id -> track index
    for k, s in enumerate(seq):
        j = follows(k)
        last = maps[j] if j is not None else {}
        cur: dict = {}
        taken: set = set()
        by_name = {norm(tracks[t].name): t for t in last.values()}
        for q in sorted(s.piles, key=lambda q: q["id"]):
            prev_ids = q.get("prev_ids")
            t = None
            if prev_ids:
                # the piece that kept the old number continues the line; other pieces start their own
                order = sorted(prev_ids, key=lambda i: (i != q["id"], i))
                t = next((last[i] for i in order if i in last and last[i] not in taken), None)
            elif prev_ids is None:
                t = by_name.get(norm(q["name"]))
                if t in taken:
                    t = None
            if t is None:
                tracks.append(PileHistory(q["name"], q.get("material", ""), q.get("color", ""),
                                          [None] * len(seq), [None] * len(seq), [False] * len(seq)))
                t = len(tracks) - 1
            taken.add(t)
            tr = tracks[t]
            tr.name, tr.material, tr.color = q["name"], q.get("material", tr.material), q.get("color") or tr.color
            tr.present[k] = True
            if q.get("m3") is not None:
                tr.m3[k] = (tr.m3[k] or 0.0) + q["m3"]
            if q.get("kg") is not None:
                tr.kg[k] = (tr.kg[k] or 0.0) + q["kg"]
            cur[q["id"]] = t
        maps.append(cur)
    # piles still there first (by name), then ones that are gone
    tracks.sort(key=lambda t: (bool(seq) and not t.present[-1], norm(t.name)))
    return seq, tracks, (follows(len(seq) - 1) if seq else None)


def find_previous(surveys, customer: str, site: str, day: str, exclude: str = "") -> SurveyInfo | None:
    """The same site's latest survey before ``day``."""
    ck, sk = norm(customer), norm(site)
    ex = os.path.normcase(os.path.abspath(exclude)) if exclude else ""
    best = None
    for s in surveys:
        if norm(s.site_label) != sk or (ck and norm(s.customer) and norm(s.customer) != ck):
            continue
        if ex and os.path.normcase(s.path) == ex:
            continue
        if s.date and day and s.date >= day:
            continue
        if best is None or (s.date, s.mtime) > (best.date, best.mtime):
            best = s
    return best


# ------------------------------------------------------------------ library
class Library:
    """The surveys under one or more library folders, with a cached index."""

    def __init__(self, roots, index_path: str | None = None):
        self.roots = [os.path.abspath(r) for r in roots if r]
        self.index_path = index_path or os.path.join(app_data_dir(), "library_index.json")
        self.surveys: list[SurveyInfo] = []
        self._lock = threading.Lock()

    def _load_index(self) -> dict:
        try:
            with open(self.index_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return {}

    def _save_index(self, idx: dict):
        try:
            tmp = self.index_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(idx, f)
            os.replace(tmp, self.index_path)
        except OSError:
            pass

    def scan(self, extra=(), progress=None) -> list[SurveyInfo]:
        """Find every survey (re-reading only changed project files).
        extra: project files outside the library folders to include (e.g. recent)."""
        with self._lock:
            idx = self._load_index()
            paths = []
            for r in self.roots:
                if os.path.isdir(r):
                    paths += list(find_projects(r))
            seen = {os.path.normcase(p) for p in paths}
            for p in extra:
                if p and os.path.exists(p) and os.path.normcase(os.path.abspath(p)) not in seen:
                    paths.append(os.path.abspath(p))
                    seen.add(os.path.normcase(os.path.abspath(p)))
            out = []
            for k, p in enumerate(paths):
                try:
                    mt = os.stat(p).st_mtime
                except OSError:
                    continue
                key = os.path.normcase(os.path.abspath(p))
                hit = idx.get(key)
                if hit and abs(hit.get("mtime", 0) - mt) < 1e-6:
                    info = SurveyInfo(**{k_: v for k_, v in hit.items() if k_ in SurveyInfo.__dataclass_fields__})
                else:
                    info = read_survey(p)
                    idx[key] = asdict(info)
                out.append(info)
                if progress:
                    progress(int(100 * (k + 1) / max(len(paths), 1)))
            live = {os.path.normcase(os.path.abspath(p)) for p in paths}
            idx = {k_: v for k_, v in idx.items() if k_ in live or not any(
                k_.startswith(os.path.normcase(r)) for r in self.roots)}
            self._save_index(idx)
            self.surveys = out
            return out

    def refresh_one(self, path: str) -> SurveyInfo | None:
        """Re-read one project after it was saved."""
        if not path or not os.path.exists(path):
            return None
        info = read_survey(path)
        with self._lock:
            idx = self._load_index()
            idx[os.path.normcase(os.path.abspath(path))] = asdict(info)
            self._save_index(idx)
            self.surveys = [s for s in self.surveys if os.path.normcase(s.path) != os.path.normcase(info.path)]
            self.surveys.append(info)
        return info

    def groups(self) -> list[CustomerGroup]:
        return group(self.surveys)

    def previous_of(self, customer: str, site: str, day: str, exclude: str = "") -> SurveyInfo | None:
        return find_previous(self.surveys, customer, site, day, exclude)

    def customers(self) -> list[str]:
        return [c.name for c in self.groups() if c.name != "No customer"]

    def sites_of(self, customer: str) -> list[str]:
        ck = norm(customer)
        for c in self.groups():
            if norm(c.name) == ck:
                return [s.site for s in c.sites]
        return []


# ------------------------------------------------------------ new surveys
def _existing(parent: str, name: str) -> str:
    """Reuse an existing folder whose name differs only in case/spacing."""
    try:
        for e in os.scandir(parent):
            if e.is_dir() and norm(e.name) == norm(name):
                return e.name
    except OSError:
        pass
    return name


def survey_dir(root: str, customer: str, site: str, day: str) -> str:
    cdir = _existing(root, folder_name(customer, "No customer"))
    sdir = _existing(os.path.join(root, cdir), folder_name(site, "Site"))
    base = os.path.join(root, cdir, sdir, day)
    out, n = base, 2
    while os.path.exists(out) and any(is_project_file(f) for f in os.listdir(out)):
        out = f"{base} ({n})"
        n += 1
    return out


def create_survey(root: str, customer: str, site: str, day: str, previous_path: str = "",
                  units: str = "us"):
    """Make the survey's folder and project (saved). Standing settings (materials,
    densities, colours, report details) come from the site's previous survey."""
    from .project import Project
    folder = survey_dir(root, customer, site, day)
    os.makedirs(folder, exist_ok=True)
    p = Project(name=f"{site} {day}", units=units)
    p.path = os.path.join(folder, f"{folder_name(site, 'Site')} {day}{PROJECT_EXT}")
    if previous_path and os.path.exists(previous_path):
        prev = Project.load(previous_path)
        try:
            p.inherit_settings(prev)
        finally:
            prev.close()
        p.previous_survey = os.path.abspath(previous_path)
    p.report.customer, p.report.site, p.report.survey_date = customer, site, day
    p.save()
    return p


def copy_images(src: str, dst: str, progress=None, cancelled=lambda: False) -> int:
    """Copy a flight's photos into the survey (keeps sub-folders). Returns the count."""
    from .exif import list_images
    files = list_images(src)
    for k, f in enumerate(files):
        if cancelled():
            raise RuntimeError("Cancelled")
        rel = os.path.relpath(f, src)
        out = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if not os.path.exists(out) or os.path.getsize(out) != os.path.getsize(f):
            shutil.copy2(f, out)
        if progress:
            progress(int(100 * (k + 1) / max(len(files), 1)), f"Copying photos {k + 1:,} / {len(files):,}")
    return len(files)


def auto_cloud_cell(info: dict) -> float:
    """A surface cell size for a point cloud: about 3 points per cell (clamped)."""
    (x0, y0, _), (x1, y1, _) = info["mins"], info["maxs"]
    area = max((x1 - x0) * (y1 - y0), 1e-6)
    return float(max(0.02, min(1.0, round((3 * area / max(info["points"], 1)) ** 0.5, 3))))


def attach_results(project, source: str, copy: bool = True, cell: float | None = None, crs=None,
                   progress=None) -> dict:
    """Bring existing results into a survey: an ODM/WebODM results folder, a point
    cloud (LAS/LAZ/XYZ: a DSM is built from it) or a DSM GeoTIFF. Files are copied
    into the survey's Results/ folder when ``copy``. Returns what was set."""
    from ..engine import odm
    from .pointcloud import CLOUD_EXTS, cloud_info, rasterize_cloud
    prog = progress or (lambda *a: None)
    dest = os.path.join(project.folder, "Results")
    found: dict = {}
    if os.path.isdir(source):
        outs = odm.collect_outputs(source)
        if not outs:
            raise RuntimeError("No OpenDroneMap results (odm_dem/dsm.tif …) found in that folder.")
        found = {k: v for k, v in outs.items() if k in ("dsm", "dtm", "ortho", "cloud", "report", "stats")}
        project.odm_dir = source
    else:
        ext = os.path.splitext(source)[1].lower()
        if ext in CLOUD_EXTS:
            found["cloud"] = source
        elif ext in (".tif", ".tiff"):
            found["dsm"] = source
        else:
            raise RuntimeError(f"Not a point cloud or GeoTIFF: {os.path.basename(source)}")
    if copy:
        os.makedirs(dest, exist_ok=True)
        names = {"dsm": "dsm.tif", "dtm": "dtm.tif", "ortho": "orthomosaic.tif", "report": "odm_report.pdf",
                 "stats": "stats.json"}
        items = list(found.items())
        for k, (key, path) in enumerate(items):
            out = os.path.join(dest, names.get(key, os.path.basename(path)))
            if os.path.abspath(out) != os.path.abspath(path):
                prog(int(60 * k / max(len(items), 1)), f"Copying {os.path.basename(path)}")
                shutil.copy2(path, out)
            found[key] = out
    if "dsm" not in found and "cloud" in found:
        info = cloud_info(found["cloud"])
        if cell is None:
            cell = auto_cloud_cell(info)
        if copy:
            out_dir = dest
        else:      # an unsaved project has no folder yet: keep the surface next to the cloud
            out_dir = os.path.join(project.folder, "surfaces") if project.path else os.path.dirname(found["cloud"])
        stem = os.path.splitext(os.path.basename(found["cloud"]))[0]
        out = os.path.join(out_dir, "dsm_from_cloud.tif" if copy else f"{stem}_dsm.tif")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        found["dsm"] = rasterize_cloud(found["cloud"], out, cell, "mean", crs,
                                       progress=lambda v: prog(60 + int(v * 0.4), "Building the surface (DSM)"))
    project.dsm_path = found.get("dsm", project.dsm_path)
    project.dtm_path = found.get("dtm", project.dtm_path)
    project.ortho_path = found.get("ortho", project.ortho_path)
    project.cloud_path = found.get("cloud", project.cloud_path)
    return found
