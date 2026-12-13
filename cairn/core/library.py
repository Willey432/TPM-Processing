"""Survey library: every survey on disk, organised customer -> site -> survey.

New surveys are filed like this (projects saved anywhere else under a library
folder are found too, whatever their folders are called):

    <library>/<Customer>/<Site>/<Section>/<YYYY-MM-DD>/
        <Customer>_<Site>_<Section>_<YYYY-MM-DD>.tpm   the project (.cairn: made under the earlier name)

Sections: Stockpiles, Site Maps, Other Projects. Surveys filed before sections
existed (<Customer>/<Site>/<date>) count as Stockpiles. A customer or site can
be added before it has any survey: its folder carries a small marker file.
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
MAX_DEPTH = 8
SECTIONS = ["Stockpiles", "Site Maps", "Other Projects"]
DEFAULT_SECTION = SECTIONS[0]
CUSTOMER_MARK, SITE_MARK = ".tpm-customer", ".tpm-site"


def section_of(name: str) -> str:
    """The section a name stands for ('site maps' -> 'Site Maps'), or ''."""
    n = " ".join((name or "").casefold().split())
    return next((x for x in SECTIONS if x.casefold() == n), "")


def app_data_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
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
    section: str = ""
    piles_checked: str = ""
    work: str = ""
    history: list = field(default_factory=list)     # who did what, when (the survey file's history)
    run_s: float = 0.0                               # how long its processing took (0 = not known)
    quality: dict = field(default_factory=dict)     # the point cloud's grade and figures (core/quality)
    lat: float | None = None        # centre of the photos (for matching new photos to a site)
    lon: float | None = None
    site_saved: bool = False        # the site was typed in (not taken from the survey's name)

    @property
    def section_label(self) -> str:
        """Its section: as saved, else the folder it is filed in, else Stockpiles."""
        sec = section_of(self.section)
        if not sec:
            parts = os.path.normpath(self.folder).split(os.sep)
            sec = next((section_of(x) for x in reversed(parts[-3:]) if section_of(x)), "")
        return sec or DEFAULT_SECTION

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


def photo_centre(images) -> tuple[float | None, float | None]:
    """Mean GPS position of the photos that carry one."""
    pts = [(m.lat, m.lon) for m in images if getattr(m, "lat", None) is not None and getattr(m, "lon", None) is not None]
    if not pts:
        return None, None
    return sum(a for a, _ in pts) / len(pts), sum(b for _, b in pts) / len(pts)


def distance_m(lat1, lon1, lat2, lon2) -> float:
    import math
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


MATCH_RADIUS_M = 400.0


def nearest_survey(surveys, lat, lon, exclude: str = "", max_m: float = MATCH_RADIUS_M):
    """The filed survey (with a customer and site) whose photos were taken closest to ``lat, lon``,
    within ``max_m``; the newest wins a tie. None if nothing is near."""
    if lat is None or lon is None:
        return None
    ex = os.path.normcase(os.path.abspath(exclude)) if exclude else ""
    near = []
    for s in surveys:
        if s.lat is None or s.lon is None or not (s.customer and s.site):
            continue
        if ex and os.path.normcase(s.path) == ex:
            continue
        d = distance_m(lat, lon, s.lat, s.lon)
        if d <= max_m:
            near.append((d, s))
    if not near:
        return None
    dmin = min(d for d, _ in near)
    close = [s for d, s in near if d <= dmin + 50]       # same place: take the newest survey there
    return max(close, key=lambda s: s.date or "")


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
        info.site_saved = bool((p.report.site or "").strip())
        dated = p.report.survey_date or any(m.timestamp for m in p.images)
        info.date = p.survey_date() if dated else (p.created or "")[:10]
        info.n_images = len(p.images)
        info.images_dir, info.cloud_path = p.images_dir, p.cloud_path
        info.dsm_path, info.ortho_path = p.dsm_path, p.ortho_path
        info.units = p.units
        info.previous_survey = p.previous_survey
        info.section = section_of(p.report.section)
        info.lat, info.lon = photo_centre(p.images)
        info.piles_checked = getattr(p.report, "piles_checked", "")
        info.work = getattr(p.report, "work", "")
        info.history = list(getattr(p, "history", []))[-60:]
        try:
            info.run_s = float((p.processing or {}).get("run_s") or 0)
        except (TypeError, ValueError):
            info.run_s = 0.0
        try:
            from .quality import assess, grade
            q = (p.processing or {}).get("quality")
            info.quality = grade(dict(q)) if isinstance(q, dict) and q else assess(p)
        except Exception:  # noqa: BLE001
            info.quality = {}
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
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".") and depth < MAX_DEPTH
                   and not d.endswith(".part")]
        if ".tpm-synced" in files:      # copied up to the shared library (core/libsync): that copy is the one
            continue
        for fn in files:
            if is_project_file(fn):
                yield os.path.join(cur, fn)


# ------------------------------------------------------------------ grouping
@dataclass
class SiteGroup:
    customer: str
    site: str
    surveys: list               # newest first

    folder: str = ""            # its folder when added before it had surveys

    @property
    def latest(self) -> SurveyInfo | None:
        return self.surveys[0] if self.surveys else None

    def in_section(self, section: str) -> list:
        return [s for s in self.surveys if s.section_label == section]

    @property
    def measured(self) -> SurveyInfo | None:
        """The newest survey that has piles."""
        return next((s for s in self.surveys if s.piles), None)


@dataclass
class CustomerGroup:
    name: str
    sites: list
    folder: str = ""

    @property
    def n_surveys(self) -> int:
        return sum(len(s.surveys) for s in self.sites)


def _spelling(names) -> str:
    """The most used spelling of a name (ties: the most recent, which comes first)."""
    counts: dict = {}
    for n in names:
        counts[n.strip()] = counts.get(n.strip(), 0) + 1
    return max(counts, key=lambda n: (counts[n], -list(counts).index(n)))


def group(surveys, places=()) -> list[CustomerGroup]:
    """places: [(customer, site or "", folder)] added (folders) before they had surveys."""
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
        name = _spelling(s.customer_label for g in groups for s in g.surveys)
        for g in groups:
            g.customer = name
        out.append(CustomerGroup(name, groups))
    by = {norm(c.name): c for c in out}
    for cust, site, folder in sorted(places, key=lambda t: bool(t[1])):     # customers first
        c = by.get(norm(cust))
        if c is None:
            c = by[norm(cust)] = CustomerGroup(cust, [])
            out.append(c)
        if not site:
            c.folder = c.folder or folder
            continue
        g = next((g for g in c.sites if norm(g.site) == norm(site)), None)
        if g is None:
            c.sites.append(SiteGroup(c.name, site, [], folder))
        elif not g.folder:
            g.folder = folder
    for c in out:
        c.sites.sort(key=lambda g: norm(g.site))
    out.sort(key=lambda c: (c.name == "No customer", norm(c.name)))
    return out


def find_places(root: str) -> list[tuple]:
    """Customers and sites added in the library folder: [(customer, site or "", folder)]."""
    out = []
    try:
        custs = [e for e in os.scandir(root) if e.is_dir() and not e.name.startswith(".")]
    except OSError:
        return out
    for c in custs:
        if os.path.exists(os.path.join(c.path, CUSTOMER_MARK)):
            out.append((c.name, "", c.path))
        try:
            for st in os.scandir(c.path):
                if st.is_dir() and os.path.exists(os.path.join(st.path, SITE_MARK)):
                    out.append((c.name, st.name, st.path))
        except OSError:
            pass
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


def find_previous(surveys, customer: str, site: str, day: str, exclude: str = "",
                  section: str = "") -> SurveyInfo | None:
    """The same site's latest survey before ``day`` (in ``section``, when given)."""
    ck, sk = norm(customer), norm(site)
    ex = os.path.normcase(os.path.abspath(exclude)) if exclude else ""
    best = None
    for s in surveys:
        if norm(s.site_label) != sk or (ck and norm(s.customer) and norm(s.customer) != ck):
            continue
        if ex and os.path.normcase(s.path) == ex:
            continue
        if section and s.section_label != section:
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
        self.places: list[tuple] = []          # customers and sites added before they had surveys
        self._lock = threading.Lock()

    def _load_index(self) -> dict:
        try:
            with open(self.index_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return {}

    def _save_index(self, idx: dict):
        try:
            from .fileio import write_json
            write_json(self.index_path, idx)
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
                if hit and abs(hit.get("mtime", 0) - mt) < 1e-6 and "site_saved" in hit:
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
            self.places = [pl for r in self.roots if os.path.isdir(r) for pl in find_places(r)]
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
        return group(self.surveys, self.places)

    def previous_of(self, customer: str, site: str, day: str, exclude: str = "",
                    section: str = "") -> SurveyInfo | None:
        return find_previous(self.surveys, customer, site, day, exclude, section)

    def forget_under(self, folder: str):
        """A folder was deleted: drop what was in it."""
        f = os.path.normcase(os.path.abspath(folder)) + os.sep
        self.surveys = [s for s in self.surveys if not os.path.normcase(s.path).startswith(f)]
        self.places = [pl for pl in self.places if not (os.path.normcase(pl[2]) + os.sep).startswith(f)]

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


def customer_dir(root: str, customer: str) -> str:
    return os.path.join(root, _existing(root, folder_name(customer, "No customer")))


def site_dir(root: str, customer: str, site: str) -> str:
    c = customer_dir(root, customer)
    return os.path.join(c, _existing(c, folder_name(site, "Site")))


def add_customer(root: str, customer: str) -> str:
    """Make a customer's folder (shown in the library before it has surveys)."""
    d = customer_dir(root, customer)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, CUSTOMER_MARK), "a").close()
    return d


