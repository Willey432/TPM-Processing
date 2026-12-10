"""Choosing a pile's base (median or mode of the toe's ground points among the choices) and growing a toe out
by clicking the ground just outside the pile."""
import os
import sys
import time

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(__file__))


def test_mode_is_where_most_toe_points_sit():
    from cairn.core.volumes import toe_mode
    rng = np.random.default_rng(1)
    z = np.r_[100.0 + rng.normal(0, 0.004, 300), rng.uniform(100.3, 103.0, 120)]   # pad + stones and spill on it
    assert abs(toe_mode(z) - 100.0) < 0.01
    assert abs(np.median(z) - 100.0) > abs(toe_mode(z) - 100.0)
    assert toe_mode([5.0, 6.0]) == 5.5                                             # too few: the median
    assert abs(toe_mode(z * 3.28084, unit_m=0.3048) - 328.084) < 0.05               # feet


def test_median_and_mode_bases_are_level(tmp_path):
    import yard
    from cairn.core.detect import detect_at
    from cairn.core.surface import Surface
    from cairn.core.volumes import BASE_METHOD_SHORT, METHOD_DESCRIPTIONS, compute_volume
    dsm, _ = yard.write(str(tmp_path))
    s = Surface(dsm)
    try:
        poly = detect_at(s, *yard.xy("P1 cone")).polygon
        vols = {}
        for m in ("median", "mode", "plane"):
            r = compute_volume(s, poly, m)
            assert r.method == m and r.cut_m3 > 0
            vols[m] = r.cut_m3
            if m != "plane":
                assert r.base_min == pytest.approx(r.base_max)
            # the yard slopes (about a metre across this pile's toe): a level base is flagged
            if m != "plane":
                assert any("level base" in w for w in r.warnings)
        assert vols["median"] == pytest.approx(vols["plane"], rel=0.15)
        assert vols["plane"] < vols["mode"] < 1.3 * vols["plane"]        # mode: the low side, where most points are
    finally:
        s.close()
    assert "median" in METHOD_DESCRIPTIONS and BASE_METHOD_SHORT["mode"] == "Mode toe"


def test_extend_outline_grows_the_toe_to_the_click():
    from shapely.geometry import Point, Polygon
    from cairn.core.volumes import extend_outline, extend_reach
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    out = extend_outline(sq, (5, -3))
    assert out is not None and len(out) == 5 and (5.0, -3.0) in out
    assert out.index((5.0, -3.0)) == 1                  # between the two corners it is nearest
    poly = Polygon(out)
    assert poly.is_valid and poly.area == pytest.approx(115.0) and poly.covers(Point(5, -3))
    out2 = extend_outline(out, (12, 5))                 # keep clicking around it
    assert Polygon(out2).area > poly.area and len(out2) == 6
    assert extend_outline(sq, (5, 5)) is None           # inside already
    assert extend_outline(sq, (5, -40), reach=extend_reach(sq)) is None     # far away: not this pile
    assert extend_reach(sq, 0.3048) == pytest.approx(10 / 0.3048)


def _wait(app, cond, secs=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


@pytest.fixture
def page(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    import yard
    from cairn.core.detect import detect_at
    from cairn.core.project import Project, Stockpile
    from cairn.core.surface import Surface
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dsm, _ = yard.write(str(tmp_path))
    s = Surface(dsm)
    polys = [detect_at(s, *yard.xy(n)).polygon for n in ("P1 cone", "P4 windrow")]
    s.close()
    p = Project(name="Yard")
    p.path = str(tmp_path / "Yard.tpm")
    p.dsm_path = dsm
    p.stockpiles = [Stockpile(id=i + 1, name=str(i + 1), polygon=list(q), material="Unassigned")
                    for i, q in enumerate(polys)]
    st = AppState()
    st.set_project(p)
    pg = PilesPage(st)
    pg.resize(1300, 850)
    pg.show()
    pg.reload()
    assert _wait(app, lambda: all(q.result is not None for q in p.stockpiles))
    yield app, pg, p
    pg.close()
    p.close()


def test_base_dropdown_offers_median_and_mode(page):
    app, pg, p = page
    pg.select(1)
    assert pg.method_row.isVisible() and pg.f_method.isEnabled()
    keys = [pg.f_method.itemData(i) for i in range(pg.f_method.count())]
    assert keys[:3] == ["auto", "median", "mode"]
    pg.f_method.setCurrentIndex(keys.index("mode"))
    pile = p.pile(1)
    assert pile.base_method == "mode"
    assert _wait(app, lambda: not pile.stale and pile.result.method == "mode")
    assert "level at" in pg.f_base.text().lower() and "ground points" in pg.f_base.text()
    assert not pg.f_elev.isVisible()
    pg.f_method.setCurrentIndex(keys.index("fixed"))
    assert pg.f_elev.isVisible()
    pg.f_method.setCurrentIndex(keys.index("median"))
    pg.btn_base_all.click()                                 # every pile the same way
    assert all(q.base_method == "median" for q in p.stockpiles)
    assert _wait(app, lambda: all(not q.stale and q.result.method == "median" for q in p.stockpiles))
    assert pg._base_for_new() == "median"                   # and new piles follow


def test_clicking_just_outside_a_pile_takes_its_toe_out(page):
    from PySide6 import QtCore, QtTest
    from shapely.geometry import Point, Polygon
    app, pg, p = page
    pg.select(1)
    pile = p.pile(1)
    poly = Polygon(pile.polygon)
    cx, cy = poly.centroid.x, poly.centroid.y
    x0, y0, x1, y1 = poly.bounds
    target = (cx, y0 - 1.5)                                  # just below the toe
    assert not poly.covers(Point(target))
    c = pg.map.canvas
    c.fit((x0 - 10, y0 - 10, x1 + 10, y1 + 10))
    app.processEvents()
    sp = c.vb.mapViewToScene(QtCore.QPointF(*target))
    QtTest.QTest.mouseClick(c.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, c.mapFromScene(sp))
    assert _wait(app, lambda: Polygon(p.pile(1).polygon).area > poly.area, 5)
    grown = Polygon(p.pile(1).polygon)
    assert grown.buffer(0.3).covers(Point(target)) and grown.is_valid
    assert pg.selected == 1 and c.edit_roi is not None and c.edit_id == 1
    assert _wait(app, lambda: not p.pile(1).stale)           # its volume is worked out again
    # far away from every pile: nothing changes
    before = list(p.pile(1).polygon)
    pg.extend_toe(x1 + 500, y1 + 500)
    assert p.pile(1).polygon == before
    # with another tool on, a click is that tool's
    pg.act_measure.setChecked(True)
    pg.extend_toe(cx, y0 - 3)
    assert p.pile(1).polygon == before
