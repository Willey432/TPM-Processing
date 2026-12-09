"""The 3D view's mouse: left-drag turns and right-drag pans, or the other way round when the
'left-drag pans' option is on. Ctrl-drag and middle-drag always pan."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
pytest.importorskip("pyqtgraph.opengl")
from PySide6 import QtCore, QtGui  # noqa: E402

B = QtCore.Qt


class _Owner:
    def _press(self, ev): return False
    def _move(self, ev): return False
    def _release(self, ev): pass


@pytest.fixture()
def view(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from cairn.gui import toe3d
    try:
        v = toe3d._make_view_class()(_Owner())
    except Exception as exc:                      # (no OpenGL here)
        pytest.skip(f"no OpenGL: {exc}")
    calls = []
    v.orbit = lambda *a, **k: calls.append("turn")
    v.pan = lambda *a, **k: calls.append("pan")
    v.calls = calls
    yield v, toe3d.mouse_bus()
    toe3d.mouse_bus().set_left_pans(False)
    app.processEvents()


def _drag(v, button, mods=B.NoModifier):
    v.calls.clear()
    v.mousePos = QtCore.QPointF(50, 50)
    for x in (55, 60, 65):
        pt = QtCore.QPointF(x, 50)
        v.mouseMoveEvent(QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pt, pt, B.NoButton, button, mods))
    return set(v.calls)


def test_default_left_turns_right_pans(view):
    v, bus = view
    bus.set_left_pans(False)
    assert _drag(v, B.LeftButton) == {"turn"}
    assert _drag(v, B.RightButton) == {"pan"}
    assert _drag(v, B.LeftButton, B.ControlModifier) == {"pan"}
    assert _drag(v, B.MiddleButton) == {"pan"}


def test_swapped_left_pans_right_turns(view):
    v, bus = view
    changes = []
    bus.changed.connect(changes.append)
    bus.set_left_pans(True)
    assert changes == [True]
    assert _drag(v, B.LeftButton) == {"pan"}
    assert _drag(v, B.RightButton) == {"turn"}
    assert _drag(v, B.MiddleButton) == {"pan"}
    from cairn.gui.common import settings
    assert settings().value("view3d_left_pans", False, type=bool) is True     # remembered
