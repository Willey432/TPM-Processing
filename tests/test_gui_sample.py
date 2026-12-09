"""The Stockpiles page's "Save a sample…" button saves the part of the site the map shows."""
import os
import sys
import zipfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
sys.path.insert(0, os.path.dirname(__file__))


def test_save_sample_button(tmp_path, monkeypatch):
    import scene
    from cairn.core.project import Project, Stockpile
    from cairn.gui.common import AppState
    from cairn.gui.page_piles import PilesPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dsm, ortho = scene.write_scene(str(tmp_path), blur_m=0.3)
    p = Project(name="Yard")
    p.path = str(tmp_path / "Yard.tpm")
    p.dsm_path, p.ortho_path = dsm, ortho
    x, y = scene.X0, scene.Y0
    p.stockpiles.append(Stockpile(id=1, name="P1", polygon=[(x + 10, y + 10), (x + 20, y + 10), (x + 20, y + 20)]))
    state = AppState()
    state.project = p
    page = PilesPage(state)
    page.resize(1200, 800)
    page.show()
    page.reload()
    for _ in range(10):
        app.processEvents()
    page.map.canvas.fit((x, y, x + 40, y + 40))
    out = str(tmp_path / "s.zip")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (out, ""))
    said = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: said.append(("info", a[2])))
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: said.append(("warn", a[2])))
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    page.save_sample()
    assert said and said[-1][0] == "info", said
    with zipfile.ZipFile(out) as z:
        assert "P1" in z.read("piles.geojson").decode()
        assert "photo.tif" in z.namelist()
    page.close()
    p.close()
