"""Two piles touching each other: the base comes from the ground around them, not the material on the line
between them; they can be joined into one or split back into two."""
import math
import os

import numpy as np
import pytest
from rasterio.transform import from_origin

from cairn.core import groundcheck as GC
from cairn.core.surface import Surface, write_geotiff
from cairn.core.volumes import compute_volume

R, H = 10.0, 4.0
A, B = (40.0, 50.0), (56.0, 50.0)        # 16 m apart: the cones overlap, a saddle 2.4 m high between them


def _cones(X, Y):
    ca = np.clip(H * (1 - np.hypot(X - A[0], Y - A[1]) / R), 0, None)
    cb = np.clip(H * (1 - np.hypot(X - B[0], Y - B[1]) / R), 0, None)
    return np.maximum(ca, cb)


def _site(tmp_path, feet=False):
    cell = 0.1
    n = 1000
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 100 - xs)
    ground = 10.0 + 0.03 * X
    z = ground + _cones(X, Y)
    s = 1 / 0.3048006096012192 if feet else 1.0
    p = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(p, z * s, from_origin(0, 100 * s, cell * s, cell * s), "EPSG:2278" if feet else "EPSG:32615")
    # the true volume of each half (split at x = 48, the saddle)
    true_a = float((_cones(X, Y)[X < 48]).sum() * cell * cell)
    return Surface(p), s, true_a


def _half(left: bool, s):
    """The outline of one pile: its circle, cut off at the saddle line x = 48."""
    c = A if left else B
    pts = []
    for k in range(64):
        t = 2 * math.pi * k / 64
        x, y = c[0] + (R + 0.3) * math.cos(t), c[1] + (R + 0.3) * math.sin(t)
        x = min(x, 48.0) if left else max(x, 48.0)
        pts.append((x * s, y * s))
    return pts


@pytest.mark.parametrize("feet", [False, True])
def test_ground_base_measures_down_to_the_ground_under_the_saddle(tmp_path, feet):
    srf, s, true_a = _site(tmp_path, feet)
    a, b = _half(True, s), _half(False, s)
    u3 = (0.3048006096012192 ** 3) if feet else 1.0
    toe = compute_volume(srf, a, "tin").cut_m3
    ground = compute_volume(srf, a, "ground", others=[b]).cut_m3
    auto = compute_volume(srf, a, "auto", others=[b])
    assert toe < 0.9 * true_a                                  # the toe line on the saddle cuts volume off
    assert abs(ground - true_a) < 0.03 * true_a, (ground, true_a)
    assert auto.method == "ground" and abs(auto.cut_m3 - ground) < 1e-6
    assert compute_volume(srf, a, "auto").method != "ground"   # on its own, as before
    void = u3
    srf.close()


def test_toe_points_on_the_shared_line_are_not_flagged(tmp_path):
    srf, s, _ = _site(tmp_path)
    a, b = _half(True, s), _half(False, s)
    r = GC.check_pile(srf, a, others=[b])
    assert r["high"] == 0 and r["low"] == 0, [p for p in r["points"] if p["status"] in ("high", "low")]
    assert r["shared"] >= 3
    alone = GC.check_pile(srf, a)
    assert alone["high"] >= 3                                  # without knowing about the neighbour
    srf.close()


def test_join_and_split(tmp_path):
    from cairn.core.project import Project, Stockpile
    srf, s, _ = _site(tmp_path)
    p = Project()
    p.dsm_path = srf.path
    p.stockpiles = [Stockpile(1, "1", _half(True, s), material="Sand"), Stockpile(2, "2", _half(False, s))]
    both = p.merge_piles(1, 2)
    assert [q.id for q in p.stockpiles] == [1] and both.material == "Sand"
    xs = [x for x, _ in both.polygon]
    assert min(xs) < 31 and max(xs) > 65
    one, two = p.split_pile(1, [(48.0, 30.0), (48.0, 70.0)])
    assert {one.id, two.id} == {1, 2} and len(p.stockpiles) == 2
    assert max(x for x, _ in one.polygon) <= 48.01 or min(x for x, _ in one.polygon) >= 47.99
    with pytest.raises(ValueError):
        p.split_pile(1, [(0.0, 0.0), (1.0, 1.0)])               # a line nowhere near it
    srf.close()
