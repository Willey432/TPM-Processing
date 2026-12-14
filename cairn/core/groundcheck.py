"""Are a pile's toe points on the ground?

A pile's volume is measured down to a base made from its toe points (the corners of its outline), so a toe
point placed up on the pile's slope lifts the base and loses volume, and one dropped in a rut or a ditch
lowers it and adds volume that isn't there. Each toe point is compared with the ground around it:

* the ground is the surface in a ring just outside the outline (``RING_IN_M`` to ``RING_OUT_M`` out),
  within ``RADIUS_M`` of the point;
* a plane is fitted to those ground cells, twice dropping cells well above it (a neighbouring pile, a
  truck, a loader), so a sloping yard is followed and things standing on it are not taken for ground;
* the toe point's height above that plane says whether it is on the ground (within ``TOL_M``), up on the
  pile (``high``) or down in a hole (``low``);
* for a point off the ground, the nearest place along the outline's normal where the surface meets the
  ground is suggested: outward for a high point, inward for a low one.

Distances are in metres here and converted to the surface's units (US survey feet, for most surveys).
Qt-free.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

TOL_M = 0.15          # a toe point this close to the ground (about 6 in) is on it
RING_IN_M = 0.5       # the ground is read from this far outside the outline …
RING_OUT_M = 6.0      # … to this far
RADIUS_M = 6.0        # around each toe point
MOVE_OUT_M = 3.0      # how far a high point may be moved out to find the ground
MOVE_IN_M = 1.5       # how far a low point may be moved in
MIN_CELLS = 12        # fewer ground cells than this near a point: it can't be judged
MAX_CELLS = 1600      # the grid read for one pile is at most this many cells a side

OK, HIGH, LOW, UNKNOWN = "ok", "high", "low", "unknown"
SHARED = "shared"     # on the line between two touching piles: it is meant to be up on the material
WALL = "wall"         # up on a wall or against a structure: no ground just outside it to move it to
TOUCH_M = 1.0         # a toe point this close to another pile's outline is on the line between them


def _signed_area(poly) -> float:
    a = 0.0
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        a += x0 * y1 - x1 * y0
    return a / 2.0


def _outward_normals(poly) -> list[tuple[float, float]]:
    """Unit vector at each vertex pointing out of the outline (the bisector of its two edges' normals)."""
    n = len(poly)
    ccw = _signed_area(poly) > 0
    out = []
    for i in range(n):
        (xa, ya), (xb, yb), (xc, yc) = poly[i - 1], poly[i], poly[(i + 1) % n]
        nx = ny = 0.0
        for (x0, y0), (x1, y1) in (((xa, ya), (xb, yb)), ((xb, yb), (xc, yc))):
            dx, dy = x1 - x0, y1 - y0
            L = math.hypot(dx, dy) or 1.0
            # the right-hand normal points out of a counter-clockwise outline
            ex, ey = (dy / L, -dx / L) if ccw else (-dy / L, dx / L)
            nx, ny = nx + ex, ny + ey
        L = math.hypot(nx, ny)
        out.append((nx / L, ny / L) if L > 1e-9 else (0.0, 0.0))
    return out


def _inside_mask(poly, xs, ys) -> np.ndarray:
    from matplotlib.path import Path
    X, Y = np.meshgrid(xs, ys)
    return Path(np.asarray(poly)).contains_points(np.c_[X.ravel(), Y.ravel()]).reshape(X.shape)


def _ground_plane(px, py, gx, gy, gz, band):
    """The ground's plane z = a + b(x - px) + c(y - py) under the cells near a toe point: fitted, then
    fitted again to the cells within ``band`` above it (and not far below it), until it settles on the
    yard's surface, leaving out a pile's slope, a truck or the next pile, and ruts and ditches. Returns (a, b, c) or None."""
    if gz.size < MIN_CELLS:
        return None
    keep = gz <= np.percentile(gz, 50)
    coef = None
    for _ in range(8):
        if keep.sum() < MIN_CELLS:
            break
        A = np.c_[np.ones(keep.sum()), gx[keep] - px, gy[keep] - py]
        new, *_ = np.linalg.lstsq(A, gz[keep], rcond=None)
        res = gz - (new[0] + new[1] * (gx - px) + new[2] * (gy - py))
        nxt = (res <= band) & (res >= -4 * band)       # nor ruts and ditches below it
        coef = new
        if np.array_equal(nxt, keep):
            break
        keep = nxt
    return coef


def _others_mask(others, xs, ys, b):
    """Cells inside any of the other piles' outlines (the ones near this grid)."""
    out = np.zeros((len(ys), len(xs)), bool)
    for o in others or ():
        o = [(float(x), float(y)) for x, y in o]
        ox, oy = zip(*o)
        if max(ox) < b[0] or min(ox) > b[2] or max(oy) < b[1] or min(oy) > b[3]:
            continue
        out |= _inside_mask(o, xs, ys)
    return out


def _near_others(others, pts, dist):
    """For each point: is it within ``dist`` of (or inside) another pile's outline."""
    from shapely.geometry import Point, Polygon
    polys = []
    for o in others or ():
        try:
            g = Polygon([(float(x), float(y)) for x, y in o])
            polys.append(g if g.is_valid else g.buffer(0))
        except Exception:  # noqa: BLE001
            continue
    return [any(g.distance(Point(x, y)) <= dist for g in polys) for x, y in pts]


def _ground_cells(surface, poly, others, pad_m, m):
    """The grid around an outline and its ground ring (outside this pile and every other one)."""
    pad = pad_m * m
    xs_, ys_ = zip(*poly)
    b = (min(xs_) - pad, min(ys_) - pad, max(xs_) + pad, max(ys_) + pad)
    span = max(b[2] - b[0], b[3] - b[1])
    cell = max(surface.res, 0.1 * m, span / MAX_CELLS)
    g = surface.read(b, cell)
    cell = g.cell
    xs, ys = g.centers()
    inside = _inside_mask(poly, xs, ys)
    valid = ~np.isnan(g.data)
    dist_out = ndimage.distance_transform_edt(~inside) * cell
    ring = (~inside) & valid & (dist_out >= RING_IN_M * m) & (dist_out <= RING_OUT_M * m)
    if others:
        other = _others_mask(others, xs, ys, b)
        if other.any():
            near_other = ndimage.distance_transform_edt(~other) * cell < RING_IN_M * m
            ring &= ~near_other
    X, Y = np.meshgrid(xs, ys)
    return g, cell, X[ring], Y[ring], g.data[ring]


def ground_along(surface, polygon, others=(), spacing_m: float = 2.0):
    """The ground's height under the outline every ``spacing_m``: read from the yard just outside it, not
    from the surface on the line (which is up on the material where two piles touch). Returns (xy, z) in
    the surface's units, only where ground was found."""
    poly = [(float(x), float(y)) for x, y in polygon]
    if len(poly) >= 2 and poly[0] == poly[-1]:
        poly = poly[:-1]
    um = getattr(surface, "unit_m", 1.0) or 1.0
    m = 1.0 / um
    g, cell, rx, ry, rz = _ground_cells(surface, poly, others, RING_OUT_M + 2 * RADIUS_M, m)
    pts = []
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / (spacing_m * m)))
        pts += [(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n) for k in range(n)]
    band = TOL_M * m / 2
    xy, zs = [], []
    for px, py in pts:
        for r in (RADIUS_M, 2 * RADIUS_M):
            near = (rx - px) ** 2 + (ry - py) ** 2 <= (r * m) ** 2
            coef = _ground_plane(px, py, rx[near], ry[near], rz[near], band) if near.sum() >= MIN_CELLS else None
            if coef is not None:
                xy.append((px, py))
                zs.append(float(coef[0]))
                break
    return np.asarray(xy, float).reshape(-1, 2), np.asarray(zs, float)


