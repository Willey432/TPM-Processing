"""When a click leaves a doubt about a pile's outline, the possible outlines are shown and the one
picked is the one added; a clear pile is added straight away."""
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


def test_detect_takes_the_best_outline_without_asking(tmp_path, monkeypatch):
    """A click on a pile adds its best outline straight away, even where the ground could be read more
    than one way: no window to pick an outline."""
    import yard
    from cairn.core.project import Project
    from cairn.gui import outline_choice
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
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
    shown = []
    monkeypatch.setattr(outline_choice.OutlineChoiceDialog, "exec", lambda dlg: shown.append(1) or 0)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)

    page.detect_at(*yard.xy((99, 40)))          # the lumpy pile: two humps that may be one pile or two
    assert _wait(app, lambda: len(p.stockpiles) == 1)
    page.detect_at(*yard.xy("P1 cone"))
    assert _wait(app, lambda: len(p.stockpiles) == 2)
    assert shown == []
    assert yard.iou(p.stockpiles[1].polygon, yard.truth("P1 cone")) > 0.6
    page.close()
    p.close()


def test_spots_marked_not_a_pile_are_left_out(tmp_path, monkeypatch):
    """A spot marked Not a pile (in the review of found piles) is left out of a box search, until forgotten."""
    import yard
    from shapely.geometry import box
    from cairn.core.project import Project
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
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
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: QtWidgets.QMessageBox.Ok)
    x, y = yard.xy("P1 cone")
    page._ignore(list(box(x - 8, y - 8, x + 8, y + 8).exterior.coords))
    page.detect_area(list(box(x - 10, y - 10, x + 10, y + 10).exterior.coords))
    assert _wait(app, lambda: page._detect_job is not None and not page._detect_job.isRunning())
    for _ in range(20):
        app.processEvents()
    assert p.stockpiles == []
    page._forget_ignored()
    assert p.ignored == []
    page.close()
    p.close()
