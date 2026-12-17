"""Piles in bunkers: low walls the pile is heaped over, seen only past its open face. The outline is squared
to the three walls and the volume measured straight down at them, from the ground at the open face."""
import numpy as np
import pytest
from affine import Affine
from rasterio.crs import CRS
from shapely.geometry import LineString, Point, Polygon

from cairn.core import bunkers as BK
from cairn.core.surface import Surface, write_geotiff
from cairn.core.volumes import compute_volume

CELL = 0.1
X0, Y0 = 500000.0, 3400000.0
W, H = 60.0, 45.0
BACK, S1, S2, OPEN = 45.0, 12.0, 32.0, 18.0     # back wall x; side walls y; where the side walls end (open face)
TOE = 27.0                                       # the pile's toe across the open face
WALL_H, WALL_T = 1.0, 0.6


def _site(folder):
    rows, cols = int(H / CELL), int(W / CELL)
    ys, xs = np.mgrid[0:rows, 0:cols] * CELL + CELL / 2
    ys = H - ys
    floor = 100.0 + 0.003 * xs + 0.002 * ys
    inside = (xs > TOE) & (xs < BACK - WALL_T / 2) & (ys > S1 + WALL_T / 2) & (ys < S2 - WALL_T / 2)
    pile = np.where(inside, np.minimum(3.0, (xs - TOE) * 0.6), 0.0)
    # heaped over the side walls: it spills down the far side of each
    h_in = np.minimum(3.0, np.clip((xs - TOE) * 0.6, 0, None)) * ((xs > TOE) & (xs < BACK))
    spill1 = np.clip(h_in - np.clip(S1 - WALL_T / 2 - ys, 0, None) * 0.7, 0, None) * (ys < S1)
    spill2 = np.clip(h_in - np.clip(ys - S2 - WALL_T / 2, 0, None) * 0.7, 0, None) * (ys > S2)
    wall = (((np.abs(ys - S1) <= WALL_T / 2) | (np.abs(ys - S2) <= WALL_T / 2)) & (xs >= OPEN) & (xs <= BACK)) | \
           ((np.abs(xs - BACK) <= WALL_T / 2) & (ys >= S1) & (ys <= S2))
    top = np.maximum.reduce([pile, spill1, spill2, np.where(wall, WALL_H, 0.0),
                             np.where(wall, np.minimum(h_in + 0.05, 3.0), 0.0)])
    z = floor + top + np.random.default_rng(5).normal(0, 0.004, floor.shape)
    tr = Affine(CELL, 0, X0, 0, -CELL, Y0 + H)
    path = str(folder / "bunker.tif")
    write_geotiff(path, z.astype(np.float32), tr, CRS.from_epsg(32615))
    true_m3 = float(pile.sum() * CELL * CELL)
    # what Find piles or a hand drawn outline gives: rounded, spilling over the walls
    rough = Polygon([(X0 + TOE - 0.5, Y0 + S1 - 3), (X0 + BACK + 0.8, Y0 + S1 - 3), (X0 + BACK + 0.8, Y0 + S2 + 3),
                     (X0 + TOE - 0.5, Y0 + S2 + 3)]).buffer(-2.5).buffer(2.0)
    return path, true_m3, [(float(x), float(y)) for x, y in list(rough.exterior.coords)[:-1]]


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    path, true_m3, rough = _site(tmp_path_factory.mktemp("bunker"))
    s = Surface(path)
    yield s, true_m3, rough
    s.close()


def _walls():
    return [(X0 + OPEN, Y0 + S1), (X0 + BACK, Y0 + S1), (X0 + BACK, Y0 + S2), (X0 + OPEN, Y0 + S2)]


def test_the_walls_are_found(site):
    s, _true, rough = site
    got = BK.square_pile(s, rough)
    assert got is not None, "no bunker found"
    poly, walls = got
    for p, q in zip(walls[1:3], _walls()[1:3]):            # the back corners
        assert Point(p).distance(Point(q)) < 0.6
    # straight along the three walls, just inside them; the toe across the open face
    P = Polygon(poly)
    x0, y0, x1, y1 = P.bounds
    assert abs(y0 - (Y0 + S1 + BK.WALL_INSET_M)) < 0.3 and abs(y1 - (Y0 + S2 - BK.WALL_INSET_M)) < 0.3
    assert abs(x1 - (X0 + BACK - BK.WALL_INSET_M)) < 0.3
    assert abs(x0 - (X0 + TOE)) < 1.5
    side = LineString([(X0 + TOE + 3, Y0 + S1 + BK.WALL_INSET_M), (X0 + BACK - 1, Y0 + S1 + BK.WALL_INSET_M)])
    assert P.exterior.hausdorff_distance(P.exterior) == 0 and side.distance(P.exterior) < 0.2


def test_volume_straight_down_from_the_open_face(site):
    s, true_m3, rough = site
    poly, walls = BK.square_pile(s, rough)
    v = compute_volume(s, poly, "auto", bunker=walls)
    assert v.method == "ground"
    assert v.cut_m3 == pytest.approx(true_m3, rel=0.05)
    assert v.base_max - v.base_min < 0.3                    # the floor, from the open face, not the wall tops


