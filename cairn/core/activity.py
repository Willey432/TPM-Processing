"""Who did what on each survey, and when: a short history kept inside the survey file.

The person signed in on this computer (or in the web version) is recorded with each step:
processing, piles, "Stockpiles done", each report made, and when it was sent to the customer."""
from __future__ import annotations

from datetime import datetime

KEEP = 400

PROCESSING, PROCESSED, PILES, PILES_DONE, REPORT, SENT, EDITED, WORK = (
    "processing", "processed", "piles", "piles_done", "report", "sent", "edited", "work")
LABEL = {
    PROCESSING: "Processing started", PROCESSED: "Point cloud made", PILES: "Piles changed",
    PILES_DONE: "Stockpiles done", REPORT: "Report made", SENT: "Sent to customer", EDITED: "Edited",
    WORK: "Work chosen",
}

_current = ""


def set_user(name: str):
    global _current
    _current = name or ""


def current_user() -> str:
    return _current


def entry(what: str, detail: str = "", who: str | None = None) -> dict:
    return {"who": (who if who is not None else _current) or "Unknown", "what": what, "detail": detail,
            "when": datetime.now().isoformat(timespec="seconds")}


def log(project, what: str, detail: str = "", who: str | None = None) -> dict:
    """Add a step to the survey's history (merging a repeat of the same step by the same person
    within ten minutes, so editing piles does not fill the list). Returns the entry."""
    e = entry(what, detail, who)
    h = project.history
    if h:
        last = h[-1]
        try:
            close = (datetime.fromisoformat(e["when"]) - datetime.fromisoformat(last["when"])).total_seconds() < 600
        except (KeyError, ValueError):
            close = False
        if close and last.get("what") == what and last.get("who") == e["who"] and what in (PILES, EDITED):
            last.update(e)
            return last
    h.append(e)
    del h[:-KEEP]
    return e


def last(history, *whats) -> dict | None:
    """The newest entry (of these kinds, if given)."""
    for e in reversed(history or []):
        if not whats or e.get("what") in whats:
            return e
    return None


def when_text(iso: str, now: datetime | None = None) -> str:
    """'today 2:40 pm', 'yesterday 9:05 am', 'Dec 3, 4:10 pm', 'Dec 3 2025'."""
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    now = now or datetime.now()
    clock = t.strftime("%I:%M %p").lstrip("0").lower()
    days = (now.date() - t.date()).days
    if days == 0:
        return f"today {clock}"
    if days == 1:
        return f"yesterday {clock}"
    if t.year == now.year:
        return f"{t:%b} {t.day}, {clock}"
    return f"{t:%b} {t.day} {t.year}"


def describe(e: dict) -> str:
    s = LABEL.get(e.get("what"), e.get("what", ""))
    if e.get("detail"):
        s += f" ({e['detail']})"
    return s
