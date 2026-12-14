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
    assert alone["high"] + alone["wall"] >= 3                                  # without knowing about the neighbour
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


def test_bunker_walls_are_not_the_ground(tmp_path):
    """A pile pushed into a three-sided concrete bunker: the outline runs along the wall tops, but the
    pile stands on the bunker floor, level with its open front."""
    cell = 0.1
    n = 600
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 60 - xs)
    floor = 10.0 + 0.01 * X
    z = floor.copy()
    inside = (X > 20) & (X < 40) & (Y > 20) & (Y < 40)
    pile = np.clip(np.minimum(3.0, 0.6 * (X - 20)), 0, None)               # ramps up from the open west front
    z = np.where(inside, floor + pile, z)
    wall = (((np.abs(Y - 40) < 0.15) | (np.abs(Y - 20) < 0.15)) & (X > 20) & (X < 40.15)) | \
           ((np.abs(X - 40) < 0.15) & (Y > 19.85) & (Y < 40.15))
    z = np.where(wall, floor + 3.0, z)
    p = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(p, z, from_origin(0, 60, cell, cell), "EPSG:32615")
    srf = Surface(p)
    poly = [(20.0, 40.0), (40.0, 40.0), (40.0, 20.0), (20.0, 20.0)]
    true_v = float(((z - floor)[(X > 20) & (X < 40) & (Y > 20) & (Y < 40)]).sum() * cell * cell)
    auto = compute_volume(srf, poly, "auto")
    assert auto.method == "ground"
    assert abs(auto.cut_m3 - true_v) < 0.05 * true_v, (auto.cut_m3, true_v)
    assert compute_volume(srf, poly, "tin").cut_m3 < 0.85 * true_v       # from the wall tops: far too little
    r = GC.check_pile(srf, poly)
    assert r["wall"] + r["high"] >= 1
    srf.close()


def _walled_pile(tmp_path, walls):
    """A pile heaped against `walls` (any of "north", "east"); behind the east wall a ramp climbs away
    from the floor, which must not be taken for the ground."""
    cell = 0.1
    n = 600
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 60 - xs)
    floor = 10.0 + 0.01 * X
    z = floor.copy()
    ramp = (X > 40.15) & (Y > 10) & (Y < 50)
    z = np.where(ramp, floor + 2.0 + 0.15 * (X - 40), z)                    # ramp up behind the east wall
    inside = (X > 20) & (X < 40) & (Y > 20) & (Y < 40)
    hx = 0.6 * (X - 20) if "east" in walls else 0.6 * np.minimum(X - 20, 40 - X)
    hy = 0.6 * (40 - Y) if "north" not in walls else 0.6 * (Y - 20)
    pile = np.clip(np.minimum(3.0, np.minimum(hx, hy)), 0, None)
    z = np.where(inside, floor + pile, z)
    wall = np.zeros_like(z, bool)
    if "north" in walls:
        wall |= (np.abs(Y - 40) < 0.15) & (X > 19.85) & (X < 40.15)
    if "east" in walls:
        wall |= (np.abs(X - 40) < 0.15) & (Y > 19.85) & (Y < 40.15)
    z = np.where(wall, floor + 3.2, z)
    p = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(p, z, from_origin(0, 60, cell, cell), "EPSG:32615")
    true_v = float(((z - floor)[inside]).sum() * cell * cell)
    return Surface(p), [(20.0, 40.0), (40.0, 40.0), (40.0, 20.0), (20.0, 20.0)], true_v


@pytest.mark.parametrize("walls", [("east",), ("north", "east")])
def test_pile_against_walls_with_a_ramp_behind(tmp_path, walls):
    srf, poly, true_v = _walled_pile(tmp_path, walls)
    auto = compute_volume(srf, poly, "auto")
    assert auto.method == "ground"
    assert abs(auto.cut_m3 - true_v) < 0.05 * true_v, (walls, auto.cut_m3, true_v)
    f = GC.floor_along(srf, poly)
    assert abs(f["floor"] - 10.3) < 0.3                                      # the floor out front, not the ramp
    srf.close()


def _deep_bunker(tmp_path):
    """Three walls 4 m tall; the pile is pushed against them 3 m deep, so the walls' inner faces show above it."""
    cell = 0.1
    n = 600
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 60 - xs)
    floor = 10.0 + 0.01 * X
    inside = (X > 20) & (X < 39.85) & (Y > 20.15) & (Y < 39.85)
    pile = np.clip(np.minimum(3.0, 0.6 * (X - 20)), 0, None)
    z = np.where(inside, floor + pile, floor)
    wall = (((np.abs(Y - 40) < 0.15) | (np.abs(Y - 20) < 0.15)) & (X > 20) & (X < 40.15)) | \
           ((np.abs(X - 40) < 0.15) & (Y > 19.85) & (Y < 40.15))
    z = np.where(wall, floor + 4.0, z)
    p = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(p, z, from_origin(0, 60, cell, cell), "EPSG:32615")
    true_v = float(((z - floor)[inside]).sum() * cell * cell)
    return Surface(p), true_v


def test_outline_just_inside_the_walls_is_measured_straight_down(tmp_path):
    """The outline's points sit on the pile a little inside the walls' faces; the volume still reaches the
    walls (straight down at them), down to the floor at the open front."""
    srf, true_v = _deep_bunker(tmp_path)
    poly = [(20.0, 39.55), (39.55, 39.55), (39.55, 20.45), (20.0, 20.45)]
    auto = compute_volume(srf, poly, "auto")
    assert auto.method == "ground"
    assert abs(auto.cut_m3 - true_v) < 0.05 * true_v, (auto.cut_m3, true_v)   # (the floor rises 1% inwards)
    r = GC.check_pile(srf, poly)
    assert r["wall"] == 2 and r["high"] == 0                     # the back corners: on the pile at the walls, not "move it"
    srf.close()


def test_find_piles_puts_the_points_on_the_pile_not_the_walls(tmp_path):
    from cairn.core.detect import detect_at
    srf, true_v = _deep_bunker(tmp_path)
    c = detect_at(srf, 32.0, 30.0)
    assert c.is_pile, c.reason
    P = np.asarray(c.polygon)
    z = srf.sample(P[:, 0], P[:, 1])
    floor = 10.0 + 0.01 * P[:, 0]
    assert np.all(z - floor < 3.3), (z - floor).max()            # never up on a wall (4 m)
    assert P[:, 0].max() > 39.0 and P[:, 1].max() > 39.0 and P[:, 1].min() < 21.0   # but right up to them
    v = compute_volume(srf, [tuple(p) for p in P], "auto")
    assert abs(v.cut_m3 - true_v) < 0.06 * true_v, (v.cut_m3, true_v)
    srf.close()
