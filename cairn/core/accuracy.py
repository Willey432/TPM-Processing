"""Checkpoint QA: compare surveyed points to the DSM.

Accepts the usual surveyor exports:
  PNEZD  (Point, Northing, Easting, Elevation, Description)  - default
  PENZD  (Point, Easting, Northing, Elevation, Description)
  NEZ / ENZ without point names, comma or whitespace separated, optional header.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass

import numpy as np

FORMATS = {"PNEZD": "Point, Northing, Easting, Elev, Desc",
           "PENZD": "Point, Easting, Northing, Elev, Desc",
           "NEZ": "Northing, Easting, Elev",
           "ENZ": "Easting, Northing, Elev"}


@dataclass
class Checkpoint:
    name: str
    x: float
    y: float
    z: float
    desc: str = ""
    dsm_z: float = float("nan")

    @property
    def dz(self) -> float:
        return self.dsm_z - self.z


def read_points(path: str, fmt: str = "PNEZD") -> list[Checkpoint]:
    pts = []
    with open(path, newline="", errors="ignore") as f:
        sample = f.read(4096)
        f.seek(0)
        delim = "," if sample.count(",") >= sample.count("\t") and "," in sample else None
        rows = csv.reader(f, delimiter=delim) if delim else (line.split() for line in f)
        for i, row in enumerate(rows):
            row = [c.strip() for c in row if c.strip() != ""]
            if not row:
                continue
            try:
                if fmt in ("PNEZD", "PENZD"):
                    name, a, b, zv = row[0], float(row[1]), float(row[2]), float(row[3])
                    desc = " ".join(row[4:])
                else:
                    a, b, zv = float(row[0]), float(row[1]), float(row[2])
                    name, desc = str(i + 1), ""
            except (ValueError, IndexError):
                continue  # header or junk line
            if fmt in ("PNEZD", "NEZ"):
                x, y = b, a
            else:
                x, y = a, b
            pts.append(Checkpoint(name, x, y, zv, desc))
    return pts


def evaluate(points: list[Checkpoint], surface) -> dict:
    if not points:
        return {"n": 0}
    zs = surface.sample([p.x for p in points], [p.y for p in points])
    for p, z in zip(points, zs):
        p.dsm_z = float(z)
    d = np.array([p.dz for p in points if math.isfinite(p.dz)]) * surface.unit_m
    if d.size == 0:
        return {"n": 0, "outside": len(points)}
    return {
        "n": int(d.size), "outside": len(points) - int(d.size),
        "mean_m": float(d.mean()), "std_m": float(d.std(ddof=1)) if d.size > 1 else 0.0,
        "rmse_m": float(np.sqrt((d ** 2).mean())), "max_abs_m": float(np.abs(d).max()),
    }
