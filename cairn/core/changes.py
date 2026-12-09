"""Month-to-month stockpile tracking.

Piles in a yard mostly stay where they are from one survey to the next. They
grow, shrink, get pushed over, split by a loader, merged, used up, or a new
one appears. This module

* finds this survey's piles from the previous survey's (``carry_forward``):
  the new surface is searched for mounds (auto-detect), each mound is
  matched to last survey's pile(s) by where it sits, and the pile keeps its
  number, name, material, colour and base settings;
* compares two surveys pile by pile (``compare``) and writes a plain note for
  each one: grew, shrank, no significant change, moved, new, gone, merged or
  split, with the volume and tonnage change.

Matching uses the footprints only. A link between an old and a new pile needs
at least half of one of them to lie inside the other; a pile that was pushed
clear of its old footprint is paired by distance and size instead.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import Polygon

STRONG = 0.5            # share of a footprint inside the other that links two piles
WEAK = 0.2              # ... or mutual best overlap above this
MOVE_IOU = 0.35         # a continuing pile whose footprints overlap less than this ...
MOVE_MIN_M = 5.0        # ... and whose centre moved more than this (and half its radius) has moved
SAME_PCT = 0.03         # volume changes within 3 % (or the uncertainty) are "no significant change"
GONE_FRACTION = 0.15    # an undetected old pile is gone if less than this share of its volume is left
GONE_HEIGHT_M = 0.5

STATUS = {   # key: (symbol, label) - the symbol keeps meaning readable without colour
    "grew": ("▲", "Grew"), "shrank": ("▼", "Shrank"), "same": ("●", "No significant change"),
    "moved": ("↔", "Moved"), "new": ("✚", "New"), "gone": ("✕", "Gone"),
    "merged": ("⇉", "Merged"), "split": ("⇇", "Split"), "outside": ("–", "Not in this flight"),
}


def _poly(coords) -> Polygon:
    p = Polygon(coords)
    if not p.is_valid:
        p = p.buffer(0)
    if p.geom_type == "MultiPolygon":
        p = max(p.geoms, key=lambda g: g.area)
    return p


def _r_eq(p: Polygon) -> float:
    return math.sqrt(max(p.area, 0.0) / math.pi)


def coverage(dsm, coords, n: int = 400) -> float:
    """Share of an outline the surface has data for (0 = outside the flight)."""
    from shapely import contains_xy
    p = _poly(coords)
    if p.is_empty:
        return 0.0
    x0, y0, x1, y1 = p.bounds
    k = max(4, int(math.sqrt(n * (x1 - x0) * (y1 - y0) / max(p.area, 1e-9))))
    xs, ys = np.meshgrid(np.linspace(x0, x1, k), np.linspace(y0, y1, k))
    inside = contains_xy(p, xs.ravel(), ys.ravel())
    if not inside.any():
        return 0.0
    b = dsm.bounds
    px, py = xs.ravel()[inside], ys.ravel()[inside]
    ok = (px >= b[0]) & (px <= b[2]) & (py >= b[1]) & (py <= b[3])
    if not ok.any():
        return 0.0
    z = np.full(px.shape, np.nan)
    z[ok] = dsm.sample(px[ok], py[ok])
    return float(np.mean(np.isfinite(z)))


# -------------------------------------------------------------------- matching
@dataclass
class Pairing:
    """How the current footprints relate to the previous ones.

    preds[j]: indexes of the previous piles that current pile j continues
    ([] = new). kind[j]: same | merged | split | moved | new. gone: previous
    piles nothing continues."""
    preds: list
    kind: list
    gone: list


def match(prev_polys, cur_polys, unit_m: float = 1.0) -> Pairing:
    P = [_poly(c) for c in prev_polys]
    C = [_poly(c) for c in cur_polys]
    n, m = len(P), len(C)
    inter = np.zeros((n, m))
    for i, a in enumerate(P):
        for j, b in enumerate(C):
            if a.intersects(b):
                inter[i, j] = a.intersection(b).area
    ap = np.array([max(p.area, 1e-9) for p in P]).reshape(-1, 1) if n else np.zeros((0, 1))
    ac = np.array([max(c.area, 1e-9) for c in C]).reshape(1, -1) if m else np.zeros((1, 0))
    fp, fc = inter / ap, inter / ac
    link = (fp >= STRONG) | (fc >= STRONG)
    for i in range(n):                       # weaker overlap, but each is the other's best match
        if link[i].any() or not inter[i].any():
            continue
        j = int(np.argmax(inter[i]))
        if (int(np.argmax(inter[:, j])) == i and not link[:, j].any()
                and max(fp[i, j], fc[i, j]) >= WEAK):
            link[i, j] = True
    lw = np.where(link, inter, -1.0)
    best_cur = [int(np.argmax(lw[i])) if link[i].any() else None for i in range(n)]
    best_prev = [int(np.argmax(lw[:, j])) if link[:, j].any() else None for j in range(m)]
    preds = []
    for j in range(m):
        s = {i for i in range(n) if best_cur[i] == j}
        if best_prev[j] is not None:
            s.add(best_prev[j])
        preds.append(sorted(s, key=lambda i: -inter[i, j]))
    pieces = {}
    for j in range(m):
        if len(preds[j]) == 1:
            pieces.setdefault(preds[j][0], []).append(j)
    kind = []
    for j in range(m):
        if not preds[j]:
            kind.append("new")
        elif len(preds[j]) > 1:
            kind.append("merged")
        elif len(pieces.get(preds[j][0], [])) > 1:
            kind.append("split")
        else:
            kind.append("same")
    used = {i for ps in preds for i in ps}
    gone = [i for i in range(n) if i not in used]
    # pushed clear of the old footprint: pair leftovers by distance and size
    new_js = [j for j in range(m) if not preds[j]]
    pairs = []
    for i in gone:
        for j in new_js:
            d = P[i].centroid.distance(C[j].centroid)
            ratio = C[j].area / P[i].area if P[i].area else 0
            if d <= max(8.0 / unit_m, 2.0 * _r_eq(P[i])) and 1 / 3 <= ratio <= 3:
                pairs.append((d, i, j))
    taken_i, taken_j = set(), set()
    for d, i, j in sorted(pairs):
        if i in taken_i or j in taken_j:
            continue
        taken_i.add(i)
        taken_j.add(j)
        preds[j], kind[j] = [i], "moved"
    gone = [i for i in gone if i not in taken_i]
    return Pairing(preds, kind, gone)


# -------------------------------------------------------------- carry forward
@dataclass
class CarryResult:
    piles: list                   # new Stockpile objects for this survey
    lines: list                   # plain-language summary, one line per finding
    counts: dict = field(default_factory=dict)


def _clone(q, polygon, pid, name=None, prev_ids=None, note=""):
    from .project import Stockpile
    return Stockpile(id=pid, name=name or q.name, polygon=[tuple(map(float, c)) for c in polygon],
                     material=q.material, base_method=q.base_method, base_elevation=q.base_elevation,
                     reference_path="", notes=note if note else q.notes, color=q.color,
                     prev_ids=list(prev_ids or []))


def _fits(det: Polygon, toe: Polygon, unit_m: float) -> bool:
    """This survey's mound still sits inside last survey's toe (so the old toe is
    still on clean floor and can be reused as it is)."""
    if det.area <= 0:
        return False
    outside = det.difference(toe.buffer(1.0 / unit_m)).area
    return outside / det.area < 0.03 and det.area >= 0.25 * toe.area


def reproject_polygons(polys, src_crs, dst_crs):
    """Move outlines between coordinate systems (no-op when they are the same)."""
    if src_crs is None or dst_crs is None or src_crs == dst_crs:
        return polys
    from pyproj import CRS, Transformer
    tf = Transformer.from_crs(CRS.from_wkt(src_crs.to_wkt()), CRS.from_wkt(dst_crs.to_wkt()), always_xy=True)
    out = []
    for poly in polys:
        xs, ys = tf.transform([p[0] for p in poly], [p[1] for p in poly])
        out.append(list(zip(map(float, xs), map(float, ys))))
    return out


def carry_forward(prev, dsm, candidates, toe_mode: str = "auto", unit_m: float | None = None,
                  prev_polys=None) -> CarryResult:
    """Build this survey's piles from the previous survey's.

    prev: the previous Project (piles with results). dsm: this survey's Surface.
    candidates: detect.detect_candidates() on this survey (thin berms dropped).
    toe_mode: "auto" (keep last survey's toe where the pile still fits inside
    it, otherwise the newly detected outline), "detected" or "previous".
    prev_polys: the previous outlines already in this survey's coordinates."""
    from .volumes import compute_volume
    unit_m = unit_m or dsm.unit_m
    olds = sorted(prev.stockpiles, key=lambda q: q.id)
    old_polys = prev_polys if prev_polys is not None else [q.polygon for q in olds]
    cands = [c for c in candidates if c.kind != "thin"]
    pr = match(old_polys, [c.polygon for c in cands], unit_m)
    P = [_poly(c) for c in old_polys]
    C = [_poly(c.polygon) for c in cands]
    out, lines = [], []
    counts = {"kept": 0, "redrawn": 0, "new": 0, "gone": 0, "merged": 0, "split": 0, "moved": 0,
              "missed": 0, "outside": 0}
    vol = {q.id: (q.result.cut_m3 if q.result else 0.0) for q in olds}
    next_id = max([q.id for q in olds], default=0) + 1
    # a split pile: the biggest piece keeps the number and name, the others get "(2)", "(3)"...
    split_name: dict = {}
    for i in set(pr.preds[k][0] for k in range(len(cands)) if pr.kind[k] == "split"):
        pieces = sorted((k for k in range(len(cands)) if pr.kind[k] == "split" and pr.preds[k] == [i]),
                        key=lambda k: -C[k].area)
        for rank, k in enumerate(pieces):
            split_name[k] = (rank, len(pieces))

    def others_hit(j, toe):
        inner = toe.buffer(-0.5 / unit_m)
        return any(k != j and inner.intersects(C[k]) and inner.intersection(C[k]).area > 0.1 * C[k].area
                   for k in range(len(C)))

    for j, c in enumerate(cands):
        kind, ps = pr.kind[j], pr.preds[j]
        if kind == "new":
            if c.kind != "pile":
                continue                      # a building / tree / vehicle that wasn't a pile last time
            pile = _new_pile(next_id, c.polygon)
            next_id += 1
            out.append(pile)
            counts["new"] += 1
            lines.append(f"New pile found (nothing here last survey): {pile.name}.")
            continue
        main = max(ps, key=lambda i: (vol.get(olds[i].id, 0.0), P[i].area))
        q = olds[main]
        if kind == "merged":
            names = " + ".join(olds[i].name for i in sorted(ps, key=lambda i: olds[i].id))
            pile = _clone(q, c.polygon, q.id, name=names[:80], prev_ids=[olds[i].id for i in ps])
            counts["merged"] += 1
            mats = {olds[i].material for i in ps}
            lines.append(f"{names} are now one pile" + (" (they were different materials: check it)."
                                                        if len(mats) > 1 else "."))
        elif kind == "split":
            rank, n = split_name[j]
            if rank == 0:
                pile = _clone(q, c.polygon, q.id, prev_ids=[q.id])
                lines.append(f"'{q.name}' is now {n} separate piles (split); the largest keeps the name.")
            else:
                pile = _clone(q, c.polygon, next_id, name=f"{q.name} ({rank + 1})", prev_ids=[q.id])
                next_id += 1
            counts["split"] += 1
        else:
            # Walled bins and other "structure" detections: the outline found includes the walls,
            # so last survey's (hand-drawn) toe is the one to keep.
            use_prev = toe_mode == "previous" or c.kind != "pile" or (
                toe_mode == "auto" and kind == "same" and _fits(C[j], P[main], unit_m)
                and not others_hit(j, P[main]))
            pile = _clone(q, old_polys[main] if use_prev else c.polygon, q.id, prev_ids=[q.id])
            if kind == "moved":
                counts["moved"] += 1
                lines.append(f"'{q.name}' was found away from where it was last survey (moved).")
            elif use_prev:
                counts["kept"] += 1
            else:
                counts["redrawn"] += 1
        out.append(pile)

    # last survey's piles nothing was detected for: used up, or just not detected?
    for i in pr.gone:
        q = olds[i]
        if coverage(dsm, old_polys[i]) < 0.5:
            counts["outside"] = counts.get("outside", 0) + 1
            lines.append(f"'{q.name}' is outside this flight, so it wasn't checked.")
            continue
        try:
            res = compute_volume(dsm, old_polys[i], "tin", cell=max(dsm.res, 0.25 / unit_m))
            left, hmax = res.cut_m3, res.max_height_m
        except Exception:  # noqa: BLE001 - outside this flight
            left, hmax = 0.0, 0.0
        before = vol.get(q.id, 0.0)
        if hmax >= GONE_HEIGHT_M and left >= max(GONE_FRACTION * before, 1.0):
            pile = _clone(q, old_polys[i], q.id, prev_ids=[q.id])
            out.append(pile)
            counts["missed"] += 1
            lines.append(f"'{q.name}' wasn't picked out automatically, so last survey's toe was used: "
                         "check its outline.")
        else:
            counts["gone"] += 1
            lines.append(f"'{q.name}' is gone (no material left where it was).")
    out.sort(key=lambda p: p.id)
    if counts["kept"] or counts["redrawn"]:
        lines.insert(0, f"{counts['kept'] + counts['redrawn']} piles found where they were last survey: "
                        f"{counts['kept']} still fit inside last survey's toe (toe reused), "
                        f"{counts['redrawn']} grew or changed shape (new outline).")
    return CarryResult(out, lines, counts)


