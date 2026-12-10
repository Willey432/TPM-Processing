"""Cut / fill: a live elevation (and, once compared, the grade and the cut or fill) beside the mouse.
Every computer: joins the server's library by itself, reads it again now and then, and shows runs of
surveys still on another computer."""
import os
import sys
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtTest  # noqa: E402
sys.path.insert(0, os.path.dirname(__file__))


def _wait(app, cond, secs=30):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents()
        time.sleep(0.03)
    return cond()


class _Settings:
    def __init__(self):
        self.store = {}

    def value(self, k, default=None, type=None):  # noqa: A002
        return self.store.get(k, default)

    def setValue(self, k, v):  # noqa: N802
        self.store[k] = v

    def sync(self):
        pass


def test_sampling_a_few_points_matches_the_whole_grid():
    from rasterio.transform import from_origin
    from cairn.core.surface import Grid
    rng = np.random.default_rng(0)
    d = rng.random((300, 400))
    d[::7, ::5] = np.nan
    g = Grid(d, from_origin(0, 300, 1, 1), None)
    xs, ys = rng.uniform(-3, 403, 600), rng.uniform(-3, 303, 600)
    whole = g.sample(xs, ys)                                    # (more than 64 points: the whole grid)
    few = np.concatenate([g.sample(xs[i:i + 3], ys[i:i + 3]) for i in range(0, 600, 3)])
    assert np.allclose(whole, few, equal_nan=True)


def test_cut_fill_map_shows_the_elevation_under_the_mouse(tmp_path):
    import yard
    from cairn.core.cutfill import compute_cutfill
    from cairn.core.project import Project
    from cairn.core.surface import Surface
    from cairn.gui.common import AppState
    from cairn.gui.page_cutfill import CutFillPage

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dsm, _ = yard.write(str(tmp_path))
    p = Project(name="Yard", units="metric")
    p.path = str(tmp_path / "Yard.tpm")
    p.dsm_path = dsm
    st = AppState()
    st.set_project(p)
    page = CutFillPage(st)
    page.resize(1200, 800)
    page.show()
    page.reload()
    app.processEvents()
    c = page.map.canvas
    x, y = yard.xy("P1 cone")
    c.fit((x - 30, y - 30, x + 30, y + 30))
    app.processEvents()
    at = c.mapFromScene(c.vb.mapViewToScene(QtCore.QPointF(x, y)))
    QtTest.QTest.mouseMove(c.viewport(), at)
    assert _wait(app, lambda: c.readout.isVisible(), 5)
    z = float(p.dsm().sample([x], [y])[0])
    import re
    shown = float(re.search(r"Elevation <b>([\d,.]+) m", c.readout.text()).group(1).replace(",", ""))
    assert abs(shown - z) < 0.15                                # (the mouse lands on a whole pixel)
    assert "Cut" not in c.readout.text()

    s = Surface(dsm)
    page.result = compute_cutfill(s, z - 1.0, mode="design")    # grade a metre below the cone's top here
    s.close()
    QtTest.QTest.mouseMove(c.viewport(), at + QtCore.QPoint(1, 0))
    assert _wait(app, lambda: "Cut" in c.readout.text(), 5)
    assert "Grade" in c.readout.text()

    QtWidgets.QApplication.sendEvent(c, QtCore.QEvent(QtCore.QEvent.Leave))
    assert not c.readout.isVisible()                            # off the map: nothing shown
    page.close()
    p.close()


def test_a_computer_joins_the_servers_library_by_itself(tmp_path, monkeypatch):
    from cairn.gui import library_sync as LSY
    from cairn.gui import page_projects as PP
    from cairn.gui import server_panel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    st = _Settings()
    own = str(tmp_path / "own")
    os.makedirs(own)
    st.store["library_roots"] = [own]
    monkeypatch.setattr(LSY, "settings", lambda: st)
    monkeypatch.setattr(PP, "settings", lambda: st)
    shared = str(tmp_path / "server" / "TPM Projects")
    os.makedirs(shared)
    monkeypatch.setattr(server_panel, "server_mode", lambda: True)
    sync = LSY.LibrarySync(PP.library_roots)
    sync.timer.stop()
    sync.find_timer.stop()
    sync.auto_connect([shared])
    _wait(app, lambda: False, 0.5)
    assert LSY.shared_library() == ""                          # the server holds the library itself

    monkeypatch.setattr(server_panel, "server_mode", lambda: False)
    joined = []
    sync.connected.connect(joined.append)
    sync.auto_connect([str(tmp_path / "nowhere"), shared])     # the first address can't be reached
    assert _wait(app, lambda: joined == [shared], 10)
    assert LSY.shared_library() == shared
    assert PP.library_roots() == [shared, own]                 # new surveys go to the library
    assert "Joined the shared library" in sync.last


