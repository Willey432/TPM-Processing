"""Photogrammetry processing via OpenDroneMap (ODM).

ODM (https://opendronemap.org, AGPL-3.0) is run as a separate program; TPM Processing
only builds its command line, streams its log, and collects its outputs.
Three ways to run it:

* ``docker``  - ``docker run opendronemap/odm`` (Windows: Docker Desktop + WSL2).
* ``native``  - a native ODM install (Windows installer / Linux build): run.bat / run.sh.
* ``nodeodm`` - a NodeODM server (local or a bigger box on your network) over HTTP.

Pipeline (what the ODM stages do):
  dataset -> opensfm (feature matching, camera alignment using the RTK/GPS
  tags) -> openmvs (dense point cloud) -> filterpoints -> meshing ->
  georeferencing -> dem (DSM/DTM) -> orthophoto -> report
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field, asdict

DOCKER_IMAGE = "opendronemap/odm"

PRESETS = {
    "draft": {"label": "Draft - quick look", "pc-quality": "low", "feature-quality": "medium",
              "dem": 10.0, "ortho": 10.0},
    "standard": {"label": "Standard", "pc-quality": "medium", "feature-quality": "high",
                 "dem": 5.0, "ortho": 5.0},
    "volumetric": {"label": "Volumetric (recommended for stockpiles)", "pc-quality": "high",
                   "feature-quality": "high", "dem": 3.0, "ortho": 3.0},
    "max": {"label": "Maximum detail (slow)", "pc-quality": "ultra", "feature-quality": "ultra",
            "dem": 2.0, "ortho": 2.0},
}

# Faster with the same results (OpenDroneMap's own options, checked against its source):
# * triangulation places every camera at once from the RTK position and gimbal angles DJI writes in each
#   photo, instead of adding them one by one ("incremental"); ODM goes back to incremental by itself when
#   a photo has no angles.
# * plain SIFT features: the NVIDIA GPU extracts them (ODM's default, DSP-SIFT, runs only on the
#   processor), and on a processor alone SIFT is the quicker of the two.
# Extra arguments (Advanced) win over these.
# Every run uses the careful alignment (incremental, one photo at a time): the fast one (triangulation)
# built several sites upside down, and running a site twice costs more than doing it carefully once.
SPEED_OPTIONS = {"sfm-algorithm": "incremental", "feature-type": "sift"}

# The fast alignment (triangulation) now and then builds a site upside down: the ground mirrored far above
# the drone ("Negative GSD estimated, this might indicate a flipped Z-axis" in ODM's log), so the surface
# shows two planes hundreds of feet apart and a blotchy orthomosaic. Such a run is sent again once with
# the slower one-photo-at-a-time alignment, which doesn't do that.
FLIP_RETRY_ARGS = "--sfm-algorithm incremental"
FLIPPED_MESSAGE = "The run came out upside down (the fast alignment flipped the site)"


class FlippedRun(RuntimeError):
    """ODM built the site upside down: run it again with FLIP_RETRY_ARGS."""


def flipped(lines) -> bool:
    return any("flipped z-axis" in str(ln).lower() for ln in (lines or []))


def check_not_flipped(client, uuid: str, extra_args: str = ""):
    """Raise FlippedRun if the finished task ``uuid`` came out upside down (and wasn't already the retry)."""
    if FLIP_RETRY_ARGS.split()[-1] in (extra_args or "") or SPEED_OPTIONS["sfm-algorithm"] == "incremental":
        return
    try:
        lines = client.output(uuid, 0)
    except Exception:  # noqa: BLE001  (no log: nothing to tell)
        return
    if flipped(lines):
        raise FlippedRun(FLIPPED_MESSAGE)


# progress (%) at which each ODM stage starts
STAGES = [
    ("dataset", 2, "Loading images"), ("split", 4, "Planning"), ("merge", 4, "Planning"),
    ("opensfm", 5, "Aligning cameras"), ("openmvs", 40, "Densifying point cloud"),
    ("odm_filterpoints", 70, "Filtering points"), ("odm_meshing", 74, "Meshing"),
    ("mvs_texturing", 78, "Texturing"), ("odm_georeferencing", 82, "Georeferencing"),
    ("odm_dem", 86, "Building DSM / DTM"), ("odm_orthophoto", 92, "Building orthomosaic"),
    ("odm_report", 97, "Writing processing report"), ("odm_postprocess", 99, "Finishing"),
]


@dataclass
class OdmOptions:
    preset: str = "volumetric"
    dem_resolution_cm: float = 3.0
    ortho_resolution_cm: float = 3.0
    dtm: bool = True
    gpu: bool = False
    auto_boundary: bool = True
    skip_3dmodel: bool = True
    gcp_file: str = ""
    gps_accuracy_m: float = 0.0       # 0 = let ODM read RTK accuracy from the image tags
    max_concurrency: int = 0          # 0 = all cores
    fast: bool = True                 # SPEED_OPTIONS
    extra_args: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__})


