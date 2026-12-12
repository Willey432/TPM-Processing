"""Older surveys and used photos to a second drive (the server's archive), still in the library.

On the server, an archive folder (an external drive, e.g. E:\\TPM Archive) holds:
  <archive>\\Surveys\\...   surveys moved out of the main projects folder: the newest ``keep`` surveys of each
                           site (customer + site + section) stay; older ones move here, keeping the same
                           customer\\site\\section\\date folders. The folder is one of the server's library
                           folders, so every laptop and phone still finds and opens them as before.
  <archive>\\Photos\\...    a survey's photos once its point cloud is in: still there (the survey points at
                           them) to process it again, but off the main drive.

Nothing moves while a survey is open somewhere, processing, or changed in the last few days, and nothing
moves when the archive drive isn't connected. Moves are copy-then-delete, so a pulled drive can't lose a
survey: the original is removed only once the whole copy is there.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field

QUIET_S = 3 * 86400            # not changed for this long
SETTINGS_FILE = "archive.json"


@dataclass
class ArchiveSettings:
    folder: str = ""             # the archive drive's folder ("" = off)
    keep: int = 3                # surveys of each site kept on the main drive
    photos: bool = True          # move photos once the point cloud is in
    last_run: float = 0.0
    last_result: str = ""
    moved: list = field(default_factory=list)      # recent moves, newest first: [when, what]

    @property
    def surveys_dir(self) -> str:
        return os.path.join(self.folder, "Surveys") if self.folder else ""

    @property
    def photos_dir(self) -> str:
        return os.path.join(self.folder, "Photos") if self.folder else ""


def settings_path() -> str:
    from .library import app_data_dir
    return os.path.join(app_data_dir(), SETTINGS_FILE)


def load() -> ArchiveSettings:
    try:
        with open(settings_path(), encoding="utf-8") as f:
            d = json.load(f)
        return ArchiveSettings(**{k: v for k, v in d.items() if k in ArchiveSettings.__dataclass_fields__})
    except (OSError, ValueError, TypeError):
        return ArchiveSettings()


def save(s: ArchiveSettings):
    p = settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(asdict(s), f, indent=1)
    os.replace(p + ".tmp", p)


def connected(s: ArchiveSettings) -> bool:
    if not s.folder:
        return False
    full = os.path.abspath(s.folder)
    drive = os.path.splitdrive(full)[0]
    anchor = drive + os.sep if drive else os.path.dirname(full)     # E:\ (the drive is plugged in)
    return os.path.isdir(anchor) and _ensure(s)


def _ensure(s: ArchiveSettings) -> bool:
    try:
        os.makedirs(s.surveys_dir, exist_ok=True)
        os.makedirs(s.photos_dir, exist_ok=True)
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ what can move
def _newest_change(folder: str) -> float:
    t = 0.0
    for cur, _dirs, files in os.walk(folder):
        for fn in files:
            try:
                t = max(t, os.path.getmtime(os.path.join(cur, fn)))
            except OSError:
                pass
    return t


def _busy(project_path: str, now: float) -> str:
    from .collect import read_state
    from .editlock import holder
    if holder(project_path):
        return "open"
    st = read_state(project_path)
    if st.get("pending") or (st.get("task") and not st.get("has_dsm")):
        return "processing"
    if now - _newest_change(os.path.dirname(project_path)) < QUIET_S:
        return "changed lately"
    return ""


def old_surveys(root: str, keep: int) -> list[str]:
    """Project files in ``root`` that aren't among the ``keep`` newest of their site (oldest first)."""
    from .library import find_projects, read_survey, norm
    groups: dict = {}
    for proj in find_projects(root):
        if os.path.normcase(os.path.dirname(proj)) == os.path.normcase(os.path.abspath(root)):
            continue
        info = read_survey(proj)
        if info.error:
            continue
        k = (norm(info.customer), norm(info.site), norm(info.section or ""))
        groups.setdefault(k, []).append((info.date or "", proj))
    out = []
    for items in groups.values():
        items.sort(reverse=True)
        out += [p for _d, p in items[max(keep, 1):]]
    return sorted(out)


