"""Quicker processing (OpenDroneMap's fast options, photos sent several at a time, tags read side by side)
and each survey's point cloud quality on the Projects page."""
import json
import os
import sys
import time

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(__file__))

from cairn.core import quality as Q  # noqa: E402
from cairn.engine import odm  # noqa: E402


# ------------------------------------------------------------------ faster processing
def test_fast_options_go_to_the_server_and_extra_arguments_win():
    names = {o["name"]: o["value"] for o in odm.nodeodm_options(odm.OdmOptions())}
    assert names["sfm-algorithm"] == "triangulation" and names["feature-type"] == "sift"
    own = odm.nodeodm_options(odm.OdmOptions(extra_args="--sfm-algorithm incremental"))
    assert [o["value"] for o in own if o["name"] == "sfm-algorithm"] == ["incremental"]   # once, as asked
    args = odm.odm_args(odm.OdmOptions(extra_args="--feature-type dspsift"))
    assert args.count("--feature-type") == 1 and "dspsift" in args and "--sfm-algorithm" in args
    off = {o["name"] for o in odm.nodeodm_options(odm.OdmOptions(fast=False))}
    assert "sfm-algorithm" not in off and "feature-type" not in off


def test_an_older_server_without_the_fast_options_still_takes_the_survey(monkeypatch):
    c = odm.NodeOdmClient("http://127.0.0.1:9")
    seen = []

    def init(name, opt, outputs, skip):
        seen.append(opt.fast)
        if opt.fast:
            raise odm.NodeOdmError("Invalid options: sfm-algorithm")
        return "t1"

    monkeypatch.setattr(c, "_init_task", init)
    assert c.init_task("x", odm.OdmOptions()) == "t1" and seen == [True, False]


def test_photos_go_up_several_at_a_time_and_progress_never_skips_one(tmp_path):
    from test_batch import FakeNode
    imgs = []
    for i in range(37):
        f = tmp_path / f"DJI_{i:04d}.JPG"
        Image.new("RGB", (16, 12), (i, 1, 2)).save(f)
        imgs.append(str(f))
    node = FakeNode(b"", steps=1)
    try:
        c = odm.NodeOdmClient(node.url, retries=0)
        uuid = c.init_task("Speed", odm.OdmOptions())
        seen = []
        c.upload(uuid, imgs, 0, batch=5, on_upload=lambda d, t, b, bt: seen.append(d), streams=4)
        assert node.tasks[uuid]["images"] == 37
        assert seen == sorted(seen) and seen[-1] == 37
        assert all(d % 5 == 0 or d == 37 for d in seen)       # only whole batches, from the start
        # carry on from a photo: only the rest goes up
        before = node.uploads
        c.upload(uuid, imgs, 30, batch=5, streams=4)
        assert node.uploads - before == 2
    finally:
        node.close()


def test_photo_tags_are_read_side_by_side_in_order(tmp_path):
    from cairn.core.exif import read_many
    paths = []
    for i in range(25):
        f = tmp_path / f"p{i:02d}.jpg"
        Image.new("RGB", (10 + i, 8), (0, 0, 0)).save(f)
        paths.append(str(f))
    got = []
    metas = read_many(paths, lambda d, n: got.append((d, n)))
    assert [m.width for m in metas] == [10 + i for i in range(25)]
    assert got[-1] == (25, 25)


