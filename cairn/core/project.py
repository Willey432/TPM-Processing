"""Project model and persistence (JSON, ``.tpm`` extension; ``.cairn`` files from before open too).

Paths inside the project file are stored relative to the project file when
possible so a project folder can be moved or copied to another PC.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from datetime import date, datetime

from .. import APP_NAME, __version__
from . import units as U
from .exif import ImageMeta
from .volumes import VolumeResult

# --------------------------------------------------------------------- colors
# Categorical slots, assigned to materials in a fixed order the first time each
# material is used in a project, then frozen so a material keeps its color.
MATERIAL_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600",
                   "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER_COLOR = "#8c8c8c"
# Extra swatches offered in the colour picker (the 8 above come first).
EXTRA_COLORS = ["#0f4a96", "#9e2324", "#7a5230", "#c2a878", "#5b6770", "#b8bfc6", "#1b1b1b", "#f5d90a"]


def ink_on(color: str) -> str:
    """Black or white text, whichever reads better on ``color``."""
    c = color.lstrip("#")
    try:
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return "#ffffff"
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (r, g, b)]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return "#0b0b0b" if (lum + 0.05) / 0.05 > 1.05 / (lum + 0.05) else "#ffffff"


def valid_color(c: str) -> str:
    c = (c or "").strip()
    if len(c) == 7 and c.startswith("#"):
        try:
            int(c[1:], 16)
            return c.lower()
        except ValueError:
            pass
    return ""


def _tyd3(v: float) -> float:
    """tons/yd3 -> kg/m3"""
    return U.US.density_to_kgm3(v)


# Typical loose-stockpile bulk densities.  These are starting points only:
# calibrate against scale tickets or a bulk density test for each material.
DEFAULT_MATERIALS = [
    ("#57 Stone", _tyd3(1.40)),
    ("#67 Stone", _tyd3(1.40)),
    ("#8 Stone", _tyd3(1.40)),
    ("#3 Stone", _tyd3(1.35)),
    ("Crusher Run / ABC", _tyd3(1.50)),
    ("Screenings", _tyd3(1.45)),
    ("Manufactured Sand", _tyd3(1.45)),
    ("Concrete Sand", _tyd3(1.35)),
    ("Rip Rap", _tyd3(1.40)),
    ("Surge / Shot Rock", _tyd3(1.45)),
    ("Fill Dirt", _tyd3(1.20)),
    ("Topsoil", _tyd3(1.10)),
    ("Recycled Concrete", _tyd3(1.25)),
    ("Unassigned", _tyd3(1.40)),
]


@dataclass
class Material:
    name: str
    density_kgm3: float
    price_per_ton: float = 0.0   # optional, used for inventory value
    color: str = ""              # chosen map colour ("" = automatic)

    def to_dict(self):
        return asdict(self)


@dataclass
class Stockpile:
    id: int
    name: str
    polygon: list                       # [(x, y), ...] in surface CRS
    material: str = "Unassigned"
    base_method: str = "auto"
    base_elevation: float | None = None  # CRS vertical units, for 'fixed'
    reference_path: str = ""             # for 'surface'
    notes: str = ""
    result: VolumeResult | None = None
    stale: bool = True
    color: str = ""                      # this pile's own colour ("" = its material's colour)
    # Which pile(s) of the previous survey this one continues: None = not linked
    # (matched by position when comparing), [] = new since the previous survey,
    # [3] = continues pile 3, [3, 5] = piles 3 and 5 merged into this one.
    prev_ids: list | None = None
    # Stretches of the outline where the toe is hidden (a tree over it): [[(x, y), ...], ...]. The toe there
    # is assumed from the real toe either side, and the pile under the cover from what can be seen of it.
    hidden_toe: list = field(default_factory=list)
    bunker: list = field(default_factory=list)   # its bunker's walls: 4 points (core/bunkers), or none

    @property
    def own_name(self) -> str:
        """The pile's name when it has one of its own ("" for a plain number or the old "Pile 7")."""
        n = (self.name or "").strip()
        return "" if n in ("", str(self.id), f"Pile {self.id}") else n

    @property
    def label(self) -> str:
        """How customers see it: the number, then the material ("3 Concrete Sand")."""
        mat = "" if (self.material or "Unassigned") == "Unassigned" else self.material
        return " ".join(t for t in (str(self.id), mat) if t)

    def to_dict(self, rel) -> dict:
        return {
            "id": self.id, "name": self.name, "polygon": [list(p) for p in self.polygon],
            "material": self.material, "base_method": self.base_method, "color": self.color,
            "base_elevation": self.base_elevation, "reference_path": rel(self.reference_path),
            "notes": self.notes, "result": self.result.to_dict() if self.result else None,
            "stale": self.stale, "prev_ids": self.prev_ids,
            "hidden_toe": [[list(p) for p in h] for h in self.hidden_toe],
            "bunker": [list(p) for p in self.bunker],
        }

    @classmethod
    def from_dict(cls, d: dict, absf) -> "Stockpile":
        return cls(
            id=int(d["id"]), name=d.get("name", ""), polygon=[tuple(p) for p in d["polygon"]],
            material=d.get("material", "Unassigned"), base_method=d.get("base_method", "tin"),
            base_elevation=d.get("base_elevation"), reference_path=absf(d.get("reference_path", "")),
            notes=d.get("notes", ""),
            result=VolumeResult.from_dict(d["result"]) if d.get("result") else None,
            stale=d.get("stale", True), color=valid_color(d.get("color", "")),
            prev_ids=[int(i) for i in d["prev_ids"]] if isinstance(d.get("prev_ids"), list) else None,
            hidden_toe=[[(float(x), float(y)) for x, y in h] for h in d.get("hidden_toe") or [] if len(h) >= 2],
            bunker=[(float(x), float(y)) for x, y in d.get("bunker") or []] if len(d.get("bunker") or []) == 4 else [],
        )