def test_the_library_is_read_again_and_a_run_elsewhere_is_shown(tmp_path, monkeypatch):
    from cairn.core import livestatus as LS
    from cairn.core.project import Project
    from cairn.gui import liveboard
    from cairn.gui import page_projects as PP
    from cairn.gui import page_work as PW
    from cairn.gui.common import AppState

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    st = _Settings()
    lib = str(tmp_path / "lib")
    os.makedirs(lib)
    st.store["library_roots"] = [lib]
    monkeypatch.setattr(PP, "settings", lambda: st)
    monkeypatch.setattr(liveboard.LiveBoard, "roots", staticmethod(lambda: [lib]))
    state = AppState()
    pp = PP.ProjectsPage(state)
    pp.show()
    pp._scanned = True
    pp.scan()
    assert _wait(app, lambda: pp._scan_worker is not None and not pp._scan_worker.isRunning())
    app.processEvents()
    assert pp.lib.surveys == []

    # another computer adds a survey to the shared library: it shows up here at the next read
    folder = os.path.join(lib, "Acme", "North Pit", "Main", "2026-12-08")
    os.makedirs(folder)
    q = Project(name="North Pit 2026-12-08")
    q.report.customer, q.report.site, q.report.survey_date = "Acme", "North Pit", "2026-12-08"
    q.save(os.path.join(folder, "North Pit 2026-12-08.tpm"))
    pp._auto_rescan()
    assert _wait(app, lambda: len(pp.lib.surveys) == 1, 10)

    # a laptop processing a survey it hasn't copied up yet: its note is in the library, its card here
    rel = "Acme/East Pit/Main/2026-12-09/East Pit 2026-12-09.tpm"
    LS._write(lib, {"rel": rel, "device": "FIELD-LAPTOP", "status": "processing", "progress": 40,
                    "updated": __import__("datetime").datetime.now().isoformat(timespec="seconds")}, rel)
    b = liveboard.board()
    b.poll()
    assert _wait(app, lambda: any("East Pit" in k for k in b.notes), 10)

    class _Win(QtWidgets.QWidget):
        pass
    win = _Win()
    win.pages = {"projects": pp}
    page = PW.StatusPage(state, parent=win) if hasattr(PW, "StatusPage") else None
    if page is None:
        cls = next(v for v in vars(PW).values() if isinstance(v, type) and issubclass(v, PW._WorkBase)
                   and v is not PW._WorkBase)
        page = cls(state, parent=win)
    staged = page.staged()
    east = [(stg, s) for stg, s, _j in staged if s.name.startswith("East Pit")]
    assert east and east[0][0] == "processing"
    assert east[0][1].customer == "Acme" and east[0][1].site == "East Pit" and east[0][1].date == "2026-12-09"
    assert any(s.name.startswith("North Pit") for _st, s, _j in staged)
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    page.open(east[0][1].path)
    assert shown and "FIELD-LAPTOP" in shown[0]
    pp.close()


def test_a_run_note_also_goes_to_the_shared_library(tmp_path):
    from cairn.core import livestatus as LS
    own, shared = str(tmp_path / "own"), str(tmp_path / "shared")
    survey = os.path.join(own, "Acme", "Pit", "Main", "2026-12-09", "Pit.tpm")
    pub = LS.Publisher()
    assert pub.publish(survey, [own], also=[shared], status="processing", progress=10)
    pub.flush()
    rel = "Acme/Pit/Main/2026-12-09/Pit.tpm"
    assert os.path.exists(LS.note_path(own, rel)) and os.path.exists(LS.note_path(shared, rel))
    seen = LS.read_all([shared])
    assert list(seen.values())[0]["elsewhere"] is True
    pub.clear(survey, [own], also=[shared])
    pub.flush()
    assert not os.path.exists(LS.note_path(own, rel)) and not os.path.exists(LS.note_path(shared, rel))