def test_walls_tapped_by_hand(site):
    s, true_m3, rough = site
    walls = BK.from_taps(_walls())
    poly = BK.squared(rough, walls, s.unit_m)
    assert compute_volume(s, poly, "auto", bunker=walls).cut_m3 == pytest.approx(true_m3, rel=0.05)
    with pytest.raises(ValueError):
        BK.from_taps(_walls()[:3])


def test_no_walls_no_bunker(tmp_path):
    rows = cols = 300
    ys, xs = np.mgrid[0:rows, 0:cols] * CELL
    z = 100 + np.clip(3 - np.hypot(xs - 15, ys - 15) * 0.6, 0, None)
    path = str(tmp_path / "cone.tif")
    write_geotiff(path, z.astype(np.float32), Affine(CELL, 0, X0, 0, -CELL, Y0 + 30), CRS.from_epsg(32615))
    s = Surface(path)
    try:
        ring = list(Point(X0 + 15, Y0 + 15).buffer(5.5, 32).exterior.coords)[:-1]
        assert BK.square_pile(s, ring) is None
    finally:
        s.close()


def test_kept_with_the_pile_and_used(tmp_path, site):
    from cairn.core.groundcheck import check_pile
    from cairn.core.project import Project, Stockpile
    s, true_m3, rough = site
    poly, walls = BK.square_pile(s, rough)
    p = Project(name="B")
    p.path = str(tmp_path / "B.tpm")
    p.dsm_path = s.path
    p.stockpiles = [Stockpile(id=1, name="1", polygon=poly, bunker=walls)]
    p.save()
    q = Project.load(p.path).stockpiles[0]
    assert len(q.bunker) == 4
    r = check_pile(s, q.polygon, bunker=q.bunker)
    assert r["high"] == 0                                   # on the walls: meant to be up there


def test_find_piles_squares_it(site):
    from cairn.core.detect import detect_at
    s, true_m3, _rough = site
    c = detect_at(s, X0 + 38, Y0 + 22)
    assert c.is_pile and len(c.metrics.get("bunker") or []) == 4, c.metrics.get("note")
    P = Polygon(c.polygon)
    assert P.bounds[1] > Y0 + S1 and P.bounds[3] < Y0 + S2 and P.bounds[2] < X0 + BACK
    v = compute_volume(s, c.polygon, "auto", bunker=c.metrics["bunker"])
    assert v.cut_m3 == pytest.approx(true_m3, rel=0.05)


def test_on_the_portal(tmp_path, monkeypatch, site):
    import json
    import threading
    import urllib.request
    from http.cookiejar import CookieJar

    from cairn.core.project import Project, Stockpile
    from cairn.web.server import make_server
    s, true_m3, rough = site
    folder = tmp_path / "Acme" / "Pit" / "Stockpiles" / "2026-11-26"
    folder.mkdir(parents=True)
    p = Project(name="Yard")
    p.path = str(folder / "Yard.tpm")
    p.dsm_path = s.path
    p.stockpiles = [Stockpile(id=1, name="1", polygon=rough)]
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
            r = op.open(req, timeout=300)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    try:
        assert call("/api/users", {"name": "Sam", "password": "pw1234"})[0] == 200
        sid = "Acme/Pit/Stockpiles/2026-11-26/Yard.tpm"
        st, sv = call("/api/pile", {"id": sid, "pile": 1, "bunker": "find"})
        assert st == 200, sv
        q = sv["piles"][0]
        assert len(q["bunker"]) == 4
        assert len(Project.load(p.path).stockpiles[0].bunker) == 4
        st, d = call("/api/pile", {"id": sid, "pile": 1, "bunker": _walls()[:3]})
        assert st == 400
        st, sv = call("/api/pile", {"id": sid, "pile": 1, "bunker": [list(w) for w in _walls()]})
        assert st == 200 and len(sv["piles"][0]["bunker"]) == 4
        st, sv = call("/api/pile", {"id": sid, "pile": 1, "bunker": None})
        assert st == 200 and sv["piles"][0]["bunker"] == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_on_the_desktop(tmp_path, site):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from cairn.core.project import Project, Stockpile
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage
    s, true_m3, rough = site
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    p = Project(name="B")
    p.path = str(tmp_path / "B.tpm")
    p.dsm_path = s.path
    away = [(x - 25.0, y) for x, y in rough]                                    # (another pile, out in the yard)
    p.stockpiles = [Stockpile(id=1, name="1", polygon=rough), Stockpile(id=2, name="2", polygon=away)]
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    app.processEvents()
    page.square_bunker(1)
    q = p.stockpiles[0]
    import time
    t0 = time.time()
    while (q.result is None or q.stale) and time.time() - t0 < 120:   # (worked out in the background)
        app.processEvents()
        time.sleep(0.05)
    assert len(q.bunker) == 4 and q.result.cut_m3 == pytest.approx(true_m3, rel=0.05)
    assert page.map.canvas.hidden_items.get(1)                          # its walls drawn on the map
    page.start_bunker(2)                                                # clicked by hand
    assert page.act_draw.isChecked()
    page._new_polygon(_walls())
    assert len(p.stockpiles[1].bunker) == 4 and not page.act_draw.isChecked()
    page.clear_bunker(1)
    assert q.bunker == []
    page.close()
