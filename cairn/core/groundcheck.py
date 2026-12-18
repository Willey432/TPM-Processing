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
from affine import Affine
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
HIDDEN = "hidden"      # under a tree: assumed (core/volumes hidden toe)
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
    """Cells (centres xs, ys: evenly spaced) inside the outline."""
    from affine import Affine
    from rasterio import features
    from shapely.geometry import Polygon
    dx = float(xs[1] - xs[0]) if len(xs) > 1 else 1.0
    dy = float(ys[1] - ys[0]) if len(ys) > 1 else -1.0
    tr = Affine(dx, 0.0, float(xs[0]) - dx / 2, 0.0, dy, float(ys[0]) - dy / 2)
    g = Polygon([(float(x), float(y)) for x, y in poly])
    if not g.is_valid:
        g = g.buffer(0)
    if g.is_empty:
        return np.zeros((len(ys), len(xs)), bool)
    return features.rasterize([g], out_shape=(len(ys), len(xs)), transform=tr).astype(bool)


def _ground_plane(px, py, gx, gy, gz, band):
    """The ground's plane z = a + b(x - px) + c(y - py) under the cells near a toe point: fitted, then
    fitted again to the cells within ``band`` above it (and not far below it), until it settles on the
    yard's surface, leaving out a pile's slope, a truck or the next pile, and ruts and ditches. Returns (a, b, c) or None."""
    if gz.size < MIN_CELLS:
        return None
    dx, dy = gx - px, gy - py
    keep = gz <= np.partition(gz, (gz.size - 1) // 2)[(gz.size - 1) // 2]
    coef = None
    for _ in range(8):
        n = int(np.count_nonzero(keep))
        if n < MIN_CELLS:
            break
        # least squares through the normal equations (3 x 3): the same plane, much quicker for many small fits
        a, b, z = dx[keep], dy[keep], gz[keep]
        sa, sb, sz = a.sum(), b.sum(), z.sum()
        M = np.array([[n, sa, sb], [sa, a @ a, a @ b], [sb, a @ b, b @ b]])
        try:
            new = np.linalg.solve(M, np.array([sz, a @ z, b @ z]))
        except np.linalg.LinAlgError:
            new = np.array([z.mean(), 0.0, 0.0])
        res = gz - (new[0] + new[1] * dx + new[2] * dy)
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


def _near_others(others, pts, dist) -> np.ndarray:
    """For each point: is it within ``dist`` of (or inside) another pile's outline."""
    import shapely
    from shapely.geometry import Polygon
    pts = np.asarray(pts, float).reshape(-1, 2)
    out = np.zeros(len(pts), bool)
    if not len(pts):
        return out
    x0, y0 = pts.min(axis=0) - dist
    x1, y1 = pts.max(axis=0) + dist
    polys = []
    for o in others or ():
        o = np.asarray(o, float).reshape(-1, 2)
        if len(o) < 3 or o[:, 0].max() < x0 or o[:, 0].min() > x1 or o[:, 1].max() < y0 or o[:, 1].min() > y1:
            continue
        g = Polygon(o)
        polys.append(g if g.is_valid else g.buffer(0))
    if polys:
        P = shapely.points(pts)
        out = np.any(shapely.dwithin(np.asarray(polys, dtype=object)[:, None], P[None, :], dist), axis=0)
    return out


def _outline_points(poly, step) -> np.ndarray:
    """Points along the outline every ``step`` (each side divided evenly), starting at each corner."""
    out = []
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / step))
        f = np.arange(n) / n
        out.append(np.c_[x0 + (x1 - x0) * f, y0 + (y1 - y0) * f])
    return np.vstack(out) if out else np.zeros((0, 2))


