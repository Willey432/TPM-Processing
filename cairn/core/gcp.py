"""Ground control points: find surveyed targets in the flight's photos and
write ODM's gcp_list.txt.

1. Each GCP (surveyed X, Y, Z in a projected coordinate system) is projected
   into every photo from the photo's own tags: position, height, gimbal
   heading and pitch, and focal length. That gives where the target should be,
   give or take a few metres.
2. Around that spot the target itself is searched for: the centre of a
   black-and-white checkerboard target (the usual 2x2 "X" board, square or
   turned 45 degrees) is where the four quarters around a point alternate
   light, dark, light, dark. The strongest such point near the predicted spot,
   at the size the target should have in that photo, is the mark.
3. Marks are checked against each other: with an RTK drone the gap between the
   predicted spot and the target is about the same in every photo of a GCP, so
   a mark that disagrees with the others is dropped.
The marks can then be checked and moved by hand before processing."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import numpy as np

from .accuracy import Checkpoint, read_points


@dataclass
class Mark:
    gcp: str                 # GCP name
    image: str               # photo file name
    path: str                # photo path
    u: float                 # pixel column (from the left)
    v: float                 # pixel row (from the top)
    score: float = 0.0       # how clear the target is (higher is better)
    auto: bool = True        # found automatically (False: placed or moved by hand)
    use: bool = True
    pred_u: float = 0.0      # where the photo's tags put it
    pred_v: float = 0.0
    gsd: float = 0.0         # ground size of one pixel there (CRS units)


@dataclass
class GcpSet:
    crs: str                                         # "EPSG:6543" (anything pyproj reads)
    points: list = field(default_factory=list)       # [Checkpoint]
    marks: list = field(default_factory=list)        # [Mark]

    def point(self, name) -> Checkpoint | None:
        return next((p for p in self.points if p.name == name), None)

    def marks_of(self, name) -> list:
        return [m for m in self.marks if m.gcp == name]


# ------------------------------------------------------------------ camera model
def focal_px(meta) -> float | None:
    """Focal length in pixels, from the 35 mm-equivalent focal length (diagonal 43.27 mm)."""
    if not (meta.width and meta.height):
        return None
    diag = math.hypot(meta.width, meta.height)
    if meta.focal_35mm:
        return meta.focal_35mm * diag / 43.2666
    if meta.focal_mm:            # guess a 1-inch sensor (13.2 mm wide), DJI's usual
        return meta.focal_mm / 13.2 * max(meta.width, meta.height)
    return None


class _ToCrs:
    def __init__(self, crs):
        from pyproj import CRS, Transformer
        self.crs = CRS.from_user_input(crs)
        self.tf = Transformer.from_crs(4326, self.crs, always_xy=True)
        try:
            self.unit_m = float(self.crs.axis_info[0].unit_conversion_factor)
        except (IndexError, AttributeError):
            self.unit_m = 1.0

    def __call__(self, lon, lat):
        return self.tf.transform(lon, lat)


def camera_axes(yaw_deg: float, pitch_deg: float):
    """right, up (image top), forward (viewing direction) in east-north-up.
    DJI: yaw = heading clockwise from north, pitch -90 = straight down."""
    y, p = math.radians(yaw_deg or 0.0), math.radians(pitch_deg if pitch_deg is not None else -90.0)
    fwd = np.array([math.sin(y), math.cos(y), 0.0])
    right = np.array([math.cos(y), -math.sin(y), 0.0])
    up = np.array([0.0, 0.0, 1.0])
    f2 = math.cos(p) * fwd + math.sin(p) * up
    u2 = -math.sin(p) * fwd + math.cos(p) * up
    return right, u2, f2


def project(meta, cam_xyz, point_xyz, fpx: float):
    """Pixel (u, v) of a ground point in a photo, or None when it is behind the camera."""
    right, up, fwd = camera_axes(meta.gimbal_yaw, meta.gimbal_pitch)
    d = np.asarray(point_xyz, float) - np.asarray(cam_xyz, float)
    z = float(d @ fwd)
    if z <= 0:
        return None
    u = meta.width / 2 + fpx * float(d @ right) / z
    v = meta.height / 2 - fpx * float(d @ up) / z
    return u, v, z


def camera_position(meta, to_crs: _ToCrs, ground_z: float):
    """Camera X, Y, Z in the GCPs' coordinate system (Z: from the height above take-off
    when the photo's absolute altitude and the GCP heights don't agree)."""
    x, y = to_crs(meta.lon, meta.lat)
    um = to_crs.unit_m
    h_rel = (meta.alt_rel or 0.0) / um
    z = None
    if meta.alt_abs is not None:
        z_abs = meta.alt_abs / um
        if abs((z_abs - ground_z) - h_rel) < 20.0 / um or not meta.alt_rel:
            z = z_abs
    if z is None:
        z = ground_z + h_rel
    return np.array([x, y, z])


# ------------------------------------------------------------------ target finder
def _integral(a: np.ndarray) -> np.ndarray:
    s = np.zeros((a.shape[0] + 1, a.shape[1] + 1), np.float64)
    s[1:, 1:] = a.cumsum(0).cumsum(1)
    return s


def _box(S, r0, c0, r1, c1):
    """Sum of a[r0:r1, c0:c1] for arrays of corners (broadcast)."""
    return S[r1, c1] - S[r0, c1] - S[r1, c0] + S[r0, c0]


def checker_response(gray: np.ndarray, half: int) -> np.ndarray:
    """How much each pixel looks like the centre of a 2x2 checkerboard of quarter size `half`
    (square or turned 45 degrees). Same shape as gray, 0 near the edges."""
    g = gray.astype(np.float64)
    H, W = g.shape
    out = np.zeros_like(g)
    h = max(2, int(half))
    q = max(1, h // 2)
    k = int(round(h * 0.75))
    mg = max(h, k + q)                     # room the boxes need around a pixel
    if H <= 2 * mg + 2 or W <= 2 * mg + 2:
        return out
    S = _integral(g)
    rr, cc = np.mgrid[mg:H - mg, mg:W - mg]
    area = float(h * h)
    tl = _box(S, rr - h, cc - h, rr, cc) / area
    tr = _box(S, rr - h, cc, rr, cc + h) / area
    bl = _box(S, rr, cc - h, rr + h, cc) / area
    br = _box(S, rr, cc, rr + h, cc + h) / area
    a = (tl + br) / 2 - (tr + bl) / 2
    square = np.abs(a) - 0.5 * (np.abs(tl - br) + np.abs(tr - bl))
    # 45 degrees: the quarters point up, right, down, left
    n_ = _box(S, rr - k - q, cc - q, rr - k + q, cc + q)
    s_ = _box(S, rr + k - q, cc - q, rr + k + q, cc + q)
    e_ = _box(S, rr - q, cc + k - q, rr + q, cc + k + q)
    w_ = _box(S, rr - q, cc - k - q, rr + q, cc - k + q)
    ar = float((2 * q) ** 2)
    n_, s_, e_, w_ = n_ / ar, s_ / ar, e_ / ar, w_ / ar
    b = (n_ + s_) / 2 - (e_ + w_) / 2
    diag = np.abs(b) - 0.5 * (np.abs(n_ - s_) + np.abs(e_ - w_))
    out[mg:H - mg, mg:W - mg] = np.maximum(square, diag)
    return out


def find_target(gray: np.ndarray, u: float, v: float, radius: float, target_px: float):
    """The target centre near (u, v) in a grey photo: (u, v, score) or None.

    score: the checkerboard response at the peak divided by the typical response
    around it (above ~4 is a clear target)."""
    H, W = gray.shape
    r = int(max(20, radius))
    c0, c1 = int(max(0, u - r)), int(min(W, u + r))
    r0, r1 = int(max(0, v - r)), int(min(H, v + r))
    if c1 - c0 < 16 or r1 - r0 < 16:
        return None
    win = gray[r0:r1, c0:c1].astype(np.float64)
    best = None
    for f in (0.22, 0.32, 0.45):
        half = max(2, int(round(target_px * f)))
        resp = checker_response(win, half)
        if not resp.any():
            continue
        yy, xx = np.mgrid[r0:r1, c0:c1]
        sigma = max(radius * 0.6, 10.0)
        w8 = np.exp(-((xx - u) ** 2 + (yy - v) ** 2) / (2 * sigma ** 2))
        weighted = resp * (0.35 + 0.65 * w8)
        i = int(np.argmax(weighted))
        pr, pc = divmod(i, weighted.shape[1])
        peak = resp[pr, pc]
        if peak <= 0:
            continue
        pos = resp[resp > 0]
        noise = float(np.percentile(pos, 99)) if pos.size > 50 else 1e-9
        # the second best peak away from this one
        mask = resp.copy()
        m = max(3, half * 2)
        mask[max(0, pr - m):pr + m + 1, max(0, pc - m):pc + m + 1] = 0
        second = float(mask.max()) if mask.any() else 0.0
        score = float(peak / max(noise, 1e-9)) * min(3.0, peak / max(second, 1e-9))
        # sub-pixel: centroid of the response around the peak
        a0, a1 = max(0, pr - 2), min(resp.shape[0], pr + 3)
        b0, b1 = max(0, pc - 2), min(resp.shape[1], pc + 3)
        patch = np.clip(resp[a0:a1, b0:b1], 0, None)
        if patch.sum() > 0:
            gy, gx = np.mgrid[a0:a1, b0:b1]
            fr = float((gy * patch).sum() / patch.sum())
            fc = float((gx * patch).sum() / patch.sum())
        else:
            fr, fc = float(pr), float(pc)
        cand = (c0 + fc + 0.5, r0 + fr + 0.5, score)
        if best is None or cand[2] > best[2]:
            best = cand
    return best


def load_gray(path: str) -> np.ndarray:
    from PIL import Image
    with Image.open(path) as im:          # DJI photos are stored upright
        return np.asarray(im.convert("L"), dtype=np.uint8)


# ------------------------------------------------------------------ the whole job
def detect(images, gs: GcpSet, target_m: float = 0.6, max_per_gcp: int = 10, min_score: float = 2.5,
           progress=None, cancelled=lambda: False, loader=load_gray) -> GcpSet:
    """Find every GCP in the photos (fills gs.marks, keeping hand-placed marks)."""
    to = _ToCrs(gs.crs)
    pts = [(p, np.array([p.x, p.y, p.z])) for p in gs.points]
    usable = [m for m in images if m.lat is not None and m.lon is not None and m.width and m.height]
    # which photos see which GCP (from the tags only)
    plan: dict = {}
    for m in usable:
        fpx = focal_px(m)
        if not fpx:
            continue
        for p, xyz in pts:
            cam = camera_position(m, to, p.z)
            pr = project(m, cam, xyz, fpx)
            if pr is None:
                continue
            u, v, dist = pr
            margin = 0.03 * m.width
            if not (margin <= u <= m.width - margin and margin <= v <= m.height - margin):
                continue
            gsd = dist / fpx
            plan.setdefault(m.path, (m, []))[1].append((p, u, v, gsd))
    # the photos nearest straight above each GCP first (sharpest, least distorted)
    per: dict = {}
    for path, (m, lst) in plan.items():
        for p, u, v, gsd in lst:
            off = math.hypot(u - m.width / 2, v - m.height / 2) / max(m.width, m.height)
            per.setdefault(p.name, []).append((off, path, u, v, gsd))
    keep_paths = set()
    for name, lst in per.items():
        lst.sort()
        for t in lst[:max_per_gcp * 2]:
            keep_paths.add((name, t[1]))
    hand = [k for k in gs.marks if not k.auto]
    hand_keys = {(k.gcp, k.image) for k in hand}
    found = []
    todo = [p for p in plan if any((n.name, p) in keep_paths for n, *_ in plan[p][1])]
    for i, path in enumerate(todo):
        if cancelled():
            raise RuntimeError("Cancelled")
        m, lst = plan[path]
        try:
            gray = loader(path)
        except Exception:  # noqa: BLE001 - an unreadable photo is skipped
            continue
        for p, u, v, gsd in lst:
            if (p.name, path) not in keep_paths or (p.name, m.name) in hand_keys:
                continue
            tpx = target_m / to.unit_m / max(gsd, 1e-9)
            radius = max(0.08 * max(m.width, m.height), 4.0 / to.unit_m / max(gsd, 1e-9))
            hit = find_target(gray, u, v, radius, tpx)
            if hit and hit[2] >= min_score:
                found.append(Mark(p.name, m.name, path, hit[0], hit[1], hit[2], True, True, u, v, gsd))
        if progress:
            progress(int(100 * (i + 1) / max(len(todo), 1)), f"Looking for the targets in photo {i + 1}/{len(todo)}")
    # agree with each other: the gap from the prediction, on the ground, is about the same
    out = list(hand)
    for name in {k.gcp for k in found}:
        ks = [k for k in found if k.gcp == name]
        if len(ks) >= 3:
            gx = np.array([(k.u - k.pred_u) * k.gsd for k in ks])
            gy = np.array([(k.v - k.pred_v) * k.gsd for k in ks])
            mx, my = np.median(gx), np.median(gy)
            tol = max(1.0 / to.unit_m, 3 * target_m / to.unit_m)
            ks = [k for k, a, b in zip(ks, gx, gy) if math.hypot(a - mx, b - my) <= tol]
        ks.sort(key=lambda k: -k.score)
        out += ks[:max_per_gcp]
    gs.marks = out
    return gs


# ------------------------------------------------------------------ files
def write_gcp_list(path: str, gs: GcpSet) -> int:
    """ODM's gcp_list.txt (first line the coordinate system). Returns the number of marks written."""
    from pyproj import CRS
    crs = CRS.from_user_input(gs.crs)
    epsg = crs.to_epsg()
    head = f"EPSG:{epsg}" if epsg else crs.to_proj4()
    n = 0
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(head + "\n")
        for k in gs.marks:
            p = gs.point(k.gcp)
            if p is None or not k.use:
                continue
            f.write(f"{p.x:.4f} {p.y:.4f} {p.z:.4f} {k.u:.2f} {k.v:.2f} {k.image} {k.gcp}\n")
            n += 1
    return n


