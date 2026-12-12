"""Failed surveys can be dealt with and cleared off the Processing queue: Retry and Clear on each failed
card, Clear on another device's failed notice, and Clear failed for all of them at once."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))

from test_shared_library import _Settings, appdata  # noqa: E402,F401


def _buttons(page, text):
    from PySide6 import QtWidgets
    return [b for b in page.findChildren(QtWidgets.QPushButton) if b.text() == text and b.isVisibleTo(page)]


def test_failed_surveys_can_be_retried_or_cleared(tmp_path, monkeypatch, appdata):  # noqa: F811
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    import cairn.gui.main_window  # noqa: F401  (every page module imported before settings is swapped)
    from cairn.gui import common
    from cairn.gui import page_batch as PB
    from cairn.gui import server_panel
    from cairn.gui.liveboard import board
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    _Settings.store = {}
    monkeypatch.setattr(common, "settings", lambda: _Settings(tmp_path))
    monkeypatch.setattr(PB, "settings", lambda: _Settings(tmp_path))
    monkeypatch.setattr(server_panel, "server_mode", lambda: False)
    page = PB.BatchPage(common.AppState())
    page.q.nodes = []
    for site in ("Conroe", "Ardmore", "Baytown"):
        (tmp_path / site).mkdir()
        j = page.q.add_job(site, str(tmp_path / site))
        if site != "Baytown":
            j.status, j.message = "failed", "Access is denied"
    note = {"path": str(tmp_path / "elsewhere" / "West SA"), "site": "West SA", "status": "failed",
            "error": "No images found", "device": "DESKTOP-OTHER", "job": "zz", "updated": "2026-12-11T09:00:00"}
    b = board()
    monkeypatch.setattr(b, "poll", lambda *a: None)             # only the notes set here
    b._done.disconnect(b._take)                                 # (and none from a refresh still under way)
    b._rdone.disconnect(b._rtake)
    for _ in range(10):                                         # nor one already waiting in the event queue
        app.processEvents()
        time.sleep(0.01)
    b.remote = {os.path.normcase(note["path"]): note}
    b.local = {}
    b._merge()
    page.resize(1300, 800)
    page.show()
    page._dirty = True
    page._tick()
    app.processEvents()
    assert page.kpis["failed"].text() == "3"
    assert page.btn_clear_failed.isEnabled()
    assert len(_buttons(page, "Retry")) == 2
    assert len(_buttons(page, "Clear")) == 3                  # two own failed cards + the other device's notice

    # one retried: it waits again, its error gone
    conroe = next(j for j in page.q.jobs if j.site == "Conroe")
    page._retry_id(conroe.id)
    assert page.q.job(conroe.id).status == "queued"

    # everything that failed, cleared at once; the waiting surveys stay
    assert [n["site"] for n in page._failed_notes()] == ["West SA"]
    page.clear_failed()
    assert b.dismissed
    page._tick()
    app.processEvents()
    assert sorted(j.site for j in page.q.jobs) == ["Baytown", "Conroe"]
    assert not b.notes
    assert page.kpis["failed"].text() == "0"
    assert not page.btn_clear_failed.isEnabled()
    # a notice cleared here stays hidden when the same note comes back from the hub
    b.remote = {os.path.normcase(note["path"]): dict(note)}
    b._merge()
    assert not b.notes
    b.remote = {os.path.normcase(note["path"]): dict(note, updated="2026-12-11T10:00:00")}
    b._merge()
    assert b.notes                                              # a new failure shows again
    b.notes, b.remote, b.dismissed = {}, {}, {}
    b._done.connect(b._take)
    b._rdone.connect(b._rtake)
    b._busy = b._rbusy = False          # a read that finished while unplugged would leave it "busy" for good
    page.shutdown()
    page.close()
