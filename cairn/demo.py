"""Synthetic demo quarry with stockpiles of exactly known volume.

Everything here is SIMULATED data for trying the software and for automated
tests: a DSM, DTM, orthomosaic, LAZ point cloud, an "earlier" survey, a design
pad in LandXML and a checkpoint file.

Run:  python -m cairn.demo  <output-folder>
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np
from affine import Affine
from rasterio.crs import CRS

from . import APP_NAME, PROJECT_EXT
from .core.landxml import write_landxml
from .core.project import Project, Stockpile, ReportInfo
from .core.exif import ImageMeta
from .core.surface import write_geotiff, write_rgb_geotiff, hillshade

EPSG = 32617               # WGS 84 / UTM 17N
X0, Y0 = 512_400.0, 3_912_600.0   # NW corner of the demo grid
WIDTH_M, HEIGHT_M = 360.0, 260.0

# (name, material, kind, cx, cy, params) - cx/cy are metres from the SW corner
PILES = [
    ("North #57", "#57 Stone", "cone", 60, 70, dict(r=14, h=7)),
    ("ABC windrow", "Crusher Run / ABC", "ridge", 135, 62, dict(r=9, h=5, L=30)),
    ("Sand A", "Concrete Sand", "frustum", 215, 72, dict(R=16, Rt=6, h=5)),
    ("Screenings", "Screenings", "cone", 280, 58, dict(r=8, h=4)),
    ("Rip rap", "Rip Rap", "cone", 60, 150, dict(r=10, h=5, rough=0.20)),
    ("Man sand", "Manufactured Sand", "cone", 140, 150, dict(r=11, h=5.5)),
    ("#8 bin", "#8 Stone", "cone", 215, 152, dict(r=9, h=4.5)),
]
EARLIER = {  # the same piles 30 days earlier
    "North #57": dict(r=15, h=7.5), "ABC windrow": dict(r=9, h=5, L=18),
    "Sand A": dict(R=17, Rt=7, h=5.5), "Screenings": dict(r=10, h=5),
    "Rip rap": dict(r=10, h=5, rough=0.20), "Man sand": dict(r=8, h=4),
    "#8 bin": dict(r=0.1, h=0.0),
}
ORTHO_RGB = {
    "#57 Stone": (150, 152, 158), "Crusher Run / ABC": (170, 162, 150), "Concrete Sand": (210, 184, 134),
    "Screenings": (182, 176, 166), "Rip Rap": (118, 114, 112), "Manufactured Sand": (198, 186, 160),
    "#8 Stone": (138, 140, 146),
}


def analytic_volume(kind: str, p: dict) -> float:
    if kind == "cone":
        return math.pi * p["r"] ** 2 * p["h"] / 3.0
    if kind == "frustum":
        R, r, h = p["R"], p["Rt"], p["h"]
        return math.pi * h / 3.0 * (R * R + R * r + r * r)
    if kind == "ridge":
        return math.pi * p["r"] ** 2 * p["h"] / 3.0 + p["r"] * p["h"] * p["L"]
    raise ValueError(kind)


def pile_height(kind: str, p: dict, X, Y, cx, cy, rng=None):
    if kind == "cone":
        d = np.hypot(X - cx, Y - cy)
        return np.clip(p["h"] * (1 - d / p["r"]), 0, None)
    if kind == "frustum":
        d = np.hypot(X - cx, Y - cy)
        R, rt, h = p["R"], p["Rt"], p["h"]
        return np.clip(np.where(d < rt, h, h * (R - d) / (R - rt)), 0, None)
    if kind == "ridge":
        half = p["L"] / 2
        dx = np.clip(np.abs(X - cx) - half, 0, None)
        d = np.hypot(dx, Y - cy)
        return np.clip(p["h"] * (1 - d / p["r"]), 0, None)
    raise ValueError(kind)


def pile_outline(kind: str, p: dict, cx, cy, margin=1.5, n=48):
    if kind in ("cone", "frustum"):
        r = (p.get("r") or p.get("R")) + margin
        return [(cx + r * math.cos(t), cy + r * math.sin(t)) for t in np.linspace(0, 2 * math.pi, n, endpoint=False)]
    if kind == "ridge":
        r = p["r"] + margin
        half = p["L"] / 2
        pts = [(cx + half + r * math.cos(t), cy + r * math.sin(t)) for t in np.linspace(-math.pi / 2, math.pi / 2, n // 2)]
        pts += [(cx - half + r * math.cos(t), cy + r * math.sin(t)) for t in np.linspace(math.pi / 2, 3 * math.pi / 2, n // 2)]
        return pts
    raise ValueError(kind)


def _floor(X, Y):
    """Yard floor: gentle 1.2%/0.6% grade with low undulation, a highwall
    and an upper bench along the north side.  X, Y in metres from SW corner."""
    z = 212.0 + 0.012 * X + 0.006 * Y + 0.25 * np.sin(X / 37.0) * np.cos(Y / 29.0)
    z += 12.0 * np.clip((Y - 205.0) / 5.0, 0, 1)      # highwall
    z += 9.0 * np.clip((Y - 238.0) / 4.0, 0, 1)       # upper bench
    # haul-road windrow berms (long and thin: auto-detect must ignore them)
    for yb in (105.0, 113.0):
        z += np.clip(1.0 - np.abs(Y - yb) / 1.5, 0, None) * (X > 20) * (X < 330)
    return z


def build_surface(cell: float, piles_spec, rng, rough=True):
    nx, ny = int(WIDTH_M / cell), int(HEIGHT_M / cell)
    xs = (np.arange(nx) + 0.5) * cell
    ys = HEIGHT_M - (np.arange(ny) + 0.5) * cell
    X, Y = np.meshgrid(xs, ys)
    floor = _floor(X, Y)
    z = floor.copy()
    for name, mat, kind, cx, cy, p in piles_spec:
        h = pile_height(kind, p, X, Y, cx, cy)
        if rough and p.get("rough"):
            n = rng.normal(0, 1, h.shape)
            from scipy.ndimage import gaussian_filter
            n = gaussian_filter(n, 0.6 / cell)
            n *= p["rough"] / max(n.std(), 1e-9)
            h = np.clip(h + n * (h > 0.3), 0, None)
        z += h
    return X, Y, floor, z


def make_demo(folder: str, cell: float = 0.10, seed: int = 7) -> str:
    """Create the demo project; returns the project file's path."""
    rng = np.random.default_rng(seed)
    out = os.path.join(folder, "outputs")
    os.makedirs(out, exist_ok=True)
    crs = CRS.from_epsg(EPSG)
    tr = Affine(cell, 0, X0, 0, -cell, Y0 + HEIGHT_M)  # top-left = (X0, Y0+H)

    X, Y, floor, z = build_surface(cell, PILES, rng)
    z_noisy = z + rng.normal(0, 0.012, z.shape)   # ~1 cm photogrammetric noise
    # a few no-data holes like real reconstructions have
    for _ in range(6):
        cx, cy = rng.integers(0, z.shape[1]), rng.integers(0, z.shape[0])
        z_noisy[max(cy - 8, 0):cy + 8, max(cx - 8, 0):cx + 8] = np.nan
    write_geotiff(os.path.join(out, "dsm.tif"), z_noisy, tr, crs)
    write_geotiff(os.path.join(out, "dtm.tif"), floor, tr, crs)

    # orthomosaic ----------------------------------------------------------
    base = np.empty(z.shape + (3,), np.float64)
    base[:] = (186, 178, 164)
    tex = rng.normal(0, 1, z.shape)
    from scipy.ndimage import gaussian_filter
    tex = gaussian_filter(tex, 1.0) * 10 + gaussian_filter(rng.normal(0, 1, z.shape), 25) * 120
    road = (np.abs(Y - 109.0) < 3.5) & (X > 10)
    base[road] = (122, 116, 108)
    bench = Y > 206
    base[bench] = (160, 150, 140)
    veg = (gaussian_filter(rng.normal(0, 1, z.shape), 40) > 0.004) & (Y > 245)
    base[veg] = (92, 118, 70)
    for name, mat, kind, cx, cy, p in PILES:
        h = pile_height(kind, p, X, Y, cx, cy)
        sel = h > 0.02
        base[sel] = ORTHO_RGB.get(mat, (160, 160, 160))
    hs = hillshade(z, cell)
    rgb = base * (0.55 + 0.6 * hs[..., None]) + tex[..., None]
    rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    alpha = np.full(z.shape, 255, np.uint8)
    write_rgb_geotiff(os.path.join(out, "orthomosaic.tif"), np.dstack([rgb, alpha]), tr, crs)

    # earlier survey ---------------------------------------------------------
    earlier_spec = [(n, m, k, cx, cy, EARLIER.get(n, p)) for n, m, k, cx, cy, p in PILES]
    _, _, _, z_prev = build_surface(cell * 2, earlier_spec, rng)
    tr2 = Affine(cell * 2, 0, X0, 0, -cell * 2, Y0 + HEIGHT_M)
    write_geotiff(os.path.join(out, "dsm_previous_month.tif"),
                  z_prev + rng.normal(0, 0.012, z_prev.shape), tr2, crs)

    # point cloud ------------------------------------------------------------
    try:
        import laspy
        npts = 600_000
        r = rng.integers(0, z.shape[0], npts)
        c = rng.integers(0, z.shape[1], npts)
        ok = ~np.isnan(z_noisy[r, c])
        r, c = r[ok], c[ok]
        hdr = laspy.LasHeader(point_format=3, version="1.2")
        hdr.scales = [0.001, 0.001, 0.001]
        hdr.offsets = [X0, Y0, 0.0]
        from pyproj import CRS as PCRS
        hdr.add_crs(PCRS.from_epsg(EPSG))
        las = laspy.LasData(hdr)
        las.x = X0 + (c + rng.random(len(c))) * cell
        las.y = Y0 + HEIGHT_M - (r + rng.random(len(r))) * cell
        las.z = z_noisy[r, c]
        las.red = rgb[r, c, 0].astype(np.uint16) * 256
        las.green = rgb[r, c, 1].astype(np.uint16) * 256
        las.blue = rgb[r, c, 2].astype(np.uint16) * 256
        las.write(os.path.join(out, "point_cloud.laz"))
    except Exception as exc:  # pragma: no cover
        print("point cloud skipped:", exc)

    # design pad (LandXML) east of the piles: 1 m below today's floor -------
    gx = np.linspace(305, 352, 12)
    gy = np.linspace(20, 125, 22)
    GX, GY = np.meshgrid(gx, gy)
    GZ = _floor(GX, GY).mean() - 1.0 + 0.005 * (GX - 305)   # 0.5% cross-fall
    pts = np.c_[GX.ravel() + X0, GY.ravel() + Y0, GZ.ravel()]
    tris = []
    nxg = len(gx)
    for j in range(len(gy) - 1):
        for i in range(nxg - 1):
            a = j * nxg + i
            tris += [(a, a + 1, a + nxg), (a + 1, a + nxg + 1, a + nxg)]
    write_landxml(os.path.join(out, "design_pad.xml"), pts, np.array(tris), name="Phase 2 pad")

    # checkpoints (simulated survey shots on the floor) ----------------------
    with open(os.path.join(out, "checkpoints_PNEZD.csv"), "w") as f:
        f.write("Point,Northing,Easting,Elevation,Description\n")
        for i, (px, py) in enumerate([(20, 20), (100, 20), (180, 110), (250, 120), (330, 30), (320, 180)], 1):
            zz = float(_floor(np.array(px, float), np.array(py, float))) + rng.normal(0, 0.015)
            f.write(f"CP{i},{Y0 + py:.3f},{X0 + px:.3f},{zz:.3f},SIMULATED CHECK\n")

    # project ----------------------------------------------------------------
    proj = Project(name="Demo Quarry (simulated data)", units="us")
    proj.path = os.path.join(folder, "Demo Quarry" + PROJECT_EXT)
    proj.dsm_path = os.path.join(out, "dsm.tif")
    proj.dtm_path = os.path.join(out, "dtm.tif")
    proj.ortho_path = os.path.join(out, "orthomosaic.tif")
    proj.cloud_path = os.path.join(out, "point_cloud.laz")
    proj.checkpoints_path = os.path.join(out, "checkpoints_PNEZD.csv")
    proj.report = ReportInfo(company="Your Drone Services LLC", company_contact="(555) 010-0000",
                             customer="Example Aggregates Inc.", site="Demo Quarry - Yard 1",
                             location="(simulated site)", survey_date="2026-11-30",
                             prepared_by="Pilot name", notes="SIMULATED DEMO DATA - not a real survey.")
    proj.cutfill.reference_type = "landxml"
    proj.cutfill.reference_path = os.path.join(out, "design_pad.xml")
    proj.cutfill.mode = "design"
    proj.cutfill.boundary = [(X0 + 307, Y0 + 22), (X0 + 350, Y0 + 22), (X0 + 350, Y0 + 123), (X0 + 307, Y0 + 123)]
    for i, (name, mat, kind, cx, cy, p) in enumerate(PILES, 1):
        poly = [(X0 + x, Y0 + y) for x, y in pile_outline(kind, p, cx, cy)]
        proj.stockpiles.append(Stockpile(id=i, name=name, polygon=poly, material=mat,
                                         notes=f"Design volume {analytic_volume(kind, p):.1f} m3 (simulated)"
                                         + (" + random surface roughness" if p.get("rough") else "")))
        proj.material_color(mat)
    # simulated flight metadata so the Images page has something to show
    from pyproj import Transformer
    tf = Transformer.from_crs(EPSG, 4326, always_xy=True)
    k = 0
    for line, yy in enumerate(np.arange(-10, HEIGHT_M + 10, 22)):
        xs_line = np.arange(-10, WIDTH_M + 10, 16)
        if line % 2:
            xs_line = xs_line[::-1]
        for xx in xs_line:
            k += 1
            lon, lat = tf.transform(X0 + xx, Y0 + yy)
            proj.images.append(ImageMeta(
                path=f"SIMULATED_{k:04d}.JPG", name=f"SIMULATED_{k:04d}.JPG", width=5280, height=3956,
                make="(simulated)", model="RTK quad", timestamp=f"2026-11-30T10:{(k // 60) % 60:02d}:{k % 60:02d}",
                lat=lat, lon=lon, alt_abs=330.0, alt_rel=80.0, focal_35mm=24.0, gimbal_pitch=-90.0,
                rtk_flag=50 if rng.random() > 0.03 else 34, rtk_std_h=abs(rng.normal(0.012, 0.003)),
                rtk_std_v=abs(rng.normal(0.02, 0.005))))
    for pile in proj.stockpiles:
        proj.compute_pile(pile)
    proj.save()
    proj.close()
    return proj.path


if __name__ == "__main__":
    dest = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.getcwd(), f"{APP_NAME} Demo")
    print(make_demo(dest))
