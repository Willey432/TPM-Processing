"""The QA & export page's "Contour map" button: settings, then a PDF of the site's contours."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
sys.path.insert(0, os.path.dirname(__file__))


def test_contour_map_button(tmp_path, monkeypatch):
    from test_contourmap import quarry
    from cairn.gui.common import AppState
    from cairn.gui import page_qa

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    p = quarry(tmp_path)
    p.path = str(tmp_path / "pit.tpm")
    state = AppState()
    state.project = p
    page = page_qa.QAPage(state)
    page.refresh()
    seen = {}

    def run(dlg):
        seen["surfaces"] = [dlg.surface.itemData(i) for i in range(dlg.surface.count())]
        dlg.auto.setChecked(False)
        dlg.interval.setValue(2.0)
        return QtWidgets.QDialog.Accepted
    monkeypatch.setattr(page_qa.ContourMapDialog, "exec", run)
    from cairn.core.reports import base_filename
    out = os.path.join(str(tmp_path), "Report", f"{base_filename(p)}_contours.pdf")    # kept with the survey
    opened = []
    monkeypatch.setattr(page_qa, "open_path", opened.append)
    warned = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    page.btn_cmap.click()
    t0 = time.time()
    while not opened and not warned and time.time() - t0 < 60:
        app.processEvents()
        time.sleep(0.05)
    assert not warned, warned
    assert opened == [out] and os.path.getsize(out) > 10000
    assert "dtm" in seen["surfaces"] and "dsm" in seen["surfaces"]
