"""Customer map rendering (PNG / embedded in PDF and XLSX).

Color rules used here:
* materials    - categorical slots in a fixed order (see project.MATERIAL_COLORS),
                 always paired with a numbered label and a legend/table, so
                 identity never depends on color alone;
* pile height  - one-hue sequential ramp (light = low, dark = high);
* cut / fill   - diverging: red = cut, blue = fill, neutral gray = on grade.
Text is always drawn in neutral ink, never in a series color.
"""
from __future__ import annotations

import math
from datetime import datetime

import matplotlib
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import LinearSegmentedColormap, ListedColormap, to_rgb
from matplotlib.figure import Figure
from matplotlib.patches import Polygon as MplPolygon, Rectangle, FancyArrow
from shapely.geometry import Polygon

from . import units as U
from .surface import hillshade
from .project import ink_on, valid_color

INK = "#191919"
INK2 = "#666666"
HAIR = "#e7e7e7"
AXIS = "#c2c2c2"
SURFACE = "#ffffff"
PAGE = "#f9f9f9"

SEQ_BLUE = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced",
            "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"]
HEIGHT_CMAP = LinearSegmentedColormap.from_list("cairn_height", SEQ_BLUE)
# diverging: red (cut) <- gray -> blue (fill); equal steps per arm
CUTFILL_CMAP = LinearSegmentedColormap.from_list(
    "cairn_cutfill", ["#9e2324", "#ec4647", "#f5a5a5", "#efefef", "#9dc8f7", "#338ced", "#0f4a96"])

FONT = ["Segoe UI", "Helvetica Neue", "Arial", "DejaVu Sans"]


def _rc():
    return matplotlib.rc_context({
        "font.family": "sans-serif", "font.sans-serif": FONT, "font.size": 9,
        "text.color": INK, "axes.edgecolor": AXIS, "axes.labelcolor": INK2,
        "xtick.color": INK2, "ytick.color": INK2,
    })


# ----------------------------------------------------------------- backdrop
def _backdrop(project, ax, bounds, max_dim=2600, desaturate=0.35):
    ortho = project.ortho()
    if ortho is not None:
        img, ob = ortho.overview(max_dim)
        rgb = img[..., :3].astype(float) / 255.0
        gray = rgb.mean(axis=2, keepdims=True)
        rgb = rgb * (1 - desaturate) + gray * desaturate
        rgba = np.dstack([rgb, img[..., 3:4].astype(float) / 255.0])
        ax.imshow(rgba, extent=(ob[0], ob[2], ob[1], ob[3]), origin="upper", interpolation="bilinear", zorder=0)
        return "Orthomosaic"
    dsm = project.dsm()
    if dsm is not None:
        g = dsm.overview(max_dim)
        hs = hillshade(g.data, g.cell)
        b = g.bounds
        shade = np.dstack([0.25 + 0.7 * np.nan_to_num(hs, nan=1.0)] * 3)
        alpha = (~np.isnan(g.data)).astype(float)
        ax.imshow(np.dstack([shade, alpha]), extent=(b[0], b[2], b[1], b[3]), origin="upper", zorder=0)
        return "Hillshade"
    return "None"


def _site_bounds(project):
    for src in (project.ortho(), project.dsm()):
        if src is not None:
            return tuple(src.bounds)
    if project.stockpiles:
        return _piles_bounds(project.stockpiles, 0.2)
    return (0, 0, 1, 1)


def _piles_bounds(piles, margin=0.15):
    xs = [x for p in piles for x, _ in p.polygon]
    ys = [y for p in piles for _, y in p.polygon]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    m = max(x1 - x0, y1 - y0) * margin + 5
    return (x0 - m, y0 - m, x1 + m, y1 + m)


def _fit_aspect(bounds, aspect):
    """Expand bounds so width/height == aspect (keeps map undistorted)."""
    x0, y0, x1, y1 = bounds
    w, h = x1 - x0, y1 - y0
    if w / h < aspect:
        nw = h * aspect
        x0 -= (nw - w) / 2
        x1 += (nw - w) / 2
    else:
        nh = w / aspect
        y0 -= (nh - h) / 2
        y1 += (nh - h) / 2
    return x0, y0, x1, y1


