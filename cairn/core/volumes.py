"""Stockpile volume computation.

Method
------
1. Read the surface (DSM) inside the pile boundary at full resolution (or a
   chosen cell size).
2. Sample the surface densely along the boundary ("toe") and reject outlier
   samples (trucks, loaders, vegetation sitting on the boundary line).
3. Build a *base surface* under the pile with one of these methods:

   ``tin``      Toe TIN - a triangulated surface through the toe samples.
                Best general-purpose choice for piles on uneven ground.
   ``plane``    Least-squares plane through the toe samples.  Good for piles
                on a graded pad; insensitive to small toe bumps.
   ``lowest``   Horizontal plane at the lowest toe sample.
   ``highest``  Horizontal plane at the highest toe sample.
   ``fixed``    Horizontal plane at a user elevation (e.g. a bin floor).
   ``surface``  Another surface: a prior survey of the empty pad, or a DTM.

4. Height above base ``dh = surface - base`` per cell.  Volume above the base is
   the pile volume ("cut", i.e. material you could remove); volume below the
   base is reported separately as "fill" (a hole or a mis-drawn boundary).

Uncertainty (1 sigma, documented in the report)
-----------------------------------------------
   sigma_V^2 = (A * s_toe / sqrt(n_eff))^2 + (A * s_sys)^2

``s_toe`` is the robust high-frequency roughness of the toe profile, ``n_eff``
the number of independent toe samples (perimeter / 2 m), and ``s_sys`` an
absolute vertical accuracy term that only applies when the base does *not*
come from the same surface (fixed elevation or reference surface).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict

import numpy as np
from scipy import ndimage
from rasterio import features
from shapely.geometry import Polygon, mapping
from shapely.validation import make_valid

from .surface import Grid, Surface

BASE_METHODS = {
    "auto": "Automatic (best fit for each pile)",
    "tin": "Toe TIN (triangulated toe)",
    "ground": "Ground around the pile (for bunkers and piles touching each other)",
    "plane": "Best-fit plane through toe",
    "median": "Level at the median of the toe's ground points",
    "mode": "Level at the mode of the toe's ground points",
    "lowest": "Level at lowest toe point",
    "highest": "Level at highest toe point",
    "fixed": "Fixed base elevation",
    "surface": "Reference surface (prior survey / DTM)",
}

METHOD_DESCRIPTIONS = {
    "auto": "the base is chosen for each pile from its toe: a best-fit plane where the ground around the pile is "
            "even (it smooths out small bumps on the toe line), otherwise a triangulated surface through the toe "
            "that follows uneven ground",
    "tin": "the base is a triangulated surface through elevations sampled every few centimetres along the pile toe "
           "(outliers such as equipment on the toe line are rejected)",
    "plane": "the base is the least-squares plane through elevations sampled along the pile toe",
    "ground": "the base is a triangulated surface through the ground level all around the pile, read from the "
              "yard just outside its outline (leaving out neighbouring piles, vehicles and equipment), so where "
              "two piles touch the base runs at ground level under the line between them, not along the "
              "material where the outline crosses it",
    "median": "the base is a level plane at the median of the ground elevations sampled along the pile toe "
              "(half the toe's ground points are above it, half below)",
    "mode": "the base is a level plane at the most common ground elevation along the pile toe (the "
            "elevation most of the toe's ground points sit at, so a few low or high spots don't move it)",
    "lowest": "the base is a level plane at the lowest elevation found along the pile toe",
    "highest": "the base is a level plane at the highest elevation found along the pile toe",
    "fixed": "the base is a level plane at a specified elevation (e.g. bin or pad floor)",
    "surface": "the base is a separate surface (an earlier survey of the empty pad, or a bare-ground model)",
}

BASE_METHOD_SHORT = {
    "auto": "Automatic", "tin": "Toe TIN", "ground": "Ground", "plane": "Toe plane", "median": "Median toe", "mode": "Mode toe",
    "lowest": "Lowest toe", "highest": "Highest toe",
    "fixed": "Fixed elev.", "surface": "Ref. surface",
}


@dataclass
class VolumeResult:
    method: str
    area_m2: float = 0.0
    cut_m3: float = 0.0           # material above the base (the pile)
    fill_m3: float = 0.0          # voids below the base
    max_height_m: float = 0.0
    mean_height_m: float = 0.0
    base_min: float = float("nan")    # CRS vertical units
    base_max: float = float("nan")
    top_elev: float = float("nan")
    toe_roughness_m: float = 0.0
    toe_samples: int = 0
    toe_rejected: int = 0
    uncertainty_m3: float = 0.0
    void_pct: float = 0.0
    cell_m: float = 0.0
    n_cells: int = 0
    perimeter_m: float = 0.0
    warnings: list[str] = field(default_factory=list)
    assumed_m3: float = 0.0       # of cut_m3: under cover (a tree), assumed down to a hidden toe
    assumed_area_m2: float = 0.0
    auto: bool = False            # the base was chosen automatically (``method`` is the one chosen)

    @property
    def net_m3(self) -> float:
        return self.cut_m3 - self.fill_m3

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "VolumeResult":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


@dataclass
class VolumeGrids:
    """Per-cell rasters kept for maps (not saved in the project file)."""
    grid: Grid            # surface
    base: np.ndarray      # base elevations (NaN outside)
    dh: np.ndarray        # height above base (NaN outside)
    mask: np.ndarray      # inside polygon


def clean_polygon(coords) -> Polygon:
    poly = Polygon(coords)
    if not poly.is_valid:
        poly = make_valid(poly)
        if poly.geom_type != "Polygon":
            polys = [g for g in getattr(poly, "geoms", []) if g.geom_type == "Polygon"]
            if not polys:
                raise ValueError("Boundary polygon is not valid")
            poly = max(polys, key=lambda g: g.area)
    return poly


def polygon_mask(poly: Polygon, grid: Grid) -> np.ndarray:
    """True for cells whose centre lies inside the polygon."""
    return features.geometry_mask([mapping(poly)], out_shape=grid.shape,
                                  transform=grid.transform, invert=True, all_touched=False)


def densify_ring(poly: Polygon, spacing: float) -> np.ndarray:
    ring = poly.exterior
    n = max(int(math.ceil(ring.length / spacing)), 12)
    d = np.linspace(0, ring.length, n, endpoint=False)
    pts = [ring.interpolate(v) for v in d]
    return np.array([[p.x, p.y] for p in pts])


def _circular_running_median(z: np.ndarray, half: int) -> np.ndarray:
    n = len(z)
    if n < 3:
        return z.copy()
    half = max(1, min(half, n // 2 - 1 if n > 3 else 1))
    idx = (np.arange(n)[:, None] + np.arange(-half, half + 1)[None, :]) % n
    return np.nanmedian(z[idx], axis=1)


def toe_profile(grid: Grid, poly: Polygon, unit_m: float):
    """Sample the surface along the boundary and flag outliers.

    Returns (xy, z, keep_mask, roughness_m).
    """
    spacing = max(2.0 * grid.cell, 0.10 / unit_m)
    xy = densify_ring(poly, spacing)
    z = grid.sample(xy[:, 0], xy[:, 1])
    ok = ~np.isnan(z)
    xy, z = xy[ok], z[ok]
    if len(z) < 3:
        raise ValueError("The boundary does not overlap the surface data")
    # Running median along the toe.  The window must be several times longer
    # than equipment sitting on the line (a truck is 2.5-10 m) so the median
    # follows the ground, not the truck: 10 m, or 1/4 of the perimeter for
    # small piles.
    win = min(10.0 / unit_m, poly.length / 4.0)
    half = max(2, int(round(win / spacing / 2)))
    med = _circular_running_median(z, half)
    resid = z - med
    mad = np.median(np.abs(resid - np.median(resid))) * 1.4826
    tol = max(4.0 * mad, 0.05 / unit_m)
    keep = np.abs(resid) <= tol
    if keep.sum() < 3:
        keep[:] = True
    rough_units = float(np.sqrt(np.mean(resid[keep] ** 2))) if keep.any() else 0.0
    return xy, z, keep, rough_units * unit_m


PLANE_FIT_M = 0.08     # toe within this (RMS) of a plane: the ground is even, use the plane


def choose_base(txy, tz, unit_m: float = 1.0) -> str:
    """The best base for a pile from its toe samples: "plane" when the ground around it is even (the plane
    averages out small bumps and stones on the toe line), "tin" when it is not (sloping in more than one
    way, a pile against a bank, a pad with a step), so the base follows the real ground."""
    if len(tz) < 8:
        return "tin"
    cx, cy = txy[:, 0].mean(), txy[:, 1].mean()
    A = np.c_[txy[:, 0] - cx, txy[:, 1] - cy, np.ones(len(tz))]
    coef, *_ = np.linalg.lstsq(A, tz, rcond=None)
    rms_m = float(np.sqrt(np.mean((A @ coef - tz) ** 2))) * unit_m
    return "plane" if rms_m <= PLANE_FIT_M else "tin"


LEVEL_SPREAD_M = 0.3       # a level base is flagged when the toe's ground varies more than this (10-90 %)
MODE_BIN_M = 0.03          # ground points within this of each other count as the same elevation


def toe_mode(z, unit_m: float = 1.0, bin_m: float = MODE_BIN_M) -> float:
    """The most common elevation among toe ground points (CRS vertical units): the fullest
    ``bin_m``-wide band of elevations, taken as the median of the points in it. Two bin offsets are
    tried so a peak split across a bin edge is still found."""
    z = np.asarray(z, float)
    z = z[np.isfinite(z)]
    if z.size == 0:
        raise ValueError("No ground points along the toe")
    if z.size < 5:
        return float(np.median(z))
    w = bin_m / unit_m
    best = None
    for off in (0.0, 0.5):
        k = np.floor((z - z.min()) / w + off).astype(int)
        counts = np.bincount(k)
        top = int(np.argmax(counts))
        inband = z[k == top]
        if best is None or len(inband) > len(best):
            best = inband
    return float(np.median(best))


TOUCH_M = 1.0          # piles closer than this (metres) touch: the line between them is up on the material


GROUND_OFF_M = 0.5      # ground readings this far off the yard's general level around a pile are a ditch,
                        # a drain or a road behind a wall, not the floor the pile stands on


def steady_ground(xy, z, unit_m: float = 1.0):
    """Leave out ground readings well off the yard's general level around the pile (a plane fitted to
    them, ignoring the odd ones): a ditch or drain beside a bunker, or a road below a back wall."""
    if len(z) < 8:
        return xy, z
    A = np.c_[np.ones(len(z)), xy[:, 0] - xy[:, 0].mean(), xy[:, 1] - xy[:, 1].mean()]
    keep = np.ones(len(z), bool)
    lim = GROUND_OFF_M / unit_m
    for _ in range(6):
        coef, *_ = np.linalg.lstsq(A[keep], z[keep], rcond=None)
        res = z - A @ coef
        mad = 1.4826 * np.median(np.abs(res[keep] - np.median(res[keep])))
        nk = np.abs(res) <= max(lim, 3 * mad)
        if nk.sum() < max(4, 0.4 * len(z)) or np.array_equal(nk, keep):
            break
        keep = nk
    return xy[keep], z[keep]


WALLED_SHARE = 0.15     # this much of the outline against a wall: measure from the ground (Automatic)
WALLED_MAX = 0.85       # above all the way round there is no opening: the outline sits up the pile, not against walls


def _bunker(walled: float) -> bool:
    return WALLED_SHARE <= walled < WALLED_MAX


def _to_the_wall(mask, z, xs, ys, wall_xy, cell, unit_m, straight=False):
    """The outline runs just inside a wall's face (its points on the pile, not the wall). Between it and the
    face, the pile is measured straight down: its height at the outline carried out to the wall. Only where
    the surface beside the outline rises (the wall) -- never over a wall's top or down its far side.
    ``straight``: the walls are known (a bunker marked on the pile): straight down at them whatever the surface
    does there (a low wall the pile is heaped over shows no rise)."""
    from scipy.spatial import cKDTree
    from .detect import WALL_INSET_M
    reach = (WALL_INSET_M + 0.1) / unit_m + 0.5 * cell
    dist, (ri, ci) = ndimage.distance_transform_edt(~mask, return_indices=True)
    cand = (~mask) & (dist * cell <= reach)
    if not cand.any():
        return mask, z
    d_wall, _ = cKDTree(np.asarray(wall_xy, float)).query(np.c_[xs[cand], ys[cand]])
    near = np.zeros_like(cand)
    near[cand] = d_wall <= reach + 0.6 / unit_m              # (outline samples are a metre apart)
    edge_z = z[ri, ci]
    k = int(np.ceil(reach / cell)) + 1
    top = ndimage.maximum_filter(np.where(np.isfinite(z), z, -np.inf), size=2 * k + 1)
    # pile level (not up the wall itself), with a wall rising within reach
    rises = np.isfinite(z) & (np.abs(z - edge_z) <= 0.2 / unit_m) & (top >= edge_z + 0.3 / unit_m)
    if straight:
        # up to the walls' faces (half a wall's thickness from the line along it), not over them
        from .bunkers import WALL_FACE_M, wall_lines
        import shapely
        ext = near & np.isfinite(z)
        if ext.any():
            pts = shapely.points(np.c_[xs[ext], ys[ext]])
            d = np.min([shapely.distance(pts, L) for L in wall_lines(straight)], axis=0)
            keep = np.zeros_like(ext)
            keep[ext] = d >= WALL_FACE_M / unit_m
            ext = keep
    else:
        ext = near & rises
    if not ext.any():
        return mask, z
    z = z.copy()
    z[ext] = edge_z[ext]
    return mask | ext, z


def _ground(surface, poly, others, unit_m, bunker=None):
    """(xy, z) of the floor at the pile's open stretches (not along walls), the share on walls, and the
    outline's points along walls. ``bunker``: its three walls (core/bunkers), when known."""
    from .groundcheck import floor_along
    f = floor_along(surface, list(poly.exterior.coords), others or (), bunker=bunker)
    xy, z = steady_ground(f["xy"], f["z"], unit_m)
    return xy, z, f["walled"], f["all_xy"][f["wall"]]


