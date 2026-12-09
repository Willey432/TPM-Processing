"""Geometry exports for CAD / GIS: contours, pile boundaries, rasters."""
from __future__ import annotations

import json
import os

import numpy as np

from .surface import Surface, write_geotiff


# ------------------------------------------------------------------ contours
def make_contours(surface: Surface, interval: float, cell: float | None = None,
                  major_every: int = 5, bounds=None, smooth_cells: float = 1.0):
    """Return list of (elevation, is_major, [(x, y), ...]) in CRS units.

    ``interval`` is in CRS vertical units.
    """
    import contourpy
    from scipy import ndimage
    cell = cell or max(surface.res, 0.25 / surface.unit_m)
    g = surface.read(bounds, cell)
    z = g.data
    valid = ~np.isnan(z)
    zf = g.filled()
    if smooth_cells > 0:
        zf = ndimage.gaussian_filter(zf, smooth_cells)
    zf = np.where(valid, zf, np.nan)
    xs, ys = g.centers()
    gen = contourpy.contour_generator(xs, ys, np.ma.masked_invalid(zf), line_type="Separate")
    lo = np.ceil(np.nanmin(zf) / interval) * interval
    hi = np.floor(np.nanmax(zf) / interval) * interval
    out = []
    for lev in np.arange(lo, hi + interval * 0.5, interval):
        k = int(round(lev / interval))
        for seg in gen.lines(lev):
            if len(seg) >= 2:
                out.append((float(lev), k % major_every == 0, [(float(a), float(b)) for a, b in seg]))
    return out


def contours_to_dxf(contours, path: str):
    import ezdxf
    doc = ezdxf.new("R2010")
    doc.layers.add("CONTOUR_MAJOR", color=1)
    doc.layers.add("CONTOUR_MINOR", color=8)
    msp = doc.modelspace()
    for elev, major, pts in contours:
        layer = "CONTOUR_MAJOR" if major else "CONTOUR_MINOR"
        pl = msp.add_lwpolyline(pts, dxfattribs={"layer": layer, "elevation": elev})
        closed = len(pts) > 2 and pts[0] == pts[-1]
        pl.closed = closed
    doc.saveas(path)
    return path


def contours_to_geojson(contours, path: str, crs_name: str = ""):
    feats = [{"type": "Feature", "properties": {"elevation": e, "major": m},
              "geometry": {"type": "LineString", "coordinates": pts}} for e, m, pts in contours]
    fc = {"type": "FeatureCollection", "features": feats}
    if crs_name:
        fc["crs"] = {"type": "name", "properties": {"name": crs_name}}
    with open(path, "w") as f:
        json.dump(fc, f)
    return path


# ------------------------------------------------------------- pile boundaries
def piles_to_dxf(piles, path: str, surface: Surface | None = None, units=None):
    """Closed boundary polylines (with toe elevations as 3D polylines when a
    surface is available) plus a text label per pile."""
    import ezdxf
    from shapely.geometry import Polygon
    doc = ezdxf.new("R2010")
    doc.layers.add("PILE_TOE", color=2)
    doc.layers.add("PILE_LABEL", color=7)
    msp = doc.modelspace()
    for p in piles:
        pts = list(p.polygon)
        if surface is not None:
            zs = surface.sample([a for a, _ in pts], [b for _, b in pts])
            pts3 = [(a, b, float(z) if np.isfinite(z) else 0.0) for (a, b), z in zip(pts, zs)]
            msp.add_polyline3d(pts3 + [pts3[0]], dxfattribs={"layer": "PILE_TOE"})
        else:
            pl = msp.add_lwpolyline(pts, dxfattribs={"layer": "PILE_TOE"})
            pl.closed = True
        c = Polygon(pts).representative_point()
        label = f"{p.id} {p.name}"
        if p.result and units is not None:
            label += f"  {units.fmt_volume(p.result.cut_m3)}"
        msp.add_text(label, height=1.0, dxfattribs={"layer": "PILE_LABEL"}).set_placement((c.x, c.y))
    doc.saveas(path)
    return path


def piles_to_geojson(piles, path: str, crs=None, units=None, to_wgs84: bool = False):
    tf = None
    if to_wgs84 and crs is not None:
        from pyproj import CRS, Transformer
        tf = Transformer.from_crs(CRS.from_user_input(crs.to_wkt()), CRS.from_epsg(4326), always_xy=True)
    feats = []
    for p in piles:
        ring = list(p.polygon) + [p.polygon[0]]
        if tf:
            ring = [tf.transform(x, y) for x, y in ring]
        props = {"id": p.id, "name": p.name, "material": p.material, "base_method": p.base_method}
        if p.result:
            r = p.result
            props.update({"area_m2": round(r.area_m2, 2), "volume_m3": round(r.cut_m3, 2),
                          "fill_m3": round(r.fill_m3, 2), "net_m3": round(r.net_m3, 2)})
            if units is not None and units.key == "us":
                props["volume_yd3"] = round(units.volume_from_m3(r.cut_m3), 1)
        feats.append({"type": "Feature", "properties": props,
                      "geometry": {"type": "Polygon", "coordinates": [ring]}})
    with open(path, "w") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, indent=1)
    return path


