"""Every page fits a small window (1000 x 620, e.g. a 1920 x 1080 laptop at 150 % with the window not
maximised) without anything being drawn over anything else: the pages ask for little enough room, and if
the window is smaller still the page scrolls instead of squeezing its widgets on top of each other."""
import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))


def test_every_page_fits_a_small_window(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6 import QtCore
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from cairn.gui.common import apply_theme
    from cairn.gui.main_window import MainWindow
    from months_scene import make
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    apply_theme(app)
    paths = make(str(tmp_path / "Surveys"))
    w = MainWindow()
    w.show()
    w.load(paths[-1])
    w.resize(1000, 620)
    for _ in range(20):
        app.processEvents()
        QtCore.QThread.msleep(10)
    assert w.minimumSizeHint().width() < 700          # the window itself never forces a big size
    for key, page in w.pages.items():
        w.show_page(key)
        for _ in range(5):
            app.processEvents()
        frame = page.parentWidget().parentWidget()
        assert isinstance(frame, QtWidgets.QScrollArea), key
        assert frame.horizontalScrollBar().maximum() == 0, f"{key} needs {page.minimumSizeHint().width()} px"
        assert frame.verticalScrollBar().maximum() == 0, f"{key} needs {page.minimumSizeHint().height()} px tall"
    w.resize(600, 400)                                # smaller than a page needs: it scrolls, nothing overlaps
    w.show_page("process")
    for _ in range(10):
        app.processEvents()
    page = w.pages["process"]
    frame = page.parentWidget().parentWidget()
    assert page.width() >= page.minimumSizeHint().width() and frame.horizontalScrollBar().maximum() > 0
    w.state.dirty = False
    w.close()
