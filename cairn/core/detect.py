"""Automatic stockpile detection.

1. Read the DSM at a coarse cell (default 0.5 m).
2. Estimate the yard floor with a morphological opening whose window is wider
   than the widest pile (an opening removes bumps narrower than its window and
   reproduces planar slopes exactly).  If a DTM exists it is used instead.
3. Height above floor -> hysteresis threshold: seeds above ``min_height`` grow
   into connected cells above ``toe_height`` so the outline reaches the toe.
4. Every mound found is then classified, because trees, buildings, trucks and
   loaders are mounds too:

   * **Vertical sides** - a stockpile rises gradually from its toe (at the angle
     of repose, ~30-40 deg), so 1 m inside its outline it is well under 1 m
     tall. A building, vehicle, container or tree crown is at (nearly) full
     height right at its edge.
     Where the DSM has soft edges, the *steepness* of the sides tells the same
     story: piles cannot stand steeper than ~40 deg, walls are near vertical.
   * **Colour** (when an orthomosaic is available) - vegetation is green: green
     clearly above both red and blue. Gravel, stone, sand and soil are grey,
     tan or brown; painted equipment is not green-dominant either.
   Trees (with or without leaves) are caught by their sides as well: a crown
   sits on a trunk, so the surface jumps up at its edge.
   (Surface roughness is reported for information but not used: at the 0.5 m
   analysis grid it does not separate canopies from rough rip rap reliably.)
   * Long thin shapes (berms, haul-road windrows) are skipped.

5. Each kept region becomes a simplified polygon, slightly buffered to sit on
   the toe. Results are suggestions; the user reviews and edits every outline.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import numpy as np
from affine import Affine
from rasterio import features
from scipy import ndimage
from shapely.geometry import Point, Polygon, shape

from .surface import Surface

# classification thresholds (metres / index values)
EDGE_BAND_M = 1.0          # look this far inside the outline for vertical sides
EDGE_MIN_HEIGHT_M = 1.0    # ... a mound this tall at its edge has vertical sides
EDGE_RATIO = 0.35          # ... relative to its own height
STEEP_DEG = 55.0           # piles stand at <= ~40 deg; walls are near vertical
STEEP_FRACTION = 0.30      # share of the 2 m edge band steeper than STEEP_DEG
STEEP_MIN_HEIGHT_M = 1.5
TALL_RATIO = 1.2           # a pile is never taller than this times the radius of its footprint
                           # (material stands at <= ~45 deg); trees, poles and machines can be
GREEN_INDEX = 0.04         # mean (G-max(R,B))/(G+max(R,B)) above this = vegetation
GREEN_FRACTION = 0.5       # ... and at least this share of its pixels green

KIND_LABELS = {"pile": "stockpile", "structure": "building / equipment / tree",
               "vegetation": "trees / vegetation", "thin": "berm / windrow",
               "rough": "brush / trees / rubble", "ground": "rise in the ground"}


@dataclass
class Candidate:
    polygon: list
    kind: str                  # pile | structure | vegetation | thin
    reason: str = ""
    area_m2: float = 0.0
    height_m: float = 0.0
    edge_height_m: float = 0.0
    roughness_m: float = 0.0
    green: float | None = None
    metrics: dict = field(default_factory=dict)

    @property
    def is_pile(self) -> bool:
        return self.kind == "pile"


def _ortho_on_grid(ortho_path: str, g, crs) -> np.ndarray | None:
    """RGB of the orthomosaic resampled onto the detection grid (rows, cols, 3)
    as floats, NaN where there is no image. Uses the file's overviews."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.windows import from_bounds
    try:
        with rasterio.open(ortho_path) as src:
            if src.count < 3:
                return None
            ds = src if (crs is None or src.crs == crs) else WarpedVRT(src, crs=crs, resampling=Resampling.bilinear)
            try:
                rows, cols = g.data.shape
                x0, y0, x1, y1 = g.bounds
                win = from_bounds(x0, y0, x1, y1, ds.transform)
                idx = [1, 2, 3] + ([4] if ds.count >= 4 else [])
                arr = ds.read(idx, window=win, out_shape=(len(idx), rows, cols),
                              resampling=Resampling.average, boundless=True, fill_value=0).astype(np.float32)
            finally:
                if ds is not src:
                    ds.close()
    except Exception:
        return None
    rgb = np.moveaxis(arr[:3], 0, -1)
    empty = rgb.sum(axis=-1) <= 0
    if arr.shape[0] == 4:
        empty |= arr[3] <= 0
    rgb[empty] = np.nan
    return rgb


TEX_SUB = 4                # the photo is read at this many pixels per grid cell, each way, for its texture
TEX_SCORE = 4.0            # a cell this many spreads away from the pile's own colour/texture is not pile
TEX_FLOORS = (0.012, 0.012, 10.0, 0.025)   # smallest spreads: chroma r, chroma g, brightness (0-255), texture
TEX_SHADE = 0.75           # darker than this share of the pile's own brightness: in shadow
TEX_SHADE_RED = 0.16       # ... where the red share may drop this much (sky light) and it is the same material
TEX_SHADE_SMOOTH = 0.4     # ... but much smoother than the pile (under this share of its grain) is another material
TEX_LEARN_M = 8.0          # ... and within this far of the point clicked
TEX_LIT_PCT = 80           # the sunlit part of a pile: as bright as this percentile of it
TEX_TWO_MIN = 0.1          # two looks (sun and shadow) when each is at least this share of what is learnt from
TEX_INSET_M = 1.5          # the pile's own look is learnt this far inside its outline
SUN_EDGE_M = 1.0           # near the edge of a shadow worked out from the sun, brightness also decides (the
                           # surface is smoothed: an edge may be a little off)


