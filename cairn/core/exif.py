"""Read drone image metadata: EXIF GPS + DJI XMP (RTK status, gimbal, altitude).

DJI writes most of the interesting survey metadata into an XMP packet using the
``drone-dji:`` namespace, e.g.::

    drone-dji:AbsoluteAltitude="+245.312"
    drone-dji:RelativeAltitude="+80.105"
    drone-dji:GimbalPitchDegree="-90.00"
    drone-dji:RtkFlag="50"           (50 = fixed, 34 = float, 16 = single)
    drone-dji:RtkStdLon="0.01124"    (metres, 1-sigma)
    drone-dji:RtkStdLat="0.01301"
    drone-dji:RtkStdHgt="0.02211"
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime

from PIL import Image

IMAGE_EXTS = {".jpg", ".jpeg", ".tif", ".tiff", ".dng"}

RTK_LABELS = {50: "Fixed", 34: "Float", 16: "Single", 0: "None"}

_XMP_ATTR = re.compile(r'drone-dji:(\w+)\s*=\s*"([^"]*)"')
_XMP_ELEM = re.compile(r"<drone-dji:(\w+)>([^<]*)</drone-dji:\1>")
_XMP_GENERIC = re.compile(r'(?:tiff|exif|xmp|Camera|crs):(\w+)\s*=\s*"([^"]*)"')


@dataclass
class ImageMeta:
    path: str
    name: str
    width: int = 0
    height: int = 0
    make: str = ""
    model: str = ""
    timestamp: str = ""            # ISO 8601
    lat: float | None = None
    lon: float | None = None
    alt_abs: float | None = None   # metres (as written by the aircraft)
    alt_rel: float | None = None   # metres above take-off point
    focal_mm: float | None = None
    focal_35mm: float | None = None
    gimbal_pitch: float | None = None
    gimbal_yaw: float | None = None
    rtk_flag: int | None = None
    rtk_std_h: float | None = None  # metres, horizontal 1-sigma
    rtk_std_v: float | None = None  # metres, vertical 1-sigma
    error: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def rtk_label(self) -> str:
        if self.rtk_flag is None:
            return "n/a"
        return RTK_LABELS.get(self.rtk_flag, f"Code {self.rtk_flag}")

    @property
    def is_rtk_fixed(self) -> bool:
        return self.rtk_flag == 50

    def gsd_cm(self) -> float | None:
        """Estimated ground sample distance in cm/pixel at the take-off-relative
        altitude, from the 35 mm-equivalent focal length (model independent)."""
        if not (self.alt_rel and self.focal_35mm and self.width and self.height):
            return None
        a, b = max(self.width, self.height), min(self.width, self.height)
        # Width of a 35 mm-equivalent sensor with this aspect ratio (diagonal 43.27 mm)
        width_eq = 43.2666 * a / math.hypot(a, b)
        return abs(self.alt_rel) * width_eq / (self.focal_35mm * a) * 100.0

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "ImageMeta":
        known = {k: d.get(k) for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


def _ratio(v) -> float:
    try:
        return float(v)
    except TypeError:
        num, den = v
        return float(num) / float(den) if den else 0.0


def _dms_to_deg(dms, ref) -> float | None:
    try:
        d, m, s = (_ratio(x) for x in dms)
    except Exception:
        return None
    val = d + m / 60.0 + s / 3600.0
    if ref in ("S", "W", b"S", b"W"):
        val = -val
    return val


def _read_xmp(path: str) -> str:
    """Return the raw XMP packet text (searched in the first 512 KB)."""
    try:
        with open(path, "rb") as f:
            data = f.read(512 * 1024)
    except OSError:
        return ""
    start = data.find(b"<x:xmpmeta")
    if start < 0:
        start = data.find(b"<rdf:RDF")
    if start < 0:
        return ""
    end = data.find(b"</x:xmpmeta>", start)
    if end < 0:
        end = data.find(b"</rdf:RDF>", start)
    if end < 0:
        return ""
    return data[start:end + 12].decode("utf-8", errors="ignore")


def _f(v) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace("+", ""))
    except ValueError:
        return None


def read_image_meta(path: str) -> ImageMeta:
    meta = ImageMeta(path=path, name=os.path.basename(path))
    try:
        with Image.open(path) as im:
            meta.width, meta.height = im.size
            exif = im.getexif()
            meta.make = str(exif.get(0x010F, "")).strip("\x00 ")
            meta.model = str(exif.get(0x0110, "")).strip("\x00 ")
            ifd = exif.get_ifd(0x8769)  # Exif IFD
            dt = ifd.get(0x9003) or exif.get(0x0132)
            if dt:
                try:
                    meta.timestamp = datetime.strptime(str(dt).strip("\x00 "), "%Y:%m:%d %H:%M:%S").isoformat()
                except ValueError:
                    meta.timestamp = str(dt)
            if 0x920A in ifd:
                meta.focal_mm = _ratio(ifd[0x920A])
            if 0xA405 in ifd:
                meta.focal_35mm = float(ifd[0xA405]) or None
            gps = exif.get_ifd(0x8825)
            if gps:
                if 2 in gps and 4 in gps:
                    meta.lat = _dms_to_deg(gps[2], gps.get(1, "N"))
                    meta.lon = _dms_to_deg(gps[4], gps.get(3, "E"))
                if 6 in gps:
                    alt = _ratio(gps[6])
                    if gps.get(5, 0) in (1, b"\x01"):
                        alt = -alt
                    meta.alt_abs = alt
    except Exception as exc:  # unreadable / not an image
        meta.error = str(exc)
        return meta

    xmp = _read_xmp(path)
    if xmp:
        vals = dict(_XMP_ATTR.findall(xmp))
        vals.update(dict(_XMP_ELEM.findall(xmp)))
        if "AbsoluteAltitude" in vals:
            meta.alt_abs = _f(vals["AbsoluteAltitude"])
        meta.alt_rel = _f(vals.get("RelativeAltitude"))
        meta.gimbal_pitch = _f(vals.get("GimbalPitchDegree"))
        meta.gimbal_yaw = _f(vals.get("GimbalYawDegree"))
        flag = _f(vals.get("RtkFlag"))
        meta.rtk_flag = int(flag) if flag is not None else None
        sx, sy = _f(vals.get("RtkStdLon")), _f(vals.get("RtkStdLat"))
        if sx is not None and sy is not None:
            meta.rtk_std_h = math.hypot(sx, sy)
        meta.rtk_std_v = _f(vals.get("RtkStdHgt"))
        if meta.lat is None and "GpsLatitude" in vals:
            meta.lat = _f(vals.get("GpsLatitude"))
            meta.lon = _f(vals.get("GpsLongitude") or vals.get("GpsLongtitude"))
        for k in ("CalibratedFocalLength", "CalibratedOpticalCenterX", "CalibratedOpticalCenterY",
                  "DewarpFlag", "FlightYawDegree", "ImageSource", "SurveyingMode"):
            if k in vals:
                meta.extra[k] = vals[k]
    return meta


def read_many(paths, progress=None, cancelled=lambda: False, workers: int = 0) -> list[ImageMeta]:
    """read_image_meta for many photos at once (several files read side by side: much quicker from an SD
    card, a USB drive or a network share). In the same order as ``paths``. progress(done, total)."""
    from concurrent.futures import ThreadPoolExecutor
    paths = list(paths)
    if not paths:
        return []
    n = workers or min(16, max(4, (os.cpu_count() or 4)))
    out: list[ImageMeta | None] = [None] * len(paths)
    with ThreadPoolExecutor(max_workers=n) as pool:
        for i, m in enumerate(pool.map(read_image_meta, paths, chunksize=8)):
            out[i] = m
            if cancelled():
                pool.shutdown(wait=False, cancel_futures=True)
                raise RuntimeError("Cancelled")
            if progress and (i % 10 == 0 or i == len(paths) - 1):
                progress(i + 1, len(paths))
    return out  # type: ignore[return-value]


def list_images(folder: str) -> list[str]:
    out = []
    for root, _dirs, files in os.walk(folder):
        for fn in files:
            if os.path.splitext(fn)[1].lower() in IMAGE_EXTS:
                out.append(os.path.join(root, fn))
    return sorted(out)


@dataclass
class FlightSummary:
    count: int
    with_gps: int
    cameras: list[str]
    rtk_fixed: int
    rtk_float: int
    rtk_other: int
    mean_std_h: float | None
    mean_std_v: float | None
    gsd_cm: float | None
    first_time: str
    last_time: str
    nadir_pct: float

    @property
    def rtk_fixed_pct(self) -> float:
        return 100.0 * self.rtk_fixed / self.count if self.count else 0.0


def summarize(metas: list[ImageMeta]) -> FlightSummary:
    import statistics as st
    ok = [m for m in metas if not m.error]
    gps = [m for m in ok if m.lat is not None]
    cams = sorted({f"{m.make} {m.model}".strip() for m in ok if m.model})
    fixed = sum(1 for m in ok if m.rtk_flag == 50)
    flt = sum(1 for m in ok if m.rtk_flag == 34)
    sh = [m.rtk_std_h for m in ok if m.rtk_std_h is not None]
    sv = [m.rtk_std_v for m in ok if m.rtk_std_v is not None]
    g = [x for x in (m.gsd_cm() for m in ok) if x]
    times = sorted(m.timestamp for m in ok if m.timestamp)
    pitched = [m for m in ok if m.gimbal_pitch is not None]
    nadir = sum(1 for m in pitched if m.gimbal_pitch <= -80)
    return FlightSummary(
        count=len(ok), with_gps=len(gps), cameras=cams,
        rtk_fixed=fixed, rtk_float=flt, rtk_other=len(ok) - fixed - flt,
        mean_std_h=st.mean(sh) if sh else None, mean_std_v=st.mean(sv) if sv else None,
        gsd_cm=st.median(g) if g else None,
        first_time=times[0] if times else "", last_time=times[-1] if times else "",
        nadir_pct=100.0 * nadir / len(pitched) if pitched else 0.0,
    )


def is_damaged(path: str) -> bool:
    """True if the photo can't be read whole (cut off while copying, a bad SD card…). OpenDroneMap
    stops the whole run on one such photo ("Unable to load image")."""
    try:
        from PIL import Image, ImageFile
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        with Image.open(path) as im:
            im.draft("RGB", (im.width // 8, im.height // 8))     # JPEG: decode at 1/8 size, still reads it all
            im.load()
        return False
    except Exception:  # noqa: BLE001
        return True


def damaged_photos(paths, workers: int = 8, progress=None) -> list[str]:
    """The photos among ``paths`` that are damaged (checked in parallel)."""
    from concurrent.futures import ThreadPoolExecutor
    paths = list(paths)
    bad = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for i, (p, b) in enumerate(zip(paths, ex.map(is_damaged, paths)), 1):
            if b:
                bad.append(p)
            if progress and i % 20 == 0:
                progress(i, len(paths))
    return bad
