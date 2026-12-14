"""Deleting from the Projects page: only after typing the code shown, and then gone from the disk."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


def test_delete_needs_the_code_and_removes_the_folder(tmp_path, monkeypatch):
    from cairn.core import library as L
    from cairn.gui import page_projects as PP
    from cairn.gui.common import AppState, settings

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = str(tmp_path / "Projects")
    settings().setValue("library_roots", [root])
    settings().setValue("recent", [])
    p = L.create_survey(root, "Granite Co", "North Pit", "2026-10-30")
    assert os.path.basename(p.path) == "Granite Co_North Pit_Stockpiles_2026-10-30.tpm"
    L.add_customer(root, "Bluestone LLC")

    # the dialog: Delete stays off until the code is typed exactly
    d = PP.ConfirmDeleteDialog("customer", "Bluestone LLC", 0, [root], code="4827")
    assert not d.delete.isEnabled()
    d.entry.setText("4828")
    assert not d.delete.isEnabled()
    d.entry.setText("4827")
    assert d.delete.isEnabled()

    page = PP.ProjectsPage(AppState())
    page.lib.roots = [root]
    page.lib.scan()
    page._fill_tree()
    for key in [("customer", "Granite Co"), ("site", "Granite Co", "North Pit"), ("survey", p.path)]:
        assert page._select_key(key)                          # every level of cards shows
        page.go_back()
    typed = {}

    def confirm(dlg):
        typed["code"] = dlg.code
        dlg.entry.setText(dlg.code if typed.get("ok") else "0000")
        dlg.accept()
        return dlg.result()

    monkeypatch.setattr(PP.ConfirmDeleteDialog, "exec", confirm)
    page.delete_item(("customer", "Bluestone LLC"))            # wrong code: nothing happens
    assert os.path.isdir(os.path.join(root, "Bluestone LLC"))
    typed["ok"] = True
    page.delete_item(("customer", "Bluestone LLC"))
    assert not os.path.exists(os.path.join(root, "Bluestone LLC"))
    page.delete_item(("survey", p.path))
    assert not os.path.exists(p.path) and not os.path.exists(os.path.dirname(p.path))

    # a survey saved outside the projects folder (e.g. in Downloads, next to other files): only its own
    # file and data folders go, never the other files there
    from cairn.core.project import Project
    dl = tmp_path / "Downloads"
    (dl / "Images").mkdir(parents=True)
    (dl / "taxes.pdf").write_text("keep me")
    q = Project(name="Old one")
    q.path = str(dl / "Old one.tpm")
    q.report.customer, q.report.site = "Rio Aggregates", "Quarry"
    q.save()
    settings().setValue("recent", [q.path])
    page.lib.scan(extra=[q.path])
    page._fill_tree()
    page.delete_item(("customer", "Rio Aggregates"))
    assert not os.path.exists(q.path) and not (dl / "Images").exists()
    assert (dl / "taxes.pdf").read_text() == "keep me"
    assert not any(c.name == "Rio Aggregates" for c in page.lib.groups())
    page.close()


def test_new_survey_from_a_right_click_fills_in_the_photos_page(tmp_path):
    from cairn.core.project import Project
    from cairn.gui import page_projects as PP
    from cairn.gui.common import AppState, settings
    from cairn.gui.page_process import ProcessPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    settings().setValue("library_roots", [str(tmp_path / "Projects")])
    state = AppState()
    state.project = Project()

    class Win(QtWidgets.QWidget):
        def new_project(self):
            state.set_project(Project())

    win = Win()
    lay = QtWidgets.QHBoxLayout(win)
    page = PP.ProjectsPage(state)
    proc = ProcessPage(state)
    lay.addWidget(page)
    lay.addWidget(proc)
    page.start_survey("Granite Co", "North Pit", "Site Maps")
    r = state.project.report
    assert (r.customer, r.site, r.section) == ("Granite Co", "North Pit", "Site Maps")
    assert proc.place.values()["customer"] == "Granite Co" and proc.place.values()["site"] == "North Pit"
    assert proc.place.values()["section"] == "Site Maps"
    win.close()


def test_get_results_from_server_button_works_without_a_server(tmp_path, monkeypatch):
    """The Get results button (and the check that shows it) run with no server set up: a message, not an error."""
    from types import SimpleNamespace

    from cairn.gui import page_projects as PP
    from cairn.gui.common import AppState

    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    page = PP.ProjectsPage(AppState())
    monkeypatch.setattr(page, "batch", lambda: None)
    info = SimpleNamespace(path=str(tmp_path / "a.tpm"), dsm_path="")
    assert page._can_get_results(info) is False
    said = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a: said.append(a[-1]))
    page.get_results(info.path)
    assert said and "Processing queue" in said[0]