def _ortho_texture(ortho_path: str, g, crs, sub: int = TEX_SUB) -> np.ndarray | None:
    """Per grid cell: colour (red and green share of the total), brightness and texture (how much the
    brightness varies inside the cell, relative to it), from the orthomosaic read ``sub`` times finer.
    (rows, cols, 4), NaN where there is no photo."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.windows import from_bounds
    rows, cols = g.data.shape
    try:
        with rasterio.open(ortho_path) as src:
            if src.count < 3:
                return None
            ds = src if (crs is None or src.crs == crs) else WarpedVRT(src, crs=crs, resampling=Resampling.bilinear)
            try:
                x0, y0, x1, y1 = g.bounds
                win = from_bounds(x0, y0, x1, y1, ds.transform)
                arr = ds.read([1, 2, 3], window=win, out_shape=(3, rows * sub, cols * sub),
                              resampling=Resampling.bilinear, boundless=True, fill_value=0).astype(np.float32)
            finally:
                if ds is not src:
                    ds.close()
    except Exception:  # noqa: BLE001
        return None
    a = arr.reshape(3, rows, sub, cols, sub)
    tot = a.sum(axis=0)                                    # (rows, sub, cols, sub)
    bright = tot / 3.0
    empty = (tot <= 0).mean(axis=(1, 3)) > 0.5
    s = tot.sum(axis=(1, 3)) + 1e-6
    out = np.empty((rows, cols, 4), np.float32)
    out[..., 0] = a[0].sum(axis=(1, 3)) / s
    out[..., 1] = a[1].sum(axis=(1, 3)) / s
    mb = bright.mean(axis=(1, 3))
    out[..., 2] = mb
    out[..., 3] = bright.std(axis=(1, 3)) / (mb + 10.0)
    out[empty] = np.nan
    return out


def _looks(f: np.ndarray, shaded: np.ndarray | None = None) -> list:
    """The pile's look (rows of _ortho_texture), split in two, sunlit and shaded, where a good part of it is
    clearly darker than the rest (or in the shadow worked out from the sun: ``shaded``, per row) and looks like
    the same material in shadow (not a darker material)."""
    b = f[:, 2]
    dark = b < TEX_SHADE * np.percentile(b, TEX_LIT_PCT) if shaded is None else shaded
    least = max(25, TEX_TWO_MIN * len(b))
    if dark.sum() >= least and (~dark).sum() >= least:
        lit, shaded = f[~dark], f[dark]
        if _look_score(np.median(shaded, axis=0)[None, None, :], lit, np.nan)[0, 0] <= TEX_SCORE / 2:
            return [lit, shaded]
    return [f]


def _look_score(tex: np.ndarray, f: np.ndarray, lit_b: float, sun: tuple | None = None) -> np.ndarray:
    """How far each cell is from one look of the pile (f, rows of _ortho_texture), in spreads. ``sun``: (in
    the shadow worked out from the sun, near its edge), when the sun is known: then a dark cell is excused as
    shadow only where there is shadow (or near its edge), never in full sun."""
    med = np.median(f, axis=0)
    spread = np.maximum(1.4826 * np.median(np.abs(f - med), axis=0), TEX_FLOORS)
    z = np.abs(tex - med) / spread
    score = np.max(z, axis=-1)
    # In shadow (a wall's, a neighbouring pile's, the pile's own) the same material is much darker and its red
    # share drops (lit by the blue sky), while its green share and its grain stay much the same. Shadowed cells
    # are judged on those; a darker, smoother or greener patch is still another material.
    shade = np.isfinite(tex[..., 2]) & (tex[..., 2] < TEX_SHADE * med[2])
    if sun is not None:
        shade = (shade & sun[1]) | (sun[0] & ~sun[1] & np.isfinite(tex[..., 2]))
    r_off = np.where(tex[..., 0] > med[0], tex[..., 0] - med[0], np.maximum(med[0] - tex[..., 0] - TEX_SHADE_RED, 0.0))
    smoother = (tex[..., 3] < TEX_SHADE_SMOOTH * med[3]) & (med[3] - tex[..., 3] > TEX_FLOORS[3])
    off_grain = np.where(smoother, TEX_SCORE + 1.0, 0.0)
    score = np.where(shade, np.maximum.reduce([r_off / spread[0], z[..., 1], off_grain]), score)
    if med[2] < TEX_SHADE * lit_b:
        # ... and the other way, for a look in shadow (all that could be learnt was in it): the part of the pile in
        # the sun is much brighter, with more red, the same green share and grain
        lit = np.isfinite(tex[..., 2]) & (tex[..., 2] > med[2] / TEX_SHADE)
        if sun is not None:
            lit = (lit & sun[1]) | (~sun[0] & ~sun[1] & np.isfinite(tex[..., 2]))
        r_up = np.where(tex[..., 0] < med[0], med[0] - tex[..., 0], np.maximum(tex[..., 0] - med[0] - TEX_SHADE_RED, 0.0))
        score = np.where(lit, np.maximum.reduce([r_up / spread[0], z[..., 1], off_grain]), score)
    return score


def texture_trim(out: np.ndarray, core: np.ndarray, tex: np.ndarray | None, cell_m: float,
                 keep_from: np.ndarray | None = None, learn_from: np.ndarray | None = None,
                 not_from: np.ndarray | None = None, light: tuple | None = None,
                 scores: dict | None = None) -> tuple[np.ndarray, float]:
    """A stockpile is one material: cells of the outline whose colour or texture is clearly not the
    pile's own (learnt from well inside it, never from cells in ``not_from``) are left out, and so is
    anything only joined to the pile through them. ``light``: (in shadow, how directly it faces the sun) per
    cell, when the sun is known (see sun.light). ``scores``: a dict given the score of every cell ("look": how
    many spreads it is from the pile's own look), when the photo could be read. Returns (outline mask, share of
    it left out)."""
    if tex is None or out.sum() < 20:
        return out, 0.0
    sun = None
    if light is not None:
        # (brightness is not corrected for how a slope faces the sun: on real surveys that made it worse)
        shade = light[0]
        r = _disk(max(1.0, SUN_EDGE_M / cell_m))
        edge = ndimage.binary_dilation(shade, structure=r) & ~ndimage.binary_erosion(shade, structure=r)
        sun = (shade, edge)
    inner = ndimage.distance_transform_edt(out) * cell_m >= TEX_INSET_M
    body = inner & core & np.isfinite(tex[..., 0])
    if not_from is not None:
        body &= ~not_from
    # the sunlit part of the pile (what of it is lit), to tell whether its look below was learnt in shadow
    lit_b = float(np.percentile(tex[body][:, 2], TEX_LIT_PCT)) if body.sum() >= 25 else np.nan
    if learn_from is not None and (body & learn_from).sum() >= 25 and body.sum() >= 25:
        # what was found may have run on onto something else (a ramp behind a wall): if the material around
        # the point clicked looks clearly different from the whole, the pile is what was clicked on
        loc, whole = tex[body & learn_from], tex[body]
        m_loc, m_all = np.median(loc, axis=0), np.median(whole, axis=0)
        sp = np.maximum(1.4826 * np.median(np.abs(loc - m_loc), axis=0), TEX_FLOORS)
        if np.max(np.abs(m_all - m_loc) / sp) > TEX_SCORE / 2:
            body = body & learn_from
    if body.sum() < 25:
        body = core & np.isfinite(tex[..., 0])
    if body.sum() < 25:
        return out, 0.0
    # One material, seen in the sun and (part of it) in shadow: up to two looks, and a cell is the pile's if it
    # matches either.
    score = None
    looks = _looks(tex[body]) if sun is None else \
        _looks(tex[body], np.where(sun[1][body], tex[body][:, 2] < TEX_SHADE * lit_b, sun[0][body]))
    for f in looks:
        sc = _look_score(tex, f, lit_b, sun)
        score = sc if score is None else np.fmin(score, sc)
    if scores is not None:
        scores["look"] = score
    other = out & np.isfinite(score) & (score > TEX_SCORE)
    other = ndimage.binary_opening(other, structure=_disk(max(1.0, 0.5 / cell_m)))
    if not other.any():
        return out, 0.0
    trimmed = out & ~other
    lab, n = ndimage.label(trimmed)
    seed = (keep_from if keep_from is not None else body) & trimmed
    keep = np.unique(lab[seed])
    keep = keep[keep > 0]
    if not keep.size:
        return out, 0.0
    trimmed = np.isin(lab, keep)
    left = 1.0 - trimmed.sum() / max(out.sum(), 1)
    if left > 0.6:                     # (most of it "different": the photo is no help here)
        return out, 0.0
    return trimmed, float(left)


def classify_region(h_m, zr_m, mask, cell_m, rgb=None, slope_deg=None, walls=None) -> tuple[str, str, dict]:
    """Decide whether one detected mound is a stockpile.

    h_m: height above floor (m) on the grid; zr_m: surface roughness residual
    (m); mask: the region; cell_m: grid cell (m); rgb: ortho on the grid;
    slope_deg: surface slope on the grid."""
    hv = h_m[mask]
    height = float(np.percentile(hv, 99)) if hv.size else 0.0
    dist_m = ndimage.distance_transform_edt(mask) * cell_m
    band = mask & (dist_m <= EDGE_BAND_M + 1e-6)
    band2 = mask & (dist_m <= 2 * EDGE_BAND_M + 1e-6)
    if walls is not None and walls.any():
        # a pile's side against a bunker wall is as tall as the pile there: that is the wall, not the pile
        by_wall = ndimage.distance_transform_edt(~walls) * cell_m <= SNAP_M + EDGE_BAND_M
        if (band & ~by_wall).sum() >= 8:
            band, band2 = band & ~by_wall, band2 & ~by_wall
    interior = mask & (dist_m > EDGE_BAND_M + 1e-6)
    edge_h = float(np.median(h_m[band])) if band.any() else 0.0
    steep = float(np.mean(slope_deg[band2] > STEEP_DEG)) if slope_deg is not None and band2.any() else 0.0
    rough = float(np.median(np.abs(zr_m[interior])) * 1.4826) if interior.sum() >= 8 else 0.0
    m = {"height_m": height, "edge_height_m": edge_h, "steep_frac": steep, "roughness_m": rough,
         "green": None, "green_frac": None}
    if rgb is not None:
        px = rgb[mask]
        px = px[~np.isnan(px).any(axis=1)]
        if len(px) >= 5:
            r, gch, b = px[:, 0], px[:, 1], px[:, 2]
            other = np.maximum(r, b)
            gi = (gch - other) / np.maximum(gch + other, 1.0)
            m["green"] = float(np.mean(gi))
            m["green_frac"] = float(np.mean(gi > GREEN_INDEX))
    if m["green"] is not None and m["green"] > GREEN_INDEX and m["green_frac"] >= GREEN_FRACTION:
        return "vegetation", f"green in the orthomosaic (index {m['green']:+.2f})", m
    if edge_h >= EDGE_MIN_HEIGHT_M and edge_h >= EDGE_RATIO * height:
        return "structure", f"vertical sides ({edge_h:.1f} m tall at its edge, {height:.1f} m overall)", m
    if steep >= STEEP_FRACTION and height >= STEEP_MIN_HEIGHT_M:
        return "structure", f"steep sides ({steep:.0%} of its edge steeper than {STEEP_DEG:.0f}°)", m
    radius = float(np.sqrt(mask.sum() * cell_m * cell_m / np.pi))
    if height >= STEEP_MIN_HEIGHT_M and height > TALL_RATIO * radius:
        return "structure", f"too tall for its footprint ({height:.1f} m tall, {2 * radius:.1f} m across)", m
    return "pile", "", m


# ----------------------------------------------------------------- is it a pile?
# Checked on the outline found, at a fixed fine grid, so the answer does not depend on how big an
# area was searched. Tuned on real aggregate yards (dozer-tracked piles among trucks, buildings,
# brush, rubble and rises along the roads):
#   * a pile's sides stand at its angle of repose: the median slope of the band inside its outline
#     is well above that of a rise in the ground;
#   * it has no near-vertical faces (vehicles, buildings and tree crowns do);
#   * it is smooth at the scale of a metre or two (brush, trees and rubble are not);
#   * it is not green in the orthomosaic.
CHECK_CELL_M = 0.25
CHECK_BAND_M = 3.0          # the band inside the outline where the sides are
SIDE_MIN_WALLED_DEG = 20.0  # ... against walls, the open side alone, at least this
SIDE_MIN_DEG = 12.0         # median slope of that band at least this
VERT_DEG = 60.0             # slopes above this are faces, not a pile's side
VERT_MAX = 0.06             # ... on no more than this share of the band,
VERT_AROUND = 0.5           # ... unless they are only on one side (a loader's face): on less than this share
                            #     of the directions around it
LUMP_M = 1.25               # roughness: departure from the middle of an opening and a closing this size
ROUGH_MAX_M = 0.045         # ... at most this (robust spread) inside the outline (piles ~0.01, brush 0.05+)
ROUGH_COLOUR_M = 0.02       # ... or this when the orthomosaic shows it in colour (brush), not grey (rip-rap)
COLOUR_SAT = 0.12           # colour: median saturation of the pixels above this (aggregate is ~0.05)
COLOUR_GREEN = 0.05         # ... or this share of it green for this survey (BRUSH_EXG above its own ground)
GREEN_SHARE = 0.5           # green pixels (G above R and B) at least this share ...
GREEN_EXCESS = 0.15         # ... and excess green (2G-R-B over brightness) at least this
# Whatever the camera makes of the colours: trees and brush that stand up off the ground (weeds on an old
# pile lie flat on it, and it is still a pile)
BRUSH_EXG = 0.08            # green: excess green (2G-R-B over R+G+B) this much above the survey's own (bare) ground
BRUSH_SHARE = 0.12          # ... on at least this share of the outline ...
BRUSH_UP_M = 0.75           # ... and green standing this far above the ground within BRUSH_REACH_M of it
BRUSH_REACH_M = 5.0
BRUSH_SLOPE = 1.0           # (standing: steeper than this, 45 degrees -- more than a pile's face -- off what is under it)
BRUSH_UP_SHARE = 0.03       # ... on at least this share of it
# A pile stands on the ground: one with higher ground on most sides of it is a bank or a slope
BANK_RING_M = (1.0, 6.0)    # (looked at this far outside the outline)
BANK_ABOVE_M = 1.0          # ... this far above the pile's foot ...
BANK_SHARE = 0.5            # ... on at least this share of that ring
# A long, narrow, low bank (a berm along a road or the edge of a yard) is not a stockpile
BERM_WIDTH_M = 14.0         # at most this wide (at its widest) ...
BERM_LONG = 3.0             # ... and at least this many times as long as it is wide ...
BERM_HEIGHT_M = 4.0         # ... and no taller than this


def pile_check(surface: Surface, polygon, ortho_path: str | None = None) -> tuple[str, str, dict]:
    """(kind, reason, metrics) for an outline: kind 'pile' or what it more likely is."""
    u = surface.unit_m
    poly = Polygon(polygon)
    if not poly.is_valid:
        poly = poly.buffer(0)
    met: dict = {}
    if poly.is_empty:
        return "pile", "", met
    pad = 4.0 / u
    x0, y0, x1, y1 = poly.bounds
    sx0, sy0, sx1, sy1 = surface.bounds
    b = (max(x0 - pad, sx0), max(y0 - pad, sy0), min(x1 + pad, sx1), min(y1 + pad, sy1))
    if b[2] <= b[0] or b[3] <= b[1]:
        return "pile", "", met
    cell = max(surface.res, CHECK_CELL_M / u)
    try:
        g = surface.read(b, cell)
    except Exception:  # noqa: BLE001
        return "pile", "", met
    z = g.data
    if z.size < 16:
        return "pile", "", met
    m = features.rasterize([poly], out_shape=z.shape, transform=g.transform).astype(bool)
    valid = ~np.isnan(z)
    if (m & valid).sum() < 16:
        return "pile", "", met
    cm = g.cell * u
    zf = np.where(valid, z, np.nanmedian(z[m & valid])) * u
    gy, gx = np.gradient(zf, cm)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    dist = ndimage.distance_transform_edt(m) * cm
    band = m & valid & (dist <= CHECK_BAND_M)
    inner = m & valid & (dist > 1.0)
    if not band.any():
        return "pile", "", met
    zmed = _median3(zf)
    faces = _walls_above(_wall_faces(zmed, valid, cm), zf, m & valid, cm)
    if faces.any():
        # a pile's sides against walls are the walls' faces: judge it by its open sides -- if it is heaped
        # up against them (a yard or a floor between buildings is not)
        d_face = ndimage.distance_transform_edt(~faces) * cm
        by_wall = d_face <= CHECK_BAND_M + WALL_INSET_M + 0.5
        rim_open = (ndimage.binary_dilation(m, iterations=2) & ~m) & valid & (d_face > 2.0)
        at_wall = m & valid & (d_face <= 1.0 + WALL_INSET_M)
        heaped = rim_open.sum() >= 8 and at_wall.sum() >= 8 and \
            float(np.median(zf[at_wall]) - np.median(zf[rim_open])) >= WALL_HEAPED_M
        if heaped and (band & ~by_wall).sum() >= 16:
            band = band & ~by_wall
            met["walled"] = True
        rim = ndimage.binary_dilation(m) & ~m
        met["walled_share"] = float(np.mean((ndimage.distance_transform_edt(~faces) * cm <= 1.0 + WALL_INSET_M)[rim]))
    k = max(3, int(round(LUMP_M / cm)) | 1)
    lumps = zf - 0.5 * (ndimage.grey_opening(zf, size=k) + ndimage.grey_closing(zf, size=k))
    rough = float(np.median(np.abs(lumps[inner])) * 1.4826) if inner.sum() >= 10 else 0.0
    side = float(np.median(slope[band]))
    vert = float(np.mean(slope[band] > VERT_DEG))
    around = 0.0
    if vert > VERT_MAX:
        rr, cc = np.nonzero(band)
        steep = slope[rr, cc] > VERT_DEG
        ang = np.arctan2(rr - rr.mean(), cc - cc.mean())
        sector = ((ang + np.pi) / (2 * np.pi) * 16).astype(int) % 16
        around = float(np.mean([steep[sector == k].mean() > 0.03 for k in range(16) if (sector == k).any()]))
    met.update(side_deg=side, vertical_share=vert, vertical_around=around, lumps_m=rough)
    colour = False
    if ortho_path and os.path.exists(ortho_path):
        rgb = _ortho_on_grid(ortho_path, g, surface.crs)
        if rgb is not None:
            px = rgb[m]
            px = px[~np.isnan(px).any(axis=1)]
            if len(px) >= 10:
                r_, g_, b_ = px[:, 0], px[:, 1], px[:, 2]
                lum = max(float(px.mean()), 1.0)
                met["green_share"] = float(np.mean(g_ > np.maximum(r_, b_)))
                met["green_excess"] = float(np.mean(2 * g_ - r_ - b_) / lum)
                mx, mn = px.max(axis=1), px.min(axis=1)
                met["saturation"] = float(np.median((mx - mn) / np.maximum(mx, 1.0)))
                exg = (2 * g_ - r_ - b_) / np.maximum(r_ + g_ + b_, 1.0) - _scene_green(ortho_path)
                met["green_here"] = float(np.mean(exg > BRUSH_EXG))
                colour = (met["saturation"] > COLOUR_SAT or met["green_share"] > 0.3
                          or met["green_here"] >= COLOUR_GREEN)
                if met["green_share"] >= GREEN_SHARE and met["green_excess"] >= GREEN_EXCESS:
                    return "vegetation", "green in the orthomosaic", met
    if vert > VERT_MAX and around >= VERT_AROUND:
        return "structure", f"near-vertical sides all round ({vert:.0%} of its edge steeper than {VERT_DEG:.0f}°)", met
    if rough > ROUGH_MAX_M or (colour and rough > ROUGH_COLOUR_M):
        return "rough", f"rough surface (bumps of {rough:.2f} m), like brush, trees or rubble", met
    if met.get("walled") and side < SIDE_MIN_WALLED_DEG:
        # judged by its open side alone: that must be a pile's face, at its angle of repose
        return "ground", f"its open side is too gentle for a pile ({side:.0f}°)", met
    if side < SIDE_MIN_DEG:
        return "ground", f"its sides are too gentle for a pile ({side:.0f}° where a pile's are 20° or more)", met
    kind, why, more = _context_check(surface, poly, ortho_path, bool(met.get("walled")))
    met.update(more)
    return kind, why, met


_SCENE_GREEN: dict = {}


def _scene_green(ortho_path: str) -> float:
    """The survey's typical excess green (mostly bare ground on a yard), read once from a small copy of
    the whole orthomosaic: what green is measured from, whatever the camera's colours."""
    try:
        key = (ortho_path, os.path.getmtime(ortho_path))
    except OSError:
        return 0.0
    if key not in _SCENE_GREEN:
        import rasterio
        from rasterio.enums import Resampling
        v = 0.0
        try:
            with rasterio.open(ortho_path) as src:
                if src.count >= 3:
                    f = max(1.0, max(src.width, src.height) / 800)
                    shp = (3, max(1, int(src.height / f)), max(1, int(src.width / f)))
                    a = src.read([1, 2, 3], out_shape=shp, resampling=Resampling.average).astype(np.float32)
                    tot = a.sum(axis=0)
                    ok = tot > 15
                    if ok.sum() > 100:
                        v = float(np.median(((2 * a[1] - a[0] - a[2]) / np.maximum(tot, 1.0))[ok]))
        except Exception:  # noqa: BLE001
            v = 0.0
        _SCENE_GREEN[key] = v
    return _SCENE_GREEN[key]


def _context_check(surface: Surface, poly: Polygon, ortho_path: str | None, walled: bool) -> tuple[str, str, dict]:
    """What is around and on an outline: higher ground on most sides (a bank), a long narrow low bank (a
    berm), green brush or trees standing up off the ground. ('pile', '', metrics) when none of them."""
    u = surface.unit_m
    met: dict = {}
    pad = (BANK_RING_M[1] + 1.0) / u
    x0, y0, x1, y1 = poly.bounds
    sx0, sy0, sx1, sy1 = surface.bounds
    b = (max(x0 - pad, sx0), max(y0 - pad, sy0), min(x1 + pad, sx1), min(y1 + pad, sy1))
    if b[2] <= b[0] or b[3] <= b[1]:
        return "pile", "", met
    try:
        g = surface.read(b, max(surface.res, CHECK_CELL_M / u))
    except Exception:  # noqa: BLE001
        return "pile", "", met
    z = g.data * u
    valid = ~np.isnan(z)
    m = features.rasterize([poly], out_shape=z.shape, transform=g.transform).astype(bool)
    inside = m & valid
    if inside.sum() < 16:
        return "pile", "", met
    cm = g.cell * u
    foot = float(np.percentile(z[inside], 5))
    height = float(np.percentile(z[inside], 99)) - foot
    out_d = ndimage.distance_transform_edt(~m) * cm
    ring = valid & ~m & (out_d >= BANK_RING_M[0]) & (out_d <= BANK_RING_M[1])
    if walled:
        # a bunker's walls (and whatever is heaped in the next bay) are not a bank: judged away from them
        faces = _wall_faces(_median3(np.where(valid, z, foot)), valid, cm)
        ring &= ndimage.distance_transform_edt(~faces) * cm > 2.0
    if ring.sum() >= 16:
        met["higher_around"] = float(np.mean(z[ring] > foot + BANK_ABOVE_M))
    width = 2.0 * float((ndimage.distance_transform_edt(m) * cm).max())        # (at its widest)
    met["width_m"] = width
    met["long"] = poly.area * u * u / max(width * width, 1e-6)
    if ortho_path and os.path.exists(ortho_path):
        rgb = _ortho_on_grid(ortho_path, g, surface.crs)
        if rgb is not None:
            exg = (2 * rgb[..., 1] - rgb[..., 0] - rgb[..., 2]) / np.maximum(rgb.sum(axis=-1), 1.0)
            green = np.nan_to_num(exg - _scene_green(ortho_path), nan=-1.0) > BRUSH_EXG
            # standing up: above what a surface no steeper than a pile's face (BRUSH_SLOPE) fits under it
            r = max(1, int(round(BRUSH_REACH_M / cm)))
            yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
            d = np.hypot(xx, yy) * cm
            zf = np.where(valid, z, np.nanmin(z))
            up = zf - ndimage.grey_opening(zf, footprint=d <= BRUSH_REACH_M, structure=-BRUSH_SLOPE * d)
            met["brush_green"] = float(np.mean(green[inside]))
            met["brush_standing"] = float(np.mean((green & (up > BRUSH_UP_M))[inside]))
            if met["brush_green"] >= BRUSH_SHARE and met["brush_standing"] >= BRUSH_UP_SHARE:
                return "vegetation", "trees or brush: green in the orthomosaic and standing up off the ground", met
    if met.get("higher_around", 0.0) >= BANK_SHARE:
        return "ground", (f"higher ground on most sides ({met['higher_around']:.0%} of its surroundings): a bank or "
                          "slope, not a pile on the ground"), met
    if width <= BERM_WIDTH_M and met["long"] >= BERM_LONG and height <= BERM_HEIGHT_M:
        return "ground", f"a long, narrow, low bank ({width:.0f} m wide, {height:.1f} m tall): a berm, not a stockpile", met
    return "pile", "", met


def _checked(surface: Surface, c: Candidate | None, ortho_path=None) -> Candidate | None:
    """The candidate, re-classified by pile_check when it was taken for a pile."""
    if c is None or c.kind != "pile":
        return c
    kind, why, met = pile_check(surface, c.polygon, ortho_path)
    c.metrics.update(met)
    if kind != "pile":
        c.kind, c.reason = kind, why
    return c


