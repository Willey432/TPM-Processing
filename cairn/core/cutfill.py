"""Cut / fill between two surfaces.

Two modes, so the words on the report always mean what the customer expects:

``design``  current survey vs a design/target grade.
            current ABOVE design  -> CUT  (material to excavate)
            current BELOW design  -> FILL (material to place)
``change``  current survey vs an earlier survey (period change).
            current ABOVE earlier -> FILL (material added / stockpiled)
            current BELOW earlier -> CUT  (material removed / shipped)

Red is always cut and blue is always fill on the maps.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import box

from .surface import Grid, Surface
from .volumes import clean_polygon, polygon_mask

MODES = {
    "design": "Survey vs design grade",
    "change": "Survey vs earlier survey (change)",
}


@dataclass
class RegionTotals:
    name: str
    cut_m3: float = 0.0
    fill_m3: float = 0.0
    cut_area_m2: float = 0.0
    fill_area_m2: float = 0.0
    area_m2: float = 0.0

    @property
    def net_m3(self) -> float:
        return self.fill_m3 - self.cut_m3


@dataclass
class CutFillResult:
    mode: str
    reference_label: str
    cell_m: float
    tolerance_m: float
    total: RegionTotals
    regions: list[RegionTotals] = field(default_factory=list)
    max_cut_m: float = 0.0
    max_fill_m: float = 0.0
    coverage_pct: float = 100.0
    # map layers (CRS grid) -------------------------------------------------
    grid: Grid | None = None          # signed cut(-)/fill(+) depth in metres
    boundary: list | None = None
    warnings: list[str] = field(default_factory=list)


def compute_cutfill(current: Surface, reference, mode: str = "design",
                    boundary=None, cell: float | None = None, tolerance_m: float = 0.0,
                    regions: list[tuple[str, list]] | None = None,
                    reference_label: str = "") -> CutFillResult:
    """``reference`` is a Surface, DesignTIN, DesignPlane or a float elevation
    (CRS vertical units).  ``boundary`` is an optional polygon (CRS coords).
    ``cell`` in CRS units (default: max(native, 10 cm)).
    """
    u = current.unit_m
    cell = cell or max(current.res, 0.10 / u)
    if boundary:
        poly = clean_polygon(boundary)
    else:
        rb = None
        if isinstance(reference, Surface):
            rb = reference.bounds
        elif hasattr(reference, "bounds") and not isinstance(reference, (int, float)):
            rb = reference.bounds
        cb = current.bounds
        b = cb if rb is None else (max(cb[0], rb[0]), max(cb[1], rb[1]), min(cb[2], rb[2]), min(cb[3], rb[3]))
        if b[2] <= b[0] or b[3] <= b[1]:
            raise ValueError("The surfaces do not overlap")
        poly = box(*b)
    grid = current.read(poly.bounds, cell)
    mask = polygon_mask(poly, grid)
    xs, ys = grid.mesh()
    px, py = xs[mask], ys[mask]
    if isinstance(reference, (int, float)):
        ref = np.full(px.shape, float(reference))
    else:
        ref = reference.sample(px, py)
    cur = grid.data[mask]
    d = cur - ref                                 # CRS units, +ve = current above reference
    valid = ~np.isnan(d)
    coverage = 100.0 * valid.mean() if valid.size else 0.0
    d_m = d * u
    if tolerance_m > 0:
        d_m = np.where(np.abs(d_m) < tolerance_m, 0.0, d_m)
    # signed: negative = cut, positive = fill
    signed = -d_m if mode == "design" else d_m
    out = np.full(grid.shape, np.nan)
    out[mask] = signed
    ca_m2 = grid.cell_area * u * u

    def totals(name, sel):
        s = signed[sel & valid]
        return RegionTotals(
            name=name,
            cut_m3=float(-s[s < 0].sum() * ca_m2),
            fill_m3=float(s[s > 0].sum() * ca_m2),
            cut_area_m2=float((s < 0).sum() * ca_m2),
            fill_area_m2=float((s > 0).sum() * ca_m2),
            area_m2=float((sel & valid).sum() * ca_m2),
        )

    allsel = np.ones(px.shape, bool)
    res = CutFillResult(mode=mode, reference_label=reference_label, cell_m=grid.cell * u,
                        tolerance_m=tolerance_m, total=totals("Total", allsel),
                        coverage_pct=coverage, grid=Grid(out, grid.transform, grid.crs),
                        boundary=list(poly.exterior.coords))
    sv = signed[valid]
    if sv.size:
        res.max_cut_m = float(max(0.0, -sv.min()))
        res.max_fill_m = float(max(0.0, sv.max()))
    if coverage < 95:
        res.warnings.append(f"Only {coverage:.1f}% of the area has data on both surfaces")
    if regions:
        from shapely.geometry import Point  # noqa: F401
        cell_mask_index = np.flatnonzero(mask)
        for name, coords in regions:
            try:
                rp = clean_polygon(coords)
            except ValueError:
                continue
            rm = polygon_mask(rp, grid)
            sel = rm.ravel()[cell_mask_index]
            res.regions.append(totals(name, sel))
    return res
