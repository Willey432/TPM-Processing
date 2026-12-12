"""How busy each processing device is, and how long a job will take.

Estimates come from a simple model, seconds = overhead + per-image time x
images x quality factor, where the per-image time is learnt for each device
from the runs it has finished (this computer's own runs, the batch queue's,
and finished tasks the server itself lists, including other computers').
Until a device has finished something the default below is used."""
from __future__ import annotations

import heapq
import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

OVERHEAD_S = 120.0                 # start-up, loading, writing results
DEFAULT_S_PER_IMAGE = 14.0         # at the Volumetric preset (97 photos in about 25 minutes)
PRESET_FACTOR = {"draft": 0.3, "standard": 0.6, "volumetric": 1.0, "max": 2.5}
PC_QUALITY_PRESET = {"lowest": "draft", "low": "draft", "medium": "standard", "high": "volumetric",
                     "ultra": "max"}
LOCAL = "local"
HISTORY_KEEP = 200


def device_key(url: str) -> str:
    """'http://100.64.0.2:3000/' -> '100.64.0.2:3000' (this computer: 'local')."""
    if not url or url == LOCAL:
        return LOCAL
    u = url.strip().lower()
    u = u.split("://", 1)[-1]
    return u.rstrip("/")


def factor(preset: str) -> float:
    return PRESET_FACTOR.get(preset or "volumetric", 1.0)


def estimate_s(images: int, preset: str = "volumetric", s_per_image: float = DEFAULT_S_PER_IMAGE) -> float:
    """Processing time of one job (seconds)."""
    if images <= 0:
        return 0.0
    return OVERHEAD_S + s_per_image * images * factor(preset)


def remaining_s(total_est: float, elapsed: float, progress: float) -> float:
    """Time left on a running job: from its own progress once that means something,
    else from the estimate."""
    by_est = max(total_est - elapsed, 0.0)
    if progress >= 15 and elapsed > 60:
        by_prog = elapsed * (100.0 - progress) / max(progress, 1e-6)
        w = min(1.0, (progress - 15) / 40)      # trust the progress more as it goes
        return (1 - w) * by_est + w * by_prog
    return by_est if by_est > 0 else 60.0 * (1 - progress / 100.0)


def duration_text(sec: float | None) -> str:
    if sec is None:
        return "–"
    sec = max(0.0, float(sec))
    if sec < 90:
        return "about 1 min"
    m = int(round(sec / 60))
    if m < 60:
        return f"about {m} min"
    h, m = divmod(m, 60)
    m = int(round(m / 5) * 5)
    if m == 60:
        h, m = h + 1, 0
    return f"about {h} h {m:02d} min" if m else f"about {h} h"


def short_duration(sec: float | None) -> str:
    return duration_text(sec).replace("about ", "~")


def wait_before_start(running_left: list[float], queued: list[float], slots: int = 1) -> float:
    """When would a new job start, with jobs running (time left each) and waiting
    (time each) ahead of it, `slots` at a time?"""
    slots = max(1, int(slots or 1))
    free = sorted(list(running_left) + [0.0] * max(0, slots - len(running_left)))[:slots] if running_left \
        else [0.0] * slots
    # running jobs beyond the slots (shouldn't happen) are treated as waiting
    extra = sorted(running_left)[slots:] if len(running_left) > slots else []
    heapq.heapify(free)
    for t in extra + list(queued):
        s = heapq.heappop(free)
        heapq.heappush(free, s + t)
    return float(min(free))