def odm_args(opt: OdmOptions, gcp_path_in_runtime: str | None = None) -> list[str]:
    p = PRESETS.get(opt.preset, PRESETS["standard"])
    a = ["--dsm", "--cog", "--pc-quality", p["pc-quality"], "--feature-quality", p["feature-quality"],
         "--dem-resolution", f"{opt.dem_resolution_cm:g}", "--orthophoto-resolution", f"{opt.ortho_resolution_cm:g}"]
    if opt.dtm:
        a.append("--dtm")
    if opt.auto_boundary:
        a.append("--auto-boundary")
    if opt.skip_3dmodel:
        a.append("--skip-3dmodel")
    if opt.gps_accuracy_m and opt.gps_accuracy_m > 0:
        a += ["--gps-accuracy", f"{opt.gps_accuracy_m:g}"]
    if opt.max_concurrency:
        a += ["--max-concurrency", str(int(opt.max_concurrency))]
    if opt.fast:
        given = {o["name"] for o in parse_extra_args(opt.extra_args)}
        for k, v in SPEED_OPTIONS.items():
            if k not in given:
                a += [f"--{k}", v]
    if gcp_path_in_runtime:
        a += ["--gcp", gcp_path_in_runtime]
    if opt.extra_args.strip():
        import shlex
        a += shlex.split(opt.extra_args, posix=os.name != "nt")
    return a


def nodeodm_options(opt: OdmOptions) -> list[dict]:
    """Same settings as name/value pairs for the NodeODM API."""
    p = PRESETS.get(opt.preset, PRESETS["standard"])
    o = [{"name": "dsm", "value": True}, {"name": "cog", "value": True},
         {"name": "pc-quality", "value": p["pc-quality"]}, {"name": "feature-quality", "value": p["feature-quality"]},
         {"name": "dem-resolution", "value": opt.dem_resolution_cm},
         {"name": "orthophoto-resolution", "value": opt.ortho_resolution_cm}]
    if opt.dtm:
        o.append({"name": "dtm", "value": True})
    if opt.auto_boundary:
        o.append({"name": "auto-boundary", "value": True})
    if opt.skip_3dmodel:
        o.append({"name": "skip-3dmodel", "value": True})
    if opt.gps_accuracy_m and opt.gps_accuracy_m > 0:
        o.append({"name": "gps-accuracy", "value": opt.gps_accuracy_m})
    if opt.max_concurrency:
        o.append({"name": "max-concurrency", "value": int(opt.max_concurrency)})
    if opt.fast:
        o += [{"name": k, "value": v} for k, v in SPEED_OPTIONS.items()]
    extra = parse_extra_args(opt.extra_args)
    given = {x["name"] for x in extra}
    return [x for x in o if x["name"] not in given] + extra


def parse_extra_args(text: str) -> list[dict]:
    """'--split 400 --split-overlap 100 --fast-orthophoto' -> NodeODM name/value pairs."""
    import shlex
    toks = shlex.split(text or "", posix=os.name != "nt")
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        if not t.startswith("--"):
            i += 1
            continue
        name = t[2:]
        if "=" in name:
            name, val = name.split("=", 1)
            i += 1
        elif i + 1 < len(toks) and not toks[i + 1].startswith("--"):
            val = toks[i + 1]
            i += 2
        else:
            val = True
            i += 1
        if isinstance(val, str):
            try:
                val = int(val)
            except ValueError:
                try:
                    val = float(val)
                except ValueError:
                    pass
        out = [x for x in out if x["name"] != name] + [{"name": name, "value": val}]
    return out


def unique_names(paths: list[str]) -> list[str]:
    """File names for one flat folder. Photos with the same name in different
    folders (100MEDIA/DJI_0001.JPG and 101MEDIA/DJI_0001.JPG) get their
    folder's name in front, so none is lost. Case-insensitive (Windows)."""
    from collections import Counter
    base = [os.path.basename(p) for p in paths]
    count = Counter(b.lower() for b in base)
    out, used = [], set()
    for p, b in zip(paths, base):
        name = f"{os.path.basename(os.path.dirname(p)) or 'images'}_{b}" if count[b.lower()] > 1 else b
        stem, ext = os.path.splitext(name)
        k, n = name, 2
        while k.lower() in used:
            k = f"{stem}_{n}{ext}"
            n += 1
        used.add(k.lower())
        out.append(k)
    return out


