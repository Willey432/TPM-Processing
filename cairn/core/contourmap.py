"""Contour map of a site (quarry benches, faces and floors): contour lines at a regular interval,
bolder index lines with their elevations written on them, on a tinted relief, a photo or plain paper."""
from __future__ import annotations

import math
import os

import matplotlib
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure
from scipy import ndimage

from . import units as U
from .mapping import AXIS, HAIR, INK, INK2, PAGE, SURFACE, _fit_aspect, _north_arrow, _rc, _scale_bar
from .surface import hillshade

BACKDROPS = {"tint": "Elevation colours", "photo": "Photo", "hillshade": "Shaded relief", "plain": "Plain"}
SURFACES = {"auto": "Ground (DTM) if there is one", "dtm": "Ground (DTM)", "dsm": "Surface (DSM)"}
PAPER = {"letter": ("Letter, landscape (11 × 8.5 in)", (11.0, 8.5)),
         "tabloid": ("Tabloid, landscape (17 × 11 in)", (17.0, 11.0))}
MAX_CELLS = 1800            # the surface is read at about this many cells across
# low ground in cool greens, up through tans to pale high ground: muted, so the lines read on it
TINT = LinearSegmentedColormap.from_list(
    "tpm_tint", ["#6f9e8a", "#a9c79a", "#dfe3b0", "#e9d3a4", "#d8b487", "#c3a08a", "#efe7e2"])
MINOR_INK = "#8a6a4a"
MAJOR_INK = "#3d2a17"


def auto_interval(relief: float) -> tuple[float, int]:
    """(contour interval, index every n) for a site with ``relief`` of height (display units):
    about 25 lines over the whole height, index lines on round numbers."""
    raw = max(relief, 1e-6) / 25.0
    mag = 10 ** math.floor(math.log10(raw))
    # contour steps are 1, 2 or 5 times a power of ten: the one nearest to 25 lines
    step = min((m * mag for m in (1, 2, 5, 10)), key=lambda v: abs(math.log(v / raw)))
    return float(round(step, 10)), 5


