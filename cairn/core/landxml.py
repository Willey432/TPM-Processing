"""Design surfaces: LandXML TIN import and flat/sloped design planes.

LandXML points are written "northing easting elevation".  Faces reference point
ids; faces flagged ``i="1"`` are invisible (holes) and are skipped.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

import numpy as np

from .units import M_PER_FT, M_PER_US_SURVEY_FT

_UNIT_M = {
    "meter": 1.0, "metre": 1.0, "millimeter": 0.001, "centimeter": 0.01, "kilometer": 1000.0,
    "foot": M_PER_FT, "intfoot": M_PER_FT, "ussurveyfoot": M_PER_US_SURVEY_FT,
    "ussurveyfeet": M_PER_US_SURVEY_FT,
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


@dataclass
class DesignTIN:
    name: str
    xyz: np.ndarray          # (N, 3) in target CRS units
    triangles: np.ndarray    # (M, 3) int
    unit_m: float = 1.0      # metres per unit of xyz (after any transform)

    def __post_init__(self):
        import matplotlib.tri as mtri
        self._tri = mtri.Triangulation(self.xyz[:, 0], self.xyz[:, 1], self.triangles)
        self._interp = mtri.LinearTriInterpolator(self._tri, self.xyz[:, 2])

    @property
    def bounds(self):
        return (float(self.xyz[:, 0].min()), float(self.xyz[:, 1].min()),
                float(self.xyz[:, 0].max()), float(self.xyz[:, 1].max()))

    def sample(self, x, y) -> np.ndarray:
        v = self._interp(np.asarray(x, float), np.asarray(y, float))
        return np.ma.filled(v.astype(float), np.nan)

    def outline(self):
        """Approximate outline polygon (union of triangles) for display."""
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        tris = [Polygon(self.xyz[t, :2]) for t in self.triangles]
        u = unary_union(tris)
        return u


@dataclass
class DesignPlane:
    """A design grade plane: elevation at a point, with optional slopes."""
    elevation: float              # CRS units at (x0, y0)
    x0: float = 0.0
    y0: float = 0.0
    slope_x: float = 0.0          # rise/run
    slope_y: float = 0.0
    name: str = "Design plane"

    def sample(self, x, y) -> np.ndarray:
        x = np.asarray(x, float)
        y = np.asarray(y, float)
        return self.elevation + self.slope_x * (x - self.x0) + self.slope_y * (y - self.y0)


def list_surfaces(path: str) -> list[str]:
    names = []
    for _ev, el in ET.iterparse(path, events=("start",)):
        if _local(el.tag) == "Surface":
            names.append(el.get("name") or f"Surface {len(names) + 1}")
    return names


def read_landxml(path: str, surface_name: str | None = None,
                 source_epsg: int | None = None, target_crs=None,
                 target_unit_m: float = 1.0) -> DesignTIN:
    """Read a TIN surface from LandXML.

    If ``source_epsg`` and ``target_crs`` are given, points are re-projected and
    elevations rescaled from the file's linear unit to ``target_unit_m``.
    """
    tree = ET.parse(path)
    root = tree.getroot()
    file_unit_m = 1.0
    for el in root.iter():
        if _local(el.tag) in ("Metric", "Imperial"):
            lu = (el.get("linearUnit") or "").replace(" ", "").lower()
            file_unit_m = _UNIT_M.get(lu, file_unit_m)
            break
    surf = None
    for el in root.iter():
        if _local(el.tag) == "Surface":
            if surface_name is None or el.get("name") == surface_name:
                surf = el
                break
    if surf is None:
        raise ValueError("No TIN surface found in the LandXML file")
    ids, pts = {}, []
    faces = []
    for el in surf.iter():
        t = _local(el.tag)
        if t == "P":
            vals = [float(v) for v in el.text.split()]
            n, e = vals[0], vals[1]
            zv = vals[2] if len(vals) > 2 else 0.0
            ids[el.get("id")] = len(pts)
            pts.append((e, n, zv))
        elif t == "F":
            if el.get("i") == "1":
                continue
            faces.append(el.text.split()[:3])
    if not pts or not faces:
        raise ValueError("LandXML surface has no points or faces")
    xyz = np.array(pts, float)
    try:
        tri = np.array([[ids[a], ids[b], ids[c]] for a, b, c in faces], int)
    except KeyError:
        # some writers use 1-based sequential indices without id attributes
        tri = np.array([[int(a) - 1, int(b) - 1, int(c) - 1] for a, b, c in faces], int)
    if source_epsg and target_crs is not None:
        from pyproj import CRS, Transformer
        tcrs = CRS.from_user_input(target_crs.to_wkt() if hasattr(target_crs, "to_wkt") else target_crs)
        tf = Transformer.from_crs(CRS.from_epsg(source_epsg), tcrs, always_xy=True)
        xyz[:, 0], xyz[:, 1] = tf.transform(xyz[:, 0], xyz[:, 1])
    xyz[:, 2] *= file_unit_m / target_unit_m
    return DesignTIN(name=surf.get("name") or "Design", xyz=xyz, triangles=tri, unit_m=target_unit_m)


def write_landxml(path: str, xyz: np.ndarray, triangles: np.ndarray, name: str = "Design",
                  imperial: bool = False):
    """Minimal LandXML 1.2 TIN writer (used by the demo generator and exports)."""
    unit = '<Imperial areaUnit="squareFoot" linearUnit="USSurveyFoot" volumeUnit="cubicYard" ' \
           'temperatureUnit="fahrenheit" pressureUnit="inHG"/>' if imperial else \
           '<Metric areaUnit="squareMeter" linearUnit="meter" volumeUnit="cubicMeter" ' \
           'temperatureUnit="celsius" pressureUnit="milliBars"/>'
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2">',
             f"<Units>{unit}</Units>", "<Surfaces>", f'<Surface name="{name}">',
             '<Definition surfType="TIN">', "<Pnts>"]
    for i, (x, y, z) in enumerate(xyz, 1):
        lines.append(f'<P id="{i}">{y:.4f} {x:.4f} {z:.4f}</P>')
    lines.append("</Pnts><Faces>")
    for a, b, c in triangles:
        lines.append(f"<F>{a + 1} {b + 1} {c + 1}</F>")
    lines += ["</Faces>", "</Definition>", "</Surface>", "</Surfaces>", "</LandXML>"]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
