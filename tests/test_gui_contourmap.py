"""The Contours page: the Contour lines card drives a live, zoomable preview (the printed page, or the map
alone drawn sharper as you zoom), the saved PDF map and the CAD / GIS lines."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))


def _page(tmp_path, monkeypatch):
    from test_contourmap import quarry
    from cairn.gui.common import AppState, settings
    from cairn.gui import page_qa

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    st = settings()
    for k in ("cmap_auto", "cmap_interval", "cmap_major", "cmap_surface", "cmap_backdrop", "cmap_label_all",
              "cmap_paper", "cmap_view"):
        st.remove(k)
    p = quarry(tmp_path)
    p.path = str(tmp_path / "pit.tpm")
    state = AppState()
    state.project = p
    page = page_qa.QAPage(state)
    page.resize(1100, 700)
    page.refresh()
    page._clear_preview()
    return app, page, page_qa


def _wait(app, cond, secs=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.02)
    return cond()


def _idle(page):
    return not page._timer.isActive() and not (page._worker and page._worker.isRunning()) and not page._stale


def test_contour_map_button(tmp_path, monkeypatch):
    app, page, page_qa = _page(tmp_path, monkeypatch)
    assert {page.surface.itemData(i) for i in range(page.surface.count())} >= {"dtm", "dsm"}
    page.auto.setChecked(False)
    page.interval.setValue(2.0)
    from cairn.core.reports import base_filename
    out = os.path.join(str(tmp_path), "Report", f"{base_filename(page.p)}_contours.pdf")    # kept with the survey
    opened = []
    monkeypatch.setattr(page_qa, "open_path", opened.append)
    warned = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    page.btn_cmap.click()
    assert _wait(app, lambda: opened or warned)
    assert not warned, warned
    assert opened == [out] and os.path.getsize(out) > 10000


def test_changing_the_lines_redraws_the_preview(tmp_path, monkeypatch):
    app, page, _ = _page(tmp_path, monkeypatch)
    page.show()
    assert _wait(app, lambda: page.preview.has_picture() and _idle(page))
    assert page.view() == "map" and page._info["layout"] == "map"
    assert "Auto picked" in page.picked.text()
    auto_lines = page._info["lines"]
    first = page.preview.base.pixmap().toImage()

    # a finer step: drawn again by itself (after a short pause for more changes), with more lines
    page.auto.setChecked(False)
    page.interval.setValue(0.5)
    assert page.busy.text() == "Updating…"
    assert _wait(app, lambda: _idle(page) and page._info["interval"] == 0.5)
    assert page._info["lines"] > auto_lines
    assert page.preview.base.pixmap().toImage() != first
    assert "Auto" not in page.picked.text()

    # another background changes the picture too
    before = page.preview.base.pixmap().toImage()
    page.backdrop.setCurrentIndex(page.backdrop.findData("plain"))
    assert _wait(app, lambda: _idle(page) and page.preview.base.pixmap().toImage() != before)

    # the page view: the whole printed page (wider than tall, title and legend), its shape from the paper
    page.view_seg.buttons["page"].click()
    assert _wait(app, lambda: _idle(page) and page._info["layout"] == "page")
    pm = page.preview.base.pixmap()
    assert abs(pm.width() / pm.height() - 11 / 8.5) < 0.02
    page.paper.setCurrentIndex(page.paper.findData("tabloid"))
    assert _wait(app, lambda: _idle(page) and abs(page.preview.base.pixmap().width() /
                                                     page.preview.base.pixmap().height() - 17 / 11) < 0.02)
    page.close()


def test_preview_zooms_and_sharpens(tmp_path, monkeypatch):
    app, page, _ = _page(tmp_path, monkeypatch)
    page.show()
    assert _wait(app, lambda: page.preview.has_picture() and _idle(page))
    v = page.preview
    whole = v.visible_rect()
    # the wheel zooms in where the mouse is
    pos = v.viewport().rect().center() + QtCore.QPoint(60, 0)
    at = v.mapToScene(pos)
    from PySide6 import QtGui
    ev = QtGui.QWheelEvent(QtCore.QPointF(pos), QtCore.QPointF(v.viewport().mapToGlobal(pos)), QtCore.QPoint(0, 0),
                           QtCore.QPoint(0, 360), QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
                           QtCore.Qt.ScrollEnd, False)
    app.sendEvent(v.viewport(), ev)
    assert v.zoom() == pytest.approx(1.25 ** 3, rel=0.01)
    assert page.zoom_label.text() == f"{1.25 ** 3 * 100:.0f}%"
    after = v.mapToScene(pos)
    assert abs(after.x() - at.x()) < 1 and abs(after.y() - at.y()) < 1      # the point under the mouse stays
    assert v.visible_rect().width() < whole.width() / 1.9
    # ...and the part on screen is drawn again in finer detail, laid exactly over it
    assert _wait(app, lambda: v.tile is not None and v.tile.isVisible())
    tb = v.tile.sceneBoundingRect()
    vis = v.visible_rect()
    assert tb.contains(vis.adjusted(2, 2, -2, -2))
    assert tb.width() < whole.width() / 1.5
    # a different setting keeps the zoom where it is
    page.auto.setChecked(False)
    page.interval.setValue(2.0)
    assert _wait(app, lambda: _idle(page) and page._info["interval"] == 2.0)
    assert v.zoom() == pytest.approx(1.25 ** 3, rel=0.01)
    # buttons: in, out, and Fit shows it all
    page.btn_in.click()
    assert v.zoom() == pytest.approx(1.25 ** 3 * 1.5, rel=0.01)
    page.btn_out.click()
    page.btn_fit.click()
    assert v.zoom() == pytest.approx(1.0) and page.zoom_label.text() == "100%"
    assert not (v.tile and v.tile.isVisible())
    page.close()


def test_export_lines_use_the_card(tmp_path, monkeypatch):
    app, page, page_qa = _page(tmp_path, monkeypatch)
    page.auto.setChecked(False)
    page.interval.setValue(5.0)
    page.major.setValue(2)
    opened = []
    monkeypatch.setattr(page_qa, "open_path", opened.append)
    page.export_contours("geojson")
    assert _wait(app, lambda: opened)
    import json
    from cairn.core.reports import base_filename
    f = os.path.join(str(tmp_path), "Report", f"{base_filename(page.p)}_contours.geojson")
    gj = json.load(open(f))
    levels = sorted({round(ft["properties"].get("elevation", ft["properties"].get("z", 0)), 3)
                     for ft in gj["features"]})
    assert len(levels) >= 3 and all(abs(v / 5.0 - round(v / 5.0)) < 1e-6 for v in levels), levels