def _new_pile(pid, polygon):
    from .project import Stockpile
    return Stockpile(id=pid, name=f"New pile {pid}", polygon=[tuple(map(float, c)) for c in polygon],
                     material="Unassigned", prev_ids=[])


# ------------------------------------------------------------------ comparing
@dataclass
class PileChange:
    status: str                    # see STATUS
    name: str
    material: str
    cur_id: int | None = None
    prev_ids: list = field(default_factory=list)
    prev_names: list = field(default_factory=list)
    prev_m3: float | None = None
    cur_m3: float | None = None
    prev_kg: float | None = None
    cur_kg: float | None = None
    prev_area_m2: float | None = None
    cur_area_m2: float | None = None
    shift_m: float | None = None
    bearing: str = ""
    color: str = ""
    note: str = ""

    @property
    def d_m3(self):
        return None if self.cur_m3 is None or self.prev_m3 is None else self.cur_m3 - self.prev_m3

    @property
    def d_kg(self):
        return None if self.cur_kg is None or self.prev_kg is None else self.cur_kg - self.prev_kg

    @property
    def pct(self):
        d = self.d_m3
        return None if d is None or not self.prev_m3 else d / self.prev_m3

    @property
    def symbol(self):
        return STATUS[self.status][0]

    @property
    def label(self):
        return STATUS[self.status][1]


