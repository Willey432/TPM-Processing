"""One library for every device: surveys made on a computer's own projects folder go up to the shared
library on the server, so every computer has them.

The shared library is a folder on the processing server (\\\\SERVER\\TPM Projects). A computer saves new
surveys straight into it. A survey that was made in a computer's own folder (before the shared library was
set up, or away from the office when the server couldn't be reached) is copied up the next time the server
can be reached. The computer's own copy is then marked (``.tpm-synced``, which names where it went) and
left in place as a backup; the library no longer lists it, and opening it opens the shared copy.

Qt-free."""
from __future__ import annotations

import json
import os
import shutil
import socket
from dataclasses import dataclass

from .library import find_places, find_projects, is_project_file

SYNCED = ".tpm-synced"


@dataclass
class Pending:
    rel: str            # Customer/Site/Section/date
    src: str            # the survey's folder on this computer
    project: str        # its project file
    size: int


def _rel(path: str, root: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")


def is_synced(folder: str) -> bool:
    return os.path.exists(os.path.join(folder, SYNCED))


def synced_target(project_path: str) -> str:
    """Where an already-copied survey went ('' if it was not copied up, or the copy is gone)."""
    f = os.path.join(os.path.dirname(project_path), SYNCED)
    try:
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return ""
    t = d.get("project", "")
    return t if t and os.path.exists(t) else ""


def folder_size(folder: str) -> int:
    n = 0
    for cur, _dirs, files in os.walk(folder):
        for f in files:
            try:
                n += os.path.getsize(os.path.join(cur, f))
            except OSError:
                pass
    return n


def pending(local_root: str, shared_root: str, skip=()) -> list[Pending]:
    """Surveys in ``local_root`` that the shared library doesn't have yet."""
    if not local_root or not shared_root or not os.path.isdir(local_root):
        return []
    if os.path.normcase(os.path.abspath(local_root)) == os.path.normcase(os.path.abspath(shared_root)):
        return []
    skip = {os.path.normcase(os.path.abspath(s)) for s in skip if s}
    out = []
    for proj in find_projects(local_root):
        folder = os.path.dirname(proj)
        if is_synced(folder) or os.path.normcase(os.path.abspath(proj)) in skip:
            continue
        if os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.abspath(local_root)):
            continue                    # a project file lying loose in the folder itself: not a survey folder
        out.append(Pending(_rel(folder, local_root), folder, proj, folder_size(folder)))
    return out


def target_folder(shared_root: str, rel: str, host: str | None = None) -> str:
    """Where a survey goes in the shared library: the same Customer/Site/Section/date, or, if the
    library already has a different survey there, the same with ' (from <computer>)'."""
    dst = os.path.join(shared_root, *rel.split("/"))
    if not (os.path.isdir(dst) and any(is_project_file(f) for f in os.listdir(dst))):
        return dst
    base = f"{dst} (from {host or socket.gethostname()})"
    out, n = base, 2
    while os.path.exists(out):
        out = f"{base} {n}"
        n += 1
    return out


def _rebase(path: str, src_root: str, dst_root: str) -> str:
    if not path or not os.path.isabs(path):
        return path
    a, r = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(src_root)).rstrip("\\/")
    if a.startswith(r + os.sep):
        return os.path.join(dst_root, os.path.relpath(os.path.abspath(path), os.path.abspath(src_root)))
    return path


def copy_up(item: Pending, local_root: str, shared_root: str, progress=None, cancelled=lambda: False) -> str:
    """Copy one survey into the shared library; returns its project file there. Photos kept outside the
    survey's folder are brought along, and links to other surveys in this folder point to the shared ones."""
    from .project import Project
    dst = target_folder(shared_root, item.rel)
    part = dst + ".part"
    shutil.rmtree(part, ignore_errors=True)
    total = max(1, item.size)
    done = [0]

    def copy(src, d):
        if cancelled():
            raise InterruptedError("cancelled")
        shutil.copy2(src, d)
        try:
            done[0] += os.path.getsize(src)
        except OSError:
            pass
        if progress:
            progress(min(99, int(100 * done[0] / total)))

    shutil.copytree(item.src, part, copy_function=copy, ignore=shutil.ignore_patterns(SYNCED, "*.lock", "~*"))
    proj = os.path.join(part, os.path.basename(item.project))
    p = Project.load(proj)
    try:
        changed = False
        outside = [m for m in p.images if m.path and os.path.isabs(m.path) and os.path.exists(m.path)
                   and not os.path.normcase(os.path.abspath(m.path)).startswith(
                       os.path.normcase(os.path.abspath(item.src)) + os.sep)]
        if outside:
            photos = os.path.join(part, "Photos")
            os.makedirs(photos, exist_ok=True)
            for m in outside:
                target = os.path.join(photos, os.path.basename(m.path))
                if not os.path.exists(target):
                    shutil.copy2(m.path, target)
                m.path = target
            p.images_dir = photos
            changed = True
        for attr in ("previous_survey", "checkpoints_path"):
            v = getattr(p, attr, "")
            nv = _rebase(v, local_root, shared_root)
            if nv != v:
                setattr(p, attr, nv)
                changed = True
        if changed:
            p.save(proj)             # (links are written relative to the survey's folder: right once renamed)
    finally:
        p.close()
    os.replace(part, dst)
    final = os.path.join(dst, os.path.basename(item.project))
    with open(os.path.join(item.src, SYNCED), "w", encoding="utf-8") as f:
        json.dump({"project": final, "by": socket.gethostname()}, f)
    if progress:
        progress(100)
    return final


def places(local_root: str, shared_root: str):
    """Customers and sites made in this computer's folder (even with no survey yet) go to the library too."""
    from .library import add_site, add_customer
    for pl in find_places(local_root):
        try:
            if pl[1]:
                add_site(shared_root, pl[0], pl[1])
            else:
                add_customer(shared_root, pl[0])
        except OSError:
            pass
