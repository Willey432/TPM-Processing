"""The processing server as every computer's library and live feed (core/hub, web/server hub routes,
gui/hub_link, gui/liveboard): a real server on a free port, two computers' copies of its library."""
import json
import os
import socket
import threading
import time

import pytest

from cairn.core import hub as H
from cairn.core import livestatus as LS
from cairn.core.project import Project
from cairn.web import server as WS

TOKEN = "tok-123"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _survey(root, customer="Acme", site="North Pit", day="2026-12-01", big=b"", name=None):
    """A processed survey: project file, piles, a report, and a surface in processing/ (pointed to)."""
    folder = os.path.join(root, customer, site, "Stockpiles", day)
    os.makedirs(os.path.join(folder, "processing", "odm_dem"), exist_ok=True)
    os.makedirs(os.path.join(folder, "images"), exist_ok=True)
    with open(os.path.join(folder, "images", "DJI_0001.JPG"), "wb") as f:
        f.write(b"photo")
    dsm = os.path.join(folder, "processing", "odm_dem", "dsm.tif")
    with open(dsm, "wb") as f:
        f.write(big or b"surface" * 10)
    with open(os.path.join(folder, "processing", "log.txt"), "w") as f:
        f.write("odm log")
    with open(os.path.join(folder, "piles.geojson"), "w") as f:
        f.write('{"type": "FeatureCollection", "features": []}')
    p = Project(name=name or f"{site} {day}")
    p.report.customer, p.report.site, p.report.survey_date = customer, site, day
    p.dsm_path = dsm
    path = os.path.join(folder, f"{p.name}.tpm")
    p.save(path)
    return folder, path


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    lib = tmp_path / "server"
    lib.mkdir()
    monkeypatch.setattr(WS.App, "hub_token", staticmethod(lambda: TOKEN))
    monkeypatch.setattr(WS.App, "server_tasks", lambda self: [])
    monkeypatch.setenv("HOME", str(tmp_path))
    srv = WS.make_server(str(lib), port=0, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield {"root": str(lib), "base": base, "srv": srv, "port": srv.server_address[1]}
    srv.shutdown()
    srv.server_close()


def _rel(folder, root):
    return os.path.relpath(folder, root).replace(os.sep, "/")


# ------------------------------------------------------------------ the server's side
def test_paths_from_the_network_stay_in_the_library(tmp_path):
    root = str(tmp_path)
    assert H.safe_join(root, "Acme/Pit/x.tpm") == os.path.join(root, "Acme", "Pit", "x.tpm")
    for bad in ("", "../x", "Acme/../../x", ".tpm-trash/x", "Acme/.tpm-live/n.json", "C:/Windows/x", "/"):
        with pytest.raises(ValueError):
            H.safe_join(root, bad)


def test_the_listing_has_each_survey_and_its_files_but_not_photos(tmp_path):
    root = str(tmp_path / "lib")
    folder, proj = _survey(root)
    from cairn.core import library as L
    L.add_site(root, "Beta", "Quarry")                       # a site with no survey yet
    lst = H.listing(root)
    assert len(lst["surveys"]) == 1
    s = lst["surveys"][0]
    assert s["rel"] == "Acme/North Pit/Stockpiles/2026-12-01" and s["project"] == os.path.basename(proj)
    names = {f[0] for f in s["files"]}
    assert os.path.basename(proj) in names and "piles.geojson" in names
    assert "processing/odm_dem/dsm.tif" in names              # pointed to by the project: kept
    assert not any(n.startswith("images/") for n in names)    # photos stay on the computer that took them
    assert "processing/log.txt" not in names
    assert ["Beta", "Quarry"] in lst["places"]
    assert all(len(pl) == 2 for pl in lst["places"])          # (no folder paths of the server)


def test_server_tasks_become_live_notes():
    from cairn.core.serverhost import ServerJob
    jobs = [ServerJob("u1", "North Pit 2026-12-01", "FIELD-LAPTOP", "running", 41.6, 320, 0, 60),
            ServerJob("u2", "Quarry", "", "waiting", 0, 80, 0, 0),
            ServerJob("u3", "Old", "", "finished", 100, 80, 0, 0)]
    n = H.task_notes(jobs, "DESKTOP")
    assert [x["task"] for x in n] == ["u1", "u2"]
    assert n[0]["site"] == "North Pit" and n[0]["date"] == "2026-12-01" and n[0]["status"] == "processing"
    assert n[0]["progress"] == 43 and n[0]["device"] == "FIELD-LAPTOP" and n[0]["where"] == "DESKTOP"
    assert n[1]["status"] == "queued" and n[1]["device"] == "DESKTOP" and n[1]["site"] == "Quarry"


# ------------------------------------------------------------------ over the network
def test_the_hub_wants_the_servers_token(hub):
    good = H.HubClient(hub["base"], TOKEN)
    info = good.hello()
    assert info["server"] == socket.gethostname()
    with pytest.raises(H.HubError, match="token"):
        H.HubClient(hub["base"], "wrong").hello()
    with pytest.raises(H.HubError):
        good.download("../outside.txt", os.path.join(hub["root"], "..", "x"))


def test_two_computers_share_one_library(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(H, "SMALL_BYTES", 1000)               # (the test surface counts as big)
    folder, proj = _survey(hub["root"], big=b"x" * 5000)
    rel = _rel(folder, hub["root"])
    c = H.HubClient(hub["base"], TOKEN)

    # laptop A: the survey comes down; its surface waits until the survey is opened
    a = H.Mirror(str(tmp_path / "A"))
    res = a.sync(c)
    a_proj = a.local(f"{rel}/{os.path.basename(proj)}")
    a_dsm = a.local(f"{rel}/processing/odm_dem/dsm.tif")
    assert os.path.exists(a_proj) and os.path.exists(a.local(f"{rel}/piles.geojson"))
    assert not os.path.exists(a_dsm) and res.waiting == 1
    assert H.exists(a_dsm)                                     # ... but it counts as there (processed)
    assert not os.path.exists(a.local(f"{rel}/images/DJI_0001.JPG"))
    assert a.missing(rel) == [(f"{rel}/processing/odm_dem/dsm.tif", 5000)]
    got = a.pull(c, only=rel)                                  # opening the survey
    assert got.down == [f"{rel}/processing/odm_dem/dsm.tif"] and os.path.getsize(a_dsm) == 5000
    assert a.missing(rel) == []
    q = Project.load(a_proj)
    assert os.path.normcase(q.dsm_path) == os.path.normcase(a_dsm)   # paths in the copy point at the copy
    q.close()

    # A edits the piles: they go up
    time.sleep(0.05)
    with open(a.local(f"{rel}/piles.geojson"), "w") as f:
        f.write('{"type": "FeatureCollection", "features": [1]}')
    res = a.sync(c)
    assert f"{rel}/piles.geojson" in res.up
    with open(os.path.join(folder, "piles.geojson")) as f:
        assert "[1]" in f.read()

    # A makes a new survey: it goes up, project file last
    nf, nproj = _survey(a.root, site="East Pit", day="2026-12-05")
    res = a.sync(c)
    nrel = _rel(nf, a.root)
    assert res.up[-1] == f"{nrel}/{os.path.basename(nproj)}"
    assert os.path.exists(os.path.join(hub["root"], *nrel.split("/"), os.path.basename(nproj)))

    # laptop B sees both surveys
    b = H.Mirror(str(tmp_path / "B"))
    b.sync(c)
    assert sorted(b.local_surveys()) == sorted([rel, nrel])

    # both change the piles before syncing: the server's (A's, first up) wins, B's copy is kept aside
    time.sleep(0.05)
    with open(a.local(f"{rel}/piles.geojson"), "w") as f:
        f.write('{"from": "A"}')
    with open(b.local(f"{rel}/piles.geojson"), "w") as f:
        f.write('{"from": "B!"}')
    a.sync(c)
    hub["srv"].app.hub_changed()
    res = b.sync(c)
    assert res.conflicts == [f"{rel}/piles.geojson"]
    with open(b.local(f"{rel}/piles.geojson")) as f:
        assert json.load(f) == {"from": "A"}
    kept = [os.path.join(d, f) for d, _s, fs in os.walk(os.path.join(b.root, H.CONFLICTS)) for f in fs]
    assert len(kept) == 1 and open(kept[0]).read() == '{"from": "B!"}'

    # B deletes the East Pit survey: it goes to the server's trash, and off A at its next round
    import shutil
    shutil.rmtree(b.local(nrel))
    res = b.sync(c)
    assert nrel in res.removed
    assert not os.path.exists(os.path.join(hub["root"], *nrel.split("/")))
    assert os.path.isdir(os.path.join(hub["root"], H.TRASH))
    hub["srv"].app.hub_changed()
    res = a.sync(c)
    assert not os.path.exists(a.local(f"{nrel}/{os.path.basename(nproj)}")) and res.removed
    assert os.path.exists(a.local(f"{nrel}/images/DJI_0001.JPG"))   # (photos are never sent: they stay)
    assert sorted(a.local_surveys()) == [rel]


def test_the_live_feed_goes_through_the_server(hub):
    c = H.HubClient(hub["base"], TOKEN)
    rel = "Acme/North Pit/Stockpiles/2026-12-01/North Pit 2026-12-01.tpm"
    c.note(rel, {"device": "FIELD-LAPTOP", "status": "processing", "progress": 30, "where": "Desktop",
                 "path": "C:/not/sent/on"})
    live = c.live()
    assert len(live["notes"]) == 1
    n = live["notes"][0]
    assert n["rel"] == rel and n["device"] == "FIELD-LAPTOP" and n["progress"] == 30
    assert n["elsewhere"] and "path" not in n and n["updated"]
    assert os.path.exists(LS.note_path(hub["root"], rel))      # kept in the library like any computer's note
    c.note(rel, None)
    assert c.live()["notes"] == []
    with pytest.raises(H.HubError):
        c.note("../x", {"status": "processing"})


def test_another_computers_runs_and_the_servers_tasks_reach_this_one(hub, tmp_path):
    from cairn.gui import liveboard as LB
    c = H.HubClient(hub["base"], TOKEN)
    rel = "Acme/North Pit/Stockpiles/2026-12-01/North Pit 2026-12-01.tpm"
    c.note(rel, {"device": "FIELD-LAPTOP", "status": "processing", "progress": 30, "task": "u1"})
    c.note("Acme/Mine/x.tpm", {"device": "THIS-PC", "status": "processing"})
    mirror = str(tmp_path / "copy")
    tasks = [{"rel": "task:u1", "task": "u1", "status": "processing"},
             {"rel": "task:u9", "task": "u9", "site": "Quarry", "status": "queued", "device": "OLD-LAPTOP"}]
    hub["srv"].app.server_tasks = lambda: tasks
    got = LB.remote_notes([(c, "Desktop", mirror)], me="THIS-PC")
    key = os.path.normcase(os.path.join(mirror, *rel.split("/")))
    assert key in got and got[key]["device"] == "FIELD-LAPTOP"
    assert not any("Mine" in k for k in got)                    # this computer's own: read from its folder
    assert got["task:u9"]["where"] == "Desktop" and got["task:u9"]["path"] == "task:u9"
    notes = LB.merge({}, got)
    assert "task:u1" not in notes and "task:u9" in notes        # u1 is already shown as its survey

    # the server's library can't be reached: its NodeODM is asked directly
    dead = H.HubClient(f"http://127.0.0.1:{_free_port()}", TOKEN, timeout=1)
    from cairn.core.serverhost import ServerJob
    seen = []

    def jobs(url, token):
        seen.append(url)
        return [ServerJob("u5", "Pit 2026-12-02", "LAPTOP", "running", 10, 50, 0, 1)]
    got = LB.remote_notes([(dead, "Desktop", mirror)], [("Desktop", "http://127.0.0.1:3000", TOKEN)],
                          me="THIS-PC", node_jobs=jobs)
    assert seen and got["task:u5"]["site"] == "Pit" and got["task:u5"]["where"] == "Desktop"


def test_the_server_program_starts_the_hub_once(tmp_path, monkeypatch):
    port = _free_port()
    monkeypatch.setenv("HOME", str(tmp_path))
    assert WS.start_background(str(tmp_path / "missing"), port) is None
    srv = WS.start_background(str(tmp_path), port, host="127.0.0.1")
    try:
        assert srv is not None
        t0 = time.time()
        while not WS.running(port) and time.time() - t0 < 10:
            time.sleep(0.05)
        assert WS.running(port)
        assert WS.start_background(str(tmp_path), port, host="127.0.0.1") is None   # already served
    finally:
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------ the program on another computer
class _Settings:
    def __init__(self):
        self.store = {}

    def value(self, k, default=None, type=None):  # noqa: A002
        return self.store.get(k, default)

    def setValue(self, k, v):  # noqa: N802
        self.store[k] = v

    def sync(self):
        pass


def _wait(app, cond, secs=30):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


def test_a_computer_joins_the_servers_library_and_sees_every_run(hub, tmp_path, monkeypatch):
    from PySide6 import QtWidgets

    from cairn.core import library as L
    from cairn.gui import hub_link as HL
    from cairn.gui import library_sync as LSY
    from cairn.gui import liveboard as LB
    from cairn.gui import page_projects as PP
    from cairn.gui import page_work as PW
    from cairn.gui.common import AppState

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    st = _Settings()
    own = str(tmp_path / "own")
    os.makedirs(own)
    st.store["library_roots"] = [own]
    st.store["shared_library"] = r"\\DESKTOP\TPM Projects"     # the Windows share that never worked here
    monkeypatch.setattr(LSY, "settings", lambda: st)
    monkeypatch.setattr(PP, "settings", lambda: st)
    monkeypatch.setattr(L, "app_data_dir", lambda: str(tmp_path / "appdata"))
    monkeypatch.setattr(H, "PORT", hub["port"])
    folder, proj = _survey(hub["root"])
    rel = _rel(folder, hub["root"])

    link = HL.HubLink(servers_fn=lambda: [("Desktop", "http://127.0.0.1:3000", TOKEN)],
                      server_mode_fn=lambda: False)
    link.find_timer.stop()
    joined, synced = [], []
    link.joined.connect(joined.append)
    link.synced.connect(synced.append)
    link.find()
    assert _wait(app, lambda: bool(joined) and bool(synced), 20)
    root = joined[0]
    assert H.is_mirror(root) and LSY.shared_library() == root
    assert PP.library_roots() == [root, own]                    # new surveys are saved in the server's library
    here = os.path.join(root, *rel.split("/"), os.path.basename(proj))
    assert os.path.exists(here)
    assert link.folder_of(here) == rel and link.folder_of(os.path.join(own, "x.tpm")) == ""
    assert link.clients()[0][1:] == ("Desktop", root)

    # a survey made on this computer goes up at the next round
    _survey(root, site="West Pit", day="2026-12-07")
    synced.clear()
    link.sync()
    assert _wait(app, lambda: bool(synced), 20)
    assert os.path.isdir(os.path.join(hub["root"], "Acme", "West Pit"))

    # the Status page: another computer's run on a survey this one has, and a task only the server knows
    c = link.client
    c.note(rel + "/" + os.path.basename(proj), {"device": "FIELD-LAPTOP", "status": "processing",
                                                 "progress": 55, "where": "Desktop", "task": "u1"})
    hub["srv"].app.server_tasks = lambda: [
        {"rel": "task:u1", "task": "u1", "status": "processing", "progress": 55},
        {"rel": "task:u7", "task": "u7", "site": "Quarry", "date": "2026-12-08", "status": "processing",
         "progress": 12, "device": "OLD-LAPTOP"}]
    board = LB.LiveBoard()
    board.timer.stop()
    monkeypatch.setattr(LB, "_board", board)
    monkeypatch.setattr(LB, "_hubs", link.clients)
    monkeypatch.setattr(LB, "_servers", lambda: [])
    monkeypatch.setattr(LB, "_server_mode", lambda: False)
    monkeypatch.setattr(LB.LiveBoard, "roots", staticmethod(PP.library_roots))
    board._rt = 0
    board.poll()
    assert _wait(app, lambda: board.note(here) is not None and board.note("task:u7") is not None, 20)
    assert board.note("task:u1") is None
    assert board.note(here)["progress"] == 55

    state = AppState()
    pp = PP.ProjectsPage(state)
    pp._scanned = True
    pp.scan()
    assert _wait(app, lambda: pp._scan_worker is not None and not pp._scan_worker.isRunning(), 30)
    app.processEvents()

    class _Win(QtWidgets.QWidget):
        pass
    win = _Win()
    win.pages = {"projects": pp}
    cls = PW.StatusPage if hasattr(PW, "StatusPage") else next(
        v for v in vars(PW).values() if isinstance(v, type) and issubclass(v, PW._WorkBase) and v is not PW._WorkBase)
    page = cls(state, parent=win)
    staged = page.staged()
    mine = [(s_, sv) for s_, sv, _j in staged if os.path.normcase(sv.path) == os.path.normcase(here)]
    assert mine and mine[0][0] == "processing"
    quarry = [(s_, sv) for s_, sv, _j in staged if sv.path == "task:u7"]
    assert quarry and quarry[0][0] == "processing"
    assert quarry[0][1].site == "Quarry" and quarry[0][1].date == "2026-12-08"
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    page.open("task:u7")
    assert shown and "Desktop" in shown[0] and "OLD-LAPTOP" in shown[0]

    # this computer's own run is sent to the server for every other computer
    monkeypatch.setattr(LB, "_hubs", link.clients)
    mine_rel = rel + "/" + os.path.basename(proj)
    board.publish(here, status="processing", progress=20, where="Desktop")
    H.poster().flush()
    LS.publisher().flush()
    notes = {n["rel"]: n for n in c.live()["notes"]}
    assert notes[mine_rel]["device"] == LS.device() and notes[mine_rel]["progress"] == 20
    board.clear(here)
    H.poster().flush()
    assert mine_rel not in {n["rel"] for n in c.live()["notes"]}
    pp.close()


# ------------------------------------------------------------------ update 46: finding it, and saying why not
def test_the_servers_other_library_folders_are_shared_too(tmp_path, monkeypatch):
    main, other = str(tmp_path / "main"), str(tmp_path / "other")
    os.makedirs(main)
    f1, _p1 = _survey(other, site="Old Pit", day="2025-06-01")         # only in the second folder
    _survey(main)
    lst = H.listing(main, [other])
    rels = {s["rel"] for s in lst["surveys"]}
    assert rels == {"Acme/North Pit/Stockpiles/2026-12-01", "Acme/Old Pit/Stockpiles/2025-06-01"}
    old = "Acme/Old Pit/Stockpiles/2025-06-01/piles.geojson"
    assert H.locate([main, other], old) == os.path.join(other, *old.split("/"))
    new = "Acme/New Pit/Stockpiles/2026-12-11/x.tpm"
    assert H.locate([main, other], new, folder=True) == os.path.join(main, *new.split("/"))

    monkeypatch.setattr(WS.App, "hub_token", staticmethod(lambda: TOKEN))
    monkeypatch.setattr(WS.App, "server_tasks", lambda self: [])
    monkeypatch.setenv("HOME", str(tmp_path))
    srv = WS.make_server(main, port=0, host="127.0.0.1", extra_roots=[main, other])
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = H.HubClient(f"http://127.0.0.1:{srv.server_address[1]}", TOKEN)
        m = H.Mirror(str(tmp_path / "laptop"))
        m.sync(c)
        assert os.path.exists(m.local(old))
        time.sleep(0.05)
        with open(m.local(old), "w") as fh:
            fh.write('{"edited": 1}')
        assert old in m.sync(c).up
        with open(os.path.join(other, *old.split("/"))) as fh:       # written back where it was
            assert "edited" in fh.read()
        assert not os.path.exists(os.path.join(main, *old.split("/")))
    finally:
        srv.shutdown()
        srv.server_close()


def test_every_server_this_computer_knows_is_tried(monkeypatch):
    from cairn.core import batch as B
    from cairn.core import serverhost as SH
    from cairn.gui import common
    from cairn.gui import hub_link as HL
    st = _Settings()
    q = B.BatchQueue("")
    q.nodes = [B.Node("http://localhost:3000", "a", label="This computer"),
               B.Node("http://10.0.0.5:3000", "t1", enabled=False, label="Desktop"),       # off for processing
               B.Node("http://10.0.0.5:3001", "t1", label="Desktop again")]                # (same computer: once)
    monkeypatch.setattr(B.BatchQueue, "load", classmethod(lambda cls, p: q))
    st.store["nodeodm_url"] = "100.70.1.2:3000"                                           # Photos & processing page
    st.store["nodeodm_token"] = "t2"
    monkeypatch.setattr(common, "settings", lambda: st)
    monkeypatch.setattr(SH, "is_this_computer", lambda u: "localhost" in u)
    got = HL._servers()
    assert [(n, u, t) for n, u, t in got] == [("Desktop again", "http://10.0.0.5:3001", "t1"),   # in use first
                                              ("100.70.1.2", "http://100.70.1.2:3000", "t2")]


def test_what_is_wrong_is_said_plainly(hub, monkeypatch):
    from cairn.gui import hub_link as HL
    monkeypatch.setattr(H, "PORT", hub["port"])
    rows = HL.check([("Desktop", "http://127.0.0.1:3000", TOKEN), ("Desktop2", "http://127.0.0.1:3000", "bad")],
                    node_answers=lambda u, t: True)
    from cairn import __version__
    assert rows[0][2] and __version__ in rows[0][3]
    assert not rows[1][2] and "token" in rows[1][3]
    monkeypatch.setattr(H, "PORT", _free_port())                   # nothing on the library's port
    rows = HL.check([("Desktop", "http://127.0.0.1:3000", TOKEN)], node_answers=lambda u, t: True)
    assert not rows[0][2] and "Run as administrator" in rows[0][3] and "update TPM Processing" in rows[0][3]
    rows = HL.check([("Desktop", "http://127.0.0.1:3000", TOKEN)], node_answers=lambda u, t: False)
    assert "can't be reached at all" in rows[0][3]
    assert "older" in HL.why("Desktop", "http://x:3000", H.HubError("This server's TPM Processing is older: …"), True)


def test_a_computer_that_cant_join_says_why(monkeypatch):
    from PySide6 import QtWidgets
    from cairn.gui import hub_link as HL
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(H, "PORT", _free_port())
    monkeypatch.setattr(HL, "_node_answers", lambda u, t: True)
    said = []
    link = HL.HubLink(servers_fn=lambda: [("Desktop", "http://127.0.0.1:3000", TOKEN)], server_mode_fn=lambda: False)
    link.find_timer.stop()
    link.status.connect(said.append)
    link.find()
    assert _wait(app, lambda: bool(said), 20)
    assert "Desktop" in said[0] and "Run as administrator" in said[0]
    none = HL.HubLink(servers_fn=lambda: [], server_mode_fn=lambda: False)
    none.find_timer.stop()
    said.clear()
    none.status.connect(said.append)
    none.find()
    assert said and "Processing queue" in said[0]


def test_only_one_copy_of_the_program_at_a_time(monkeypatch):
    from PySide6 import QtCore, QtWidgets
    from cairn.gui import main_window as MW
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr("getpass.getuser", lambda: f"test{os.getpid()}")
    assert MW._only_copy(app)                                  # the first one
    asked = []

    def ask(box):
        asked.append(box.text())
        return 0
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", ask)
    shown = []
    monkeypatch.setattr(MW, "_bring_forward", lambda a: shown.append(1))
    assert not MW._only_copy(app) and asked == []      # a second one: closes quietly, no message
    for _ in range(50):
        app.processEvents()
        if shown:
            break
        QtCore.QThread.msleep(20)
    assert shown                                       # … and the open one comes to the front
    app._only_copy.close()