def test_this_computer_uses_its_own_processing_server_and_its_gpu(monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from cairn.core import serverhost as SH
    from cairn.gui import page_process as PP
    assert QtWidgets
    monkeypatch.setattr(SH, "uses_gpu", lambda: None)            # no server on this PC
    assert PP.ProcessPage._own_server(object()) is None
    monkeypatch.setattr(PP, "_nvidia", None)
    monkeypatch.setattr(PP.shutil if hasattr(PP, "shutil") else __import__("shutil"), "which", lambda _n: None)
    assert PP._has_nvidia() is False


# ------------------------------------------------------------------ point cloud quality
def _stats(folder, aligned=200, total=200, gsd=1.6, area=10000.0, points=9_000_000, reproj=0.6):
    os.makedirs(os.path.join(folder, "odm_report"), exist_ok=True)
    s = {"reconstruction_statistics": {"reconstructed_shots_count": aligned, "initial_shots_count": total},
         "reprojection_errors": {"average_error": reproj},
         "odm_processing_statistics": {"average_gsd": gsd},
         "processing_statistics": {"area": area},
         "point_cloud_statistics": {"stats": {"statistic": [{"name": "X", "count": points}]}, "dense": True}}
    with open(os.path.join(folder, "odm_report", "stats.json"), "w") as f:
        json.dump(s, f)


def _project(tmp_path, rtk=50, gcp="", **stats):
    from cairn.core.exif import ImageMeta
    from cairn.core.project import Project
    odm_dir = str(tmp_path / "processing")
    _stats(odm_dir, **stats)
    p = Project(name="Q")
    p.odm_dir, p.dsm_path = odm_dir, os.path.join(odm_dir, "odm_dem", "dsm.tif")
    p.processing = {"preset": "volumetric", "gcp_file": gcp}
    p.images = [ImageMeta(path=f"{i}.jpg", name=f"{i}.jpg", rtk_flag=rtk) for i in range(10)]
    return p


def test_a_dense_fully_aligned_rtk_survey_is_good(tmp_path):
    q = Q.assess(_project(tmp_path))
    assert q["grade"] == Q.GOOD and not q["notes"]
    assert q["spacing_cm"] == pytest.approx(100 / (900 ** 0.5), rel=1e-3)          # 900 points a m²
    line = Q.summary(q)
    assert q["grade"] == "Volumetric"
    assert "processed at Volumetric" in line and "1.6 cm GSD" in line and "200/200 photos aligned" in line
    assert "RTK fixed 100%" in line


def test_what_holds_a_point_cloud_back_is_said(tmp_path):
    q = Q.assess(_project(tmp_path, aligned=180, total=200))                         # 90 % aligned
    assert q["grade"] == Q.FAIR and "20 of 200 photos are not in the model" in q["notes"][0]
    q = Q.assess(_project(tmp_path, points=150_000))                                 # a point every 26 cm
    assert q["grade"] == Q.POOR and "thin point cloud" in q["notes"][0]
    q = Q.assess(_project(tmp_path, rtk=16))                                          # no RTK fix, no GCPs
    assert q["grade"] == Q.FAIR and "RTK fixed on 0%" in q["notes"][0]
    q = Q.assess(_project(tmp_path, rtk=16, gcp="gcp_list.txt"))                      # GCPs make up for it
    assert q["grade"] == Q.GOOD
    q = Q.assess(_project(tmp_path, aligned=150, total=200))
    assert q["grade"] == Q.POOR == "Quick Look"


def test_a_point_cloud_is_never_graded_above_the_setting_it_was_processed_with(tmp_path):
    p = _project(tmp_path)
    p.processing["preset"] = "standard"
    q = Q.assess(p)
    assert q["grade"] == "Standard" and q["notes"] == ["processed at Standard quality"]
    p.processing["preset"] = "draft"
    assert Q.assess(p)["grade"] == "Quick Look"
    p.processing["preset"] = "max"
    assert Q.assess(p)["grade"] == "Volumetric"
    # a grade saved in a survey under the old names is graded again from its figures
    old = dict(Q.assess(_project(tmp_path, aligned=185, total=200)), grade="Fair")
    assert Q.grade(old)["grade"] == "Standard"


def test_a_survey_without_results_has_no_grade(tmp_path):
    from cairn.core.project import Project
    assert Q.assess(Project(name="empty")) == {}


def test_the_projects_list_carries_each_surveys_quality(tmp_path):
    from cairn.core import library as L
    p = _project(tmp_path, aligned=185, total=200)
    p.path = str(tmp_path / "Q.tpm")
    p.save()
    info = L.read_survey(p.path)
    assert info.quality["grade"] == Q.FAIR
    lib = L.Library([str(tmp_path)], index_path=str(tmp_path / "idx.json"))
    assert lib.scan()[0].quality["grade"] == Q.FAIR
    assert L.Library([str(tmp_path)], index_path=str(tmp_path / "idx.json")).scan()[0].quality["grade"] == Q.FAIR


def test_projects_page_shows_the_grade(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from cairn.gui.page_projects import quality_pill
    q = Q.assess(_project(tmp_path, points=150_000))
    lab = quality_pill(q)
    assert lab.text() == "✖ Point cloud: Quick Look" and "thin point cloud" in lab.toolTip()
    assert quality_pill({}) is None
    time.sleep(0)
    assert app


def test_a_survey_can_be_processed_again_at_a_better_quality():
    from types import SimpleNamespace
    from cairn.gui.page_projects import ProjectsPage
    pick = lambda preset, n=200: [k for k, _l in ProjectsPage._reprocess_choices(  # noqa: E731
        object(), SimpleNamespace(quality={"preset": preset} if preset else {}, n_images=n))]
    assert pick("draft") == ["volumetric", "max"]
    assert pick("standard") == ["volumetric", "max"]
    assert pick("volumetric") == ["max"]
    assert pick("max") == []
    assert pick("") == ["volumetric", "max"]                       # not known: both offered
    assert pick("standard", n=0) == []                             # no photos with the survey
