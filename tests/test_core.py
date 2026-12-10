"""Core engine tests. Run:  python -m pytest -q"""
import csv
import io
import math
import os

import numpy as np
import pytest
from affine import Affine
from rasterio.crs import CRS

from cairn.core import units as U
from cairn.core.cutfill import compute_cutfill
from cairn.core.landxml import DesignPlane, read_landxml, write_landxml
from cairn.core.surface import Surface, write_geotiff
from cairn.core.volumes import compute_volume

CRS_UTM = CRS.from_epsg(32617)
X0, Y0 = 500000.0, 3900080.0


def circle(cx, cy, r, n=72):
    return [(cx + r * math.cos(t), cy + r * math.sin(t)) for t in np.linspace(0, 2 * math.pi, n, endpoint=False)]


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """Tilted pad with a cone (r=12, h=6) and a frustum, 5 cm grid, 1 cm noise."""
    d = tmp_path_factory.mktemp("site")
    cell = 0.05
    W, H = 1600, 1600
    tr = Affine(cell, 0, X0, 0, -cell, Y0)
    xs = X0 + (np.arange(W) + 0.5) * cell
    ys = Y0 - (np.arange(H) + 0.5) * cell
    X, Y = np.meshgrid(xs, ys)
    ground = 200 + 0.02 * (X - X0) - 0.015 * (Y - Y0)
    cone = np.clip(6 * (1 - np.hypot(X - (X0 + 20), Y - (Y0 - 20)) / 12), 0, None)
    d2 = np.hypot(X - (X0 + 55), Y - (Y0 - 55))
    fr = np.clip(np.where(d2 < 4, 4, 4 * (11 - d2) / 7), 0, None)
    z = ground + cone + fr + np.random.default_rng(0).normal(0, 0.01, X.shape)
    write_geotiff(str(d / "dsm.tif"), z, tr, CRS_UTM)
    write_geotiff(str(d / "ground.tif"), ground, tr, CRS_UTM)
    # a "truck" (2.5 m tall box) parked across the cone's boundary line
    zt = z.copy()
    box = (np.abs(X - (X0 + 20 + 13.5)) < 2.5) & (np.abs(Y - (Y0 - 20)) < 1.2)
    zt[box] += 2.5
    write_geotiff(str(d / "dsm_truck.tif"), zt, tr, CRS_UTM)
    return {"dir": d, "cone_true": math.pi * 144 * 6 / 3,
            "fr_true": math.pi * 4 / 3 * (121 + 44 + 16)}


def test_units():
    assert abs(U.US.volume_from_m3(U.M3_PER_YD3) - 1) < 1e-12
    assert abs(U.US.density_to_kgm3(1.0) - 1186.55) < 0.1
    assert abs(U.US.density_from_kgm3(U.US.density_to_kgm3(1.4)) - 1.4) < 1e-12
    assert U.nice_step(237, 1) in (250, 200)


@pytest.mark.parametrize("method", ["tin", "plane"])
def test_cone_and_frustum(site, method):
    s = Surface(str(site["dir"] / "dsm.tif"))
    a = compute_volume(s, circle(X0 + 20, Y0 - 20, 13.5), method)
    b = compute_volume(s, circle(X0 + 55, Y0 - 55, 12.5), method)
    assert abs(a.cut_m3 / site["cone_true"] - 1) < 0.005, a.cut_m3
    assert abs(b.cut_m3 / site["fr_true"] - 1) < 0.005, b.cut_m3
    assert a.fill_m3 < 0.01 * a.cut_m3
    assert abs(a.max_height_m - 6) < 0.1
    assert a.uncertainty_m3 > 0
    s.close()


def test_reference_and_fixed_base(site):
    s = Surface(str(site["dir"] / "dsm.tif"))
    g = Surface(str(site["dir"] / "ground.tif"))
    a = compute_volume(s, circle(X0 + 20, Y0 - 20, 13.5), "surface", reference=g)
    assert abs(a.cut_m3 / site["cone_true"] - 1) < 0.005
    # fixed base at the lowest ground point under the pile: volume >= true
    low = compute_volume(s, circle(X0 + 20, Y0 - 20, 13.5), "lowest")
    f = compute_volume(s, circle(X0 + 20, Y0 - 20, 13.5), "fixed", fixed_elevation=low.base_min)
    assert abs(f.cut_m3 - low.cut_m3) / low.cut_m3 < 0.01
    assert f.cut_m3 > site["cone_true"]
    with pytest.raises(ValueError):
        compute_volume(s, circle(X0 + 20, Y0 - 20, 13.5), "fixed")
    s.close()
    g.close()