def _smooth(z: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian smoothing that leaves holes (NaN) as holes and does not drag their edges down."""
    ok = np.isfinite(z)
    if sigma <= 0 or not ok.any():
        return z
    num = ndimage.gaussian_filter(np.where(ok, z, 0.0), sigma)
    den = ndimage.gaussian_filter(ok.astype(float), sigma)
    out = num / np.maximum(den, 1e-9)
    out[~ok] = np.nan
    return out


def _line_length(xy: np.ndarray) -> float:
    return float(np.hypot(*np.diff(xy, axis=0).T).sum()) if len(xy) > 1 else 0.0


def _labels(ax, lines, spacing, min_gap, placed, fontsize, color):
    """Write each line's elevation along it, turned to follow it, every ``spacing`` (CRS units)."""
    import matplotlib.patheffects as pe
    n = 0
    for lev, xy in lines:
        seg = np.hypot(*np.diff(xy, axis=0).T)
        cum = np.r_[0.0, np.cumsum(seg)]
        total = cum[-1]
        if total < 0.35 * spacing:
            continue
        for at in np.arange(min(spacing / 2, total / 2), total, spacing):
            i = int(np.searchsorted(cum, at))
            i = min(max(i, 1), len(xy) - 1)
            x, y = xy[i]
            if any((x - a) ** 2 + (y - b) ** 2 < min_gap ** 2 for a, b in placed):
                continue
            j0, j1 = max(i - 3, 0), min(i + 3, len(xy) - 1)
            dx, dy = xy[j1] - xy[j0]
            ang = math.degrees(math.atan2(dy, dx))
            if ang > 90:
                ang -= 180
            elif ang < -90:
                ang += 180
            ax.text(x, y, f"{lev:,.{_decimals(lev)}f}", rotation=ang, rotation_mode="anchor", ha="center",
                    va="center", fontsize=fontsize, color=color, zorder=12, clip_on=True,
                    path_effects=[pe.withStroke(linewidth=2.4, foreground=SURFACE)])
            placed.append((x, y))
            n += 1
    return n


def _decimals(v: float) -> int:
    for d in range(0, 3):
        if abs(v * 10 ** d - round(v * 10 ** d)) < 1e-6:
            return d
    return 2


def contour_levels(z: np.ndarray, interval: float, xs, ys, min_len: float, major_every: int):
    """[(level, is_index, xy array)] of the lines of a grid in display units; lines shorter than
    ``min_len`` (CRS units: little rings around a rock or a car) are left out."""
    import contourpy
    gen = contourpy.contour_generator(xs, ys, np.ma.masked_invalid(z), line_type="Separate")
    lo = math.ceil(np.nanmin(z) / interval)
    hi = math.floor(np.nanmax(z) / interval)
    out = []
    for k in range(lo, hi + 1):
        lev = k * interval
        major = k % major_every == 0
        for seg in gen.lines(lev):
            if len(seg) >= 2 and _line_length(seg) >= (0.5 if major else 1.0) * min_len:
                out.append((round(lev, 6), major, np.asarray(seg, float)))
    return out


def render_contour_map(project, path: str | None = None, interval: float | None = None, major_every: int = 5,
                       surface: str = "auto", backdrop: str = "tint", label_all: bool = False,
                       paper: str = "letter", dpi: int = 200, bounds=None, progress=None,
                       layout: str = "page", size=None):
    """Render a contour map of the project's site. ``interval`` is in the project's length units
    (None = pick one). ``layout`` "page" is the whole page as printed (title, legend, notes); "map" is
    the map alone, filling a figure of ``size`` (inches, default the page's). Opens its own copies of the
    surfaces (safe off the GUI thread) and closes them. Returns (Figure, info dict)."""
    from .surface import Ortho, Surface
    units = project.unit_system
    use_dtm = surface == "dtm" or (surface == "auto" and project.dtm_path and os.path.exists(project.dtm_path))
    src_path = project.dtm_path if use_dtm else project.dsm_path
    if not src_path or not os.path.exists(src_path):
        raise ValueError("There is no surface to draw contours from: process the flight or import a DSM first.")
    say = progress or (lambda *_: None)
    s = Surface(src_path)
    try:
        unit_m = s.unit_m
        b0 = tuple(bounds) if bounds else tuple(s.bounds)
        span = max(b0[2] - b0[0], b0[3] - b0[1])
        cell = max(s.res, span / MAX_CELLS)
        say(10, "Reading the surface")
        g = s.read(b0, cell)
        crs = s.crs
    finally:
        s.close()
    z = units.length_from_m(g.data * unit_m)          # elevations in the project's units
    if not np.isfinite(z).any():
        raise ValueError("The surface has no heights in it.")
    cell_m = g.cell * unit_m
    # smooth out gravel, ruts and (on a DSM) machines: about a metre, more on a DSM
    z = _smooth(z, max(0.7, (1.0 if use_dtm else 1.6) / cell_m))
    lo, hi = np.nanpercentile(z, [0.5, 99.5])
    if interval is None or interval <= 0:
        interval, major_every = auto_interval(hi - lo)
    major_every = max(1, int(major_every))
    xs, ys = g.centers()
    say(35, "Tracing contours")
    lines = contour_levels(z, interval, xs, ys, span / 150.0, major_every)

    say(60, "Drawing")
    w, h = PAPER.get(paper, PAPER["letter"])[1]
    page = layout != "map"
    if not page and size:
        w, h = float(size[0]), float(size[1])
    title_block = page
    zmin, zmax = float(np.nanmin(z)), float(np.nanmax(z))
    with _rc():
        fig = Figure(figsize=(w, h), dpi=dpi, facecolor=SURFACE)
        FigureCanvasAgg(fig)
        top = 0.88
        map_rect = [0.015, 0.03, 0.76, top - 0.04] if page else [0.0, 0.0, 1.0, 1.0]
        ax = fig.add_axes(map_rect)
        b = _fit_aspect(g.bounds, (map_rect[2] * w) / (map_rect[3] * h))
        ax.set_facecolor(PAGE if backdrop != "plain" else SURFACE)
        gb = g.bounds
        ext = (gb[0], gb[2], gb[1], gb[3])
        valid = np.isfinite(z)
        bg_name = BACKDROPS.get(backdrop, backdrop)
        im = None
        if backdrop in ("tint", "hillshade"):
            hs = hillshade(g.data, g.cell, z_factor=1.0)
            shade = 0.55 + 0.45 * np.nan_to_num(hs, nan=1.0)
            if backdrop == "tint":
                rgb = TINT((np.clip(z, lo, hi) - lo) / max(hi - lo, 1e-9))[..., :3] * shade[..., None]
                im = ax.imshow(np.clip(z, lo, hi), extent=ext, cmap=TINT, vmin=lo, vmax=hi, alpha=0.0)
            else:
                rgb = np.dstack([0.35 + 0.6 * np.nan_to_num(hs, nan=1.0)] * 3)
            rgb = rgb * 0.8 + 0.2                    # paler, so the lines and numbers read on it
            ax.imshow(np.dstack([rgb, valid.astype(float)]), extent=ext, origin="upper", zorder=0,
                      interpolation="bilinear")
        elif backdrop == "photo":
            if project.ortho_path and os.path.exists(project.ortho_path):
                o = Ortho(project.ortho_path)
                try:
                    img, ob = o.overview(2600)
                finally:
                    o.close()
                rgb = img[..., :3].astype(float) / 255.0
                rgb = 0.55 * rgb + 0.45                  # a white veil over the photo
                ax.imshow(np.dstack([rgb, img[..., 3:4].astype(float) / 255.0]), extent=(ob[0], ob[2], ob[1], ob[3]),
                          origin="upper", zorder=0, interpolation="bilinear")
            else:
                bg_name = "Plain (no photo)"
        minors = [xy for _l, m, xy in lines if not m]
        majors = [xy for _l, m, xy in lines if m]
        ax.add_collection(LineCollection(minors, colors=MINOR_INK, linewidths=0.4, alpha=0.85, zorder=5))
        ax.add_collection(LineCollection(majors, colors=MAJOR_INK, linewidths=1.05, zorder=6))
        # elevations on the index lines (and on the others when asked)
        placed: list = []
        vb = (b[2] - b[0])
        _labels(ax, [(l, xy) for l, m, xy in lines if m], vb / 4.5, vb / 22, placed, 6.5, MAJOR_INK)
        if label_all:
            _labels(ax, [(l, xy) for l, m, xy in lines if not m], vb / 4.5, vb / 18, placed, 5.5, MINOR_INK)
        ax.set_xlim(b[0], b[2])
        ax.set_ylim(b[1], b[3])
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_edgecolor(AXIS)
            sp.set_linewidth(0.8)
        _scale_bar(ax, b, unit_m, units)
        _north_arrow(ax, b)
        if not page:
            for sp in ax.spines.values():
                sp.set_visible(False)
    with _rc():
        if page:
            _legend_and_notes(fig, project, units, interval, major_every, zmin, zmax, use_dtm, im, crs, bg_name, top,
                              title_block)
        if path:
            say(85, "Saving")
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            fig.savefig(path, dpi=dpi, facecolor=SURFACE)
    info = {"interval": interval, "major_every": major_every, "surface": "dtm" if use_dtm else "dsm",
            "lines": len(lines), "index_lines": len(majors), "min": zmin, "max": zmax,
            "bounds": tuple(float(v) for v in b), "layout": "page" if page else "map"}
    return fig, info


def _legend_and_notes(fig, project, units, interval, major_every, zmin, zmax, use_dtm, im, crs, bg_name, top,
                      title_block):
    """The page's legend column, footer line and title block."""
    lu = units.length
    lax = fig.add_axes([0.79, 0.05, 0.195, top - 0.08])
    lax.set_axis_off()
    lax.set_xlim(0, 1)
    lax.set_ylim(0, 1)
    y = 0.985
    lax.text(0, y, "Contours", fontsize=11, fontweight="bold", va="top", color=INK)
    y -= 0.08
    lax.plot([0, 0.16], [y, y], color=MAJOR_INK, lw=1.4)
    lax.text(0.21, y, f"Index contour, every {interval * major_every:g} {lu}\n(elevation written on it)",
             fontsize=7.5, va="center", color=INK)
    y -= 0.075
    lax.plot([0, 0.16], [y, y], color=MINOR_INK, lw=0.6)
    lax.text(0.21, y, f"Contour, every {interval:g} {lu}", fontsize=7.5, va="center", color=INK)
    y -= 0.075
    facts = [("Lowest", f"{zmin:,.1f} {lu}"), ("Highest", f"{zmax:,.1f} {lu}"),
             ("Relief", f"{zmax - zmin:,.1f} {lu}"),
             ("Drawn from", "Ground (DTM):\ntrees, buildings and\nmachines left out" if use_dtm
              else "Surface (DSM):\neverything the\ndrone saw")]
    for k, v in facts:
        lax.text(0, y, k, fontsize=7.5, color=INK2, va="top")
        lax.text(0.42, y, v, fontsize=7.5, color=INK, va="top")
        y -= 0.045 * (1 + v.count("\n"))
    if im is not None:
        cax = fig.add_axes([0.79, 0.05 + (top - 0.08) * (y - 0.12), 0.18, 0.018])
        cb = fig.colorbar(im, cax=cax, orientation="horizontal")
        cb.solids.set_alpha(1.0)
        cb.outline.set_edgecolor(AXIS)
        cb.ax.tick_params(labelsize=6.5, colors=INK2, length=2)
        cax.set_title(f"Elevation ({lu})", fontsize=7.5, color=INK, loc="left", pad=3)
    from .surface import crs_label
    fig.text(0.015, 0.008, f"Grid north up  ·  {crs_label(crs)}  ·  Elevations in {lu}, as processed"
             f"  ·  Background: {bg_name}", fontsize=6.5, color=INK2)
    if title_block:
        r = project.report
        fig.text(0.015, 0.955, r.site or project.name, fontsize=17, fontweight="bold", color=INK, va="center")
        sub = "  ·  ".join(x for x in [r.customer, f"Survey date {project.survey_date()}",
                                       f"Contour map, {interval:g} {lu} interval"] if x)
        fig.text(0.015, 0.915, sub, fontsize=10, color=INK2, va="center")
        if r.company:
            fig.text(0.985, 0.955, r.company, fontsize=10, fontweight="bold", color=INK, ha="right", va="center")
        if r.company_contact:
            fig.text(0.985, 0.915, r.company_contact, fontsize=8.5, color=INK2, ha="right", va="center")
        fig.add_artist(matplotlib.lines.Line2D([0.015, 0.985], [0.89, 0.89], color=HAIR, lw=1.0,
                                               transform=fig.transFigure))
