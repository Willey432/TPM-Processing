"""Auto-detect adds nothing until each pile found is approved: Add, Skip or Not a pile."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui  # noqa: E402
sys.path.insert(0, os.path.dirname(__file__))


def _wait(app, cond, secs=240):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


def test_auto_detect_asks_before_adding(tmp_path, monkeypatch):
    import yard
    from cairn.core.project import Project
    from cairn.gui import review_found
    from cairn.gui.common import AppState, settings
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    settings().setValue("detect_ask", False)
    dsm, _ = yard.write(str(tmp_path))
    p = Project(name="Yard")
    p.path = str(tmp_path / "Yard.tpm")
    p.dsm_path = dsm
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    seen = []

    def review(dlg):
        seen.append(len(dlg.items))
        dlg.grab().save(str(tmp_path / "review.png"))
        dlg.set_all(review_found.SKIP)
        dlg.list.setCurrentRow(0)
        dlg.decide(review_found.ADD)          # moves on to the next one
        dlg.decide(review_found.IGNORE)
        assert dlg.ok.text() == "Add 1 pile"
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(review_found.FoundPilesDialog, "exec", review)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: QtWidgets.QMessageBox.Ok)
    page.auto_detect()
    assert _wait(app, lambda: bool(seen) and len(p.stockpiles) == 1)
    assert seen[0] >= 3
    assert len(p.ignored) == 1
    assert os.path.getsize(tmp_path / "review.png") > 0
    assert _wait(app, lambda: p.stockpiles[0].result is not None and not p.stockpiles[0].stale)
    _wait(app, lambda: False, 1)
    page.close()
    p.close()


def test_nothing_added_unless_clicked():
    import numpy as np
    from cairn.gui import review_found as R

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    rgb = np.zeros((50, 50, 3), np.uint8)
    sq = lambda x: [(x, 0), (x + 10, 0), (x + 10, 10), (x, 10)]
    items = [{"polygon": sq(x), "rgb": rgb, "extent": (0, -20, 50, 30), "lines": ["Volume 1"]} for x in (0, 20)]
    d = R.FoundPilesDialog(items)
    assert d.states == [R.SKIP, R.SKIP] and d.ok.text() == "Add none"
    d.toggle(1)                         # a click on the second pile
    assert d.states == [R.SKIP, R.ADD] and d.list.currentRow() == 1
    d.toggle(1)
    assert d.states == [R.SKIP, R.SKIP]
    d.resize(900, 600)
    d.show()
    app.processEvents()
    v = d.view
    s, ox, oy = v._frame()
    hit = QtCore.QPointF(ox + 25 / 50 * v.img.width() * s, oy + 25 / 50 * v.img.height() * s)   # inside pile 2
    ev = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, hit, hit, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton,
                           QtCore.Qt.NoModifier)
    v.mousePressEvent(ev)
    assert d.states[1] == R.ADD
    d.close()


def test_cancel_stops_the_job():
    from cairn.gui.common import run_task

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    got, steps = [], []

    def job(progress):
        for i in range(200):
            steps.append(i)
            progress(i // 2)
            time.sleep(0.01)
        return "done"

    parent = QtWidgets.QWidget()
    w = run_task(parent, job, got.append, "Finding piles")
    _wait(app, lambda: len(steps) > 5, 10)
    w.cancel()
    _wait(app, lambda: w.isFinished(), 10)
    app.processEvents()
    assert w.isFinished() and len(steps) < 200 and got == []
