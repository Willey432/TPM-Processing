"""Two simulated surveys of one yard, a month apart (UTM 17N, 0.2 m cells).

Last month -> this month:
  grew      'Sand A'      r 10 -> 14 m        (outgrows its old toe)
  bigger    'North 57'    r 12 -> 12.5 m      (still fits its old toe)
  shrank    'Screenings'  r 12 -> 9 m
  moved     'Rip rap'     pushed 18 m east
  gone      'Fill'        used up
  new       -             a new cone appears
  split     'Windrow'     one long ridge -> two cones
  merged    'Bin 1'+'Bin 2' -> one ridge
  bin       'Bin 3'       material between concrete walls (looks like a structure)
  edge      'Edge pile'   cut by the edge of the survey (auto-detect skips it)
"""
import math
import os

import numpy as np
from affine import Affine
from rasterio.crs import CRS

from cairn.core.project import Project, Stockpile
from cairn.core.surface import write_geotiff

CRS_UTM = CRS.from_epsg(32617)
X0, Y0 = 600000.0, 4300000.0
W, H = 330.0, 190.0
CELL = 0.2


def _grid():
    nx, ny = int(W / CELL), int(H / CELL)
    xs = (np.arange(nx) + 0.5) * CELL
    ys = H - (np.arange(ny) + 0.5) * CELL
    return np.meshgrid(xs, ys)


def cone(X, Y, cx, cy, r, h):
    return np.clip(h * (1 - np.hypot(X - cx, Y - cy) / r), 0, None)


def ridge(X, Y, cx, cy, r, h, L):
    dx = np.clip(np.abs(X - cx) - L / 2, 0, None)
    return np.clip(h * (1 - np.hypot(dx, Y - cy) / r), 0, None)


def circle(cx, cy, r, n=40):
    return [(X0 + cx + r * math.cos(t), Y0 + cy + r * math.sin(t)) for t in np.linspace(0, 2 * math.pi, n, endpoint=False)]


