"""In the review of piles found by a box, a pile's toe can be fixed before it is added: drag its points,
click the ground just outside it to take the toe out, right-click a point to remove it. The toe added is
the one edited."""
import os
import sys
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtTest  # noqa: E402
sys.path.insert(0, os.path.dirname(__file__))


def _wait(app, cond, secs=120):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


def _pt(v, x, y):
    return v._to_view(x, y).toPoint()


def test_dragging_extending_and_removing_toe_points_in_the_review():
    from shapely.geometry import Polygon
    from cairn.gui import review_found as R

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    rgb = np.full((60, 60, 3), 90, np.uint8)
    sq = lambda x: [(x, 0.0), (x + 10, 0.0), (x + 10, 10.0), (x, 10.0)]
    items = [{"polygon": sq(x), "rgb": rgb, "extent": (-10, -20, 50, 40), "lines": ["Volume 1"]} for x in (0, 25)]
    measured = []
    d = R.FoundPilesDialog(items, measure=lambda poly: measured.append(poly) or [f"Area {Polygon(poly).area:.0f}"])
    d.resize(1000, 650)
    d.show()
    app.processEvents()
    v = d.view
    assert d.list.currentRow() == 0 and len(v.handles) == 4

    # drag the corner at (10, 10) out to (14, 14)
    QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, _pt(v, 10, 10))
    QtTest.QTest.mouseMove(v, _pt(v, 12, 12))
    QtTest.QTest.mouseMove(v, _pt(v, 14, 14))
    QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, _pt(v, 14, 14))
    app.processEvents()
    assert d.edited == {0} and d.states[0] == R.ADD          # an edited pile is added
    corner = max(d.polygons[0], key=lambda q: q[0] + q[1])
    assert abs(corner[0] - 14) < 0.5 and abs(corner[1] - 14) < 0.5
    assert measured and "Area" in d.info.text() and "Toe edited here" in d.info.text()
    assert d.ok.text() == "Add 1 pile"
    a1 = Polygon(d.polygons[0]).area

    # a click on the ground just below the pile takes its toe out to there
    QtTest.QTest.mouseClick(v, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, _pt(v, 5, -4))
    app.processEvents()
    assert len(d.polygons[0]) == 5 and Polygon(d.polygons[0]).area > a1
    assert d.states[0] == R.ADD                               # (not toggled off)

    # right-click a point to take it out
    QtTest.QTest.mouseClick(v, QtCore.Qt.RightButton, QtCore.Qt.NoModifier, _pt(v, *d.polygons[0][1]))
    app.processEvents()
    assert len(d.polygons[0]) == 4

    # the other pile is untouched; undo puts this one back
    assert d.polygons[1] == items[1]["polygon"] and 1 not in d.edited
    d.reset_outline()
    assert d.edited == set() and d.polygons[0] == sq(0) and len(v.handles) == 4
    assert d.info.text().endswith("Volume 1")
    d.close()


def test_the_edited_toe_is_the_one_added(tmp_path, monkeypatch):
    import yard
    from shapely.geometry import Point, Polygon, box
    from cairn.core.project import Project
    from cairn.gui import review_found as R
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dsm, _ = yard.write(str(tmp_path))
    p = Project(name="Yard")
    p.path = str(tmp_path / "Yard.tpm")
    p.dsm_path = dsm
    state = AppState()
    state.set_project(p)
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    x, y = yard.xy("P1 cone")
    got = {}

    def review(dlg):
        i = next(k for k, it in enumerate(dlg.items) if Polygon(it["polygon"]).contains(Point(x, y)))
        dlg.list.setCurrentRow(i)
        ring = dlg.handles[i]
        far = max(ring, key=lambda q: q[1])                    # take the toe out 3 m past its north side
        from cairn.core.volumes import extend_outline
        pts = extend_outline(ring, (far[0], far[1] + 3.0))
        dlg.view.handles = pts
        dlg.view._emit_edit()
        got["poly"] = list(dlg.polygons[i])
        assert dlg.states[i] == R.ADD and dlg.edited == {i}
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(R.FoundPilesDialog, "exec", review)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: QtWidgets.QMessageBox.Ok)
    page.detect_area(list(box(x - 16, y - 16, x + 16, y + 16).exterior.coords))
    assert _wait(app, lambda: "poly" in got and len(p.stockpiles) == 1)
    added = Polygon(p.stockpiles[0].polygon)
    assert added.symmetric_difference(Polygon(got["poly"])).area < 0.02 * added.area
    assert _wait(app, lambda: p.stockpiles[0].result is not None and not p.stockpiles[0].stale)
    page.close()
    p.close()