# ---------------------------------------------------------------- hidden toe (under a tree)
HIDDEN_TOL_M = 0.30      # toe samples this close to a hidden-toe line are under the cover
COVER_GREEN = 0.12       # excess green (2G-R-B)/(R+G+B) above this: leaves
REPOSE = 1.0             # a pile can't rise faster than this (45°) from its toe: steeper is the cover
COVER_REACH_M = 0.5      # the cover found has to start this close to the hidden toe


def _lines(hidden):
    from shapely.geometry import LineString, MultiLineString
    ls = [LineString(h) for h in hidden or () if len(h) >= 2]
    return MultiLineString(ls) if ls else None


def _dist(lines, x, y) -> np.ndarray:
    import shapely
    return shapely.distance(shapely.points(np.c_[np.ravel(x), np.ravel(y)]), lines).reshape(np.shape(x))


def assume_hidden_toe(xy, z, hidden_mask):
    """Toe heights where the toe can't be seen: carried along the outline from the real toe either side."""
    z = z.copy()
    if hidden_mask.all() or not hidden_mask.any():
        return z
    seg = np.hypot(*np.diff(np.vstack([xy, xy[:1]]), axis=0).T)
    s = np.r_[0.0, np.cumsum(seg)[:-1]]
    real = ~hidden_mask
    z[hidden_mask] = np.interp(s[hidden_mask], s[real], z[real], period=float(seg.sum()))
    return z


