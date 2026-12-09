"""A synthetic yard for the Detect tool (click a pile, drag a box): piles that touch, a lumpy
pile, a windrow, a pile by a truck, a building, a big pile, piles near and against a bench
face, a pile cut by the edge of the survey and a small one, on an uneven, tilted floor."""
import math
import os

import numpy as np
from affine import Affine
from rasterio import features
from rasterio.crs import CRS
from shapely.geometry import Polygon

from cairn.core.surface import write_geotiff

CELL = 0.2
X0, Y0, W, H = 500000.0, 4100000.0, 260.0, 170.0
SURVEY_TOP = 162.0                 # no data north of this (the survey ends there)

# name: (centre x, centre y) in m from the SW corner; is it a pile?
PLACES = {
    "P1 cone": ((40, 40), True), "P2 touching P1": ((60, 40), True), "P3 lumpy": ((103, 40), True),
    "P4 windrow": ((45, 95), True), "P5 by truck": ((110, 95), True), "truck": ((121.5, 97), False),
    "building": ((157, 40), False), "P6 big": ((175, 110), True), "P7 near bench": ((214, 45), True),
    "P8 against bench": ((222, 128), True), "P9 at edge": ((70, 155), True), "P10 small": ((15, 75), True),
}


def _grid(cell):
    nx, ny = int(W / cell), int(H / cell)
    xs = (np.arange(nx) + 0.5) * cell
    ys = H - (np.arange(ny) + 0.5) * cell
    return np.meshgrid(xs, ys)


def build(cell=CELL):
    """(z in m with NaN outside the survey, parts {name: height above floor}, bench, transform in m)."""
    X, Y = _grid(cell)
    floor = 100 + 0.02 * X - 0.01 * Y + 0.15 * np.sin(X / 25.0) * np.cos(Y / 31.0)

    def cone(cx, cy, r, h):
        return np.clip(h * (1 - np.hypot(X - cx, Y - cy) / r), 0, None)

    def ridge(cx, cy, r, h, length):
        dx = np.clip(np.abs(X - cx) - length / 2, 0, None)
        return np.clip(h * (1 - np.hypot(dx, Y - cy) / r), 0, None)

    def boxh(x0, y0, x1, y1, h):
        return np.where((X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1), h, 0.0)

    parts = {
        "P1 cone": cone(40, 40, 12, 6), "P2 touching P1": cone(60, 40, 10, 5),
        "P3 lumpy": np.maximum(cone(100, 40, 12, 6), cone(108, 40, 10, 5.5)),
        "P4 windrow": ridge(45, 95, 8, 4, 30), "P5 by truck": cone(110, 95, 10, 5),
        "truck": boxh(119.5, 92, 123.5, 102, 3.6), "building": boxh(150, 28, 164, 52, 6.5),
        "P6 big": cone(175, 110, 35, 14), "P7 near bench": cone(214, 45, 12, 5),
        "P8 against bench": cone(222, 128, 10, 5), "P9 at edge": cone(70, 160, 10, 5),
        "P10 small": cone(15, 75, 4, 1.2),
    }
    add = np.zeros_like(X)
    for v in parts.values():
        add = np.maximum(add, v)
    bench = np.clip((X - 230) / 3.0, 0, 1) * 8.0          # an 8 m bench face from x = 230 m
    z = floor + np.maximum(add, bench) + np.random.default_rng(1).normal(0, 0.01, X.shape)
    z[Y > SURVEY_TOP] = np.nan
    return z, parts, bench, Affine(cell, 0, X0, 0, -cell, Y0 + H)


def write(folder, feet=False, cell=CELL):
    """Write the yard's DSM; ``feet``: in a US-survey-feet state plane CRS (EPSG:2264).
    Returns (path, scale) where scale converts m from the SW corner to CRS units."""
    os.makedirs(folder, exist_ok=True)
    z, _parts, _bench, tr = build(cell)
    crs = CRS.from_epsg(32617)
    k = 1.0
    if feet:
        k = 1200.0 / 3937.0                         # m per US survey foot
        tr = Affine(cell / k, 0, X0, 0, -cell / k, Y0 + H / k)
        z = z / k
        crs = CRS.from_epsg(2264)
    path = os.path.join(folder, "yard_ft.tif" if feet else "yard.tif")
    write_geotiff(path, np.where(np.isnan(z), -9999.0, z), tr, crs)
    return path, 1.0 / k


def xy(name_or_xy, scale=1.0):
    """CRS (x, y) of a place (or of (x, y) m from the SW corner)."""
    x, y = PLACES[name_or_xy][0] if isinstance(name_or_xy, str) else name_or_xy
    return X0 + x * scale, Y0 + y * scale


def truth(name, cell=CELL):
    """Mask (on the m grid) of the cells that belong to one part."""
    z, parts, bench, _tr = build(cell)
    v = parts[name]
    others = np.zeros_like(v)
    for k, w in parts.items():
        if k != name:
            others = np.maximum(others, w)
    return (v > 0.0) & (v >= others) & (v >= bench) & ~np.isnan(z)


def iou(polygon, mask, cell=CELL, scale=1.0):
    """Intersection over union of an outline (CRS units) and a truth mask."""
    pts = [(X0 + (x - X0) / scale, Y0 + (y - Y0) / scale) for x, y in polygon]
    tr = Affine(cell, 0, X0, 0, -cell, Y0 + H)
    m = features.rasterize([(Polygon(pts), 1)], out_shape=mask.shape, transform=tr, fill=0).astype(bool)
    return (m & mask).sum() / max((m | mask).sum(), 1)


def which(polygon, scale=1.0):
    """Name of the place nearest an outline's centroid ('bench' for the bench top)."""
    c = Polygon(polygon).centroid
    px, py = (c.x - X0) / scale, (c.y - Y0) / scale
    if px > 235:
        return "bench"
    return min(PLACES, key=lambda k: math.hypot(PLACES[k][0][0] - px, PLACES[k][0][1] - py))
