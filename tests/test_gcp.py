"""Ground control points: projecting into photos, finding the targets, gcp_list.txt."""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))

from cairn.core import gcp as G
from cairn.core.accuracy import Checkpoint


def test_camera_axes_nadir():
    right, up, fwd = G.camera_axes(0.0, -90.0)
    assert np.allclose(fwd, [0, 0, -1]) and np.allclose(up, [0, 1, 0]) and np.allclose(right, [1, 0, 0])
    right, up, fwd = G.camera_axes(90.0, -90.0)        # heading east: the top of the photo points east
    assert np.allclose(up, [1, 0, 0]) and np.allclose(right, [0, -1, 0])


def test_checker_response_peaks_on_the_centre():
    rng = np.random.default_rng(0)
    img = rng.normal(120, 10, (200, 200))
    img[80:100, 90:110] = 30
    img[100:120, 110:130] = 30
    img[80:100, 110:130] = 230
    img[100:120, 90:110] = 230
    hit = G.find_target(img, 95, 95, 60, 40)
    assert hit is not None and abs(hit[0] - 110) < 1.5 and abs(hit[1] - 100) < 1.5 and hit[2] > 4


def test_finds_targets_in_photos_and_writes_gcp_list(tmp_path):
    import gcp_scene as S
    metas, fpx = S.make_photos(str(tmp_path / "photos"))
    pts = [Checkpoint(n, S.ORIGIN[0] + x, S.ORIGIN[1] + y, S.GROUND_Z) for n, x, y, _a in S.GCPS]
    gs = G.GcpSet(S.CRS, pts)
    G.detect(metas, gs, target_m=0.6)
    names = {k.gcp for k in gs.marks}
    assert names == {"GCP1", "GCP2", "GCP3", "GCP4"}
    # each mark is on the target's centre in its photo (truth: the photos' real, unperturbed poses)
    W, H = 1600, 1200
    k_ok = 0
    for k in gs.marks:
        idx = int(k.image[4:8])
        i, j = divmod(idx, 3)
        cx, cy = S.ORIGIN[0] + 20 + 25 * i, S.ORIGIN[1] + 15 + 20 * j
        p = gs.point(k.gcp)
        tu, tv = S.truth_pixel((cx, cy), 10.0, 60.0, (W, H), fpx, p.x, p.y)
        assert math.hypot(k.u - tu, k.v - tv) < 2.0, (k, tu, tv)
        k_ok += 1
    assert k_ok >= 8
    out = tmp_path / "gcp_list.txt"
    n = G.write_gcp_list(str(out), gs)
    lines = out.read_text().splitlines()
    assert lines[0] == "EPSG:32617" and len(lines) == n + 1
    back = G.read_gcp_list(str(out), metas)
    assert len(back.points) == 4 and len(back.marks) == n
    assert back.marks[0].path.endswith(".JPG")
    assert "4 GCPs" in G.summary(back)


def test_hand_marks_are_kept(tmp_path):
    import gcp_scene as S
    metas, _fpx = S.make_photos(str(tmp_path / "photos"), n=(1, 1))
    pts = [Checkpoint("GCP1", S.ORIGIN[0] + 20, S.ORIGIN[1] + 15, S.GROUND_Z)]
    hand = G.Mark("GCP1", metas[0].name, metas[0].path, 10.0, 20.0, 0.0, auto=False)
    gs = G.GcpSet(S.CRS, pts, [hand])
    G.detect(metas, gs)
    assert hand in gs.marks and len(gs.marks_of("GCP1")) == 1


def test_save_load_and_hand_mark_candidates(tmp_path):
    import gcp_scene as S
    metas, _ = S.make_photos(str(tmp_path / "photos"))
    pts = [Checkpoint(n, S.ORIGIN[0] + x, S.ORIGIN[1] + y, S.GROUND_Z) for n, x, y, _a in S.GCPS]
    gs = G.GcpSet(S.CRS, pts)
    G.detect(metas, gs, target_m=0.6)
    gs.marks[0].use = False
    G.save_set(str(tmp_path / "gcp.json"), gs, {"target_m": 0.6})
    back, extra = G.load_set(str(tmp_path / "gcp.json"))
    assert extra["target_m"] == 0.6 and back.crs == S.CRS and len(back.points) == 4
    assert [(k.gcp, k.image, round(k.u, 2), k.use) for k in back.marks] == \
           [(k.gcp, k.image, round(k.u, 2), k.use) for k in gs.marks]
    c = G.candidates(metas, gs, "GCP1", 8)                  # photos that should show GCP1, for marking by hand
    assert c and all(k.gcp == "GCP1" and not k.use for k in c)
    assert all(0 <= k.u < 1600 and 0 <= k.v < 1200 for k in c)
