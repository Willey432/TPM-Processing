"""How good a survey's point cloud is, in a word and the figures behind it (for the Projects page).

From what each survey already has: OpenDroneMap's stats.json (photos aligned, ground sample distance,
points and area), the photos' RTK status, ground control points, and the quality setting it was processed
with. The result is kept in the survey file (``project.processing["quality"]``), so it travels with the
survey to every computer.

Grades, named like the quality settings on Photos & processing (what the point cloud is good for):
* **Volumetric**: nearly every photo aligned (95 %+), a point at least every 5 cm, RTK fixed (90 %+) or
  GCPs, processed at Volumetric (or Maximum detail).
* **Standard**: most photos aligned (85 %+) and a point at least every 10 cm, but something to check, or
  processed at Standard.
* **Quick Look**: photos missing from the model or a thin point cloud (volumes may be off), or processed
  as a Draft quick look.

A point cloud is never graded above the setting it was processed with.

Qt-free."""
from __future__ import annotations

import json
import math
import os

GOOD, FAIR, POOR = VOLUMETRIC, STANDARD, QUICK_LOOK = "Volumetric", "Standard", "Quick Look"
GRADES = (QUICK_LOOK, STANDARD, VOLUMETRIC)     # lowest first
PRESET_LEVEL = {"draft": 0, "standard": 1, "volumetric": 2, "max": 2}   # the best grade each setting can reach

GOOD_ALIGNED, FAIR_ALIGNED = 95.0, 85.0         # % of photos in the model
GOOD_SPACING_CM, FAIR_SPACING_CM = 5.0, 10.0    # average distance between points
GOOD_RTK_FIXED = 90.0                           # % of photos with an RTK fixed position
HIGH_REPROJ_PX = 1.5                            # average reprojection error that says the model is strained


def stats_path(project) -> str:
    """ODM's stats.json for a survey: in its processing folder, else next to its point cloud's folder."""
    cands = []
    if getattr(project, "odm_dir", ""):
        cands.append(os.path.join(project.odm_dir, "odm_report", "stats.json"))
    cloud = getattr(project, "cloud_path", "")
    if cloud:
        cands.append(os.path.join(os.path.dirname(os.path.dirname(cloud)), "odm_report", "stats.json"))
        cands.append(os.path.join(os.path.dirname(cloud), "odm_report", "stats.json"))
    return next((c for c in cands if os.path.isfile(c)), "")


def read_stats(path: str) -> dict:
    """The figures used here from ODM's stats.json (empty if it can't be read)."""
    try:
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return {}
    out: dict = {}
    rs = s.get("reconstruction_statistics") or {}
    out["aligned"] = rs.get("reconstructed_shots_count")
    out["total"] = rs.get("initial_shots_count")
    out["reproj_px"] = (s.get("reprojection_errors") or {}).get("average_error") or \
        rs.get("reprojection_error_normalized")
    out["gsd_cm"] = (s.get("odm_processing_statistics") or {}).get("average_gsd")
    out["area_m2"] = (s.get("processing_statistics") or {}).get("area")
    try:
        stat = s["point_cloud_statistics"]["stats"]["statistic"]
        out["points"] = int(max(x.get("count", 0) for x in stat))
    except (KeyError, TypeError, ValueError):
        pass
    return {k: v for k, v in out.items() if v is not None}


def _cloud_points(path: str) -> int:
    """Points in a LAS/LAZ file on this computer (from its header only; 0 if not here)."""
    if not path or not os.path.isfile(path) or os.path.splitext(path)[1].lower() not in (".las", ".laz"):
        return 0
    try:
        import laspy
        with laspy.open(path) as fh:
            return int(fh.header.point_count)
    except Exception:  # noqa: BLE001
        return 0