def read_gcp_list(path: str, images=()) -> GcpSet:
    """Read a gcp_list.txt back (to check or change its marks)."""
    by_name = {m.name: m.path for m in images}
    with open(path, encoding="utf-8", errors="ignore") as f:
        lines = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    gs = GcpSet(crs=lines[0] if lines else "EPSG:4326")
    seen = {}
    for ln in lines[1:]:
        t = ln.split()
        if len(t) < 6:
            continue
        x, y, z, u, v = (float(a) for a in t[:5])
        img = t[5]
        name = t[6] if len(t) > 6 else f"{x:.2f},{y:.2f}"
        if name not in seen:
            seen[name] = Checkpoint(name, x, y, z)
            gs.points.append(seen[name])
        gs.marks.append(Mark(name, img, by_name.get(img, img), u, v, 0.0, False, True, u, v))
    return gs


def read_points_file(path: str, fmt: str = "PNEZD") -> list[Checkpoint]:
    return read_points(path, fmt)


def summary(gs: GcpSet) -> str:
    if not gs.points:
        return "No ground control points"
    seen = {k.gcp for k in gs.marks if k.use}
    few = [p.name for p in gs.points if 0 < len([k for k in gs.marks if k.gcp == p.name and k.use]) < 3]
    s = f"{len(gs.points)} GCPs · found in photos: {len(seen)} of them · {sum(k.use for k in gs.marks)} marks"
    if few:
        s += f" · fewer than 3 photos: {', '.join(few)}"
    missing = [p.name for p in gs.points if p.name not in seen]
    if missing:
        s += f" · not found: {', '.join(missing)}"
    return s


