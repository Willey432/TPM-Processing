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


def test_pick_an_outline_when_in_doubt(tmp_path, monkeypatch):
    import yard
    from cairn.core.project import Project
    from cairn.gui import outline_choice
    from cairn.gui.common import AppState, settings
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    settings().setValue("detect_ask", True)
    settings().setValue("detect_confirm", False)           # only when in doubt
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

    def fake_exec(dlg):
        shown.append(len(dlg.cards))
        dlg.grab().save(str(tmp_path / "dialog.png"))
        dlg.pick(1)                                           # not the suggested one
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(outline_choice.OutlineChoiceDialog, "exec", fake_exec)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)

    # the lumpy pile: two humps that may be one pile or two -> asked; the smaller one is picked
    page.detect_at(*yard.xy((99, 40)))
    assert _wait(app, lambda: len(p.stockpiles) == 1)
    assert shown and shown[0] >= 2
    assert os.path.getsize(tmp_path / "dialog.png") > 0
    assert yard.iou(p.stockpiles[0].polygon, yard.truth("P3 lumpy")) < 0.75     # only one of the humps

    # a plain cone: no doubt, no question
    page.detect_at(*yard.xy("P1 cone"))
    assert _wait(app, lambda: len(p.stockpiles) == 2)
    assert len(shown) == 1
    page.close()
    p.close()


def test_confirm_each_click_and_not_a_pile(tmp_path, monkeypatch):
    """With 'show me the outline after each click', even a clear pile is shown; Not a pile leaves it
    out, remembers the spot, and a box search over it then leaves it out too."""
    import yard
    from shapely.geometry import box
    from cairn.core.project import Project
    from cairn.gui import outline_choice
    from cairn.gui.common import AppState, settings
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    settings().setValue("detect_ask", True)
    settings().setValue("detect_confirm", True)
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

    def say_not_a_pile(dlg):
        shown.append((dlg.windowTitle(), len(dlg.cards)))
        dlg._not_a_pile()
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(outline_choice.OutlineChoiceDialog, "exec", say_not_a_pile)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: QtWidgets.QMessageBox.Ok)
    page.detect_at(*yard.xy("P1 cone"))
    assert _wait(app, lambda: bool(shown) and page._detect_job is not None and not page._detect_job.isRunning())
    app.processEvents()
    assert shown[0] == ("Is this the pile?", 1)
    assert p.stockpiles == [] and len(p.ignored) == 1

    # a box over the cone: it is not offered again; nothing is asked and nothing added
    x, y = yard.xy("P1 cone")
    n = len(shown)
    page.detect_area(list(box(x - 10, y - 10, x + 10, y + 10).exterior.coords))
    assert _wait(app, lambda: page._detect_job is not None and not page._detect_job.isRunning())
    for _ in range(20):
        app.processEvents()
    assert len(shown) == n and p.stockpiles == []

    page._forget_ignored()
    assert p.ignored == []
    page.close()
    p.close()