def _scale_bar(ax, bounds, unit_m, units: U.UnitSystem):
    x0, y0, x1, y1 = bounds
    width_m = (x1 - x0) * unit_m
    span_user = units.length_from_m(width_m) * 0.2
    step = U.nice_step(span_user, 1)
    length_crs = units.length_to_m(step) / unit_m
    bx = x0 + (x1 - x0) * 0.03
    by = y0 + (y1 - y0) * 0.04
    hh = (y1 - y0) * 0.012
    ax.add_patch(Rectangle((bx - (x1 - x0) * 0.01, by - hh * 1.6), length_crs + (x1 - x0) * 0.02, hh * 5.4,
                           facecolor=SURFACE, edgecolor="none", alpha=0.85, zorder=20))
    for i in range(4):
        ax.add_patch(Rectangle((bx + i * length_crs / 4, by), length_crs / 4, hh,
                               facecolor=INK if i % 2 == 0 else SURFACE, edgecolor=INK, lw=0.6, zorder=21))
    ax.text(bx, by + hh * 1.5, "0", fontsize=7, color=INK, zorder=22, va="bottom", ha="center")
    ax.text(bx + length_crs, by + hh * 1.5, f"{step:g} {units.length}", fontsize=7, color=INK,
            zorder=22, va="bottom", ha="center")


def _north_arrow(ax, bounds):
    x0, y0, x1, y1 = bounds
    cx = x1 - (x1 - x0) * 0.04
    cy = y1 - (y1 - y0) * 0.13
    L = (y1 - y0) * 0.07
    ax.add_patch(FancyArrow(cx, cy, 0, L, width=L * 0.12, head_width=L * 0.42, head_length=L * 0.45,
                            length_includes_head=True, color=INK, zorder=21))
    ax.text(cx, cy + L * 1.12, "N", ha="center", va="bottom", fontsize=10, fontweight="bold", color=INK,
            zorder=22, bbox=dict(boxstyle="circle,pad=0.15", fc=SURFACE, ec="none", alpha=0.85))


def _label_badge(ax, x, y, text, size=8, after=""):
    """The pile's number in a circle; ``after`` (its material) written just below it."""
    ax.text(x, y, text, ha="center", va="center", fontsize=size, fontweight="bold", color=INK, zorder=30,
            bbox=dict(boxstyle="circle,pad=0.28", fc=SURFACE, ec=INK, lw=0.9))
    if after:
        import matplotlib.patheffects as pe
        ax.annotate(after, (x, y), xytext=(0, -size * 1.9), textcoords="offset points", ha="center", va="top",
                    fontsize=size - 0.5, fontweight="bold", color=INK, zorder=30,
                    path_effects=[pe.withStroke(linewidth=2.6, foreground=SURFACE)])


def _pile_table_panel(fig, rect, project, units, piles, show_tons=True):
    """Right-hand legend panel: material swatches + numbered pile list."""
    ax = fig.add_axes(rect)
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    y = 0.985
    ax.text(0, y, "Stockpiles", fontsize=11, fontweight="bold", va="top", color=INK)
    y -= 0.05
    cols = [(0.0, "#", "left"), (0.10, "Material", "left"), (0.78, units.volume, "right"),
            (1.0, units.mass, "right")]
    for x, t, ha in cols:
        ax.text(x, y, t, fontsize=7.5, color=INK2, va="top", ha=ha)
    y -= 0.03
    ax.plot([0, 1], [y, y], color=AXIS, lw=0.6)
    n = len(piles)
    max_rows = 20
    row_h = min(0.055, 0.72 / max(min(n, max_rows), 1))
    fs = 8 if row_h > 0.04 else 7
    tot_v = tot_t = 0.0
    for i, p in enumerate(piles):
        r = p.result
        v = r.cut_m3 if r else 0.0
        t = project.tonnage_kg(p)
        tot_v += v
        tot_t += t
        if i >= max_rows:
            continue
        y -= row_h
        color = project.pile_color(p)
        ax.add_patch(Rectangle((0.0, y - row_h * 0.33), 0.065, row_h * 0.62, facecolor=color,
                               edgecolor=INK, lw=0.4))
        ax.text(0.0325, y - row_h * 0.02, str(p.id), fontsize=fs - 1, ha="center", va="center",
                color=ink_on(color), fontweight="bold")
        if p.own_name:
            ax.text(0.10, y + row_h * 0.12, p.material[:24], fontsize=fs, va="center", color=INK)
            ax.text(0.10, y - row_h * 0.28, p.own_name[:28], fontsize=fs - 1.5, va="center", color=INK2)
        else:
            ax.text(0.10, y, p.material[:24], fontsize=fs, va="center", color=INK)
        ax.text(0.78, y, f"{units.volume_from_m3(v):,.0f}", fontsize=fs, va="center", ha="right", color=INK)
        ax.text(1.0, y, f"{units.mass_from_kg(t):,.0f}" if show_tons else "", fontsize=fs, va="center",
                ha="right", color=INK)
    if n > max_rows:
        y -= row_h
        ax.text(0.10, y, f"+ {n - max_rows} more - see report table", fontsize=7, color=INK2, va="center")
    y -= row_h * 0.8
    ax.plot([0, 1], [y, y], color=AXIS, lw=0.6)
    y -= row_h * 0.7
    ax.text(0.10, y, "Total", fontsize=9, fontweight="bold", va="center", color=INK)
    ax.text(0.78, y, f"{units.volume_from_m3(tot_v):,.0f}", fontsize=9, fontweight="bold", va="center",
            ha="right", color=INK)
    ax.text(1.0, y, f"{units.mass_from_kg(tot_t):,.0f}", fontsize=9, fontweight="bold", va="center",
            ha="right", color=INK)
    return ax