@dataclass
class ChangeSet:
    prev_date: str
    cur_date: str
    prev_path: str
    rows: list
    materials: list               # [{material, prev_m3, cur_m3, prev_kg, cur_kg}]
    prev_total_m3: float = 0.0
    cur_total_m3: float = 0.0
    prev_total_kg: float = 0.0
    cur_total_kg: float = 0.0

    def count(self, status) -> int:
        return sum(1 for r in self.rows if r.status == status)

    def summary(self, units) -> str:
        u = units
        d = self.cur_total_m3 - self.prev_total_m3
        parts = [f"Total {_signed(u.volume_from_m3(d))} {u.volume}"
                 + (f" ({_pct(d / self.prev_total_m3)})" if self.prev_total_m3 else "")]
        for k in ("new", "gone", "moved", "merged", "split"):
            n = self.count(k)
            if n:
                parts.append(f"{n} {STATUS[k][1].lower()}")
        if self.count("outside"):
            parts.append(f"{self.count('outside')} outside this flight")
        return f"Since {self.prev_date}: " + ", ".join(parts)


def _signed(v, nd=0):
    return f"{v:+,.{nd}f}".replace("-", "−")


def fmt_pct(f) -> str:
    """A fraction as a signed percentage: +12%, −3%, −0.4% (small changes keep a decimal), 0%."""
    p = f * 100
    if p == 0:
        return "0%"
    txt = f"{p:+.1f}%" if abs(p) < 0.95 else f"{p:+.0f}%"
    return txt.replace("-", "−")


