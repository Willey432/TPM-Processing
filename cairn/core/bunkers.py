"""Piles in bunkers: three walls (two sides and a back) and one open face.

A pile pushed into a bunker is straight along its walls: its outline runs along the two side walls and the
back wall, and only the open face has a natural toe. The walls are often lower than the pile heaped over
them, and the surface (made from photos) rounds them off, so they show only as thin straight ridges, most
clearly where the bunker is empty. They are found as long straight ridges near the pile, and the bunker is
kept with the pile as its three walls: a line of four points (the open end of one side wall, the two back
corners, the open end of the other side wall). The volume is then measured straight down at the walls, from
the ground at the open face carried back under the pile (see volumes).
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage
from shapely.geometry import LineString, Point, Polygon

RIDGE_WIDTH_M = 1.2        # a wall is a ridge narrower than this ...
RIDGE_MIN_M = 0.25         # ... standing at least this far above the ground either side of it
WALL_SEG_MIN_M = 5.0       # a wall runs straight at least this far (where it can be seen)
WALL_GAP_M = 1.5           # ... with no gaps longer than this
WALL_BAND_M = 0.35         # ... its cells within this of its line
WALL_FILL = 0.6            # ... along at least this share of its length (not scattered bumps in a row)
WALL_REACH_M = 4.0         # a bunker's wall is within this of the pile's outline outside it ...
WALL_SPILL_M = 8.0         # ... or this far inside it (a pile heaped over a low wall spills down its far side)
WALL_INSET_M = 0.5         # the outline runs this far inside the wall's line (on the pile, off the wall)
WALL_FACE_M = 0.3          # a wall's face: this far from its line (blocks about 0.6 m thick)
WALL_STAND_M = 0.55        # a wall's face drops at least this within a metre across its line (median along it)
SQUARE_DEG = 6.0           # side walls parallel, the back square to them, within this
SEARCH_M = 15.0            # walls are looked for this far around the pile
BUNKER_ON_M = 1.0          # outline points this close to a bunker's wall are on it (the outline is just inside)


def _window(surface, polygon, margin_m):
    u = surface.unit_m
    x0, y0, x1, y1 = Polygon(polygon).bounds
    m = margin_m / u
    sx0, sy0, sx1, sy1 = surface.bounds
    b = (max(x0 - m, sx0), max(y0 - m, sy0), min(x1 + m, sx1), min(y1 + m, sy1))
    cell = max(surface.res, 0.12 / u)
    if (b[2] - b[0]) / cell > 1500 or (b[3] - b[1]) / cell > 1500:
        cell = max(b[2] - b[0], b[3] - b[1]) / 1500
    return surface.read(b, cell)


def ridges(z_m: np.ndarray, cell_m: float) -> np.ndarray:
    """Cells on thin ridges (wall tops): higher than the ground either side within RIDGE_WIDTH_M."""
    z = np.where(np.isfinite(z_m), z_m, np.nanmin(z_m) if np.isfinite(z_m).any() else 0.0)
    k = max(1, int(round(RIDGE_WIDTH_M / cell_m)))
    yy, xx = np.mgrid[-k:k + 1, -k:k + 1]
    disk = xx * xx + yy * yy <= k * k
    th = z - ndimage.grey_opening(z, footprint=disk)
    return (th > RIDGE_MIN_M) & np.isfinite(z_m)


def _lines_in(pts: np.ndarray, cell_m: float, min_len_m: float) -> list:
    """Straight runs of points (metres): [(a, b, n)] end points and how many points are on them (Hough)."""
    out = []
    pts = pts.copy()
    th = np.radians(np.arange(0, 180, 0.5))
    cs, sn = np.cos(th), np.sin(th)
    binw = WALL_BAND_M
    min_n = max(8, int(min_len_m / cell_m * 0.6))
    for _ in range(40):
        if len(pts) < min_n:
            break
        rho = pts[:, :1] * cs[None, :] + pts[:, 1:2] * sn[None, :]        # (n, angles)
        lo = rho.min()
        b = np.floor((rho - lo) / binw).astype(np.int64)
        nb = int(b.max()) + 1
        acc = np.zeros((len(th), nb), np.int64)
        np.add.at(acc, (np.broadcast_to(np.arange(len(th)), b.shape).ravel(), b.ravel()), 1)
        # (a line falls on two bins: count neighbouring bins together)
        acc2 = acc + np.pad(acc[:, 1:], ((0, 0), (0, 1)))
        i, j = np.unravel_index(int(np.argmax(acc2)), acc2.shape)
        if acc2[i, j] < min_n:
            break
        r0 = lo + (j + 1) * binw
        d = pts[:, 0] * cs[i] + pts[:, 1] * sn[i] - r0
        on = np.abs(d) <= binw * 1.2
        # refit the line through them, then split it where it has gaps
        p = pts[on]
        mid = p.mean(axis=0)
        w, v = np.linalg.eigh(np.cov((p - mid).T))
        dirv = v[:, 1]
        nrm = np.array([-dirv[1], dirv[0]])
        on = np.abs((pts - mid) @ nrm) <= binw
        p = pts[on]
        t = np.sort((p - mid) @ dirv)
        cuts = np.nonzero(np.diff(t) > WALL_GAP_M)[0]
        starts = np.r_[0, cuts + 1]
        ends = np.r_[cuts, len(t) - 1]
        for s, e in zip(starts, ends):
            span = t[e] - t[s]
            filled = len(np.unique(np.floor(t[s:e + 1] / cell_m))) * cell_m
            if span >= min_len_m and (e - s + 1) >= min_n and filled >= WALL_FILL * span:
                q = p[np.argsort((p - mid) @ dirv)][s:e + 1]
                out.append((mid + dirv * t[s], mid + dirv * t[e], int(e - s + 1), q))
        pts = pts[~on]
    return _joined(out)


def _joined(lines: list) -> list:
    """Pieces of one straight wall (seen in parts, the rest under the piles against it) as one line through
    all of them, so the bunkers either side of a wall share the same line."""
    lines = list(lines)
    merged = True
    while merged:
        merged = False
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                a1, b1, _n1, p1 = lines[i]
                a2, b2, _n2, p2 = lines[j]
                d1, d2 = _unit(a1, b1), _unit(a2, b2)
                if abs(d1 @ d2) < math.cos(math.radians(3.0)):
                    continue
                nrm = np.array([-d1[1], d1[0]])
                if max(abs((a2 - a1) @ nrm), abs((b2 - a1) @ nrm)) > 2 * WALL_BAND_M:
                    continue
                p = np.vstack([p1, p2])
                mid = p.mean(axis=0)
                w, v = np.linalg.eigh(np.cov((p - mid).T))
                dv = v[:, 1]
                t = (p - mid) @ dv
                lines[i] = (mid + dv * t.min(), mid + dv * t.max(), len(p), p)
                del lines[j]
                merged = True
                break
            if merged:
                break
    return [(a, b, n) for a, b, n, _p in lines]


def find_walls(surface, polygon, margin_m: float = SEARCH_M) -> list:
    """Straight walls near a pile: [((x0, y0), (x1, y1))] in the surface's units, where they can be seen."""
    g = _window(surface, polygon, margin_m)
    u = surface.unit_m
    cell_m = g.cell * u
    z = g.data * u
    from .detect import _wall_faces
    cand = ridges(z, cell_m) | _wall_faces(np.where(np.isfinite(z), z, np.nanmin(z)), np.isfinite(z), cell_m)
    rr, cc = np.nonzero(cand)
    if len(rr) < 10:
        return []
    t = g.transform
    xs = t.c + t.a * (cc + 0.5)
    ys = t.f + t.e * (rr + 0.5)
    pts = np.c_[xs, ys] * u                                       # (metres)
    o = pts.mean(axis=0)
    lines = _lines_in(pts - o, cell_m, WALL_SEG_MIN_M)
    return [(tuple((a + o) / u), tuple((b + o) / u)) for a, b, _n in lines]


