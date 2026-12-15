"""A tree over a pile's toe: the stretch of outline under it is marked as hidden, the toe there is assumed
from the real toe either side, and the pile under the leaves from what can be seen of it."""
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from cairn.core.surface import Surface
from cairn.core.volumes import compute_volume, outline_stretch, hidden_toe_after

CELL = 0.05


def _site(tmp_path, tree=True):
    n = 600                                     # 30 m square, a cone 3 m high, 10 m across, on sloping ground
    xs = (np.arange(n) + 0.5) * CELL
    X, Y = np.meshgrid(xs, 30 - xs)
    ground = 100 + 0.02 * X
    r = np.hypot(X - 15, Y - 15)
    z = ground + np.clip(3 * (1 - r / 5), 0, None)
    true = z.copy()
    if tree:                                    # a crown 4 m across over the east toe, 6–8 m up
        t = np.hypot(X - 19.5, Y - 15) < 2.0
        z = np.where(t, np.maximum(z, ground + 6 + np.random.default_rng(1).random(z.shape) * 2), z)
    p = tmp_path / "dsm.tif"
    with rasterio.open(p, "w", driver="GTiff", width=n, height=n, count=1, dtype="float32",
                       crs="EPSG:32614", transform=from_origin(0, 30, CELL, CELL)) as f:
        f.write(z.astype("float32"), 1)
    return Surface(str(p), "DSM"), (true - ground)[r < 5].sum() * CELL * CELL


def _circle(r=5.2, n=72):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return [(15 + r * np.cos(t), 15 + r * np.sin(t)) for t in a]


def test_the_pile_under_a_tree_is_assumed_from_what_can_be_seen(tmp_path):
    dsm, true = _site(tmp_path)
    poly = _circle()
    hidden = [outline_stretch(poly, (20.2, 13.2), (20.2, 16.8))]       # the toe under the crown
    plain = compute_volume(dsm, poly, "plane")
    got = compute_volume(dsm, poly, "plane", hidden=hidden)
    assert plain.cut_m3 > true * 1.15                                   # the tree counted as pile
    assert got.cut_m3 == pytest.approx(true, rel=0.05)
    assert 0 < got.assumed_m3 < 0.2 * got.cut_m3 and got.assumed_area_m2 > 3

    (tmp_path / "no-tree").mkdir()
    clear, _ = _site(tmp_path / "no-tree", tree=False)
    a = compute_volume(clear, poly, "plane").cut_m3
    b = compute_volume(clear, poly, "plane", hidden=hidden).cut_m3
    assert b == pytest.approx(a, rel=0.03)                              # nothing hidden: about the same


def test_every_base_can_use_a_hidden_toe(tmp_path):
    dsm, true = _site(tmp_path)
    poly = _circle()
    hidden = [outline_stretch(poly, (20.2, 13.2), (20.2, 16.8))]
    for m in ("auto", "tin", "plane", "ground", "median", "lowest"):
        r = compute_volume(dsm, poly, m, hidden=hidden)
        assert r.cut_m3 == pytest.approx(true, rel=0.12), m
    with pytest.raises(ValueError, match="hidden"):
        compute_volume(dsm, poly, "plane", hidden=[poly + poly[:1]])


def test_a_stretch_follows_the_outline(tmp_path):
    poly = [(0, 0), (10, 0), (10, 10), (0, 10)]
    s = outline_stretch(poly, (8, -0.2), (10.3, 2))          # across the corner, the short way
    assert s[0] == (8.0, 0.0) and (10.0, 0.0) in s and s[-1] == (10.0, 2.0)
    assert len(outline_stretch(poly, (1, 0), (0, 1))) == 3   # the short way round, past (0, 0)
    assert hidden_toe_after([s], poly, 0.3) == [s]
    assert hidden_toe_after([s], [(0, 0), (5, 0), (5, 5), (0, 5)], 0.3) == []
