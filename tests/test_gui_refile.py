"""Changing a saved survey's site moves it into that site's folder; File › Put surveys in their own site
folders… does it for surveys already in the wrong place."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


def _wait(app, w):
    page = w.pages["projects"]
    for _ in range(300):
        app.processEvents()
        if page._scan_worker is None or not page._scan_worker.isRunning():
            break
        from PySide6 import QtCore
        QtCore.QThread.msleep(10)
    app.processEvents()


def test_site_change_and_tidy(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from cairn.core import library as L
    from cairn.core.project import Project
    from cairn.gui.common import settings
    from cairn.gui.main_window import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = str(tmp_path / "Projects")
    settings().setValue("library_roots", [root])
    settings().setValue("recent", [])
    a = L.create_survey(root, "Granite Co", "North Pit", "2026-10-30")
    a.close()
    # an older survey saved into North Pit's folder although it is Big Quarry's
    wrong = os.path.join(root, "Granite Co", "North Pit", "Stockpiles", "2026-09-01")
    os.makedirs(wrong)
    q = Project(name="old")
    q.report.customer, q.report.site, q.report.survey_date = "Granite Co", "Big Quarry", "2026-09-01"
    q.save(os.path.join(wrong, "old.tpm"))
    q.close()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)

    w = MainWindow()
    w.pages["projects"].scan()
    _wait(app, w)
    w.tidy_library()
    _wait(app, w)
    moved = os.path.join(root, "Granite Co", "Big Quarry", "Stockpiles", "2026-09-01", "old.tpm")
    assert os.path.exists(moved) and not os.path.exists(wrong)

    # the open survey: its site changed after it was saved
    w.load(a.path)
    w.state.project.report.site = "South Pit"
    w.state.dirty = True
    assert w.save_project()
    now = w.state.project.path
    assert os.sep + os.path.join("South Pit", "Stockpiles") + os.sep in now and os.path.exists(now)
    assert not os.path.exists(a.path)
    w.state.dirty = False
    w.close()
    w.deleteLater()
    app.processEvents()


def test_deleted_surveys_leave_the_queue_and_status(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from cairn.core import library as L
    from cairn.core import livestatus as LS
    from cairn.gui.common import settings
    from cairn.gui.liveboard import board
    from cairn.gui.main_window import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = str(tmp_path / "Projects")
    settings().setValue("library_roots", [root])
    settings().setValue("recent", [])
    keep = L.create_survey(root, "Granite Co", "North Pit", "2026-10-30")
    keep.close()
    gone = L.create_survey(root, "Granite Co", "Old Pit", "2026-10-30")
    gone.close()
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    w = MainWindow()
    b = w.pages["batch"]
    imgs = tmp_path / "imgs"
    imgs.mkdir()
    for p in (keep.path, gone.path):
        b.q.add_job("x", str(imgs), project_path=p, out_dir=os.path.dirname(p))
        with b.q.lock:
            b.q.jobs[-1].status = "failed"
        LS.publisher().publish(p, [root], status="failed")
    board().poll()
    for _ in range(100):
        app.processEvents()
    L.delete_folder(os.path.join(root, "Granite Co", "Old Pit"), [root])
    b.clear_deleted()
    assert [j.project_path for j in b.q.jobs] == [keep.path]
    assert not os.path.exists(LS.note_path(root, LS.rel_key(gone.path, root)))
    assert os.path.exists(LS.note_path(root, LS.rel_key(keep.path, root)))
    w.close()
    w.deleteLater()
    app.processEvents()
