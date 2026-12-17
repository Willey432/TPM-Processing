"""Two bunkers side by side: a pile in one, the next one filled almost to the top of the wall between them.
The search must not take them for one pile across the wall (and so miss the lower one)."""
import numpy as np
import pytest
from affine import Affine
from rasterio.crs import CRS
from shapely.geometry import Polygon, box

from cairn.core.detect import detect_at, detect_in_area
from cairn.core.surface import Surface, write_geotiff, write_rgb_geotiff

CELL = 0.05
X0, Y0 = 600000.0, 3400000.0
W, H = 70.0, 60.0
WALL_X = 40.0


def _site(tmp_path):
    rows, cols = int(H / CELL), int(W / CELL)
    ys, xs = np.mgrid[0:rows, 0:cols] * CELL
    ys = H - ys
    floor = 100.0 + 0.004 * xs
    # the pile: heaped against the wall, 3.4 m tall, its sides at about 30 degrees out to a toe 12 m from it
    d = np.maximum(WALL_X - xs, 0)
    inside_y = np.clip(np.minimum(ys - 12, 48 - ys), 0, None)
    pile = np.minimum(3.4, np.minimum((12.0 - d) * 0.6, inside_y * 0.6))
    pile = np.where(xs < WALL_X, np.clip(pile, 0, None), 0)
    # the next bunker: filled up from the wall's foot on its far side, higher away from it (a 7 m heap),
    # close to the wall's top towards the south, where no face of the wall can be seen
    near = np.clip(2.4 + 0.8 * (1 - (ys - 8) / 44), 2.4, 3.2)
    other = np.where((xs > WALL_X + 0.15) & (ys > 6) & (ys < 54), near + 0.25 * (xs - WALL_X), 0)
    other = np.minimum(other, 7.0)
    wall = (np.abs(xs - WALL_X) <= 0.125) & (ys > 8) & (ys < 52)
    z = floor + pile + other
    z = np.where(wall, floor + 3.5, z)
    z = z + np.random.default_rng(3).normal(0, 0.004, z.shape)
    rgb = np.empty(z.shape + (3,), np.uint8)
    rgb[:] = (170, 165, 155)
    rgb[pile > 0.05] = (85, 85, 88)
    rgb[other > 0.05] = (190, 186, 178)
    tr = Affine(CELL, 0, X0, 0, -CELL, Y0 + H)
    crs = CRS.from_epsg(32615)
    dsm, ortho = str(tmp_path / "bunkers.tif"), str(tmp_path / "bunkers_rgb.tif")
    write_geotiff(dsm, z.astype(np.float32), tr, crs)
    write_rgb_geotiff(ortho, rgb, tr, crs)
    truth = Polygon([(X0 + WALL_X - 12, Y0 + 12), (X0 + WALL_X, Y0 + 12), (X0 + WALL_X, Y0 + 48),
                     (X0 + WALL_X - 12, Y0 + 48)])
    return dsm, ortho, truth


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    dsm, ortho, truth = _site(tmp_path_factory.mktemp("bunkers"))
    s = Surface(dsm)
    yield s, ortho, truth
    s.close()


def _check(c, truth):
    assert c is not None and c.kind == "pile", c and c.reason
    p = Polygon(c.polygon).buffer(0)
    # (where the next bunker is filled to just below the wall's top, a sliver of it may be taken in)
    assert p.bounds[2] <= X0 + WALL_X + 1.0, "it ran on over the wall into the next bunker"
    iou = p.intersection(truth).area / p.union(truth).area
    assert iou > 0.75, iou


def test_box_round_the_lower_pile_finds_it(site):
    s, ortho, truth = site
    area = list(box(*truth.buffer(3).bounds).exterior.coords)[:-1]
    found = [c for c in detect_in_area(s, area, ortho) if c.kind == "pile"]
    assert found, "nothing found in the box"
    _check(max(found, key=lambda c: Polygon(c.polygon).intersection(truth).area), truth)


def test_click_stays_in_its_bunker(site):
    s, ortho, truth = site
    c = truth.centroid
    _check(detect_at(s, c.x, c.y, ortho), truth)


def test_portal_offers_it_for_a_pile_outlined_roughly(tmp_path, monkeypatch):
    """A rough box already drawn round the pile: the search offers its outline in place of the box."""
    import json
    import threading
    import urllib.request
    from http.cookiejar import CookieJar

    from cairn.core.project import Project, Stockpile
    from cairn.web.server import make_server
    folder = tmp_path / "Acme" / "Pit" / "Stockpiles" / "2026-11-26"
    folder.mkdir(parents=True)
    dsm, ortho, truth = _site(folder)
    rough = [list(xy) for xy in box(*truth.buffer(2.5).bounds).exterior.coords[:-1]]
    p = Project(name="Yard")
    p.path = str(folder / "Yard.tpm")
    p.dsm_path, p.ortho_path = dsm, ortho
    p.stockpiles = [Stockpile(id=1, name="17", polygon=[tuple(xy) for xy in rough])]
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
        st, d = call("/api/detect", {"id": sid, "area": [list(xy) for xy in box(*truth.buffer(4).bounds).exterior.coords[:-1]]})
        assert st == 200
        mine = [f for f in d["found"] if f.get("replaces") == 1]
        assert len(mine) == 1 and mine[0]["replaces_name"] == "17"
        st, sv = call("/api/piles/add", {"id": sid, "polygons": [], "replace": [[1, mine[0]["polygon"]]]})
        assert st == 200 and len(sv["piles"]) == 1
        q = Polygon(Project.load(p.path).stockpiles[0].polygon)
        assert q.intersection(truth).area / q.union(truth).area > 0.75
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_wider_look_does_not_join_it_across_the_wall(site):
    """Clicked on a pile, a second look in a wider window (on coarser cells, where a thin wall is lost) may join
    it to a taller pile in the next bunker: where the finer look saw a wall between them, it keeps them apart.
    (Huntsville pile 17: clicked, it was joined to the taller pile across its bunker's wall.)"""
    import dataclasses
    from cairn.core import detect as D
    s, _ortho, truth = site
    c = truth.centroid
    b = (c.x - 25, c.y - 30, c.x + 35, c.y + 30)
    seg = D._segment(s, b, 0.2, D.CLICK_TOE_M, D.CLICK_MIN_HEIGHT_M)
    root = D._groups(seg)
    gid = int(root[seg.lab[D._seed(seg, c.x, c.y, D.CLICK_MIN_HEIGHT_M)]])
    other = int(root[seg.lab[seg.rc(c.x + 14, c.y)]])
    assert other != gid
    joined = np.where(root == other, gid, root)              # (what the wider look found: both as one)
    pairs = {k: v for k, v in seg.walled.items() if {int(root[k[0]]), int(root[k[1]])} == {gid, other}}
    assert pairs
    seen = dataclasses.replace(seg, walled={k: (float(t), t) for k, (_o, t) in pairs.items()})
    unseen = dataclasses.replace(seg, walled={k: (0.0, t) for k, (_o, t) in pairs.items()})
    assert D._across_wall(seen, root, gid, seg, joined, gid)          # a wall between them: kept apart
    assert not D._across_wall(unseen, root, gid, seg, joined, gid)    # no wall seen: the wider look stands
    assert not D._across_wall(seen, root, gid, seg, root, gid)        # (the pile alone: nothing across)
