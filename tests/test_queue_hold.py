"""Pausing and resuming a survey waiting in a computer's queue from the web portal: the portal asks (the
request is kept in the projects folder and sent out with the hub's live notes), the computer whose queue it
is puts the job on hold or back in line, and the request goes once the job's note shows it done."""
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.cookiejar import CookieJar

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))

from cairn.core import livestatus as LS  # noqa: E402

TOKEN = "t0k3n-for-tests"


def _note(rel, status="queued", job="j1", device="LAPTOP-1"):
    return {"rel": rel, "status": status, "job": job, "device": device, "where": "DESKTOP",
            "updated": datetime.now().isoformat(timespec="seconds")}


def test_a_request_is_kept_until_the_job_shows_it(tmp_path):
    root = str(tmp_path)
    rel = "Acme/North Pit/Stockpiles/2026-11-14/site.tpm"
    LS.ask_hold(root, _note(rel), True, "Sam")
    r = LS.read_holds(root)[rel]
    assert (r["job"], r["device"], r["want"], r["by"]) == ("j1", "LAPTOP-1", "held", "Sam")
    assert LS.read_all([root]) == {}                      # (the requests are no run's note)

    path = os.path.normcase(os.path.join(root, *rel.split("/")))
    assert rel in LS.settle_holds(root, {path: _note(rel)})            # not picked up yet
    assert LS.settle_holds(root, {path: _note(rel, "held")}) == {}     # done: dropped
    assert LS.read_holds(root) == {}

    LS.ask_hold(root, _note(rel, "held"), False, "Sam")                # resume
    assert LS.read_holds(root)[rel]["want"] == "queued"
    LS.ask_hold(root, _note(rel, "held"), True, "Sam")                 # changed their mind: nothing to do
    assert LS.read_holds(root) == {}

    with pytest.raises(ValueError, match="started"):
        LS.ask_hold(root, _note(rel, "processing"), True)

    # the run went on without it (or the computer never came back): forgotten after a while
    LS.ask_hold(root, _note(rel), True)
    assert rel in LS.settle_holds(root, {})
    old = LS.read_holds(root)
    old[rel]["at"] = (datetime.now() - timedelta(minutes=20)).isoformat(timespec="seconds")
    LS._write_holds(root, old)
    assert LS.settle_holds(root, {}) == {}


@pytest.fixture
def portal(tmp_path, monkeypatch):
    from cairn.demo import make_demo
    from cairn.web import server as WS
    folder = tmp_path / "Acme" / "North Pit" / "Stockpiles" / "2026-11-14"
    folder.mkdir(parents=True)
    tpm = make_demo(str(folder))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(WS.App, "hub_token", staticmethod(lambda: TOKEN))
    monkeypatch.setattr(WS.App, "server_tasks", lambda self: [])
    srv = WS.make_server(str(tmp_path), port=0, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"root": str(tmp_path), "tpm": tpm, "url": f"http://127.0.0.1:{srv.server_address[1]}",
           "rel": os.path.relpath(tpm, tmp_path).replace(os.sep, "/")}
    srv.shutdown()
    srv.server_close()


def _client(base):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(path, body=None, hub=False):
        hd = {"Content-Type": "application/json", "X-TPM": "1"}
        if hub:
            hd["X-TPM-Token"] = TOKEN
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers=hd)
        try:
            r = op.open(req, timeout=120)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    return call


