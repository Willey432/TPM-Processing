"""Click a pile, drag its toe: editing is on whenever no other tool is, and a detected outline (hundreds of
points, one per ground cell) is given few enough handles to grab, with its shape kept."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
sys.path.insert(0, os.path.dirname(__file__))


def test_edit_points_keep_the_shape():
    import math
    from shapely.geometry import Polygon
    from cairn.core.volumes import edit_points
    ring = [(10 * math.cos(a / 400 * 2 * math.pi) + 0.02 * (k % 3), 10 * math.sin(a / 400 * 2 * math.pi))
            for k, a in enumerate(range(400))]
    pts = edit_points(ring)
    assert 8 <= len(pts) <= 60
    assert abs(Polygon(pts).area - Polygon(ring).area) / Polygon(ring).area < 0.01
    square = [(0, 0), (1, 0), (1, 1), (0, 1)]
    assert edit_points(square) == [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]


def _wait(app, cond, secs=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


def test_click_a_pile_and_drag_its_toe(tmp_path, monkeypatch):
    import yard
    from cairn.core.detect import detect_at
    from cairn.core.project import Project, Stockpile
    from cairn.core.surface import Surface
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dsm, _ = yard.write(str(tmp_path))
    s = Surface(dsm)
    cand = detect_at(s, *yard.xy("P1 cone"))
    s.close()
    assert len(cand.polygon) > 100                    # a detected outline: far too many points to drag
    p = Project(name="Yard")
    p.path = str(tmp_path / "Yard.tpm")
    p.dsm_path = dsm
    p.stockpiles = [Stockpile(id=1, name="1", polygon=list(cand.polygon), material="Unassigned")]
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    app.processEvents()
    assert page.act_edit.isChecked()                  # no extra step
    page.select(1)
    roi = page.map.canvas.edit_roi
    assert roi is not None and 8 <= len(roi.getHandles()) <= 60
    before = list(p.stockpiles[0].polygon)
    h = roi.getHandles()[0]
    pos = h.pos()
    roi.movePoint(h, roi.mapToParent(pos) + type(pos)(3.0, 3.0), finish=True)
    assert _wait(app, lambda: p.stockpiles[0].polygon != before, 10)
    assert len(p.stockpiles[0].polygon) == len(roi.getHandles())
    # another tool, then back: editing comes back on by itself
    page.act_draw.setChecked(True)
    assert not page.act_edit.isChecked()
    page.act_draw.setChecked(False)
    assert _wait(app, lambda: page.act_edit.isChecked(), 5)
    page.close()
    p.close()