def assess(project, stats: str = "") -> dict:
    """The point cloud's grade and the figures behind it; {} for a survey without a point cloud or surface."""
    from ..engine import odm
    if not (getattr(project, "cloud_path", "") or getattr(project, "dsm_path", "")):
        return {}
    q: dict = {}
    proc = getattr(project, "processing", None) or {}
    preset = proc.get("preset")
    if preset in odm.PRESETS:
        q["preset"] = preset
        q["preset_label"] = odm.PRESETS[preset]["label"].split(" (")[0].split(" - ")[0]
    sp = stats if stats and os.path.isfile(stats) else stats_path(project)
    st = read_stats(sp) if sp else {}
    q.update({k: st[k] for k in ("aligned", "total", "reproj_px", "gsd_cm", "area_m2") if k in st})
    points = _cloud_points(getattr(project, "cloud_path", "")) or st.get("points", 0)
    if points:
        q["points"] = int(points)
    if points and st.get("area_m2"):
        q["density"] = points / float(st["area_m2"])
        q["spacing_cm"] = 100.0 / math.sqrt(q["density"])
    images = getattr(project, "images", None) or []
    rtk = [m for m in images if getattr(m, "rtk_flag", None) is not None]
    if rtk:
        q["rtk_fixed_pct"] = 100.0 * sum(1 for m in rtk if m.rtk_flag == 50) / len(rtk)
    gcp = proc.get("gcp_file") or getattr(project, "gcp_file", "")
    q["gcps"] = bool(gcp)
    grade(q)
    return q


def grade(q: dict) -> dict:
    """Sets q["grade"] and q["notes"] (what holds it back) from the figures in q."""
    notes: list[str] = []
    level = 2                                   # 2 good, 1 fair, 0 poor

    def cap(to, why):
        nonlocal level
        level = min(level, to)
        notes.append(why)

    if q.get("aligned") and q.get("total"):
        pct = 100.0 * q["aligned"] / q["total"]
        q["aligned_pct"] = pct
        if pct < FAIR_ALIGNED:
            cap(0, f"only {q['aligned']:,} of {q['total']:,} photos are in the model")
        elif pct < GOOD_ALIGNED:
            cap(1, f"{q['total'] - q['aligned']:,} of {q['total']:,} photos are not in the model")
    if q.get("spacing_cm"):
        s = q["spacing_cm"]
        if s > FAIR_SPACING_CM:
            cap(0, f"thin point cloud (a point every {s:.0f} cm)")
        elif s > GOOD_SPACING_CM:
            cap(1, f"a point every {s:.0f} cm (5 cm or less is good)")
    if "rtk_fixed_pct" in q:
        if q["rtk_fixed_pct"] < GOOD_RTK_FIXED and not q.get("gcps"):
            cap(1, f"RTK fixed on {q['rtk_fixed_pct']:.0f}% of photos and no GCPs")
    elif not q.get("gcps"):
        cap(1, "no RTK or GCPs: positions from the drone's ordinary GPS")
    if q.get("reproj_px") and q["reproj_px"] > HIGH_REPROJ_PX:
        cap(1, f"photos fit the model loosely ({q['reproj_px']:.1f} px)")
    top = PRESET_LEVEL.get(q.get("preset"), 2)
    if top < 2:
        cap(top, "processed as a Draft quick look" if top == 0 else "processed at Standard quality")
    if not any(k in q for k in ("aligned", "spacing_cm", "points")):
        q["grade"] = ""                         # nothing to judge it by (results imported without ODM's stats)
        q["notes"] = []
        return q
    q["grade"] = GRADES[level]
    q["notes"] = notes
    return q


def summary(q: dict) -> str:
    """One line: 'processed at Volumetric · 1.6 cm GSD · a point every 3 cm · 412/412 photos · RTK fixed 99%'."""
    if not q:
        return ""
    bits = []
    if q.get("preset_label"):
        bits.append(f"processed at {q['preset_label']}")
    if q.get("gsd_cm"):
        bits.append(f"{q['gsd_cm']:.1f} cm GSD")
    if q.get("spacing_cm"):
        bits.append(f"a point every {q['spacing_cm']:.1f} cm ({q['density']:,.0f}/m²)")
    elif q.get("points"):
        bits.append(f"{q['points'] / 1e6:.1f} M points")
    if q.get("aligned") and q.get("total"):
        bits.append(f"{q['aligned']:,}/{q['total']:,} photos aligned")
    if "rtk_fixed_pct" in q:
        bits.append(f"RTK fixed {q['rtk_fixed_pct']:.0f}%")
    if q.get("gcps"):
        bits.append("GCPs")
    return " · ".join(bits)