def test_the_portal_pauses_and_resumes_a_waiting_survey(portal):
    c = _client(portal["url"])
    assert c("/api/users", {"name": "Sam", "password": "pw1234"})[0] == 200
    rel = portal["rel"]
    sid = rel

    # nothing in a queue: nothing to pause
    assert c("/api/surveys")[1]["surveys"][0]["queue"] is None
    st, d = c("/api/queue/hold", {"id": sid, "hold": True})
    assert st == 400 and "queue" in d["error"]

    # the laptop's queue holds it, waiting its turn (its note comes through the hub)
    note = {k: v for k, v in _note(rel).items() if k != "rel"}
    assert c("/api/hub/note", {"rel": rel, "note": note}, hub=True)[0] == 200
    s = c("/api/surveys")[1]["surveys"][0]
    assert s["queue"] == {"status": "queued", "device": "LAPTOP-1", "want": ""}

    st, d = c("/api/queue/hold", {"id": sid, "hold": True})
    assert st == 200 and d["survey"]["queue"]["want"] == "held"
    live = c("/api/hub/live", hub=True)[1]
    assert live["holds"][rel]["job"] == "j1" and live["holds"][rel]["want"] == "held"
    assert live["holds"][rel]["by"] == "Sam"

    # the laptop picks it up and says so: the request is done
    assert c("/api/hub/note", {"rel": rel, "note": dict(note, status="held")}, hub=True)[0] == 200
    s = c("/api/surveys")[1]["surveys"][0]
    assert s["queue"] == {"status": "held", "device": "LAPTOP-1", "want": ""}
    assert s["stage_label"] == "On hold"
    assert c("/api/hub/live", hub=True)[1]["holds"] == {}

    st, d = c("/api/queue/hold", {"id": sid, "hold": False})
    assert st == 200 and d["survey"]["queue"]["want"] == "queued"

    # once it has started it can't be paused, only cancelled on the computer that sent it
    assert c("/api/hub/note", {"rel": rel, "note": dict(note, status="processing", progress=20)}, hub=True)[0] == 200
    st, d = c("/api/queue/hold", {"id": sid, "hold": True})
    assert st == 400 and "queue" in d["error"]

    other = _client(portal["url"])                       # signed out: no
    assert other("/api/queue/hold", {"id": sid, "hold": True})[0] == 401


class _Hub:
    base = "http://desktop:8765"

    def __init__(self, live):
        self._live = live

    def live(self):
        return self._live


def test_each_computer_takes_only_its_own_requests(tmp_path):
    pytest.importorskip("PySide6")
    from cairn.gui import liveboard as LB
    req = {"job": "j1", "device": "LAPTOP-1", "want": "held", "by": "Sam", "at": "2026-12-15T09:00:00"}
    live = {"notes": [], "tasks": [], "holds": {
        "A/x.tpm": req, "B/y.tpm": dict(req, job="j2", device="OTHER-PC"), "C/z.tpm": dict(req, job="j3", want="?")}}
    got: dict = {}
    LB.remote_notes([(_Hub(live), "DESKTOP", str(tmp_path))], me="LAPTOP-1", holds=got)
    assert got == {"j1": req}


def test_the_queue_puts_a_job_on_hold_once(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from test_shared_library import _Settings
    import cairn.gui.main_window  # noqa: F401
    from cairn.gui import common
    from cairn.gui import page_batch as PB
    from cairn.gui import server_panel
    from cairn.gui import liveboard as LB
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(LB.LS, "device", lambda: "LAPTOP-1")
    _Settings.store = {}
    monkeypatch.setattr(common, "settings", lambda: _Settings(tmp_path))
    monkeypatch.setattr(PB, "settings", lambda: _Settings(tmp_path))
    monkeypatch.setattr(server_panel, "server_mode", lambda: False)
    page = PB.BatchPage(common.AppState())
    page.timer.stop()
    page.q.nodes = []
    (tmp_path / "Conroe").mkdir()
    j = page.q.add_job("Conroe", str(tmp_path / "Conroe"))
    assert j.status == "queued"

    req = {"job": j.id, "device": "LAPTOP-1", "want": "held", "by": "Sam", "at": "2026-12-15T09:00:00"}
    LB.board().holds = {j.id: req}
    page._apply_holds()
    assert j.status == "held" and "web portal" in j.message and "Sam" in j.message

    page.q.hold_job(j.id, False)                      # let go again here: the same request doesn't undo it
    page._apply_holds()
    assert j.status == "queued"

    LB.board().holds = {j.id: dict(req, want="queued", at="2026-12-15T09:05:00")}   # nothing to do
    page._apply_holds()
    assert j.status == "queued"
    LB.board().holds = {j.id: dict(req, at="2026-12-15T09:10:00")}
    page._apply_holds()
    assert j.status == "held"
    LB.board().holds = {}

    j.status = "processing"                            # started: a pause request doesn't touch it
    assert page.q.hold_job(j.id, True) is False and j.status == "processing"