def test_truck_on_toe_is_rejected(site):
    s = Surface(str(site["dir"] / "dsm_truck.tif"))
    poly = circle(X0 + 20, Y0 - 20, 13.5, n=120)
    r = compute_volume(s, poly, "tin")
    # truck volume inside the boundary is real material on the surface (~2.5*2.4*~1 m3),
    # but the base must not be lifted by it: error stays small
    assert r.toe_rejected > 0
    assert abs(r.cut_m3 / site["cone_true"] - 1) < 0.03, r.cut_m3
    s.close()


def test_polygon_outside_raises(site):
    s = Surface(str(site["dir"] / "dsm.tif"))
    with pytest.raises(ValueError):
        compute_volume(s, circle(X0 - 500, Y0 - 500, 5), "tin")
    s.close()


def test_cutfill_design_and_change(site, tmp_path):
    s = Surface(str(site["dir"] / "ground.tif"))
    # design plane 0.5 m below the tilted ground over a 20 x 20 m box -> 200 m3 cut
    box = [(X0 + 40, Y0 - 10), (X0 + 60, Y0 - 10), (X0 + 60, Y0 - 30), (X0 + 40, Y0 - 30)]
    plane = DesignPlane(elevation=200 - 0.5, x0=X0, y0=Y0, slope_x=0.02, slope_y=-0.015)
    r = compute_cutfill(s, plane, "design", box, cell=0.1)
    assert abs(r.total.cut_m3 - 200) < 2, r.total.cut_m3
    assert r.total.fill_m3 < 1
    # change mode: dsm (with piles) vs ground -> all "fill" (material added)
    cur = Surface(str(site["dir"] / "dsm.tif"))
    r2 = compute_cutfill(cur, s, "change", None, cell=0.1, tolerance_m=0.05)
    assert abs(r2.total.fill_m3 / (site["cone_true"] + site["fr_true"]) - 1) < 0.02
    assert r2.total.cut_m3 < 5
    # constant elevation reference
    r3 = compute_cutfill(s, 190.0, "design", box, cell=0.1)
    assert r3.total.cut_m3 > 0 and r3.total.fill_m3 == 0
    s.close()
    cur.close()


def test_landxml_roundtrip(tmp_path):
    gx, gy = np.meshgrid(np.linspace(0, 10, 6), np.linspace(0, 10, 6))
    pts = np.c_[gx.ravel() + X0, gy.ravel() + Y0, 100 + 0.1 * gx.ravel()]
    tris = []
    for j in range(5):
        for i in range(5):
            a = j * 6 + i
            tris += [(a, a + 1, a + 6), (a + 1, a + 7, a + 6)]
    f = tmp_path / "d.xml"
    write_landxml(str(f), pts, np.array(tris), name="Pad")
    tin = read_landxml(str(f))
    assert tin.name == "Pad"
    v = tin.sample([X0 + 5], [Y0 + 5])[0]
    assert abs(v - 100.5) < 1e-6
    assert np.isnan(tin.sample([X0 - 1], [Y0 - 1])[0])
    # imperial file read into metre CRS: z scaled
    write_landxml(str(f), pts, np.array(tris), imperial=True)
    tin2 = read_landxml(str(f), target_unit_m=1.0)
    assert abs(tin2.sample([X0 + 5], [Y0 + 5])[0] - 100.5 * U.M_PER_US_SURVEY_FT) < 1e-6


def test_exif_dji_xmp(tmp_path):
    from PIL import Image
    from cairn.core.exif import read_image_meta, summarize
    im = Image.new("RGB", (64, 48), "gray")
    exif = Image.Exif()
    exif[0x010F] = "DJI"
    exif[0x0110] = "M3E"
    gps = {1: "N", 2: (35.0, 30.0, 36.0), 3: "W", 4: (80.0, 15.0, 0.0), 5: 0, 6: 312.5}
    exif[0x8825] = gps
    xmp = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description '
           'drone-dji:AbsoluteAltitude="+310.25" drone-dji:RelativeAltitude="+80.10" '
           'drone-dji:GimbalPitchDegree="-90.0" drone-dji:RtkFlag="50" drone-dji:RtkStdLon="0.012" '
           'drone-dji:RtkStdLat="0.016" drone-dji:RtkStdHgt="0.025"/></rdf:RDF></x:xmpmeta>')
    f = tmp_path / "DJI_0001.JPG"
    im.save(str(f), exif=exif, xmp=xmp.encode())
    m = read_image_meta(str(f))
    assert m.make == "DJI"
    assert abs(m.lat - 35.51) < 1e-9 and abs(m.lon + 80.25) < 1e-9
    assert m.alt_abs == pytest.approx(310.25)
    assert m.alt_rel == pytest.approx(80.10)
    assert m.rtk_flag == 50 and m.is_rtk_fixed
    assert m.rtk_std_h == pytest.approx(0.02)
    s = summarize([m])
    assert s.rtk_fixed_pct == 100.0


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    from cairn.demo import make_demo
    d = tmp_path_factory.mktemp("demo")
    return make_demo(str(d), cell=0.15)