def _planes(P, rx, ry, rz, band, radii) -> list:
    """The ground's plane (a, b, c) at each point of P, from the ground cells within the first of ``radii``
    that has enough of them (None where none does)."""
    from scipy.spatial import cKDTree
    out = [None] * len(P)
    if len(rx) < MIN_CELLS or not len(P):
        return out
    tree = cKDTree(np.c_[rx, ry])
    todo = np.arange(len(P))
    for r in radii:
        if not todo.size:
            break
        near = tree.query_ball_point(P[todo], r)
        left = []
        for i, idx in zip(todo, near):
            coef = None
            if len(idx) >= MIN_CELLS:
                idx = np.asarray(idx)
                coef = _ground_plane(P[i, 0], P[i, 1], rx[idx], ry[idx], rz[idx], band)
            if coef is None:
                left.append(i)
            else:
                out[i] = coef
        todo = np.asarray(left, int)
    return out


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


JUMP_M = 0.4          # the outline climbing this much within about a metre: a wall starts there
RAISED_M = 0.5        # a stretch of outline this far above the floor, past such a jump: a wall (whatever
                      # is behind it: a ramp, a road, higher ground)
WALL_STEP_M = 0.5     # the outline this far above the ground just outside it: a wall with lower ground behind


WALL_NEAR_M = 1.5          # an outline point this close to a wall's face is on the wall's line


def near_walls(g, P, um: float) -> np.ndarray:
    """Per point (x, y rows of P): is it within WALL_NEAR_M of a wall's face (a straight vertical face, as
    Find piles sees one) that stands above it? Such a point sits on the pile against the wall: the wall is
    only its edge. (A pile's own steep edge, which the point is on top of, is not a wall.)"""
    from .detect import WALL_ABOVE_M, WALL_WINDOW_M, _wall_faces
    P = np.asarray(P, float).reshape(-1, 2)
    out = np.zeros(len(P), bool)
    if not len(P):
        return out
    # only the part of the grid around the points (walls are judged over a few metres)
    pad = (WALL_WINDOW_M + 2 * WALL_NEAR_M) / um
    rows, cols = g.data.shape
    r0, c0 = g.rowcol(P[:, 0].min() - pad, P[:, 1].max() + pad)
    r1, c1 = g.rowcol(P[:, 0].max() + pad, P[:, 1].min() - pad)
    r0, c0 = max(int(np.floor(min(r0, r1))), 0), max(int(np.floor(min(c0, c1))), 0)
    r1, c1 = min(int(np.ceil(max(r0, r1))) + 1, rows), min(int(np.ceil(max(c0, c1))) + 1, cols)
    if r1 - r0 < 3 or c1 - c0 < 3:
        return out
    from .surface import Grid
    sub = Grid(g.data[r0:r1, c0:c1], g.transform * Affine.translation(c0, r0), g.crs)
    valid = ~np.isnan(sub.data)
    if valid.sum() < 50:
        return out
    cm = sub.cell * um
    zr = sub.filled() * um                                       # (unsmoothed: a thin wall's top)
    faces = _wall_faces(ndimage.median_filter(zr, size=3), valid, cm)
    if not faces.any():
        return out
    dist = ndimage.distance_transform_edt(~faces) * cm
    k = max(1, int(round(WALL_NEAR_M / cm)))
    top = ndimage.maximum_filter(np.where(faces, zr, -np.inf), size=2 * k + 1)   # the wall's height near by
    row, col = sub.rowcol(P[:, 0], P[:, 1])
    r = np.clip(np.floor(row).astype(int), 0, dist.shape[0] - 1)
    c = np.clip(np.floor(col).astype(int), 0, dist.shape[1] - 1)
    return (dist[r, c] <= WALL_NEAR_M) & (top[r, c] >= zr[r, c] + WALL_ABOVE_M)