def render_site_map(project, path: str | None = None, style: str | None = None, extent: str | None = None,
                    size=(13.0, 8.0), dpi: int = 200, title_block: bool = True,
                    selected_ids: list[int] | None = None):
    """Render the color-coded stockpile map. Returns the Figure (and saves if path)."""
    units = project.unit_system
    style = style or project.report.map_style
    extent = extent or project.report.map_extent
    piles = [p for p in project.stockpiles if selected_ids is None or p.id in selected_ids]
    dsm = project.dsm()
    unit_m = dsm.unit_m if dsm else 1.0
    with _rc():
        fig = Figure(figsize=size, dpi=dpi, facecolor=SURFACE)
        FigureCanvasAgg(fig)
        top = 0.88 if title_block else 0.98
        map_rect = [0.015, 0.03, 0.70, top - 0.04]
        ax = fig.add_axes(map_rect)
        if extent == "piles" and piles:
            b = _piles_bounds(piles)
        else:
            b = _site_bounds(project)
        fig_w, fig_h = size
        aspect = (map_rect[2] * fig_w) / (map_rect[3] * fig_h)
        b = _fit_aspect(b, aspect)
        ax.set_facecolor(PAGE)
        bg = _backdrop(project, ax, b)

        if style == "height" and piles:
            hmax = max((p.result.max_height_m for p in piles if p.result), default=1.0) or 1.0
            hmax_u = units.length_from_m(hmax)
            im = None
            for p in piles:
                try:
                    dh_m, gb = project.pile_heightmap(p)
                except Exception:
                    continue
                dh_u = units.length_from_m(dh_m.astype(float))
                dh_u = np.where(dh_u > 0, dh_u, np.nan)
                im = ax.imshow(dh_u, extent=(gb[0], gb[2], gb[1], gb[3]), origin="upper", cmap=HEIGHT_CMAP,
                               vmin=0, vmax=hmax_u, alpha=0.92, zorder=5, interpolation="nearest")
            for p in piles:
                ax.add_patch(MplPolygon(p.polygon, closed=True, fill=False, edgecolor=INK, lw=1.0, zorder=6))
            if im is not None:
                fig.patches.append(Rectangle((map_rect[0] + 0.008, map_rect[1] + map_rect[3] - 0.092), 0.205, 0.085,
                                             transform=fig.transFigure, facecolor=SURFACE, edgecolor=AXIS,
                                             lw=0.5, alpha=0.92, zorder=50))
                cax = fig.add_axes([map_rect[0] + 0.02, map_rect[1] + map_rect[3] - 0.05, 0.18, 0.016])
                cax.set_zorder(60)
                cb = fig.colorbar(im, cax=cax, orientation="horizontal")
                cb.outline.set_edgecolor(AXIS)
                cb.ax.tick_params(labelsize=7, colors=INK2, length=2)
                cax.set_title(f"Height above base ({units.length})", fontsize=7.5, color=INK, loc="left", pad=3)
        else:
            for p in piles:
                col = project.pile_color(p)
                lw = 2.2 if selected_ids else 1.6
                if style == "outline":
                    ax.add_patch(MplPolygon(p.polygon, closed=True, fill=False, edgecolor=col, lw=2.0, zorder=6))
                else:
                    ax.add_patch(MplPolygon(p.polygon, closed=True, facecolor=to_rgb(col) + (0.45,),
                                            edgecolor=col, lw=lw, zorder=6))
        for p in piles:
            c = Polygon(p.polygon).representative_point()
            _label_badge(ax, c.x, c.y, str(p.id), after=p.label[len(str(p.id)):].strip())

        ax.set_xlim(b[0], b[2])
        ax.set_ylim(b[1], b[3])
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        for s in ax.spines.values():
            s.set_edgecolor(AXIS)
            s.set_linewidth(0.8)
        _scale_bar(ax, b, unit_m, units)
        _north_arrow(ax, b)

        # right panel ---------------------------------------------------------
        _pile_table_panel(fig, [0.745, 0.17, 0.235, top - 0.19], project, units, piles)
        lax = fig.add_axes([0.745, 0.03, 0.235, 0.12])
        lax.set_axis_off()
        lax.set_xlim(0, 1)
        lax.set_ylim(0, 1)
        if style != "height":
            # one entry per colour: the material, or the pile's own name when it has its own colour
            entries = []
            for p in piles:
                col = project.pile_color(p)
                label = p.name if valid_color(p.color) else p.material
                if not any(c == col for c, _ in entries):
                    entries.append((col, label))
                else:
                    i = next(k for k, (c, _) in enumerate(entries) if c == col)
                    if label not in entries[i][1].split(" / "):
                        entries[i] = (col, entries[i][1] + " / " + label)
            lax.text(0, 0.98, "Colour key", fontsize=8, color=INK2, va="top")
            per_col = 4
            for i, (col, label) in enumerate(entries[:8]):
                cx = 0.0 if i < per_col else 0.5
                cy = 0.78 - (i % per_col) * 0.2
                lax.add_patch(Rectangle((cx, cy - 0.07), 0.06, 0.14, facecolor=col, edgecolor=INK, lw=0.4))
                lax.text(cx + 0.085, cy, label[:20], fontsize=7, va="center", color=INK)
            if len(entries) > 8:
                lax.text(0.5, 0.0, f"+{len(entries) - 8} more", fontsize=7, color=INK2)
        crs_txt = ""
        if dsm is not None:
            from .surface import crs_label
            crs_txt = crs_label(dsm.crs)
        fig.text(0.015, 0.008, f"Grid north up  ·  {crs_txt}  ·  Background: {bg}", fontsize=6.5, color=INK2)

        if title_block:
            r = project.report
            fig.text(0.015, 0.955, r.site or project.name, fontsize=17, fontweight="bold", color=INK, va="center")
            sub = "  ·  ".join(x for x in [r.customer, f"Survey date {project.survey_date()}",
                                           "Stockpile inventory map"] if x)
            fig.text(0.015, 0.915, sub, fontsize=10, color=INK2, va="center")
            if r.company:
                fig.text(0.985, 0.955, r.company, fontsize=10, fontweight="bold", color=INK, ha="right", va="center")
            if r.company_contact:
                fig.text(0.985, 0.915, r.company_contact, fontsize=8.5, color=INK2, ha="right", va="center")
            fig.add_artist(matplotlib.lines.Line2D([0.015, 0.985], [0.89, 0.89], color=HAIR, lw=1.0,
                                                   transform=fig.transFigure))
        if path:
            fig.savefig(path, dpi=dpi, facecolor=SURFACE)
        return fig