def test_demo_volumes_and_detect(demo):
    from cairn.core.project import Project
    from cairn.core.detect import detect_stockpiles
    from cairn.demo import PILES, analytic_volume
    p = Project.load(demo)
    for pile, (_n, _m, kind, _cx, _cy, prm) in zip(p.stockpiles, PILES):
        tv = analytic_volume(kind, prm)
        tol = 0.06 if prm.get("rough") else 0.02
        assert abs(pile.result.cut_m3 / tv - 1) < tol, (pile.name, pile.result.cut_m3, tv)
    polys = detect_stockpiles(p.dsm())
    assert len(polys) == len(PILES)
    p.close()


def test_project_roundtrip_and_reports(demo, tmp_path):
    from cairn.core.project import Project
    from cairn.core.reports import export_stockpile_report, totals
    p = Project.load(demo)
    p.save(str(tmp_path / "copy.cairn"))
    q = Project.load(str(tmp_path / "copy.cairn"))
    assert len(q.stockpiles) == len(p.stockpiles)
    assert q.dsm() is not None
    assert q.stockpiles[0].result.cut_m3 == pytest.approx(p.stockpiles[0].result.cut_m3)
    files = export_stockpile_report(q, str(tmp_path / "out"), dpi=60)
    exts = sorted(os.path.splitext(f)[1] for f in files)
    assert exts == [".csv", ".pdf", ".png", ".xlsx"]
    for f in files:
        assert os.path.getsize(f) > 1000
    csv_path = [f for f in files if f.endswith(".csv")][0]
    with open(csv_path, encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    total_row = [r for r in rows if r and r[0] == "TOTAL"][0]
    header = [r for r in rows if r and r[0] == "Pile #"][0]
    vol = float(total_row[header.index("Volume (yd³)")])
    assert vol == pytest.approx(totals(q)["volume"], rel=1e-3)
    p.close()
    q.close()


def test_odm_commands(tmp_path):
    from cairn.engine import odm
    opt = odm.OdmOptions(preset="volumetric", gps_accuracy_m=0.05, extra_args="--matcher-neighbors 12")
    args = odm.odm_args(opt)
    assert "--dsm" in args and "--dtm" in args and "--cog" in args
    assert args[args.index("--pc-quality") + 1] == "high"
    assert args[args.index("--gps-accuracy") + 1] == "0.05"
    assert args[-2:] == ["--matcher-neighbors", "12"]
    cmd = odm.docker_command(str(tmp_path), opt, image_dir=str(tmp_path / "imgs"))
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert "opendronemap/odm" in cmd and "--project-path" in cmd
    assert odm.stage_from_line("[INFO]    Running opensfm stage")[0] == 5
    assert odm.stage_from_line("ODM app finished - Mon")[0] == 100
    (tmp_path / "odm_dem").mkdir()
    (tmp_path / "odm_dem" / "dsm.tif").write_bytes(b"x")
    assert odm.collect_outputs(str(tmp_path))["dsm"].endswith("dsm.tif")
    names = {o["name"] for o in odm.nodeodm_options(opt)}
    assert {"dsm", "dtm", "pc-quality"} <= names


def test_photos_are_gathered_for_docker(tmp_path):
    from cairn.engine import odm
    a, b = tmp_path / "card" / "100MEDIA", tmp_path / "card" / "101MEDIA"
    a.mkdir(parents=True); b.mkdir(parents=True)
    for d in (a, b):
        (d / "DJI_0001.JPG").write_bytes(b"x" * 10)
    (a / "notes.txt").write_text("x")
    wd = tmp_path / "survey"
    img = odm.prepare_workspace(str(wd), [str(a / "DJI_0001.JPG"), str(b / "DJI_0001.JPG")])
    assert odm.count_images(img) == 2
    assert odm.count_images(str(tmp_path / "missing")) == 0
    cmd = odm.docker_command(str(wd), odm.OdmOptions())
    assert ":/datasets/code/images:ro" not in " ".join(cmd)