def floor_along(surface, polygon, others=(), spacing_m: float = 1.0, bunker=None) -> dict:
    """The floor a pile stands on, read only where its outline is open to the yard.

    Walls (a bunker's sides and back, or one wall) are only the pile's edge: where the outline runs along
    a wall, the ground just outside it is not the floor (it may be a ramp, a road or higher ground behind
    the wall). A stretch of outline is a wall where

    * the outline is well above the ground just outside it (a wall with lower ground behind), or
    * the outline jumps up sharply onto it (at a wall's end) and stays well above the floor along it
      (a wall with a ramp or higher ground behind, which looks like ground from outside), or
    * the outline runs right along a wall's face (on the pile, just inside it).

    Returns {"xy", "z": floor heights at the open stretches, "walled": share of the outline on walls,
    "wall": per-sample flags, "all_xy"}."""
    poly = [(float(x), float(y)) for x, y in polygon]
    if len(poly) >= 2 and poly[0] == poly[-1]:
        poly = poly[:-1]
    um = getattr(surface, "unit_m", 1.0) or 1.0
    m = 1.0 / um
    g, cell, rx, ry, rz = _ground_cells(surface, poly, others, RING_OUT_M + 2 * RADIUS_M, m)
    P = _outline_points(poly, spacing_m * m)
    t = np.asarray(g.sample(P[:, 0], P[:, 1]), float)          # the surface on the outline
    coefs = _planes(P, rx, ry, rz, TOL_M * m / 2, (RADIUS_M * m, 2 * RADIUS_M * m))
    gz = np.array([np.nan if c is None else float(c[0]) for c in coefs])
    n = len(P)
    wall = np.zeros(n, bool)
    ok = np.isfinite(t) & np.isfinite(gz)
    wall[ok] = (t[ok] - gz[ok]) > WALL_STEP_M * m
    wall |= near_walls(g, P, um)                                 # right against a wall's face
    if bunker:
        # a bunker marked on the pile: its three walls, and only those, are walls; the floor is the open face's
        from .bunkers import BUNKER_ON_M, on_walls
        wall = on_walls(bunker, P, BUNKER_ON_M * m)
        on = ok & ~wall
        floor = float(np.percentile(gz[on], 15)) if on.sum() >= 3 else None
        keep = on if on.sum() >= 3 else ok
        return {"xy": P[keep], "z": gz[keep], "walled": float(wall.mean()) if n else 0.0, "wall": wall,
                "all_xy": P, "floor": floor}
    # the floor: the low ground where the outline is down on it
    on = ok & ~wall & (np.abs(t - gz) <= JUMP_M * m)
    floor = float(np.percentile(gz[on], 15)) if on.sum() >= 3 else (float(np.nanpercentile(gz, 15)) if ok.any() else None)
    if floor is not None and n >= 6 and np.isfinite(t).all():
        # sharp climbs along the outline (over about a metre) mark where walls start and end
        k = max(1, int(round(1.0 / spacing_m)))
        jump = np.abs(np.roll(t, -k) - t) > JUMP_M * m
        if jump.any():
            # stretches between jumps that stay well above the floor are walls
            idx = np.nonzero(jump)[0]
            start = (idx[0] + k) % n
            seg = np.zeros(n, int)
            cur, sid = start, 0
            for _ in range(n):
                if jump[(cur - k) % n] and cur != start:
                    sid += 1
                seg[cur] = sid
                cur = (cur + 1) % n
            for s_ in np.unique(seg):
                mem = seg == s_
                if np.median(t[mem]) > floor + RAISED_M * m:
                    wall |= mem
    walled = float(wall.mean()) if n else 0.0
    keep = ok & ~wall
    if keep.sum() < 3:                                          # (walls all round: nothing better to go on)
        keep = ok
    return {"xy": P[keep], "z": gz[keep], "walled": walled, "wall": wall, "all_xy": P, "floor": floor}