def prepare_workspace(work_dir: str, image_paths: list[str], link: bool = True) -> str:
    """Create <work_dir>/images with the input images (hard links when
    possible so no disk space is used; copies otherwise)."""
    img_dir = os.path.join(work_dir, "images")
    os.makedirs(img_dir, exist_ok=True)
    for src, name in zip(image_paths, unique_names(image_paths)):
        dst = os.path.join(img_dir, name)
        if os.path.exists(dst):
            continue
        try:
            if link:
                os.link(src, dst)
            else:
                raise OSError
        except OSError:
            shutil.copy2(src, dst)
    return img_dir


ODM_IMAGE_EXT = (".jpg", ".jpeg", ".tif", ".tiff", ".png", ".dng")


def count_images(img_dir: str) -> int:
    """Photos ODM can read in ``img_dir`` (non-empty files with an image extension)."""
    try:
        return sum(1 for e in os.scandir(img_dir)
                   if e.is_file() and e.name.lower().endswith(ODM_IMAGE_EXT) and e.stat().st_size > 0)
    except OSError:
        return 0


def mac_needs_amd64() -> bool:
    import platform
    return sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64")


def docker_command(work_dir: str, opt: OdmOptions, image_dir: str | None = None) -> list[str]:
    """`docker run` command. The project work dir is mounted at /datasets/code.
    If the images live elsewhere they are mounted read-only at
    /datasets/code/images, avoiding a copy."""
    wd = os.path.abspath(work_dir)
    # A fixed name per processing folder lets TPM Processing find the run again if it is
    # closed while processing, and stop it properly on Cancel.
    cmd = ["docker", "run", "--rm", "--name", container_name(wd), "-v", f"{wd}:/datasets/code"]
    if image_dir:
        cmd += ["-v", f"{os.path.abspath(image_dir)}:/datasets/code/images:ro"]
    if opt.gpu and sys.platform != "darwin":
        cmd += ["--gpus", "all"]
    if mac_needs_amd64():                 # Apple silicon: OpenDroneMap's image runs through Rosetta
        cmd += ["--platform", "linux/amd64"]
    gcp = None
    if opt.gcp_file:
        shutil.copy2(opt.gcp_file, os.path.join(wd, "gcp_list.txt"))
        gcp = "/datasets/code/gcp_list.txt"
    image = DOCKER_IMAGE + (":gpu" if opt.gpu and sys.platform != "darwin" else "")
    return cmd + [image, "--project-path", "/datasets"] + odm_args(opt, gcp)


def native_command(odm_root: str, work_dir: str, opt: OdmOptions) -> list[str]:
    """Native ODM: run.bat (Windows) / run.sh (Linux) --project-path <parent> <name>."""
    script = os.path.join(odm_root, "run.bat" if os.name == "nt" else "run.sh")
    wd = os.path.abspath(work_dir)
    gcp = None
    if opt.gcp_file:
        shutil.copy2(opt.gcp_file, os.path.join(wd, "gcp_list.txt"))
        gcp = os.path.join(wd, "gcp_list.txt")
    cmd = [script, "--project-path", os.path.dirname(wd), os.path.basename(wd)] + odm_args(opt, gcp)
    if os.name == "nt":  # batch files must run through the command interpreter
        cmd = ["cmd", "/c"] + cmd
    return cmd


def stage_from_line(line: str):
    """Return (percent, label) if the ODM log line starts a stage."""
    if "Running" in line and "stage" in line:
        for key, pct, label in STAGES:
            if f"Running {key} stage" in line:
                return pct, label
    if "ODM app finished" in line:
        return 100, "Finished"
    return None


_PCT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s?%")


