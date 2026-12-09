"""Synthetic aggregate yard for detection tests: real-shaped piles mixed with
buildings, vehicles and trees (DSM + RGB orthomosaic, UTM 17N, 10 cm)."""
import math

import numpy as np
from affine import Affine
from rasterio.crs import CRS
from scipy import ndimage

from cairn.core.surface import write_geotiff, write_rgb_geotiff

CRS_UTM = CRS.from_epsg(32617)
X0, Y0 = 600000.0, 4200000.0
W_M, H_M = 220.0, 170.0

# name, centre (m from SW corner), keep?
PILES = {
    "cone": (35, 40), "dozed sand": (95, 42), "windrow": (160, 40), "small": (35, 85),
    "rip rap": (75, 90), "cut face": (120, 92),
}
OTHERS = {
    "flat-roof building": (40, 135), "house": (95, 140), "green trees": (150, 135),
    "winter trees": (195, 130), "dump truck": (175, 90), "container": (200, 60), "berm": (110, 10),
}


def build(cell=0.1, blur_m=0.2, seed=3):
    rng = np.random.default_rng(seed)
    nx, ny = int(W_M / cell), int(H_M / cell)
    xs = (np.arange(nx) + 0.5) * cell
    ys = H_M - (np.arange(ny) + 0.5) * cell
    X, Y = np.meshgrid(xs, ys)
    floor = 250 + 0.012 * X - 0.008 * Y + 0.3 * np.sin(X / 40.0)
    add = np.zeros_like(X)
    rgb = np.empty(X.shape + (3,), np.float32)
    rgb[:] = (150, 140, 120)                       # yard floor: dusty tan-grey
    rgb += rng.normal(0, 6, rgb.shape)

    def paint(mask, col, jitter=8):
        rgb[mask] = np.array(col, np.float32) + rng.normal(0, jitter, (int(mask.sum()), 3))

    def put(hh, col=None, jitter=8):
        nonlocal add
        m = hh > 0.02
        add = np.maximum(add, hh)
        if col is not None:
            paint(m, col, jitter)

    def cone(cx, cy, r, h):
        return np.clip(h * (1 - np.hypot(X - cx, Y - cy) / r), 0, None)

    # ---- piles
    cx, cy = PILES["cone"]
    put(cone(cx, cy, 12, 6.0), (128, 126, 124))
    cx, cy = PILES["dozed sand"]
    d = np.hypot(X - cx, Y - cy)
    put(np.clip(np.where(d < 11, 4.5, 4.5 * (20 - d) / 9), 0, None), (194, 176, 130))
    cx, cy = PILES["windrow"]
    dx = np.clip(np.abs(X - cx) - 12, 0, None)
    put(np.clip(4.0 * (1 - np.hypot(dx, Y - cy) / 7), 0, None), (120, 98, 80))
    cx, cy = PILES["small"]
    put(cone(cx, cy, 5, 1.6), (150, 155, 166))
    cx, cy = PILES["rip rap"]
    base = cone(cx, cy, 9, 4.5)
    boulders = ndimage.gaussian_filter(rng.normal(0, 1, X.shape), 3) * 0.15 / 0.0525
    put(np.where(base > 0, np.clip(base + boulders * (base > 0.2), 0, None), 0), (90, 90, 92), 20)
    cx, cy = PILES["cut face"]
    h = cone(cx, cy, 11, 5.5)
    put(np.where(X > cx + 4, 0, h), (135, 128, 118))

    # ---- not piles
    def box(cx, cy, w, l, hgt, ang=0.0):
        c, s = math.cos(ang), math.sin(ang)
        u = (X - cx) * c + (Y - cy) * s
        v = -(X - cx) * s + (Y - cy) * c
        return (np.abs(u) <= l / 2) & (np.abs(v) <= w / 2), u, v

    m, _, _ = box(*OTHERS["flat-roof building"], 14, 24, 0, 0.2)
    put(np.where(m, 6.5, 0), (122, 122, 126), 3)              # roof the same grey as gravel
    m, u, v = box(*OTHERS["house"], 10, 12, 0)
    put(np.where(m, 3.0 + 2.5 * (1 - np.abs(v) / 5), 0), (110, 62, 52), 4)
    for (cx, cy), green in ((OTHERS["green trees"], True), (OTHERS["winter trees"], False)):
        for k in range(5 if green else 3):
            tx, ty = cx + rng.uniform(-8, 8), cy + rng.uniform(-6, 6)
            R, top, bot = rng.uniform(3.2, 4.5), rng.uniform(8, 11), 2.5
            dd = np.hypot(X - tx, Y - ty) / R
            crown = np.where(dd < 1, bot + (top - bot) * np.sqrt(np.clip(1 - dd ** 2, 0, 1)), 0)
            lumps = ndimage.gaussian_filter(rng.normal(0, 1, X.shape), 6) * (0.5 if green else 0.9) / 0.047
            crown = np.where(dd < 1, crown + lumps, 0)
            put(np.clip(crown, 0, None), (62, 98, 46) if green else (112, 102, 92), 14)
    m, _, _ = box(*OTHERS["dump truck"], 4.0, 10.0, 3.6, 0.6)
    put(np.where(m, 3.6, 0), (222, 182, 40), 6)
    m, _, _ = box(*OTHERS["container"], 2.5, 12.2, 0, 1.2)
    put(np.where(m, 2.6, 0), (40, 90, 160), 5)
    cx, cy = OTHERS["berm"]
    put(np.clip(1.6 * (1 - np.abs(Y - cy) / 2.5), 0, None) * (np.abs(X - cx) < 45), (140, 125, 105))

    if blur_m:
        add = ndimage.gaussian_filter(add, blur_m / cell)
    z = floor + add + rng.normal(0, 0.01, X.shape)
    rgb = np.clip(ndimage.uniform_filter(rgb, size=(3, 3, 1)), 0, 255).astype(np.uint8)
    tr = Affine(cell, 0, X0, 0, -cell, Y0 + H_M)
    return z, rgb, tr


def write_scene(folder, **kw):
    import os
    z, rgb, tr = build(**kw)
    dsm = os.path.join(folder, "dsm.tif")
    ortho = os.path.join(folder, "ortho.tif")
    write_geotiff(dsm, z, tr, CRS_UTM)
    alpha = np.full(rgb.shape[:2] + (1,), 255, np.uint8)
    write_rgb_geotiff(ortho, np.concatenate([rgb, alpha], axis=-1), tr, CRS_UTM)
    return dsm, ortho


def which(poly):
    """Name of the scene object nearest the polygon's centroid."""
    from shapely.geometry import Polygon
    c = Polygon(poly).centroid
    px, py = c.x - X0, c.y - Y0
    allo = {**{k: (v, True) for k, v in PILES.items()}, **{k: (v, False) for k, v in OTHERS.items()}}
    name = min(allo, key=lambda k: math.hypot(allo[k][0][0] - px, allo[k][0][1] - py))
    return name, allo[name][1]
