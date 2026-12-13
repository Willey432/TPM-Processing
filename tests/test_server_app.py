from PySide6 import QtWidgets


def test_server_app_builds_its_menu():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from cairn.gui.server_app import ServerApp
    s = ServerApp(app)
    texts = [a.text() for a in s.menu.actions()]
    assert any("Archive drive" in t for t in texts)
    s.tray.hide()


def test_site_folder_ignores_a_survey_saved_in_another_sites_folder(tmp_path):
    import os
    from types import SimpleNamespace
    from cairn.core import library as L
    from cairn.gui.page_projects import ProjectsPage
    wrong = tmp_path / "Acme" / "North Pit" / "2026-05-01"
    wrong.mkdir(parents=True)
    s = SimpleNamespace(folder=str(wrong))
    g = L.SiteGroup("Acme", "Big Quarry", [s])
    page = SimpleNamespace(_roots=lambda: [str(tmp_path)], _site_folder_guess=ProjectsPage._site_folder_guess)
    d = ProjectsPage._site_folder(page, g)
    assert os.path.basename(d) == "Big Quarry" and os.path.isdir(d)


def test_update_runs_through_the_scheduled_task(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    from cairn.gui import server_app as SA
    setup = tmp_path / "TPM-Processing-Server-Setup-9.9.9.exe"
    setup.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda a, **k: calls.append(a) or SimpleNamespace(returncode=0))
    assert SA._run_update_task(str(setup))
    assert (tmp_path / "server-setup.exe").read_bytes() == b"x"
    assert calls[-1] == ["schtasks", "/Run", "/TN", SA.UPDATE_TASK]
    monkeypatch.setattr(subprocess, "run", lambda a, **k: SimpleNamespace(returncode=1))
    assert not SA._run_update_task(str(setup))          # installed before the task existed
