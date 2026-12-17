"""Editing a toe: click a point, Shift-click another, and every point between them (the shorter way round the
outline) is selected; Delete removes them all at once."""
import math
import os

import numpy as np
import pytest

from cairn.core.volumes import ring_between

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _circle(n=12, r=10.0, cx=50.0, cy=50.0):
    return [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def test_the_shorter_way_round():
    pts = _circle(12)
    assert ring_between(pts, 2, 5) == [2, 3, 4, 5]
    assert ring_between(pts, 5, 2) == [5, 4, 3, 2]
    assert ring_between(pts, 10, 1) == [10, 11, 0, 1]          # (across the start of the outline)
    assert ring_between(pts, 3, 3) == [3]
    # by length along the outline, not by the count of points: many close points one way, few far apart the other
    uneven = [(0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (5, 40), (0, 30)]
    assert ring_between(uneven, 0, 5) == [0, 1, 2, 3, 4, 5]
    assert ring_between(uneven, 5, 7) == [5, 4, 3, 2, 1, 0, 7]  # 35 m this way, 51 m the other
    assert ring_between(uneven, 6, 7) == [6, 7]


class _Ev:
    def __init__(self, mods=QtCore.Qt.NoModifier):
        self._m = mods

    def button(self):
        return QtCore.Qt.LeftButton

    def modifiers(self):
        return self._m


@pytest.fixture
def canvas():
    from cairn.gui.mapview import MapCanvas
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    c = MapCanvas()
    c.resize(500, 400)
    c.show()
    c.fit((30.0, 30.0, 70.0, 70.0))
    c.set_pile(1, _circle(12), "#ff9f1c", "1", selected=True)
    c.begin_edit(1)
    app.processEvents()
    yield c
    c.close()


def test_on_the_map_shift_click_selects_between_and_delete_removes_them(canvas):
    c = canvas
    got = []
    c.pileEdited.connect(lambda pid, pts: got.append((pid, pts)))
    hs = c.edit_roi.getHandles()
    assert len(hs) == 12
    c._handle_clicked(hs[10], _Ev())
    assert c.edit_sel == [hs[10]]
    c._handle_clicked(hs[1], _Ev(QtCore.Qt.ShiftModifier))
    assert c.edit_sel == [hs[10], hs[11], hs[0], hs[1]]          # the shorter way, across the start
    assert hs[11].pen.color().name() == "#ff3b30"                # highlighted
    assert not got
    assert c.delete_selected_points()
    assert len(got) == 1 and got[0][0] == 1 and len(got[0][1]) == 8
    left = {(round(x, 6), round(y, 6)) for x, y in got[0][1]}
    gone = {(round(x, 6), round(y, 6)) for x, y in (_circle(12)[k] for k in (10, 11, 0, 1))}
    assert not left & gone
    assert c.edit_sel == [] and len(c.edit_roi.getHandles()) == 8


def test_on_the_map_ctrl_click_adds_and_esc_clears(canvas):
    c = canvas
    hs = c.edit_roi.getHandles()
    c._handle_clicked(hs[2], _Ev())
    c._handle_clicked(hs[7], _Ev(QtCore.Qt.ControlModifier))
    assert c.edit_sel == [hs[2], hs[7]]
    c._handle_clicked(hs[2], _Ev(QtCore.Qt.ControlModifier))
    assert c.edit_sel == [hs[7]]
    c._select_points([])
    assert c.edit_sel == [] and hs[7].pen.color().name() != "#ff3b30"


def test_an_outline_keeps_three_points(canvas):
    c = canvas
    said = []
    c.editSelection.connect(said.append)
    hs = c.edit_roi.getHandles()
    c._handle_clicked(hs[0], _Ev())
    for k in range(1, 11):
        c._handle_clicked(hs[k], _Ev(QtCore.Qt.ControlModifier))
    assert not c.delete_selected_points()                        # (only one would be left)
    assert said[-1] == -1 and len(c.edit_roi.getHandles()) == 12


def test_delete_on_the_page_removes_the_points_not_the_pile(tmp_path, monkeypatch):
    from cairn.core.project import Project, Stockpile
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    p = Project(name="T")
    p.path = str(tmp_path / "T.tpm")
    p.stockpiles = [Stockpile(id=1, name="1", polygon=_circle(12))]
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1000, 700)
    page.show()
    page.reload()
    app.processEvents()
    page.select(1)
    app.processEvents()
    c = page.map.canvas
    assert c.edit_roi is not None
    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: asked.append(a) or
                        QtWidgets.QMessageBox.No)
    hs = c.edit_roi.getHandles()
    c._handle_clicked(hs[3], _Ev())
    c._handle_clicked(hs[5], _Ev(QtCore.Qt.ShiftModifier))
    page._delete_key()
    assert not asked and len(p.stockpiles) == 1
    assert len(p.stockpiles[0].polygon) == 9 and p.stockpiles[0].stale
    page._delete_key()                                           # nothing selected: the pile (asked first)
    assert asked and len(p.stockpiles) == 1
    page.close()


def test_in_3d_shift_click_selects_between_and_delete_removes_them(monkeypatch):
    from cairn.gui.toe3d import SiteView3D
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    v = SiteView3D()
    monkeypatch.setattr(v, "_draw_selected", lambda: None)       # (no OpenGL needed for the selection)
    v.editing, v.selected = True, 1
    v.edit_pts = np.array(_circle(12), float)
    got = []
    v.pileEdited.connect(lambda pid, pts: got.append(pts))

    def click(i, mods=QtCore.Qt.NoModifier):                      # a press and release on point i, not moved
        v._drag, v._moved, v._mods = i, False, mods
        v._release(None)

    click(4)
    click(8, QtCore.Qt.ShiftModifier)
    assert v._sel == [4, 5, 6, 7, 8]
    click(2, QtCore.Qt.ControlModifier)
    assert sorted(v._sel) == [2, 4, 5, 6, 7, 8]
    assert v.delete_selected_points()
    assert len(got) == 1 and len(got[0]) == 6 and v._sel == []
    v.edit_pts = np.array(_circle(4), float)
    click(0)
    click(2, QtCore.Qt.ShiftModifier)
    assert not v.delete_selected_points()                        # (an outline keeps three points)


def test_with_the_mouse_and_the_delete_key(tmp_path):
    """Clicked for real: a click on a toe point selects it (it is not taken for a click on the ground beside the
    pile, which would take the toe out there), Shift-click selects to another, the Delete key removes them."""
    from PySide6 import QtTest
    from cairn.core.project import Project, Stockpile
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    p = Project(name="T")
    p.path = str(tmp_path / "T.tpm")
    p.stockpiles = [Stockpile(id=1, name="1", polygon=_circle(12))]
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    app.processEvents()
    page.select(1)
    c = page.map.canvas
    c.fit((35.0, 35.0, 65.0, 65.0))
    for _ in range(10):
        app.processEvents()
    hs = c.edit_roi.getHandles()
    at = lambda h: c.mapFromScene(h.scenePos())                   # noqa: E731
    QtTest.QTest.mouseClick(c.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, at(hs[3]))
    QtTest.QTest.mouseClick(c.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.ShiftModifier, at(hs[6]))
    app.processEvents()
    assert [hs.index(h) for h in c.edit_sel] == [3, 4, 5, 6]
    assert len(p.stockpiles[0].polygon) == 12                    # (no toe taken out by the clicks)
    QtTest.QTest.keyClick(c, QtCore.Qt.Key_Delete)
    app.processEvents()
    assert len(p.stockpiles) == 1 and len(p.stockpiles[0].polygon) == 8
    page.close()