def cover_mask(mask, dh, xs, ys, lines, cell, unit_m, rgb=None):
    """Cells inside the pile under cover (a tree) that starts at the hidden toe: leaves in the photo, or
    rising more steeply from the hidden toe than a pile can."""
    d = np.full(mask.shape, np.inf)
    d[mask] = _dist(lines, xs[mask], ys[mask])
    cand = mask & (dh > d * REPOSE + 0.3 / unit_m)
    if rgb is not None:
        f = rgb.astype(float)
        exg = (2 * f[..., 1] - f[..., 0] - f[..., 2]) / np.maximum(f.sum(-1), 1)
        cand |= mask & (ndimage.uniform_filter(exg, 3) > COVER_GREEN)
    cand |= mask & (d <= HIDDEN_TOL_M / unit_m)
    lab, n = ndimage.label(cand)
    if not n:
        return cand
    near = np.unique(lab[cand & (d <= COVER_REACH_M / unit_m + cell)])
    cov = np.isin(lab, near[near > 0])
    grow = max(1, int(round(0.3 / unit_m / cell)))
    return ndimage.binary_dilation(cov, iterations=grow) & mask


def harmonic_fill(known, unknown):
    """``known`` with the ``unknown`` cells filled smoothly from what is around them (Laplace: each one the
    mean of its four neighbours); cells outside both count as 0 (the toe, where the pile meets the ground)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import spsolve
    out = np.where(unknown, 0.0, np.nan_to_num(known))
    idx = -np.ones(unknown.shape, int)
    rr, cc = np.nonzero(unknown)
    n = len(rr)
    if not n:
        return out
    idx[rr, cc] = np.arange(n)
    R, C, V = [np.arange(n)], [np.arange(n)], [np.full(n, 4.0)]
    rhs = np.zeros(n)
    H, W = unknown.shape
    for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        r2, c2 = rr + dr, cc + dc
        inside = (r2 >= 0) & (r2 < H) & (c2 >= 0) & (c2 < W)
        r2c, c2c = np.clip(r2, 0, H - 1), np.clip(c2, 0, W - 1)
        j = np.where(inside, idx[r2c, c2c], -1)
        unk = j >= 0
        R.append(np.arange(n)[unk]); C.append(j[unk]); V.append(-np.ones(unk.sum()))
        rhs += np.where(inside & ~unk, out[r2c, c2c], 0.0)
    A = coo_matrix((np.concatenate(V), (np.concatenate(R), np.concatenate(C))), shape=(n, n)).tocsr()
    out[rr, cc] = spsolve(A, rhs)
    return out


def touches(poly, others, dist) -> bool:
    """The outline is within ``dist`` of (or overlaps) another pile's outline."""
    for o in others or ():
        try:
            g = clean_polygon(o)
        except Exception:  # noqa: BLE001
            continue
        if poly.distance(g) <= dist:
            return True
    return False


