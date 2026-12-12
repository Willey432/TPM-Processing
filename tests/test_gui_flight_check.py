"""Photos & processing: no progress area on the page, the flight path checked in its own window."""
import os

from PySide6 import QtCore, QtWidgets


def _metas(folder, n, day="2026-12-11", lat0=29.6):
    from cairn.core.exif import ImageMeta
    out = []
    for i in range(n):
        p = os.path.join(folder, f"DJI_{i:04d}.JPG")
        out.append(ImageMeta(path=p, name=os.path.basename(p), timestamp=f"{day}T10:{i:02d}:00",
                             lat=lat0 + 0.0001 * (i % 5), lon=-98.3 + 0.0001 * (i // 5), alt_abs=300, alt_rel=80,
                             rtk_flag=50))
    return out


def test_the_page_has_no_progress_area_and_the_flight_path_pops_up(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from cairn.gui import page_images as PI
    from cairn.gui.common import AppState
    from cairn.gui.page_process import ProcessPage
    state = AppState()
    page = ProcessPage(state)
    page.resize(1300, 900)
    page.show()
    app.processEvents()
    for w in (page.bar, page.log, page.stage, page.photos.table, page.photos.plot):
        assert not w.isVisible()                   # (kept for the run, not on the page)

    os.makedirs(tmp_path / "a")
    os.makedirs(tmp_path / "b")
    first = _metas(str(tmp_path / "a"), 12)
    from cairn.core import exif as EX
    monkeypatch.setattr(EX, "read_image_meta", lambda p: next(m for m in first + wrong if m.path == p))
    wrong = _metas(str(tmp_path / "b"), 6, day="2026-11-02", lat0=30.1)
    monkeypatch.setattr(PI, "list_images", lambda d: [m.path for m in (first if d.endswith("a") else wrong)])
    seen = []

    def answer(button):
        def go():
            dlg = page.photos._flight_dlg
            if dlg is None:
                QtCore.QTimer.singleShot(50, go)
                return
            seen.append((dlg.windowTitle(), page.photos.plot.isVisible(), dlg.findChildren(QtWidgets.QLabel)[0].text()))
            b = next(x for x in dlg.findChildren(QtWidgets.QPushButton) if x.text() == button)
            b.click()
        QtCore.QTimer.singleShot(50, go)

    answer("Looks right")
    page.photos.import_paths([str(tmp_path / "a")])
    t0 = QtCore.QElapsedTimer()
    t0.start()
    while len(seen) < 1 and t0.elapsed() < 20000:
        app.processEvents()
    assert seen and seen[0][0] == "Check the flight path" and seen[0][1]
    assert "12 photos" in seen[0][2] and "2026-12-11" in seen[0][2]
    assert len(state.project.images) == 12
    assert not page.photos.plot.isVisible()       # not on the page

    answer("Remove these photos")                 # the wrong folder: taken out again
    page.photos.import_paths([str(tmp_path / "b")])
    while len(seen) < 2 and t0.elapsed() < 40000:
        app.processEvents()
    for _ in range(20):
        app.processEvents()
    assert len(seen) == 2 and "2026-11-02" in seen[1][2]
    assert len(state.project.images) == 12 and all("a" in os.path.dirname(m.path)[-1] for m in state.project.images)
    page.close()


def test_one_progress_figure_everywhere():
    from cairn.core import batch as B
    from cairn.core import hub as H
    from cairn.core.serverhost import ServerJob
    assert B.overall_progress(0) == 10 and B.overall_progress(100) == 90 and B.overall_progress(50) == 50
    n = H.task_notes([ServerJob("u", "Pit 2026-12-11", "LAPTOP", "running", 60, 10, 0, 1)], "DESKTOP")
    assert n[0]["progress"] == round(B.overall_progress(60))       # as the sending computer's queue shows it
