"""The Month to month page finds the site's surveys and loads two of them for the split view."""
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


def test_month_to_month_page(tmp_path):
    from months_scene import make
    from cairn.core import library as L
    from cairn.core.project import Project
    from cairn.gui.common import AppState
    from cairn.gui.page_timeline import TimelinePage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = tmp_path / "Surveys"
    paths = make(str(root))
    lib = L.Library([str(root)], index_path=str(tmp_path / "index.json"))
    state = AppState()
    state.set_project(Project.load(paths[-1]))
    page = TimelinePage(state, library=lambda: lib)
    page.resize(1200, 800)
    page.show()
    assert _wait(app, lambda: len(page.moments) == 3)
    assert page.site.currentText().startswith("Granite Co — North Yard")
    assert (page.a, page.b) == (1, 2)                       # latest month against the one before
    budget = page._budget()
    assert _wait(app, lambda: (paths[1], budget) in page._cache and (paths[2], budget) in page._cache)
    assert "October 2026" in page.lbl_a.text() and "November 2026" in page.lbl_b.text()
    # click September on the month strip: September against... it is the first, so it pairs with October
    page._picked(0, False)
    assert (page.a, page.b) == (0, 1)
    page.step(1)
    assert (page.a, page.b) == (1, 2)
    page.step(1)                                            # already at the end
    assert (page.a, page.b) == (1, 2)
    page._picked(0, True)                                   # Shift+click: September is the earlier side
    assert (page.a, page.b) == (0, 2)
    page.slider.setValue(250)
    assert abs(page.view.split - 0.25) < 1e-6
    page.close()
    state.project.close()


def test_one_survey_shows_what_to_do(tmp_path):
    from months_scene import make
    from cairn.core import library as L
    from cairn.gui.common import AppState
    from cairn.gui.page_timeline import TimelinePage
    import shutil

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = tmp_path / "Surveys"
    make(str(root))
    for d in ("2026-10-12", "2026-11-16"):
        shutil.rmtree(root / "Granite Co" / "North Yard" / d)
    lib = L.Library([str(root)], index_path=str(tmp_path / "index.json"))
    page = TimelinePage(AppState(), library=lambda: lib)
    page.show()
    assert _wait(app, lambda: any(g.customer == "Granite Co" for g in page.groups))
    page.site.setCurrentIndex(next(i for i, g in enumerate(page.groups) if g.customer == "Granite Co"))
    assert len(page.moments) == 1
    assert page.stack.currentIndex() == 1
    assert "Only one survey" in page.empty.title.text()
    assert not page.slider.isVisible()
    page.close()


def test_theme_switches_without_restart():
    from cairn.gui import common
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    seen = []
    common.theme_bus().changed.connect(lambda: seen.append(common.THEME_NAME))
    start = common.THEME_NAME
    other = "light" if start == "dark" else "dark"
    common.apply_theme(app, other)
    assert common.T["bg"] == common.THEMES[other]["bg"] and seen == [other]
    assert common.THEMES[other]["bg"] in app.styleSheet()
    common.apply_theme(app, start)
    assert common.T["bg"] == common.THEMES[start]["bg"]
    assert common.load_fonts() == "Inter"
