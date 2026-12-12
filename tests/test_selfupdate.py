"""Updating the processing server from another device (core/selfupdate)."""
import io
import json
import os
import socket
import subprocess
import sys
import time
import zipfile

import pytest

from cairn.core import selfupdate as SU


def _zip(path, version="9.9.9", extra=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("cairn/__init__.py", f'__version__ = "{version}"\n')
        z.writestr("cairn/core/new_file.py", "x = 1\n")
        z.writestr("README.md", "new readme\n")
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return str(path)


def _prog(tmp_path):
    prog = tmp_path / "prog"
    (prog / "cairn").mkdir(parents=True)
    (prog / "cairn" / "__init__.py").write_text('__version__ = "1.0.0"\n')
    (prog / "README.md").write_text("old readme\n")
    return str(prog)


def test_only_real_updates_are_taken(tmp_path):
    assert SU.zip_version(_zip(tmp_path / "u.zip", "0.39.0")) == "0.39.0"
    with pytest.raises(ValueError, match="not a TPM"):
        with zipfile.ZipFile(tmp_path / "other.zip", "w") as z:
            z.writestr("photo.jpg", "x")
        SU.zip_version(str(tmp_path / "other.zip"))
    with pytest.raises(ValueError, match="outside"):
        SU.zip_version(_zip(tmp_path / "evil.zip", extra={"../../evil.py": "x"}))
    (tmp_path / "bad.zip").write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="not a zip"):
        SU.zip_version(str(tmp_path / "bad.zip"))


def test_install_keeps_the_old_files_and_can_put_them_back(tmp_path):
    prog = _prog(tmp_path)
    backup = os.path.join(prog, SU.DIR, "backup")
    added = SU.install_files(_zip(tmp_path / "u.zip"), prog, backup)
    assert open(os.path.join(prog, "README.md")).read() == "new readme\n"
    assert "cairn/core/new_file.py" in added
    SU.restore_files(prog, backup, added)
    assert open(os.path.join(prog, "README.md")).read() == "old readme\n"
    assert '"1.0.0"' in open(os.path.join(prog, "cairn", "__init__.py")).read()
    assert not os.path.exists(os.path.join(prog, "cairn", "core", "new_file.py"))


def test_the_server_waits_until_it_is_free_then_installs_and_restarts(tmp_path):
    prog = _prog(tmp_path)
    busy = ["a phone finishes sending its photos"]
    calls = []
    u = SU.Updater(prog, busy_fn=lambda: busy[0], exit_fn=lambda: calls.append("exit"),
                   launch_fn=lambda: calls.append("watchdog"), poll_s=0.05)
    data = open(_zip(tmp_path / "u.zip", "2.0.0"), "rb").read()
    st = u.receive(io.BytesIO(data), len(data), who="laptop")
    assert st["state"] == "waiting"
    time.sleep(0.3)
    assert "phone" in u.status()["message"] and not calls
    busy[0] = ""
    for _ in range(100):
        if calls == ["watchdog", "exit"]:
            break
        time.sleep(0.05)
    assert calls == ["watchdog", "exit"]
    assert u.status()["state"] == "restarting"
    cfg = json.load(open(os.path.join(prog, SU.DIR, "watch.json")))
    assert cfg["version"] == "2.0.0" and "--web" in cfg["cmd"]
    assert open(os.path.join(prog, "README.md")).read() == "new readme\n"


def test_a_window_served_library_or_junk_is_refused(tmp_path):
    prog = _prog(tmp_path)
    u = SU.Updater(prog, can_restart=False)
    assert u.status()["can_update"] is False
    with pytest.raises(ValueError, match="processing_server.bat"):
        u.receive(io.BytesIO(b"x"), 1)
    u = SU.Updater(prog, launch_fn=lambda: None, exit_fn=lambda: None)
    with pytest.raises(ValueError, match="not a zip"):
        u.receive(io.BytesIO(b"junk"), 4)
    assert u.status()["state"] == "idle"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


SERVE = r'''
import json, sys, http.server
v = open(sys.argv[2]).read().split('"')[1]
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        b = json.dumps({"version": v}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''


@pytest.mark.parametrize("starts", [True, False])
def test_the_watchdog_checks_the_new_version_and_rolls_back(tmp_path, starts):
    prog = _prog(tmp_path)
    backup = os.path.join(prog, SU.DIR, "backup")
    added = SU.install_files(_zip(tmp_path / "u.zip", "2.0.0"), prog, backup)
    port = _free_port()
    serve = tmp_path / "serve.py"
    serve.write_text(SERVE)
    cmd = ([sys.executable, str(serve), str(port), os.path.join(prog, "cairn", "__init__.py")] if starts
           else [sys.executable, "-c", "raise SystemExit(1)"])
    cfg = {"prog": prog, "port": port, "version": "2.0.0", "old": "1.0.0", "backup": backup, "added": added,
           "cmd": cmd, "wait": 20}
    (tmp_path / "w.json").write_text(json.dumps(cfg))
    (tmp_path / "w.py").write_text(SU.WATCHDOG)
    procs = []
    try:
        subprocess.run([sys.executable, "-I", str(tmp_path / "w.py"), str(tmp_path / "w.json")], timeout=60)
        last = SU.last_result(prog)
        if starts:
            assert last["ok"] and last["version"] == "2.0.0"
        else:
            assert not last["ok"] and "went back to 1.0.0" in last["message"]
            assert open(os.path.join(prog, "README.md")).read() == "old readme\n"
            assert not os.path.exists(os.path.join(prog, "cairn", "core", "new_file.py"))
    finally:
        out = subprocess.run(["pkill", "-f", str(serve)], capture_output=True)
        procs.append(out)


def test_the_laptop_sends_an_update_through_the_hub(tmp_path, monkeypatch):
    import threading
    from cairn.core import hub as H
    from cairn.web import server as WS
    monkeypatch.setattr(WS.App, "hub_token", staticmethod(lambda: "tok123"))
    lib = tmp_path / "lib"
    lib.mkdir()
    srv = WS.make_server(str(lib), port=0, host="127.0.0.1")
    prog = _prog(tmp_path)
    calls = []
    srv.app._updater = SU.Updater(prog, busy_fn=srv.app._busy_why, launch_fn=lambda: calls.append("w"),
                                  exit_fn=lambda: calls.append("x"), poll_s=0.05)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = H.HubClient(f"http://127.0.0.1:{srv.server_address[1]}", "tok123")
        assert c.update_state()["can_update"] is True
        st = c.send_update(_zip(tmp_path / "u.zip", "3.0.0"), who="laptop")
        assert st["state"] in ("waiting", "installing", "restarting")
        for _ in range(100):
            if calls == ["w", "x"]:
                break
            time.sleep(0.05)
        assert calls == ["w", "x"]
        with pytest.raises(H.HubError):
            H.HubClient(f"http://127.0.0.1:{srv.server_address[1]}", "wrong").update_state()
    finally:
        srv.shutdown()


def test_an_older_server_says_why_it_cannot_take_updates(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from cairn.core import hub as H

    class Old(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "Not found."}')

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Old)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(H.HubError, match="older than 0.39"):
            H.HubClient(f"http://127.0.0.1:{srv.server_address[1]}", "t").update_state()
    finally:
        srv.shutdown()
