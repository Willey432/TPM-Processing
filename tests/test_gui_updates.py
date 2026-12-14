"""Check for updates on the laptop: a button always in view in the sidebar, a check that never freezes the
window (the download shows its progress), and a plain answer: a new version ready to install, the newest
already, or a newer version whose installer for this computer isn't built yet."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))


@pytest.fixture
def app():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def fake_github(tmp_path, monkeypatch):
    """GitHub, as the updater sees it: the newest release and its installer for this computer."""
    from cairn.core import releases as R
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    R.set_token("t")
    gh = {"version": "0.57.0", "newest": "0.57.0", "fetched": []}

    def latest(kind="app", token=None, repo=R.REPO, mac=None):
        return {"version": gh["version"], "newest": gh["newest"], "name": f"TPM-Processing-Setup-{gh['version']}.exe",
                "url": "https://api/1", "size": 3_000_000}

    def download(info, dest_dir="", token=None, progress=None):
        for got in (1_000_000, 2_000_000, 3_000_000):
            time.sleep(0.02)
            if progress:
                progress(got, 3_000_000)
        gh["fetched"].append(info["version"])
        p = tmp_path / info["name"]
        p.write_bytes(b"x")
        return str(p)
    monkeypatch.setattr(R, "latest", latest)
    monkeypatch.setattr(R, "download", download)
    return gh


def _wait(app, cond, s=5.0):
    from PySide6 import QtCore
    t = time.time()
    while not cond() and time.time() - t < s:
        app.processEvents()
        QtCore.QThread.msleep(10)
    return cond()


def test_a_newer_version_comes_down_with_its_progress_and_installs_now_or_later(app, fake_github):
    from cairn.core import releases as R
    from cairn.gui.updates import UpdateDialog
    ready = []
    u = R.AutoUpdater("app", "0.56.0", on_ready=lambda i, p: ready.append(i["version"]))
    seen = []
    dlg = UpdateDialog(u)
    dlg._progress.connect(lambda got, total: seen.append(got))
    dlg.show()
    assert "Checking" in dlg.msg.text() and not dlg.install_btn.isVisible()      # the window stays usable
    assert _wait(app, lambda: dlg.install_btn.isVisible())
    assert seen and seen[-1] == 3_000_000                                     # the download showed its progress
    assert "0.57.0 is ready" in dlg.msg.text() and dlg.later_btn.isVisible()
    assert ready == ["0.57.0"] and u.state == "ready"
    dlg.install_btn.click()
    assert dlg.install_now
    later = UpdateDialog(u, pending=u.ready)              # already downloaded: no second check, just the offer
    later.show()
    assert later.install_btn.isVisible() and fake_github["fetched"] == ["0.57.0"]
    later.later_btn.click()
    assert not later.install_now


def test_already_the_newest_version(app, fake_github):
    from cairn.core import releases as R
    from cairn.gui.updates import UpdateDialog
    fake_github.update(version="0.56.0", newest="0.56.0")
    dlg = UpdateDialog(R.AutoUpdater("app", "0.56.0"))
    dlg.show()
    assert _wait(app, lambda: dlg.again_btn.isVisible())
    assert "newest version (0.56.0)" in dlg.msg.text() and not dlg.install_btn.isVisible()
    assert fake_github["fetched"] == []


def test_a_newer_version_without_an_installer_for_this_mac_yet_is_not_called_up_to_date(app, fake_github,
                                                                                          monkeypatch, tmp_path):
    from cairn.core import releases as R
    from cairn.gui.updates import UpdateDialog
    monkeypatch.setattr(R, "IS_MAC", True)
    monkeypatch.setenv("HOME", str(tmp_path))         # (a Mac keeps the token in ~/Library/Application Support)
    R.set_token("t")
    fake_github.update(version="0.52.1", newest="0.56.0")     # the newest Mac installer is 0.52.1's
    u = R.AutoUpdater("app", "0.52.1")
    dlg = UpdateDialog(u)
    dlg.show()
    assert _wait(app, lambda: dlg.again_btn.isVisible())
    assert u.state == "waiting"
    assert "0.56.0 is out" in dlg.msg.text() and "this Mac" in dlg.msg.text()
    assert "newest version" not in dlg.msg.text()


def test_latest_says_which_release_is_newest_when_this_computer_has_to_wait(monkeypatch):
    from cairn.core import releases as R

    class _Resp:
        def __init__(self, data):
            self.status_code, self._d = 200, data

        def json(self):
            return self._d

        def raise_for_status(self):
            pass
    newest = {"tag_name": "v0.56.0", "assets": [{"name": "TPM-Processing-Setup-0.56.0.exe", "url": "w", "size": 1}]}
    older = {"tag_name": "v0.52.1", "assets": [{"name": "TPM-Processing-Mac-0.52.1-arm64.dmg", "url": "m", "size": 2}]}

    class S:
        headers = {}

        def get(self, url, params=None, timeout=0):
            return _Resp(newest if url.endswith("/latest") else [newest, older])
    monkeypatch.setattr(R, "_session", lambda tok: S())
    monkeypatch.setattr(R, "mac_arch", lambda: "arm64")
    got = R.latest("app", token="t", mac=True)
    assert got["version"] == "0.52.1" and got["newest"] == "0.56.0"
    assert R.latest("app", token="t", mac=False)["newest"] == "0.56.0"


def test_the_sidebar_shows_the_version_and_checks_for_updates(app, tmp_path, monkeypatch, fake_github):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from cairn import __version__
    from cairn.core import releases as R
    from cairn.gui import updates as U
    from cairn.gui.main_window import MainWindow
    fake_github.update(version=__version__, newest=__version__)   # (the check the button starts finds nothing)
    w = MainWindow()
    w.show()
    btn = w.update_btn
    assert btn.isVisible() and __version__ in btn.text() and "Check for updates" in btn.text()
    opened = []
    monkeypatch.setattr(U.UpdateDialog, "exec", lambda self: opened.append(self) or 0)
    monkeypatch.setattr(R, "installed", lambda: True)
    btn.click()
    assert opened and opened[0].updater is w.updater                    # the button opens the check
    w._offer_update({"version": "0.57.0"}, str(tmp_path / "setup.exe"))  # downloaded in the background
    assert "Install version 0.57.0" in btn.text() and btn.property("ready")
    opened.clear()
    btn.click()
    assert opened[0].install_btn.isVisibleTo(opened[0])                 # it offers the install straight away
    w._pending_update = None
    w.close()
