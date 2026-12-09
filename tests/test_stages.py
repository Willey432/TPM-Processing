import os

from cairn.core import library as L
from cairn.core import stages as G


def _info(tmp_path, **kw):
    d = tmp_path / "Acme" / "North" / "Stockpiles" / "2026-12-01"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "s.tpm"
    p.write_text("x")
    return L.SurveyInfo(path=str(p), customer="Acme", site="North", **kw)


def test_stages_follow_the_work(tmp_path):
    s = _info(tmp_path)
    assert G.stage(s) == G.NO_DATA
    s.n_images = 50
    assert G.stage(s) == G.NEEDS_PROCESSING
    assert G.stage(s, "queued") == G.QUEUED
    assert G.stage(s, "processing") == G.PROCESSING
    dsm = tmp_path / "dsm.tif"
    dsm.write_text("x")
    s.dsm_path = str(dsm)
    assert G.stage(s) == G.NEEDS_PILES
    s.piles = [{"id": 1, "m3": 10.0}]
    s.piles_checked = "no"                      # only auto-found by the server
    assert G.stage(s) == G.NEEDS_PILES
    s.piles_checked = "yes"
    assert G.stage(s) == G.NEEDS_REPORT
    os.makedirs(G.report_dir(s.path))
    with open(os.path.join(G.report_dir(s.path), "r.pdf"), "w") as f:
        f.write("pdf")
    assert G.report_files(s.path)
    assert G.stage(s) == G.READY
    G.mark_sent(s.path)
    assert G.stage(s) == G.SENT
    G.mark_sent(s.path, False)
    assert G.stage(s) == G.READY