class ProgressModel:
    """A steady, never-backwards progress for an ODM run (0..100).

    The log only says when a stage starts, so a bar driven by that alone sits still and then jumps.
    Here each stage moves across its share of the bar by what its log lines show (images done,
    "nn%" figures) and, between those, creeps forward with the time the stage is expected to take,
    slowing as it nears the next stage's start so it never has to jump back."""

    def __init__(self, images: int = 0, expected_s: float = 0.0, clock=None):
        import time as _t
        self.clock = clock or _t.time
        self.images = max(int(images), 1)
        self.expected_s = expected_s or self.images * 12.0
        self.t0 = self.clock()
        self.k = -1                       # index in STAGES
        self.stage_t0 = self.t0
        self.label = "Starting"
        self.sub = 0.0                    # 0..1 within the stage, from the log
        self.counts = {"features": 0, "matching": 0, "added": 0, "depth": 0}
        self.floor = 0.0                  # from elsewhere (a processing server's own figure)
        self.best = 0.0
        self.done = False

    def _span(self, k):
        start = STAGES[k][1] if k >= 0 else 0.0
        end = STAGES[k + 1][1] if k + 1 < len(STAGES) else 100.0
        return start, max(end, start)

    def feed(self, line: str):
        st = stage_from_line(line)
        if st is not None:
            if st[0] >= 100:
                self.done = True
                self.label = st[1]
                return
            k = next((i for i, (key, _p, _l) in enumerate(STAGES) if f"Running {key} stage" in line), self.k)
            if k > self.k:
                self.k, self.stage_t0, self.sub, self.label = k, self.clock(), 0.0, st[1]
                self.counts = dict.fromkeys(self.counts, 0)
            return
        if self.k < 0:
            return
        key = STAGES[self.k][0]
        n = self.images
        sub = None
        if key == "opensfm":                  # features (0-30%), matching (30-70%), reconstruction (70-100%)
            if "features for image" in line or "Extracting" in line and "features" in line:
                self.counts["features"] += 1
                sub = 0.3 * min(1.0, self.counts["features"] / n)
            elif "Matching" in line and " and " in line:
                self.counts["matching"] += 1
                sub = 0.3 + 0.4 * min(1.0, self.counts["matching"] / (n * 6.0))
            elif "Adding" in line and ("shot" in line.lower() or "image" in line.lower()) or "added to reconstruction" in line:
                self.counts["added"] += 1
                sub = 0.7 + 0.3 * min(1.0, self.counts["added"] / n)
        elif key == "openmvs" and ("depth-map" in line.lower() or "depth map" in line.lower()):
            self.counts["depth"] += 1
            sub = 0.9 * min(1.0, self.counts["depth"] / n)
        m = _PCT.search(line)
        if sub is None and m and "RMS" not in line:
            v = float(m.group(1))
            if 0 <= v <= 100:
                sub = v / 100.0
        if sub is not None:
            self.sub = max(self.sub, min(sub, 0.98))

    def set_floor(self, pct: float):
        self.floor = max(self.floor, float(pct))

    def value(self) -> float:
        import math
        if self.done:
            self.best = 100.0
            return 100.0
        start, end = self._span(self.k)
        span = end - start
        # time creep: the stage's expected length is its share of the whole run
        tau = max(self.expected_s * span / 100.0, 5.0)
        creep = 0.9 * (1.0 - math.exp(-(self.clock() - self.stage_t0) / tau))
        frac = max(self.sub, creep)
        v = start + span * min(frac, 0.98)
        if self.k < 0:                         # before the first stage line
            v = min(2.0, 2.0 * (self.clock() - self.t0) / 30.0)
        self.best = max(self.best, v, self.floor)
        return min(self.best, 99.5)


def collect_outputs(work_dir: str) -> dict:
    """Locate ODM products in a finished project folder."""
    cand = {
        "dsm": ["odm_dem/dsm.tif"],
        "dtm": ["odm_dem/dtm.tif"],
        "ortho": ["odm_orthophoto/odm_orthophoto.tif"],
        "cloud": ["odm_georeferencing/odm_georeferenced_model.laz",
                  "odm_georeferencing/odm_georeferenced_model.las",
                  "entwine_pointcloud/ept.json"],
        "report": ["odm_report/report.pdf"],
        "stats": ["odm_report/stats.json", "opensfm/stats/stats.json"],
    }
    out = {}
    for k, rels in cand.items():
        for r in rels:
            p = os.path.join(work_dir, *r.split("/"))
            if os.path.exists(p) and not p.endswith("ept.json"):
                out[k] = p
                break
    return out


def why_no_surface(work_dir: str, log_path: str = "") -> str:
    """A plain reason why a finished run has no DSM, from what it produced and the end of its log."""
    outs = collect_outputs(work_dir)
    tail = ""
    for f in (log_path, os.path.join(work_dir, "task_output.txt")):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                tail = fh.read()[-60000:] + tail
        except (OSError, TypeError):
            pass
    low = tail.lower()
    st = read_stats(outs["stats"]) if "stats" in outs else {}
    shots, total = st.get("images_aligned"), st.get("images_total")
    if "fast-orthophoto" in low or "fast_orthophoto" in low:
        return "The run was set to fast orthophoto, which makes no surface: remove --fast-orthophoto."
    if "not enough supported images" in low or "no images found" in low:
        return "The server did not receive usable photos (JPG/TIF)."
    if shots is not None and total and shots < max(3, 0.3 * total):
        return (f"Only {shots} of {total} photos could be matched together, too few to build a surface. "
                "Usually low overlap, blurry photos, or photos from different flights mixed up.")
    if "reconstruction" in low and ("is empty" in low or "no reconstruction" in low):
        return ("The photos could not be matched together (no 3D reconstruction). Usually low overlap, "
                "very uniform ground, or photos without GPS.")
    if "memoryerror" in low or "killed" in low or "out of memory" in low:
        return "The server ran out of memory. Give Docker more memory (.wslconfig) or use a lower quality."
    if not outs:
        return "Nothing came back from the server (no point cloud, orthomosaic or surface)."
    have = ", ".join(sorted(outs))
    return f"It returned only: {have}."


