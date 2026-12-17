"""A tree over a pile's toe: the stretch of outline under it is marked as hidden, the toe there is assumed
from the real toe either side, and the pile under the leaves from what can be seen of it."""
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from cairn.core.surface import Surface
from cairn.core.volumes import compute_volume, outline_stretch, hidden_toe_after

CELL = 0.05


def _site(tmp_path, tree=True):
    n = 600                                     # 30 m square, a cone 3 m high, 10 m across, on sloping ground
    xs = (np.arange(n) + 0.5) * CELL
    X, Y = np.meshgrid(xs, 30 - xs)
    ground = 100 + 0.02 * X
    r = np.hypot(X - 15, Y - 15)
    z = ground + np.clip(3 * (1 - r / 5), 0, None)
    true = z.copy()
    if tree:                                    # a crown 4 m across over the east toe, 6–8 m up
        t = np.hypot(X - 19.5, Y - 15) < 2.0
        z = np.where(t, np.maximum(z, ground + 6 + np.random.default_rng(1).random(z.shape) * 2), z)
    p = tmp_path / "dsm.tif"
    with rasterio.open(p, "w", driver="GTiff", width=n, height=n, count=1, dtype="float32",
                       crs="EPSG:32614", transform=from_origin(0, 30, CELL, CELL)) as f:
        f.write(z.astype("float32"), 1)
    return Surface(str(p), "DSM"), (true - ground)[r < 5].sum() * CELL * CELL


def _circle(r=5.2, n=72):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return [(15 + r * np.cos(t), 15 + r * np.sin(t)) for t in a]


def test_the_pile_under_a_tree_is_assumed_from_what_can_be_seen(tmp_path):
    dsm, true = _site(tmp_path)
    poly = _circle()
    hidden = [outline_stretch(poly, (20.2, 13.2), (20.2, 16.8))]       # the toe under the crown
    plain = compute_volume(dsm, poly, "plane")
    got = compute_volume(dsm, poly, "plane", hidden=hidden)
    assert plain.cut_m3 > true * 1.15                                   # the tree counted as pile
    assert got.cut_m3 == pytest.approx(true, rel=0.05)
    assert 0 < got.assumed_m3 < 0.2 * got.cut_m3 and got.assumed_area_m2 > 3

    (tmp_path / "no-tree").mkdir()
    clear, _ = _site(tmp_path / "no-tree", tree=False)
    a = compute_volume(clear, poly, "plane").cut_m3
    b = compute_volume(clear, poly, "plane", hidden=hidden).cut_m3
    assert b == pytest.approx(a, rel=0.03)                              # nothing hidden: about the same


def test_every_base_can_use_a_hidden_toe(tmp_path):
    dsm, true = _site(tmp_path)
    poly = _circle()
    hidden = [outline_stretch(poly, (20.2, 13.2), (20.2, 16.8))]
    for m in ("auto", "tin", "plane", "ground", "median", "lowest"):
        r = compute_volume(dsm, poly, m, hidden=hidden)
        assert r.cut_m3 == pytest.approx(true, rel=0.12), m
    with pytest.raises(ValueError, match="hidden"):
        compute_volume(dsm, poly, "plane", hidden=[poly + poly[:1]])


def test_a_stretch_follows_the_outline(tmp_path):
    poly = [(0, 0), (10, 0), (10, 10), (0, 10)]
    s = outline_stretch(poly, (8, -0.2), (10.3, 2))          # across the corner, the short way
    assert s[0] == (8.0, 0.0) and (10.0, 0.0) in s and s[-1] == (10.0, 2.0)
    assert len(outline_stretch(poly, (1, 0), (0, 1))) == 3   # the short way round, past (0, 0)
    assert hidden_toe_after([s], poly, 0.3) == [s]
    assert hidden_toe_after([s], [(0, 0), (5, 0), (5, 5), (0, 5)], 0.3) == []


def _project(tmp_path):
    from cairn.core.project import Project, Stockpile
    dsm, true = _site(tmp_path)
    p = Project(name="Tree")
    p.path = str(tmp_path / "Tree.tpm")
    p.dsm_path = dsm.path
    p.stockpiles = [Stockpile(id=1, name="1", polygon=_circle(), base_method="plane")]
    return p, true


def test_the_toe_check_leaves_the_hidden_toe_alone(tmp_path):
    from cairn.core import groundcheck as GC
    p, _ = _project(tmp_path)
    q = p.stockpiles[0]
    q.hidden_toe = [outline_stretch(q.polygon, (20.2, 13.2), (20.2, 16.8))]
    r = GC.check_project(p)[1]
    under = [t for t in r["points"] if t["status"] == "hidden"]
    assert r["hidden"] == len(under) >= 3
    assert not any(t["move"] for t in under)
    assert GC.snapped(q.polygon, r)[0][under[0]["i"]] == q.polygon[under[0]["i"]]


