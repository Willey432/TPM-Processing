"""Where the sun was when the site was flown, and the shadows it cast.

The photo map is a picture taken in sunlight: walls, piles and machines throw shadows, and a slope facing
the sun is brighter than one facing away. Knowing where the sun was (from the time the photos were taken and
where the site is) and the shape of the ground (the surface), the shadows can be worked out, so that a patch
in shadow is never taken for a darker material, and a dark patch in full sun is never excused as shadow.

The drone's clock gives local time with no time zone, so every likely time zone is tried and the one whose
shadows match the photo map is kept (which also catches a drone whose clock was wrong). On an overcast day
there are no clear shadows to match: then nothing is assumed about the sun.
"""
from __future__ import annotations

import math
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

SUN_MIN_ELEVATION = 4.0      # degrees: lower than this, the sun is behind something at the horizon anyway
SUN_REACH_M = 60.0           # shadows are followed this far at most
SUN_MIN_SCORE = 0.25         # the shadows match the dark ground at least this well (a correlation): a sunny day
SUN_MIN_SHADE = 0.01         # ... over at least this share of the ground looked at
SUN_FIT_CELLS = 400          # the fit is made on a grid about this many cells across
SUN_FIT_SPAN_M = 160.0       # ... over at most this much of the site (around its middle)
SUN_AGREE = 0.8             # the photos' time is used when its shadows match nearly as well as the best (this share)


@dataclass
class Sun:
    azimuth: float           # degrees clockwise from north, where the sun was
    elevation: float         # degrees above the horizon
    how: str = ""            # "photos" (their time and place) or "shadows" (from the photo map alone)
    score: float = 0.0       # how well the shadows worked out match the photo map
    when: str = ""           # local time the photos were taken (from the photos)

    def describe(self) -> str:
        where = f"sun {self.elevation:.0f}° up, from {_compass(self.azimuth)} ({self.azimuth:.0f}°)"
        if self.how == "photos":
            return f"{where}, from the photos' time ({self.when}) and place"
        return f"{where}, from the shadows in the photo map"


