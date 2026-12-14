"""The toe is on the ground: a walk down a pile that eases off on a bench part way down (a step left by a
loader, a ledge of spilt material) goes on down to where the pile meets the ground."""
import os

import numpy as np
from rasterio.transform import from_origin

from cairn.core.detect import detect_at
from cairn.core.surface import Surface, write_geotiff

CX, CY = 50.0, 50.0


def _profile(r, bench: bool):
    """Height of the pile at distance r from its top: a 4 m cone reaching the ground 8 m out, or one that
    eases onto a bench 1 m up from 6 to 7.5 m out and reaches the ground 10 m out."""
    plain = np.clip(4.0 * (1 - r / 8.0), 0, None)
    if not bench:
        return plain
    return np.where(r < 6.0, 4.0 - 0.5 * r,
                    np.where(r < 7.5, 1.0 - 0.1 * (r - 6.0), np.clip(0.85 * (1 - (r - 7.5) / 2.5), 0, None)))


def _scene(tmp_path):
    cell = 0.1
    n = 1000
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 100 - xs)
    r = np.hypot(X - CX, Y - CY)
    # the bench is on the east side only, blending into the plain cone towards north and south
    w = np.clip((np.cos(np.arctan2(Y - CY, X - CX)) - 0.5) / 0.3, 0, 1)
    z = 10.0 + (1 - w) * _profile(r, False) + w * _profile(r, True)
    dsm = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(dsm, z, from_origin(0, 100, cell, cell), "EPSG:32615")
    return dsm


def test_a_bench_part_way_down_is_not_the_toe(tmp_path):
    s = Surface(_scene(str(tmp_path)))
    for x in (CX, CX + 3.0, CX - 3.0):
        c = detect_at(s, x, CY)
        east = max(px for px, _ in c.polygon)
        west = min(px for px, _ in c.polygon)
        assert c.kind == "pile", c.reason
        assert east > CX + 9.3, (x, east)              # down past the bench to the ground, 10 m out
        assert east < CX + 10.8, (x, east)             # and not out over the ground beyond
        assert CX - 8.8 < west < CX - 7.2, (x, west)   # the plain side is where it was
    s.close()
