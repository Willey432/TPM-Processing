"""Elevation surfaces (DSM / DTM / prior surveys) backed by GeoTIFFs.

A :class:`Surface` wraps a raster file and reads only the windows it needs, so
a 30 ha quarry flown at 2 cm/px never has to fit in memory.  Reads return a
:class:`Grid`: a float64 array (NaN = no data) plus its affine transform.

Coordinates are always the raster's own CRS units.  ``unit_m`` converts those
units to metres (1.0 for UTM, 0.3048006 for US-foot state plane, ...).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.windows import Window, from_bounds
from scipy import ndimage


def crs_unit_m(crs) -> float:
    """Metres per horizontal CRS unit (1.0 if unknown or geographic)."""
    if crs is None:
        return 1.0
    try:
        from pyproj import CRS
        c = CRS.from_user_input(crs.to_wkt() if hasattr(crs, "to_wkt") else crs)
        if c.is_geographic:
            return 1.0
        f = c.axis_info[0].unit_conversion_factor
        return float(f) if f else 1.0
    except Exception:
        return 1.0


def crs_label(crs) -> str:
    if crs is None:
        return "Unknown / local"
    try:
        from pyproj import CRS
        c = CRS.from_user_input(crs.to_wkt() if hasattr(crs, "to_wkt") else crs)
        epsg = c.to_epsg()
        return f"{c.name}" + (f" (EPSG:{epsg})" if epsg else "")
    except Exception:
        return str(crs)


@dataclass
class Grid:
    data: np.ndarray        # (rows, cols) float64, NaN = nodata
    transform: Affine       # pixel corner -> CRS
    crs: object = None

    @property
    def shape(self):
        return self.data.shape

    @property
    def cell(self) -> float:
        return abs(self.transform.a)

    @property
    def cell_area(self) -> float:
        return abs(self.transform.a * self.transform.e)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        r, c = self.data.shape
        x0, y0 = self.transform @ (0, 0)
        x1, y1 = self.transform @ (c, r)
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)

    def centers(self) -> tuple[np.ndarray, np.ndarray]:
        r, c = self.data.shape
        cols = np.arange(c) + 0.5
        rows = np.arange(r) + 0.5
        xs = self.transform.c + cols * self.transform.a
        ys = self.transform.f + rows * self.transform.e
        return xs, ys

    def mesh(self):
        xs, ys = self.centers()
        return np.meshgrid(xs, ys)

    def rowcol(self, x, y):
        inv = ~self.transform
        col, row = inv @ (np.asarray(x, float), np.asarray(y, float))
        return row, col

    def sample(self, x, y) -> np.ndarray:
        """Bilinear sample at CRS points (NaN outside / where no data nearby)."""
        x = np.atleast_1d(np.asarray(x, float))
        y = np.atleast_1d(np.asarray(y, float))
        row, col = self.rowcol(x, y)
        row = np.atleast_1d(row - 0.5)
        col = np.atleast_1d(col - 0.5)
        r, c = self.data.shape
        data, r0, c0 = self.data, 0, 0
        if row.size <= 64:                 # a few points (the mouse): only the cells around them
            fr, fc = row[np.isfinite(row)], col[np.isfinite(col)]
            if fr.size and fc.size:
                r0 = int(np.clip(np.floor(fr.min()) - 2, 0, r))
                r1 = int(np.clip(np.ceil(fr.max()) + 3, 0, r))
                c0 = int(np.clip(np.floor(fc.min()) - 2, 0, c))
                c1 = int(np.clip(np.ceil(fc.max()) + 3, 0, c))
                if r1 > r0 and c1 > c0:
                    data = self.data[r0:r1, c0:c1]
                else:
                    data, r0, c0 = self.data, 0, 0
        valid = ~np.isnan(data)
        filled = np.where(valid, data, 0.0)
        num = ndimage.map_coordinates(filled, [row - r0, col - c0], order=1, mode="nearest")
        den = ndimage.map_coordinates(valid.astype(float), [row - r0, col - c0], order=1, mode="nearest")
        out = np.where(den > 0.5, num / np.maximum(den, 1e-12), np.nan)
        outside = (row < -0.5) | (col < -0.5) | (row > r - 0.5) | (col > c - 0.5)
        out[outside] = np.nan
        return out

    def filled(self, max_dist_cells: float | None = None) -> np.ndarray:
        """Nearest-neighbour fill of NaN holes (optionally limited in distance)."""
        nan = np.isnan(self.data)
        if not nan.any() or nan.all():
            return self.data.copy()
        dist, (ri, ci) = ndimage.distance_transform_edt(nan, return_indices=True)
        out = self.data[ri, ci]
        if max_dist_cells is not None:
            out[dist > max_dist_cells] = np.nan
        return out


class Surface:
    """A file-backed elevation raster."""

    def __init__(self, path: str, label: str = "", target_crs=None):
        self.path = path
        self.label = label or os.path.basename(path)
        from .remotecache import local
        self._src = rasterio.open(local(path))        # a survey on the server: its local copy
        self._ds = self._src
        self.z_scale = 1.0
        self.source_crs = self._src.crs
        if target_crs is not None and self._src.crs is not None and self._src.crs != target_crs:
            from rasterio.vrt import WarpedVRT
            self._ds = WarpedVRT(self._src, crs=target_crs, resampling=Resampling.bilinear)
            # Elevations keep the source's vertical units; rescale to target units
            self.z_scale = crs_unit_m(self._src.crs) / crs_unit_m(target_crs)
        ds = self._ds
        self.crs = ds.crs
        self.transform = ds.transform
        self.width, self.height = ds.width, ds.height
        self.bounds = tuple(ds.bounds)
        self.res = abs(ds.transform.a)
        self.nodata = ds.nodata
        self.unit_m = crs_unit_m(self.crs)
        self._overview: Grid | None = None

    def close(self):
        try:
            if self._ds is not self._src:
                self._ds.close()
            self._src.close()
        except Exception:
            pass

    def __repr__(self):
        return f"Surface({self.label!r}, {self.width}x{self.height} @ {self.res:.3f})"

    # ------------------------------------------------------------------ reads
    def _to_float(self, arr: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
        a = arr.astype(np.float64)
        if self.nodata is not None and not (isinstance(self.nodata, float) and math.isnan(self.nodata)):
            a[arr == self.nodata] = np.nan
        if mask is not None:
            a[mask == 0] = np.nan
        a[a < -1e20] = np.nan
        a[a > 1e20] = np.nan
        if self.z_scale != 1.0:
            a *= self.z_scale
        return a

    def read(self, bounds=None, cell: float | None = None,
             resampling: Resampling = Resampling.average) -> Grid:
        """Read a window (CRS bounds) optionally resampled to ``cell`` size."""
        ds = self._ds
        if bounds is None:
            win = Window(0, 0, ds.width, ds.height)
        else:
            xmin, ymin, xmax, ymax = bounds
            win = from_bounds(xmin, ymin, xmax, ymax, ds.transform)
            win = win.round_offsets(op="floor").round_lengths(op="ceil")
            # grow by one pixel for safety then clip to the raster
            c0 = max(int(win.col_off) - 1, 0)
            r0 = max(int(win.row_off) - 1, 0)
            c1 = min(int(win.col_off + win.width) + 1, ds.width)
            r1 = min(int(win.row_off + win.height) + 1, ds.height)
            if c1 <= c0 or r1 <= r0:
                raise ValueError("Requested area is outside the surface")
            win = Window(c0, r0, c1 - c0, r1 - r0)
        w, h = int(win.width), int(win.height)
        if cell and cell > self.res * 1.01:
            f = cell / self.res
            ow, oh = max(1, int(round(w / f))), max(1, int(round(h / f)))
        else:
            ow, oh = w, h
            if cell is None or cell <= self.res * 1.01:
                resampling = Resampling.nearest
        arr = ds.read(1, window=win, out_shape=(oh, ow), resampling=resampling)
        try:
            m = ds.read_masks(1, window=win, out_shape=(oh, ow), resampling=Resampling.nearest)
        except Exception:
            m = None
        tr = rasterio.windows.transform(win, ds.transform) @ Affine.scale(w / ow, h / oh)
        return Grid(self._to_float(arr, m), tr, self.crs)

    def overview(self, max_dim: int = 2048) -> Grid:
        if self._overview is None or max(self._overview.shape) < min(max_dim, max(self.width, self.height)) * 0.9:
            f = max(self.width, self.height) / max_dim
            cell = self.res * max(f, 1.0)
            self._overview = self.read(None, cell if f > 1 else None)
        return self._overview

    def sample(self, x, y) -> np.ndarray:
        """Bilinear sample at arbitrary points, reading only their window."""
        x = np.atleast_1d(np.asarray(x, float))
        y = np.atleast_1d(np.asarray(y, float))
        if x.size == 0:
            return np.array([])
        pad = 3 * self.res
        b = (x.min() - pad, y.min() - pad, x.max() + pad, y.max() + pad)
        b = (max(b[0], self.bounds[0]), max(b[1], self.bounds[1]),
             min(b[2], self.bounds[2]), min(b[3], self.bounds[3]))
        if b[2] <= b[0] or b[3] <= b[1]:
            return np.full(x.shape, np.nan)
        # avoid giant reads when points are spread over the whole site
        span = max(b[2] - b[0], b[3] - b[1]) / self.res
        cell = None if span < 6000 else self.res * span / 6000
        g = self.read(b, cell, Resampling.bilinear)
        return g.sample(x, y)

    def stats(self) -> dict:
        g = self.overview(1024)
        d = g.data[~np.isnan(g.data)]
        if d.size == 0:
            return {"min": float("nan"), "max": float("nan"), "mean": float("nan")}
        return {"min": float(d.min()), "max": float(d.max()), "mean": float(d.mean())}


class Ortho:
    """RGB orthomosaic, read as a display overview."""

    def __init__(self, path: str):
        self.path = path
        from .remotecache import local
        self._src = rasterio.open(local(path))
        self.crs = self._src.crs
        self.bounds = tuple(self._src.bounds)
        self.width, self.height = self._src.width, self._src.height
        self._cache: dict[int, tuple[np.ndarray, tuple]] = {}

    def overview(self, max_dim: int = 3000):
        """Return (rgba uint8 array [rows, cols, 4], bounds)."""
        if max_dim in self._cache:
            return self._cache[max_dim]
        src = self._src
        f = max(src.width, src.height) / max_dim
        ow = max(1, int(src.width / max(f, 1)))
        oh = max(1, int(src.height / max(f, 1)))
        n = min(src.count, 3)
        rgb = src.read(list(range(1, n + 1)), out_shape=(n, oh, ow), resampling=Resampling.average)
        if n == 1:
            rgb = np.repeat(rgb, 3, axis=0)
        if rgb.dtype != np.uint8:
            rgb = rgb.astype(np.float64)
            lo, hi = np.nanpercentile(rgb, 1), np.nanpercentile(rgb, 99)
            rgb = np.clip((rgb - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)
        if src.count >= 4:
            alpha = src.read(4, out_shape=(oh, ow), resampling=Resampling.nearest)
        else:
            alpha = src.read_masks(1, out_shape=(oh, ow), resampling=Resampling.nearest)
        img = np.dstack([rgb[0], rgb[1], rgb[2], alpha.astype(np.uint8)])
        self._cache[max_dim] = (img, self.bounds)
        return img, self.bounds

    def read_rgb(self, bounds, shape) -> np.ndarray | None:
        """RGB (rows, cols, 3) uint8 of ``bounds`` resampled to ``shape``; None if unreadable."""
        from rasterio.windows import from_bounds as _fb
        src = self._src
        try:
            win = _fb(*bounds, src.transform)
            n = min(src.count, 3)
            rgb = src.read(list(range(1, n + 1)), window=win, out_shape=(n,) + tuple(shape),
                           resampling=Resampling.average, boundless=True, fill_value=0)
        except Exception:
            return None
        if n == 1:
            rgb = np.repeat(rgb, 3, axis=0)
        if rgb.dtype != np.uint8:
            rgb = rgb.astype(np.float64)
            lo, hi = np.nanpercentile(rgb, 1), np.nanpercentile(rgb, 99)
            rgb = np.clip((rgb - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)
        return np.moveaxis(rgb, 0, -1)

    def close(self):
        self._src.close()


# ----------------------------------------------------------------- helpers
def hillshade(z: np.ndarray, cell: float, azimuth: float = 315.0, altitude: float = 45.0,
              z_factor: float = 1.0) -> np.ndarray:
    """Classic hillshade in [0, 1]."""
    zf = np.where(np.isnan(z), np.nanmean(z) if np.isfinite(z).any() else 0.0, z) * z_factor
    gy, gx = np.gradient(zf, cell)
    slope = np.pi / 2.0 - np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az = np.radians(360.0 - azimuth + 90.0)
    alt = np.radians(altitude)
    shade = np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)
    shade = np.clip(shade, 0, 1)
    shade[np.isnan(z)] = np.nan
    return shade


def write_geotiff(path: str, data: np.ndarray, transform: Affine, crs, nodata: float = -9999.0,
                  dtype: str = "float32", overviews: bool = True):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    arr = np.where(np.isnan(data), nodata, data).astype(dtype)
    profile = dict(driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
                   dtype=dtype, crs=crs, transform=transform, nodata=nodata,
                   compress="deflate", predictor=3 if dtype.startswith("float") else 2,
                   tiled=True, blockxsize=256, blockysize=256, BIGTIFF="IF_SAFER")
    if arr.shape[0] < 256 or arr.shape[1] < 256:
        profile.pop("blockxsize"); profile.pop("blockysize"); profile["tiled"] = False
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(arr, 1)
        if overviews and max(arr.shape) > 1024:
            dst.build_overviews([2, 4, 8, 16, 32], Resampling.average)


def write_rgb_geotiff(path: str, rgba: np.ndarray, transform: Affine, crs):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    bands = rgba.shape[2]
    profile = dict(driver="GTiff", height=rgba.shape[0], width=rgba.shape[1], count=bands,
                   dtype="uint8", crs=crs, transform=transform, compress="deflate",
                   tiled=True, blockxsize=256, blockysize=256, photometric="RGB")
    if bands == 4:
        profile["alpha"] = "YES"
    with rasterio.open(path, "w", **profile) as dst:
        for i in range(bands):
            dst.write(rgba[:, :, i], i + 1)
        if max(rgba.shape[:2]) > 1024:
            dst.build_overviews([2, 4, 8, 16, 32], Resampling.average)
