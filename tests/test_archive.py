"""Older surveys and used photos to the archive drive, still in the library (core/archive)."""
import json
import os
import shutil
import time

import pytest

from cairn.core import archive as AR


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    from cairn.demo import make_demo
    d = tmp_path_factory.mktemp("demo")
    return make_demo(str(d / "x"))


def _survey(root, demo, day, photos=False):
    """A survey of the demo site on ``day`` (its own folder, results in place)."""
    folder = os.path.join(root, "Acme", "North Pit", "Stockpiles", day)
    shutil.copytree(os.path.dirname(demo), folder)
    proj = os.path.join(folder, os.path.basename(demo))
    with open(proj, encoding="utf-8") as f:
        d = json.load(f)
    d["report"]["survey_date"] = day
    for k in ("dsm_path", "dtm_path", "ortho_path", "cloud_path"):
        if d.get(k) and os.path.isabs(d[k]):
            d[k] = os.path.join(folder, os.path.relpath(d[k], os.path.dirname(demo)))
    if photos:
        os.makedirs(os.path.join(folder, "Images"))
        for i in range(3):
            with open(os.path.join(folder, "Images", f"DJI_{i:04d}.JPG"), "wb") as f:
                f.write(b"jpg" * 100)
        d["images"] = [{"path": os.path.join(folder, "Images", f"DJI_{i:04d}.JPG"), "name": f"DJI_{i:04d}.JPG"}
                       for i in range(3)]
    with open(proj, "w", encoding="utf-8") as f:
        json.dump(d, f)
    old = time.time() - 30 * 86400
    for cur, _d, files in os.walk(folder):
        for fn in files:
            os.utime(os.path.join(cur, fn), (old, old))
    return proj


def test_older_surveys_and_used_photos_move_and_stay_in_the_library(tmp_path, demo, monkeypatch):
    monkeypatch.setattr(AR, "settings_path", lambda: str(tmp_path / "archive.json"))
    root = str(tmp_path / "Projects")
    days = ["2026-07-10", "2026-08-12", "2026-09-09", "2026-10-14", "2026-11-11"]
    projs = [_survey(root, demo, d, photos=(d == "2026-11-11")) for d in days]
    (tmp_path / "ext").mkdir()                         # the external drive, plugged in
    s = AR.ArchiveSettings(folder=str(tmp_path / "ext" / "TPM Archive"), keep=3)
    assert [os.path.basename(os.path.dirname(p)) for p in AR.old_surveys(root, 3)] == days[:2]

    msg = AR.run_once(root, s)
    assert "2 older surveys" in msg and "photos of 1 survey" in msg, msg
    # the two oldest are on the archive drive (same customer/site/section/date folders), the rest stay
    for d in days[:2]:
        assert not os.path.exists(os.path.join(root, "Acme", "North Pit", "Stockpiles", d))
        assert os.path.isfile(os.path.join(s.surveys_dir, "Acme", "North Pit", "Stockpiles", d, os.path.basename(demo)))
    for p in projs[2:]:
        assert os.path.isfile(p)
    # the newest survey's photos are on the archive drive and the survey points at them
    newest = projs[-1]
    assert not os.path.exists(os.path.join(os.path.dirname(newest), "Images"))
    d = json.load(open(newest, encoding="utf-8"))
    assert d["images_dir"].startswith(s.photos_dir)
    assert all(os.path.isfile(m["path"]) for m in d["images"])

    # still in the library: the web portal (and the laptops' library listing) finds all five
    from cairn.core import hub as H
    from cairn.web.server import make_server
    lst = H.listing(root, [s.surveys_dir])
    assert len(lst["surveys"]) == 5
    srv = make_server(root, port=0, host="127.0.0.1", extra_roots=[s.surveys_dir])
    try:
        app = srv.app
        sid = "Acme/North Pit/Stockpiles/2026-07-10/" + os.path.basename(demo)
        p = app.path_of(sid)
        assert p.startswith(s.surveys_dir) and app.sid(p) == sid
    finally:
        srv.server_close()


def test_nothing_moves_without_the_drive_or_while_in_use(tmp_path, demo, monkeypatch):
    monkeypatch.setattr(AR, "settings_path", lambda: str(tmp_path / "archive.json"))
    root = str(tmp_path / "Projects")
    for d in ["2026-07-10", "2026-08-12", "2026-09-09", "2026-10-14"]:
        _survey(root, demo, d)
    gone = AR.ArchiveSettings(folder=str(tmp_path / "nodrive" / "x" / "TPM Archive"), keep=3)
    assert "isn't connected" in AR.run_once(root, gone)
    # changed in the last few days: it waits
    (tmp_path / "ext").mkdir()
    s = AR.ArchiveSettings(folder=str(tmp_path / "ext" / "A"), keep=3)
    oldest = os.path.join(root, "Acme", "North Pit", "Stockpiles", "2026-07-10")
    os.utime(os.path.join(oldest, os.path.basename(demo)))
    assert AR.run_once(root, s) == "Nothing to move to the archive drive."
    assert os.path.isdir(oldest)