def _unit(a, b):
    d = np.asarray(b, float) - np.asarray(a, float)
    n = np.hypot(*d)
    return d / n if n > 0 else d


def fit_bunker(polygon, walls, unit_m: float = 1.0) -> list | None:
    """The bunker round a pile from the walls found near it: [p_open1, back1, back2, p_open2] (two side
    walls and the back wall between them), or None when there are no such three walls."""
    got = _fit(polygon, walls, unit_m)
    return got[0] if got else None


def _fit(polygon, walls, unit_m: float = 1.0):
    """fit_bunker, and the three walls (as found: back, one side, the other) it was fitted to."""
    P = Polygon(polygon)
    if not P.is_valid:
        P = P.buffer(0)
    if P.is_empty or not walls:
        return None
    reach = WALL_REACH_M / unit_m
    c = np.array(P.centroid.coords[0])
    inner = P.buffer(-1.5 / unit_m)
    segs = []
    for a, b in walls:
        L = LineString([a, b])
        if L.distance(P) > SEARCH_M / unit_m:
            continue
        # (its line, carried on: the part of a wall under the pile can't be seen)
        da = _unit(a, b) * 200 / unit_m
        if LineString([np.asarray(a) - da, np.asarray(b) + da]).distance(P) > reach:
            continue
        # (not a dozed ridge on the pile: some of it is clear of the pile's middle)
        outside = L.difference(inner).length if not inner.is_empty else L.length
        if outside < 2.0 / unit_m:
            continue
        segs.append((np.array(a, float), np.array(b, float)))
    if len(segs) < 3:
        return None
    cos_par = math.cos(math.radians(SQUARE_DEG))
    best = None
    coords = np.array(P.exterior.coords)
    for bi, (ba, bb) in enumerate(segs):
        db = _unit(ba, bb)
        nb = np.array([-db[1], db[0]])
        if (c - ba) @ nb < 0:
            nb = -nb                                   # (towards the pile)
        # the back wall is behind the pile: the pile all on one side of it, its far edge near it
        back_off = (coords - ba) @ nb
        if back_off.min() < -reach or back_off.min() > reach:
            continue
        sides = []
        for si, (sa, sb) in enumerate(segs):
            if si == bi:
                continue
            ds = _unit(sa, sb)
            if abs(ds @ db) > math.sin(math.radians(SQUARE_DEG)) or abs(ds @ nb) < cos_par:
                continue
            off = float((((sa + sb) / 2) - c) @ db)    # which side of the pile, along the back wall
            sides.append((off, si, sa, sb))
        left = [s for s in sides if s[0] < 0]
        right = [s for s in sides if s[0] > 0]
        if not left or not right:
            continue
        ext = coords @ db
        lo, hi = ext.min() - c @ db, ext.max() - c @ db
        # each side wall: the nearest one to the pile's edge on its side
        # (the outermost within reach: a wall the pile spills over is inside its outline)
        L_ = min(left, key=lambda s: abs(s[0] - lo) if s[0] >= lo - reach else np.inf)
        R_ = min(right, key=lambda s: abs(s[0] - hi) if s[0] <= hi + reach else np.inf)
        spill = WALL_SPILL_M / unit_m
        if not (-reach <= L_[0] - lo <= spill and -spill <= R_[0] - hi <= reach):
            continue
        err = abs(L_[0] - lo) + abs(R_[0] - hi) + abs(back_off.min())
        if best is None or err < best[0]:
            best = (err, (ba, bb), L_, R_, nb, db)
    if best is None:
        return None
    _err, (ba, bb), L_, R_, nb, db = best
    # the corners: where each side wall's line meets the back wall's line
    def meet(pa, pd, qa, qd):
        A = np.c_[pd, -qd]
        t = np.linalg.solve(A, qa - pa)
        return pa + pd * t[0]
    corners = []
    opens = []
    for _off, _si, sa, sb in (L_, R_):
        # Side walls stand square to the back wall: a side wall seen only in part (most of it under the pile,
        # the rest beyond it) runs on square to the back from the end of it nearest the back, not along the
        # slight lean of the part seen (which grows to metres by the back of a deep bunker).
        ds = nb.copy()                                 # (from the back towards the open face)
        near = sa if abs((sa - ba) @ nb) < abs((sb - ba) @ nb) else sb
        sa, sb = near, near + ds
        k = meet(ba, db, sa, ds)
        corners.append(k)
        # its open end: as far out as the pile or the wall itself goes
        far = max(float(np.max((coords - k) @ ds)), float(max((sa - k) @ ds, (sb - k) @ ds)))
        opens.append(k + ds * far)
    return ([tuple(map(float, opens[0])), tuple(map(float, corners[0])), tuple(map(float, corners[1])),
             tuple(map(float, opens[1]))], [(tuple(ba), tuple(bb)), (tuple(L_[2]), tuple(L_[3])),
                                            (tuple(R_[2]), tuple(R_[3]))])