def detect_candidates(surface: Surface, ground: Surface | None = None,
                      cell_m: float = 0.5, min_height_m: float = 1.0, toe_height_m: float = 0.25,
                      min_area_m2: float = 30.0, max_width_m: float = 60.0,
                      max_area_m2: float = 40000.0, ortho_path: str | None = None,
                      progress=None) -> list[Candidate]:
    """Every mound found, each classified (see the module notes)."""
    u = surface.unit_m
    cell = max(cell_m / u, surface.res)
    g = surface.read(None, cell)
    if progress:
        progress(15)
    valid = ~np.isnan(g.data)
    if valid.sum() < 100:
        return []
    z = g.filled()
    z = np.where(np.isnan(z), np.nanmin(z), z)
    z = _median3(z)
    if ground is not None:
        xs, ys = g.mesh()
        floor = ground.sample(xs.ravel(), ys.ravel()).reshape(z.shape)
        floor = np.where(np.isnan(floor), z, floor)
    else:
        w = max(3, int(round((max_width_m / u) / g.cell)))
        floor = ndimage.grey_opening(z, size=(w, w))
        floor = ndimage.uniform_filter(floor, size=max(3, w // 6))
    if progress:
        progress(45)
    h = (z - floor) * u
    h[~valid] = 0.0
    cell_m_real = g.cell * u
    # roughness: departure from a median-smoothed surface (keeps planes, ridges
    # and edges, removes lumps such as tree crowns)
    zr = g.filled()
    zr = np.where(np.isnan(zr), z, zr)
    k = max(3, int(round(1.5 / cell_m_real)) | 1)
    zr = (zr - ndimage.median_filter(zr, size=k)) * u
    gy, gx = np.gradient(z * u, cell_m_real)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    rgb = _ortho_on_grid(ortho_path, g, surface.crs) if ortho_path and os.path.exists(ortho_path) else None
    if progress:
        progress(60)

    seeds = h > min_height_m
    grow = h > toe_height_m
    grow = ndimage.binary_opening(grow, iterations=1)
    lab, n = ndimage.label(grow)
    if n == 0:
        return []
    seeded = np.unique(lab[seeds & (lab > 0)])
    keep = np.isin(lab, seeded)
    lab, n = ndimage.label(keep)
    ca_m2 = g.cell_area * u * u
    sizes = ndimage.sum(np.ones_like(lab), lab, index=np.arange(1, n + 1)) * ca_m2
    edge_touch = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])).tolist())
    objs = ndimage.find_objects(lab)
    out: list[Candidate] = []
    for i in range(1, n + 1):
        if sizes[i - 1] < min_area_m2 or sizes[i - 1] > max_area_m2:
            continue
        if i in edge_touch:
            continue  # cut off by the edge of the survey, usually a wall or berm
        sl = objs[i - 1]
        pad = 3
        sl = tuple(slice(max(s.start - pad, 0), s.stop + pad) for s in sl)
        m = ndimage.binary_fill_holes(lab[sl] == i)
        tr = g.transform @ Affine.translation(sl[1].start, sl[0].start)
        polys = [shape(geom) for geom, val in features.shapes(m.astype(np.uint8), mask=m, transform=tr)
                 if val == 1]
        if not polys:
            continue
        p = max(polys, key=lambda q: q.area)
        p = Polygon(p.exterior)
        p = p.buffer(g.cell * 0.75, join_style=1).simplify(g.cell * 0.8, preserve_topology=True)
        if p.geom_type != "Polygon" or p.is_empty:
            continue
        coords = [(float(x), float(y)) for x, y in list(p.exterior.coords)[:-1]]
        area = float(sizes[i - 1])
        mrr = p.minimum_rotated_rectangle
        xx, yy = mrr.exterior.coords.xy
        sides = sorted([np.hypot(xx[k + 1] - xx[k], yy[k + 1] - yy[k]) for k in range(2)])
        if sides[0] > 0 and sides[1] / sides[0] > 8:
            out.append(Candidate(coords, "thin", "long and thin (berm or windrow)", area))
            continue
        kind, why, met = classify_region(h[sl], zr[sl], m, cell_m_real,
                                         rgb[sl] if rgb is not None else None, slope[sl])
        out.append(_checked(surface, Candidate(coords, kind, why, area, met["height_m"], met["edge_height_m"],
                                               met["roughness_m"], met["green"], met), ortho_path))
    if progress:
        progress(100)
    out.sort(key=lambda c: -c.area_m2)
    return out


def detect_stockpiles(surface: Surface, ground: Surface | None = None, ortho_path: str | None = None,
                      **kw) -> list[list[tuple[float, float]]]:
    """Outlines of the mounds classified as stockpiles."""
    return [c.polygon for c in detect_candidates(surface, ground, ortho_path=ortho_path, **kw) if c.is_pile]


# ================================================================ click / area
# Finding one pile from a click, or the piles in an area the user highlights.
#
# 1. Read a window around the click (or area) and estimate the yard floor in it
#    with a morphological opening the size of the window (it removes anything
#    narrower than the window and keeps planar slopes).
# 2. Height above the floor, lightly smoothed. Every peak starts a basin and a
#    watershed grows the basins down to the toe, so two piles that touch are
#    cut along the dip between them.
# 3. Basins are humps of the same pile when the dip (saddle) between them stays
#    well above the floor: at least MERGE_RATIO of the lower hump's height.
#    Piles pushed together touch near the floor; a lumpy pile's humps join
#    high up.
# 4. A pile that runs off the window is read again in a window twice as big.
#    Terrain that runs off every window (a bench, a quarry wall) is cut off
#    at the dip between it and the pile.
# 5. The outline is taken out over the gentle skirt to the true toe, so the
#    toe-TIN base sits on the floor.
CLICK_TOE_M = 0.15          # the pile starts where it is this far above the floor
SKIRT_M = 0.04              # ... and the outline goes out to where it is this far above it
SKIRT_REACH_M = 1.5         # ... but no further than this
CLICK_MIN_HEIGHT_M = 0.3    # lowest hump that counts as a peak
MERGE_RATIO = 0.5           # humps are one pile when the dip between them is above this share of the lower one
MERGE_MIN_M = 0.3           # ... and at least this far above the floor
MERGE_HIGH_RATIO = 0.25     # ... and above this share of the higher one (not a bump at its foot)
MERGE_WALL_SHARE = 0.6      # ... and never across a wall: this much of the line between them on a wall's face
MERGE_WALL_NEAR_M = 0.6     # ... (within this of the face)
WALL_FOLLOW_M = 25.0        # a wall's face is followed on along its line this far at most,
WALL_SIDE_M = 0.6           # ... while its top stands, this far to either side, ...
WALL_RIDGE_M = 0.2          # ... this much above both sides (or a step of WALL_FACE_M from one to the other)
TOE_SLOPE = 0.15            # going down a pile, its toe is where the slope eases below this (about 8.5 deg)
TOE_LOW = 0.35              # ... in its lowest part: below this share of its height
TOE_RISE_M = 0.2            # ... or where the ground starts to rise again
TOE_ON_GROUND_M = 0.25      # a toe this far above its pile's other toes, where the ground goes on this much
TOE_AHEAD_M = 3.0           # ... lower within this far past it, is on a bench part way down: it goes on down
TOE_GROUND_PCT = 25         # (the pile's other toes: the ground under the lowest quarter of them)
RISE_LOW = 0.5              # ... from below this share of its height
GROUND_RATIO = 0.05         # a rise less than this share of its radius tall (about 3 deg) ...
GROUND_MAX_M = 1.5          # ... and lower than this is only uneven ground, not a pile
TOE_REACH_M = 1.0           # the outline goes on past the toe points over the skirt, no further than this
OVERHANG_UP_M = 2.0         # a tree over the toe: leaves (green) standing at least this far up off the ground ...
OVERHANG_MIN_M2 = 1.0       # ... in a patch at least this big ...
OVERHANG_NEAR_M = 0.6       # ... within this of the outline, along it at least OVERHANG_MIN_LEN_M
OVERHANG_MIN_LEN_M = 1.0
OVERHANG_JOIN_M = 1.5       # (stretches this close together are one branch)
OVERHANG_GROUND_M = 0.3     # the assumed toe runs straight between points either side this near the ground ...
OVERHANG_REACH_M = 4.0      # ... within this past the leaves
OVERHANG_MAX_SHARE = 0.4    # ... and over no more than this share of the outline
BREAK_FLAT_DEG = 12.0       # the toe: flat ground (gentler than this) around the edge is not pile ...
BREAK_FACE_DEG = 20.0       # ... below a steep face (at least this) ...
BREAK_LOOK = 2.5            # ... where the photo shows another material (this many spreads from the pile's look) ...
BREAK_LOW_M = 0.5           # ... where it is this low above the ground (or BREAK_LOW_SHARE of the pile's height)
BREAK_LOW_SHARE = 0.15
BREAK_MAX_M = 4.0           # ... within this of it
BREAK_SMOOTH_M = 0.6        # (slopes judged over about this length)
CLOSER_GROW = 1.4          # looking closer: a wider window's answer is taken if at most this much bigger
SEARCH_CLOSER_MIN_H_M = 2.5  # Find piles over an area: a pile found by looking closer is at least this tall
GRID_CELLS = 500            # analysis grid: about this many cells across the window
FITS_GROUND = 0.9           # an outline fits the ground when ground_fit gives at least this
WHOLE_FIT = 0.95            # the pile found first is whole (no wider look is taken instead) when it fits this well
FLAT_INSIDE_W = 10.0        # an outline's fit to the ground loses this much for each share of its inside on the ground
FLAT_INSIDE_TOL = 0.01      # ... past this share
FIT_BETTER = 0.15           # another reading of a pile is taken where its outline fits the ground this much better
SPLIT_RATIO = 0.8           # a pile whose outline does not fit the ground: the reading with humps joined only this high
SPLIT_WALLED = 0.1          # ... (not against walls: there its toe is up on them, as it should be)
OPEN_PILE = 1.5             # wider windows: the floor is an opening at least this many times the pile's width (+5 m)


class NoPileHere(ValueError):
    """There is no pile under the click (the message says why)."""


@dataclass
class _Seg:
    g: object                  # Grid of the window
    unit_m: float
    z: np.ndarray              # surface, median-filtered (CRS units)
    valid: np.ndarray
    h: np.ndarray              # height above the local floor (m)
    hs: np.ndarray             # the same, smoothed (peaks and saddles)
    lab: np.ndarray            # watershed basins, 0 = floor
    n: int
    pk: np.ndarray             # peak height of each basin (index = basin)
    pairs: list                # (saddle m, basin a, basin b), highest saddle first
    edge: set                  # basins that run off the window where the survey goes on
    open_m: float = 0.0        # width of the opening that found the floor (m)
    ends: np.ndarray | None = None   # border cells where the survey itself ends
    walled: dict = field(default_factory=dict)   # (basin a, basin b) -> (cells of the line between them on a
                                                 # wall's face, all its cells), for basins that touch a wall

    @property
    def cell_m(self) -> float:
        return self.g.cell * self.unit_m

    def rc(self, x, y):
        r, c = self.g.rowcol(x, y)
        return int(np.floor(r)), int(np.floor(c))

    def xy(self, r, c):
        t = self.g.transform
        return t.c + t.a * (c + 0.5) + t.b * (r + 0.5), t.f + t.d * (c + 0.5) + t.e * (r + 0.5)