def read_stats(path: str) -> dict:
    """Pull a few headline numbers from ODM's stats.json (best effort)."""
    try:
        with open(path) as f:
            s = json.load(f)
    except Exception:
        return {}
    out = {}
    try:
        rs = s.get("reconstruction_statistics", {})
        out["images_aligned"] = rs.get("reconstructed_shots_count")
        out["images_total"] = rs.get("initial_shots_count")
        out["tie_points"] = rs.get("reconstructed_points_count")
        out["reproj_error_px"] = s.get("reprojection_errors", {}).get("average_error") or \
            rs.get("reprojection_error_normalized")
        out["gsd_cm"] = s.get("odm_processing_statistics", {}).get("average_gsd")
        out["area_m2"] = s.get("processing_statistics", {}).get("area")
        gps = s.get("gps_errors", {})
        if gps:
            out["gps_rmse_m"] = {k: gps.get("error", {}).get(k) for k in ("x", "y", "z")} if "error" in gps else gps
    except Exception:
        pass
    return {k: v for k, v in out.items() if v is not None}


# ------------------------------------------------------------------ NodeODM
# What TPM Processing takes back from a server. NodeODM's all.zip then holds only these
# (not its 3D tiles, textured model, …): a much smaller download.
RESULT_OUTPUTS = ["odm_georeferencing/odm_georeferenced_model.laz", "odm_dem/dsm.tif", "odm_dem/dtm.tif",
                  "odm_orthophoto/odm_orthophoto.tif", "odm_report/report.pdf", "odm_report/stats.json",
                  "task_output.txt", "images.json"]


class NodeOdmError(RuntimeError):
    """The server answered, with an error (not a network problem)."""


class TaskGone(NodeOdmError):
    """The server doesn't have the task: removed, cleaned up after some days, or the server was reset."""


def is_network_error(exc: BaseException) -> bool:
    """True for problems that go away by themselves: no network, server restarting, timeouts."""
    try:
        import requests
    except ImportError:                     # pragma: no cover
        return isinstance(exc, (ConnectionError, TimeoutError, OSError))
    if isinstance(exc, (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError)):
        return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return exc.response.status_code >= 500 or exc.response.status_code in (408, 429)
    if isinstance(exc, requests.exceptions.ChunkedEncodingError):
        return True
    return False


def clean_token(token: str | None) -> str:
    """The token as NodeODM expects it, from whatever was pasted: drops spaces, quotes and a leading
    "Token:" copied along with it from processing_server.bat's window."""
    t = (token or "").strip().strip("'\"").strip()
    if t.lower().startswith("token"):
        t = t[5:].lstrip(" :=\t")
    return "".join(t.split())


