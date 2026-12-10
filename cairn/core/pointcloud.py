"""Point clouds: load (decimated) for viewing, rasterize (streaming) to a DSM."""
from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np
from affine import Affine

from .surface import write_geotiff

CLOUD_EXTS = {".las", ".laz", ".xyz", ".txt", ".csv", ".pts"}


@dataclass
class Cloud:
    xyz: np.ndarray            # (N, 3) float64, CRS units
    rgb: np.ndarray | None     # (N, 3) uint8 or None
    crs: object = None
    total_points: int = 0

    @property
    def count(self) -> int:
        return len(self.xyz)


def _las_crs(header):
    try:
        return header.parse_crs()
    except Exception:
        return None


def _rgb8(las_chunk) -> np.ndarray | None:
    try:
        r, g, b = las_chunk.red, las_chunk.green, las_chunk.blue
    except Exception:
        return None
    rgb = np.stack([r, g, b], axis=1).astype(np.float64)
    if rgb.size and rgb.max() > 255:
        rgb /= 256.0
    return np.clip(rgb, 0, 255).astype(np.uint8)


def iter_las(path: str, chunk_size: int = 2_000_000):
    """Yield (xyz, rgb) chunks from a LAS/LAZ file."""
    import laspy
    from .remotecache import local
    with laspy.open(local(path)) as fh:
        for ch in fh.chunk_iterator(chunk_size):
            xyz = np.stack([np.asarray(ch.x), np.asarray(ch.y), np.asarray(ch.z)], axis=1)
            yield xyz, _rgb8(ch)


def iter_ascii(path: str, chunk_size: int = 2_000_000):
    """Yield chunks from a whitespace/comma separated x y z [r g b] file."""
    import itertools
    with open(path, "r", errors="ignore") as f:
        first = f.readline()
        has_header = any(c.isalpha() for c in first.replace("e", "").replace("E", ""))
        lines = f if has_header else itertools.chain([first], f)
        while True:
            block = list(itertools.islice(lines, chunk_size))
            if not block:
                break
            txt = "".join(block).replace(",", " ")
            arr = np.loadtxt(txt.splitlines(), ndmin=2)
            xyz = arr[:, :3]
            rgb = arr[:, 3:6].clip(0, 255).astype(np.uint8) if arr.shape[1] >= 6 else None
            yield xyz, rgb


def iter_cloud(path: str, chunk_size: int = 2_000_000):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".las", ".laz"):
        return iter_las(path, chunk_size)
    return iter_ascii(path, chunk_size)


def cloud_info(path: str) -> dict:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".las", ".laz"):
        import laspy
        from .remotecache import local
        with laspy.open(local(path)) as fh:
            h = fh.header
            return {"points": int(h.point_count), "mins": tuple(h.mins), "maxs": tuple(h.maxs),
                    "crs": _las_crs(h)}
    xyz_min = np.array([np.inf] * 3)
    xyz_max = -xyz_min
    n = 0
    for xyz, _ in iter_ascii(path):
        xyz_min = np.minimum(xyz_min, xyz.min(0))
        xyz_max = np.maximum(xyz_max, xyz.max(0))
        n += len(xyz)
    return {"points": n, "mins": tuple(xyz_min), "maxs": tuple(xyz_max), "crs": None}


def load_cloud(path: str, max_points: int = 3_000_000, seed: int = 0, progress=None) -> Cloud:
    """Load a uniformly decimated subset of a cloud for display."""
    info = cloud_info(path)
    total = max(info["points"], 1)
    keep = min(1.0, max_points / total)
    rng = np.random.default_rng(seed)
    xs, cs = [], []
    any_rgb = True
    done = 0
    for xyz, rgb in iter_cloud(path):
        done += len(xyz)
        if keep < 1.0:
            m = rng.random(len(xyz)) < keep
            xyz = xyz[m]
            rgb = rgb[m] if rgb is not None else None
        xs.append(xyz)
        if rgb is None:
            any_rgb = False
        cs.append(rgb)
        if progress:
            progress(min(99, int(100 * done / total)))
    xyz = np.concatenate(xs) if xs else np.zeros((0, 3))
    rgb = np.concatenate(cs) if (any_rgb and cs) else None
    return Cloud(xyz, rgb, info.get("crs"), total)


