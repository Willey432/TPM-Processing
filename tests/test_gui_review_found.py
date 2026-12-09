"""Auto-detect adds nothing until each pile found is approved: Add, Skip or Not a pile."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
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
