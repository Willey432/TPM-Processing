"""Who has a survey open. With the projects folder on the processing server (shared by every
computer), a small "<project>.editing" note says which computer is editing a survey, so a second
computer is warned before it opens the same survey and the two don't overwrite each other."""
from __future__ import annotations

import getpass
import json
import os
import socket
import time

STALE_S = 12 * 3600          # a note older than this is from a computer that didn't close properly
WEB_STALE_S = 20 * 60        # a phone or tablet's note lasts this long after its last change


def _note(path: str) -> str:
    return path + ".editing"


def me() -> dict:
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = ""
    return {"computer": socket.gethostname(), "user": user, "pid": os.getpid()}


def _mine(info: dict) -> bool:
    m = me()
    return info.get("computer") == m["computer"] and info.get("pid") == m["pid"]


def holder(path: str) -> dict | None:
    """Another program (on this or another computer) editing ``path`` now, or None."""
    if not path:
        return None
    try:
        with open(_note(path), encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    if _mine(info) or time.time() - float(info.get("time", 0)) > (WEB_STALE_S if info.get("web") else STALE_S):
        return None
    return info


def acquire(path: str) -> None:
    """Note that this program is editing ``path`` (refreshed on every save)."""
    if not path or not os.path.isdir(os.path.dirname(path) or "."):
        return
    info = dict(me(), time=time.time())
    try:
        with open(_note(path), "w", encoding="utf-8") as f:
            json.dump(info, f)
    except OSError:
        pass


def release(path: str) -> None:
    if not path:
        return
    try:
        with open(_note(path), encoding="utf-8") as f:
            info = json.load(f)
        if _mine(info):
            os.remove(_note(path))
    except (OSError, ValueError):
        pass


def describe(info: dict) -> str:
    if info.get("web"):
        who = f"{info.get('user') or 'someone'} on a phone or tablet"
    else:
        who = info.get("computer") or "another computer"
        if info.get("user"):
            who += f" ({info['user']})"
    mins = max(0, int((time.time() - float(info.get("time", 0))) / 60))
    when = "just now" if mins < 2 else (f"{mins} minutes ago" if mins < 120 else f"{mins // 60} hours ago")
    return f"{who}, since {when}"