@dataclass
class ReportInfo:
    company: str = ""
    company_contact: str = ""
    customer: str = ""
    site: str = ""
    location: str = ""
    survey_date: str = ""        # ISO date
    section: str = ""            # library section: Stockpiles, Site Maps or Other Projects
    prepared_by: str = ""
    notes: str = ""
    logo_path: str = ""
    map_style: str = "material"  # material | height | outline
    map_extent: str = "site"     # site | piles
    include_uncertainty: bool = False    # never on customer reports (kept so older projects load)
    include_header_block: bool = True
    include_value: bool = False
    include_changes: bool = True     # changes since the previous survey (when there is one)
    piles_checked: str = ""
    work: str = ""                   # what the point cloud is for: stockpiles | cutfill | contours          # "yes" once someone has gone over the piles, "no" = only auto-found


@dataclass
class CutFillSettings:
    reference_type: str = "surface"  # surface | landxml | elevation
    reference_path: str = ""
    design_epsg: int = 0
    landxml_surface: str = ""
    design_elevation: float = 0.0     # CRS vertical units
    mode: str = "design"
    cell_m: float = 0.25
    tolerance_m: float = 0.0
    boundary: list = field(default_factory=list)
    use_piles_as_regions: bool = False


@dataclass
class Project:
    path: str = ""
    name: str = "Untitled survey"
    created: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    units: str = "us"
    images_dir: str = ""
    images: list[ImageMeta] = field(default_factory=list)
    dsm_path: str = ""
    dtm_path: str = ""
    ortho_path: str = ""
    cloud_path: str = ""
    odm_dir: str = ""
    vertical_accuracy_m: float = 0.03
    volume_cell_m: float = 0.0          # 0 = native DSM resolution
    materials: list[Material] = field(default_factory=lambda: [Material(n, d) for n, d in DEFAULT_MATERIALS])
    material_slots: dict = field(default_factory=dict)
    stockpiles: list[Stockpile] = field(default_factory=list)
    report: ReportInfo = field(default_factory=ReportInfo)
    cutfill: CutFillSettings = field(default_factory=CutFillSettings)
    processing: dict = field(default_factory=dict)
    map_rotation: float = 0.0      # degrees the 2D map is turned clockwise (0 = north up)
    checkpoints_path: str = ""
    checkpoints_format: str = "PNEZD"
    previous_survey: str = ""           # the same site's earlier survey (project file) piles are compared with
    ignored: list = field(default_factory=list)   # outlines marked "not a pile": searches leave them out
    history: list = field(default_factory=list)   # who did what, when: [{who, what, detail, when}] (activity.py)
    _cache: dict = field(default_factory=dict, repr=False, compare=False)
    # a folder being processed now: its files are left closed, so ODM can replace them (Windows)
    _hold_dir: str = field(default="", repr=False, compare=False)

    # ---------------------------------------------------------------- basics
    @property
    def folder(self) -> str:
        return os.path.dirname(os.path.abspath(self.path)) if self.path else os.getcwd()

    @property
    def unit_system(self) -> U.UnitSystem:
        return U.get(self.units)

    def material(self, name: str) -> Material:
        for m in self.materials:
            if m.name == name:
                return m
        m = Material(name, _tyd3(1.40))
        self.materials.append(m)
        return m

    def material_color(self, name: str) -> str:
        for m in self.materials:
            if m.name == name and valid_color(m.color):
                return valid_color(m.color)
        slot = self.material_slots.get(name)
        if slot is None:
            used = set(self.material_slots.values())
            free = [i for i in range(len(MATERIAL_COLORS)) if i not in used]
            slot = free[0] if free else -1
            self.material_slots[name] = slot
        return MATERIAL_COLORS[slot] if 0 <= slot < len(MATERIAL_COLORS) else OTHER_COLOR

    def pile_color(self, p: "Stockpile") -> str:
        """The colour a pile is drawn with everywhere (map, reports, 3D, KML)."""
        return valid_color(p.color) or self.material_color(p.material)

    def customer_site(self) -> tuple[str, str]:
        return self.report.customer.strip(), (self.report.site or self.name).strip()

    def inherit_settings(self, template: "Project"):
        """Take a site's standing settings from its previous survey: units, materials,
        densities, colours, accuracy, report details and cut/fill set-up."""
        from copy import deepcopy
        self.units = template.units
        self.materials = deepcopy(template.materials)
        self.material_slots = dict(template.material_slots)
        self.vertical_accuracy_m, self.volume_cell_m = template.vertical_accuracy_m, template.volume_cell_m
        self.report = ReportInfo(**asdict(template.report))
        self.report.piles_checked = ""
        self.report.survey_date = ""
        self.cutfill = deepcopy(template.cutfill)
        self.checkpoints_format = template.checkpoints_format

    def next_pile_id(self) -> int:
        return max((p.id for p in self.stockpiles), default=0) + 1

    def pile(self, pid: int) -> Stockpile | None:
        for p in self.stockpiles:
            if p.id == pid:
                return p
        return None

    def flight_days(self) -> list[str]:
        """The days the photos were taken (from their DJI DateTimeOriginal tags), earliest first."""
        days = set()
        for m in self.images:
            d = (m.timestamp or "")[:10]
            try:
                if date.fromisoformat(d).year >= 2010:      # skip unset camera clocks (e.g. 2000-01-01)
                    days.add(d)
            except ValueError:
                pass
        return sorted(days)

    def flight_date(self) -> str:
        days = self.flight_days()
        return days[0] if days else ""

    def survey_date(self) -> str:
        """The day the site was flown: as picked (it starts as the day the photos were taken)."""
        return self.report.survey_date or self.flight_date() or date.today().isoformat()

    # --------------------------------------------------------------- surfaces
    def _open(self, key, path, factory):
        if not path or not os.path.exists(path):
            return None
        if self._hold_dir and os.path.normcase(os.path.abspath(path)).startswith(
                os.path.normcase(os.path.join(os.path.abspath(self._hold_dir), ""))):
            return None
        c = self._cache.get(key)
        if c is not None and c.path == path:
            return c
        if c is not None:
            c.close()
        obj = factory(path)
        self._cache[key] = obj
        return obj

    def dsm(self):
        from .surface import Surface
        return self._open("dsm", self.dsm_path, lambda p: Surface(p, "DSM"))

    def dtm(self):
        from .surface import Surface
        return self._open("dtm", self.dtm_path, lambda p: Surface(p, "DTM"))

    def ortho(self):
        from .surface import Ortho
        return self._open("ortho", self.ortho_path, Ortho)

    def reference_surface(self, path: str):
        """Open (and cache) a secondary surface, re-projected to the DSM CRS."""
        from .surface import Surface
        if not path or not os.path.exists(path):
            return None
        key = "ref:" + path
        if key not in self._cache:
            dsm = self.dsm()
            self._cache[key] = Surface(path, os.path.basename(path), dsm.crs if dsm else None)
        return self._cache[key]

    def close(self):
        for v in self._cache.values():
            try:
                v.close()
            except Exception:
                pass
        self._cache.clear()

    # ------------------------------------------------------------ volumes
    def _volume_args(self, p: Stockpile, dsm, refs: dict):
        ref = None
        if p.base_method == "surface":
            from .surface import Surface
            path = p.reference_path or self.dtm_path
            if path and os.path.exists(path):
                if path not in refs:
                    refs[path] = Surface(path, os.path.basename(path), dsm.crs)
                ref = refs[path]
        cell = self.volume_cell_m / dsm.unit_m if self.volume_cell_m else None
        return ref, cell

    def others_of(self, p: Stockpile) -> list:
        """Every other pile's outline (where piles touch, the base is read from the ground around them)."""
        return [q.polygon for q in self.stockpiles if q.id != p.id and q.polygon]

    def touching(self, p: Stockpile) -> list:
        """The piles touching this one (their volumes depend on each other's outlines)."""
        from .volumes import TOUCH_M, clean_polygon, touches
        try:
            me = clean_polygon(p.polygon)
        except Exception:  # noqa: BLE001
            return []
        u = self.dsm().unit_m if self.dsm() is not None else 1.0
        return [q for q in self.stockpiles if q.id != p.id and q.polygon and touches(me, [q.polygon], TOUCH_M / u)]

    def merge_piles(self, keep_id: int, other_id: int) -> Stockpile:
        """Two touching piles become one (it keeps the first one's number, name and material)."""
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        from .volumes import clean_polygon
        a, b = self.pile(keep_id), self.pile(other_id)
        if a is None or b is None or a is b:
            raise ValueError("Pick two different piles to join.")
        u = self.dsm().unit_m if self.dsm() is not None else 1.0
        gap = 1.0 / u                                   # bridges a gap of up to about a metre between them
        g = unary_union([clean_polygon(a.polygon).buffer(gap / 2), clean_polygon(b.polygon).buffer(gap / 2)])
        g = g.buffer(-gap / 2)
        if g.geom_type != "Polygon":
            raise ValueError(f"Piles {a.id} and {b.id} don't touch: draw one outline around both instead.")
        g = Polygon(g.exterior).simplify(0.05 / u, preserve_topology=True)
        a.polygon = [(float(x), float(y)) for x, y in list(g.exterior.coords)[:-1]]
        a.prev_ids = sorted(set((a.prev_ids or []) + (b.prev_ids or []))) if (a.prev_ids or b.prev_ids) else a.prev_ids
        a.stale = True
        self.stockpiles.remove(b)
        return a

    def split_pile(self, pid: int, line) -> tuple[Stockpile, Stockpile]:
        """One pile becomes two, divided along ``line`` (two or more points drawn across it)."""
        import copy
        from shapely.geometry import LineString
        from shapely.ops import split
        from .volumes import clean_polygon
        p = self.pile(pid)
        if p is None:
            raise ValueError("That pile is no longer there.")
        pts = [(float(x), float(y)) for x, y in line]
        if len(pts) < 2:
            raise ValueError("Draw a line across the pile to split it.")
        poly = clean_polygon(p.polygon)
        # carry the line on past the outline at both ends so it cuts right across
        far = 2 * max(poly.bounds[2] - poly.bounds[0], poly.bounds[3] - poly.bounds[1])
        def ext(a, b):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = (dx * dx + dy * dy) ** 0.5 or 1.0
            return (b[0] + dx / L * far, b[1] + dy / L * far)
        pts = [ext(pts[1], pts[0])] + pts + [ext(pts[-2], pts[-1])]
        parts = sorted(split(poly, LineString(pts)).geoms, key=lambda g: -g.area)
        if len(parts) < 2 or parts[1].area < 0.02 * poly.area:
            raise ValueError("The line has to go right across the pile to split it in two.")
        a, b = parts[0], parts[1]
        p.polygon = [(float(x), float(y)) for x, y in list(a.exterior.coords)[:-1]]
        p.stale = True
        q = copy.copy(p)
        q.id = self.next_pile_id()
        q.name = str(q.id) if p.own_name == "" else f"{p.own_name} (2)"
        q.polygon = [(float(x), float(y)) for x, y in list(b.exterior.coords)[:-1]]
        q.result, q.stale, q.color = None, True, ""
        self.stockpiles.insert(self.stockpiles.index(p) + 1, q)
        return p, q

    def _ortho_or_none(self):
        try:
            return self.ortho() if self.ortho_path and os.path.exists(self.ortho_path) else None
        except Exception:  # noqa: BLE001
            return None

    def compute_pile(self, p: Stockpile):
        """Compute one pile on the calling thread (uses the cached surfaces)."""
        from .volumes import compute_volume
        dsm = self.dsm()
        if dsm is None:
            raise RuntimeError("No surface (DSM) loaded in this project")
        refs = {}
        ref, cell = self._volume_args(p, dsm, refs)
        if ref is None and p.base_method == "surface":
            ref = self.dtm()
        res = compute_volume(dsm, p.polygon, p.base_method, p.base_elevation, ref, cell, self.vertical_accuracy_m,
                             others=self.others_of(p), hidden=p.hidden_toe, bunker=p.bunker or None,
                             ortho=self._ortho_or_none() if p.hidden_toe else None)
        p.result = res
        p.stale = False
        self._cache.pop(f"hm:{p.id}", None)
        return res

    def compute_piles(self, piles, progress=None):
        """Thread-safe batch computation: opens its own file handles and
        returns [(pile_id, VolumeResult | None, error | None)] without
        touching the piles (apply the results on the GUI thread)."""
        from .surface import Surface
        from .volumes import compute_volume
        if not self.dsm_path or not os.path.exists(self.dsm_path):
            raise RuntimeError("No surface (DSM) loaded in this project")
        dsm = Surface(self.dsm_path, "DSM")
        refs: dict = {}
        out = []
        ortho = None
        if any(p.hidden_toe for p in piles) and self.ortho_path and os.path.exists(self.ortho_path):
            try:
                from .surface import Ortho
                ortho = Ortho(self.ortho_path)
            except Exception:  # noqa: BLE001  (no photo: the cover is found from the heights alone)
                ortho = None
        try:
            for i, p in enumerate(piles):
                try:
                    ref, cell = self._volume_args(p, dsm, refs)
                    res = compute_volume(dsm, p.polygon, p.base_method, p.base_elevation, ref, cell,
                                         self.vertical_accuracy_m, others=self.others_of(p),
                                         hidden=p.hidden_toe, bunker=p.bunker or None, ortho=ortho if p.hidden_toe else None)
                    out.append((p.id, res, None))
                except Exception as exc:  # noqa: BLE001
                    out.append((p.id, None, str(exc)))
                if progress:
                    progress(int(100 * (i + 1) / max(len(piles), 1)), f"Pile {p.id}: {p.name}")
        finally:
            dsm.close()
            if ortho is not None:
                ortho.close()
            for r in refs.values():
                r.close()
        return out

    def apply_results(self, results):
        for pid, res, err in results:
            p = self.pile(pid)
            if p is None:
                continue
            p.result = res
            p.stale = res is None
            self._cache.pop(f"hm:{pid}", None)

    def pile_heightmap(self, p: Stockpile, display_cell_m: float = 0.15, dsm=None, refs=None):
        """Height-above-base raster for maps: (float32 metres, bounds).
        Computed at a display resolution and cached (small)."""
        from .volumes import compute_volume
        key = f"hm:{p.id}"
        sig = (tuple(map(tuple, p.polygon)), tuple(tuple(map(tuple, h)) for h in p.hidden_toe), tuple(map(tuple, p.bunker)), p.base_method, p.base_elevation, p.reference_path, self.dsm_path,
               hash(tuple(tuple(map(tuple, o)) for o in self.others_of(p))))
        hit = self._cache.get(key)
        if hit and hit[0] == sig:
            return hit[1], hit[2]
        own = dsm is None
        dsm = dsm or self.dsm()
        refs = {} if refs is None else refs
        ref, _cell = self._volume_args(p, dsm, refs)
        if ref is None and p.base_method == "surface":
            ref = self.dtm()
        cell = max(dsm.res, display_cell_m / dsm.unit_m)
        _res, vg = compute_volume(dsm, p.polygon, p.base_method, p.base_elevation, ref, cell,
                                  self.vertical_accuracy_m, keep_grids=True, others=self.others_of(p),
                                  hidden=p.hidden_toe, bunker=p.bunker or None, ortho=self._ortho_or_none() if p.hidden_toe else None)
        dh = (vg.dh * dsm.unit_m).astype("float32")
        b = vg.grid.bounds
        if own:
            self._cache[key] = (sig, dh, b)
        return dh, b

    def tonnage_kg(self, p: Stockpile) -> float:
        if not p.result:
            return 0.0
        return p.result.cut_m3 * self.material(p.material).density_kgm3

    # ----------------------------------------------------------- persistence
    def _rel(self, path: str) -> str:
        if not path:
            return ""
        if not self.path:
            return path
        try:
            r = os.path.relpath(path, self.folder)
            return r if not r.startswith("..\\..") and not r.startswith("../..") else os.path.abspath(path)
        except ValueError:  # different drive on Windows
            return os.path.abspath(path)

    def _abs(self, path: str) -> str:
        if not path:
            return ""
        if os.path.isabs(path):
            return path
        return os.path.normpath(os.path.join(self.folder, path))

    def to_dict(self) -> dict:
        rel = self._rel
        rep = asdict(self.report)
        rep["logo_path"] = rel(rep["logo_path"])
        cf = asdict(self.cutfill)
        cf["reference_path"] = rel(cf["reference_path"])
        return {
            "app": APP_NAME, "format": 1, "app_version": __version__,
            "name": self.name, "created": self.created,
            "modified": datetime.now().isoformat(timespec="seconds"),
            "units": self.units, "images_dir": rel(self.images_dir),
            "images": [m.to_dict() for m in self.images],
            "dsm_path": rel(self.dsm_path), "dtm_path": rel(self.dtm_path),
            "ortho_path": rel(self.ortho_path), "cloud_path": rel(self.cloud_path),
            "odm_dir": rel(self.odm_dir),
            "vertical_accuracy_m": self.vertical_accuracy_m, "volume_cell_m": self.volume_cell_m,
            "materials": [m.to_dict() for m in self.materials],
            "material_slots": self.material_slots,
            "stockpiles": [p.to_dict(rel) for p in self.stockpiles],
            "report": rep, "cutfill": cf, "processing": self.processing,
            "checkpoints_path": rel(self.checkpoints_path), "checkpoints_format": self.checkpoints_format,
            "previous_survey": rel(self.previous_survey),
            "map_rotation": self.map_rotation,
            "ignored": self.ignored,
            "history": self.history,
        }

    def save(self, path: str | None = None):
        if path:
            self.path = os.path.abspath(path)
        if not self.path:
            raise ValueError("No project path")
        d = self.to_dict()
        for m in d["images"]:
            m["path"] = self._rel(m["path"])
        from .fileio import write_json
        write_json(self.path, d, indent=1)

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        p = cls(path=os.path.abspath(path))
        a = p._abs
        p.name = d.get("name", p.name)
        p.created = d.get("created", p.created)
        p.units = d.get("units", "us")
        p.images_dir = a(d.get("images_dir", ""))
        p.images = [ImageMeta.from_dict({**m, "path": a(m.get("path", ""))}) for m in d.get("images", [])]
        for k in ("dsm_path", "dtm_path", "ortho_path", "cloud_path", "odm_dir", "checkpoints_path",
                  "previous_survey"):
            setattr(p, k, a(d.get(k, "")))
        p.checkpoints_format = d.get("checkpoints_format", "PNEZD")
        p.vertical_accuracy_m = d.get("vertical_accuracy_m", 0.03)
        p.volume_cell_m = d.get("volume_cell_m", 0.0)
        if d.get("materials"):
            p.materials = [Material(m["name"], m["density_kgm3"], m.get("price_per_ton", 0.0),
                                    valid_color(m.get("color", ""))) for m in d["materials"]]
        p.material_slots = d.get("material_slots", {})
        p.stockpiles = [Stockpile.from_dict(s, a) for s in d.get("stockpiles", [])]
        rep = d.get("report", {})
        p.report = ReportInfo(**{k: v for k, v in rep.items() if k in ReportInfo.__dataclass_fields__})
        p.report.logo_path = a(p.report.logo_path)
        cf = d.get("cutfill", {})
        p.cutfill = CutFillSettings(**{k: v for k, v in cf.items() if k in CutFillSettings.__dataclass_fields__})
        p.cutfill.reference_path = a(p.cutfill.reference_path)
        p.processing = d.get("processing", {})
        p.ignored = [[(float(x), float(y)) for x, y in q] for q in d.get("ignored", []) if len(q) >= 3]
        p.history = [e for e in d.get("history", []) if isinstance(e, dict)]
        try:
            p.map_rotation = float(d.get("map_rotation", 0.0)) % 360.0
        except (TypeError, ValueError):
            p.map_rotation = 0.0
        return p


def is_ignored(ignored, polygon, share: float = 0.5) -> bool:
    """Whether an outline is mostly over a spot marked "not a pile"."""
    if not ignored:
        return False
    from shapely.geometry import Polygon
    q = Polygon(polygon).buffer(0)
    if q.is_empty:
        return False
    for g in ignored:
        e = Polygon(g).buffer(0)
        if not e.is_empty and q.intersection(e).area > share * min(q.area, e.area):
            return True
    return False
