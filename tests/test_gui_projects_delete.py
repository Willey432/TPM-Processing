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
    page.close()