class NodeOdmClient:
    """NodeODM REST client: resumable upload in batches, poll, download.

    Network trouble during one request is retried a few times here; longer
    outages (a laptop that is offline for hours) are the caller's to wait out
    (see core.batch). NodeODM reports most errors as {"error": …} with HTTP 200;
    those raise NodeOdmError (TaskGone when the task is unknown)."""

    STATUS = {10: "Queued", 20: "Running", 30: "Failed", 40: "Completed", 50: "Canceled"}

    def __init__(self, url: str, token: str = "", retries: int = 4, retry_wait: float = 3.0):
        import requests
        self.url = url.rstrip("/")
        if not self.url.startswith(("http://", "https://")):
            self.url = "http://" + self.url
        self.token = clean_token(token)
        try:                    # sending to this computer's own server: use the token it really runs with
            from ..core import serverhost
            if serverhost.is_this_computer(self.url):
                self.token = serverhost.local_token() or self.token
        except Exception:  # noqa: BLE001
            pass
        self.retries, self.retry_wait = retries, retry_wait
        self.s = requests.Session()

    def _p(self, path):
        sep = "&" if "?" in path else "?"
        return f"{self.url}{path}{sep}token={self.token}" if self.token else f"{self.url}{path}"

    @staticmethod
    def _json(r):
        try:
            d = r.json()
        except ValueError:
            d = None
        if r.status_code < 500 and isinstance(d, dict) and d.get("error"):
            msg = str(d["error"])
            low = msg.lower()
            if "not found" in low or "invalid uuid" in low or "no task" in low:
                raise TaskGone(msg)
            if "token" in low or "unauthorized" in low:
                raise NodeOdmError(f"The server refused the token ({msg}). On the server computer open TPM Processing > "
                                  "Processing queue and press Copy token, then paste it into Processing queue > "
                                  "Processing servers (double-click the server) on this computer.")
            raise NodeOdmError(msg)
        r.raise_for_status()                      # (5xx: the server is restarting or overloaded; retried)
        if d is None:
            raise NodeOdmError(f"Unexpected answer from the server: {r.text[:200]!r}")
        return d

    def _retry(self, fn, cancelled=lambda: False):
        """fn() with a few quick retries on network errors."""
        for k in range(self.retries + 1):
            try:
                return fn()
            except Exception as exc:  # noqa: BLE001
                if k >= self.retries or not is_network_error(exc) or cancelled():
                    raise
                time.sleep(self.retry_wait * (2 ** k))

    def info(self) -> dict:
        return self._json(self.s.get(self._p("/info"), timeout=15))

    def init_task(self, name: str, opt: OdmOptions, outputs=RESULT_OUTPUTS, skip_post_processing=True) -> str:
        try:
            return self._init_task(name, opt, outputs, skip_post_processing)
        except NodeOdmError as exc:
            # an older OpenDroneMap on the server that doesn't know a speed option: run without them
            if not opt.fast or "option" not in str(exc).lower():
                raise
            from dataclasses import replace
            return self._init_task(name, replace(opt, fast=False), outputs, skip_post_processing)

    def _init_task(self, name: str, opt: OdmOptions, outputs, skip_post_processing) -> str:
        data = {"name": name, "options": json.dumps(nodeodm_options(opt))}
        if skip_post_processing:
            data["skipPostProcessing"] = "true"         # no web tiles: TPM Processing doesn't need them
        if outputs:
            data["outputs"] = json.dumps(list(outputs))
        # NodeODM reads /task/new/init only as multipart form data (as its own pyodm client sends it):
        # a plain url-encoded form is silently ignored, and the task then runs on ODM's defaults
        # (no DSM, medium quality, 5 cm) and "finishes" without a surface.
        form = {k: (None, v) for k, v in data.items()}
        d = self._retry(lambda: self._json(self.s.post(self._p("/task/new/init"), files=form, timeout=60)))
        return d["uuid"]

    UPLOAD_STREAMS = 4          # photo batches on their way at once (a single stream rarely fills the line)

    def upload(self, uuid: str, images: list[str], start: int = 0, batch: int = 10, gcp_file: str = "",
               on_upload=None, cancelled=lambda: False, streams: int | None = None) -> int:
        """Send images[start:] to an initialised task, ``batch`` per request, several requests at once.
        on_upload(done, total, bytes_done, bytes_total) as batches arrive; ``done`` only counts photos up
        to the first one still on its way, so a stopped upload carries on from there without a gap."""
        import requests
        from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
        names = unique_names(images)
        sizes = [os.path.getsize(p) for p in images]
        total_b = sum(sizes)
        chunks = [list(range(i, min(i + batch, len(images)))) for i in range(start, len(images), batch)]
        if not chunks:
            return len(images)
        local = threading.local()
        first_chunk = chunks[0][0] == 0
        stop = threading.Event()

        def session():
            if not hasattr(local, "s"):
                local.s = requests.Session()
            return local.s

        def send(chunk):
            def once():
                files = [("images", (names[k], open(images[k], "rb"), "image/jpeg")) for k in chunk]
                if gcp_file and first_chunk and chunk[0] == 0:
                    files.append(("images", ("gcp_list.txt", open(gcp_file, "rb"), "text/plain")))
                try:
                    return self._json(session().post(self._p(f"/task/new/upload/{uuid}"), files=files,
                                                     timeout=(15, 900)))
                finally:
                    for _n, (_fn, fh, _t) in files:
                        fh.close()
            if stop.is_set():
                raise RuntimeError("Cancelled")
            return self._retry(once, lambda: stop.is_set() or cancelled())

        n = max(1, int(streams or self.UPLOAD_STREAMS))
        arrived: set[int] = set()
        next_i = 0                         # chunks[next_i] is the first not yet known to have arrived
        done_b = sum(sizes[:start])
        pool = ThreadPoolExecutor(max_workers=n)
        try:
            pending = {pool.submit(send, c): ci for ci, c in enumerate(chunks)}
            while pending:
                if cancelled():
                    stop.set()
                    raise RuntimeError("Cancelled")
                finished, _ = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                for f in finished:
                    ci = pending.pop(f)
                    f.result()             # an error stops the upload (the rest is cancelled below)
                    arrived.add(ci)
                    done_b += sum(sizes[k] for k in chunks[ci])
                moved = False
                while next_i < len(chunks) and next_i in arrived:
                    next_i += 1
                    moved = True
                if on_upload and (moved or finished):
                    upto = chunks[next_i - 1][-1] + 1 if next_i else start
                    on_upload(upto, len(images), done_b, total_b)
        except BaseException:
            stop.set()
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        return len(images)

    def commit(self, uuid: str):
        try:
            self._retry(lambda: self._json(self.s.post(self._p(f"/task/new/commit/{uuid}"), timeout=120)))
        except NodeOdmError:
            # An earlier try may have reached the server with only its answer lost: then the task
            # exists and a second commit fails. If the server has the task, the commit went through.
            try:
                self.task_info(uuid)
                return
            except Exception:  # noqa: BLE001
                pass
            raise

    def create(self, name: str, images: list[str], opt: OdmOptions, log=None, cancelled=lambda: False,
               on_upload=None) -> str:
        """init + upload + commit in one go (the task's uuid)."""
        uuid = self.init_task(name, opt)

        def prog(done, total, *_b):
            if log:
                log(f"Uploaded {done}/{total} images")
            if on_upload:
                on_upload(done, total)

        self.upload(uuid, images, 0, gcp_file=opt.gcp_file, on_upload=prog, cancelled=cancelled)
        self.commit(uuid)
        self.check_settings(uuid)
        return uuid

    def check_settings(self, uuid: str):
        """Right after the commit: did the server take our settings? A surface (DSM) needs dsm on.
        If it didn't, stop the task now instead of finding out an hour later."""
        try:
            got = self.task_info(uuid).get("options")
        except NodeOdmError:
            return
        if got is None:                 # this server doesn't report options: nothing to check
            return
        on = {str(o.get("name")): o.get("value") for o in got if isinstance(o, dict)}
        if str(on.get("dsm", "")).lower() == "true":
            return
        for f in (self.cancel, self.remove):
            try:
                f(uuid)
            except Exception:  # noqa: BLE001
                pass
        raise NodeOdmError("The processing server ignored TPM Processing's settings (the surface was switched "
                           "off), so the task was stopped before it ran. Update TPM Processing on this computer "
                           "and on the desktop, then send the survey again.")

    def task_info(self, uuid: str) -> dict:
        d = self._retry(lambda: self._json(self.s.get(self._p(f"/task/{uuid}/info"), timeout=30)))
        if not isinstance(d, dict) or "status" not in d:
            raise NodeOdmError(f"Unexpected task information: {str(d)[:200]}")
        return d

    def task_list(self) -> list[str]:
        """uuids of every task on the server."""
        d = self._retry(lambda: self._json(self.s.get(self._p("/task/list"), timeout=30)))
        return [str(t.get("uuid")) for t in d if isinstance(t, dict) and t.get("uuid")] if isinstance(d, list) else []

    def output(self, uuid: str, line: int = 0) -> list[str]:
        d = self._retry(lambda: self._json(self.s.get(self._p(f"/task/{uuid}/output?line={line}"), timeout=30)))
        return [str(x) for x in d] if isinstance(d, list) else []

    def cancel(self, uuid: str):
        self.s.post(self._p("/task/cancel"), data={"uuid": uuid}, timeout=30)

    def remove(self, uuid: str):
        """Delete the task and its files from the node (frees its disk)."""
        try:
            self.s.post(self._p("/task/remove"), data={"uuid": uuid}, timeout=30)
        except Exception:  # noqa: BLE001
            pass

    def download(self, uuid: str, dest_dir: str, progress=None, cancelled=lambda: False) -> str:
        """Fetch all.zip (into a .part file first) and unpack it into dest_dir.
        progress(percent, bytes_done, bytes_total)."""
        import zipfile
        os.makedirs(dest_dir, exist_ok=True)
        zpath = os.path.join(dest_dir, "all.zip")
        part = zpath + ".part"

        def fetch():
            with self.s.get(self._p(f"/task/{uuid}/download/all.zip"), stream=True, timeout=(15, 600)) as r:
                r.raise_for_status()
                if "json" in r.headers.get("content-type", ""):
                    self._json(r)                    # {"error": "Asset not ready"} and the like
                    raise NodeOdmError("The server sent no results file.")
                total = int(r.headers.get("content-length", 0) or 0)
                done = 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        if cancelled():
                            raise RuntimeError("Cancelled")
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(int(100 * done / total) if total else 0, done, total)
                if total and done != total:
                    import requests
                    raise requests.exceptions.ChunkedEncodingError(
                        f"Download stopped at {done:,} of {total:,} bytes")

        self._retry(fetch, cancelled)
        if not zipfile.is_zipfile(part):
            raise NodeOdmError("The downloaded results are not a valid zip file.")
        os.replace(part, zpath)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(dest_dir)
        os.remove(zpath)
        return dest_dir

    def run(self, name, images, opt, dest_dir, log, progress, cancelled) -> dict:
        uuid = self.create(name, images, opt, log, cancelled)
        log(f"NodeODM task {uuid} created")
        line = 0
        while True:
            if cancelled():
                self.cancel(uuid)
                raise RuntimeError("Cancelled")
            ti = self.task_info(uuid)
            for ln in self.output(uuid, line):
                log(ln)
                line += 1
            code = ti.get("status", {}).get("code")
            progress(int(ti.get("progress", 0)), self.STATUS.get(code, ""))
            if code == 40:
                break
            if code in (30, 50):
                raise RuntimeError(ti.get("status", {}).get("errorMessage") or "Processing failed")
            time.sleep(5)
        log("Downloading results...")
        self.download(uuid, dest_dir, lambda p, *_: progress(99, f"Downloading {p}%"))
        return collect_outputs(dest_dir)