def add_site(root: str, customer: str, site: str) -> str:
    """Make a site's folder with its sections (shown in the library before it has surveys)."""
    add_customer(root, customer)
    d = site_dir(root, customer, site)
    for sec in SECTIONS:
        os.makedirs(os.path.join(d, sec), exist_ok=True)
    open(os.path.join(d, SITE_MARK), "a").close()
    return d


def survey_name(customer: str, site: str, day: str, section: str = DEFAULT_SECTION) -> str:
    """The automatic name of a survey and its project file: Customer_Site_Section_date."""
    sec = section_of(section) or DEFAULT_SECTION
    return "_".join(folder_name(x, "") for x in (customer, site, sec, day) if folder_name(x, ""))


def survey_dir(root: str, customer: str, site: str, day: str, section: str = DEFAULT_SECTION) -> str:
    sdir = site_dir(root, customer, site)
    sec = section_of(section) or DEFAULT_SECTION
    base = os.path.join(sdir, _existing(sdir, sec), day)
    out, n = base, 2
    while os.path.exists(out) and any(is_project_file(f) for f in os.listdir(out)):
        out = f"{base} ({n})"
        n += 1
    return out


def survey_path(root: str, customer: str, site: str, day: str, section: str = DEFAULT_SECTION) -> str:
    """Where a new survey's project file goes: <library>/<Customer>/<Site>/<Section>/<date>/<name>.tpm"""
    folder = survey_dir(root, customer, site, day, section)
    return os.path.join(folder, folder_name(survey_name(customer, site, day, section), "Survey") + PROJECT_EXT)


