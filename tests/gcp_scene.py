"""Synthetic drone photos of a yard with checkerboard GCP targets (for the GCP finder tests)."""
import math
import os

import numpy as np
from PIL import Image

from cairn.core.exif import ImageMeta
from cairn.core.gcp import camera_axes

ORIGIN = (500000.0, 4100000.0)          # UTM 17N
CRS = "EPSG:32617"
GROUND_Z = 250.0
GCPS = [("GCP1", 20.0, 15.0, 45), ("GCP2", 60.0, 20.0, 0), ("GCP3", 40.0, 50.0, 20), ("GCP4", 75.0, 55.0, 70)]


def ground_rgb(X, Y, rng_seed=1):
    """Gravel-ish ground plus the targets (0.6 m 2x2 checkerboards)."""
    rng = np.random.default_rng(rng_seed)
    base = 120 + 25 * np.sin(X * 1.7) * np.cos(Y * 1.3) + 10 * np.sin(X * 13.1 + Y * 7.7)
    out = base + rng.normal(0, 8, X.shape)
    for _n, gx, gy, ang in GCPS:
        a = math.radians(ang)
        dx, dy = X - (ORIGIN[0] + gx), Y - (ORIGIN[1] + gy)
        u = dx * math.cos(a) + dy * math.sin(a)
        v = -dx * math.sin(a) + dy * math.cos(a)
        inside = (np.abs(u) < 0.3) & (np.abs(v) < 0.3)
        checker = np.where((u > 0) == (v > 0), 235.0, 25.0)
        out = np.where(inside, checker, out)
    return np.clip(out, 0, 255).astype(np.uint8)


def latlon(x, y):
    from pyproj import Transformer
    tf = Transformer.from_crs(CRS, 4326, always_xy=True)
    lon, lat = tf.transform(x, y)
    return lat, lon


def make_photos(folder, n=(3, 3), agl=60.0, size=(1600, 1200), f35=24.0, yaw=10.0, yaw_err=1.5, pos_err=0.8, seed=2):
    """Nadir photos over the targets. The tags are a little off (as real ones are)."""
    rng = np.random.default_rng(seed)
    os.makedirs(folder, exist_ok=True)
    W, H = size
    fpx = f35 * math.hypot(W, H) / 43.2666
    metas = []
    k = 0
    for i in range(n[0]):
        for j in range(n[1]):
            cx, cy = ORIGIN[0] + 20 + 25 * i, ORIGIN[1] + 15 + 20 * j
            right, up, fwd = camera_axes(yaw, -90.0)
            uu, vv = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
            dirs = (fwd[None, None, :] + ((uu - W / 2) / fpx)[..., None] * right[None, None, :]
                    - ((vv - H / 2) / fpx)[..., None] * up[None, None, :])
            t = agl / -dirs[..., 2]
            X, Y = cx + t * dirs[..., 0], cy + t * dirs[..., 1]
            img = ground_rgb(X, Y)
            path = os.path.join(folder, f"DJI_{k:04d}.JPG")
            Image.fromarray(img).convert("RGB").save(path, quality=92)
            ex, ey = rng.normal(0, pos_err, 2)
            lat, lon = latlon(cx + ex, cy + ey)
            metas.append(ImageMeta(path=path, name=os.path.basename(path), width=W, height=H, lat=lat, lon=lon,
                                   alt_abs=GROUND_Z + agl, alt_rel=agl, focal_35mm=f35, gimbal_pitch=-90.0,
                                   gimbal_yaw=yaw + rng.normal(0, yaw_err)))
            k += 1
    return metas, fpx


def truth_pixel(meta_true_xy, yaw, agl, size, fpx, gx, gy):
    W, H = size
    right, up, fwd = camera_axes(yaw, -90.0)
    d = np.array([gx - meta_true_xy[0], gy - meta_true_xy[1], -agl])
    z = d @ fwd
    return W / 2 + fpx * (d @ right) / z, H / 2 - fpx * (d @ up) / z