def piles_to_kml(piles, path: str, crs, units, color_for=None):
    from pyproj import CRS, Transformer
    from xml.sax.saxutils import escape
    tf = Transformer.from_crs(CRS.from_user_input(crs.to_wkt()), CRS.from_epsg(4326), always_xy=True)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>Stockpiles</name>']
    for p in piles:
        ring = list(p.polygon) + [p.polygon[0]]
        coords = " ".join(f"{lon:.8f},{lat:.8f},0" for lon, lat in (tf.transform(x, y) for x, y in ring))
        hexcol = (color_for(p) if color_for else "#257de0").lstrip("#")
        kcol = f"99{hexcol[4:6]}{hexcol[2:4]}{hexcol[0:2]}"
        desc = f"Material: {escape(p.material)}"
        if p.result:
            desc += f"<br/>Volume: {units.fmt_volume(p.result.cut_m3)}"
        out.append(f"<Placemark><name>{p.id} - {escape(p.name)}</name><description><![CDATA[{desc}]]></description>"
                   f"<Style><LineStyle><color>ff{kcol[2:]}</color><width>2</width></LineStyle>"
                   f"<PolyStyle><color>{kcol}</color></PolyStyle></Style>"
                   f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{coords}</coordinates>"
                   f"</LinearRing></outerBoundaryIs></Polygon></Placemark>")
    out.append("</Document></kml>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return path


def cutfill_to_geotiff(result, path: str):
    g = result.grid
    write_geotiff(path, g.data, g.transform, g.crs)
    return path


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


SAMPLE_MAX_CELLS = 3000          # a sample is at most this many cells across (keeps the file small)


SAMPLE_PHOTO_CELLS = 2000        # the photo in a sample is at most this many pixels across


def export_sample(surface: Surface, bounds, path: str, piles=(), note: str = "",
                  ortho_path: str | None = None) -> str:
    """Save a small piece of the surface (``bounds`` in its CRS), with the pile outlines in it, as one
    zip: ``surface.tif`` (heights at full detail where that fits), ``piles.geojson``, ``about.txt`` and,
    when there is an orthophoto, ``photo.tif`` (what tells trees from piles).
    Used to send a real example of a pile that Detect gets wrong."""
    import tempfile
    import zipfile

    from shapely.geometry import Polygon, box

    xmin, ymin, xmax, ymax = (float(v) for v in bounds)
    sx0, sy0, sx1, sy1 = surface.bounds
    xmin, ymin, xmax, ymax = max(xmin, sx0), max(ymin, sy0), min(xmax, sx1), min(ymax, sy1)
    if xmax <= xmin or ymax <= ymin:
        raise ValueError("That part of the map has no surface in it.")
    cell = max(surface.res, max(xmax - xmin, ymax - ymin) / SAMPLE_MAX_CELLS)
    g = surface.read((xmin, ymin, xmax, ymax), cell)
    area = box(xmin, ymin, xmax, ymax)
    inside = [p for p in piles if len(p.polygon) >= 3 and Polygon(p.polygon).buffer(0).intersects(area)]
    with tempfile.TemporaryDirectory() as tmp:
        tif = os.path.join(tmp, "surface.tif")
        write_geotiff(tif, g.data, g.transform, surface.crs, overviews=False)
        gj = piles_to_geojson(inside, os.path.join(tmp, "piles.geojson"))
        files = [tif, gj]
        if ortho_path and os.path.exists(ortho_path):
            from affine import Affine

            from .surface import Ortho, write_rgb_geotiff
            try:
                o = Ortho(ortho_path)
                try:
                    pc = max(xmax - xmin, ymax - ymin) / SAMPLE_PHOTO_CELLS
                    shp = (max(1, int(round((ymax - ymin) / pc))), max(1, int(round((xmax - xmin) / pc))))
                    rgb = o.read_rgb((xmin, ymin, xmax, ymax), shp)
                finally:
                    o.close()          # (an open file would stop processing replacing it on Windows)
                if rgb is not None:
                    photo = os.path.join(tmp, "photo.tif")
                    tr = Affine((xmax - xmin) / shp[1], 0, xmin, 0, -(ymax - ymin) / shp[0], ymax)
                    write_rgb_geotiff(photo, rgb, tr, surface.crs)
                    files.append(photo)
            except Exception:  # noqa: BLE001 - the heights matter most: send them without the photo
                pass
        about = os.path.join(tmp, "about.txt")
        with open(about, "w") as f:
            f.write(f"Surface sample: {xmax - xmin:.1f} x {ymax - ymin:.1f} (map units), cell {cell:.3f}\n")
            f.write(f"Bounds: {xmin:.3f}, {ymin:.3f}, {xmax:.3f}, {ymax:.3f}\n")
            f.write(f"CRS: {surface.crs.to_string() if surface.crs is not None else 'unknown'}\n")
            f.write(f"Piles in it: {len(inside)}\n")
            if note:
                f.write("\n" + note.strip() + "\n")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files + [about]:
                z.write(p, os.path.basename(p))
    return path