# ------------------------------------------------------------------ moving
def _copy_then_delete(src: str, dst: str):
    if os.path.exists(dst):
        raise FileExistsError(dst)
    tmp = dst + ".moving"
    if os.path.exists(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copytree(src, tmp)
    # every file there, same size: then the original goes
    for cur, _dirs, files in os.walk(src):
        for fn in files:
            a = os.path.join(cur, fn)
            b = os.path.join(tmp, os.path.relpath(a, src))
            if not os.path.isfile(b) or os.path.getsize(a) != os.path.getsize(b):
                shutil.rmtree(tmp, ignore_errors=True)
                raise IOError(f"The copy of {a} is incomplete.")
    os.replace(tmp, dst)
    shutil.rmtree(src)


def move_survey(project_path: str, root: str, s: ArchiveSettings) -> str:
    folder = os.path.dirname(os.path.abspath(project_path))
    rel = os.path.relpath(folder, os.path.abspath(root))
    dst = os.path.join(s.surveys_dir, rel)
    _copy_then_delete(folder, dst)
    _prune_empty(os.path.dirname(folder), os.path.abspath(root))
    return os.path.join(dst, os.path.basename(project_path))


def _prune_empty(d: str, stop: str):
    """Remove the customer / site folders the move left empty (never the projects folder itself)."""
    while os.path.normcase(d) != os.path.normcase(stop) and os.path.isdir(d):
        try:
            if any(not n.startswith(".") for n in os.listdir(d)):
                return
            shutil.rmtree(d)
        except OSError:
            return
        d = os.path.dirname(d)


def photos_to_move(project_path: str) -> str:
    """The survey's own photo folder (<survey>\\Images) when its point cloud is in, else ""."""
    from .collect import read_state
    st = read_state(project_path)
    if not st.get("surface") or st.get("pending"):
        return ""
    imgs = os.path.join(os.path.dirname(project_path), "Images")
    return imgs if os.path.isdir(imgs) and any(os.scandir(imgs)) else ""


def move_photos(project_path: str, roots, s: ArchiveSettings) -> str:
    """Move <survey>\\Images to the archive's Photos and point the survey at them there."""
    from .project import Project
    imgs = photos_to_move(project_path)
    if not imgs:
        return ""
    folder = os.path.dirname(os.path.abspath(project_path))
    root = next((r for r in roots if os.path.normcase(folder).startswith(os.path.normcase(os.path.abspath(r)) + os.sep)),
                os.path.dirname(folder))
    dst = os.path.join(s.photos_dir, os.path.relpath(folder, os.path.abspath(root)), "Images")
    _copy_then_delete(imgs, dst)
    p = Project.load(project_path)
    try:
        p.images_dir = dst
        for m in p.images:
            m.path = os.path.join(dst, os.path.basename(str(m.path).replace("\\", "/")))
        from . import activity
        activity.log(p, activity.EDITED, f"photos moved to the archive drive ({dst})", who="server")
        p.save()
    finally:
        p.close()
    return dst


def run_once(root: str, s: ArchiveSettings | None = None, extra_roots=(), now: float | None = None,
             log=lambda m: None) -> str:
    """One round: photos of processed surveys, then surveys past the newest ``keep`` of their site."""
    s = s or load()
    now = time.time() if now is None else now
    if not s.folder:
        return "The archive is off (no archive folder chosen)."
    if not connected(s):
        return f"The archive drive ({s.folder}) isn't connected: nothing was moved."
    roots = [os.path.abspath(root)] + [os.path.abspath(r) for r in extra_roots or ()]
    moved_s = moved_p = 0
    skipped = []
    from .library import find_projects
    if s.photos:
        for proj in list(find_projects(root)):
            if not photos_to_move(proj) or _busy(proj, now) in ("open", "processing"):
                continue
            try:
                if move_photos(proj, roots, s):
                    moved_p += 1
                    s.moved.insert(0, [now, f"photos of {os.path.relpath(os.path.dirname(proj), root)}"])
            except Exception as exc:  # noqa: BLE001
                skipped.append(f"{os.path.basename(proj)}: {exc}")
    for proj in old_surveys(root, s.keep):
        why = _busy(proj, now)
        if why:
            continue
        try:
            move_survey(proj, root, s)
            moved_s += 1
            s.moved.insert(0, [now, f"survey {os.path.relpath(os.path.dirname(proj), root)}"])
        except Exception as exc:  # noqa: BLE001
            skipped.append(f"{os.path.basename(proj)}: {exc}")
    s.moved = s.moved[:50]
    s.last_run = now
    parts = []
    if moved_s:
        parts.append(f"{moved_s} older survey{'s' if moved_s != 1 else ''}")
    if moved_p:
        parts.append(f"the photos of {moved_p} survey{'s' if moved_p != 1 else ''}")
    s.last_result = ("Moved " + " and ".join(parts) + " to the archive drive." if parts
                     else "Nothing to move to the archive drive.")
    if skipped:
        s.last_result += f" {len(skipped)} couldn't move: " + "; ".join(skipped[:3])
    save(s)
    log(s.last_result)
    return s.last_result