def container_names(work_dir: str) -> list[str]:
    """The processing container's name for this folder, then the one the program used under its
    earlier name (Cairn), so a run started before the rename is still found."""
    import hashlib
    key = hashlib.sha1(os.path.normcase(os.path.abspath(work_dir)).encode("utf-8")).hexdigest()[:12]
    return ["tpm-" + key, "cairn-" + key]


def container_name(work_dir: str) -> str:
    return container_names(work_dir)[0]


def running_container(work_dir: str) -> str:
    """The name of this folder's processing container if one is running, else ""."""
    return next((n for n in container_names(work_dir) if docker_container_running(n)), "")


def _docker(args: list[str], timeout: float = 20):
    """Run a docker CLI command without flashing a console window on Windows."""
    import subprocess
    exe = shutil.which("docker")
    if not exe:
        raise FileNotFoundError("docker")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run([exe] + args, capture_output=True, text=True, timeout=timeout, creationflags=flags)


def docker_container_running(name: str) -> bool:
    """True if the named ODM container is still running (e.g. TPM Processing was closed mid-run)."""
    try:
        r = _docker(["ps", "-q", "--filter", f"name=^/{name}$"], timeout=10)
        return r.returncode == 0 and bool(r.stdout.strip())
    except Exception:
        return False


def docker_running_odm() -> list[str]:
    """Names of all running OpenDroneMap containers (from any project or tool)."""
    names = []
    for img in (DOCKER_IMAGE, DOCKER_IMAGE + ":gpu"):
        try:
            r = _docker(["ps", "--filter", f"ancestor={img}", "--format", "{{.Names}}"], timeout=10)
            names += [n.strip() for n in r.stdout.splitlines() if n.strip()]
        except Exception:
            pass
    return sorted(set(names))


