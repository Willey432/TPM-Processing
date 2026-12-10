"""One library for every device: surveys go up to the server's library, and a computer opening a survey
there gets its point cloud and surfaces once (then uses its own copy, even when the server is away)."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))


@pytest.fixture
def appdata(tmp_path, monkeypatch):
    from cairn.core import library as L
    from cairn.core import remotecache as RC
    d = tmp_path / "appdata"
    d.mkdir()
    monkeypatch.setattr(L, "app_data_dir", lambda: str(d))
    monkeypatch.setattr(RC, "REMOTE_PREFIXES", [])
    RC.SKIP.clear()
    return d


def test_server_files_are_copied_once_and_kept(tmp_path, appdata):
    from cairn.core import remotecache as RC
    from cairn.core.surface import Surface
    from months_scene import make
    server = tmp_path / "server"
    paths = make(str(server))
    RC.REMOTE_PREFIXES.append(str(server))
    from cairn.core.project import Project
    p = Project.load(paths[0])
    files = RC.survey_files(p)
    assert len(files) == 2 and all(RC.is_remote(f) for f in files)
    assert not RC.is_remote(str(tmp_path / "elsewhere.tif"))
    todo = RC.to_fetch(files)
    assert [f for f, _s in todo] == files
    seen = []
    RC.fetch_all(files, lambda pct, text: seen.append(pct))
    assert seen and seen[-1] == 100 and not RC.to_fetch(files)
    local = RC.cached(p.dsm_path)
    assert local.startswith(str(appdata)) and os.path.getsize(local) == os.path.getsize(p.dsm_path)
    s = Surface(p.dsm_path)                                     # reads the local copy
    assert s.path == p.dsm_path and s._src.name.replace("\\", "/").startswith(str(appdata).replace("\\", "/"))
    s.close() if hasattr(s, "close") else None
    later = time.time() + 10                                    # the server's file changed: fetched again
    os.utime(p.dsm_path, (later, later))
    assert RC.to_fetch([p.dsm_path])
    RC.fetch(p.dsm_path)
    os.rename(p.dsm_path, p.dsm_path + ".away")                 # the server can't be reached: the last copy
    assert RC.cached(p.dsm_path) == local
    p.close()


def test_surveys_made_on_a_laptop_go_up_to_the_library(tmp_path, appdata):
    from cairn.core import libsync as LS
    from cairn.core import library as L
    from cairn.core.exif import ImageMeta
    from cairn.core.project import Project
    from months_scene import make
    laptop, shared = tmp_path / "laptop", tmp_path / "shared"
    shared.mkdir()
    paths = make(str(laptop))
    sd = tmp_path / "SDCARD"                                    # photos left on the SD card
    sd.mkdir()
    (sd / "DJI_0001.JPG").write_bytes(b"jpg")
    p = Project.load(paths[1])
    p.images = [ImageMeta(path=str(sd / "DJI_0001.JPG"), name="DJI_0001.JPG")]
    p.previous_survey = paths[0]
    p.save()
    p.close()
    L.add_site(str(laptop), "Acme", "Empty Site")
    open_now = paths[2]
    todo = LS.pending(str(laptop), str(shared), skip=[open_now])
    assert sorted(t.rel for t in todo) == ["Granite Co/North Yard/2026-09-14", "Granite Co/North Yard/2026-10-12"]
    LS.places(str(laptop), str(shared))
    done = [LS.copy_up(t, str(laptop), str(shared)) for t in todo]
    assert all(os.path.exists(d) and str(shared) in d for d in done)
    up = Project.load([d for d in done if "2026-10-12" in d][0])
    assert up.images[0].path.startswith(str(shared)) and os.path.exists(up.images[0].path)
    assert up.previous_survey.startswith(str(shared)) and os.path.exists(up.previous_survey)
    assert os.path.exists(up.dsm_path) and up.dsm_path.startswith(str(shared))
    up.close()
    assert ("Acme", "Empty Site") in [(c, s) for c, s, _f in L.find_places(str(shared))]
    # the laptop's copies are kept as a backup but no longer listed; opening one opens the library's
    left = list(L.find_projects(str(laptop)))
    assert left == [open_now]
    assert LS.synced_target(paths[0]) in done
    assert [t.rel for t in LS.pending(str(laptop), str(shared))] == ["Granite Co/North Yard/2026-11-16"]
    # the same survey made on two computers: neither is lost
    other = LS.Pending("Granite Co/North Yard/2026-11-16", os.path.dirname(open_now), open_now, 1)
    first = LS.copy_up(other, str(laptop), str(shared))
    assert "2026-11-16" in first
    assert LS.target_folder(str(shared), "Granite Co/North Yard/2026-11-16", "LAPTOP").endswith(
        "2026-11-16 (from LAPTOP)")


def test_processing_queue_shows_what_each_server_is_running(tmp_path, monkeypatch, appdata):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from cairn.core import batch as B
    from cairn.core import serverhost as SH
    from cairn.gui import common
    from cairn.gui import page_batch as PB
    from test_serverhost import FakeClient, _info
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(common, "settings", lambda: _Settings(tmp_path))
    monkeypatch.setattr(PB, "settings", lambda: _Settings(tmp_path))
    from cairn.gui import server_panel
    monkeypatch.setattr(server_panel, "server_mode", lambda: False)
    now = time.time()
    fake = FakeClient([_info("t1", 20, now - 100, "Eagle Pass 2026-12-10 · from FIELD-LAPTOP", 37),
                       _info("t2", 40, now - 9000, "Old 2026-12-01 · from X")])
    page = PB.BatchPage(common.AppState())
    page.q.nodes = [B.Node("http://desktop:3000", "tok", label="Desktop")]
    page.watch.client_factory = lambda url, tok: fake
    page.resize(1200, 700)
    page.show()
    t0 = time.time()
    while time.time() - t0 < 10 and not page.watch.jobs:
        app.processEvents()
        time.sleep(0.02)
    page._dirty = True
    page._tick()
    texts = [w.text() for w in page.srv_box.findChildren(QtWidgets.QLabel)]
    assert any("Eagle Pass 2026-12-10" in t for t in texts)
    assert any("Sent from FIELD-LAPTOP" in t for t in texts)
    assert any("1 running on the server" in t for t in texts)
    assert not any("Old 2026-12-01" in t for t in texts)          # finished: not in the column
    page.shutdown()
    page.close()


class _Settings:
    store: dict = {}

    def __init__(self, tmp):
        self.store.setdefault("batch_queue", os.path.join(str(tmp), "queue.json"))

    def value(self, k, default=None, type=None):  # noqa: A002
        return self.store.get(k, default)

    def setValue(self, k, v):  # noqa: N802
        self.store[k] = v


def test_a_survey_sent_for_processing_finds_its_piles_only_from_an_earlier_survey(tmp_path, appdata):
    """No earlier survey of the site: nothing is auto-detected. An earlier one with piles: it is the
    template (its piles are looked for where they were)."""
    from cairn.core import batch as B
    from cairn.core import library as L
    from cairn.core.project import Project, Stockpile
    root = str(tmp_path / "lib")
    first = L.create_survey(root, "Acme", "North Pit", "2026-10-14")
    assert B.earlier_survey_with_piles(first) == ""
    first.stockpiles = [Stockpile(id=1, name="Sand", polygon=[(0, 0), (5, 0), (5, 5)], material="Sand")]
    first.save()
    nov = L.create_survey(root, "Acme", "North Pit", "2026-11-12")
    other_site = L.create_survey(root, "Acme", "South Pit", "2026-11-12")
    assert B.earlier_survey_with_piles(nov) == first.path
    assert B.earlier_survey_with_piles(other_site) == ""
    assert B.earlier_survey_with_piles(first) == ""          # nothing earlier than itself
    for p in (first, nov, other_site):
        p.close()