def _lower_plane(z: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """A plane under the floor of the window (fitted to its lowest cells), so the opening below
    works on a level surface: near the window's edges an opening cannot follow a slope."""
    rows, cols = z.shape
    step = max(1, int(np.sqrt(rows * cols / 20000)))
    rr, cc = np.mgrid[0:rows:step, 0:cols:step]
    ok = valid[rr, cc]
    if ok.sum() < 10:
        return np.full(z.shape, float(np.nanmin(z)))
    a = np.c_[np.ones(ok.sum()), cc[ok], rr[ok]].astype(float)
    b = z[rr, cc][ok]
    keep = np.ones(len(b), bool)
    coef = np.zeros(3)
    for _ in range(5):
        coef = np.linalg.lstsq(a[keep], b[keep], rcond=None)[0]
        res = b - a @ coef
        keep = res <= np.percentile(res[keep], 60)
        if keep.sum() < 10:
            break
    return _plane(coef, rows, cols)


def _plane(coef, rows: int, cols: int) -> np.ndarray:
    """coef[0] + coef[1] * column + coef[2] * row over a (rows, cols) grid."""
    return (coef[0] + coef[1] * np.arange(cols)[None, :]) + coef[2] * np.arange(rows)[:, None]


def _median3(a: np.ndarray) -> np.ndarray:
    """ndimage.median_filter(a, size=3), the same to the bit (a sorting network on the nine neighbours: the
    median filter is the slowest step of finding a pile, and this is about twice as fast)."""
    rows, cols = a.shape
    p = np.pad(a, 1, mode="symmetric")                     # (scipy's "reflect")
    v = [p[i:i + rows, j:j + cols] for i in range(3) for j in range(3)]
    for i, j in ((1, 2), (4, 5), (7, 8), (0, 1), (3, 4), (6, 7), (1, 2), (4, 5), (7, 8),
                 (0, 3), (5, 8), (4, 7), (3, 6), (1, 4), (2, 5), (4, 7), (4, 2), (6, 4), (4, 2)):
        v[i], v[j] = np.minimum(v[i], v[j]), np.maximum(v[i], v[j])
    return v[4]


def _ascent(hs: np.ndarray, land: np.ndarray) -> np.ndarray:
    """For every cell, the flat index of the peak reached by always stepping to the steepest
    higher neighbour (itself for a peak and for cells off the land)."""
    rows, cols = hs.shape
    idx = np.arange(rows * cols).reshape(rows, cols)
    hp = np.pad(np.where(land, hs, -np.inf), 1, constant_values=-np.inf)
    ip = np.pad(idx, 1, constant_values=0)
    best = idx.copy()
    gain = np.zeros(hs.shape)
    g = np.empty(hs.shape)
    better = np.empty(hs.shape, bool)
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr == 0 and dc == 0:
                continue
            np.subtract(hp[1 + dr:1 + dr + rows, 1 + dc:1 + dc + cols], hs, out=g)
            if dr and dc:
                np.divide(g, 1.4142, out=g)
            np.greater(g, gain, out=better)
            np.copyto(gain, g, where=better)
            np.copyto(best, ip[1 + dr:1 + dr + rows, 1 + dc:1 + dc + cols], where=better)
    ptr = np.where(land, best, idx).ravel()
    for _ in range(64):                    # pointer jumping: each pass doubles how far a cell has climbed
        nxt = ptr[ptr]
        if np.array_equal(nxt, ptr):
            break
        ptr = nxt
    return ptr.reshape(rows, cols)


OPEN_MAX_M = 150.0          # the floor's opening is never wider than this
COARSE_PILE_M = 60.0        # box searches: piles are found on a floor this wide too (a little wider than the widest pile)


WALL_FACE_DEG = 62.0        # steeper than any pile's side: a wall's face (concrete bunker, retaining wall)
WALL_FACE_M = 0.8           # ... dropping at least this much within a metre
WALL_WINDOW_M = 4.0         # ... judged straight over this length around each point:
WALL_MIN_LEN_M = 2.5        # ... running at least this far in it
WALL_MAX_SPREAD_M = 0.35    # ... and this thin (spread across the line)


SNAP_M = 1.5                # an outline this close to a wall's face is taken to run along it
WALL_INSET_M = 0.3          # ... this far inside the face, on the pile
WALL_ABOVE_M = 0.3          # a wall's face stands at least this far above the pile beside it
SPUR_M = 1.0                # against walls, strips narrower than twice this are not part of the pile
WALL_HEAPED_M = 1.0         # ... and a pile against walls stands this far above its open side's ground there


def wall_snap(out: np.ndarray, core: np.ndarray, faces: np.ndarray, cell_m: float,
              land: np.ndarray | None = None, zm: np.ndarray | None = None,
              seed_near: np.ndarray | None = None) -> np.ndarray:
    """Outline against walls: where a wall's face is within SNAP_M of the outline, the outline runs along it,
    WALL_INSET_M inside the face so every point is on the pile (the gap is filled), and nothing past the face
    belongs to it (cut off). The volume is measured straight down at the face (see volumes)."""
    if not faces.any() or not out.any():
        return out
    if zm is not None:
        faces = _walls_above(faces, zm, out, cell_m)
        if not faces.any():
            return out
    near_face = ndimage.distance_transform_edt(~faces) * cell_m <= SNAP_M
    near_out = ndimage.distance_transform_edt(~out) * cell_m <= SNAP_M
    gap = near_out & near_face
    if land is not None:
        gap &= land                     # only material between the outline and the wall (not the yard round its end)
    grown = (out | gap) & ~faces
    lab, n = ndimage.label(grown)
    keep = np.unique(lab[core & grown])
    if seed_near is not None and len(keep[keep > 0]) > 1:
        # it ran on over a wall: the pile is the side that was clicked
        mine = np.unique(lab[seed_near & grown])
        mine = mine[mine > 0]
        if mine.size:
            keep = mine
    keep = keep[keep > 0]
    if not keep.size:
        return out
    snapped = ndimage.binary_fill_holes(np.isin(lab, keep))
    # the outline's points sit on the pile just inside the face, never on the wall's top or its edge
    inset = ndimage.distance_transform_edt(~faces) * cell_m > WALL_INSET_M
    snapped = snapped & inset
    lab, n = ndimage.label(snapped)
    if n > 1:
        keep = np.unique(lab[core & snapped])
        keep = keep[keep > 0]
        snapped = np.isin(lab, keep) if keep.size else snapped
    if snapped.sum() < 0.5 * out.sum():
        return out
    return snapped


def _walls_above(faces: np.ndarray, zm: np.ndarray, region: np.ndarray, cell_m: float) -> np.ndarray:
    """The faces that stand above the region beside them: walls the pile is pushed against (or with higher
    ground behind). A steep face the region itself stands on top of (a loader's cut, a pile's own edge) is not."""
    if not faces.any() or not region.any():
        return np.zeros_like(faces)
    dist, (ri, ci) = ndimage.distance_transform_edt(~region, return_indices=True)
    near = faces & (dist * cell_m <= SNAP_M + 0.5)
    k = max(1, int(round(0.6 / cell_m)))
    top = ndimage.maximum_filter(np.where(faces, zm, -np.inf), size=2 * k + 1)
    above = near & (top >= zm[ri, ci] + WALL_ABOVE_M)
    if not above.any():
        return above
    # a whole stretch of face, not scattered cells
    lab, n = ndimage.label(faces, structure=np.ones((3, 3)))
    share = ndimage.mean(above, lab, index=np.arange(1, n + 1))
    good = np.zeros(n + 1, bool)
    good[1:] = np.asarray(share) >= 0.3
    return faces & good[lab] & (ndimage.distance_transform_edt(~above) * cell_m <= 2.0)


def _wall_faces(zm: np.ndarray, valid: np.ndarray, cell_m: float) -> np.ndarray:
    """Cells on the vertical face of a wall. A pile pushed against a wall, with higher ground (a ramp, a
    bench) behind it, must not run on over the wall: the face is a line nothing climbs across."""
    gy, gx = np.gradient(zm, cell_m)
    steep = np.hypot(gx, gy) > np.tan(np.radians(WALL_FACE_DEG))
    k = max(1, int(round(0.5 / cell_m)))
    drop = ndimage.maximum_filter(zm, size=2 * k + 1) - ndimage.minimum_filter(zm, size=2 * k + 1)
    face = steep & (drop > WALL_FACE_M) & valid
    if not face.any():
        return face
    # A wall is straight and thin, though walls meet at corners (a bunker's U): judge each stretch of face
    # over a few metres around it. A loader's face on a pile is curved or short and is left out.
    w = max(5, int(round(WALL_WINDOW_M / cell_m)) | 1)
    F = face.astype(np.float64)
    rows, cols = face.shape
    Y, X = np.mgrid[0:rows, 0:cols].astype(np.float64)
    n = ndimage.uniform_filter(F, w, mode="constant")
    ok = face & (n * w * w >= 3)
    nn = np.where(ok, n, 1.0)
    mx = ndimage.uniform_filter(F * X, w, mode="constant") / nn
    my = ndimage.uniform_filter(F * Y, w, mode="constant") / nn
    a = ndimage.uniform_filter(F * X * X, w, mode="constant") / nn - mx * mx
    c = ndimage.uniform_filter(F * Y * Y, w, mode="constant") / nn - my * my
    b = ndimage.uniform_filter(F * X * Y, w, mode="constant") / nn - mx * my
    half, root = (a + c) / 2, np.sqrt(np.maximum(((a - c) / 2) ** 2 + b * b, 0.0))
    major = np.sqrt(np.maximum(half + root, 0.0)) * cell_m
    minor = np.sqrt(np.maximum(half - root, 0.0)) * cell_m
    line = ok & (major * 3.46 >= WALL_MIN_LEN_M) & (minor <= WALL_MAX_SPREAD_M)
    if not line.any():
        return line
    # the corners between straight stretches belong to the walls too
    near_line = ndimage.distance_transform_edt(~line) * cell_m <= 0.5 * WALL_WINDOW_M
    return ndimage.binary_dilation(face & near_line)


def _segment(surface: Surface, bounds, cell: float, toe_m: float, min_h_m: float,
             open_m: float | None = None) -> _Seg | None:
    """Basins of everything standing on the floor of ``bounds``. The floor is a grey opening
    ``open_m`` wide (default: most of the window); it must be wider than the widest pile."""
    u = surface.unit_m
    g = surface.read(bounds, cell)
    valid = ~np.isnan(g.data)
    if valid.sum() < 50:
        return None
    z = _median3(g.filled())
    rows, cols = z.shape
    cell_m = g.cell * u
    plane = _lower_plane(z, valid)
    w_m = min(open_m if open_m else 0.8 * min(rows, cols) * cell_m, OPEN_MAX_M)
    w = max(3, min(int(0.8 * min(rows, cols)), int(w_m / cell_m)))
    floor = ndimage.grey_opening(z - plane, size=(w, w), mode="nearest")
    k = max(1, int(round(1.0 / cell_m)))
    if k > 1:
        floor = ndimage.uniform_filter(floor, size=k, mode="nearest")
    h = np.clip((z - plane - floor) * u, 0.0, None)
    h[~valid] = 0.0
    hs = ndimage.gaussian_filter(h, max(0.3 / cell_m, 0.5))
    hs[~valid] = 0.0
    land = (h > toe_m) & valid
    # every land cell belongs to the top it climbs to; tops lower than min_h_m (bumps in the floor)
    # count for nothing. A flat or rough top has many small tops: they are joined below.
    top = _ascent(hs, land)
    flat_idx = np.arange(top.size).reshape(top.shape)
    peaks = (top == flat_idx) & land & (hs >= min_h_m)
    markers, n = ndimage.label(peaks, structure=np.ones((3, 3)))
    if n == 0:
        lab = np.zeros(z.shape, np.int32)
        return _Seg(g, u, z, valid, h, hs, lab, 0, np.zeros(1), [], set(), w * cell_m)
    lab = markers.ravel()[top.ravel()].reshape(z.shape).astype(np.int32)
    lab[~land] = 0
    idx = np.arange(1, n + 1)
    pk = np.zeros(n + 1)
    pk[1:] = ndimage.maximum(hs, lab, index=idx)
    # saddles: the highest point on the line where two basins meet
    best: dict = {}
    for a, b, va, vb in ((lab[:, :-1], lab[:, 1:], hs[:, :-1], hs[:, 1:]),
                         (lab[:-1, :], lab[1:, :], hs[:-1, :], hs[1:, :]),
                         (lab[:-1, :-1], lab[1:, 1:], hs[:-1, :-1], hs[1:, 1:]),
                         (lab[:-1, 1:], lab[1:, :-1], hs[:-1, 1:], hs[1:, :-1])):
        m = (a != b) & (a > 0) & (b > 0)
        if not m.any():
            continue
        la, lb = a[m].astype(np.int64), b[m].astype(np.int64)
        key = np.minimum(la, lb) * (n + 1) + np.maximum(la, lb)
        sv = np.minimum(va[m], vb[m])
        uk, inv = np.unique(key, return_inverse=True)
        mx = np.full(len(uk), -np.inf)
        np.maximum.at(mx, inv, sv)
        for kk, vv in zip(uk.tolist(), mx.tolist()):
            if vv > best.get(kk, -np.inf):
                best[kk] = vv
    pairs = sorted(((v, kk // (n + 1), kk % (n + 1)) for kk, v in best.items()), reverse=True)
    # basins that reach the window's border, where the survey carries on beyond it
    x0, y0, x1, y1 = bounds
    gx0, gy0, gx1, gy1 = g.bounds
    tol = 1.5 * g.cell
    sides = []
    ends = np.zeros(z.shape, bool)
    for goes_on, sl in ((gy1 >= y1 - tol, np.s_[0, :]), (gy0 <= y0 + tol, np.s_[-1, :]),
                        (gx0 <= x0 + tol, np.s_[:, 0]), (gx1 >= x1 - tol, np.s_[:, -1])):
        if goes_on:
            sides.append(lab[sl])
        else:
            ends[sl] = True
    edge = set(np.unique(np.concatenate(sides)).tolist()) - {0} if sides else set()
    return _Seg(g, u, z, valid, h, hs, lab, n, pk, pairs, edge, w * cell_m, ends,
                _walled_pairs(lab, n, _wall_faces(z * u, valid, cell_m), cell_m, np.where(valid, g.filled(), z) * u))


def _walls_on(zm: np.ndarray, faces: np.ndarray, cell_m: float) -> np.ndarray:
    """Walls carry on straight past where their face can be seen: where the bunker beside one is filled almost
    to its top, all that shows of it is a ridge (its top, a little above both sides). Each straight stretch of
    face is followed on along its line while a ridge or a step is still there. Returns the cells added."""
    out = np.zeros_like(faces)
    rows, cols = faces.shape
    lab, n = ndimage.label(faces, structure=np.ones((3, 3)))
    step = 1.0
    side = max(2, int(round(WALL_SIDE_M / cell_m)))
    wob = max(1, int(round(0.3 / cell_m)))

    def at(q):
        r_, c_ = int(round(q[0])), int(round(q[1]))
        return float(zm[r_, c_]) if 0 <= r_ < rows and 0 <= c_ < cols else np.nan
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        if sl is None:
            continue
        rr, cc = np.nonzero(lab[sl] == i)
        if len(rr) < 3:
            continue
        rr = rr + sl[0].start
        cc = cc + sl[1].start
        pts = np.c_[rr, cc].astype(float)
        mid = pts.mean(axis=0)
        w, v = np.linalg.eigh(np.cov((pts - mid).T))
        d = v[:, 1]                                     # along the wall
        length = np.ptp((pts - mid) @ d) * cell_m
        if length < WALL_MIN_LEN_M or np.sqrt(max(w[0], 0.0)) * cell_m > WALL_MAX_SPREAD_M:
            continue
        nrm = np.array([-d[1], d[0]])                    # across it
        t = (pts - mid) @ d
        for sign, t0 in ((1, t.max()), (-1, t.min())):
            miss = 0
            for k in range(1, int(WALL_FOLLOW_M / cell_m)):
                p = mid + d * (t0 + sign * k * step)
                # the ridge's top, within a little of the line; and the ground on either side of it
                across = [p + nrm * j for j in range(-wob, wob + 1)]
                tops = [at(a) for a in across]
                if not np.isfinite(tops).any():
                    break
                j = int(np.nanargmax(tops))
                c = across[j]
                ztop, za, zb = tops[j], at(c - nrm * side), at(c + nrm * side)
                if not (np.isfinite(za) and np.isfinite(zb)):
                    break
                ridge = ztop - max(za, zb) >= WALL_RIDGE_M
                stepped = abs(za - zb) >= WALL_FACE_M and ztop >= max(za, zb) - 0.05
                if ridge or stepped:
                    miss = 0
                    out[int(round(c[0])), int(round(c[1]))] = True
                else:
                    miss += 1
                    if miss * cell_m > 0.5:
                        break
    return ndimage.binary_dilation(out) & ~faces if out.any() else out


def _walled_pairs(lab: np.ndarray, n: int, faces: np.ndarray, cell_m: float, zm: np.ndarray) -> dict:
    """For each pair of basins that touch: (how much of the line between them runs along a wall's face, how
    long it is), when either touches a wall at all. Two bunkers side by side, filled to the top of the wall
    between them, are two piles, not one."""
    if not faces.any():
        return {}
    faces = faces | _walls_on(zm, faces, cell_m)
    near = ndimage.distance_transform_edt(~faces) * cell_m <= MERGE_WALL_NEAR_M
    keys, on = [], []
    for a, b, na, nb in ((lab[:, :-1], lab[:, 1:], near[:, :-1], near[:, 1:]),
                         (lab[:-1, :], lab[1:, :], near[:-1, :], near[1:, :])):
        m = (a != b) & (a > 0) & (b > 0)
        if m.any():
            la, lb = a[m].astype(np.int64), b[m].astype(np.int64)
            keys.append(np.minimum(la, lb) * (n + 1) + np.maximum(la, lb))
            on.append((na | nb)[m])
    if not keys:
        return {}
    uk, inv = np.unique(np.concatenate(keys), return_inverse=True)
    on_n = np.bincount(inv, weights=np.concatenate(on).astype(float))
    tot = np.bincount(inv)
    by = {(int(k // (n + 1)), int(k % (n + 1))): (float(o), int(t)) for k, o, t in zip(uk, on_n, tot)}
    walled = {a for (a, b), (o, _t) in by.items() if o > 0} | {b for (a, b), (o, _t) in by.items() if o > 0}
    return {k: v for k, v in by.items() if k[0] in walled or k[1] in walled}


def _groups(seg: _Seg, frozen=frozenset(), ratio=MERGE_RATIO, min_saddle=MERGE_MIN_M) -> np.ndarray:
    """Join basins that are humps of one pile. Returns basin -> group (0 = floor).
    Basins in ``frozen`` are never joined to basins outside it."""
    parent = list(range(seg.n + 1))
    top = list(seg.pk)
    stuck = [i in frozen for i in range(seg.n + 1)]
    # groups beside a wall: group -> {group it touches: [how much of the line between them runs along a wall's
    # face, how long it is]}, kept up to date as groups are joined (the line between two groups is all of it)
    between: dict = {}
    for (a, b), (o, n) in seg.walled.items():
        if a != b:
            for x, y in ((a, b), (b, a)):
                e = between.setdefault(x, {}).setdefault(y, [0.0, 0])
                e[0] += o
                e[1] += n

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for s, a, b in seg.pairs:                       # highest saddle first
        ra, rb = find(a), find(b)
        if ra == rb or s < min_saddle or s < ratio * min(top[ra], top[rb]):
            continue
        if s < MERGE_HIGH_RATIO * max(top[ra], top[rb]):
            continue                                # a bump in the ground at the foot of a pile
        if frozen and stuck[ra] != stuck[rb]:
            continue
        line = between.get(ra, {}).get(rb)
        if line is not None and line[1] > 0 and line[0] >= MERGE_WALL_SHARE * line[1]:
            continue                                # a wall between them: two bunkers, two piles
        parent[rb] = ra
        nb = between.pop(rb, None)
        if nb:
            na = between.setdefault(ra, {})
            na.pop(rb, None)
            for c, (o, n) in nb.items():
                if c == ra:
                    continue
                e = na.setdefault(c, [0.0, 0])
                e[0] += o
                e[1] += n
                nc = between[c]
                nc.pop(rb, None)
                nc[ra] = e
        top[ra] = max(top[ra], top[rb])
        stuck[ra] = stuck[ra] or stuck[rb]
    return np.array([find(i) for i in range(seg.n + 1)], np.int64)


def _wall_between(walled: dict, find, ra: int, rb: int) -> bool:
    """Is the line between two groups of basins mostly a wall's face? (Judged along all of it: a wall the
    material is heaped to the top of on one side shows no face there, though it does further along.)"""
    on = tot = 0
    for (a, b), (o, t) in walled.items():
        fa, fb = find(a), find(b)
        if (fa == ra and fb == rb) or (fa == rb and fb == ra):
            on += o
            tot += t
    return tot > 0 and on >= MERGE_WALL_SHARE * tot


def _width_m(seg: _Seg, root: np.ndarray, gid: int) -> float:
    """Width of a group: the diameter of the widest circle that fits inside it."""
    members = root == gid
    members[0] = False
    full = members[seg.lab]
    objs = ndimage.find_objects(full.astype(np.int32))
    if not objs or objs[0] is None:
        return 0.0
    sub = np.pad(full[objs[0]], 1)
    return 2.0 * float(ndimage.distance_transform_edt(sub).max()) * seg.cell_m


def _disk(r_cells: float) -> np.ndarray:
    r = max(1, int(round(r_cells)))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return (xx * xx + yy * yy) <= r * r + 0.5


def _peaks(seg: _Seg, members: np.ndarray, win, core: np.ndarray) -> list:
    """(row, col, height) in the window of the main tops of a group: up to 10, 2 m apart."""
    ids = np.nonzero(members)[0]
    if not len(ids):
        return []
    lab = seg.lab[win]
    hs = seg.hs[win]
    top = max(seg.pk[i] for i in ids)
    ids = [i for i in ids if seg.pk[i] >= 0.5 * top]
    pos = ndimage.maximum_position(np.where(core, hs, -1.0), lab, index=ids)
    pts = sorted(((hs[r, c], r, c) for (r, c) in pos if core[r, c]), reverse=True)
    out = []
    gap = 2.0 / seg.cell_m
    for v, r, c in pts:
        if all((r - r2) ** 2 + (c - c2) ** 2 > gap * gap for r2, c2, _ in out):
            out.append((r, c, v))
        if len(out) >= 10:
            break
    return out


def _rays(seg: _Seg, win, peaks, stop: np.ndarray, n_rays: int = 120):
    """Walk down from each top in every direction to the toe: where the slope eases off near the
    bottom, or where the ground starts to rise again; a walk that stopped on a bench part way down,
    well above the other toes, goes on down to the ground. Returns (star mask, toe points (r, c) where
    the walk reached low ground, the cells walked on past a bench)."""
    hs = seg.hs[win]
    cm = seg.cell_m
    rows, cols = hs.shape
    ang = np.linspace(0, 2 * np.pi, n_rays, endpoint=False)
    length = int(np.hypot(rows, cols)) + 2
    t = np.arange(length, dtype=float)
    k = max(2, int(round(1.5 / cm)))
    star = np.zeros(hs.shape, bool)
    toes = []
    ray = np.arange(n_rays)
    from rasterio.features import rasterize
    walks = []
    for pr, pc, ph in peaks:
        rr = pr - np.outer(np.sin(ang), t)
        cc = pc + np.outer(np.cos(ang), t)
        inside = (rr >= 0) & (rr <= rows - 1) & (cc >= 0) & (cc <= cols - 1)
        ri = np.clip(np.rint(rr).astype(int), 0, rows - 1)
        ci = np.clip(np.rint(cc).astype(int), 0, cols - 1)
        blocked = ~inside | stop[ri, ci]
        blocked[:, 0] = False
        end = np.where(blocked.any(axis=1), np.argmax(blocked, axis=1) - 1, length - 1)
        e = np.maximum(end, 1)
        n = int(e.max()) + 1                               # (no ray goes further)
        rr, cc = rr[:, :n], cc[:, :n]
        v = ndimage.map_coordinates(hs, [np.clip(rr, 0, rows - 1), np.clip(cc, 0, cols - 1)], order=1)
        j, toe, jg, tg = _ray_toes(v, e, ph, k, cm)
        nxt = np.minimum(e + 1, length - 1)
        toe &= (j < e) | (blocked[ray, nxt] & inside[ray, nxt])
        tg &= (jg < e) | (blocked[ray, nxt] & inside[ray, nxt])
        walks.append((rr, cc, v, j, toe, jg, tg))
    j0 = [w[3].copy() for w in walks]
    _down_to_ground(walks)
    walked = np.zeros(hs.shape, bool)           # where a walk went on down past a bench
    for (rr, cc, v, j, toe, jg, tg), j_ in zip(walks, j0):
        for i in np.nonzero(j != j_)[0]:
            walked[np.rint(rr[i, j_[i]:j[i] + 1]).astype(int).clip(0, rows - 1),
                   np.rint(cc[i, j_[i]:j[i] + 1]).astype(int).clip(0, cols - 1)] = True
    for rr, cc, v, j, toe, jg, tg in walks:
        er, ec = rr[ray, j], cc[ray, j]
        toes += [(er[i], ec[i]) for i in np.nonzero(toe)[0]]
        # (in cell units, shifted by one cell so the transform is not the identity, which rasterio warns of)
        poly = Polygon(np.c_[ec + 1.5, er + 1.5])
        if not poly.is_valid:
            poly = poly.buffer(0)
        if not poly.is_empty:
            star |= rasterize([(poly, 1)], out_shape=hs.shape, fill=0, all_touched=False,
                              transform=Affine.translation(1.0, 1.0)).astype(bool)
    return star, toes, walked


def _ray_toes(v: np.ndarray, e: np.ndarray, ph: float, k: int, cm: float):
    """Where each ray down from a top (heights v, one row per ray, walkable to index e) reaches the toe:
    where the slope eases off low down, or where the ground starts to rise again, whichever comes first.
    Returns (index along each ray, whether it got down to low ground there, and the same two for the
    toe on the ground: past any bench, where the ground goes on no lower just past it)."""
    n_rays, n = v.shape
    idx = np.arange(n)
    past = idx[None, :] > e[:, None]
    p = np.where(past, np.inf, v)
    lo = p.min(axis=1)
    low = lo + TOE_LOW * (ph - lo)
    runmin = np.minimum.accumulate(p, axis=1)
    # (only low down: a ridge on a rough or dozed top is not the ground rising again)
    rise = (p - runmin > max(TOE_RISE_M, 0.04 * ph)) & (runmin < (lo + RISE_LOW * (ph - lo))[:, None]) & ~past
    has = rise.any(axis=1)
    r0 = np.argmax(rise, axis=1)
    # the lowest point before the rise (the first where the running minimum there was reached)
    j_rise = np.where(has, np.argmax(p == runmin[np.arange(n_rays), r0][:, None], axis=1), e)
    ahead = np.take_along_axis(v, np.minimum(idx[None, :] + k, e[:, None]), axis=1)
    flat = (p < low[:, None]) & ((p - ahead) / (k * cm) < TOE_SLOPE) & ~past
    # on the ground: the ground goes on no more than TOE_ON_GROUND_M lower within TOE_AHEAD_M past it
    # (not past where it rises again)
    q = np.where(idx[None, :] > j_rise[:, None], np.inf, p)
    lowest = q.copy()
    for s_ in range(1, min(max(1, int(round(TOE_AHEAD_M / cm))), n - 1) + 1):
        np.minimum(lowest[:, :-s_], q[:, s_:], out=lowest[:, :-s_])
    drop = np.full_like(p, np.inf)
    np.subtract(p, lowest, out=drop, where=~past)
    ground = flat & (drop <= TOE_ON_GROUND_M)

    def first(where):
        j_flat = np.where(where.any(axis=1), np.argmax(where, axis=1), e)
        j = np.minimum(np.minimum(j_rise, j_flat), e)
        bend = (j == j_flat) & (j < np.minimum(j_rise, e))      # (the bottom of the bend, not its start)
        if bend.any():
            stop = np.minimum(np.minimum(j + k // 2, j_rise), e)
            w = np.arange(k // 2 + 1)
            at = np.minimum(j[:, None] + w[None, :], n - 1)
            seg_ = np.where(j[:, None] + w[None, :] <= stop[:, None], np.take_along_axis(v, at, axis=1), np.inf)
            j = np.where(bend, j + np.argmin(seg_, axis=1), j)
        return j, v[np.arange(n_rays), j] < low

    j, toe = first(flat)
    if not (ground != flat).any():
        return j, toe, j, toe
    jg, tg = first(ground)
    none = ~ground.any(axis=1)                  # (a yard sloping away all along: where the slope eases)
    return j, toe, np.where(none, j, jg), np.where(none, toe, tg)


def _toe_plane(r, c, z):
    """A plane through toe points (rows r, columns c, heights z), dropping the ones well off it (a toe on
    a bench, in a rut). Returns (coefficients for 1, column, row; the spread of the kept points' heights)."""
    a = np.c_[np.ones(len(z)), c, r]
    keep_ = np.ones(len(z), bool)
    for _ in range(5):
        coef = np.linalg.lstsq(a[keep_], z[keep_], rcond=None)[0]
        res = z - a @ coef
        mad = np.median(np.abs(res[keep_] - np.median(res[keep_]))) * 1.4826 + 1e-9
        nk = np.abs(res - np.median(res[keep_])) <= 2.5 * mad
        if nk.sum() < 8 or np.array_equal(nk, keep_):
            break
        keep_ = nk
    return coef, mad


def _down_to_ground(walks) -> None:
    """The toe is on the ground. A walk down from a top that stopped well above the ground the pile's other
    toes are on, where the ground goes on down just past it (on a bench part way down, or where a gentle
    skirt eased off), goes on down its line to its toe on the ground. The ground is a plane through all the
    toe points, so a yard that slopes is followed; a toe on rough ground that dips past it, but no higher
    than the others, stays. Changes the walks' toes in place."""
    ray_pts = []
    for rr, cc, v, j, toe, jg, tg in walks:
        i = np.arange(len(j))
        ray_pts.append((rr[i, j][toe], cc[i, j][toe], v[i, j][toe]))
    if sum(len(p[0]) for p in ray_pts) < 12:
        return
    r, c, z = (np.concatenate([p[m] for p in ray_pts]) for m in range(3))
    coef, _ = _toe_plane(r, c, z)
    # (the ground under the lower toes: where many toes stopped on a skirt, the plane is pulled up by them)
    coef = coef.copy()
    coef[0] += np.percentile(z - (coef[0] + coef[1] * c + coef[2] * r), TOE_GROUND_PCT)
    for rr, cc, v, j, toe, jg, tg in walks:
        i = np.arange(len(j))
        above = v[i, j] - (coef[0] + coef[1] * cc[i, j] + coef[2] * rr[i, j])
        go = toe & tg & (jg > j) & (above > TOE_ON_GROUND_M)
        j[go] = jg[go]


def slope_break(out: np.ndarray, core: np.ndarray, zm: np.ndarray, h: np.ndarray, valid: np.ndarray,
                cell_m: float, look: np.ndarray | None = None) -> np.ndarray:
    """Slope and ground level first, then the photo to make sure. The toe is where the pile's steep face meets
    flat ground at ground level. Around the edge, below a steep face (BREAK_FACE_DEG, within BREAK_MAX_M), flat
    ground (gentler than BREAK_FLAT_DEG) at ground level (below BREAK_LOW_M) that the outline took in is taken
    back off, from the outside in, where the photo shows it is not the pile's material (``look``: texture_trim's
    score of each cell, above BREAK_LOOK): mud, standing water, a skirt of something else. A gentle skirt of the
    pile's own material stays, and without the photo nothing is taken off."""
    if look is None or out.sum() < 50:
        return out
    k = max(0.5, BREAK_SMOOTH_M / cell_m / 2)
    zs = ndimage.gaussian_filter(np.where(valid, zm, np.nanmedian(zm[valid]) if valid.any() else 0.0), k)
    gy, gx = np.gradient(zs, cell_m)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    top = float(np.percentile(h[out], 98))
    low = max(BREAK_LOW_M, BREAK_LOW_SHARE * top)
    face = out & (slope >= BREAK_FACE_DEG) & valid
    if face.sum() * cell_m * cell_m < 1.0:
        return out
    under_face = ndimage.distance_transform_edt(~face) * cell_m <= BREAK_MAX_M
    # (the look of a patch, not of single cells: the median over about half a metre)
    lk = ndimage.median_filter(np.where(np.isfinite(look), look, 0.0), size=max(3, int(round(0.5 / cell_m)) | 1))
    other = lk > BREAK_LOOK
    flat = out & (slope < BREAK_FLAT_DEG) & (h < low) & under_face & other
    edge = ndimage.binary_dilation(~out) & flat
    if not edge.any():
        return out
    kept = out & ~ndimage.binary_propagation(edge, mask=flat)
    if kept.sum() < 0.6 * out.sum():
        return out
    kept = ndimage.binary_opening(kept, structure=_disk(max(1.0, 0.3 / cell_m))) | (kept & core)
    lab, n = ndimage.label(kept)
    if n > 1:
        kept = lab == 1 + int(np.argmax(ndimage.sum(kept, lab, index=np.arange(1, n + 1))))
    return ndimage.binary_fill_holes(kept)


def overhang_toe(coords, transform, rgb, h, cell_m: float, unit_m: float):
    """A tree's branch over the pile's toe: the outline there followed the leaves, not the toe. Each stretch of
    the outline under or along leaves standing up off the ground is replaced by a straight line between the two
    points either side of it, just outside the leaves, where the toe is on the ground; that line is the assumed
    (hidden) toe the volume is measured to. ``rgb`` and ``h`` (height above the ground, m) are on the grid of
    ``transform``. Returns (coords, hidden lines: lists of (x, y)); unchanged and [] where there are no leaves."""
    from shapely.geometry import LineString, Point
    if rgb is None or len(coords) < 4:
        return coords, []
    f = rgb.astype(float)
    hi = np.maximum(f[..., 0], f[..., 2])
    leaves = ((f[..., 1] - hi) / (f[..., 1] + hi + 1e-6) > GREEN_INDEX) & (h > OVERHANG_UP_M)
    leaves = ndimage.binary_opening(leaves, structure=_disk(max(1.0, 0.2 / cell_m)))
    lab, n = ndimage.label(leaves)
    if n == 0:
        return coords, []
    big = ndimage.sum(leaves, lab, index=np.arange(1, n + 1)) * cell_m * cell_m >= OVERHANG_MIN_M2
    leaves = big[np.maximum(lab - 1, 0)] & (lab > 0)
    if not leaves.any():
        return coords, []
    near = ndimage.distance_transform_edt(~leaves) * cell_m
    poly = Polygon(coords)
    if not poly.is_valid or poly.is_empty:
        return coords, []
    ring = LineString(list(poly.exterior.coords))
    L = ring.length
    step = 0.25 / unit_m
    ss = np.arange(0.0, L, step)
    pts = np.array([ring.interpolate(t).coords[0] for t in ss])
    inv = ~transform
    cc, rr = inv * (pts[:, 0], pts[:, 1])
    rr = np.clip(np.floor(rr).astype(int), 0, h.shape[0] - 1)
    cc = np.clip(np.floor(cc).astype(int), 0, h.shape[1] - 1)
    covered = near[rr, cc] <= OVERHANG_NEAR_M
    if not covered.any() or covered.all():
        return coords, []
    ground = (h[rr, cc] <= OVERHANG_GROUND_M) & ~covered
    m = len(ss)
    # start in the middle of the longest stretch not covered, so no covered stretch runs round the start
    free = np.r_[~covered, ~covered]
    best, run, k0 = 0, 0, 0
    for i_, f_ in enumerate(free):
        run = run + 1 if f_ else 0
        if run > best:
            best, k0 = run, i_ - run // 2
    order = (np.arange(m) + k0) % m
    cov, gnd = covered[order], ground[order]
    runs, i = [], 0
    while i < m:
        if cov[i]:
            j = i
            while j + 1 < m and cov[j + 1]:
                j += 1
            runs.append((i, j))
            i = j + 1
        else:
            i += 1
    # stretches close together are one branch
    merged = []
    for a, b in runs:
        if merged and (a - merged[-1][1]) * step * unit_m <= OVERHANG_JOIN_M:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    reach = int(round(OVERHANG_REACH_M / unit_m / step))
    cuts = []
    for a, b in merged:
        if (b - a + 1) * step * unit_m < OVERHANG_MIN_LEN_M:
            continue
        ia = next((a - t for t in range(1, reach + 1) if a - t >= 0 and gnd[a - t]), None)
        ib = next((b + t for t in range(1, reach + 1) if b + t < m and gnd[b + t]), None)
        if ia is None or ib is None or (ib - ia) * step > OVERHANG_MAX_SHARE * L:
            continue
        if cuts and ia <= cuts[-1][3]:
            continue                                     # (overlaps the last one)
        cuts.append((ss[order[ia]], ss[order[ib]], ia, ib))
    if not cuts:
        return coords, []
    verts = list(ring.coords)[:-1]
    vs = np.array([ring.project(Point(v)) for v in verts])

    def forward(s0, s1):
        """The outline from s0 on round to s1 (positions along it), its corners included."""
        if s1 <= s0:
            s1 += L
        mid = sorted(t for t in np.r_[vs, vs + L] if s0 < t < s1)
        return [ring.interpolate(s0).coords[0]] + [ring.interpolate(t % L).coords[0] for t in mid] + \
            [ring.interpolate(s1 % L).coords[0]]

    keep = []
    for i, (sa, sb, _ia, _ib) in enumerate(cuts):
        keep += forward(sb, cuts[(i + 1) % len(cuts)][0])
    new = Polygon(keep)
    if not new.is_valid or new.is_empty or not (0.8 * poly.area <= new.area <= 1.5 * poly.area):
        return coords, []
    hidden = [[tuple(map(float, ring.interpolate(sa).coords[0])), tuple(map(float, ring.interpolate(sb).coords[0]))]
              for sa, sb, _ia, _ib in cuts]
    return [(float(x), float(y)) for x, y in list(new.exterior.coords)[:-1]], hidden


def _ring_toe(seg, win, core, valid, others, h, zw, cm):
    """The old toe: a plane fitted to the lowest cells of a ring 1-4 m outside the core."""
    d_out = ndimage.distance_transform_edt(~core) * cm
    near = d_out <= SKIRT_REACH_M
    ring = (d_out > 1.0) & (d_out <= 4.0) & valid & ~others
    h2 = h
    if ring.sum() >= 20:
        rr, cc = np.nonzero(ring)
        a = np.c_[np.ones(len(rr)), cc, rr].astype(float)
        b = zw[rr, cc]
        keep_ = np.ones(len(b), bool)
        for _ in range(4):
            coef = np.linalg.lstsq(a[keep_], b[keep_], rcond=None)[0]
            res = b - a @ coef
            keep_ = res <= np.percentile(res[keep_], 70)
            if keep_.sum() < 10:
                break
        h2 = (zw - _plane(coef, *zw.shape)) * seg.unit_m
    reach = (core | near) & (h2 > SKIRT_M) & valid & ~others
    lab_r, _ = ndimage.label(reach)
    keep = np.unique(lab_r[core & reach])
    out = np.isin(lab_r, keep[keep > 0])
    if out.sum() < 0.5 * core.sum():
        out = core
    return out


def _sun(surface, ortho_path):
    """Work out where the sun was for this photo map (once; from its shadows alone unless the photos' time
    and place were given first, see sun.for_survey)."""
    if ortho_path and os.path.exists(ortho_path):
        from . import sun as SUN
        SUN.for_survey(surface, ortho_path)


def _light(seg: _Seg, win, ortho_path) -> tuple | None:
    """(in shadow, how directly it faces the sun) on the window, when the sun of this photo map is known.
    Shadows reach in from outside the window (a wall, a taller pile): worked out on a wider piece."""
    from . import sun as SUN
    s = SUN.known(ortho_path)
    if s is None:
        return None
    rs, cs = win
    rows, cols = seg.z.shape
    t = math.tan(math.radians(max(s.elevation, SUN.SUN_MIN_ELEVATION)))
    z = seg.z[win]
    tall = float(np.nanmax(seg.z) - np.nanmin(z)) * seg.unit_m if np.isfinite(z).any() else 0.0
    m = int(np.ceil(min(SUN.SUN_REACH_M, tall / t) / seg.cell_m)) + 1
    r0, r1, c0, c1 = max(rs.start - m, 0), min(rs.stop + m, rows), max(cs.start - m, 0), min(cs.stop + m, cols)
    zw = seg.z[r0:r1, c0:c1] * seg.unit_m
    try:
        sh, f = SUN.light(zw, seg.cell_m, s)
    except Exception:  # noqa: BLE001  (no light: the photo is judged on brightness alone)
        return None
    cut = (slice(rs.start - r0, rs.stop - r0), slice(cs.start - c0, cs.stop - c0))
    return sh[cut], f[cut]


def _candidate(seg: _Seg, root: np.ndarray, gid: int, seed, ortho_path=None, crs=None,
               note: str = "") -> Candidate | None:
    """The outline and classification of one group of basins."""
    members = root == gid
    members[0] = False
    full = members[seg.lab]
    objs = ndimage.find_objects(full.astype(np.int32))
    if not objs or objs[0] is None:
        return None
    cm = seg.cell_m
    pad = int(np.ceil(4.5 / cm)) + 2
    rs, cs = objs[0]
    r0, r1 = max(rs.start - pad, 0), min(rs.stop + pad, full.shape[0])
    c0, c1 = max(cs.start - pad, 0), min(cs.stop + pad, full.shape[1])
    win = (slice(r0, r1), slice(c0, c1))
    core = ndimage.binary_fill_holes(full[win])
    lab_c, nc = ndimage.label(core)
    sr, sc = seed[0] - r0, seed[1] - c0
    if nc > 1:
        k = lab_c[sr, sc] if 0 <= sr < core.shape[0] and 0 <= sc < core.shape[1] else 0
        if k == 0:
            k = 1 + int(np.argmax(ndimage.sum(core, lab_c, index=np.arange(1, nc + 1))))
        core = lab_c == k
    h, valid, lab = seg.h[win], seg.valid[win], seg.lab[win]
    others = (lab > 0) & ~members[lab]
    zw = seg.z[win]
    # The toe: walk down from the pile's tops in every direction to where it meets the ground
    # (the slope eases off, or the ground rises again), and measure heights from a plane through
    # those toe points, so ground that is only uneven never counts as pile.
    peaks = _peaks(seg, members, win, core)
    star, toes, walked = _rays(seg, win, peaks, ~valid | others) if peaks else (None, [], None)
    out = toe_pts = None
    if len(toes) >= 12:
        toe_pts = toes
        tr_, tc_ = np.array(toes).T
        coef, mad = _toe_plane(tr_, tc_, ndimage.map_coordinates(zw, [tr_, tc_], order=1))
        sigma = mad * seg.unit_m
        h2 = (zw - _plane(coef, *zw.shape)) * seg.unit_m
        near = ndimage.distance_transform_edt(~star) * cm <= TOE_REACH_M
        t_ = max(SKIRT_M, min(0.15, sigma))
        reach = near & (h2 > t_) & valid & ~others
        lab_r, _ = ndimage.label(reach)
        top_ = np.zeros(star.shape, bool)
        for pr, pc, _v in peaks:
            top_[pr, pc] = True
        keep = np.unique(lab_r[(top_ | ndimage.binary_erosion(star, iterations=2)) & reach])
        out = np.isin(lab_r, keep[keep > 0]) | (star & valid & ~others & (h2 > 0))
        if out.sum() < 10:
            out = toe_pts = None
        else:
            # what it is is judged on the body of it, above its skirt (a wall stands at its edge)
            body = core & (h2 > max(t_, CLICK_TOE_M))
            core = body if body.sum() >= 10 else core
            h = np.clip(h2, 0, None)
    if out is None:
        out = _ring_toe(seg, win, core, valid, others, h, zw, cm)
    # one material: where the photo shows a different colour or texture, it is not this pile
    tr = seg.g.transform @ Affine.translation(c0, r0)
    tex_left = 0.0
    looks: dict = {}
    faces = _wall_faces(zw * seg.unit_m, valid, cm)
    if ortho_path and os.path.exists(ortho_path):
        from .surface import Grid
        tex = _ortho_texture(ortho_path, Grid(seg.z[win], tr, crs), crs)
        # the pile's own look is learnt around the point clicked (on the pile), not over all that was found
        # (which may have run on onto something else: a ramp behind a wall)
        yy, xx = np.ogrid[:out.shape[0], :out.shape[1]]
        around = (yy - sr) ** 2 + (xx - sc) ** 2 <= (TEX_LEARN_M / cm) ** 2
        # (and not from ground only reached by going on down past a bench: that may be something else)
        not_from = None
        if walked is not None and walked.any():
            not_from = ndimage.binary_dilation(walked, structure=_disk(TEX_INSET_M / cm))
        out, tex_left = texture_trim(out, core, tex, cm, learn_from=around, not_from=not_from,
                                     light=_light(seg, win, ortho_path), scores=looks)
    out = ndimage.binary_opening(out, structure=_disk(0.4 / cm))
    grow = 0.25 / cm + 0.5 if toe_pts is None else 1.0     # (toe points are already at the bottom: one cell)
    if grow > 0:
        out = ndimage.binary_dilation(out, structure=_disk(grow)) & ~others
    lab_o, no = ndimage.label(out)
    if no > 1:
        out = lab_o == 1 + int(np.argmax(ndimage.sum(out, lab_o, index=np.arange(1, no + 1))))
    out = ndimage.binary_fill_holes(out)
    # slope and ground level first: the toe is where the steep face meets flat ground at ground level
    out = slope_break(out, core, zw * seg.unit_m, h, valid, cm, looks.get("look"))
    # heights for walls: unsmoothed (a thin wall's top is lost in a median filter)
    raw = seg.g.data[win]
    zraw = np.where(np.isnan(raw), zw, raw) * seg.unit_m
    yy, xx = np.ogrid[:out.shape[0], :out.shape[1]]
    out = wall_snap(out, core, faces, cm, land=(h > CLICK_TOE_M) & valid, zm=zraw,
                    seed_near=(yy - sr) ** 2 + (xx - sc) ** 2 <= (2.0 / cm) ** 2)
    faces = _walls_above(faces, zraw, out, cm)
    if faces.any():
        # no thin strips along a wall's top or its foot outside: a pile is wider than that
        opened = ndimage.binary_opening(out, structure=_disk(SPUR_M / cm))
        lab_s, ns = ndimage.label(opened)
        keep_s = np.unique(lab_s[core & opened])
        keep_s = keep_s[keep_s > 0]
        if keep_s.size and opened.sum() >= 0.8 * out.sum():
            out = np.isin(lab_s, keep_s)
    core = core & out if (core & out).any() else core
    # does it run off the survey (into no data, or past the survey's own edge)?
    off = bool((ndimage.binary_dilation(out) & ~valid).any())
    if not off and seg.ends is not None:
        off = bool((out & seg.ends[win]).any())
    tr = seg.g.transform @ Affine.translation(c0, r0)
    polys = [shape(geom) for geom, val in features.shapes(out.astype(np.uint8), mask=out, transform=tr)
             if val == 1]
    if not polys:
        return None
    p = Polygon(max(polys, key=lambda q: q.area).exterior)
    p = p.simplify(max(0.7 * seg.g.cell, 0.12 / seg.unit_m), preserve_topology=True)
    if p.geom_type != "Polygon" or p.is_empty or len(p.exterior.coords) < 4:
        return None
    coords = [(float(x), float(y)) for x, y in list(p.exterior.coords)[:-1]]
    area = float(out.sum()) * seg.g.cell_area * seg.unit_m ** 2
    # what is it? (the same tests as the whole-site detection)
    zr = seg.g.data[win]
    zr = np.where(np.isnan(zr), zw, zr)
    zr = _minus_median(zr, max(3, int(round(1.5 / cm)) | 1), core) * seg.unit_m
    gy, gx = np.gradient(zw * seg.unit_m, cm)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    rgb = None
    if ortho_path and os.path.exists(ortho_path):
        from .surface import Grid
        rgb = _ortho_on_grid(ortho_path, Grid(seg.z[win], tr, crs), crs)
    kind, why, met = classify_region(h, zr, core, cm, rgb, slope, walls=faces)
    mrr = p.minimum_rotated_rectangle
    xx, yy = mrr.exterior.coords.xy
    sides = sorted([np.hypot(xx[i + 1] - xx[i], yy[i + 1] - yy[i]) for i in range(2)])
    if kind == "pile" and sides[0] > 0 and sides[1] / sides[0] > 8 and met["height_m"] < 2.5:
        kind, why = "thin", "long, thin and low (a berm?)"
    if kind == "pile" and toe_pts is not None:
        radius = float(np.sqrt(area / np.pi))
        hh = met["height_m"]
        if hh < CLICK_MIN_HEIGHT_M or (hh < GROUND_MAX_M and hh < GROUND_RATIO * radius):
            raise NoPileHere("Only uneven ground there: nothing stands up from it like a pile.")
    if kind == "pile" and rgb is not None and not faces.any():
        # a tree's branch over the toe: a straight assumed toe under it, between the ground either side
        coords2, hidden = overhang_toe(coords, tr, rgb, h, cm, seg.unit_m)
        if hidden:
            coords = coords2
            area = float(Polygon(coords).area) * seg.unit_m ** 2
            met["hidden"] = [[list(p_) for p_ in ln] for ln in hidden]
            note = "; ".join(t for t in (note, "the toe under the tree's branch is assumed straight") if t)
    if off:
        note = "; ".join(t for t in (note, "it runs off the edge of the survey, so only part of it is measured") if t)
    if tex_left >= 0.03:
        note = "; ".join(t for t in (note, f"left out {round(100 * tex_left)}% that looked like a different material") if t)
    met["texture_left_pct"] = round(100 * tex_left, 1)
    met["note"] = note
    met["off_survey"] = off
    return Candidate(coords, kind, why, area, met["height_m"], met["edge_height_m"], met["roughness_m"],
                     met["green"], met)


def _minus_median(z: np.ndarray, k: int, where: np.ndarray) -> np.ndarray:
    """z less its k x k median (how rough it is), worked out only around ``where`` (0 elsewhere): there,
    the same as over the whole of z, in a fraction of the time."""
    out = np.zeros_like(z)
    box = ndimage.find_objects(where.astype(np.int8))
    if not box or box[0] is None:
        return out
    m = k // 2
    rs, cs = box[0]
    sl = (slice(max(rs.start - m, 0), min(rs.stop + m, z.shape[0])),
          slice(max(cs.start - m, 0), min(cs.stop + m, z.shape[1])))
    out[sl] = z[sl] - ndimage.median_filter(z[sl], size=k)
    return out


def _seed(seg: _Seg, x, y, min_h_m: float, search_m: float = 3.0):
    """The basin cell under (x, y), or the highest pile cell within ``search_m`` of it."""
    r, c = seg.rc(x, y)
    rows, cols = seg.lab.shape
    if not (0 <= r < rows and 0 <= c < cols) or not seg.valid[r, c]:
        return None
    if seg.lab[r, c] > 0:
        return r, c
    k = int(np.ceil(search_m / seg.cell_m))
    r0, r1, c0, c1 = max(r - k, 0), min(r + k + 1, rows), max(c - k, 0), min(c + k + 1, cols)
    sub = np.where(seg.lab[r0:r1, c0:c1] > 0, seg.hs[r0:r1, c0:c1], -1.0)
    yy, xx = np.mgrid[r0:r1, c0:c1]
    sub[(yy - r) ** 2 + (xx - c) ** 2 > k * k] = -1.0
    i = int(np.argmax(sub))
    if sub.flat[i] < min_h_m:
        return None
    return r0 + i // sub.shape[1], c0 + i % sub.shape[1]


def _group_height(seg: _Seg, root: np.ndarray, gid: int) -> float:
    members = root == gid
    members[0] = False
    return float(seg.pk[members].max()) if members.any() else 0.0


def _wider(surface, x, y, r, max_radius_m, toe_m, min_h_m, seg, root, gid, seed, ratio=MERGE_RATIO):
    """A pile found in a small window may be only the top of a bigger one: where the pile is wider
    than the window's floor, the floor rides up onto it and its top falls apart into humps. Look again
    in a window twice as wide; if the pile there stands clearly taller, that one is right.
    Returns (r, seg, root, gid, seed) of the wider window, or None."""
    if 2 * r > max_radius_m + 1e-9:
        return None
    r2 = 2 * r
    half = r2 / surface.unit_m
    bounds = (x - half, y - half, x + half, y + half)
    cell = max(surface.res, 2 * half / GRID_CELLS)
    try:
        seg2 = _segment(surface, bounds, cell, toe_m, min_h_m)
    except ValueError:
        return None
    if seg2 is None:
        return None
    seed2 = _seed(seg2, x, y, min_h_m)
    if seed2 is None:
        return None
    root2 = _groups(seg2, ratio=ratio)
    gid2 = int(root2[seg2.lab[seed2]])
    h1, h2 = _group_height(seg, root, gid), _group_height(seg2, root2, gid2)
    a1, a2 = _group_area_m2(seg, root, gid), _group_area_m2(seg2, root2, gid2)
    if h2 > 1.15 * h1 + 0.3 or (a2 > 1.6 * a1 and h2 > 0.9 * h1):
        if _across_wall(seg, root, gid, seg2, root2, gid2):
            return None             # (the wider window's coarser cells lose a thin wall: the finer look saw it)
        return r2, seg2, root2, gid2, seed2
    return None


def _across_wall(seg: _Seg, root: np.ndarray, gid: int, seg2: _Seg, root2: np.ndarray, gid2: int) -> bool:
    """Does the pile found in the wider window take in another pile that the finer window kept apart from
    this one by a wall between them (a bunker's wall, too thin to show on the wider window's cells)?"""
    if not seg.walled:
        return False
    rr, cc = np.nonzero(root2[seg2.lab] == gid2)
    if not rr.size:
        return False
    t = seg2.g.transform
    xs = t.c + t.a * (cc + 0.5) + t.b * (rr + 0.5)
    ys = t.f + t.d * (cc + 0.5) + t.e * (rr + 0.5)
    inv = ~seg.g.transform
    fc, fr = inv * (xs, ys)
    fr, fc = np.floor(fr).astype(int), np.floor(fc).astype(int)
    ok = (fr >= 0) & (fr < seg.lab.shape[0]) & (fc >= 0) & (fc < seg.lab.shape[1])
    lab = seg.lab[fr[ok], fc[ok]]
    roots = root[lab[lab > 0]]
    ids, n = np.unique(roots, return_counts=True)
    for rb, k in zip(ids, n):
        if rb != gid and k >= 0.1 * rr.size and _wall_between(seg.walled, lambda i: int(root[i]), gid, int(rb)):
            return True
    return False


def _group_area_m2(seg: _Seg, root: np.ndarray, gid: int) -> float:
    members = root == gid
    members[0] = False
    return float(members[seg.lab].sum()) * seg.cell_m ** 2


FIT_POINTS = 120            # ground_fit judges at most about this many of an outline's points
_FITS: dict = {}            # ground_fit's answers, by surface and outline (one outline is often judged twice)


def ground_fit(surface: Surface, polygon) -> float:
    """How well an outline sits on the ground: 1 when its toe is on the ground all the way round and all of its
    inside is pile. The share of its toe points on the ground (the toe check of core/groundcheck: within its
    tolerance of the ground just outside), of those it could judge, less FLAT_INSIDE_W for each share of its
    inside that is flat ground beside the pile (groundcheck.ground_inside) past FLAT_INSIDE_TOL. Slope and
    ground level decide by this between two outlines of one pile. 0 when it can't be judged."""
    from .groundcheck import HIGH, LOW, OK, WALL, check_pile, ground_inside
    pts = [(float(x), float(y)) for x, y in polygon]
    key = (id(surface), tuple(pts))
    got = _FITS.get(key)
    if got is not None:
        return got
    fit = 0.0
    try:
        step = -(-len(pts) // FIT_POINTS)
        ck = check_pile(surface, pts[::step])
        judged = ck[OK] + ck[HIGH] + ck[LOW] + ck[WALL]
        if judged:
            fit = ck[OK] / judged - FLAT_INSIDE_W * max(0.0, ground_inside(surface, pts, ck) - FLAT_INSIDE_TOL)
    except Exception:  # noqa: BLE001
        fit = 0.0
    if len(_FITS) > 2000:
        _FITS.clear()
    _FITS[key] = fit
    return fit


def _holds(c: Candidate, x: float, y: float) -> bool:
    try:
        return Polygon(c.polygon).buffer(2.0).contains(Point(x, y))
    except Exception:  # noqa: BLE001
        return True


def detect_at(surface: Surface, x: float, y: float, ortho_path: str | None = None, *a,
              closer_min_h_m: float = 0.0, **kw) -> Candidate:
    """The pile under a click (x, y in the surface's CRS), checked to be a pile (see pile_check).
    Raises NoPileHere. The other arguments are those of _detect_at. closer_min_h_m: a pile found by looking
    closer (when the first outline missed the click) must be at least this tall (searches that click many
    points of their own set it, so a closer look does not turn up every low thing they happen to click on)."""
    alts = kw.get("alts")
    n0 = len(alts) if alts is not None else 0
    replaced = None
    c = _checked(surface, _detect_at(surface, x, y, ortho_path, *a, **kw), ortho_path)
    if c is not None and not _holds(c, x, y):
        # A wider look can join the pile to higher ground beside it (a ramp behind a bunker wall) and draw
        # the outline round that instead. The answer must be the pile that was clicked: look closer.
        # Windows a little wider each time, while the answer stays the clicked pile: the largest such one.
        r0 = kw.get("radius_m", 20.0)
        tries = [(x, y, r) for r in (r0, 1.4 * r0, 2.0 * r0)]
        k = 0
        while k < len(tries):
            cx, cy, r = tries[k]
            k += 1
            kw2 = dict(kw, radius_m=r, max_radius_m=r, look_wider=False, alts=None)
            try:
                near = _checked(surface, _detect_at(surface, cx, cy, ortho_path, *a, **kw2), ortho_path)
            except NoPileHere:
                continue
            if k == 1 and near is not None and near.is_pile and _holds(near, x, y):
                # the window may have cut it off: look again from the middle of what was found, a little wider
                qb = Polygon(near.polygon).bounds
                if min(qb[0] - (x - r), qb[1] - (y - r), (x + r) - qb[2], (y + r) - qb[3]) < 1.0 / surface.unit_m:
                    mid = Polygon(near.polygon).representative_point()
                    tries.insert(1, (mid.x, mid.y, 1.2 * r0))
            if near is None or not near.is_pile or not _holds(near, x, y) or near.height_m < closer_min_h_m:
                continue
            if not (c.is_pile and _holds(c, x, y)):
                c = near
            elif c.area_m2 < near.area_m2 <= CLOSER_GROW * c.area_m2:
                c = near            # a little more of the same pile (a much bigger one has run on onto something)
    if (c is not None and c.is_pile and kw.get("look_wider", True) and kw.get("merge_ratio", MERGE_RATIO) == MERGE_RATIO
            and len(a) < 6 and (c.metrics.get("walled_share") or 0.0) < SPLIT_WALLED):
        # Slope and ground level first: a pile's toe is on the ground all round, and all of its inside is pile.
        # Where this outline does not fit the ground so (it runs up onto higher ground beside the pile: a ramp, a
        # bank, a road), the pile may be only the part that was clicked: that reading is taken where it fits clearly better.
        on = ground_fit(surface, c.polygon)
        if on < FITS_GROUND:
            try:
                alt = _checked(surface, _detect_at(surface, x, y, ortho_path, *a, **dict(
                    kw, merge_ratio=SPLIT_RATIO, alts=None, progress=None)), ortho_path)
            except NoPileHere:
                alt = None
            if alt is not None and alt.is_pile and _holds(alt, x, y) and \
                    ground_fit(surface, alt.polygon) >= on + FIT_BETTER:
                replaced, c = c, alt
    if alts is not None:
        alts[n0:] = [(k, _checked(surface, a_, ortho_path)) for k, a_ in alts[n0:]]
        if replaced is not None:
            alts.append(("together", replaced))      # still offered beside it
    return in_bunker(surface, c)


def hidden_of(c: Candidate, coords=None, unit_m: float = 1.0) -> list:
    """A found pile's assumed toe under a tree's branch (metrics["hidden"]), as the pile's hidden_toe: only the
    stretches still on its outline ``coords`` (default: the found one) once that has been trimmed or edited."""
    from .volumes import hidden_toe_after
    got = [[(float(x), float(y)) for x, y in ln] for ln in (c.metrics.get("hidden") or []) if len(ln) >= 2]
    if not got or coords is None:
        return got
    return hidden_toe_after(got, coords, 0.3 / unit_m)


def in_bunker(surface: Surface, c: Candidate | None) -> Candidate | None:
    """A pile in a bunker (three straight walls round it, core/bunkers): its outline squared to the walls,
    and the walls kept with it (metrics["bunker"]) for its volume."""
    if c is None or not c.is_pile or c.metrics.get("bunker"):
        return c
    from .bunkers import square_pile
    try:
        got = square_pile(surface, c.polygon)
    except Exception:  # noqa: BLE001
        got = None
    if got is None:
        return c
    poly, walls = got
    c.polygon = poly
    c.area_m2 = float(Polygon(poly).area) * surface.unit_m ** 2
    c.metrics["bunker"] = [list(p) for p in walls]
    c.metrics.pop("hidden", None)              # (squared to the walls: no assumed toe along a branch)
    c.metrics["note"] = "; ".join(t for t in (c.metrics.get("note", ""), "squared to its bunker's walls") if t)
    return c


def _detect_at(surface: Surface, x: float, y: float, ortho_path: str | None = None,
              toe_height_m: float = CLICK_TOE_M, min_height_m: float = CLICK_MIN_HEIGHT_M,
              radius_m: float = 20.0, max_radius_m: float = 160.0, progress=None,
              merge_ratio: float = MERGE_RATIO, look_wider: bool = True, alts: list | None = None) -> Candidate:
    """The pile under a click (x, y in the surface's CRS). Raises NoPileHere.

    merge_ratio / look_wider change how humps are joined into one pile and whether a wider
    window is tried (see detect_choices). alts, when given, collects (key, Candidate) of the
    other outline at a decision this makes (a pile cut off where it meets higher ground)."""
    _sun(surface, ortho_path)
    u = surface.unit_m
    r = radius_m
    fallback = None
    open_m = None                       # the first window's floor: an opening most of its width
    checked = not look_wider            # (looked once in a window twice as wide)
    whole = whole_c = None              # the whole pile, found before a wider look ran on past it (and its outline)
    whole_fit = -np.inf                 # (how well that outline fits the ground)
    while True:
        half = r / u
        bounds = (x - half, y - half, x + half, y + half)
        cell = max(surface.res, 2 * half / GRID_CELLS)
        try:
            seg = _segment(surface, bounds, cell, toe_height_m, min_height_m, open_m)
        except ValueError:
            seg = None
        if seg is None:
            raise NoPileHere("There is no surface there.")
        seed = _seed(seg, x, y, min_height_m)
        if seed is None:
            r_, c_ = seg.rc(x, y)
            inside = 0 <= r_ < seg.valid.shape[0] and 0 <= c_ < seg.valid.shape[1] and seg.valid[r_, c_]
            raise NoPileHere("No pile there: click on the pile itself." if inside else
                             "There is no surface there.")
        root = _groups(seg, ratio=merge_ratio)
        gid = int(root[seg.lab[seed]])
        if not any(root[e] == gid for e in seg.edge):
            wider = None if checked else _wider(surface, x, y, r, max_radius_m, toe_height_m, min_height_m,
                                                seg, root, gid, seed, merge_ratio)
            checked = True
            if wider is None:
                if whole is None and fallback is None:
                    return _candidate(seg, root, gid, seed, ortho_path, surface.crs)
                # It ran on past a narrower window and ends in this one: more of this pile, or the pile with what
                # it ran on into (a plant, a ramp, a raised yard's bank). Slope and ground level decide.
                try:
                    c = _candidate(seg, root, gid, seed, ortho_path, surface.crs)
                except NoPileHere:
                    c = None
                fit = ground_fit(surface, c.polygon) if c is not None and _holds(c, x, y) else -np.inf
                pile = c is not None and c.kind == "pile" and fit > -np.inf
                if whole is not None:
                    return c if pile and fit > whole_fit else whole_c
                if pile and fit >= FITS_GROUND:
                    return c
                try:
                    cut, cut_fit = _cut_off(surface, fallback, ortho_path)
                except NoPileHere:
                    cut, cut_fit = None, -np.inf
                if cut is not None and _holds(cut, x, y) and cut_fit >= fit + FIT_BETTER:
                    return cut
                if c is None:
                    raise NoPileHere("No pile there: click on the pile itself.")
                return c
            whole = (seg, root, gid, seed)
            r, seg, root, gid, seed = wider
            if not any(root[e] == gid for e in seg.edge):
                return _candidate(seg, root, gid, seed, ortho_path, surface.crs)
            # The wider look runs on past its own window: a pile bigger still, or ground that goes on (a yard's
            # bank, a wooded slope, standing up only because a wider look's floor is lower). Slope and ground
            # level decide: where the pile found first fits the ground all round, it is the whole pile.
            try:
                whole_c = _candidate(*whole, ortho_path, surface.crs)
            except NoPileHere:
                whole = None
            if whole_c is None:
                whole = None
            else:
                whole_fit = ground_fit(surface, whole_c.polygon)
                if whole_fit >= WHOLE_FIT:
                    return whole_c
        if fallback is None:
            # it may only run into terrain that goes on past the window (a bench, a wall): cut there
            root2 = _groups(seg, frozen=frozenset(seg.edge), ratio=merge_ratio)
            gid2 = int(root2[seg.lab[seed]])
            if not any(root2[e] == gid2 for e in seg.edge):
                fallback = (seg, root2, gid2, seed)
        if progress:
            progress(min(90, int(100 * r / max_radius_m)))
        # The next window is twice as wide. Its floor is only as wide an opening as the pile needs: a little
        # wider than the pile (a long, narrow one, a windrow or a berm, keeps this one), so the floor stays
        # close: one most of the window wide would be lower than a raised yard near its edges.
        open_m = max(seg.open_m, OPEN_PILE * _width_m(seg, root, gid) + 5.0)
        if r * 2 > max_radius_m + 1e-9:
            if whole is not None:
                # The wider look ran on into ground that goes on past every window (a yard's bank, a wooded
                # slope: higher than the pile only because the floor of a wider look is lower): it was not
                # more of this pile. The pile is the whole one found before it.
                return whole_c
            if fallback is not None:
                if alts is not None:
                    try:
                        alts.append(("further", _candidate(
                            seg, root, gid, seed, ortho_path, surface.crs,
                            "it may carry on past the area that was searched")))
                    except NoPileHere:
                        pass
                return _cut_off(surface, fallback, ortho_path)[0]
            return _candidate(seg, root, gid, seed, ortho_path, surface.crs,
                              "it may carry on past the area that was searched")
        r *= 2


def _cut_off(surface: Surface, fallback, ortho_path=None) -> tuple[Candidate, float]:
    """The pile cut off where it meets higher ground, in the first window where it could be (``fallback``), and
    how well it fits the ground (ground_fit; -inf when it is not a pile). Raises NoPileHere."""
    c = _candidate(*fallback, ortho_path, surface.crs, "cut off where it meets higher ground")
    if c is None:
        raise NoPileHere("No pile there: click on the pile itself.")
    fit = ground_fit(surface, c.polygon) if c.kind == "pile" else -np.inf
    if fit >= FITS_GROUND:
        c.metrics["note"] = ""          # it sits on the ground all round: nothing of it was cut off
    return c, fit


def _workers() -> int:
    """Threads for measuring many piles at once (most of the work releases the interpreter lock)."""
    return max(1, min(8, (os.cpu_count() or 2) - 1))


class _Measurer:
    """detect_at at many points, on several threads, each reading the surface through its own handle."""

    def __init__(self, surface: Surface, ortho_path, toe_m: float, workers: int = 1):
        import threading
        self.surface, self.ortho_path, self.toe_m = surface, ortho_path, toe_m
        self.workers = max(1, workers)
        self._local = threading.local()
        self._lock = threading.Lock()
        self._opened: list = []
        self._ex = None
        if self.workers > 1:
            from concurrent.futures import ThreadPoolExecutor
            self._ex = ThreadPoolExecutor(self.workers)

    def _surface(self) -> Surface:
        if self._ex is None:
            return self.surface
        s = getattr(self._local, "s", None)
        if s is None:
            src = self.surface
            s = Surface(src.path, src.label, target_crs=src.crs if src.source_crs != src.crs else None)
            self._local.s = s
            with self._lock:
                self._opened.append(s)
        return s

    def one(self, pt):
        try:
            return detect_at(self._surface(), pt[0], pt[1], self.ortho_path, self.toe_m, closer_min_h_m=SEARCH_CLOSER_MIN_H_M)
        except NoPileHere:
            return None

    def map(self, pts, progress=None, lo=0, hi=100) -> list:
        """The candidate (or None) found from each point, in order."""
        out = []
        step = max(1, 4 * self.workers)
        for i in range(0, len(pts), step):
            chunk = pts[i:i + step]
            out += list(self._ex.map(self.one, chunk)) if self._ex is not None else [self.one(p) for p in chunk]
            if progress:
                progress(lo + int((hi - lo) * min(len(pts), i + step) / max(len(pts), 1)))
        return out

    def close(self):
        if self._ex is not None:
            self._ex.shutdown(wait=True)
        for s in self._opened:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass


def detect_in_area(surface: Surface, area, ortho_path: str | None = None,
                   toe_height_m: float = CLICK_TOE_M, min_height_m: float = 0.5, min_area_m2: float = 10.0,
                   max_piles: int = 40, pile_min_height_m: float = 1.0, second_pass: bool = False,
                   progress=None) -> list[Candidate]:
    """Every pile whose top is inside ``area`` (a polygon in the surface's CRS), classified.
    The piles are found on a coarse grid, then each is measured as if it had been clicked."""
    _sun(surface, ortho_path)
    from shapely.geometry import Point
    from shapely.prepared import prep
    u = surface.unit_m
    poly = Polygon(area)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.is_empty:
        return []
    pp = prep(poly)
    x0, y0, x1, y1 = poly.bounds
    m = max(15.0, 0.2 * max(x1 - x0, y1 - y0) * u) / u
    sx0, sy0, sx1, sy1 = surface.bounds
    bounds = (max(x0 - m, sx0), max(y0 - m, sy0), min(x1 + m, sx1), min(y1 + m, sy1))
    if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        return []
    cell = max(surface.res, max(bounds[2] - bounds[0], bounds[3] - bounds[1]) / GRID_CELLS)
    # The piles are found on two floors: one a little wider than the widest pile, then the widest. On a raised yard
    # the widest floor is lower than the yard near its edges, and joins every pile there to whatever else stands on
    # the yard (a plant, a ramp): the narrower floor is the yard. The widest finds a pile bigger still. (With a
    # second look, which looks from every hump the first missed, the widest floor alone.)
    segs: list = []
    for open_m in ((None,) if second_pass else (COARSE_PILE_M, None)):
        try:
            sg = _segment(surface, bounds, cell, toe_height_m, CLICK_MIN_HEIGHT_M, open_m)
        except ValueError:
            sg = None
        if sg is None or (segs and sg.open_m < 1.25 * segs[-1].open_m):     # (a small box: one floor)
            continue
        segs.append(sg)
    segs = [sg for sg in segs if sg.n > 0]
    if not segs:
        return []
    if progress:
        progress(10)
    jobs = []                                       # (floor, group, its top, the points a click there would be)
    for k, seg in enumerate(segs):
        root = _groups(seg)
        glab = root[seg.lab]
        gids = [int(v) for v in np.unique(glab) if v > 0]
        if not gids:
            continue
        tops = ndimage.maximum(seg.hs, glab, index=gids)
        where = ndimage.maximum_position(seg.hs, glab, index=gids)
        chosen = sorted(((float(t), gid, rc) for gid, t, rc in zip(gids, tops, where)
                         if t >= min_height_m and pp.contains(Point(*seg.xy(*rc)))), reverse=True)
        # the middle of each pile (the point furthest inside it), where a click would be
        objs = ndimage.find_objects(glab)
        for _t, gid, rc in chosen:
            mid = rc
            sl = objs[gid - 1]
            if sl is not None:
                d = ndimage.distance_transform_edt(np.pad(glab[sl] == gid, 1))[1:-1, 1:-1]
                i = int(np.argmax(d))
                mid = (sl[0].start + i // d.shape[1], sl[1].start + i % d.shape[1])
            jobs.append((k, root, gid, rc, [seg.xy(r_, c_) for r_, c_ in dict.fromkeys([mid, rc])]))
    if not jobs:
        return []
    seg = segs[-1]                                  # the widest floor: the second look's humps
    out: list[Candidate] = []
    found: list = []

    seen: list = []                        # every outline measured, kept or not (the widest floor, the second look)

    def add(c):
        if c is not None:
            try:
                seen.append(Polygon(c.polygon).buffer(0))
            except Exception:  # noqa: BLE001
                pass
        if c is None or c.area_m2 < min_area_m2:
            return
        if c.kind == "pile" and c.height_m < pile_min_height_m:
            c.kind, c.reason = "ground", f"only {c.height_m:.1f} m tall"
        elif c.kind == "pile":
            doubt = _search_doubt(surface, c)
            if doubt:
                c.kind, c.reason = doubt
        elif c.kind == "pile" and c.height_m < SLOPE_FOOT_M and "meets higher ground" in c.metrics.get("note", ""):
            c.kind, c.reason = "ground", "the foot of a slope, cut off where the higher ground starts"
        cp = Polygon(c.polygon)
        if not cp.is_valid:
            cp = cp.buffer(0)
        same = [k for k, (f, _c) in enumerate(found) if cp.intersection(f).area > 0.5 * min(cp.area, f.area)]
        if any(found[k][1].is_pile or not c.is_pile for k in same):
            return
        # a pile where only something set aside was found before (a truck parked against it, the
        # brush at its foot): the pile replaces it
        for k in reversed(same):
            out.remove(found[k][1])
            del found[k]
        found.append((cp, c))
        out.append(c)

    pool = _Measurer(surface, ortho_path, toe_height_m, _workers() if len(jobs) > 4 else 1)
    try:
        # first pass: each group as a click on its middle would find it, then from its top too, in case
        # the middle was only a rise in the floor that the coarse grid took for part of it. Up to max_piles
        # groups on each floor.
        # More groups than that (a whole site): the coarse outlines are checked first, and what they show to be
        # trees, brush, buildings or equipment waits behind the rest, however tall, so they do not use up the
        # measuring before the piles are reached.
        first, over, coarse = [], [], {}
        for k in range(len(segs)):
            on_k = [j for j in jobs if j[0] == k]
            if len(on_k) > max_piles:
                late = set()
                for j in on_k:
                    try:
                        c = _checked(surface, _candidate(segs[k], j[1], j[2], j[3], ortho_path, surface.crs),
                                     ortho_path)
                    except NoPileHere:
                        c = None
                    coarse[(k, j[2])] = c
                    if c is not None and c.kind in NOT_PILE_KINDS:
                        late.add(j[2])
                good = [j for j in on_k if j[2] not in late]
                bad = [j for j in on_k if j[2] in late]
                n = max(max_piles, min(len(good), SEARCH_LIKELY_MAX))
                on_k = good + bad
            else:
                n = max_piles
            first += on_k[:n]
            over = on_k[n:]                          # (the widest floor's)
        todo = [((k, gid), pt) for k, _root, gid, _rc, pts in first for pt in pts]
        span = 80 if second_pass else 88

        from shapely.strtree import STRtree
        tree_ = [None, 0]                              # (seen as a tree, and how many outlines it holds)

        def held(j):
            """todo[j] is part of a pile already measured or, a point found on the widest floor, of anything measured
            (that floor only adds what the first missed: a pile too big and flat for it)."""
            (k, _gid), pt = todo[j]
            if any(fc.is_pile and f.contains(Point(*pt)) for f, fc in found):
                return True
            if k == 0 or not seen:
                return False
            if tree_[1] != len(seen):
                tree_[:] = [STRtree(seen), len(seen)]
            return len(tree_[0].query(Point(*pt), predicate="within")) > 0

        # Taken in order (the first of two overlapping outlines stays), but measured ahead on every thread:
        # the next points not already inside a pile found. A group's second point (its top) waits for its
        # first, whose pile it is usually inside (and then it is not measured at all).
        got: dict = {}
        i, ahead = 0, (4 * pool.workers if pool.workers > 1 else 1)
        while i < len(todo):
            batch = []
            for j in range(i, len(todo)):
                if len(batch) >= ahead:
                    break
                gid = todo[j][0]
                if j in got or (j > i and todo[j - 1][0] == gid) or held(j):
                    continue
                batch.append(j)
            for j, c in zip(batch, pool.map([todo[j][1] for j in batch])):
                got[j] = c
            while i < len(todo):
                if held(i):
                    got.pop(i, None)
                elif i in got:
                    add(got.pop(i))
                else:
                    break
                i += 1
            if progress:
                progress(10 + int(span * i / len(todo)))
        for k, root, gid, rc, _pts in over:            # past the limit: the coarse outline
            if (k, gid) in coarse:
                add(coarse[(k, gid)])
                continue
            try:
                add(_checked(surface, _candidate(segs[k], root, gid, rc, ortho_path, surface.crs), ortho_path))
            except NoPileHere:
                pass
        if second_pass:
            # A small pile beside a big one can fall in the same group on the coarse grid, and only one
            # pile is measured per group: look again from every hump's top that no outline covers yet.
            from itertools import islice

            from shapely.strtree import STRtree
            labs = np.arange(1, seg.n + 1)
            btops = ndimage.maximum(seg.hs, seg.lab, index=labs)
            bwhere = ndimage.maximum_position(seg.hs, seg.lab, index=labs)
            rest = [seg.xy(*rc) for t, rc in sorted(((float(t), rc) for t, rc in zip(btops, bwhere)
                                                    if t >= min_height_m and pp.contains(Point(*seg.xy(*rc)))),
                                                   reverse=True)]
            empty: list = []                           # where a look found nothing

            def covered(pt, tree, near):
                px, py = pt
                if tree is not None and len(tree.query(Point(px, py), predicate="dwithin", distance=1.0 / u)):
                    return True
                return any(abs(px - ex) < 3.0 / u and abs(py - ey) < 3.0 / u for ex, ey in near)

            # Two looks at a time, then what they found is left alone: the same piles on any computer. The looks
            # likely to come next are taken on the other threads meanwhile (one later found covered is not used).
            got: dict = {}
            ahead = 4 * pool.workers if pool.workers > 1 else 1

            def look(k, tree):
                if k not in got:
                    want = [k] + list(islice((j for j in range(k + 1, len(rest)) if j not in got
                                              and not covered(rest[j], tree, empty)), ahead - 1))
                    for j, c in zip(want, pool.map([rest[j] for j in want])):
                        got[j] = c
                return got.pop(k)

            i = 0
            while i < len(rest):
                if progress:
                    progress(min(98, 10 + span + int((98 - 10 - span) * i / len(rest))))
                tree = STRtree(seen) if seen else None
                batch = []
                while i < len(rest) and len(batch) < LOOK_PAIR:
                    if not covered(rest[i], tree, empty + [rest[k] for k in batch]):
                        batch.append(i)
                    i += 1
                for k in batch:
                    c = look(k, tree)
                    if c is None:
                        empty.append(rest[k])
                    else:
                        add(c)
    finally:
        pool.close()
    if progress:
        progress(100)
    out.sort(key=lambda c: -c.area_m2)
    return out


SEARCH_LIKELY_MAX = 120      # ... but up to this many groups whose coarse outlines might be piles are all measured
TINY_PILE_M2 = 100.0         # searches: a find smaller than this that sits on the ground for less than TINY_FIT of
TINY_FIT = 0.4               # its toe is not a pile (a hump on a slope, a stump, a pallet)
BRUSH_GREEN = 0.1            # ... and one this green (share of brush-green pixels) whose toe, a ring
BRUSH_TILT_DEG = 4.0         # RING_M outside it, lies on ground tilted more than this is brush on a hillside
RING_M = 3.0


def _search_doubt(surface: Surface, c: Candidate):
    """(kind, reason) for a find of a search that a click would keep but a search should not offer: in a whole
    yard or site the measuring also reaches the hillsides and the corners between buildings."""
    met = c.metrics
    green = met.get("green_here")
    u = surface.unit_m
    area = c.area_m2
    if area < TINY_PILE_M2 and ground_fit(surface, c.polygon) < TINY_FIT:
        return "ground", f"small ({area:.0f} m²) and not standing on level ground"
    if green is not None and green >= BRUSH_GREEN:
        try:
            ring = Polygon(c.polygon).buffer(0).buffer(RING_M / u).exterior
            pts = [ring.interpolate(t, normalized=True) for t in np.linspace(0, 1, 120, endpoint=False)]
            xy = np.array([(p.x, p.y) for p in pts])
            z = surface.sample(xy[:, 0], xy[:, 1])
            ok = np.isfinite(z)
            if ok.sum() > 10:
                a = np.column_stack([xy[ok, 0], xy[ok, 1], np.ones(ok.sum())])
                coef = np.linalg.lstsq(a, z[ok], rcond=None)[0]
                tilt = float(np.degrees(np.arctan(np.hypot(coef[0], coef[1]))))   # (rise and run in one unit)
                if tilt > BRUSH_TILT_DEG:
                    return "vegetation", f"green, on ground that slopes {tilt:.0f}°: brush on a hillside"
        except Exception:  # noqa: BLE001
            pass
    return None


NOT_PILE_KINDS = ("vegetation", "rough", "structure", "thin")   # searches: coarse outlines measured last
LOOK_PAIR = 2                # whole-site search, second look: this many humps looked from before the next are chosen
SLOPE_FOOT_M = 1.5           # searches: a "pile" this low that is only cut off from higher ground is a slope
SITE_MIN_HEIGHT_M = 0.75     # whole-site search: piles at least this tall ...
SITE_MIN_AREA_M2 = 10.0      # ... and this big (smaller ones: click them)


def detect_site(surface: Surface, ortho_path: str | None = None, min_height_m: float = SITE_MIN_HEIGHT_M,
                min_area_m2: float = SITE_MIN_AREA_M2, progress=None) -> list[Candidate]:
    """Every pile on the whole survey: the box search over all of it, then a second look from every
    hump no outline covers yet (a small pile next to a big one)."""
    x0, y0, x1, y1 = surface.bounds
    area = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return detect_in_area(surface, area, ortho_path, min_height_m=min(0.5, min_height_m), min_area_m2=min_area_m2,
                          max_piles=400, pile_min_height_m=min_height_m, second_pass=True, progress=progress)


# ------------------------------------------------------------------ when the outline is in doubt
CHOICE_IOU = 0.85            # outlines that overlap this much (intersection / union) count as the same
CHOICE_MIN_AREA = 0.3        # ... an option smaller than this share of the suggested one is left out
CHOICE_MAX_AREA = 3.5        # ... and one bigger than this many times it

# (key, detect_at arguments, title): the other readings tried for each pile
VARIANTS = [
    ("split", {"merge_ratio": 0.8}, "Only the part you clicked"),
    ("joined", {"merge_ratio": 0.3}, "Joined with the pile next to it"),
    ("narrow", {"look_wider": False}, "Only the top part"),
]
TITLES = {k: t for k, _a, t in VARIANTS}
TITLES.update({"suggested": "Suggested outline", "further": "Carries on past the higher ground",
               "traced": "Traced from the pile's top", "together": "Joined with what is beside it"})


@dataclass
class Choice:
    key: str
    title: str
    candidate: Candidate
    area_m2: float
    share: float               # area as a share of the suggested outline's

    @property
    def polygon(self):
        return self.candidate.polygon


def _iou(a: Polygon, b: Polygon) -> float:
    try:
        u = a.union(b).area
        return a.intersection(b).area / u if u > 0 else 1.0
    except Exception:  # noqa: BLE001
        return 0.0


def _valid(poly):
    p = Polygon(poly)
    return p if p.is_valid else p.buffer(0)


def detect_choices(surface: Surface, x: float, y: float, ortho_path: str | None = None,
                   base: Candidate | None = None, progress=None) -> list[Choice]:
    """The suggested outline of the pile at (x, y), then every clearly different outline that another
    reasonable reading of the ground gives (a toe higher or lower, humps joined or apart, a wider
    look). One element = no doubt. Raises NoPileHere when there is no pile there.

    The suggested outline is exactly detect_at's: the others are only offered beside it."""
    alts: list = []
    given = base is not None
    if base is None:
        base = detect_at(surface, x, y, ortho_path, alts=alts)
    bp = _valid(base.polygon)
    out = [Choice("suggested", TITLES["suggested"], base, base.area_m2, 1.0)]
    polys = [bp]
    tried = list(alts)
    if given:                                    # found another way (the whole site at once): also as a click would
        try:
            tried.append(("traced", detect_at(surface, x, y, ortho_path)))
        except (NoPileHere, ValueError):
            pass
    for i, (key, kw, _t) in enumerate(VARIANTS):
        if progress:
            progress(int(100 * i / len(VARIANTS)))
        try:
            tried.append((key, detect_at(surface, x, y, ortho_path, **kw)))
        except (NoPileHere, ValueError):
            continue
    for key, c in tried:
        if c is None or (c.kind != base.kind and c.kind != "pile"):
            continue
        p = _valid(c.polygon)
        if p.is_empty:
            continue
        share = p.area / max(bp.area, 1e-12)
        if not (CHOICE_MIN_AREA <= share <= CHOICE_MAX_AREA):
            continue
        if not p.intersects(bp) or any(_iou(p, q) >= CHOICE_IOU for q in polys):
            continue
        polys.append(p)
        out.append(Choice(key, TITLES.get(key, key), c, c.area_m2, share))
    if progress:
        progress(100)
    return out