# ------------------------------------------------------------------ history
class History:
    """Finished runs per device: [{device, preset, images, seconds, key, when}]."""

    def __init__(self, path: str | None = None):
        if path is None:
            from .library import app_data_dir
            path = os.path.join(app_data_dir(), "processing_times.json")
        self.path = path
        self._lock = threading.Lock()
        self.runs: list[dict] = []
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.runs = [r for r in d.get("runs", []) if isinstance(r, dict)]
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            from .fileio import write_json
            write_json(self.path, {"runs": self.runs[-HISTORY_KEEP:]})
        except OSError:
            pass

    def add(self, device: str, preset: str, images: int, seconds: float, key: str = "") -> bool:
        """Record a finished run (once per key). Returns True if it was new."""
        if images <= 0 or seconds <= 0:
            return False
        dev = device_key(device)
        with self._lock:
            if key and any(r.get("key") == key for r in self.runs):
                return False
            self.runs.append({"device": dev, "preset": preset or "volumetric", "images": int(images),
                              "seconds": float(seconds), "key": key,
                              "when": datetime.now().isoformat(timespec="seconds")})
            self.runs = self.runs[-HISTORY_KEEP:]
        self.save()
        return True

    def s_per_image(self, device: str) -> tuple[float, int]:
        """(seconds per image at the Volumetric preset, number of runs it is learnt from)."""
        dev = device_key(device)

        def rate(r):
            return max(r["seconds"] - OVERHEAD_S, r["seconds"] * 0.3) / (r["images"] * factor(r["preset"]))
        mine = [rate(r) for r in self.runs if r.get("device") == dev and r.get("images", 0) >= 5][-10:]
        if mine:
            mine.sort()
            return float(mine[len(mine) // 2]), len(mine)
        return DEFAULT_S_PER_IMAGE, 0


# ------------------------------------------------------------------ device loads
@dataclass
class TaskLoad:
    name: str
    images: int
    status: str               # "running", "waiting", "uploading", "queued here"
    progress: float = 0.0
    left_s: float = 0.0       # time left (running) or time it will take (waiting)
    mine: bool = False        # from this computer's batch queue


@dataclass
class DeviceLoad:
    key: str
    name: str
    kind: str                 # "local" or "server"
    url: str = ""
    online: bool = True
    error: str = ""
    slots: int = 1
    s_per_image: float = DEFAULT_S_PER_IMAGE
    learnt_from: int = 0
    tasks: list = field(default_factory=list)
    detail: str = ""          # e.g. the engine, GPU, cores

    @property
    def running(self) -> list:
        return [t for t in self.tasks if t.status == "running"]

    @property
    def waiting(self) -> list:
        return [t for t in self.tasks if t.status != "running"]

    def wait_s(self) -> float:
        return wait_before_start([t.left_s for t in self.running], [t.left_s for t in self.waiting], self.slots)

    def work_s(self) -> float:
        return sum(t.left_s for t in self.tasks)

    def job_s(self, images: int, preset: str) -> float:
        return estimate_s(images, preset, self.s_per_image)

    def summary(self) -> str:
        if not self.online:
            return "Can't be reached" + (f" ({self.error})" if self.error else "")
        if not self.tasks:
            return "Free now"
        parts = []
        if self.running:
            parts.append(f"{len(self.running)} running")
        if self.waiting:
            parts.append(f"{len(self.waiting)} waiting")
        return f"Busy: {', '.join(parts)} · {duration_text(self.work_s())} of work"


def local_load(history: History, running: dict | None = None, engine_label: str = "") -> DeviceLoad:
    """This computer. running: {name, images, preset, elapsed, progress} of the run in progress, if any."""
    rate, n = history.s_per_image(LOCAL)
    d = DeviceLoad(LOCAL, "This computer", "local", s_per_image=rate, learnt_from=n, detail=engine_label)
    if running:
        tot = estimate_s(running.get("images", 0), running.get("preset", "volumetric"), rate)
        d.tasks.append(TaskLoad(running.get("name", "Processing"), running.get("images", 0), "running",
                                running.get("progress", 0.0),
                                remaining_s(tot, running.get("elapsed", 0.0), running.get("progress", 0.0)), True))
    return d


def _opt(task: dict, name: str) -> str:
    for o in task.get("options") or []:
        if isinstance(o, dict) and o.get("name") == name:
            return str(o.get("value"))
    return ""


def server_load(name: str, url: str, token: str = "", history: History | None = None, queued_here=(),
                client_factory=None, max_tasks: int = 40) -> DeviceLoad:
    """Ask a NodeODM server what it is doing (every task on it, from any computer).

    queued_here: [(name, images, preset)] of this computer's batch jobs for this server
    that are not on it yet. Finished tasks the server lists teach `history` its speed."""
    from ..engine.odm import NodeOdmClient
    history = history or History()
    rate, n = history.s_per_image(url)
    d = DeviceLoad(device_key(url), name, "server", url=url, s_per_image=rate, learnt_from=n)
    client = (client_factory or NodeOdmClient)(url, token)
    try:
        if hasattr(client, "retries"):
            client.retries = 0
        info = client.info()
        d.slots = max(1, int(info.get("maxParallelTasks") or 1))
        bits = []
        if info.get("cpuCores"):
            bits.append(f"{info['cpuCores']} cores")
        if info.get("totalMemory"):
            bits.append(f"{info['totalMemory'] / 2 ** 30:.0f} GB")
        if info.get("engine"):
            bits.append(f"{info['engine']} {info.get('engineVersion', '')}".strip())
        d.detail = " · ".join(bits)
        uuids = [t.get("uuid") for t in client._json(client.s.get(client._p("/task/list"), timeout=15))
                 if isinstance(t, dict) and t.get("uuid")]
    except Exception as exc:  # noqa: BLE001
        d.online = False
        d.error = str(exc).splitlines()[0][:80] if str(exc) else type(exc).__name__
        rate_tasks = []
        for nm, imgs, preset in queued_here:
            rate_tasks.append(TaskLoad(nm, imgs, "queued here", 0.0, estimate_s(imgs, preset, rate), True))
        d.tasks = rate_tasks
        return d
    learnt = False
    for uid in uuids[:max_tasks]:
        try:
            t = client.task_info(uid)
        except Exception:  # noqa: BLE001
            continue
        code = (t.get("status") or {}).get("code")
        imgs = int(t.get("imagesCount") or 0)
        preset = PC_QUALITY_PRESET.get(_opt(t, "pc-quality"), "volumetric")
        elapsed = float(t.get("processingTime") or 0) / 1000.0
        nm = t.get("name") or uid[:8]
        if code == 40:                                   # completed: learn from it
            learnt |= history.add(url, preset, imgs, elapsed, key=f"node:{uid}")
            continue
        if code not in (10, 20):
            continue
        tot = estimate_s(imgs, preset, rate)
        if code == 20:
            d.tasks.append(TaskLoad(nm, imgs, "running", float(t.get("progress") or 0),
                                    remaining_s(tot, elapsed, float(t.get("progress") or 0))))
        else:
            d.tasks.append(TaskLoad(nm, imgs, "waiting", 0.0, tot))
    if learnt:
        d.s_per_image, d.learnt_from = history.s_per_image(url)
    for nm, imgs, preset in queued_here:
        d.tasks.append(TaskLoad(nm, imgs, "queued here", 0.0, estimate_s(imgs, preset, d.s_per_image), True))
    return d


_counts: dict[str, tuple[float, int]] = {}
COUNT_TTL_S = 600.0


def photo_count(images_dir: str) -> int:
    """Photos in a flight's folder (counted once every 10 minutes at most: the folder may be on a network)."""
    if not images_dir:
        return 0
    key = os.path.normcase(os.path.abspath(images_dir))
    now = time.time()
    hit = _counts.get(key)
    if hit and now - hit[0] < COUNT_TTL_S:
        return hit[1]
    try:
        from .exif import list_images
        n = len(list_images(images_dir)) if os.path.isdir(images_dir) else 0
    except OSError:
        n = 0
    _counts[key] = (now, n)
    return n


def job_images(job) -> int:
    """A batch job's photos: counted at its upload, else from its folder (a job still waiting)."""
    return int(getattr(job, "image_count", 0) or 0) or photo_count(getattr(job, "images_dir", ""))


def server_task_left(task, rate: float) -> float:
    """Time left on a task a server holds (core/serverhost.ServerJob), from any computer."""
    preset = getattr(task, "preset", "") or "volumetric"
    tot = estimate_s(task.images or 0, preset, rate) if task.images else OVERHEAD_S
    if task.status == "running":
        return remaining_s(tot, float(task.run_s or 0.0), float(task.progress or 0.0))
    return tot


def learn_from_server(history: History, url: str, tasks) -> bool:
    """Every survey a server has finished (from any computer) teaches the estimates its real speed.
    Returns True if anything was new."""
    new = False
    for t in tasks or ():
        if t.status == "finished" and t.images >= 5 and t.run_s > 0:
            new |= history.add(url, getattr(t, "preset", "") or "volumetric", t.images, t.run_s,
                               key=f"node:{t.uuid}")
    return new


def job_estimate(job, default_preset: str, history: History, now: datetime | None = None) -> tuple[str, float | None]:
    """(kind, seconds) for a batch job: ("takes", s) waiting, ("left", s) running,
    ("took", s) finished, or ("", None) when unknown."""
    preset = job.preset or default_preset
    rate, _n = history.s_per_image(job.node or job.node_pref or "")
    n_img = job_images(job)
    tot = estimate_s(n_img, preset, rate) if n_img else None
    now = now or datetime.now()

    def secs(a, b):
        try:
            return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()
        except (TypeError, ValueError):
            return None
    if job.status in ("review", "delivered") and job.started and job.finished:
        return "took", secs(job.started, job.finished)
    if job.status in ("queued", "held"):
        return ("takes", tot) if tot else ("", None)
    if job.status in ("uploading", "processing", "downloading", "reporting") and tot:
        elapsed = secs(job.started, now.isoformat(timespec="seconds")) or 0.0
        prog = max(0.0, min(100.0, (job.progress - 10.0) / 0.8)) if job.status == "processing" else (
            0.0 if job.status == "uploading" else 100.0)
        left = remaining_s(tot, max(elapsed, 0.0), prog)
        if job.status in ("downloading", "reporting"):
            left = 120.0
        return "left", left
    return "", None


# ------------------------------------------------------------------ queue forecast
@dataclass
class Forecast:
    job_id: str
    server: str            # url the job runs (or is expected to run) on; "" = no server yet
    start: datetime | None
    done: datetime | None
    ahead: int = 0         # jobs ahead of it on that server


def queue_forecast(jobs, nodes, default_preset: str, history: History, now: datetime | None = None,
                   server_tasks: dict | None = None) -> dict:
    """When each batch job should start and be finished, adding up everything ahead of it, in the order
    each server takes them.

    ``server_tasks`` ({url: [ServerJob]}) are the tasks a server holds now, from any computer. Each server
    runs ``slots`` at once and takes, in this order:
    1. what it is running (its tasks and this queue's jobs it is running), for their time left;
    2. what waits on it, oldest first (sent from other computers, or this queue's jobs already sent);
    3. this queue's jobs still being uploaded, then its waiting jobs in queue order (a job asked for one
       server waits for that one, others take the server that frees up first).
    Jobs fetching their results or writing reports no longer need the server: they are timed alone. Jobs
    on hold are left out. Tasks from other computers are in the result as "task:<uuid>".
    Returns {id: Forecast}."""
    from datetime import timedelta
    now = now or datetime.now()
    usable = [n for n in nodes if getattr(n, "enabled", True)]
    if not usable:
        return {}
    urls = [n.url for n in usable]
    free = {n.url: [0.0] * max(1, int(getattr(n, "slots", 1) or 1)) for n in usable}
    count = dict.fromkeys(urls, 0)
    out = {}
    by_uuid = {t.uuid: (url, t) for url, ts in (server_tasks or {}).items() for t in ts if url in free}
    own_uuids = {j.task_uuid for j in jobs if getattr(j, "task_uuid", "")}

    def place(key, url, dur):
        slots = free[url]
        i = slots.index(min(slots))
        start = slots[i]
        slots[i] = start + max(0.0, dur)
        out[key] = Forecast(key, url, now + timedelta(seconds=start), now + timedelta(seconds=slots[i]),
                            count[url])
        count[url] += 1

    running, waiting, uploading = [], [], []       # (order, key, url, seconds)
    for uuid, (url, t) in by_uuid.items():
        if uuid in own_uuids:
            continue
        rate, _n = history.s_per_image(url)
        item = (getattr(t, "created", 0) or 0, "task:" + uuid, url, server_task_left(t, rate))
        (running if t.status == "running" else waiting).append(item)
    for j in jobs:
        if j.status not in ("uploading", "processing", "downloading", "reporting") or j.node not in free:
            continue
        _k, left = job_estimate(j, default_preset, history, now)
        left = left or 0.0
        if j.status in ("downloading", "reporting"):
            out[j.id] = Forecast(j.id, j.node, now, now + timedelta(seconds=left), 0)
            continue
        task = by_uuid.get(j.task_uuid, (None, None))[1] if j.task_uuid else None
        if j.status == "uploading":
            uploading.append((j.started or "", j.id, j.node, left))
        elif task is not None and task.status == "waiting":
            waiting.append((getattr(task, "created", 0) or 0, j.id, j.node, left))
        else:
            running.append((getattr(task, "created", 0) or 0, j.id, j.node, left))
    for group in (running, waiting, uploading):
        for _o, key, url, dur in sorted(group, key=lambda x: x[0]):
            place(key, url, dur)

    for j in jobs:
        if j.status != "queued":
            continue
        want = [j.node_pref] if j.node_pref in free else urls
        best_url, best_t = None, None
        for u in want:
            rate, _n = history.s_per_image(u)
            t0 = min(free[u])
            n_img = job_images(j)
            dur = estimate_s(n_img, j.preset or default_preset, rate) if n_img else OVERHEAD_S
            if best_t is None or t0 + dur < best_t[0] + best_t[1]:
                best_url, best_t = u, (t0, dur)
        place(j.id, best_url, best_t[1])
    return out


def when_text(dt: datetime | None, now: datetime | None = None) -> str:
    """'14:30', 'tomorrow 09:10', 'Fri 11 Dec 16:00'."""
    if dt is None:
        return "–"
    now = now or datetime.now()
    days = (dt.date() - now.date()).days
    if days == 0:
        return f"{dt:%H:%M}"
    if days == 1:
        return f"tomorrow {dt:%H:%M}"
    return f"{dt:%a} {dt.day} {dt:%b %H:%M}"