def render_cutfill_map(project, result, path: str | None = None, size=(13.0, 8.0), dpi: int = 200,
                       title: str = "Cut / fill map", title_block: bool = True):
    units = project.unit_system
    dsm = project.dsm()
    unit_m = dsm.unit_m if dsm else 1.0
    g = result.grid
    vals = units.length_from_m(g.data)  # metres -> user units
    finite = vals[np.isfinite(vals)]
    nz = np.abs(finite[finite != 0])
    lim = float(np.percentile(nz, 98)) if nz.size else 1.0
    lim = max(lim, units.length_from_m(0.05))
    with _rc():
        fig = Figure(figsize=size, dpi=dpi, facecolor=SURFACE)
        FigureCanvasAgg(fig)
        top = 0.88 if title_block else 0.98
        map_rect = [0.015, 0.03, 0.70, top - 0.04]
        ax = fig.add_axes(map_rect)
        gb = g.bounds
        xs = [x for x, _ in (result.boundary or [])] or [gb[0], gb[2]]
        ys = [y for _, y in (result.boundary or [])] or [gb[1], gb[3]]
        pad = max(max(xs) - min(xs), max(ys) - min(ys)) * 0.08 + 5
        b = (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
        aspect = (map_rect[2] * size[0]) / (map_rect[3] * size[1])
        b = _fit_aspect(b, aspect)
        ax.set_facecolor(PAGE)
        bg = _backdrop(project, ax, b, desaturate=0.6)
        im = ax.imshow(vals, extent=(gb[0], gb[2], gb[1], gb[3]), origin="upper", cmap=CUTFILL_CMAP,
                       vmin=-lim, vmax=lim, alpha=0.88, zorder=5, interpolation="nearest")
        if result.boundary:
            ax.add_patch(MplPolygon(result.boundary, closed=True, fill=False, edgecolor=INK, lw=1.2, zorder=7))
        for reg in getattr(result, "_region_polys", []) or []:
            name, coords = reg
            ax.add_patch(MplPolygon(coords, closed=True, fill=False, edgecolor=INK, lw=0.8, ls="--", zorder=7))
        ax.set_xlim(b[0], b[2])
        ax.set_ylim(b[1], b[3])
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        for s in ax.spines.values():
            s.set_edgecolor(AXIS)
        _scale_bar(ax, b, unit_m, units)
        _north_arrow(ax, b)

        fig.text(0.76, top - 0.025, f"Depth ({units.length})", fontsize=8.5, color=INK, fontweight="bold")
        fig.text(0.76, top - 0.06, "◀ Cut (red)", fontsize=7.5, color=INK2)
        fig.text(0.96, top - 0.06, "Fill (blue) ▶", fontsize=7.5, color=INK2, ha="right")
        cax = fig.add_axes([0.76, top - 0.095, 0.2, 0.022])
        cb = fig.colorbar(im, cax=cax, orientation="horizontal")
        cb.outline.set_edgecolor(AXIS)
        cb.ax.tick_params(labelsize=7, colors=INK2, length=2)

        t = result.total
        lines = [
            ("Cut volume", units.fmt_volume(t.cut_m3)),
            ("Fill volume", units.fmt_volume(t.fill_m3)),
            ("Net (fill - cut)", units.fmt_volume(t.net_m3)),
            ("", ""),
            ("Cut area", units.fmt_area(t.cut_area_m2)),
            ("Fill area", units.fmt_area(t.fill_area_m2)),
            ("Total area", f"{units.fmt_area(t.area_m2)} ({units.fmt_acres(t.area_m2)})"),
            ("Max cut depth", units.fmt_length(result.max_cut_m)),
            ("Max fill depth", units.fmt_length(result.max_fill_m)),
        ]
        if result.tolerance_m > 0:
            lines.append(("On-grade tolerance", "± " + units.fmt_length(result.tolerance_m)))
        y = top - 0.21
        for k, v in lines:
            if k:
                fig.text(0.76, y, k, fontsize=9, color=INK2)
                fig.text(0.98, y, v, fontsize=9, color=INK, ha="right",
                         fontweight="bold" if "volume" in k.lower() or "Net" in k else "normal")
            y -= 0.04
        y -= 0.02
        from .cutfill import MODES
        fig.text(0.76, y, MODES.get(result.mode, result.mode), fontsize=8, color=INK2)
        y -= 0.035
        fig.text(0.76, y, f"Reference: {result.reference_label[:40]}", fontsize=8, color=INK2)
        y -= 0.035
        fig.text(0.76, y, f"Grid cell {units.fmt_length(result.cell_m, 2)}", fontsize=8, color=INK2)
        from .surface import crs_label
        fig.text(0.015, 0.008, f"Grid north up  ·  {crs_label(dsm.crs) if dsm else ''}  ·  Background: {bg}",
                 fontsize=6.5, color=INK2)
        if title_block:
            r = project.report
            fig.text(0.015, 0.955, f"{r.site or project.name}", fontsize=17, fontweight="bold", color=INK, va="center")
            fig.text(0.015, 0.915, "  ·  ".join(x for x in [r.customer, f"Survey date {project.survey_date()}", title] if x),
                     fontsize=10, color=INK2, va="center")
            if r.company:
                fig.text(0.985, 0.955, r.company, fontsize=10, fontweight="bold", color=INK, ha="right", va="center")
            fig.add_artist(matplotlib.lines.Line2D([0.015, 0.985], [0.89, 0.89], color=HAIR, lw=1.0,
                                                   transform=fig.transFigure))
        if path:
            fig.savefig(path, dpi=dpi, facecolor=SURFACE)
        return fig


def timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")