def squared(polygon, bunker, unit_m: float = 1.0, inset_m: float = WALL_INSET_M) -> list:
    """The pile's outline straight along the bunker's walls (just inside them), its natural toe kept only
    across the open face. ``bunker``: [open1, back1, back2, open2]."""
    o1, k1, k2, o2 = (np.asarray(p, float) for p in bunker)
    P = Polygon(polygon)
    if not P.is_valid:
        P = P.buffer(0)
    inset = inset_m / unit_m
    across = _unit(k1, k2)                              # along the back wall
    out = _unit(k1, o1)                                 # from the back wall towards the open face
    if out @ np.array([-across[1], across[0]]) == 0:
        raise ValueError("The bunker's walls are not square")
    # frame: a along the back wall (from side wall 1 to side wall 2), d out from the back wall
    width = float((k2 - k1) @ across)
    if width <= 2 * inset:
        raise ValueError("The bunker is too narrow")
    d_open = max(float((o1 - k1) @ out), float((o2 - k1) @ out))

    def frame(xy):
        q = np.asarray(xy, float) - k1
        return q @ across, q @ out

    def back(a, d):
        return k1 + across * a + out * d
    # side wall 2 may not be quite parallel: work in the frame of each, close enough for the outline
    step = max(0.25 / unit_m, width / 200)
    aa = np.arange(inset, width - inset + step / 2, step)
    far = []
    big = d_open + 50 / unit_m
    for a in aa:
        ray = LineString([back(a, inset), back(a, big)])
        hit = ray.intersection(P)
        if hit.is_empty:
            far.append(np.nan)
            continue
        pts = np.array([c for g in getattr(hit, "geoms", [hit]) for c in g.coords])
        far.append(float(np.max((pts - k1) @ out)))
    far = np.array(far)
    if np.isnan(far).all():
        raise ValueError("The pile is not inside these walls")
    ok = np.isfinite(far)
    far = np.interp(aa, aa[ok], far[ok])                # (a row the outline misses: as its neighbours)
    far = np.maximum(far, inset + step)
    ring = [back(aa[0], inset)] + [back(a, f) for a, f in zip(aa, far)] + [back(aa[-1], inset)]
    poly = Polygon(ring).buffer(0)
    if poly.geom_type != "Polygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    poly = poly.simplify(0.1 / unit_m, preserve_topology=True)
    return [(float(x), float(y)) for x, y in list(poly.exterior.coords)[:-1]]


