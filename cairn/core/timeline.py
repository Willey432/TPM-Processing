"""Month to month: the same site's surveys in time order, their points for a
side-by-side 3D view, and the screen split between two of them."""
from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np

from .pointcloud import Cloud

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]


def month_label(date: str, short: bool = False) -> str:
    """'2026-04-17' -> 'April 2026' (or 'Apr 2026')."""
    try:
        y, m = int(date[:4]), int(date[5:7])
        name = MONTHS[m - 1]
        return f"{name[:3] if short else name} {y}"
    except (ValueError, IndexError):
        return date or "No date"


@dataclass
class Moment:
    """One survey of the site on the timeline."""
    path: str
    date: str
    name: str
    cloud_path: str = ""
    dsm_path: str = ""
    ortho_path: str = ""
    same_month: bool = False      # another survey of the site is in the same month: show the day too

    @property
    def label(self) -> str:
        day = f"{int(self.date[8:10])} " if self.same_month and len(self.date) >= 10 else ""
        return day + month_label(self.date)

    @property
    def short(self) -> str:
        day = f"{int(self.date[8:10])} " if self.same_month and len(self.date) >= 10 else ""
        return day + month_label(self.date, short=True)

    @property
    def has_points(self) -> bool:
        return bool((self.cloud_path and os.path.exists(self.cloud_path)) or
                    (self.dsm_path and os.path.exists(self.dsm_path)))

    @property
    def source(self) -> str:
        if self.cloud_path and os.path.exists(self.cloud_path):
            return "point cloud"
        if self.dsm_path and os.path.exists(self.dsm_path):
            return "surface"
        return ""


def moments(surveys) -> list[Moment]:
    """SurveyInfo list (any order) -> the ones with something to show, oldest first.

    Two surveys in the same month both stay (labelled by their day)."""
    out = [Moment(s.path, s.date or "", s.name, s.cloud_path, s.dsm_path, s.ortho_path) for s in surveys]
    out = [m for m in out if m.has_points]
    out.sort(key=lambda m: (m.date, m.path))
    months = [m.date[:7] for m in out]
    for m in out:
        m.same_month = months.count(m.date[:7]) > 1
    return out


def surface_points(dsm_path: str, ortho_path: str = "", max_points: int = 1_500_000) -> Cloud:
    """Points from a surface (DSM) grid, coloured from the photo map: for surveys
    without a point cloud."""
    from .surface import Ortho, Surface
    s = Surface(dsm_path)
    try:
        n = max(64, int(np.sqrt(max_points)))
        g = s.overview(n)
        crs = s.crs
    finally:
        s.close()
    xs, ys = g.centers()
    X, Y = np.meshgrid(xs, ys)
    ok = np.isfinite(g.data)
    xyz = np.c_[X[ok], Y[ok], g.data[ok]].astype(np.float64)
    rgb = None
    if ortho_path and os.path.exists(ortho_path):
        o = Ortho(ortho_path)
        try:
            img, b = o.overview(3000)
        finally:
            o.close()
        h, w = img.shape[:2]
        ci = np.clip(((xyz[:, 0] - b[0]) / max(b[2] - b[0], 1e-9) * w).astype(int), 0, w - 1)
        ri = np.clip(((b[3] - xyz[:, 1]) / max(b[3] - b[1], 1e-9) * h).astype(int), 0, h - 1)
        px = img[ri, ci]
        rgb = px[:, :3].copy()
        rgb[px[:, 3] == 0] = (120, 120, 120)
    return Cloud(xyz, rgb, crs, int(ok.sum()))


def load_points(m: Moment, max_points: int = 1_500_000, progress=None) -> Cloud:
    """A survey's points for the split view: its point cloud if it has one, else its surface."""
    if m.cloud_path and os.path.exists(m.cloud_path):
        from .pointcloud import load_cloud_cached
        cache = os.path.join(os.path.dirname(m.path), ".cairn_cache")
        return load_cloud_cached(m.cloud_path, max_points, cache, progress=progress)
    if m.dsm_path and os.path.exists(m.dsm_path):
        return surface_points(m.dsm_path, m.ortho_path, max_points)
    raise FileNotFoundError(f"{m.label}: no point cloud or surface")


def split_side(local_xyz: np.ndarray, mvp: np.ndarray, split: float) -> np.ndarray:
    """True for points drawn LEFT of the screen split.

    local_xyz: (N, 3) float32 positions as drawn; mvp: the 4x4 projection*view
    matrix; split: 0 (left edge) .. 1 (right edge) across the view.
    In clip space a point is left of the line when x/w < s, i.e. x - s*w < 0
    (for points in front of the camera), so one dot product per point decides."""
    s = 2.0 * float(split) - 1.0
    row = (mvp[0] - s * mvp[3]).astype(np.float32)
    w_row = mvp[3].astype(np.float32)
    d = local_xyz @ row[:3] + row[3]
    w = local_xyz @ w_row[:3] + w_row[3]
    return np.where(w > 0, d < 0, d > 0)


def common_origin(a: Cloud, b: Cloud) -> np.ndarray:
    """A shared local origin for two clouds (centre of both, lowest ground)."""
    pts = [c.xyz for c in (a, b) if c is not None and c.count]
    if not pts:
        return np.zeros(3)
    lo = np.min([p.min(axis=0) for p in pts], axis=0)
    hi = np.max([p.max(axis=0) for p in pts], axis=0)
    z = np.concatenate([np.percentile(p[:, 2], [1]) for p in pts])
    return np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, float(z.min())])


def overlap(a: Cloud, b: Cloud) -> float:
    """Fraction of the smaller cloud's footprint shared with the other (0 = different places)."""
    if a is None or b is None or not a.count or not b.count:
        return 0.0
    la, ha = a.xyz[:, :2].min(0), a.xyz[:, :2].max(0)
    lb, hb = b.xyz[:, :2].min(0), b.xyz[:, :2].max(0)
    lo, hi = np.maximum(la, lb), np.minimum(ha, hb)
    inter = np.prod(np.clip(hi - lo, 0, None))
    small = min(np.prod(ha - la), np.prod(hb - lb))
    return float(inter / small) if small > 0 else 0.0