def create_survey(root: str, customer: str, site: str, day: str, previous_path: str = "",
                  units: str = "us", section: str = DEFAULT_SECTION):
    """Make the survey's folder and project (saved). Standing settings (materials,
    densities, colours, report details) come from the site's previous survey."""
    from .project import Project
    section = section_of(section) or DEFAULT_SECTION
    add_site(root, customer, site)
    path = survey_path(root, customer, site, day, section)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    p = Project(name=survey_name(customer, site, day, section), units=units)
    p.path = path
    if previous_path and os.path.exists(previous_path):
        prev = Project.load(previous_path)
        try:
            p.inherit_settings(prev)
        finally:
            prev.close()
        p.previous_survey = os.path.abspath(previous_path)
    p.report.customer, p.report.site, p.report.survey_date = customer, site, day
    p.report.section = section
    p.save()
    return p


def inside(path: str, roots) -> bool:
    """Is ``path`` strictly inside one of the library folders (never a library folder itself)?"""
    p = os.path.normcase(os.path.abspath(path))
    for r in roots:
        r = os.path.normcase(os.path.abspath(r))
        if p != r and p.startswith(r.rstrip(os.sep) + os.sep):
            return True
    return False


SURVEY_DATA_DIRS = {"images", "processing", "results", "report", "reports", "surfaces", ".cairn_cache",
                    "deliver", "delivery"}


