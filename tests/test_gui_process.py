"""The Photos & processing page: survey date, ground control points, the device
picker's workload and sending the survey to a server with this page's settings."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
sys.path.insert(0, os.path.dirname(__file__))


def _wait(app, cond, secs=30):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


class _Settings:
    preset = "standard"


class _Q:
    def __init__(self):
        from cairn.core.batch import Node
        self.nodes = [Node("http://desktop:3000", label="Desktop")]
        self.jobs = []
        self.settings = _Settings()


class FakeBatch:
    def __init__(self):
        self.q = _Q()
        self.sent = []

    def add_survey(self, path, url="", **kw):
        from types import SimpleNamespace
        self.sent.append((path, url, kw))
        return SimpleNamespace(site="North Yard", image_count=9)


def test_photos_and_processing_page(tmp_path, monkeypatch):
    import gcp_scene as SC
    from test_workload import FakeNode
    from cairn.core import gcp as G, workload as W
    from cairn.core.project import Project
    from cairn.gui import device_panel
    from cairn.gui.common import AppState
    from cairn.gui.page_process import ProcessPage

    real = W.server_load
    monkeypatch.setattr(device_panel.W, "server_load",
                        lambda *a, **k: real(*a, client_factory=FakeNode, **k))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    metas, _ = SC.make_photos(str(tmp_path / "Images"))
    p = Project()
    p.images, p.images_dir = metas, str(tmp_path / "Images")
    p.path = str(tmp_path / "North Yard.tpm")
    p.save()
    state = AppState()
    state.set_project(p)

    host = QtWidgets.QWidget()
    host.pages = {"batch": FakeBatch()}
    lay = QtWidgets.QVBoxLayout(host)
    page = ProcessPage(state)
    lay.addWidget(page)
    page.devices.history = W.History(str(tmp_path / "times.json"))
    host.resize(1400, 900)
    host.show()
    page.refresh()

    # the survey date decides the report month, and the other pages hear of it
    heard = []
    state.detailsChanged.connect(lambda: heard.append(1))
    from PySide6 import QtCore
    page.date.setDate(QtCore.QDate(2026, 10, 15))
    assert state.project.report.survey_date == "2026-10-15" and heard
    assert "October 2026" in page.month_line.text()

    # devices: this computer (free) and the server with its queue
    page.devices.refresh()
    key = W.device_key("http://desktop:3000")
    assert _wait(app, lambda: key in page.devices.loads and page.devices.loads[key].tasks)
    d = page.devices.loads[key]
    assert d.online and d.summary().startswith("Busy") and d.learnt_from == 1
    assert len(page.devices.cards) == 2
    page.devices.select(key)
    assert "Desktop" in page.btn_start.text() and "done around" in page.devices.verdict.text()

    # ground control points: found in the photos and handed to processing
    gs = G.GcpSet(SC.CRS, [G.Checkpoint(n, SC.ORIGIN[0] + x, SC.ORIGIN[1] + y, SC.GROUND_Z)
                           for n, x, y, _a in SC.GCPS])
    G.detect(state.project.images, gs, 0.6)
    page.gcps.gs = gs
    page.gcps._save()
    page.gcps._update()
    assert os.path.exists(tmp_path / "gcp.json") and page.gcp_file().endswith("gcp_list.txt")
    page.gcps.load()                                     # read back from the survey folder
    assert len(page.gcps.gs.marks) == len(gs.marks)

    # start: goes to the server through the batch queue with this page's settings
    page.preset.setCurrentIndex(page.preset.findData("max"))
    state.dirty = False
    gcp = page.gcp_file()
    sent_path = state.project.path
    page.start()
    path, url, kw = host.pages["batch"].sent[-1]
    assert url == "http://desktop:3000" and kw["preset"] == "max" and kw["gcp_file"] == gcp
    # the page is then free for the next flight: a new, empty survey
    assert path == sent_path and not state.project.path and not state.project.images
    assert "was sent to Desktop" in page.log.toPlainText()
    host.close()
    state.project.close()
