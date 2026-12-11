"""Saving a file safely on Windows: write a temporary file, then put it in place.

Windows refuses to replace a file another program has open for a moment (an antivirus scan, OneDrive
or Dropbox syncing Documents, Windows Search, a second copy of TPM Processing reading it): "[WinError 5]
Access is denied" or "[WinError 32] … being used by another process". That is retried for a few
seconds instead of failing the save (and with it a survey being processed)."""
from __future__ import annotations

import json
import os
import threading
import time

TRIES_S = 4.0


def tmp_name(path: str) -> str:
    """A temporary name of this process and thread only (two writers never share one)."""
    return f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"


def replace(src: str, dst: str, wait_s: float = TRIES_S):
    """os.replace, retried while Windows says the file is in use."""
    end = time.time() + wait_s
    delay = 0.05
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.time() >= end:
                raise
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or time.time() >= end:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 0.5)


def write_json(path: str, data, indent=None, wait_s: float = TRIES_S):
    """Write ``data`` as JSON to ``path`` through a temporary file, replaced safely."""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = tmp_name(path)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent)
        replace(tmp, path, wait_s)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
