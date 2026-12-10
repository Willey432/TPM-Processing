"""Server mode: the desktop lists the jobs its NodeODM was sent, and the mouse wheel never changes a dropdown."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from cairn.core import serverhost as SH  # noqa: E402


def test_names_carry_the_sender():
    n = SH.task_name("Eagle Pass", "2026-12-09")
    site, sender = SH.split_name(n)
    assert site == "Eagle Pass 2026-12-09" and sender
    assert SH.split_name("Old task") == ("Old task", "")
    assert SH.split_name("") == ("", "")


def test_token_from_container_args():
    assert SH.token_from_args(["--port", "3000", "--token", "abc123 "]) == "abc123"
    assert SH.token_from_args(["--port", "3000"]) == ""
    assert SH.token_from_args(None) == ""


def _info(uuid, code, created, name="Site 2026-12-01 · from LAPTOP", progress=0.0, err=""):
    st = {"code": code}
    if err:
        st["errorMessage"] = err
    return {"uuid": uuid, "name": name, "status": st, "progress": progress, "imagesCount": 91,
            "dateCreated": created * 1000, "processingTime": 125000}


class FakeClient:
    def __init__(self, infos):
        self.infos = {i["uuid"]: i for i in infos}
        self.cancelled = []

    def task_list(self):
        return list(self.infos) + ["gone"]

    def task_info(self, u):
        return self.infos[u]          # "gone" raises: removed while we read the list

    def output(self, u, line=0):
        return ["line 1", "line 2"]

    def cancel(self, u):
        self.cancelled.append(u)


def test_jobs_are_listed_running_then_waiting_then_newest():
    now = time.time()
    c = FakeClient([_info("done_old", 40, now - 9000), _info("wait2", 10, now - 100), _info("run", 20, now - 500,
                    progress=42.5), _info("wait1", 10, now - 200), _info("fail_new", 30, now - 50, err="Out of RAM")])
    jobs = SH.list_jobs(c)
    assert [j.uuid for j in jobs] == ["run", "wait1", "wait2", "fail_new", "done_old"]
    j = jobs[0]
    assert (j.name, j.sender, j.status, j.images) == ("Site 2026-12-01", "LAPTOP", "running", 91)
    assert abs(j.created - (now - 500)) < 1 and j.run_s == 125 and j.active
    assert jobs[3].error == "Out of RAM" and not jobs[3].active
    assert SH.summary(jobs) == "1 running, 2 waiting"
    assert SH.summary(jobs[3:]).startswith("idle")
    assert SH.duration(125) == "2 min" and SH.duration(4000) == "1 h 06 min"


def _wait(app, cond, secs=10):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.02)
    return cond()


def test_server_panel_shows_jobs(monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from cairn.gui import server_panel as P
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(SH, "local_token", lambda: "tok")
    monkeypatch.setattr(SH, "addresses", lambda: [("http://DESKTOP:3000", "at the office")])
    monkeypatch.setattr(SH, "uses_gpu", lambda: True)
    now = time.time()
    fake = FakeClient([_info("run", 20, now - 60, progress=30), _info("wait", 10, now - 30)])
    seen = []
    panel = P.ServerPanel(client_factory=lambda tok: (seen.append(tok), fake)[1])
    panel.resize(900, 300)
    panel.show()
    assert _wait(app, lambda: panel.table.rowCount() == 2)
    assert seen[0] == "tok"
    assert panel.table.item(0, 1).text() == "LAPTOP" and panel.table.item(0, 2).text() == "running"
    assert "1 running, 1 waiting" in panel.state.text() and "NVIDIA GPU" in panel.state.text()
    assert "DESKTOP:3000" in panel.addr.text()
    panel.table.selectRow(0)
    assert panel.btn_cancel.isEnabled()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    panel.cancel_job()
    assert fake.cancelled == ["run"]
    panel.shutdown()
    panel.close()


def test_server_panel_says_when_the_server_is_down(monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from cairn.gui import server_panel as P
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(SH, "local_token", lambda: "")
    monkeypatch.setattr(SH, "addresses", lambda: [])

    class Down:
        def task_list(self):
            raise ConnectionError("refused")
    panel = P.ServerPanel(client_factory=lambda tok: Down())
    panel.show()
    assert _wait(app, lambda: "isn't running" in panel.state.text())
    assert panel.empty.isVisible() and not panel.table.isVisible()
    panel.shutdown()
    panel.close()


def test_mouse_wheel_scrolls_the_page_not_the_dropdown():
    QtCore = pytest.importorskip("PySide6.QtCore")
    from PySide6 import QtGui, QtWidgets
    from cairn.gui import common
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    common.apply_theme(app, common.THEME_NAME)
    area = QtWidgets.QScrollArea()
    area.setWidgetResizable(True)
    inner = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(inner)
    combo = QtWidgets.QComboBox()
    combo.addItems(["one", "two", "three"])
    spin = QtWidgets.QSpinBox()
    lay.addWidget(combo)
    lay.addWidget(spin)
    lay.addSpacing(3000)
    area.setWidget(inner)
    area.resize(300, 200)
    area.show()
    app.processEvents()
    bar = area.verticalScrollBar()
    assert bar.maximum() > 0 and bar.value() == 0

    def wheel(w):
        pos = QtCore.QPointF(w.width() / 2, w.height() / 2)
        ev = QtGui.QWheelEvent(pos, w.mapToGlobal(pos), QtCore.QPoint(), QtCore.QPoint(0, -120),
                               QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
        QtWidgets.QApplication.sendEvent(w, ev)
        app.processEvents()

    wheel(combo)
    assert combo.currentIndex() == 0              # the setting did not change…
    assert bar.value() > 0                        # …the page scrolled instead
    v = bar.value()
    wheel(spin)
    assert spin.value() == 0 and bar.value() > v
    area.close()


def test_own_server_uses_its_real_token(monkeypatch):
    import socket
    from cairn.engine import odm
    SH._cache.clear()
    monkeypatch.setattr(SH, "_tailscale_ip", lambda: "100.64.1.2")
    monkeypatch.setattr(SH, "_local_token", lambda: "realtoken")
    host = socket.gethostname()
    for url in ("http://localhost:3000", "127.0.0.1:3000", f"http://{host}:3000", "http://100.64.1.2:3000"):
        assert SH.is_this_computer(url), url
        assert odm.NodeOdmClient(url, "old-saved-token").token == "realtoken"
    assert not SH.is_this_computer("http://100.99.9.9:3000")
    assert odm.NodeOdmClient("http://100.99.9.9:3000", "laptop token").token == "laptoptoken"
    SH._cache.clear()
