"""Elevation colouring that shows the small changes on a flat yard.

A quarry or yard may span 300 m of ground yet vary only a few metres in
elevation. A straight min-to-max colour ramp spends most of its colours on
the few highest and lowest cells, so the yard comes out one flat colour.

Options:

* **stretch**
  * ``equalize`` (default): histogram equalisation. Each colour step covers
    the same *area* of the site, so wherever most of the ground sits, that is
    where the colour changes fastest.
  * ``percentile``: a linear stretch between the 2nd and 98th percentiles.
  * ``manual``: a linear stretch between two elevations you choose.
* **detrend**: remove the overall tilt of the site (a best-fit plane), so a
  yard that drains 3 m from one end to the other doesn't use the whole colour
  scale on that slope.
* **scale**: Viridis (perceptually even, colour-blind safe, many distinct
  colours), Cividis, Blue (one hue, light to dark) or Gray.
* **relief**: strength of the hillshade blended over the colours (0 to 1).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

SCALES = ["Viridis", "Cividis", "Blue", "Gray"]
STRETCHES = {"equalize": "Equalized (most contrast)", "percentile": "Linear, 2–98 %", "manual": "Linear, custom range"}


@dataclass
class ElevationStyle:
    stretch: str = "equalize"
    scale: str = "Viridis"
    relief: float = 0.6
    detrend: bool = False
    lo: float | None = None      # manual range in DSM units
    hi: float | None = None

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        s = cls()
        for k, v in (d or {}).items():
            if hasattr(s, k):
                setattr(s, k, v)
        if s.stretch not in STRETCHES:
            s.stretch = "equalize"
        if s.scale not in SCALES:
            s.scale = "Viridis"
        s.relief = float(min(max(float(s.relief), 0.0), 1.0))
        s.detrend = bool(s.detrend in (True, "true", "1", 1))
        return s


def colormap(name: str):
    import matplotlib
    from .mapping import HEIGHT_CMAP
    if name == "Blue":
        return HEIGHT_CMAP
    if name == "Gray":
        from matplotlib.colors import LinearSegmentedColormap
        return LinearSegmentedColormap.from_list("cairn_gray", ["#f2f2f2", "#1e1e1e"])
    return matplotlib.colormaps[name.lower()]


def plane(z: np.ndarray, cell: float) -> np.ndarray:
    """Best-fit plane through the valid cells (same shape as z)."""
    rows, cols = z.shape
    yy, xx = np.mgrid[0:rows, 0:cols]
    v = ~np.isnan(z)
    if v.sum() < 10:
        return np.zeros_like(z)
    step = max(1, int(np.sqrt(v.sum() / 20000)))
    sub = v[::step, ::step]
    A = np.column_stack([xx[::step, ::step][sub], yy[::step, ::step][sub], np.ones(sub.sum())])
    coef, *_ = np.linalg.lstsq(A, z[::step, ::step][sub], rcond=None)
    pl = coef[0] * xx + coef[1] * yy
    return pl - np.nanmean(pl[v])


class ElevationRamp:
    """Maps elevations to 0..1 for the chosen stretch; also gives legend ticks."""

    def __init__(self, values: np.ndarray, style: ElevationStyle):
        v = values[~np.isnan(values)]
        self.style = style
        if v.size == 0:
            v = np.array([0.0, 1.0])
        if style.stretch == "manual" and style.lo is not None and style.hi is not None and style.hi > style.lo:
            self.xp = np.array([style.lo, style.hi], float)
        elif style.stretch == "percentile":
            lo, hi = np.percentile(v, [2, 98])
            self.xp = np.array([lo, hi if hi > lo else lo + 1e-6], float)
        else:
            if v.size > 400000:
                v = np.random.default_rng(0).choice(v, 400000, replace=False)
            q = np.quantile(v, np.linspace(0.005, 0.995, 129))
            q = np.maximum.accumulate(q)
            q = q + np.arange(q.size) * 1e-9 * max(1.0, abs(q[-1]))   # strictly increasing
            self.xp = q
        self.fp = np.linspace(0.0, 1.0, self.xp.size)

    def __call__(self, z):
        return np.interp(z, self.xp, self.fp)

    def ticks(self, n: int = 5):
        """(position 0..1, value) pairs for a legend."""
        pos = np.linspace(0, 1, n)
        return list(zip(pos, np.interp(pos, self.fp, self.xp)))


def elevation_rgba(z: np.ndarray, cell: float, style: ElevationStyle, hs: np.ndarray | None = None,
                   ramp: ElevationRamp | None = None):
    """RGBA uint8 image and the ramp used (for the legend). ``ramp``: one worked out before, from the whole
    site (a map tile is coloured as the rest of the map is)."""
    from .surface import hillshade
    zz = z - plane(z, cell) if style.detrend else z
    if ramp is None:
        ramp = ElevationRamp(zz, style)
    t = ramp(np.where(np.isnan(zz), 0, zz))
    rgba = (colormap(style.scale)(t) * 255.0)
    if style.relief > 0:
        if hs is None:
            hs = hillshade(z, cell)
        # relief 0..1: blend from flat colour to a strong hillshade
        shade = 1.0 + style.relief * (np.nan_to_num(hs, nan=0.7) * 1.25 - 0.875)
        rgba[..., :3] = np.clip(rgba[..., :3] * shade[..., None], 0, 255)
    rgba[..., 3] = np.where(np.isnan(z), 0, 255)
    return rgba.astype(np.uint8), ramp