def test_it_is_kept_with_the_pile(tmp_path):
    from cairn.core.project import Project
    p, true = _project(tmp_path)
    q = p.stockpiles[0]
    q.hidden_toe = [outline_stretch(q.polygon, (20.2, 13.2), (20.2, 16.8))]
    p.compute_pile(q)
    assert q.result.cut_m3 == pytest.approx(true, rel=0.05) and q.result.assumed_m3 > 0
    p.save()
    again = Project.load(p.path)
    assert again.stockpiles[0].hidden_toe == q.hidden_toe
    assert again.stockpiles[0].result.assumed_m3 == pytest.approx(q.result.assumed_m3)


def test_mark_it_on_the_desktop(tmp_path):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    p, true = _project(tmp_path)
    p.compute_pile(p.stockpiles[0])
    tree_counted = p.stockpiles[0].result.cut_m3
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    app.processEvents()
    page.start_hidden(1)
    assert page.act_draw.isChecked()
    page._new_polygon([(20.2, 13.2), (20.3, 15.0), (20.2, 16.8)])      # clicked along the tree's stretch
    q = p.stockpiles[0]
    assert len(q.hidden_toe) == 1 and not page.act_draw.isChecked()
    assert q.result.cut_m3 == pytest.approx(true, rel=0.05) and q.result.cut_m3 < tree_counted
    assert "Under a tree (assumed)" in page.result.text()
    assert page.map.canvas.hidden_items.get(1)                          # drawn dashed on the map
    page._pile_edited(1, [(x + 0.01, y) for x, y in q.polygon])         # a small edit keeps it
    assert len(q.hidden_toe) == 1
    page.clear_hidden(1)
    assert q.hidden_toe == [] and not page.map.canvas.hidden_items.get(1)
    page.close()


def test_mark_it_on_the_portal(tmp_path, monkeypatch):
    import json
    import os
    import threading
    import urllib.request
    from http.cookiejar import CookieJar
    from cairn.web.server import make_server
    folder = tmp_path / "Acme" / "Pit" / "Stockpiles" / "2026-12-01"
    folder.mkdir(parents=True)
    p, true = _project(folder)
    p.path = str(folder / "Tree.tpm")
    p.compute_pile(p.stockpiles[0])
    p.save()
    monkeypatch.setenv("HOME", str(tmp_path))
    srv = make_server(str(tmp_path), port=0, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-TPM": "1"})
        try:
            r = op.open(req, timeout=120)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    try:
        assert call("/api/users", {"name": "Sam", "password": "pw1234"})[0] == 200
        sid = "Acme/Pit/Stockpiles/2026-12-01/Tree.tpm"
        st, sv = call("/api/pile", {"id": sid, "pile": 1, "hidden": {"from": [20.2, 13.2], "to": [20.2, 16.8]}})
        assert st == 200
        q = sv["piles"][0]
        assert len(q["hidden"]) == 1 and q["assumed"] and q["m3"] == pytest.approx(true, rel=0.05)
        gc = call("/api/groundcheck?id=" + urllib.request.quote(sid))[1]
        assert gc["piles"]["1"]["hidden"] >= 3
        st, sv = call("/api/pile", {"id": sid, "pile": 1, "hidden": {"from": [20.2, 16.8], "to": [9.8, 15.0]}})
        assert st == 200          # (the short way round, over the top: most of the toe hidden now)
        st, d = call("/api/pile", {"id": sid, "pile": 1, "hidden": {"from": [9.8, 15.0], "to": [20.2, 13.2]}})
        assert st == 400 and "hidden" in d["error"]                     # all of it: nothing to go by
        assert len(call("/api/survey?id=" + urllib.request.quote(sid))[1]["piles"][0]["hidden"]) == 2
        st, sv = call("/api/pile", {"id": sid, "pile": 1, "hidden": None})
        assert st == 200 and sv["piles"][0]["hidden"] == [] and not sv["piles"][0]["assumed"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_pile_found_with_a_branch_over_its_toe_keeps_the_assumed_toe(tmp_path):
    """Detection draws the toe under a tree's branch straight (metrics["hidden"]): the pile added from it on the
    desktop has that stretch as its hidden toe, measured from the real toe either side."""
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from cairn.core.detect import Candidate
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    p, _true = _project(tmp_path)
    p.stockpiles = []
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    app.processEvents()
    ring = _circle()
    c = Candidate(ring, "pile", area_m2=85.0, metrics={"hidden": [[list(ring[66]), list(ring[6])]]})
    page._add_detected(c, (15.0, 15.0))
    assert len(p.stockpiles) == 1
    q = p.stockpiles[0]
    assert len(q.hidden_toe) == 1 and q.hidden_toe[0][0] == pytest.approx(ring[66])
    import time
    end = time.time() + 120
    while (q.result is None or any(j.isRunning() for j in page._jobs)) and time.time() < end:
        app.processEvents()
        time.sleep(0.05)
    assert q.result is not None and q.result.cut_m3 > 0
    page.close()
