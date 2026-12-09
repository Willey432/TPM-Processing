"""The Detect tool on rough yard ground: the outline stops where the pile meets the ground,
and ground that is only uneven is never taken for a pile."""
import os

import numpy as np
import pytest
from affine import Affine
from rasterio import features
from rasterio.crs import CRS
from scipy import ndimage
from shapely.geometry import Polygon

from cairn.core.detect import NoPileHere, detect_at, detect_in_area
from cairn.core.surface import Surface, write_geotiff
from cairn.core.volumes import compute_volume

CELL = 0.2
X0, Y0, W, H = 500000.0, 4100000.0, 140.0, 100.0
PILES = {"A": (35, 35, 12, 5.5), "B": (95, 30, 9, 3.5), "C": (100, 75, 10, 4.0), "D": (40, 78, 6, 2.0)}
GROUND = [(70, 55), (15, 90), (125, 10), (20, 15)]


def _build(seed=0):
    nx, ny = int(W / CELL), int(H / CELL)
    X, Y = np.meshgrid((np.arange(nx) + 0.5) * CELL, H - (np.arange(ny) + 0.5) * CELL)
    rng = np.random.default_rng(seed)

    def noise(sigma_m, amp):
        n = ndimage.gaussian_filter(rng.normal(0, 1, X.shape), sigma_m / CELL)
        return n / n.std() * amp

    # rolling, rutted yard ground: 0.35 m swells, 0.12 m lumps, tyre ruts
    floor = 100 + 0.01 * X + 0.004 * Y + noise(12, 0.35) + noise(3, 0.12) + noise(0.6, 0.04)
    for _ in range(4):
        yk, w = rng.uniform(10, 90), rng.uniform(0.3, 0.6)
        floor -= 0.12 * np.exp(-((Y - yk - 0.1 * (X - 70)) / w) ** 2)
    add = np.zeros_like(X)
    truth = {}
    for k, (cx, cy, r, h) in PILES.items():
        ang = np.arctan2(Y - cy, X - cx)
        rr = r * (1 + 0.08 * np.sin(3 * ang + rng.uniform(0, 6)) + 0.05 * np.sin(5 * ang))
        c = np.clip(h * (1 - np.hypot(X - cx, Y - cy) / rr), 0, None)
        c = np.where(c > 0, c + noise(1.0, 0.08) * (c > 0.3), 0)
        truth[k] = c > 0.02
        add = np.maximum(add, c)
    z = floor + ndimage.gaussian_filter(add, 0.25 / CELL) + rng.normal(0, 0.015, X.shape)
    vols = {k: float((add * truth[k]).sum() * CELL * CELL) for k in PILES}
    return z, truth, vols, Affine(CELL, 0, X0, 0, -CELL, Y0 + H)


@pytest.fixture(scope="module")
def rough(tmp_path_factory):
    z, truth, vols, tr = _build()
    path = os.path.join(str(tmp_path_factory.mktemp("rough")), "rough.tif")
    write_geotiff(path, z, tr, CRS.from_epsg(32617))
    s = Surface(path)
    yield s, truth, vols, tr, z.shape
    s.close()


def _iou(polygon, mask, tr, shape):
    m = features.rasterize([(Polygon(polygon), 1)], out_shape=shape, transform=tr, fill=0).astype(bool)
    return (m & mask).sum() / max((m | mask).sum(), 1)


@pytest.mark.parametrize("name", list(PILES))
@pytest.mark.parametrize("where", ["top", "flank"])
def test_outline_stops_at_the_toe(rough, name, where):
    s, truth, vols, tr, shape = rough
    cx, cy, r, _h = PILES[name]
    x = cx + (0.6 * r if where == "flank" else 0.0)
    c = detect_at(s, X0 + x, Y0 + cy)
    assert c.kind == "pile", c.reason
    true_area = truth[name].sum() * CELL * CELL
    assert c.area_m2 < 1.15 * true_area, (c.area_m2, true_area)      # not the ground around it
    assert _iou(c.polygon, truth[name], tr, shape) > 0.85
    v = compute_volume(s, c.polygon, "tin").net_m3
    assert abs(v - vols[name]) < 0.1 * vols[name], (v, vols[name])