def survey_targets(project_path: str) -> list[str]:
    """What deleting a survey saved outside the projects folder removes: its project file and, when
    nothing else is filed with it, its data folders (Images, processing, Results, Report…) or its
    whole folder when that holds nothing but this survey. Never other people's files."""
    proj = os.path.abspath(project_path)
    folder = os.path.dirname(proj)
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return [proj] if os.path.exists(proj) else []
    mine = {os.path.normcase(proj), os.path.normcase(proj + ".bak")}
    others = [e for e in entries if e.is_file() and is_project_file(e.name)
              and os.path.normcase(e.path) not in mine]
    out = [e.path for e in entries if os.path.normcase(e.path) in mine]
    if others:
        return out                                   # shares the folder with other surveys: just its file
    data = [e.path for e in entries if e.is_dir() and e.name.lower() in SURVEY_DATA_DIRS]
    rest = [e for e in entries if os.path.normcase(e.path) not in mine and e.path not in data]
    whole = not rest and os.path.dirname(folder) != folder and os.path.basename(folder)
    return [folder] if whole else out + data


def delete_paths(paths) -> list[str]:
    """Delete files and folders for good. Returns the errors."""
    errors = []
    for p in paths:
        try:
            if os.path.isdir(p):
                shutil.rmtree(p)
            elif os.path.exists(p):
                os.remove(p)
        except OSError as exc:
            errors.append(f"{p}: {exc}")
    return errors


def delete_folder(path: str, roots, trash=None) -> None:
    """Delete a customer's, site's, section's or survey's folder from the disk (for good, unless
    ``trash(path) -> bool`` moves it to the recycle bin). Only inside a library folder."""
    if not inside(path, roots):
        raise ValueError("Only folders inside a library folder can be deleted here.")
    if not os.path.isdir(path):
        return
    if trash is not None and trash(path):
        return
    shutil.rmtree(path)


def copy_images(src: str, dst: str, progress=None, cancelled=lambda: False) -> int:
    """Copy a flight's photos into the survey (keeps sub-folders). Returns the count."""
    from .exif import list_images
    from concurrent.futures import ThreadPoolExecutor
    files = list_images(src)

    def one(f):
        if cancelled():
            raise RuntimeError("Cancelled")
        out = os.path.join(dst, os.path.relpath(f, src))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if not os.path.exists(out) or os.path.getsize(out) != os.path.getsize(f):
            shutil.copy2(f, out)

    # a few copies side by side: quicker from a card reader, a USB drive or a network share
    with ThreadPoolExecutor(max_workers=4) as pool:
        for k, _ in enumerate(pool.map(one, files)):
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


# ------------------------------------------------------------------ refiling
def _root_of(path: str, roots) -> str:
    """The library folder ``path`` is inside (the deepest one), else ''."""
    p = os.path.normcase(os.path.abspath(path))
    best = ""
    for r in roots or ():
        if not r:
            continue
        rr = os.path.normcase(os.path.abspath(r)).rstrip(os.sep) + os.sep
        if p.startswith(rr) and len(rr) > len(best):
            best = os.path.abspath(r)
    return best