def _compass(az: float) -> str:
    names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
    return names[int(((az % 360) + 22.5) // 45) % 8]


def sun_position(when_utc: datetime, lat: float, lon: float) -> tuple[float, float]:
    """(azimuth, elevation) in degrees at a time (UTC) and place (NOAA's approximate equations; good to a
    fraction of a degree, far better than shadows on a surface can be seen)."""
    n = when_utc.timetuple().tm_yday
    h = when_utc.hour + when_utc.minute / 60 + when_utc.second / 3600
    g = 2 * math.pi / 365 * (n - 1 + (h - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    ha = math.radians((h * 60 + eqt + 4 * lon) / 4 - 180)
    la = math.radians(lat)
    ce = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    el = math.degrees(math.asin(max(-1.0, min(1.0, ce))))
    az = math.degrees(math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(decl) * math.cos(la))) + 180
    return az % 360, el


def shadows(z_m: np.ndarray, cell_m: float, azimuth: float, elevation: float,
            reach_m: float = SUN_REACH_M) -> np.ndarray:
    """Cells in shadow: something between them and the sun stands above the line to it. ``z_m``: heights
    (metres, NaN where there is none; rows run south) on cells ``cell_m`` across."""
    z = np.where(np.isfinite(z_m), z_m, -np.inf)
    rows, cols = z.shape
    if elevation <= 0:
        return np.isfinite(z_m)
    t = math.tan(math.radians(elevation))
    top = float(np.nanmax(z_m)) if np.isfinite(z_m).any() else 0.0
    low = float(np.nanmin(z_m)) if np.isfinite(z_m).any() else 0.0
    reach = min(reach_m, (top - low) / t + cell_m)
    dr, dc = -math.cos(math.radians(azimuth)), math.sin(math.radians(azimuth))   # towards the sun
    out = np.zeros(z.shape, bool)
    step = 0.7                                    # (cells: fine enough not to step over a thin wall)
    k, seen = 1, set()
    while k * step * cell_m <= reach:
        oy, ox = int(round(k * step * dr)), int(round(k * step * dc))
        k += 1
        if (oy, ox) in seen or (oy == 0 and ox == 0):
            continue
        seen.add((oy, ox))
        if abs(oy) >= rows or abs(ox) >= cols:
            break
        d = math.hypot(oy, ox) * cell_m
        # z at (r + oy, c + ox) above z at (r, c) by more than d * t
        a = z[max(oy, 0):rows + min(oy, 0), max(ox, 0):cols + min(ox, 0)]
        b = z[max(-oy, 0):rows + min(-oy, 0), max(-ox, 0):cols + min(-ox, 0)]
        out[max(-oy, 0):rows + min(-oy, 0), max(-ox, 0):cols + min(-ox, 0)] |= a > b + d * t + 0.05
    return out & np.isfinite(z_m)


def facing(z_m: np.ndarray, cell_m: float, azimuth: float, elevation: float) -> np.ndarray:
    """How directly each cell faces the sun, as the share of the light flat ground gets (1 on the flat, more
    on a slope turned to the sun, less on one turned away; 0 where the sun only grazes it or is behind it)."""
    z = np.where(np.isfinite(z_m), z_m, np.nanmedian(z_m) if np.isfinite(z_m).any() else 0.0)
    gy, gx = np.gradient(z, cell_m)                # gy: per row (rows run south)
    a, e = math.radians(azimuth), math.radians(elevation)
    sx, sy, sz = math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)   # east, north, up
    cos_i = (-gx * sx + gy * sy + sz) / np.sqrt(1 + gx * gx + gy * gy)
    return np.clip(cos_i / max(sz, 1e-3), 0.0, None)


def _score(shade: np.ndarray, bright: np.ndarray, ok: np.ndarray) -> float:
    """How well the shadows worked out match the dark ground of the photo map: the correlation between being
    in shadow and being dark (so too little shadow, or too much, scores lower than the right amount)."""
    s, lit = shade & ok, ~shade & ok
    if s.sum() < max(30, SUN_MIN_SHADE * ok.sum()) or lit.sum() < 30:
        return 0.0
    b = bright[ok]
    lo, hi = np.percentile(b, (2, 98))
    b = np.clip(b, lo, hi)
    sd = float(b.std())
    if sd <= 0:
        return 0.0
    p = s.sum() / ok.sum()
    bs = np.clip(bright[s], lo, hi)
    bl = np.clip(bright[lit], lo, hi)
    return float((bl.mean() - bs.mean()) / sd * np.sqrt(p * (1 - p)))


def _fit_grid(surface, ortho_path: str):
    """Heights (m) and photo brightness on one coarse grid over the middle of the site."""
    from .detect import _ortho_on_grid
    x0, y0, x1, y1 = surface.bounds
    u = surface.unit_m
    span = SUN_FIT_SPAN_M / u
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    b = (max(x0, cx - span / 2), max(y0, cy - span / 2), min(x1, cx + span / 2), min(y1, cy + span / 2))
    cell = max(surface.res, max(b[2] - b[0], b[3] - b[1]) / SUN_FIT_CELLS)
    g = surface.read(b, cell)
    rgb = _ortho_on_grid(ortho_path, g, surface.crs)
    if rgb is None:
        return None
    bright = rgb.mean(axis=-1)
    ok = np.isfinite(g.data) & np.isfinite(bright)
    if ok.sum() < 500:
        return None
    return g.data * u, g.cell * u, bright, ok, g


def _photo_time_place(photos, surface) -> tuple[datetime, float, float] | None:
    """The middle of the flight (local time, from the photos) and where it was (from them, or the site)."""
    times, lats, lons = [], [], []
    for m in photos or ():
        ts = getattr(m, "timestamp", "") or ""
        try:
            times.append(datetime.fromisoformat(ts[:19]))
        except ValueError:
            continue
        if getattr(m, "lat", None) is not None and getattr(m, "lon", None) is not None:
            lats.append(m.lat)
            lons.append(m.lon)
    if not times:
        return None
    times.sort()
    mid = times[len(times) // 2]
    if lats:
        return mid, float(np.median(lats)), float(np.median(lons))
    try:
        from pyproj import Transformer
        x0, y0, x1, y1 = surface.bounds
        lon, lat = Transformer.from_crs(surface.crs, "EPSG:4326", always_xy=True).transform((x0 + x1) / 2,
                                                                                             (y0 + y1) / 2)
        return mid, float(lat), float(lon)
    except Exception:  # noqa: BLE001
        return None


def find_sun(surface, ortho_path: str, photos=()) -> Sun | None:
    """Where the sun was during the flight, checked against the shadows in the photo map. None on an
    overcast day (no clear shadows), or with no photo map."""
    if not ortho_path or not os.path.exists(ortho_path):
        return None
    fit = _fit_grid(surface, ortho_path)
    if fit is None:
        return None
    z, cell, bright, ok, _g = fit

    def score(az, el):
        if el < SUN_MIN_ELEVATION:
            return 0.0
        return _score(shadows(z, cell, az, el), bright, ok)

    best = None
    tp = _photo_time_place(photos, surface)
    if tp is not None:
        local, lat, lon = tp
        zone = round(lon / 15)
        for off in range(zone - 2, zone + 3):     # (the drone's clock: local time, zone unknown; summer time)
            utc = local - timedelta(hours=off)
            az, el = sun_position(utc, lat, lon)
            sc = score(az, el)
            if best is None or sc > best.score:
                best = Sun(az, el, "photos", sc, local.strftime("%Y-%m-%d %H:%M"))
    # the shadows alone (also the check on the photos' time: a clock set wrong, or to another day)
    coarse = [(score(az, el), az, el) for az in range(0, 360, 15) for el in (12, 20, 30, 42, 58)]
    sc, az, el = max(coarse)
    if sc < SUN_MIN_SCORE:
        return None                     # overcast: no clear shadows
    fine = [(score(a, e), a, e) for a in (az - 7.5, az, az + 7.5) for e in (el - 5, el, el + 5)]
    sc, az, el = max(fine)
    if best is not None and best.score >= max(SUN_MIN_SCORE, SUN_AGREE * sc):
        return best
    return Sun(az % 360, el, "shadows", sc)


# ------------------------------------------------------------------ the sun of each photo map
_known: dict = {}
_lock = threading.Lock()
_fitting = threading.Lock()


def _key(ortho_path: str):
    try:
        return os.path.abspath(ortho_path), os.path.getmtime(ortho_path)
    except OSError:
        return None


def for_survey(surface, ortho_path: str | None, photos=()) -> Sun | None:
    """The sun for this photo map (worked out once; detection then uses it, see ``known``)."""
    if not ortho_path:
        return None
    k = _key(ortho_path)
    if k is None:
        return None
    with _fitting:                                  # (searches measure piles at once: one works it out)
        with _lock:
            if k in _known:
                return _known[k]
        try:
            s = find_sun(surface, ortho_path, photos)
        except Exception:  # noqa: BLE001
            s = None
        with _lock:
            _known[k] = s
    return s


def known(ortho_path: str | None) -> Sun | None:
    """The sun worked out for this photo map, if it has been (and it was a sunny day)."""
    k = _key(ortho_path) if ortho_path else None
    with _lock:
        return _known.get(k) if k is not None else None


def remember(ortho_path: str, sun: Sun | None) -> None:
    k = _key(ortho_path)
    if k is not None:
        with _lock:
            _known[k] = sun


def light(z_m: np.ndarray, cell_m: float, sun: Sun) -> tuple[np.ndarray, np.ndarray]:
    """(in shadow, how directly it faces the sun) for each cell, for detection."""
    from scipy import ndimage
    f = facing(z_m, cell_m, sun.azimuth, sun.elevation)
    sh = shadows(z_m, cell_m, sun.azimuth, sun.elevation) | (f <= 0.05)    # (turned away: its own shade)
    sh = ndimage.binary_opening(sh)                                     # (lone cells: noise in the surface)
    return sh, f
