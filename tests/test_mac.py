"""The Mac app: it picks its own disk image from a release, swaps its .app for the new one, runs
OpenDroneMap through Docker (Rosetta on Apple silicon) and opens a survey double-clicked in the Finder."""
import os
import subprocess
import sys

import pytest


class _Resp:
    status_code = 200

    def __init__(self, d):
        self.d = d

    def json(self):
        return self.d

    def raise_for_status(self):
        pass


RELEASE = {"tag_name": "v0.49.0", "assets": [
    {"name": "TPM-Processing-Setup-0.49.0.exe", "url": "u/win", "size": 1},
    {"name": "TPM-Processing-Server-Setup-0.49.0.exe", "url": "u/srv", "size": 1},
    {"name": "TPM-Processing-Mac-0.49.0-arm64.dmg", "url": "u/arm", "size": 2},
    {"name": "TPM-Processing-Mac-0.49.0-x86_64.dmg", "url": "u/intel", "size": 3}]}


@pytest.mark.parametrize("machine,url", [("arm64", "u/arm"), ("x86_64", "u/intel")])
def test_a_mac_takes_its_own_disk_image(monkeypatch, machine, url):
    from cairn.core import releases as R
    import platform
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(R, "_session", lambda tok: type("S", (), {"get": lambda self, *a, **k: _Resp(RELEASE),
                                                                   "headers": {}})())
    info = R.latest("app", token="t", mac=True)
    assert info["url"] == url and info["version"] == "0.49.0"
    assert R.latest("app", token="t", mac=False)["url"] == "u/win"
    assert R.latest("server", token="t", mac=True)["url"] == "u/srv"


def test_the_mac_update_script_swaps_the_app(tmp_path, monkeypatch):
    from cairn.core import releases as R
    if not os.path.exists("/bin/bash"):
        pytest.skip("no bash")
    script = tmp_path / "install.sh"
    script.write_text(R.MAC_SCRIPT)
    assert subprocess.run(["/bin/bash", "-n", str(script)]).returncode == 0       # it parses
    app = tmp_path / "Applications" / "TPM Processing.app" / "Contents" / "MacOS"
    app.mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(app / "TPM Processing"))
    assert R.mac_bundle() == str(tmp_path / "Applications" / "TPM Processing.app")
    got = []
    monkeypatch.setattr(R.subprocess, "Popen", lambda args, **k: got.append(args))
    dmg = tmp_path / "upd" / "TPM-Processing-Mac-0.49.0-arm64.dmg"
    dmg.parent.mkdir()
    dmg.write_bytes(b"x")
    R.run_installer(str(dmg), relaunch=False)
    assert got[0][0] == "/bin/bash" and got[0][3:] == [str(dmg), R.mac_bundle(), "0"]
    assert (dmg.parent / "install.sh").exists()


def test_docker_on_apple_silicon_uses_rosetta_and_no_nvidia(tmp_path, monkeypatch):
    from cairn.engine import odm
    import platform
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    cmd = odm.docker_command(str(tmp_path), odm.OdmOptions(gpu=True))
    assert "--gpus" not in cmd and cmd[cmd.index("--platform") + 1] == "linux/amd64"
    assert not any(c.endswith(":gpu") for c in cmd)
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    assert "--platform" not in odm.docker_command(str(tmp_path), odm.OdmOptions())


def test_odm_setup_points_a_mac_to_docker_or_the_server(monkeypatch):
    from cairn.engine import odm_setup
    monkeypatch.setattr(sys, "platform", "darwin")
    ok, msg = odm_setup.supported()
    assert not ok and "Docker" in msg and "server" in msg


def test_a_survey_double_clicked_in_the_finder_opens(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6 import QtGui
    from cairn.gui.main_window import _FileOpener
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    f = tmp_path / "s.tpm"
    f.write_text("{}")
    op = _FileOpener(app)
    assert op.eventFilter(app, QtGui.QFileOpenEvent(str(f)))
    assert op.pending == [str(f)]
    opened = []
    op.window = type("W", (), {"open_survey": lambda self, p: opened.append(p), "raise_": lambda self: None,
                               "activateWindow": lambda self: None})()
    op.eventFilter(app, QtGui.QFileOpenEvent(str(f)))
    assert opened == [str(f)]
    app.removeEventFilter(op)
