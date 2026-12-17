"""The portal on a phone: Find stockpiles by tapping a pile (one point) as well as by a box, and (where a
browser can be run) the whole flow on an emulated iPhone: Hide menu, Find by tap and one-finger box, two-finger
zoom and move, Edit toe with points selected and deleted, the same in 3D."""
import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

import pytest

import test_detect_texture as T
from cairn.core.project import Project

SID = "Acme/Pit/Stockpiles/2026-11-26/Yard.tpm"


@pytest.fixture
def portal(tmp_path, monkeypatch):
    from cairn.web.server import make_server
    folder = tmp_path / "Acme" / "Pit" / "Stockpiles" / "2026-11-26"
    folder.mkdir(parents=True)
    dsm, ortho = T._scene(str(folder), tex=True)
    p = Project(name="Yard")
    p.path = str(folder / "Yard.tpm")
    p.dsm_path, p.ortho_path = dsm, ortho
    p.save()
    monkeypatch.setenv("HOME", str(tmp_path))
    srv = make_server(str(tmp_path), port=0, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def _client(base):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-TPM": "1"})
        try:
            r = op.open(req, timeout=300)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    return call


def test_a_tap_finds_the_pile_there(portal):
    call = _client(portal)
    assert call("/api/users", {"name": "Sam", "password": "pw1234"})[0] == 200
    st, d = call("/api/detect", {"id": SID, "at": [T.CX, T.CY]})
    assert st == 200, d
    assert len(d["found"]) == 1 and not d["missed"]
    xs = [x for x, _ in d["found"][0]["polygon"]]
    assert min(xs) < T.CX - T.R + 1.5 and max(xs) < T.CX + T.R + 1.0     # (the pile, not the mound beside it)
    st, d = call("/api/detect", {"id": SID, "at": [10.0, 10.0]})          # out in the flat yard
    assert st == 200 and d["found"] == [] and d["missed"]
    assert call("/api/detect", {"id": SID, "at": ["x"]})[0] == 400


def _browser():
    node = shutil.which("node")
    if not node:
        return None
    root = subprocess.run([shutil.which("npm") or "npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
    ok = subprocess.run([node, "-e", "require('playwright')"], env=dict(os.environ, NODE_PATH=root),
                        capture_output=True).returncode == 0
    return (node, root) if ok else None


def test_on_a_phone(portal, tmp_path):
    b = _browser()
    if b is None:
        pytest.skip("no browser to run the portal in (Node and Playwright)")
    node, root = b
    _client(portal)("/api/users", {"name": "Sam", "password": "pw1234"})
    here = os.path.dirname(__file__)
    r = subprocess.run([node, os.path.join(here, "portal_phone.js"), str(tmp_path), portal], capture_output=True,
                       text=True, timeout=600, env=dict(os.environ, NODE_PATH=root))
    out = r.stdout + r.stderr
    assert r.returncode == 0 and "FAIL" not in out, out
    seen = dict(line.split(" ", 1) for line in out.strip().splitlines() if " " in line)
    assert seen["tap"].startswith("found [ [ true")                     # a tap found the pile, picked to add
    assert float(seen["pinch"].split()[2]) > 1.5                        # two fingers zoomed in...
    assert seen["after"].startswith("box: found 1")                     # a box found nothing more (and didn't pan)
    assert seen["between"] == "[ 1, 4, 2, 3 ]"                          # the points between, the shorter way
    n0, n1 = (int(v) for v in seen["points"].split(" -> "))
    assert n1 == n0 - 4 and seen["saved"] == f"points {n1}"            # the 4 selected points went, and stayed gone
    assert "3d selected 2" in out
    assert f"edited points {n1 - 2}" in out and "camera unchanged true" in out
    assert seen["errors"] == "[]", out


def test_a_found_pile_keeps_its_assumed_toe_under_a_branch(portal, monkeypatch):
    """A pile found with a tree's branch over its toe (an assumed straight toe there) keeps that toe when added,
    from the phone as from the desktop."""
    import cairn.core.detect as D
    real = D.detect_at

    def with_branch(*a, **kw):
        c = real(*a, **kw)
        c.metrics["hidden"] = [[list(c.polygon[0]), list(c.polygon[3])]]
        return c
    monkeypatch.setattr(D, "detect_at", with_branch)
    call = _client(portal)
    assert call("/api/users", {"name": "Sam", "password": "pw1234"})[0] == 200
    st, d = call("/api/detect", {"id": SID, "at": [T.CX, T.CY]})
    assert st == 200 and len(d["found"]) == 1, d
    f = d["found"][0]
    assert len(f["hidden"]) == 1 and len(f["hidden"][0]) == 2
    st, _ = call("/api/piles/add", {"id": SID, "polygons": [f["polygon"]], "bunkers": [f["bunker"]],
                                     "hidden": [f["hidden"]]})
    assert st == 200
    q = Project.load(os.path.join(os.environ["HOME"], SID)).stockpiles[-1]
    assert len(q.hidden_toe) == 1
    got = [float(v) for p in q.hidden_toe[0] for v in p]
    assert got == pytest.approx([float(v) for p in f["hidden"][0] for v in p], abs=1e-3)
