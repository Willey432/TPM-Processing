"""The map's Detect tool: a click asks for the pile there, a drag asks for every pile in a box,
Ctrl-drag still pans and Esc leaves the tool."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402


@pytest.fixture(scope="module")
def canvas():
    from cairn.gui.mapview import MapCanvas
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    c = MapCanvas()
    c.resize(500, 400)
    c.show()
    c.fit((0.0, 0.0, 100.0, 100.0))
    for _ in range(5):
        app.processEvents()
    yield c
    c.close()


def _pos(c, x, y):
    return c.data_to_widget(x, y)


def _drag(c, a, b, mods=QtCore.Qt.NoModifier):
    app = QtWidgets.QApplication.instance()
    vp = c.viewport()
    QTest.mousePress(vp, QtCore.Qt.LeftButton, mods, a, 600)      # (not a double-click)
    for i in range(1, 9):
        pt = QtCore.QPointF(a + (b - a) * (i / 8))
        app.sendEvent(vp, QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pt, vp.mapToGlobal(pt), QtCore.Qt.NoButton,
                                            QtCore.Qt.LeftButton, mods))
        QTest.qWait(25)                       # (pyqtgraph drops mouse moves closer together than ~10 ms)
    QTest.mouseRelease(vp, QtCore.Qt.LeftButton, mods, b)
    app.processEvents()


def test_click_and_box(canvas):
    c = canvas
    clicks, boxes, ended = [], [], []
    c.detectAt.connect(lambda x, y: clicks.append((x, y)))
    c.areaSelected.connect(boxes.append)
    c.toolEnded.connect(lambda: ended.append(True))
    c.set_mode(c.MODE_DETECT)

    QTest.mouseClick(c.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, _pos(c, 50, 50))
    QtWidgets.QApplication.instance().processEvents()
    assert len(clicks) == 1
    assert abs(clicks[0][0] - 50) < 2 and abs(clicks[0][1] - 50) < 2

    _drag(c, _pos(c, 20, 30), _pos(c, 60, 70))
    assert len(boxes) == 1 and len(boxes[0]) == 4
    xs = [p[0] for p in boxes[0]]
    ys = [p[1] for p in boxes[0]]
    assert abs(min(xs) - 20) < 2 and abs(max(xs) - 60) < 2
    assert abs(min(ys) - 30) < 2 and abs(max(ys) - 70) < 2
    assert not c.box_item.isVisible()

    before = c.vb.viewRange()
    _drag(c, _pos(c, 20, 30), _pos(c, 40, 50), QtCore.Qt.ControlModifier)    # Ctrl-drag pans
    assert len(boxes) == 1
    assert c.vb.viewRange() != before

    c.setFocus()
    QTest.keyClick(c, QtCore.Qt.Key_Escape)
    assert ended and c.mode == c.MODE_NONE


def test_other_tools_are_untouched(canvas):
    c = canvas
    boxes = []
    c.areaSelected.connect(boxes.append)
    c.set_mode(c.MODE_NONE)
    before = c.vb.viewRange()
    _drag(c, _pos(c, 50, 50), _pos(c, 70, 60))               # a plain drag pans the map
    assert boxes == []
    assert c.vb.viewRange() != before


def test_turned_map(canvas):
    """With the map turned, clicks, boxes and the cursor still give map (CRS) coordinates, and
    north up puts it back."""
    c = canvas
    app = QtWidgets.QApplication.instance()
    c.set_mode(c.MODE_NONE)
    c.fit((0.0, 0.0, 100.0, 100.0))
    before = (_pos(c, 20, 30), _pos(c, 80, 30))
    turns = []
    c.rotated.connect(turns.append)
    c.set_rotation(90)
    app.processEvents()
    assert turns == [90.0] and c.rotation == 90.0
    a, b = _pos(c, 20, 30), _pos(c, 80, 30)
    assert (a, b) != before
    # turned 90 deg clockwise: east now points down the screen
    assert abs(a.x() - b.x()) < 3 and b.y() - a.y() > 50
    assert not c.north.isHidden()

    clicks, boxes = [], []
    c.detectAt.connect(lambda x, y: clicks.append((x, y)))
    c.areaSelected.connect(boxes.append)
    c.set_mode(c.MODE_DETECT)
    QTest.mouseClick(c.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, _pos(c, 40, 60))
    app.processEvents()
    assert abs(clicks[-1][0] - 40) < 2 and abs(clicks[-1][1] - 60) < 2
    _drag(c, _pos(c, 20, 30), _pos(c, 60, 70))
    xs = [p[0] for p in boxes[-1]]
    ys = [p[1] for p in boxes[-1]]
    assert abs(min(xs) - 20) < 2 and abs(max(xs) - 60) < 2
    assert abs(min(ys) - 30) < 2 and abs(max(ys) - 70) < 2

    c.set_rotation(30)
    _drag(c, _pos(c, 20, 30), _pos(c, 60, 70))     # a box square to the screen is turned on the map
    from shapely.geometry import Polygon
    poly = Polygon(boxes[-1])
    assert poly.is_valid and len(boxes[-1]) == 4
    assert not any(abs(p[0] - 20) < 2 and abs(p[1] - 70) < 2 for p in boxes[-1])   # (not square to north)
    assert any(abs(p[0] - 20) < 2 and abs(p[1] - 30) < 2 for p in boxes[-1])
    assert any(abs(p[0] - 60) < 2 and abs(p[1] - 70) < 2 for p in boxes[-1])

    c.set_mode(c.MODE_NONE)
    c.fit((0.0, 0.0, 100.0, 100.0))                  # fitting a turned map keeps the area in view
    for x, y in ((0, 0), (100, 0), (0, 100), (100, 100)):
        q = _pos(c, x, y)
        assert c.viewport().rect().adjusted(-2, -2, 2, 2).contains(q), (x, y, q)

    c.setFocus()
    QTest.keyClick(c, QtCore.Qt.Key_BracketRight)
    assert c.rotation == 45.0
    QTest.mouseClick(c.north, QtCore.Qt.LeftButton)
    assert c.rotation == 0.0 and c.north.isHidden()
    assert _pos(c, 20, 30).x() < _pos(c, 80, 30).x()


def test_visible_bounds_cover_the_view(canvas):
    """The area saved as a sample is what the map shows, turned or not."""
    c = canvas
    app = QtWidgets.QApplication.instance()
    for deg in (0, 30):
        c.set_rotation(deg)
        c.fit((20.0, 20.0, 60.0, 60.0))
        app.processEvents()
        x0, y0, x1, y1 = c.visible_bounds()
        assert x0 < 20 and y0 < 20 and x1 > 60 and y1 > 60
        assert x1 - x0 < 200 and y1 - y0 < 200
    c.set_rotation(0)