def default_path(project_folder: str) -> str:
    return os.path.join(project_folder, "gcp_list.txt")


# ------------------------------------------------------------------ the survey's GCPs (gcp.json)
def save_set(path: str, gs: GcpSet, extra: dict | None = None):
    """Keep the GCPs, their marks and settings next to the survey (gcp.json)."""
    import json
    from dataclasses import asdict
    d = {"crs": gs.crs, "points": [asdict(p) for p in gs.points], "marks": [asdict(k) for k in gs.marks]}
    d.update(extra or {})
    from .fileio import replace, tmp_name
    tmp = tmp_name(path)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, default=float)
    replace(tmp, path)


def load_set(path: str) -> tuple[GcpSet, dict]:
    import json
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    pts = [Checkpoint(**{k: v for k, v in p.items() if k in Checkpoint.__dataclass_fields__})
           for p in d.get("points", [])]
    marks = [Mark(**{k: v for k, v in m.items() if k in Mark.__dataclass_fields__}) for m in d.get("marks", [])]
    extra = {k: v for k, v in d.items() if k not in ("crs", "points", "marks")}
    return GcpSet(d.get("crs", "EPSG:4326"), pts, marks), extra


def candidates(images, gs: GcpSet, name: str, n: int = 8) -> list[Mark]:
    """Photos that should show GCP `name` (nearest straight above it first), with where
    the tags put it: for marking it by hand when it wasn't found."""
    p = gs.point(name)
    if p is None:
        return []
    to = _ToCrs(gs.crs)
    xyz = np.array([p.x, p.y, p.z])
    out = []
    for m in images:
        if m.lat is None or m.lon is None or not (m.width and m.height):
            continue
        fpx = focal_px(m)
        if not fpx:
            continue
        pr = project(m, camera_position(m, to, p.z), xyz, fpx)
        if pr is None:
            continue
        u, v, dist = pr
        if not (0 <= u < m.width and 0 <= v < m.height):
            continue
        off = math.hypot(u - m.width / 2, v - m.height / 2) / max(m.width, m.height)
        out.append((off, Mark(name, m.name, m.path, u, v, 0.0, False, False, u, v, dist / fpx)))
    out.sort(key=lambda t: t[0])
    return [k for _o, k in out[:n]]
