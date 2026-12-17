"""Finding a pile, in the order of what counts most: its slopes and the ground level first (the toe is where the
steep face meets flat ground), then its colour and texture to make sure (mud round its foot is not the pile, a
skirt of its own material is), walls to tell it is in a bunker, and a tree's branch over its toe drawn round
straight, between the ground either side."""
import numpy as np
from affine import Affine
from rasterio.crs import CRS
from shapely.geometry import LineString, Point, Polygon

from cairn.core import bunkers as BK
from cairn.core import detect as D
from cairn.core.surface import Surface, write_geotiff


def _mound(n=200, cell=0.1, apron=True):
    """A pile with 33 degree sides on flat ground, and (apron) a flat band 1.5 m wide round its foot."""
    yy, xx = np.mgrid[0:n, 0:n] * cell
    r = np.hypot(xx - n * cell / 2, yy - n * cell / 2)
    z = np.clip((6.0 - r) * 0.65, 0, None)                    # toe at r = 6 m
    out = r <= 6.0 + (1.5 if apron else 0.0)                  # what the outline took in
    core = r <= 4.0
    return z, out, core, r


def test_mud_round_the_foot_is_taken_off_at_the_slope_break():
    z, out, core, r = _mound()
    look = np.where(r > 6.1, 4.0, 0.5)                       # the band looks like another material (mud)
    kept = D.slope_break(out, core, z, z, np.ones_like(out), 0.1, look)
    rr = r[kept]
    assert rr.max() < 6.4, rr.max()                           # back to the toe ...
    assert (kept & (r < 5.5)).sum() == (r < 5.5).sum()       # ... and none of the pile itself


def test_a_skirt_of_the_pile_s_own_material_stays():
    z, out, core, r = _mound()
    look = np.full(z.shape, 0.6)                              # the same look all over
    kept = D.slope_break(out, core, z, z, np.ones_like(out), 0.1, look)
    assert kept.sum() == out.sum()


def test_without_the_photo_slopes_alone_do_not_cut_it():
    z, out, core, r = _mound()
    kept = D.slope_break(out, core, z, z, np.ones_like(out), 0.1, None)
    assert kept.sum() == out.sum()


def test_a_low_pile_with_gentle_sides_is_left_alone():
    n, cell = 200, 0.1
    yy, xx = np.mgrid[0:n, 0:n] * cell
    r = np.hypot(xx - 10, yy - 10)
    z = np.clip((8.0 - r) * 0.1, 0, None)                    # 6 degrees: no steep face
    out = r <= 8.5
    kept = D.slope_break(out, r <= 5, z, z, np.ones_like(out), cell, np.full(z.shape, 4.0))
    assert kept.sum() == out.sum()


def _tree_case(leaves_up=True):
    """A round pile's outline with a bite out of it where a tree's leaves hang over its toe."""
    cell = 0.1
    tr = Affine(cell, 0, 1000.0, 0, -cell, 2000.0)
    n = 200
    yy, xx = np.mgrid[0:n, 0:n]
    X, Y = 1000.0 + (xx + 0.5) * cell, 2000.0 - (yy + 0.5) * cell
    cx, cy = 1010.0, 1990.0
    pile = Polygon([(cx + 6 * np.cos(a), cy + 6 * np.sin(a)) for a in np.linspace(0, 2 * np.pi, 80, endpoint=False)])
    tree = Polygon([(cx + 4.5 + 2.5 * np.cos(a), cy - 4.5 + 2.5 * np.sin(a))
                    for a in np.linspace(0, 2 * np.pi, 40, endpoint=False)])
    outline = pile.difference(tree)
    r = np.hypot(X - cx, Y - cy)
    h = np.clip((6.0 - r) * 0.6, 0, None)
    in_tree = np.hypot(X - (cx + 4.5), Y - (cy - 4.5)) <= 2.5
    rgb = np.empty((n, n, 3), np.uint8)
    rgb[:] = (150, 145, 140)
    rgb[in_tree] = (60, 140, 50)
    h = np.where(in_tree, 3.0 if leaves_up else 0.05, h)       # (leaves up in a tree, or grass on the ground)
    return list(outline.exterior.coords)[:-1], tr, rgb, h, cell, tree, outline


def test_a_branch_over_the_toe_gets_a_straight_assumed_toe():
    coords, tr, rgb, h, cell, tree, outline = _tree_case()
    new, hidden = D.overhang_toe(coords, tr, rgb, h, cell, 1.0)
    assert len(hidden) == 1
    a, b = hidden[0]
    # its ends are on the ground just outside the leaves, either side of them
    for p in (a, b):
        assert 0.0 < tree.distance(Point(p)) < 2.0
    # the outline runs straight between them, under the branch, and the pile is bigger for it
    P = Polygon(new)
    assert P.is_valid and P.area > outline.area + 1.0
    assert P.exterior.distance(LineString([a, b]).interpolate(0.5, normalized=True)) < 0.05
    assert LineString([a, b]).intersects(tree)


def test_grass_at_its_foot_is_no_tree():
    coords, tr, rgb, h, cell, tree, outline = _tree_case(leaves_up=False)
    new, hidden = D.overhang_toe(coords, tr, rgb, h, cell, 1.0)
    assert hidden == [] and new == coords


def test_no_photo_no_assumed_toe():
    coords, tr, rgb, h, cell, tree, outline = _tree_case()
    assert D.overhang_toe(coords, tr, None, h, cell, 1.0) == (coords, [])


def _straight_pile(tmp_path, wall: bool):
    """A long pile with straight steep sides (dozed) on flat ground, with or without a block wall along its back."""
    cell = 0.1
    n = 300
    yy, xx = np.mgrid[0:n, 0:n] * cell
    z = np.full((n, n), 100.0)
    body = (xx > 8) & (xx < 22) & (yy > 8) & (yy < 22)
    d = np.minimum.reduce([xx - 8, 22 - xx, yy - 8, 22 - yy])
    z = np.where(body, 100.0 + np.clip(d * 0.7, 0, 3.0), z)
    if wall:
        z[(np.abs(xx - 22.2) <= 0.3) & (yy > 6) & (yy < 24)] = 102.5
        z[(np.abs(yy - 7.8) <= 0.3) & (xx > 6) & (xx < 22.5)] = 102.5
        z[(np.abs(yy - 22.2) <= 0.3) & (xx > 6) & (xx < 22.5)] = 102.5
    tr = Affine(cell, 0, 5000.0, 0, -cell, 6000.0)
    path = str(tmp_path / ("walled.tif" if wall else "dozed.tif"))
    write_geotiff(path, z.astype(np.float32), tr, CRS.from_epsg(32615))
    pile = [(5000.0 + x, 6000.0 - y) for x, y in ((8, 8), (22, 8), (22, 22), (8, 22))]
    return path, pile


def test_a_pile_with_straight_sides_is_not_taken_for_a_bunker(tmp_path):
    path, pile = _straight_pile(tmp_path, wall=False)
    s = Surface(path)
    try:
        assert BK.square_pile(s, pile) is None
        assert not BK.standing(s, (pile[0], pile[1]))
    finally:
        s.close()


def test_block_walls_stand(tmp_path):
    path, pile = _straight_pile(tmp_path, wall=True)
    s = Surface(path)
    try:
        assert BK.standing(s, ((5022.2, 6000.0 - 7.0), (5022.2, 6000.0 - 23.0)))
    finally:
        s.close()