def compute_volume(surface: Surface, polygon, method: str = "tin",
                   fixed_elevation: float | None = None,
                   reference: Surface | None = None,
                   cell: float | None = None,
                   vertical_accuracy_m: float = 0.03,
                   keep_grids: bool = False, others=None, hidden=None, ortho=None, bunker=None):
    """Compute the volume of one pile.

    ``polygon``          sequence of (x, y) in the surface CRS.
    ``fixed_elevation``  CRS vertical units (used by method 'fixed').
    ``reference``        Surface used by method 'surface'.
    ``cell``             optional resampling cell (CRS units); default native.
    ``others``           the other piles' outlines: method 'ground' leaves their material out of the
                         ground, and 'auto' uses 'ground' for a pile touching one of them.
    ``hidden``           stretches of the outline where the toe is hidden (under a tree): lists of (x, y).
                         The toe there is assumed from the real toe either side, and the pile under the
                         cover from what can be seen of it, down to that toe.
    ``ortho``            the orthophoto (core/surface.Ortho), to find the leaves over a hidden toe.
    Returns VolumeResult (and VolumeGrids when keep_grids=True).
    """
    if method not in BASE_METHODS:
        raise ValueError(f"Unknown base method {method!r}")
    u = surface.unit_m
    poly = clean_polygon(polygon)
    res = VolumeResult(method=method)
    res.area_m2 = poly.area * u * u
    res.perimeter_m = poly.length * u

    cell = cell or surface.res
    pad = 4 * max(cell, surface.res)
    xmin, ymin, xmax, ymax = poly.bounds
    grid = surface.read((xmin - pad, ymin - pad, xmax + pad, ymax + pad), cell)
    mask = polygon_mask(poly, grid)
    if mask.sum() == 0:
        raise ValueError("The boundary is smaller than one surface cell")
    sb = surface.bounds
    if xmin < sb[0] or ymin < sb[1] or xmax > sb[2] or ymax > sb[3]:
        res.warnings.append("Boundary extends beyond the surface; uncovered area is excluded")

    z = grid.data
    void = mask & np.isnan(z)
    res.void_pct = 100.0 * void.sum() / mask.sum()
    if void.any():
        z = grid.filled()
        still = mask & np.isnan(z)
        mask = mask & ~still
    xs, ys = grid.mesh()

    # ---- toe profile --------------------------------------------------------
    toe_xy, toe_z, keep, rough_m = toe_profile(grid, poly, u)
    res.toe_samples = int(len(toe_z))
    res.toe_rejected = int((~keep).sum())
    res.toe_roughness_m = rough_m
    lines = _lines(hidden)
    hid = np.zeros(len(toe_z), bool)
    if lines is not None:
        hid = _dist(lines, toe_xy[:, 0], toe_xy[:, 1]) <= HIDDEN_TOL_M / u
        if hid.all() or (~hid & keep).sum() < 3:
            raise ValueError("Too little of the toe can be seen: mark less of it as hidden")
        toe_z = assume_hidden_toe(toe_xy[keep | hid], toe_z[keep | hid], hid[keep | hid])
        toe_xy, hid = toe_xy[keep | hid], hid[keep | hid]
        keep = np.ones(len(toe_z), bool)
    txy, tz = toe_xy[keep], toe_z[keep]
    ground = None
    if method == "auto":
        if touches(poly, others, TOUCH_M / u):
            method = "ground"
        else:
            # up against walls (a bunker) or a structure: the outline runs along their tops, not the ground
            ground = _ground(surface, poly, others, u, bunker)
            method = "ground" if (bunker or _bunker(ground[2])) else choose_base(txy, tz, u)
        res.method, res.auto = method, True
    if method == "ground":
        gxy, gz, walled, wall_xy = ground or _ground(surface, poly, others, u, bunker)
        if len(gz) < 3:
            raise ValueError("No ground around this pile to measure it from (pick another base)")
        txy, tz = gxy, gz
        if lines is not None and hid.any():      # (the ground under the tree is its leaves: the assumed toe)
            far = _dist(lines, txy[:, 0], txy[:, 1]) > (HIDDEN_TOL_M + 1.5) / u
            txy, tz = np.vstack([txy[far], toe_xy[hid]]), np.r_[tz[far], toe_z[hid]]

    # ---- straight down at the walls ----------------------------------------------
    walls_ = method == "ground" and (bool(bunker) or _bunker(walled))
    if walls_ and len(wall_xy):
        mask, z = _to_the_wall(mask, z, xs, ys, wall_xy, grid.cell, u, straight=bunker)

    # ---- base surface ---------------------------------------------------------
    base = np.full(z.shape, np.nan)
    px, py = xs[mask], ys[mask]
    sys_sigma_m = 0.0
    if walls_:
        # walls: the floor is only seen across the opening; carry it back under the pile from there
        b = np.empty(len(px))
        for i in range(0, len(px), 20000):
            d2 = (px[i:i + 20000, None] - txy[None, :, 0]) ** 2 + (py[i:i + 20000, None] - txy[None, :, 1]) ** 2
            w = 1.0 / (d2 + (cell * 0.5) ** 2) ** 1.5
            b[i:i + 20000] = (w * tz[None, :]).sum(1) / w.sum(1)
        base[mask] = b
    elif method in ("tin", "ground"):
        from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
        lin = LinearNDInterpolator(txy, tz)
        b = lin(px, py)
        bad = np.isnan(b)
        if bad.any():
            b[bad] = NearestNDInterpolator(txy, tz)(px[bad], py[bad])
        base[mask] = b
    elif method == "plane":
        cx, cy = txy[:, 0].mean(), txy[:, 1].mean()
        A = np.c_[txy[:, 0] - cx, txy[:, 1] - cy, np.ones(len(tz))]
        coef, *_ = np.linalg.lstsq(A, tz, rcond=None)
        base[mask] = coef[0] * (px - cx) + coef[1] * (py - cy) + coef[2]
    elif method == "median":
        base[mask] = float(np.median(tz))
    elif method == "mode":
        base[mask] = toe_mode(tz, u)
    elif method == "lowest":
        base[mask] = float(tz.min())
    elif method == "highest":
        base[mask] = float(tz.max())
    elif method == "fixed":
        if fixed_elevation is None or not np.isfinite(fixed_elevation):
            raise ValueError("Fixed base elevation is not set")
        base[mask] = float(fixed_elevation)
        sys_sigma_m = vertical_accuracy_m
    elif method == "surface":
        if reference is None:
            raise ValueError("No reference surface selected for this pile")
        b = reference.sample(px, py)
        if np.isnan(b).all():
            raise ValueError("The reference surface does not cover this pile")
        if np.isnan(b).any():
            frac = np.isnan(b).mean() * 100
            res.warnings.append(f"Reference surface missing under {frac:.1f}% of the pile (excluded)")
            keep_cells = ~np.isnan(b)
            mm = np.zeros_like(mask)
            mm[mask] = keep_cells
            mask = mm
            b = b[keep_cells]
        base[mask] = b
        sys_sigma_m = vertical_accuracy_m * math.sqrt(2.0)

    # ---- under cover at a hidden toe: the pile assumed from what can be seen of it ------------------
    if lines is not None and hid.any():
        dh0 = np.where(mask, z - base, np.nan)
        rgb = ortho.read_rgb(grid.bounds, z.shape) if ortho is not None else None
        cov = cover_mask(mask, np.nan_to_num(dh0, nan=-1e9), xs, ys, lines, grid.cell, u, rgb)
        if cov.any():
            fill = harmonic_fill(np.where(mask & ~cov, dh0, 0.0), cov)
            z = z.copy()
            z[cov] = base[cov] + fill[cov]
            res.assumed_m3 = float(np.clip(fill[cov], 0, None).sum() * grid.cell_area * u ** 3)
            res.assumed_area_m2 = float(cov.sum() * grid.cell_area * u * u)

    dh = np.full(z.shape, np.nan)
    dh[mask] = z[mask] - base[mask]
    v = dh[mask]
    ca = grid.cell_area
    res.cut_m3 = float(v[v > 0].sum() * ca * u ** 3)
    res.fill_m3 = float(-v[v < 0].sum() * ca * u ** 3)
    res.max_height_m = float(np.nanmax(v) * u) if v.size else 0.0
    above = v[v > 0]
    res.mean_height_m = float(above.mean() * u) if above.size else 0.0
    res.base_min = float(np.nanmin(base[mask]))
    res.base_max = float(np.nanmax(base[mask]))
    res.top_elev = float(np.nanmax(z[mask]))
    res.cell_m = grid.cell * u
    res.n_cells = int(mask.sum())

    n_eff = max(1.0, res.perimeter_m / 2.0)
    s_toe = res.toe_roughness_m if method in ("tin", "ground", "plane", "median", "mode", "lowest", "highest") else 0.0
    res.uncertainty_m3 = math.hypot(res.area_m2 * s_toe / math.sqrt(n_eff), res.area_m2 * sys_sigma_m)

    # ---- warnings -------------------------------------------------------------
    if res.void_pct > 5:
        res.warnings.append(f"{res.void_pct:.1f}% of the pile has no surface data (filled from neighbours)")
    if res.toe_samples and res.toe_rejected / res.toe_samples > 0.2:
        res.warnings.append(f"{res.toe_rejected} of {res.toe_samples} toe samples rejected as outliers - check the boundary")
    if res.cut_m3 > 0 and res.fill_m3 > 0.10 * res.cut_m3:
        res.warnings.append("Large volume below base: the boundary may cut across the pile or the pile sits in a hollow")
    if method in ("median", "mode", "lowest", "highest") and len(tz) >= 5:
        spread = float(np.percentile(tz, 90) - np.percentile(tz, 10)) * u
        if spread > LEVEL_SPREAD_M:
            res.warnings.append(f"The ground along the toe varies by {spread:.2f} m: a level base is too high on "
                                "one side and too low on the other - the best-fit plane or toe surface follows it")
    if res.toe_roughness_m > 0.25:
        res.warnings.append(f"Rough toe ({res.toe_roughness_m:.2f} m RMS): consider a different base method")

    if keep_grids:
        return res, VolumeGrids(grid=grid, base=base, dh=dh, mask=mask)
    return res