def check_pile(surface, polygon, tol_m: float = TOL_M, others=(), hidden=(), bunker=None) -> dict:
    """{"points": [{i, x, y, z, ground, dz, dz_m, status, move}], "ok", "high", "low", "unknown", "shared",
    "worst_m"} for one pile's outline on ``surface`` (core.surface.Surface). ``others``: the other piles'
    outlines; their material is not taken for ground, and toe points on the line where this pile touches
    one of them are "shared" (meant to be up on the material), not flagged. ``hidden``: stretches of the
    outline where a tree hides the toe (core/volumes): their points are assumed, never judged or moved."""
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
    shared = _near_others(others, poly, TOUCH_M * m)
    walls = near_walls(g, poly, um)
    if bunker:
        from .bunkers import BUNKER_ON_M, on_walls
        walls = on_walls(bunker, np.asarray(poly, float), BUNKER_ON_M * m)
    coefs = _planes(np.asarray(poly, float), rx, ry, rz, tol / 2, (RADIUS_M * m,))
    under = np.zeros(len(poly), bool)
    if hidden:
        from .volumes import HIDDEN_TOL_M, _dist, _lines
        lines = _lines(hidden)
        if lines is not None:
            P = np.asarray(poly, float)
            under = _dist(lines, P[:, 0], P[:, 1]) <= HIDDEN_TOL_M * m

    points = []
    for i, ((px, py), (nx, ny), z, coef) in enumerate(zip(poly, normals, zs, coefs)):
        rec = {"i": i, "x": px, "y": py, "z": None if np.isnan(z) else float(z), "ground": None, "dz": None,
               "dz_m": None, "status": UNKNOWN, "move": None}
        if under[i]:
            rec["status"] = HIDDEN          # under the tree: the toe here is assumed, not measured
            points.append(rec)
            continue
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
        if walls[i] and rec["status"] == HIGH:
            rec["status"] = WALL            # on the pile against a wall: meant to be up there, not moved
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
    for s in (OK, HIGH, LOW, UNKNOWN, SHARED, WALL, HIDDEN):
        out[s] = sum(1 for p in points if p["status"] == s)
    judged = [abs(p["dz_m"]) for p in points if p["dz_m"] is not None and p["status"] not in (SHARED, WALL)]
    out["worst_m"] = max(judged) if judged else None
    out["tol_m"] = tol_m
    return out


INSIDE_IN_M = 2.0     # an outline's inside: this far in from it (a pile's toe slopes up from the ground there)
INSIDE_TOL_M = 0.25   # a point of the inside this close to the ground under it is on the ground, not on a pile


def ground_inside(surface, polygon, check: dict | None = None) -> float:
    """The share of an outline's inside (more than ``INSIDE_IN_M`` in from it) that is on the ground: within
    ``INSIDE_TOL_M`` of the ground under it, spread in from the ground found at its toe points (``check``, from
    check_pile; worked out when not given). A pile stands up from its toe all the way round, so an outline round
    one has almost none: more means it took in flat ground beside the pile. 0 when it can't be judged."""
    from scipy.interpolate import LinearNDInterpolator
    if check is None:
        check = check_pile(surface, polygon)
    pts = np.array([(p["x"], p["y"], p["ground"]) for p in check["points"] if p["ground"] is not None], float)
    if len(pts) < 3:
        return 0.0
    poly = [(float(x), float(y)) for x, y in polygon]
    m = 1.0 / (getattr(surface, "unit_m", 1.0) or 1.0)
    xs_, ys_ = zip(*poly)
    span = max(max(xs_) - min(xs_), max(ys_) - min(ys_))
    g = surface.read((min(xs_), min(ys_), max(xs_), max(ys_)), max(surface.res, 0.25 * m, span / 400))
    xs, ys = g.centers()
    inside = _inside_mask(poly, xs, ys) & ~np.isnan(g.data)
    inner = inside & (ndimage.distance_transform_edt(inside) * g.cell >= INSIDE_IN_M * m)
    if inner.sum() < 10:
        return 0.0
    X, Y = np.meshgrid(xs, ys)
    try:
        base = LinearNDInterpolator(pts[:, :2], pts[:, 2])(X[inner], Y[inner])
    except Exception:  # noqa: BLE001  (toe points all on one line)
        return 0.0
    dz = g.data[inner] - base
    ok = np.isfinite(dz)
    return float(np.mean(dz[ok] < INSIDE_TOL_M * m)) if ok.sum() >= 10 else 0.0


def check_project(project, tol_m: float = TOL_M) -> dict:
    """{pile id: check_pile(...)} for every pile of a survey that has a surface."""
    dsm = project.dsm()
    if dsm is None:
        raise ValueError("This survey has no surface yet.")
    out = {}
    for q in project.stockpiles:
        others = [o.polygon for o in project.stockpiles if o.id != q.id]
        try:
            out[q.id] = check_pile(dsm, q.polygon, tol_m, others, q.hidden_toe, q.bunker)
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
