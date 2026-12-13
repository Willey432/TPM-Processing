"""Toe points on the ground, up on the pile or down in a rut, on a sloping yard with a truck beside the pile."""
import math
import os

import numpy as np
import pytest
from rasterio.transform import from_origin

from cairn.core import groundcheck as GC
from cairn.core.surface import Surface, write_geotiff

CX, CY, R, H = 50.0, 50.0, 10.0, 4.0     # a cone pile, metres


def _site(tmp_path, feet=False):
    cell = 0.1
    n = 1000
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 100 - xs)
    ground = 10.0 + 0.04 * X + 0.02 * Y                                   # a sloping yard
    r = np.hypot(X - CX, Y - CY)
    z = ground + np.clip(H * (1 - r / R), 0, None)                         # the pile
    truck = (X > 63) & (X < 66) & (Y > 45) & (Y < 53)                      # a truck parked by it
    z = np.where(truck, ground + 3.0, z)
    rut = np.hypot(X - (CX - R), Y - CY) < 0.6                             # a rut at the west toe
    z = np.where(rut, z - 0.5, z)
    s = 1.0
    crs = "EPSG:32615"
    if feet:
        s = 1 / 0.3048006096012192
        crs = "EPSG:2278"                                                  # Texas South Central, US feet
    p = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(p, z * s, from_origin(0, 100 * s, cell * s, cell * s), crs)
    return Surface(p), s


def _ring(radius, n=24, start=0.0):
    return [(CX + radius * math.cos(start + 2 * math.pi * k / n), CY + radius * math.sin(start + 2 * math.pi * k / n))
            for k in range(n)]


@pytest.mark.parametrize("feet", [False, True])
def test_toes_at_the_foot_are_on_the_ground(tmp_path, feet):
    srf, s = _site(tmp_path, feet)
    poly = [(x * s, y * s) for x, y in _ring(R + 0.3, start=0.13)]
    r = GC.check_pile(srf, poly)
    assert r["high"] == 0 and r["low"] == 0, [p for p in r["points"] if p["status"] != "ok"]
    assert r["ok"] >= 22                       # (the truck side is still judged right)
    srf.close()


@pytest.mark.parametrize("feet", [False, True])
def test_toes_up_the_slope_are_high_and_moved_out_to_the_foot(tmp_path, feet):
    srf, s = _site(tmp_path, feet)
    poly = [(x * s, y * s) for x, y in _ring(R - 2.0, start=0.13)]           # 0.8 m up the pile
    r = GC.check_pile(srf, poly)
    assert r["high"] == len(poly)
    for p in r["points"]:
        assert 0.6 < p["dz_m"] < 1.0
        assert p["move"] is not None
        mx, my = p["move"][0] / s, p["move"][1] / s
        assert R - 0.4 < math.hypot(mx - CX, my - CY) < R + 0.6               # moved out to the toe
    moved, n = GC.snapped(poly, r)
    assert n == len(poly)
    again = GC.check_pile(srf, moved)
    assert again["high"] == 0 and again["low"] == 0
    srf.close()


def test_a_toe_in_a_rut_is_low(tmp_path):
    srf, _s = _site(tmp_path)
    poly = _ring(R + 0.3, start=0.13)
    poly[0] = (CX - R, CY)                                                     # right in the rut
    poly = poly[:12] + [(CX - R, CY)] + poly[12:]
    r = GC.check_pile(srf, poly)
    rut = r["points"][12]
    assert rut["status"] == "low" and rut["dz_m"] < -0.3
    srf.close()
