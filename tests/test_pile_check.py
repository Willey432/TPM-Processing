"""Is it a pile? The checks made on every outline found (rules tuned on real aggregate yards)."""
import numpy as np
from affine import Affine
from rasterio.crs import CRS
from scipy import ndimage
from shapely.geometry import Point

from cairn.core.detect import pile_check
from cairn.core.surface import Surface, write_geotiff, write_rgb_geotiff

CELL = 0.1
X0, Y0, N = 500000.0, 4000000.0, 600          # 60 m square


def _site(tmp_path, mound, colour, name):
    rng = np.random.default_rng(4)
    ys, xs = np.mgrid[0:N, 0:N] * CELL
    xs, ys = xs - 30, 30 - ys                   # metres from the middle, y up
    z = 100 + mound(xs, ys) + rng.normal(0, 0.005, xs.shape)
    rgb = np.empty(xs.shape + (3,), np.uint8)
    rgb[:] = (150, 142, 128)
    inside = mound(xs, ys) > 0.05
    rgb[inside] = colour
    tr = Affine(CELL, 0, X0, 0, -CELL, Y0 + N * CELL)
    crs = CRS.from_epsg(32617)
    dsm, ortho = str(tmp_path / f"{name}.tif"), str(tmp_path / f"{name}_rgb.tif")
    write_geotiff(dsm, z, tr, crs)
    write_rgb_geotiff(ortho, rgb, tr, crs)
    return dsm, ortho


def _check(tmp_path, mound, r, colour=(128, 126, 124), name="m", ortho=True):
    dsm, rgb = _site(tmp_path, mound, colour, name)
    s = Surface(dsm)
    try:
        poly = list(Point(X0 + 30, Y0 + 30).buffer(r, 64).exterior.coords)
        return pile_check(s, poly, rgb if ortho else None)
    finally:
        s.close()


def cone(h, r):
    return lambda x, y: np.clip(h * (1 - np.hypot(x, y) / r), 0, None)


def lumpy(h, r, amp):
    rng = np.random.default_rng(1)
    bumps = ndimage.gaussian_filter(rng.normal(0, 1, (N, N)), 4)
    bumps *= amp / bumps.std()
    return lambda x, y: np.where(np.hypot(x, y) < r, np.clip(h * (1 - np.hypot(x, y) / r), 0, None) + bumps, 0)


def test_a_pile_is_a_pile(tmp_path):
    kind, why, met = _check(tmp_path, cone(4.0, 8.0), 8.0)
    assert kind == "pile", why
    assert met["side_deg"] > 20 and met["vertical_share"] == 0


def test_a_gentle_rise_is_not_a_pile(tmp_path):
    kind, why, _ = _check(tmp_path, cone(1.2, 20.0), 20.0)       # about 3.4 degrees
    assert kind == "ground", why


def test_brush_is_not_a_pile(tmp_path):
    kind, why, met = _check(tmp_path, lumpy(2.5, 7.0, 0.25), 7.0, colour=(96, 104, 70), name="brush")
    assert kind in ("rough", "vegetation"), (kind, why, met)


def test_grey_rip_rap_is_a_pile(tmp_path):
    # rough, but grey stone: only a much rougher surface would be taken for brush
    kind, why, met = _check(tmp_path, lumpy(4.0, 8.0, 0.08), 8.0, colour=(120, 120, 122), name="riprap")
    assert kind == "pile", (why, met)


def test_a_loader_face_on_one_side_is_still_a_pile(tmp_path):
    def faced(x, y):
        return np.where(x > 4.0, 0, cone(4.5, 9.0)(x, y))
    kind, why, met = _check(tmp_path, faced, 9.0, name="face")
    assert kind == "pile", (why, met)


def test_a_box_with_walls_all_round_is_not_a_pile(tmp_path):
    kind, why, _ = _check(tmp_path, lambda x, y: np.where((abs(x) < 5) & (abs(y) < 2), 3.0, 0.0), 6.0,
                          name="truck", ortho=False)
    assert kind == "structure", why