def ring_between(pts, i: int, j: int) -> list[int]:
    """The points of a closed outline from point i to point j (both included), going round the shorter way
    (by length along the outline; on a tie, the way with fewer points)."""
    n = len(pts)
    if n == 0:
        return []
    i, j = i % n, j % n
    if i == j:
        return [i]

    def walk(step):
        out, length, k = [i], 0.0, i
        while k != j:
            nk = (k + step) % n
            length += math.hypot(pts[nk][0] - pts[k][0], pts[nk][1] - pts[k][1])
            out.append(nk)
            k = nk
        return length, len(out), out

    fwd, back = walk(1), walk(-1)
    return min(fwd, back, key=lambda w: (round(w[0], 9), w[1]))[2]


def edit_points(coords, max_points: int = 60, max_area_change: float = 0.01) -> list[tuple[float, float]]:
    """A toe outline with few enough points to drag by hand. Detected outlines follow the ground cell by
    cell (hundreds of points, too close together to grab); this keeps the shape (the area changes by at
    most ``max_area_change``) with at most about ``max_points`` points."""
    pts = [(float(x), float(y)) for x, y in coords]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) <= max_points:
        return pts
    try:
        poly = Polygon(pts)
        if not poly.is_valid:
            poly = make_valid(poly)
            if poly.geom_type != "Polygon":
                poly = max(getattr(poly, "geoms", [poly]), key=lambda g: g.area)
        area = poly.area
        size = math.sqrt(max(area, 1e-9))
    except Exception:  # noqa: BLE001
        return pts
    best = pts
    tol = size * 0.002
    for _ in range(14):
        s = poly.simplify(tol, preserve_topology=True)
        if s.is_empty or s.geom_type != "Polygon" or abs(s.area - area) > max_area_change * area:
            break
        best = [(float(x), float(y)) for x, y in list(s.exterior.coords)[:-1]]
        if len(best) <= max_points:
            break
        tol *= 1.6
    return best if len(best) >= 3 else pts