def wall_lines(bunker) -> list:
    """The bunker's three walls as lines."""
    if not bunker or len(bunker) != 4:
        return []
    return [LineString([bunker[0], bunker[1]]), LineString([bunker[1], bunker[2]]),
            LineString([bunker[2], bunker[3]])]


def on_walls(bunker, xy: np.ndarray, tol: float) -> np.ndarray:
    """Which points are on the bunker's walls (within ``tol`` of one)."""
    import shapely
    ls = wall_lines(bunker)
    if not ls:
        return np.zeros(len(xy), bool)
    pts = shapely.points(np.asarray(xy, float))
    d = np.min([shapely.distance(pts, L) for L in ls], axis=0)
    return d <= tol


def standing(surface, wall) -> bool:
    """A wall really stands there: along its line, the surface drops at least WALL_STAND_M within a metre to
    one side or the other (a wall's face), not just the slope of a pile's own straight edge, or a row of stones
    along it."""
    from scipy.ndimage import map_coordinates
    u = surface.unit_m
    a, b = np.asarray(wall[0], float), np.asarray(wall[1], float)
    n = np.hypot(*(b - a))
    if n <= 0:
        return False
    dv = (b - a) / n
    nv = np.array([-dv[1], dv[0]])
    pad = 2.0 / u
    x0, y0 = np.minimum(a, b) - pad
    x1, y1 = np.maximum(a, b) + pad
    g = surface.read((x0, y0, x1, y1), surface.res)
    z = g.filled() * u
    inv = ~g.transform
    offs = np.arange(-1.0, 1.0001, 0.1)
    drops = []
    for t in np.linspace(0.05, 0.95, max(5, int(n * u / 0.5))):
        q = (a + (b - a) * t)[None, :] + (offs / u)[:, None] * nv[None, :]
        cc, rr = inv * (q[:, 0], q[:, 1])
        v = map_coordinates(z, [np.asarray(rr) - 0.5, np.asarray(cc) - 0.5], order=1, mode="nearest")
        top = v[np.abs(offs) <= 0.4].max()
        drops.append(max(top - v[offs <= -0.5].min(), top - v[offs >= 0.5].min()))
    return float(np.median(drops)) >= WALL_STAND_M


def square_pile(surface, polygon) -> tuple[list, list] | None:
    """(outline, bunker) for a pile in a bunker whose three walls can be found, and are seen to stand there
    (see standing), else None."""
    walls = find_walls(surface, polygon)
    for _ in range(6):
        got = _fit(polygon, walls, surface.unit_m)
        if got is None:
            return None
        b, used = got
        down = [w for w in used if not standing(surface, w)]
        if not down:
            return squared(polygon, b, surface.unit_m), b
        # (not a wall: try the bunker without it)
        drop = {tuple(map(tuple, w)) for w in down}
        walls = [w for w in walls if (tuple(w[0]), tuple(w[1])) not in drop]
    return None


def from_taps(taps) -> list:
    """The bunker from four points tapped along its walls: the open end of one side wall, the two back
    corners, the open end of the other side wall."""
    if len(taps) != 4:
        raise ValueError("Tap four points: along one side wall from its open end, the two back corners, "
                         "then the other side wall's open end.")
    return [tuple(map(float, p)) for p in taps]

