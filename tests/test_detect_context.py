"""A pile stands on the ground on its own: what is around and on an outline tells the rest apart (from a whole
asphalt plant, Base Asphalt): higher ground on most sides is a bank or slope, a long narrow low bank along a road
is a berm, and green that stands up off the ground is trees or brush -- while weeds lying flat on an old pile
leave it a pile."""
import numpy as np
from affine import Affine
from rasterio.crs import CRS

from cairn.core import detect as D
from cairn.core.surface import Surface, write_geotiff, write_rgb_geotiff

N, CELL = 600, 0.1                       # 60 m square
X0, Y0 = 1000.0, 2060.0
GREY, GREEN = (150, 145, 140), (60, 140, 50)


def _grid():
    yy, xx = np.mgrid[0:N, 0:N]
    return X0 + (xx + 0.5) * CELL, Y0 - (yy + 0.5) * CELL


def _scene(tmp_path, z, green=None, name="s"):
    tr = Affine(CELL, 0, X0, 0, -CELL, Y0)
    crs = CRS.from_epsg(32614)
    write_geotiff(str(tmp_path / f"{name}.tif"), 100.0 + z, tr, crs)
    rgb = np.empty((N, N, 3), np.uint8)
    rgb[:] = GREY
    if green is not None:
        rgb[green] = GREEN
    photo = str(tmp_path / f"{name}_photo.tif")
    write_rgb_geotiff(photo, rgb, tr, crs)
    return Surface(str(tmp_path / f"{name}.tif")), photo


def _ring(cx, cy, r, k=72):
    return [(cx + r * np.cos(a), cy + r * np.sin(a)) for a in np.linspace(0, 2 * np.pi, k, endpoint=False)]


CX, CY = 1030.0, 2030.0


def _cone(X, Y, r0=8.0, slope=0.65):
    return np.clip((r0 - np.hypot(X - CX, Y - CY)) * slope, 0, None)


def test_a_pile_on_the_ground_is_still_a_pile(tmp_path):
    X, Y = _grid()
    s, photo = _scene(tmp_path, _cone(X, Y))
    kind, why, met = D.pile_check(s, _ring(CX, CY, 8.2), photo)
    assert kind == "pile", why
    assert met["higher_around"] < 0.1 and met["long"] < 1.5


def test_weeds_lying_on_an_old_pile_leave_it_a_pile(tmp_path):
    X, Y = _grid()
    r = np.hypot(X - CX, Y - CY)
    weeds = (r < 7.5) & ((np.floor(X) + np.floor(Y)) % 3 == 0)       # green over a third of it, flat on it
    s, photo = _scene(tmp_path, _cone(X, Y), green=weeds)
    kind, why, met = D.pile_check(s, _ring(CX, CY, 8.2), photo)
    assert kind == "pile", why
    assert met["brush_green"] > 0.25 and met["brush_standing"] < D.BRUSH_UP_SHARE


def test_a_hump_with_higher_ground_on_most_sides_is_a_bank(tmp_path):
    X, Y = _grid()
    r = np.hypot(X - CX, Y - CY)
    pit = np.clip((r - 7.5) * 1.0, 0, 3.0)                            # ground 3 m higher from 7.5 to 10.5 m out
    s, photo = _scene(tmp_path, np.maximum(_cone(X, Y, 6.0), pit))
    kind, why, met = D.pile_check(s, _ring(CX, CY, 6.2), photo)
    assert kind == "ground" and "higher ground on most sides" in why, (kind, why, met)


def test_a_long_narrow_low_bank_is_a_berm(tmp_path):
    X, Y = _grid()
    across = np.abs(Y - CY)
    along = np.abs(X - CX)
    z = np.clip((4.0 - across) * 0.6, 0, 2.0) * (along < 25.0)       # 8 m wide, 50 m long, 2 m tall
    s, photo = _scene(tmp_path, z)
    berm = [(CX - 25.2, CY - 4.2), (CX + 25.2, CY - 4.2), (CX + 25.2, CY + 4.2), (CX - 25.2, CY + 4.2)]
    kind, why, met = D.pile_check(s, berm, photo)
    assert kind == "ground" and "berm" in why, (kind, why, met)


def test_a_long_pile_wider_than_a_berm_is_a_pile(tmp_path):
    X, Y = _grid()
    across = np.abs(Y - CY)
    along = np.abs(X - CX)
    z = np.clip((9.0 - across) * 0.65, 0, None) * (along < 25.0)     # 18 m wide windrow
    s, photo = _scene(tmp_path, z)
    pile = [(CX - 25.2, CY - 9.2), (CX + 25.2, CY - 9.2), (CX + 25.2, CY + 9.2), (CX - 25.2, CY + 9.2)]
    kind, why, met = D.pile_check(s, pile, photo)
    assert kind == "pile", why


def test_green_crowns_standing_up_are_trees_not_a_pile(tmp_path):
    X, Y = _grid()
    z = np.zeros((N, N))
    green = np.zeros((N, N), bool)
    for i, (dx, dy) in enumerate([(-4, -4), (0, -5), (4, -4), (-5, 0), (0, 0), (5, 0), (-4, 4), (0, 5), (4, 4)]):
        d = np.hypot(X - (CX + dx), Y - (CY + dy))
        z = np.maximum(z, np.clip((2.4 - d) * 2.0, 0, None))          # crowns 4.8 m tall, 4.8 m across
        green |= d < 2.4
    s, photo = _scene(tmp_path, z, green=green)
    kind, why, met = D._context_check(s, D.Polygon(_ring(CX, CY, 7.5)), photo, False)
    assert kind == "vegetation", (kind, why, met)
    assert met["brush_standing"] >= D.BRUSH_UP_SHARE