_pct = fmt_pct


def _bearing(dx, dy) -> str:
    names = ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"]
    a = math.degrees(math.atan2(dy, dx)) % 360
    return names[int((a + 22.5) // 45) % 8]


def compare(prev, cur, unit_m: float = 1.0, prev_polys=None) -> ChangeSet:
    """Pile-by-pile changes from ``prev`` (earlier Project) to ``cur``.

    Uses each current pile's prev_ids where set; piles without a link are
    matched by footprint. Volumes come from the piles' stored results.
    prev_polys: previous outlines in this survey's coordinates (if the CRS differs)."""
    u = cur.unit_system
    olds = sorted(prev.stockpiles, key=lambda q: q.id)
    old_polys = prev_polys if prev_polys is not None else [q.polygon for q in olds]
    by_id = {q.id: k for k, q in enumerate(olds)}
    news = sorted(cur.stockpiles, key=lambda q: q.id)
    preds: dict = {}
    loose = []
    for k, q in enumerate(news):
        if q.prev_ids is not None and all(i in by_id for i in q.prev_ids):
            preds[k] = [by_id[i] for i in q.prev_ids]
        else:
            loose.append(k)
    linked_old = {i for v in preds.values() for i in v}
    free_old = [i for i in range(len(olds)) if i not in linked_old]
    if loose:
        pr = match([old_polys[i] for i in free_old], [news[k].polygon for k in loose], unit_m)
        for jj, k in enumerate(loose):
            preds[k] = [free_old[i] for i in pr.preds[jj]]
    used = {}
    for k, ps in preds.items():
        for i in ps:
            used.setdefault(i, []).append(k)

    def m3(q):
        return q.result.cut_m3 if q.result else None

    def sig(q):
        return q.result.uncertainty_m3 if q.result else 0.0

    rows = []
    for k, q in enumerate(news):
        ps = preds.get(k, [])
        cp = _poly(q.polygon)
        row = PileChange(status="new", name=q.name, material=q.material, cur_id=q.id,
                         cur_m3=m3(q), cur_kg=cur.tonnage_kg(q) if q.result else None,
                         cur_area_m2=cp.area * unit_m * unit_m, color=cur.pile_color(q))
        if not ps:
            row.note = f"New since {prev.survey_date()}"
            rows.append(row)
            continue
        olds_k = [olds[i] for i in ps]
        row.prev_ids = [o.id for o in olds_k]
        row.prev_names = [o.name for o in olds_k]
        pm = [m3(o) for o in olds_k]
        row.prev_m3 = sum(v for v in pm if v is not None) if any(v is not None for v in pm) else None
        row.prev_kg = sum(prev.tonnage_kg(o) for o in olds_k) if row.prev_m3 is not None else None
        op = [_poly(old_polys[i]) for i in ps]
        row.prev_area_m2 = sum(o.area for o in op) * unit_m * unit_m
        if len(ps) > 1:
            row.status = "merged"
            row.note = "Merged from " + " + ".join(row.prev_names)
        elif len(used.get(ps[0], [])) > 1:
            row.status = "split"
            n = len(used[ps[0]])
            row.note = f"Split from {row.prev_names[0]} (one of {n} piles)"
            share = cp.area / sum(_poly(news[x].polygon).area for x in used[ps[0]])
            if row.prev_m3 is not None:
                row.prev_m3 *= share          # compare each piece with its share of the old pile
                row.prev_kg = row.prev_kg * share if row.prev_kg is not None else None
            row.prev_area_m2 *= share
        else:
            o = op[0]
            c0, c1 = o.centroid, cp.centroid
            shift = c0.distance(c1)
            iou = o.intersection(cp).area / max(o.union(cp).area, 1e-9)
            row.shift_m = shift * unit_m
            if shift * unit_m > max(MOVE_MIN_M, 0.5 * _r_eq(o) * unit_m) and iou < MOVE_IOU:
                row.status = "moved"
                row.bearing = _bearing(c1.x - c0.x, c1.y - c0.y)
                row.note = f"Moved {u.fmt_length(row.shift_m, 0)} {row.bearing}"
            elif row.d_m3 is not None:
                d = row.d_m3
                tol = max(SAME_PCT * (row.prev_m3 or 0.0), 2.0 * math.hypot(sig(olds_k[0]), sig(q)), 1.0)
                row.status = "same" if abs(d) <= tol else ("grew" if d > 0 else "shrank")
            else:
                row.status = "same"
            if row.prev_names[0] != q.name:
                row.note = (row.note + "; " if row.note else "") + f"was '{row.prev_names[0]}'"
        d = row.d_m3
        if d is not None and row.status in ("grew", "shrank", "same"):
            txt = f"{'Grew' if d > 0 else 'Shrank'} {u.fmt_volume(abs(d))}" if row.status != "same" else \
                "No significant change"
            if row.pct is not None and row.status != "same":
                txt += f" ({_pct(row.pct)})"
            row.note = txt + ("; " + row.note if row.note else "")
        elif d is not None:
            row.note += f"; {_signed(u.volume_from_m3(d))} {u.volume}"
        rows.append(row)
    cdsm = cur.dsm()
    for i, o in enumerate(olds):
        if i in used:
            continue
        if cdsm is not None and coverage(cdsm, old_polys[i]) < 0.5:
            rows.append(PileChange(status="outside", name=o.name, material=o.material, prev_ids=[o.id],
                                   prev_names=[o.name], prev_m3=m3(o), color=prev.pile_color(o),
                                   note="Not in this survey's flight area (not compared)"))
            continue
        row = PileChange(status="gone", name=o.name, material=o.material, prev_ids=[o.id], prev_names=[o.name],
                         prev_m3=m3(o), prev_kg=prev.tonnage_kg(o) if o.result else None, cur_m3=0.0, cur_kg=0.0,
                         prev_area_m2=_poly(old_polys[i]).area * unit_m * unit_m, color=prev.pile_color(o))
        row.note = f"Gone since {prev.survey_date()}" + (f" (had {u.fmt_volume(row.prev_m3)})" if row.prev_m3 else "")
        rows.append(row)

    mats: dict = {}
    for q in olds:
        a = mats.setdefault(q.material, {"material": q.material, "prev_m3": 0.0, "cur_m3": 0.0,
                                          "prev_kg": 0.0, "cur_kg": 0.0})
        a["prev_m3"] += m3(q) or 0.0
        a["prev_kg"] += prev.tonnage_kg(q)
    for q in news:
        a = mats.setdefault(q.material, {"material": q.material, "prev_m3": 0.0, "cur_m3": 0.0,
                                          "prev_kg": 0.0, "cur_kg": 0.0})
        a["cur_m3"] += m3(q) or 0.0
        a["cur_kg"] += cur.tonnage_kg(q)
    cs = ChangeSet(prev.survey_date(), cur.survey_date(), prev.path, rows,
                   sorted(mats.values(), key=lambda a: -max(a["prev_m3"], a["cur_m3"])))
    out_ids = {i for r in rows if r.status == "outside" for i in r.prev_ids}
    for a in mats.values():
        for q in olds:
            if q.id in out_ids and q.material == a["material"]:
                a["prev_m3"] -= m3(q) or 0.0
                a["prev_kg"] -= prev.tonnage_kg(q)
    cs.prev_total_m3 = sum(m3(q) or 0.0 for q in olds if q.id not in out_ids)
    cs.cur_total_m3 = sum(m3(q) or 0.0 for q in news)
    cs.prev_total_kg = sum(prev.tonnage_kg(q) for q in olds if q.id not in out_ids)
    cs.cur_total_kg = sum(cur.tonnage_kg(q) for q in news)
    return cs


# ----------------------------------------------------- convenience for callers
def load_previous(project):
    """The project's previous survey as a Project, or None."""
    from .project import Project
    path = project.previous_survey
    if not path or not os.path.exists(path):
        return None
    try:
        return Project.load(path)
    except Exception:  # noqa: BLE001
        return None


def previous_outlines(prev, cur):
    """Previous survey's outlines in the current survey's coordinate system."""
    pd, cd = prev.dsm(), cur.dsm()
    polys = [q.polygon for q in sorted(prev.stockpiles, key=lambda q: q.id)]
    if pd is not None and cd is not None:
        return reproject_polygons(polys, pd.crs, cd.crs)
    return polys


def changes_for(project, prev=None) -> ChangeSet | None:
    """Changes since the project's previous survey (None when there is none)."""
    own = prev is None
    prev = prev or load_previous(project)
    if prev is None:
        return None
    try:
        dsm = project.dsm()
        unit_m = dsm.unit_m if dsm is not None else 1.0
        return compare(prev, project, unit_m, previous_outlines(prev, project))
    finally:
        if own:
            prev.close()


def carry_notes(n_piles: int, counts: dict, with_pile_lines: bool = False) -> list[str]:
    """Short notes on what month-to-month tracking found (for logs and messages).

    with_pile_lines: the caller also shows CarryResult.lines (one line per pile),
    which already name the piles that were missed or are outside the flight."""
    c = counts
    out = [f"{n_piles} piles found from the previous survey's: {c['kept']} toes reused, {c['redrawn']} redrawn "
           "(grew or changed shape)" + "".join(f", {c[k]} {k}" for k in ("new", "gone", "moved", "merged", "split")
                                              if c.get(k)) + ". Check the outlines."]
    if with_pile_lines:
        return out
    if c.get("missed"):
        out.append(f"{c['missed']} pile(s) weren't picked out automatically and kept last survey's toe: check them.")
    if c.get("outside"):
        out.append(f"{c['outside']} pile(s) from the previous survey are outside this flight.")
    return out


def find_piles(project, prev, toe_mode: str = "auto", progress=None):
    """This survey's piles, found from ``prev``'s (see carry_forward), with volumes.

    Opens its own file handles (safe in a worker thread) and does not change
    ``project``: apply with ``project.stockpiles = res.piles`` and
    ``project.apply_results(vols)``. Returns (CarryResult, volume results)."""
    from .detect import detect_candidates
    from .surface import Surface
    prog = progress or (lambda *a: None)
    if not project.dsm_path or not os.path.exists(project.dsm_path):
        raise RuntimeError("This survey has no surface (DSM) yet. Process the flight or import its point cloud "
                           "first.")
    if not prev.stockpiles:
        raise RuntimeError("The previous survey has no stockpiles to follow.")
    dsm = Surface(project.dsm_path, "DSM")
    pd = Surface(prev.dsm_path, "Previous") if prev.dsm_path and os.path.exists(prev.dsm_path) else None
    try:
        polys = [q.polygon for q in sorted(prev.stockpiles, key=lambda q: q.id)]
        if pd is not None and pd.crs is not None and dsm.crs is not None and pd.crs != dsm.crs:
            polys = reproject_polygons(polys, pd.crs, dsm.crs)
        msg = "Looking for the piles on the new surface"
        prog(3, msg)
        cands = detect_candidates(dsm, ortho_path=project.ortho_path or None,
                                  progress=lambda v: prog(3 + int(v * 0.6), msg))
        prog(65, "Matching them with last survey's piles")
        res = carry_forward(prev, dsm, cands, toe_mode=toe_mode, prev_polys=polys)
    finally:
        dsm.close()
        if pd is not None:
            pd.close()
    vols = project.compute_piles(res.piles, lambda v, t="": prog(70 + int(v * 0.3), "Computing volumes"))
    return res, vols