EXTEND_REACH_M = 10.0      # a click this far past a pile's toe (or half its size, if more) still extends it


def extend_reach(coords, unit_m: float = 1.0) -> float:
    """How far outside a pile's toe (CRS units) a click still adds to it."""
    try:
        size = math.sqrt(max(Polygon(coords).area, 0.0))
    except Exception:  # noqa: BLE001
        size = 0.0
    return max(EXTEND_REACH_M / unit_m, 0.5 * size)


def extend_outline(coords, pt, reach: float | None = None):
    """A toe outline grown out to the point ``pt`` (a click on the ground the pile hasn't reached yet):
    the point goes in between the two neighbouring toe points where it adds the least to the outline's
    length, so the toe bulges out to it. None if ``pt`` is inside the pile already, further than
    ``reach`` from it, or can't be added without the outline crossing itself."""
    from shapely.geometry import Point
    pts = [(float(x), float(y)) for x, y in coords]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        return None
    p = (float(pt[0]), float(pt[1]))
    poly = Polygon(pts)
    q = Point(p)
    if poly.is_valid and poly.covers(q):
        return None
    if reach is not None and poly.exterior.distance(q) > reach:
        return None
    n = len(pts)

    def cost(k):
        a, b = pts[k], pts[(k + 1) % n]
        return math.dist(a, p) + math.dist(p, b) - math.dist(a, b)

    for k in sorted(range(n), key=cost)[:max(8, n // 4)]:
        out = pts[:k + 1] + [p] + pts[k + 1:]
        cand = Polygon(out)
        if cand.is_valid and cand.area > poly.area:
            return out
    return None


def outline_stretch(coords, a, b) -> list[tuple[float, float]]:
    """The stretch of the outline between the points nearest ``a`` and ``b`` (the shorter way round, the way a
    person marks the part of a toe a tree hides), as a line along it."""
    from shapely.geometry import LineString, Point
    poly = clean_polygon(coords)
    ring = LineString(poly.exterior.coords)
    L = ring.length
    sa, sb = ring.project(Point(a)), ring.project(Point(b))
    lo, hi = min(sa, sb), max(sa, sb)
    if hi - lo <= L / 2:
        ss = [lo] + [s for s in _vertex_s(ring) if lo < s < hi] + [hi]
    else:
        ss = [hi] + [s for s in _vertex_s(ring) if s > hi] + [L] + [s for s in _vertex_s(ring) if s < lo] + [lo]
    pts = [ring.interpolate(s % L if s != L else 0.0) for s in ss]
    out = [(float(p.x), float(p.y)) for p in pts]
    return [p for i, p in enumerate(out) if i == 0 or p != out[i - 1]]


def _vertex_s(ring) -> list[float]:
    cs = list(ring.coords)
    s, acc = [0.0], 0.0
    for p, q in zip(cs[:-1], cs[1:-1]):
        acc += math.hypot(q[0] - p[0], q[1] - p[1])
        s.append(acc)
    return s


def hidden_toe_after(old_hidden, coords, tol: float) -> list:
    """The hidden-toe stretches still on the outline once it has changed (both ends within ``tol`` of it)."""
    from shapely.geometry import LineString, Point
    if not old_hidden:
        return []
    ring = LineString(list(clean_polygon(coords).exterior.coords))
    return [h for h in old_hidden
            if len(h) >= 2 and all(ring.distance(Point(p)) <= tol for p in (h[0], h[-1]))]