def misfiled_target(info: SurveyInfo, roots) -> str:
    """The folder a survey belongs in when it sits in another customer's or site's folder ('' when it is
    filed right, isn't in the library, or has no customer and site to be filed under).

    A survey's customer and site come from what is saved in it, so one that was saved into another site's
    folder (or whose site was changed after saving) shows under its own site while its files sit with the
    other site's: "Open folder" went to the wrong site, and two surveys sharing a folder share its files."""
    if info.error or not (info.customer.strip() and info.site.strip() and info.site_saved):
        return ""
    root = _root_of(info.path, roots)
    if not root:
        return ""
    parts = os.path.relpath(info.folder, root).split(os.sep)
    if (len(parts) >= 3 and norm(parts[0]) == norm(folder_name(info.customer, "No customer"))
            and norm(parts[1]) == norm(folder_name(info.site, "Site"))):
        return ""
    day = info.date or os.path.basename(info.folder)
    return survey_dir(root, info.customer, info.site, day, info.section_label)


_PATH_ATTRS = ("images_dir", "dsm_path", "dtm_path", "ortho_path", "cloud_path", "odm_dir", "checkpoints_path")


def refile(path: str, roots) -> str:
    """Move a misfiled survey into its own site's folder; returns its project file's new path (the same
    path when nothing had to move). A survey alone in its folder moves with the whole folder; one sharing
    its folder with another survey takes copies of its own surfaces, photo map and point cloud (the photos
    stay where they are), so the two never share files again."""
    import shutil
    from .project import Project
    path = os.path.abspath(path)
    info = read_survey(path)
    target = misfiled_target(info, roots)
    if not target:
        return path
    old = info.folder
    others = [f for f in os.listdir(old) if is_project_file(f)
              and os.path.normcase(os.path.join(old, f)) != os.path.normcase(path)]
    p = Project.load(path)
    try:
        prefix = os.path.normcase(old.rstrip(os.sep) + os.sep)

        def under(x: str) -> bool:
            return bool(x) and os.path.normcase(os.path.abspath(x)).startswith(prefix)

        def moved(x: str) -> str:
            return os.path.join(target, os.path.relpath(os.path.abspath(x), old)) if under(x) else x

        os.makedirs(os.path.dirname(target), exist_ok=True)
        if not others:
            if os.path.isdir(target):
                for e in os.listdir(old):
                    shutil.move(os.path.join(old, e), os.path.join(target, e))
                os.rmdir(old)
            else:
                shutil.move(old, target)
            remap = moved
        else:
            os.makedirs(target, exist_ok=True)
            copied = set()
            for k in ("dsm_path", "dtm_path", "ortho_path", "cloud_path", "checkpoints_path"):
                src = getattr(p, k)
                if under(src) and os.path.isfile(src):
                    dst = moved(src)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                    copied.add(os.path.normcase(os.path.abspath(src)))
            for ext in ("", ".bak"):
                if os.path.exists(path + ext):
                    shutil.move(path + ext, os.path.join(target, os.path.basename(path) + ext))
            try:
                os.remove(path + ".editing")
            except OSError:
                pass

            def remap(x: str) -> str:
                return moved(x) if x and os.path.normcase(os.path.abspath(x)) in copied else x
        for k in _PATH_ATTRS:
            setattr(p, k, remap(getattr(p, k)))
        for m in p.images:
            m.path = remap(m.path)
        for q in p.stockpiles:
            if getattr(q, "reference_path", ""):
                q.reference_path = remap(q.reference_path)
        p.report.logo_path = remap(p.report.logo_path)
        p.cutfill.reference_path = remap(p.cutfill.reference_path)
        new = os.path.join(target, os.path.basename(path))
        p.save(new)
    finally:
        p.close()
    _prune_up(old, _root_of(old, roots))
    return new


def _prune_up(folder: str, root: str):
    """Remove folders left empty by a move, up to (not including) the site's folder."""
    for _ in range(2):
        if not folder or not root or os.path.normcase(folder) == os.path.normcase(root):
            return
        try:
            if os.path.isdir(folder):
                if os.listdir(folder):
                    return
                os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)
