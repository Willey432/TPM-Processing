"""The portal's Update the server pop-up for the Server app (it updates itself from GitHub): Check now keeps the
pop-up open while it checks and downloads, a downloaded version gets an Install Now button, and Install Now
starts the install even while the server is busy."""
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

import pytest

from cairn.core import releases
from test_portal_phone import _browser

HERE = os.path.dirname(__file__)


class FakeServerApp:
    """What the Server app hands the web server (server_app._start_web), with a pretend GitHub."""

    def __init__(self, app, busy=""):
        self.app, self.busy_why = app, busy
        self.updater = releases.AutoUpdater("server", "1.0.0", on_ready=self._ready, on_status=self._status)
        self.status, self.pending, self.installing, self.installed = "", None, False, []
        app.release_status = lambda: self.status or "Checks GitHub for updates by itself."
        app.release_check = self.updater.check_now
        app.release_info = self.info
        app.release_install = self.install_now
        self.updater.start(first_delay=3600)

    def _status(self, text):
        self.status = text

    def _ready(self, info, path):
        self.pending = (info, path)          # (busy: the real app waits; Install Now doesn't)

    def info(self):
        u = self.updater
        got, total = u.got
        return {"checking": u.busy(), "state": u.state,
                "progress": round(100 * got / total) if u.checking and total else None,
                "ready": self.pending[0]["version"] if self.pending else "",
                "installing": self.installing, "busy": self.busy_why if self.pending else ""}

    def install_now(self):
        self.installing = True
        self.installed.append(self.pending[0]["version"])


@pytest.fixture
def server(tmp_path, monkeypatch):
    from cairn.web import server as W
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(releases, "get_token", lambda: "t")
    monkeypatch.setattr(releases, "latest", lambda kind: (time.sleep(1.5), {"version": "9.9.9"})[1])

    def download(info, progress=None):
        for k in range(1, 5):
            progress(k * 25, 100)
            time.sleep(0.6)
        return str(tmp_path / "setup.exe")
    monkeypatch.setattr(releases, "download", download)
    srv = W.make_server(str(tmp_path), port=0, host="127.0.0.1")
    fake = FakeServerApp(srv.app, busy="a phone finishes sending its photos")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, fake, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def _client(base):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-TPM": "1"})
        try:
            r = op.open(req, timeout=60)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    return call


def test_check_then_install_now(server):
    _, fake, base = server
    call = _client(base)
    assert call("/api/users", {"name": "Sam", "password": "pw1234"})[0] == 200
    st, d = call("/api/update")
    assert st == 200 and d["auto"] and not d["checking"] and d["ready"] == ""
    assert call("/api/update/install", {})[0] == 409                  # nothing downloaded yet
    st, d = call("/api/update/check", {})
    assert st == 200 and d["checking"]                                # asked: already says it is checking
    t0 = time.time()
    while call("/api/update")[1]["checking"]:
        assert time.time() - t0 < 30
        time.sleep(0.2)
    d = call("/api/update")[1]
    assert d["ready"] == "9.9.9" and d["busy"] and not d["installing"]
    st, d = call("/api/update/install", {})
    assert st == 200 and fake.installed == ["9.9.9"]                  # busy, but Install Now doesn't wait
    assert call("/api/update")[1]["installing"]


def test_the_updater_says_when_a_check_is_asked_for_or_running(monkeypatch):
    monkeypatch.setattr(releases, "get_token", lambda: "")
    u = releases.AutoUpdater("server", "1.0.0")
    assert not u.busy()
    u.check_now()
    assert u.busy()                                                   # asked, not started yet
    u.check()
    assert not u.busy() and u.state == "no_token"


def test_in_the_browser(server, tmp_path, monkeypatch):
    b = _browser()
    if b is None:
        pytest.skip("no browser to run the portal in (Node and Playwright)")
    node, root = b
    srv, fake, base = server
    import cairn.web.server as W
    now = {"version": W.__version__}
    orig = W._auto_state
    monkeypatch.setattr(W, "_auto_state", lambda app: {**orig(app), "version": now["version"]})

    def install_now():                     # the real one restarts the server on the new version
        fake.install_now()
        def restart():
            time.sleep(2)
            fake.installing = False
            now["version"] = "9.9.9"
        threading.Thread(target=restart, daemon=True).start()
    srv.app.release_install = install_now
    out = tmp_path / "shots"
    out.mkdir()
    p = subprocess.run([node, os.path.join(HERE, "portal_update.js"), str(out), base],
                       env=dict(os.environ, NODE_PATH=root), capture_output=True, text=True, timeout=180)
    log = p.stdout
    print(log, p.stderr)
    assert p.returncode == 0 and "FAILED" not in log, log + p.stderr
    assert "spinner 1" in log
    assert "Downloading version 9.9.9" in log
    assert "open 1 | ready Version 9.9.9 is ready to install. | button Install Now (version 9.9.9)" in log
    assert "a phone finishes sending its photos" in log
    assert "done Updated. The server runs version 9.9.9. | open 1" in log and log.rstrip().endswith("errors []")
    assert fake.installed == ["9.9.9"]
    for f in ("1_checking", "2_ready", "3_done"):
        shutil.copy(out / f"{f}.png", os.environ.get("TPM_SHOTS", str(tmp_path)))