def docker_stop(name: str) -> bool:
    """Stop and remove the named container. Returns True if one was stopped."""
    try:
        r = _docker(["rm", "-f", name], timeout=90)
        return r.returncode == 0 and bool(r.stdout.strip())
    except Exception:
        return False


def log_finished_ok(text: str) -> bool:
    return "ODM app finished" in text


def docker_available() -> tuple[bool, str]:
    import subprocess
    exe = shutil.which("docker")
    if not exe:
        return False, "Docker is not installed (or not on PATH)."
    try:
        r = _docker(["info", "--format", "{{.ServerVersion}}"], timeout=15)
        if r.returncode != 0:
            return False, "Docker is installed but not running. Start Docker Desktop."
        return True, f"Docker {r.stdout.strip()}"
    except Exception as exc:
        return False, str(exc)


def locked_outputs(wd: str) -> list[str]:
    """Earlier results in ``wd`` that another program has open. On Windows ODM cannot replace an open
    file and stops near the end of a run ("Permission denied ... dsm.tif"), so check before starting."""
    out = []
    for sub in ("odm_dem", "odm_orthophoto", "odm_georeferencing", "odm_texturing", "odm_meshing"):
        d = os.path.join(wd, sub)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            p = os.path.join(d, f)
            if not os.path.isfile(p):
                continue
            tmp = p + ".tpm_check"
            try:
                os.replace(p, tmp)
            except OSError:
                out.append(p)
                continue
            try:
                os.replace(tmp, p)
            except OSError:
                out.append(p)
    return out
