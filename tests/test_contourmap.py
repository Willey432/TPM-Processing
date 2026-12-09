"""Contour maps of a quarry: lines at a regular step, bold index lines with their elevations, drawn
from the ground surface (DTM) when there is one, saved as PDF or PNG."""
import os

import numpy as np
import pytest
from affine import Affine
from rasterio.crs import CRS

from cairn.core.contourmap import auto_interval, contour_levels, render_contour_map
from cairn.core.project import Project, Stockpile
from cairn.core.surface import write_geotiff

CELL = 0.5
X0, Y0 = 500000.0, 4100000.0


def quarry(tmp_path):
    """A pit 30 m deep in 6 benches (5 m faces at 70 deg, 6 m wide benches), a ramp, on gently sloping
    ground; the DSM also has 'trees' (that the DTM does not)."""
    n = 600                                          # 300 m square
    yy, xx = np.mgrid[0:n, 0:n] * CELL
    d = np.hypot(xx - 150, yy - 150)
    ground = 200 + 0.02 * xx
    depth = np.zeros_like(d)
    r = 40.0                                         # pit floor radius
    for k in range(6):                               # from the floor up: a face, then a bench
        face = 5 / np.tan(np.radians(70))
        depth = np.where(d > r, depth, depth)
        r_face_top = r + face
        depth += np.where(d <= r, 5.0, np.where(d < r_face_top, 5.0 * (r_face_top - d) / face, 0.0))
        r = r_face_top + 6.0
    dtm = ground - depth
    ramp = (np.abs(yy - 150) < 4) & (xx > 150)
    dtm = np.where(ramp, np.maximum(dtm, ground - np.clip(30 - (xx - 150 - 40) * 0.12, 0, 30)), dtm)
    dsm = dtm.copy()
    rng = np.random.default_rng(1)
    for _ in range(25):
        cx, cy = rng.uniform(5, 295, 2)
        if np.hypot(cx - 150, cy - 150) < 120:
            continue
        dsm += 6 * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * 2.0 ** 2))
    tr = Affine(CELL, 0, X0, 0, -CELL, Y0 + n * CELL)
    paths = []
    for name, z in (("dsm", dsm), ("dtm", dtm)):
        pth = str(tmp_path / f"{name}.tif")
        write_geotiff(pth, z[::-1], tr, CRS.from_epsg(32617))
        paths.append(pth)
    p = Project(name="Quarry", units="metric")
    p.dsm_path, p.dtm_path = paths
    p.report.site = "North pit"
    return p


def test_auto_interval():
    assert auto_interval(52) == (2.0, 5)              # a 52 ft yard: 2 ft lines, index every 10 ft
    assert auto_interval(30) == (1.0, 5)
    assert auto_interval(36) == (2.0, 5)
    assert auto_interval(60) == (2.0, 5)
    assert auto_interval(150)[0] == 5.0
    assert auto_interval(400)[0] == 20.0


def test_lines_and_little_rings():
    z = np.add.outer(np.linspace(0.5, 9.5, 200), np.zeros(200))
    z[50:53, 50:53] += 3                               # a rock: a ring a metre across
    xs = ys = np.arange(200, dtype=float)
    lines = contour_levels(z, 1.0, xs, ys, min_len=20, major_every=5)
    levels = sorted({lev for lev, _m, _xy in lines})
    assert levels == [float(v) for v in range(1, 10)]     # every step, no rings around the rock
    assert {lev for lev, m, _ in lines if m} == {5.0}


@pytest.mark.parametrize("backdrop", ["tint", "hillshade", "plain"])
def test_quarry_map(tmp_path, backdrop):
    p = quarry(tmp_path)
    out = str(tmp_path / f"pit_{backdrop}.png")
    fig, info = render_contour_map(p, out, backdrop=backdrop, dpi=60)
    assert os.path.getsize(out) > 20000
    assert info["surface"] == "dtm"                  # the ground, not the trees
    assert info["interval"] in (1.0, 2.0) and info["major_every"] == 5     # 30-odd m of relief
    assert 25 <= info["max"] - info["min"] <= 37
    texts = [t.get_text() for t in fig.axes[0].texts]
    labels = [t for t in texts if t.replace(",", "").replace(".", "").isdigit()]
    assert len(labels) >= 6                          # the index lines are written on
    step = info["interval"] * info["major_every"]
    assert {float(t.replace(",", "")) % step for t in labels} == {0.0}


def test_dsm_and_pdf_and_own_interval(tmp_path):
    p = quarry(tmp_path)
    out = str(tmp_path / "pit.pdf")
    _fig, info = render_contour_map(p, out, interval=2.0, major_every=5, surface="dsm", label_all=True,
                                    paper="tabloid", dpi=60)
    assert info["surface"] == "dsm" and info["interval"] == 2.0
    with open(out, "rb") as f:
        assert f.read(4) == b"%PDF"


def test_no_surface(tmp_path):
    with pytest.raises(ValueError):
        render_contour_map(Project(name="x"), str(tmp_path / "x.png"))


def test_pile_names_are_numbers_then_material():
    a = Stockpile(id=3, name="3", polygon=[], material="Concrete Sand")
    b = Stockpile(id=4, name="Pile 4", polygon=[], material="Unassigned")
    c = Stockpile(id=5, name="Old yard heap", polygon=[], material="Gravel")
    assert (a.own_name, a.label) == ("", "3 Concrete Sand")
    assert (b.own_name, b.label) == ("", "4")
    assert (c.own_name, c.label) == ("Old yard heap", "5 Gravel")
