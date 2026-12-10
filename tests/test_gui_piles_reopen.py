"""Stockpiles done, then reopened: every tool works again. Opening another survey: nothing of the last one
(volumes, a measurement, a draft outline, a half-done drag) stays on the Stockpiles page."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
sys.path.insert(0, os.path.dirname(__file__))


def _wait(app, cond, secs=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


def _survey(tmp_path, name, dsm, polys):
    from cairn.core.project import Project, Stockpile
    p = Project(name=name)
    os.makedirs(tmp_path / name, exist_ok=True)
    p.path = str(tmp_path / name / f"{name}.tpm")
    p.dsm_path = dsm
    p.stockpiles = [Stockpile(id=i + 1, name=str(i + 1), polygon=list(poly), material="Unassigned")
                    for i, poly in enumerate(polys)]
    p.save()
    return p


def _page(state):
    from cairn.gui.page_piles import PilesPage
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    return page


def test_reopening_stockpiles_done_lets_you_edit_and_add_piles(tmp_path):
    import yard
    from cairn.core.detect import detect_at
    from cairn.core.surface import Surface
    from cairn.gui.common import AppState
    from cairn.gui.mapview import MapCanvas

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dsm, _ = yard.write(str(tmp_path))
    s = Surface(dsm)
    cand = detect_at(s, *yard.xy("P1 cone"))
    s.close()
    p = _survey(tmp_path, "Yard", dsm, [cand.polygon])
    state = AppState()
    state.set_project(p)
    page = _page(state)
    page.reload()
    assert _wait(app, lambda: p.stockpiles[0].result is not None)

    page.act_draw.setChecked(True)                    # a tool left on, a drag left half-done
    page.view3d._drag = 0
    page.btn_done.click()
    assert p.report.piles_checked == "yes"
    page.btn_done.click()                             # reopened
    assert p.report.piles_checked == "no" and not page.btn_done.isChecked()
    assert page.act_edit.isChecked() and not page.act_draw.isChecked()
    assert all(a.isEnabled() for a in (page.act_draw, page.act_detect, page.act_edit))
    assert page.map.canvas.mode == MapCanvas.MODE_NONE and page.view3d._drag is None
    assert page.view3d.editing

    page.select(1)                                    # click a pile: its toe can be dragged
    roi = page.map.canvas.edit_roi
    assert roi is not None
    before = list(p.stockpiles[0].polygon)
    h = roi.getHandles()[0]
    pos = h.pos()
    roi.movePoint(h, roi.mapToParent(pos) + type(pos)(3.0, 3.0), finish=True)
    assert _wait(app, lambda: p.stockpiles[0].polygon != before, 10)

    page.act_draw.setChecked(True)                    # and a new pile can be drawn
    x, y = yard.xy("P1 cone")
    page.map.canvas.polygonFinished.emit([(x + 40, y), (x + 50, y), (x + 50, y + 10), (x + 40, y + 10)])
    assert len(p.stockpiles) == 2
    page.close()
    p.close()


def test_opening_another_survey_shows_only_its_own_measurements(tmp_path):
    import yard
    from cairn.core.detect import detect_at
    import dataclasses
    from cairn.core.surface import Surface
    from cairn.gui.common import AppState
    from cairn.gui.mapview import MapCanvas

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dsm, _ = yard.write(str(tmp_path))
    s = Surface(dsm)
    cone = detect_at(s, *yard.xy("P1 cone")).polygon
    s.close()
    a = _survey(tmp_path, "A", dsm, [cone])
    state = AppState()
    state.set_project(a)
    page = _page(state)
    page.reload()
    assert _wait(app, lambda: a.stockpiles[0].result is not None)
    real = a.stockpiles[0].result.cut_m3
    page.select(1)
    page.act_measure.setChecked(True)                 # a measurement on the map
    c = page.map.canvas
    x, y = yard.xy("P1 cone")
    c.draw_pts = [(x, y), (x + 10, y), (x + 10, y + 10)]
    c._update_draw()
    assert c.measure_label.isVisible()

    # B: last survey's pile copied in, still carrying last survey's (wrong) numbers
    b = _survey(tmp_path, "B", dsm, [cone])
    b.stockpiles[0].result = dataclasses.replace(a.stockpiles[0].result, cut_m3=real * 5)
    b.stockpiles[0].stale = True
    b.save()
    from cairn.core.project import Project
    b = Project.load(b.path)
    state.set_project(b)
    assert page.selected is None and page._cs is None
    assert not page.act_measure.isChecked() and c.mode == MapCanvas.MODE_NONE
    assert not c.draw_pts and not c.measure_label.isVisible()
    assert page.act_edit.isChecked()
    assert page.tabs.tabText(1) == "Changes"
    # its own volume is worked out from its own surface, not the one carried over
    assert _wait(app, lambda: not b.stockpiles[0].stale)
    assert abs(b.stockpiles[0].result.cut_m3 - real) < 1e-6 * max(real, 1)
    page.close()
    a.close()
    b.close()


def test_saving_twice_is_not_taken_for_another_program(tmp_path):
    from cairn.core.project import Project
    from cairn.gui.common import AppState
    p = Project(name="S")
    p.path = str(tmp_path / "S.tpm")
    p.save()
    st = AppState()
    st.set_project(p)
    t = os.path.getmtime(p.path) + 30                 # a network share reporting a later time
    os.utime(p.path, (t, t))
    assert not st.changed_on_disk()
    q = Project.load(p.path)                          # something else really changed it
    q.name = "Changed"
    q.save()
    os.utime(p.path, (t + 30, t + 30))
    assert st.changed_on_disk()