def check_pile(surface, polygon, tol_m: float = TOL_M, others=()) -> dict:
    """{"points": [{i, x, y, z, ground, dz, dz_m, status, move}], "ok", "high", "low", "unknown", "shared",
    "worst_m"} for one pile's outline on ``surface`` (core.surface.Surface). ``others``: the other piles'
    outlines; their material is not taken for ground, and toe points on the line where this pile touches
    one of them are "shared" (meant to be up on the material), not flagged."""
    poly = [(float(x), float(y)) for x, y in polygon]
    if len(poly) >= 2 and poly[0] == poly[-1]:
        poly = poly[:-1]
    if len(poly) < 3:
        raise ValueError("An outline needs at least three points.")
    um = getattr(surface, "unit_m", 1.0) or 1.0
    m = 1.0 / um                                   # one metre in the surface's units
    tol = tol_m * m
    g, cell, rx, ry, rz = _ground_cells(surface, poly, others, RING_OUT_M + RADIUS_M + MOVE_OUT_M, m)
    normals = _outward_normals(poly)
    zs = g.sample([p[0] for p in poly], [p[1] for p in poly])
    shared = _near_others(others, poly, TOUCH_M * m) if others else [False] * len(poly)

    points = []
    for i, ((px, py), (nx, ny), z) in enumerate(zip(poly, normals, zs)):
        near = (rx - px) ** 2 + (ry - py) ** 2 <= (RADIUS_M * m) ** 2
        coef = _ground_plane(px, py, rx[near], ry[near], rz[near], tol / 2) if near.sum() >= MIN_CELLS else None
        rec = {"i": i, "x": px, "y": py, "z": None if np.isnan(z) else float(z), "ground": None, "dz": None,
               "dz_m": None, "status": UNKNOWN, "move": None}
        if coef is None or np.isnan(z):
            points.append(rec)
            continue
        ground = float(coef[0])
        dz = float(z) - ground
        rec.update(ground=ground, dz=dz, dz_m=dz * um,
                   status=OK if abs(dz) <= tol else (HIGH if dz > 0 else LOW))
        if shared[i] and rec["status"] != OK:
            rec["status"] = SHARED
            points.append(rec)
            continue
        if rec["status"] != OK and (nx or ny):
            sign, reach = (1.0, MOVE_OUT_M) if rec["status"] == HIGH else (-1.0, MOVE_IN_M)
            steps = np.arange(1, int(reach * m / cell) + 1) * cell
            qx, qy = px + sign * nx * steps, py + sign * ny * steps
            qz = g.sample(qx, qy)
            qg = coef[0] + coef[1] * (qx - px) + coef[2] * (qy - py)
            d = qz - qg
            hit = np.nonzero(np.abs(d) <= tol / 2)[0]
            if hit.size:
                k = int(hit[0])
                rec["move"] = [float(qx[k]), float(qy[k])]
        if rec["status"] == HIGH and rec["move"] is None and rec["dz_m"] is not None and rec["dz_m"] > 0.5:
            rec["status"] = WALL
        points.append(rec)
    out = {"points": points}
    for s in (OK, HIGH, LOW, UNKNOWN, SHARED, WALL):
        out[s] = sum(1 for p in points if p["status"] == s)
    judged = [abs(p["dz_m"]) for p in points if p["dz_m"] is not None and p["status"] not in (SHARED, WALL)]
    out["worst_m"] = max(judged) if judged else None
    out["tol_m"] = tol_m
    return out


def check_project(project, tol_m: float = TOL_M) -> dict:
    """{pile id: check_pile(...)} for every pile of a survey that has a surface."""
    dsm = project.dsm()
    if dsm is None:
        raise ValueError("This survey has no surface yet.")
    out = {}
    for q in project.stockpiles:
        others = [o.polygon for o in project.stockpiles if o.id != q.id]
        try:
            out[q.id] = check_pile(dsm, q.polygon, tol_m, others)
        except ValueError as exc:
            out[q.id] = {"error": str(exc), "points": []}
    return out


def snapped(polygon, check: dict) -> tuple[list, int]:
    """The outline with every off-ground toe point moved to its suggested place: (outline, points moved)."""
    poly = [tuple(map(float, p)) for p in polygon]
    closed = len(poly) >= 2 and poly[0] == poly[-1]
    if closed:
        poly = poly[:-1]
    n = 0
    for p in check.get("points", []):
        if p.get("move") and p["status"] in (HIGH, LOW) and 0 <= p["i"] < len(poly):
            poly[p["i"]] = (p["move"][0], p["move"][1])
            n += 1
    return poly + ([poly[0]] if closed else []), n
