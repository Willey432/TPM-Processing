"""Piles on a raised yard (from Garden Ridge): the yard is a pad above lower ground, with a bank down to it, and a
plant standing on it. The ground level of a pile there is the yard. A wider look's floor is lower than the yard near
its edges, which joined the piles to the yard's bank or the plant. Each outline then stopped part way up its pile,
or ran on over the whole yard. Slope and ground level decide: an outline fits the ground when its toe is on the
ground all round and nothing inside it is flat ground."""
import numpy as np
import pytest
from affine import Affine
from rasterio.crs import CRS
from shapely.geometry import Point, Polygon

from cairn.core import detect as D
from cairn.core.groundcheck import ground_inside
from cairn.core.surface import Surface, write_geotiff, write_rgb_geotiff

CELL, N = 0.4, 700                      # 280 m square
X0, Y0 = 5000.0, 9000.0
BANK = 150.0                            # the yard's bank starts this far south of the north edge
PILES = [(X0 + 140.0, Y0 - 128.0, 13.0),     # 22 m from the top of the bank
         (X0 + 100.0, Y0 - 120.0, 10.0),
         (X0 + 175.0, Y0 - 100.0, 11.0)]
PLANT = (X0 + 140.0, Y0 - 95.0)         # a 14 m tall block, 24 m x 28 m, beside the piles


def _pile(X, Y, px, py, r0):
    return np.clip((r0 - np.hypot(X - px, Y - py)) * 0.65, 0, 4.5)


@pytest.fixture(scope="module")
def yard(tmp_path_factory):
    yy, xx = np.mgrid[0:N, 0:N]
    X, Y = X0 + (xx + 0.5) * CELL, Y0 - (yy + 0.5) * CELL
    # the yard 9 m up; its bank (30 degrees) down to the lower ground to the south
    z = np.clip(9.0 - 0.58 * np.clip((Y0 - Y) - BANK, 0, None), 0.0, 9.0)
    z += np.random.default_rng(3).normal(0, 0.03, z.shape)
    for px, py, r0 in PILES:
        z += _pile(X, Y, px, py, r0)
    z = np.where((np.abs(X - PLANT[0]) < 12) & (np.abs(Y - PLANT[1]) < 14), z + 14.0, z)
    d = tmp_path_factory.mktemp("yard")
    tr = Affine(CELL, 0, X0, 0, -CELL, Y0)
    crs = CRS.from_epsg(32614)
    write_geotiff(str(d / "s.tif"), 100.0 + z, tr, crs)
    rgb = np.empty((N, N, 3), np.uint8)
    rgb[:] = (150, 145, 140)
    write_rgb_geotiff(str(d / "p.tif"), rgb, tr, crs)
    return Surface(str(d / "s.tif")), str(d / "p.tif")


def _iou(c, px, py, r0):
    P, T = Polygon(c.polygon).buffer(0), Point(px, py).buffer(r0, 64)
    return P.intersection(T).area / P.union(T).area


@pytest.mark.parametrize("dx,dy", [(0, 0), (5, 3), (2, -7)])
def test_a_pile_near_the_yards_bank_is_outlined_down_to_its_toe(yard, dx, dy):
    """Clicked anywhere on it, even on its side toward the bank: the pile, whole, not the yard's edge with it
    (the outline ran over the whole yard before)."""
    s, photo = yard
    px, py, r0 = PILES[0]
    c = D.detect_at(s, px + dx, py + dy, photo)
    assert c.kind == "pile"
    assert _iou(c, px, py, r0) > 0.8
    assert "cut off" not in c.metrics.get("note", "")
    assert D.ground_fit(s, c.polygon) >= D.FITS_GROUND


def test_a_box_over_the_yard_finds_the_piles_beside_the_plant(yard):
    """The search finds the piles on a floor about as wide as a pile too: on the widest floor alone they were
    one with the plant and the yard, and none of them was found."""
    s, photo = yard
    box = [(X0 + 70, Y0 - 150), (X0 + 210, Y0 - 150), (X0 + 210, Y0 - 70), (X0 + 70, Y0 - 70)]
    found = D.detect_in_area(s, box, photo)
    piles = [c for c in found if c.is_pile]
    assert len(piles) == 3
    for px, py, r0 in PILES:
        assert max(_iou(c, px, py, r0) for c in piles) > 0.75
    assert any(c.kind == "structure" for c in found)          # the plant, set aside


def test_flat_ground_inside_an_outline_is_seen(yard):
    """An outline round the pile at its toe has no flat ground inside it. One that also takes in a piece of the
    yard beside it does, and fits the ground worse. So does one cut part way up the pile, its toe up on it."""
    s, _photo = yard
    px, py, r0 = PILES[0]
    toe = Point(px, py).buffer(r0 + 0.3, 64)
    lobe = toe.union(Polygon([(px + 8, py - 6), (px + 24, py - 6), (px + 24, py + 6), (px + 8, py + 6)]))
    cut = Point(px, py).buffer(0.6 * r0, 64)
    assert ground_inside(s, list(toe.exterior.coords)) < 0.01
    assert ground_inside(s, list(lobe.exterior.coords)) > 0.05
    fit = D.ground_fit(s, list(toe.exterior.coords))
    assert fit >= D.FITS_GROUND
    assert D.ground_fit(s, list(lobe.exterior.coords)) < fit - 0.3
    assert D.ground_fit(s, list(cut.exterior.coords)) < fit - 0.3