def stadium(cx, cy, r, L, n=40):
    pts = [(cx + L / 2 + r * math.cos(t), cy + r * math.sin(t)) for t in np.linspace(-math.pi / 2, math.pi / 2, n // 2)]
    pts += [(cx - L / 2 + r * math.cos(t), cy + r * math.sin(t)) for t in np.linspace(math.pi / 2, 3 * math.pi / 2, n // 2)]
    return [(X0 + x, Y0 + y) for x, y in pts]


def box(cx, cy, w, h):
    return [(X0 + cx - w / 2, Y0 + cy - h / 2), (X0 + cx + w / 2, Y0 + cy - h / 2),
            (X0 + cx + w / 2, Y0 + cy + h / 2), (X0 + cx - w / 2, Y0 + cy + h / 2)]


def surface(month: int):
    X, Y = _grid()
    floor = 200 + 0.004 * X + 0.002 * Y
    z = floor.copy()

    def add(hh):
        nonlocal z
        z = np.maximum(z, floor + hh)

    if month == 0:
        add(cone(X, Y, 40, 40, 10, 5))           # Sand A
        add(cone(X, Y, 100, 40, 12, 6))          # North 57
        add(cone(X, Y, 160, 40, 12, 6))          # Screenings
        add(cone(X, Y, 220, 40, 8, 4))           # Rip rap
        add(cone(X, Y, 40, 110, 9, 4.5))         # Fill
        add(ridge(X, Y, 120, 110, 7, 4, 34))     # Windrow
        add(cone(X, Y, 205, 110, 8, 4))          # Bin 1
        add(cone(X, Y, 228, 110, 8, 4))          # Bin 2
        add(cone(X, Y, 322, 150, 10, 5))         # Edge pile (cut by the east edge)
    else:
        add(cone(X, Y, 40, 40, 14, 6))           # Sand A grew
        add(cone(X, Y, 100, 40, 12.5, 6.2))      # North 57 a little bigger
        add(cone(X, Y, 160, 40, 9, 4.5))         # Screenings shrank
        add(cone(X, Y, 238, 40, 8, 4))           # Rip rap pushed 18 m east
        add(cone(X, Y, 60, 160, 8, 4))           # a new pile
        add(cone(X, Y, 107, 110, 7, 4))          # Windrow split ...
        add(cone(X, Y, 136, 110, 7, 4))          # ... into two
        add(ridge(X, Y, 216.5, 110, 8.5, 4.5, 23))   # Bins 1 + 2 merged
        add(cone(X, Y, 322, 150, 10, 5.5))       # Edge pile
    # Bin 3: concrete walls on three sides, material inside
    walls = np.zeros_like(X)
    inside = (np.abs(X - 280) < 7) & (np.abs(Y - 105) < 7)
    wall = ((np.abs(X - 280) < 7.6) & (np.abs(Y - 105) < 7.6)) & ~inside & ~((Y - 105) < -7)
    walls[wall] = 3.0
    fill = np.where(inside, np.clip(2.6 - 0.12 * np.hypot(X - 280, Y - 105), 0, None) + (0.2 if month else 0.0), 0)
    z = np.maximum(z, floor + np.maximum(walls, fill))
    z = z + np.random.default_rng(month).normal(0, 0.01, z.shape)
    tr = Affine(CELL, 0, X0, 0, -CELL, Y0 + H)
    return z, tr


def write(folder: str, month: int) -> str:
    os.makedirs(folder, exist_ok=True)
    z, tr = surface(month)
    path = os.path.join(folder, f"dsm_{month}.tif")
    write_geotiff(path, z, tr, CRS_UTM)
    return path


PREV_PILES = [  # id, name, material, outline
    (1, "Sand A", "Concrete Sand", circle(40, 40, 11.5)),
    (2, "North 57", "#57 Stone", circle(100, 40, 13.5)),
    (3, "Screenings", "Screenings", circle(160, 40, 13.5)),
    (4, "Rip rap", "Rip Rap", circle(220, 40, 9.5)),
    (5, "Fill", "Fill Dirt", circle(40, 110, 10.5)),
    (6, "Windrow", "Crusher Run / ABC", stadium(120, 110, 8.5, 34)),
    (7, "Bin 1", "#8 Stone", circle(205, 110, 9.0)),
    (8, "Bin 2", "#8 Stone", circle(228, 110, 9.0)),
    (9, "Bin 3", "#67 Stone", box(280, 105, 13.6, 13.6)),     # inside the walls, fixed base
    (10, "Edge pile", "Topsoil", [(X0 + 311.0, Y0 + 139.0), (X0 + 329.9, Y0 + 139.0),
                                   (X0 + 329.9, Y0 + 161.0), (X0 + 311.0, Y0 + 161.0)]),
]


def make_pair(folder: str):
    """(previous Project with computed piles, current Project without piles)."""
    prev = Project(name="Yard - October", units="us")
    prev.path = os.path.join(folder, "prev", "prev.cairn")
    prev.dsm_path = write(os.path.join(folder, "prev"), 0)
    prev.report.customer, prev.report.site, prev.report.survey_date = "Granite Co", "Yard", "2026-10-30"
    for pid, name, mat, poly in PREV_PILES:
        bin3 = name == "Bin 3"
        prev.stockpiles.append(Stockpile(id=pid, name=name, polygon=poly, material=mat,
                                         base_method="fixed" if bin3 else "tin",
                                         base_elevation=200 + 0.004 * 280 + 0.002 * 105 if bin3 else None))
    prev.stockpiles[0].color = "#f5d90a"
    prev.apply_results(prev.compute_piles(prev.stockpiles))
    prev.save()
    cur = Project(name="Yard - November", units="us")
    cur.path = os.path.join(folder, "cur", "cur.cairn")
    cur.dsm_path = write(os.path.join(folder, "cur"), 1)
    cur.report.customer, cur.report.site, cur.report.survey_date = "Granite Co", "Yard", "2026-11-29"
    cur.previous_survey = prev.path
    cur.save()
    return prev, cur
