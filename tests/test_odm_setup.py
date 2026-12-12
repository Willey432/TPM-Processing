"""One-click setup of OpenDroneMap for Windows (engine/odm_setup), without the internet."""
import json
import os

import pytest

from cairn.engine import odm_setup as OS

RELEASES = [
    {"tag_name": "v9.9.9", "prerelease": True, "assets": [{"name": "ODM_Setup_9.9.9.exe", "size": 5,
                                                           "browser_download_url": "https://x/pre.exe"}]},
    {"tag_name": "v3.5.6", "assets": [{"name": "odm_3.5.6.tar.gz", "browser_download_url": "https://x/src"},
                                      {"name": "ODM_Setup_3.5.6.exe", "size": 11,
                                       "browser_download_url": "https://x/ODM_Setup_3.5.6.exe"}]},
]


class Resp:
    def __init__(self, body=b"", status=200, text=""):
        self.body, self.status_code, self.text = body, status, text
        self.headers = {"Content-Length": str(len(body))}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def iter_content(self, n):
        for i in range(0, len(self.body), 4):
            yield self.body[i:i + 4]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Session:
    def __init__(self):
        self.got = []

    def get(self, url, **kw):
        self.got.append(url)
        if url == OS.RELEASES_API:
            return Resp(text=json.dumps(RELEASES))
        return Resp(b"MZ-installer")


def test_the_newest_windows_installer_is_picked():
    a = OS.pick_asset(RELEASES)
    assert (a["version"], a["name"], a["url"]) == ("3.5.6", "ODM_Setup_3.5.6.exe", "https://x/ODM_Setup_3.5.6.exe")
    assert OS.pick_asset([{"tag_name": "v1", "assets": [{"name": "x.zip"}]}]) is None


def test_setup_downloads_and_installs_silently(tmp_path):
    target = str(tmp_path / "TPM Processing" / "ODM")
    ran = []

    def run(cmd):
        ran.append(cmd)
        os.makedirs(target, exist_ok=True)
        open(OS.script_in(target), "w").close()       # what the installer leaves
        return type("R", (), {"returncode": 0})()
    said = []
    root = OS.setup(progress=lambda pc, m: said.append((pc, m)), target=target, session=Session(), run=run)
    assert root == target and OS.is_installed(target)
    cmd = ran[0]
    assert cmd[0].endswith("ODM_Setup_3.5.6.exe") and "/SILENT" in cmd and "/CURRENTUSER" in cmd
    assert f"/DIR={target}" in cmd
    assert not os.path.exists(cmd[0])                   # the installer is removed afterwards
    assert said[-1] == (100, "OpenDroneMap is ready") and any("Downloading OpenDroneMap 3.5.6" in m for _p, m in said)
    assert OS.find_installed([str(tmp_path / "nothing"), target]) == target


def test_a_failed_install_says_so(tmp_path):
    with pytest.raises(RuntimeError, match="did not finish"):
        OS.setup(target=str(tmp_path / "ODM"), session=Session(),
                 run=lambda cmd: type("R", (), {"returncode": 1})())


def test_no_internet_answer(tmp_path):
    class Down(Session):
        def get(self, url, **kw):
            return Resp(status=403)
    with pytest.raises(RuntimeError, match="latest version"):
        OS.setup(target=str(tmp_path / "ODM"), session=Down())
