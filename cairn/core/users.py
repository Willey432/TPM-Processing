"""Who uses the program: a name and a password each (a light check, not real security).

The list is kept in the shared projects folder (``.tpm-users.json``), so every computer and the web
version see the same people. Passwords are stored only as salted PBKDF2 hashes."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime

USERS_FILE = ".tpm-users.json"
ITERATIONS = 120_000
MIN_PASSWORD = 4


def users_path(root: str = "") -> str:
    """The users file: in the projects folder when there is one, else in this computer's app data."""
    if root and os.path.isdir(root):
        return os.path.join(root, USERS_FILE)
    from .library import app_data_dir
    return os.path.join(app_data_dir(), USERS_FILE)


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("users"), list) else {"users": []}
    except (OSError, ValueError):
        return {"users": []}


def _write(path: str, d: dict):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, path)


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS).hex()


def names(path: str) -> list[str]:
    return [u["name"] for u in _read(path)["users"] if u.get("name")]


def _find(d: dict, name: str):
    key = name.strip().casefold()
    return next((u for u in d["users"] if u.get("name", "").casefold() == key), None)


def add_user(path: str, name: str, password: str) -> str:
    """Add someone. Raises ValueError for an empty or taken name or a too-short password."""
    name = " ".join(name.split())
    if not name:
        raise ValueError("Enter a name.")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters.")
    d = _read(path)
    if _find(d, name):
        raise ValueError(f"{name} is already on the list.")
    salt = secrets.token_hex(16)
    d["users"].append({"name": name, "salt": salt, "hash": _hash(password, salt),
                       "added": datetime.now().isoformat(timespec="seconds")})
    _write(path, d)
    return name


def check(path: str, name: str, password: str) -> str | None:
    """The person's name as saved, if the password is right; else None."""
    u = _find(_read(path), name or "")
    if not u or not u.get("salt"):
        return None
    if hmac.compare_digest(_hash(password or "", u["salt"]), u.get("hash", "")):
        return u["name"]
    return None


def set_password(path: str, name: str, old: str, new: str):
    if len(new) < MIN_PASSWORD:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters.")
    d = _read(path)
    u = _find(d, name)
    if not u or not hmac.compare_digest(_hash(old, u["salt"]), u.get("hash", "")):
        raise ValueError("The current password is not right.")
    u["salt"] = secrets.token_hex(16)
    u["hash"] = _hash(new, u["salt"])
    _write(path, d)