@pytest.mark.parametrize("at", GROUND)
def test_uneven_ground_is_not_a_pile(rough, at):
    s = rough[0]
    with pytest.raises(NoPileHere):
        detect_at(s, X0 + at[0], Y0 + at[1])


def test_box_over_rough_ground_finds_only_the_piles(rough):
    s, truth, _vols, tr, shape = rough
    cands = detect_in_area(s, [(X0 + 1, Y0 + 1), (X0 + W - 1, Y0 + 1), (X0 + W - 1, Y0 + H - 1), (X0 + 1, Y0 + H - 1)])
    assert len(cands) == len(PILES), [(c.kind, c.area_m2) for c in cands]
    for name in PILES:
        best = max(_iou(c.polygon, truth[name], tr, shape) for c in cands)
        assert best > 0.85, name


# ---- a big pile dozed flat on top (tracks all over it), as in a real yard survey: wherever it is
# clicked, the whole pile is outlined down to its foot and its volume is right
def _dozed(seed=5):
    w, h = 160.0, 130.0
    nx, ny = int(w / CELL), int(h / CELL)
    X, Y = np.meshgrid((np.arange(nx) + 0.5) * CELL, h - (np.arange(ny) + 0.5) * CELL)
    rng = np.random.default_rng(seed)

    def noise(sigma_m, amp):
        n = ndimage.gaussian_filter(rng.normal(0, 1, X.shape), sigma_m / CELL)
        return n / n.std() * amp

    floor = 100 + 0.015 * X + 0.01 * Y + noise(15, 0.3) + noise(3, 0.08)
    a = np.radians(35)                               # the pile's long side runs 35 deg from east
    u = (X - 80) * np.cos(a) + (Y - 65) * np.sin(a)
    v = -(X - 80) * np.sin(a) + (Y - 65) * np.cos(a)
    d = np.maximum(np.abs(u) - 32.5, np.abs(v) - 17.5)   # 65 x 35 m footprint
    side = np.tan(np.radians(33))
    pile = np.clip(np.minimum(4.5, -d * side), 0, None)
    top = pile > 4.0
    ridges = 0.25 * np.sin(2 * np.pi * u / 2.5 + 0.3 * np.sin(v / 4)) + noise(1.0, 0.1)   # dozer tracks
    pile = np.where(top, pile + ridges * np.clip((pile - 4.0) / 0.5, 0, 1), pile)
    z = floor + ndimage.gaussian_filter(pile, 0.25 / CELL) + rng.normal(0, 0.015, X.shape)
    truth = pile > 0.02
    vol = float((pile * truth).sum() * CELL * CELL)
    to_xy = lambda uu, vv: (80 + uu * np.cos(a) - vv * np.sin(a), 65 + uu * np.sin(a) + vv * np.cos(a))
    return z, truth, vol, Affine(CELL, 0, X0, 0, -CELL, Y0 + h), to_xy


@pytest.fixture(scope="module")
def dozed(tmp_path_factory):
    z, truth, vol, tr, to_xy = _dozed()
    path = os.path.join(str(tmp_path_factory.mktemp("dozed")), "dozed.tif")
    write_geotiff(path, z, tr, CRS.from_epsg(32617))
    s = Surface(path)
    yield s, truth, vol, tr, z.shape, to_xy
    s.close()


@pytest.mark.parametrize("where", [(0, 0), (20, 8), (-22, -6), (10, -10)])
def test_dozed_flat_pile(dozed, where):
    s, truth, vol, tr, shape, to_xy = dozed
    x, y = to_xy(*where)
    c = detect_at(s, X0 + x, Y0 + y)
    assert c.kind == "pile", c.reason
    assert _iou(c.polygon, truth, tr, shape) > 0.85
    v = compute_volume(s, c.polygon, "tin").net_m3
    assert abs(v - vol) < 0.05 * vol, (v, vol)
