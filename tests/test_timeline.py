"""Month to month: surveys in time order, points from a surface, and the screen split."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))

from cairn.core import library as L
from cairn.core import timeline as TL


def test_month_label():
    assert TL.month_label("2026-04-17") == "April 2026"
    assert TL.month_label("2026-04-17", short=True) == "Apr 2026"
    assert TL.month_label("") == "No date"


def test_moments_order_and_same_month(tmp_path):
    from months_scene import make
    paths = make(str(tmp_path))
    surveys = [L.read_survey(p) for p in reversed(paths)]
    extra = L.read_survey(paths[1])
    extra.path = paths[1] + "x"
    extra.date = "2026-10-28"
    ms = TL.moments(surveys + [extra])
    assert [m.date for m in ms] == ["2026-09-14", "2026-10-12", "2026-10-28", "2026-11-16"]
    assert ms[0].label == "September 2026" and ms[1].label == "12 October 2026"
    assert all(m.source == "surface" for m in ms)
    # a survey with nothing to show is left out
    empty = L.SurveyInfo(path=str(tmp_path / "none.tpm"), date="2026-12-01")
    assert len(TL.moments(surveys + [empty])) == 3


def test_surface_points_and_overlap(tmp_path):
    from months_scene import make
    paths = make(str(tmp_path))
    a, b = (L.read_survey(p) for p in paths[:2])
    ca = TL.surface_points(a.dsm_path, a.ortho_path, max_points=40_000)
    cb = TL.load_points(TL.moments([b])[0], 40_000)
    assert 20_000 < ca.count <= 45_000 and ca.rgb is not None and ca.rgb.shape == (ca.count, 3)
    assert TL.overlap(ca, cb) > 0.95
    o = TL.common_origin(ca, cb)
    assert abs(o[2] - np.percentile(ca.xyz[:, 2], 1)) < 1.0
    moved = TL.Cloud(cb.xyz + np.array([5000.0, 0, 0]), None)
    assert TL.overlap(ca, moved) == 0.0


def test_split_side_follows_the_screen():
    pts = np.array([[-0.9, 0, 0], [-0.1, 0, 0], [0.1, 0, 0], [0.9, 0, 0]], np.float32)
    eye = np.eye(4)                                   # clip = position, w = 1
    assert TL.split_side(pts, eye, 0.5).tolist() == [True, True, False, False]
    assert TL.split_side(pts, eye, 0.0).tolist() == [False] * 4
    assert TL.split_side(pts, eye, 1.0).tolist() == [True] * 4
    assert TL.split_side(pts, eye, 0.3).tolist() == [True, False, False, False]
    # perspective: w grows with depth, so the same screen line passes through farther points further out
    persp = np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 1, 0]], float)
    far = np.array([[0.5, 0, 2.0], [0.5, 0, 0.5]], np.float32)     # ndc x = 0.25 and 1.0
    assert TL.split_side(far, persp, 0.75).tolist() == [True, False]
