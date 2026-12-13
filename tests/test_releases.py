"""Updates from GitHub Releases (core/releases) and the Server app's pieces."""
import pytest

from cairn.core import releases as R



@pytest.fixture(autouse=True)
def _windows_installers(monkeypatch):
    """These tests are about the Windows installers, wherever they run (the Mac's are in test_mac)."""
    from cairn.core import releases as R
    monkeypatch.setattr(R, "IS_MAC", False)

def test_versions_compare_as_numbers():
    assert R.newer("0.40.0", "0.39.0") and not R.newer("0.39.0", "0.40.0")
    assert R.newer("1.0.0", "0.99.9") and not R.newer("0.44.0", "0.44.0")


class _Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def test_latest_picks_the_right_installer(monkeypatch):
    rel = {"tag_name": "v0.45.0", "assets": [
        {"name": "TPM-Processing-Setup-0.45.0.exe", "url": "https://api/1", "size": 10},
        {"name": "TPM-Processing-Server-Setup-0.45.0.exe", "url": "https://api/2", "size": 20}]}

    class S:
        headers = {}

        def get(self, url, timeout=0):
            assert url.endswith("/releases/latest")
            return _Resp(200, rel)
    monkeypatch.setattr(R, "_session", lambda tok: S())
    assert R.latest("app", token="t")["url"] == "https://api/1"
    s = R.latest("server", token="t")
    assert s["url"] == "https://api/2" and s["version"] == "0.45.0"
    with pytest.raises(R.UpdateError, match="token"):
        R.latest("app", token="")
    monkeypatch.setattr(R, "_session", lambda tok: type("B", (), {"headers": {}, "get": lambda self, u, timeout=0: _Resp(401, {})})())
    with pytest.raises(R.UpdateError, match="refused"):
        R.latest("app", token="bad")


def test_the_token_is_kept_on_this_computer(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert R.get_token() == ""
    R.set_token("  ghp_x  ")
    assert R.get_token() == "ghp_x"
    R.set_token("")
    assert R.get_token() == ""


def test_auto_updater_only_says_when_there_is_no_token(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    u = R.AutoUpdater("server", "0.44.0")
    assert "token" in u.check() and u.ready is None


def test_phone_addresses_list_tailscale_first(monkeypatch):
    from cairn.gui import server_app as SA
    monkeypatch.setattr("cairn.web.server.local_addresses", lambda: ["192.168.1.101", "100.127.180.61"])
    a = SA.phone_addresses()
    assert a[0] == ("From anywhere (Tailscale)", "http://100.127.180.61:8765")
    assert ("At the office (same Wi-Fi)", "http://192.168.1.101:8765") in a


def test_installer_skips_relaunch_when_closing(monkeypatch):
    from cairn.core import releases
    got = []
    monkeypatch.setattr(releases.subprocess, "Popen", lambda args, **k: got.append(args))
    releases.run_installer("setup.exe", relaunch=False)
    releases.run_installer("setup.exe")
    assert "/NORELAUNCH=1" in got[0] and "/NORELAUNCH=1" not in got[1]