def load_cloud_cached(path: str, max_points: int = 2_000_000, cache_dir: str | None = None,
                      progress=None) -> Cloud:
    """load_cloud, keeping the thinned-out points in ``cache_dir`` so the next
    time the cloud opens at once (a big LAZ can take a minute to read)."""
    import re
    try:
        st = os.stat(path)
        key = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{os.path.basename(path)}_{st.st_size}_{int(st.st_mtime)}_{max_points}")
    except OSError:
        key = ""
    f = os.path.join(cache_dir, f"cloud_{key}.npz") if cache_dir and key else ""
    if f and os.path.exists(f):
        try:
            with np.load(f) as d:
                xyz = d["xyz"].astype(np.float64) + d["offset"]
                rgb = d["rgb"] if d["rgb"].size else None
                return Cloud(xyz, rgb, None, int(d["total"]))
        except Exception:  # noqa: BLE001 - a damaged cache file is simply rebuilt
            pass
    c = load_cloud(path, max_points, progress=progress)
    if f and c.count:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            off = c.xyz.min(axis=0)
            np.savez(f, xyz=(c.xyz - off).astype(np.float32), offset=off,
                     rgb=c.rgb if c.rgb is not None else np.zeros((0, 3), np.uint8), total=c.total_points)
        except OSError:
            pass
    return c


def rasterize_cloud(path: str, out_tif: str, cell: float, stat: str = "mean",
                    crs=None, fill_gaps_cells: float = 8.0, progress=None) -> str:
    """Stream a point cloud into a DSM GeoTIFF.

    stat: 'mean' (robust default), 'max' (top surface), or 'min' (ground-ish).
    Small holes up to ``fill_gaps_cells`` cells are filled by nearest neighbour.
    """
    from scipy import ndimage

    info = cloud_info(path)
    (x0, y0, _), (x1, y1, _) = info["mins"], info["maxs"]
    ncols = int(np.ceil((x1 - x0) / cell)) + 1
    nrows = int(np.ceil((y1 - y0) / cell)) + 1
    if ncols * nrows > 400_000_000:
        raise ValueError(f"Grid {ncols}x{nrows} is too large; use a coarser cell size")
    xmin = np.floor(x0 / cell) * cell
    ymax = np.ceil(y1 / cell) * cell + cell
    n = ncols * nrows
    if stat == "mean":
        acc = np.zeros(n, np.float64)
        cnt = np.zeros(n, np.int32)
    else:
        acc = np.full(n, -np.inf if stat == "max" else np.inf, np.float64)
    done = 0
    for xyz, _rgb in iter_cloud(path):
        c = ((xyz[:, 0] - xmin) / cell).astype(np.int64)
        r = ((ymax - xyz[:, 1]) / cell).astype(np.int64)
        ok = (c >= 0) & (c < ncols) & (r >= 0) & (r < nrows)
        idx = r[ok] * ncols + c[ok]
        z = xyz[ok, 2]
        if stat == "mean":
            acc += np.bincount(idx, weights=z, minlength=n)
            cnt += np.bincount(idx, minlength=n).astype(np.int32)
        elif stat == "max":
            np.maximum.at(acc, idx, z)
        else:
            np.minimum.at(acc, idx, z)
        done += len(xyz)
        if progress:
            progress(min(99, int(100 * done / max(info["points"], 1))))
    if stat == "mean":
        with np.errstate(invalid="ignore", divide="ignore"):
            grid = np.where(cnt > 0, acc / np.maximum(cnt, 1), np.nan)
    else:
        grid = np.where(np.isfinite(acc), acc, np.nan)
    grid = grid.reshape(nrows, ncols)
    nan = np.isnan(grid)
    if nan.any() and not nan.all() and fill_gaps_cells > 0:
        dist, (ri, ci) = ndimage.distance_transform_edt(nan, return_indices=True)
        filled = grid[ri, ci]
        filled[dist > fill_gaps_cells] = np.nan
        # smooth only the filled cells a little to avoid blocky patches
        grid = np.where(nan, filled, grid)
    transform = Affine(cell, 0, xmin, 0, -cell, ymax)
    write_geotiff(out_tif, grid, transform, crs if crs is not None else info.get("crs"))
    if progress:
        progress(100)
    return out_tif
