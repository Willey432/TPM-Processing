"""Survey library: customer -> site -> survey, previous-survey lookup, importing results."""
import os

import pytest
import numpy as np

from cairn.core import library as L
from cairn.core.project import Material, Project


def _survey(root, customer, site, day, prev=""):
    p = L.create_survey(root, customer, site, day, previous_path=prev)
    return p.path


def test_layout_grouping_and_previous(tmp_path):
    root = str(tmp_path / "lib")
    a1 = _survey(root, "Granite Co", "North Pit", "2026-09-28")
    p = Project.load(a1)
    p.materials.append(Material("Special Mix", 1600, 0, "#7a5230"))
    p.report.company = "Acme Aerial"
    p.save()
    a2 = _survey(root, "Granite Co", "North Pit", "2026-10-30", prev=a1)
    a3 = _survey(root, "granite co ", "north pit", "2026-11-29")          # spelling differs: same site
    _survey(root, "Granite Co", "South Yard", "2026-11-02")
    _survey(root, "Bluestone LLC", "Main", "2026-11-15")
    # standard folders
    assert a2 == os.path.join(root, "Granite Co", "North Pit", "Stockpiles", "2026-10-30",
                               "Granite Co_North Pit_Stockpiles_2026-10-30.tpm")
    # the new survey inherits the site's materials, colours and report details, and links back
    p2 = Project.load(a2)
    assert p2.previous_survey == os.path.abspath(a1) and p2.report.company == "Acme Aerial"
    assert p2.material("Special Mix").color == "#7a5230" and p2.report.survey_date == "2026-10-30"
    lib = L.Library([root], index_path=str(tmp_path / "idx.json"))
    lib.scan()
    groups = lib.groups()
    assert [c.name for c in groups] == ["Bluestone LLC", "Granite Co"]
    granite = groups[1]
    assert [s.site for s in granite.sites] == ["North Pit", "South Yard"]
    north = granite.sites[0]
    assert [s.date for s in north.surveys] == ["2026-11-29", "2026-10-30", "2026-09-28"]   # newest first
    prev = lib.previous_of("Granite Co", "North Pit", "2026-11-29", exclude=a3)
    assert prev.path == os.path.abspath(a2)
    assert lib.previous_of("Granite Co", "North Pit", "2026-09-28") is None
    assert lib.customers() == ["Bluestone LLC", "Granite Co"]
    assert lib.sites_of("granite co") == ["North Pit", "South Yard"]


def test_scan_cache_and_refresh(tmp_path, monkeypatch):
    root = str(tmp_path / "lib")
    a = _survey(root, "C", "S", "2026-11-01")
    lib = L.Library([root], index_path=str(tmp_path / "idx.json"))
    lib.scan()
    calls = []
    real = L.read_survey
    monkeypatch.setattr(L, "read_survey", lambda path: calls.append(path) or real(path))
    lib.scan()
    assert calls == []                                   # unchanged files come from the index
    p = Project.load(a)
    p.report.site = "Renamed site"
    p.save()
    os.utime(a, (os.path.getatime(a), os.path.getmtime(a) + 5))
    lib.scan()
    assert len(calls) == 1 and lib.surveys[0].site == "Renamed site"


def test_reports_listed(tmp_path):
    root = str(tmp_path / "lib")
    a = _survey(root, "C", "S", "2026-11-01")
    rep = os.path.join(os.path.dirname(a), "Report")
    os.makedirs(rep)
    for n in ("S_2026-11-01_Stockpiles.pdf", "S_2026-11-01_Stockpiles.csv", "S_2026-11-01_Stockpiles_Map.png"):
        open(os.path.join(rep, n), "w").close()
    info = L.read_survey(a)
    names = [os.path.basename(f) for f in info.reports()]
    assert names[0].endswith(".pdf") and len(names) == 3


def test_attach_point_cloud_builds_dsm(tmp_path):
    import laspy
    from pyproj import CRS
    root = str(tmp_path / "lib")
    p = L.create_survey(root, "C", "S", "2026-11-01")
    rng = np.random.default_rng(0)
    n = 60000
    x = 500000 + rng.random(n) * 60
    y = 4000000 + rng.random(n) * 40
    z = 100 + np.clip(5 - np.hypot(x - 500030, y - 4000020) / 2, 0, None)
    hdr = laspy.LasHeader(point_format=3, version="1.2")
    hdr.scales, hdr.offsets = [0.001] * 3, [500000, 4000000, 0]
    hdr.add_crs(CRS.from_epsg(32617))
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = x, y, z
    src = str(tmp_path / "old_cloud.laz")
    las.write(src)
    found = L.attach_results(p, src, copy=True)
    assert os.path.exists(found["dsm"]) and found["cloud"].startswith(os.path.join(p.folder, "Results"))
    assert p.cloud_path == found["cloud"] and p.dsm_path == found["dsm"]
    d = p.dsm()
    assert d is not None and d.crs.to_epsg() == 32617
    zmax = np.nanmax(d.read().data)
    assert 103.5 < zmax < 105.5


def test_files_and_folders_from_before_the_rename(tmp_path, monkeypatch):
    """The program was called Cairn: its .cairn projects and "Cairn …" folders are still used."""
    import cairn
    root = str(tmp_path / "lib")
    old = _survey(root, "Granite Co", "Yard", "2026-10-30")
    legacy = old[:-len(".tpm")] + ".cairn"                 # a survey saved by the earlier version
    os.replace(old, legacy)
    new = _survey(root, "Granite Co", "Yard", "2026-11-29", prev=legacy)
    assert new.endswith(".tpm") and cairn.is_project_file(legacy) and cairn.is_project_file("X.TPM")
    assert "*.tpm" in cairn.project_filter() and "*.cairn" in cairn.project_filter()
    lib = L.Library([root], index_path=str(tmp_path / "idx.json"))
    lib.scan()
    yard = lib.groups()[0].sites[0]
    assert [os.path.basename(s.path) for s in yard.surveys] == ["Granite Co_Yard_Stockpiles_2026-11-29.tpm",
                                                                "Granite Co_Yard_Stockpiles_2026-10-30.cairn"]
    assert Project.load(new).previous_survey == os.path.abspath(legacy)
    # a second survey the same day goes in its own folder, whichever kind of project file is there
    assert os.path.dirname(L.survey_dir(root, "Granite Co", "Yard", "2026-10-30")).endswith(os.path.join("Yard", "Stockpiles"))
    assert L.survey_dir(root, "Granite Co", "Yard", "2026-10-30").endswith("2026-10-30 (2)")
    # Documents/Cairn Surveys is kept while there is no TPM Processing Surveys folder
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    docs = tmp_path / "Documents"
    assert L.default_root() == str(docs / "TPM Processing Surveys")
    (docs / "Cairn Surveys").mkdir(parents=True)
    assert L.default_root() == str(docs / "Cairn Surveys")
    (docs / "TPM Processing Surveys").mkdir()
    assert L.default_root() == str(docs / "TPM Processing Surveys")


def test_site_history_follows_each_surveys_own_previous():
    """December was compared with October (November's piles weren't used): each pile's line follows the
    survey it was carried from, and the changes are measured against October."""
    def S(day, piles, prev=""):
        return L.SurveyInfo(path=os.path.join(os.sep, "lib", "Yard", day, f"Yard {day}.tpm"), date=day,
                            piles=piles, previous_survey=prev)

    def P(i, name, m3, prev_ids):
        return {"id": i, "name": name, "material": name, "m3": m3, "kg": m3 * 1500, "prev_ids": prev_ids}
    oc = S("2026-10-30", [P(1, "Sand", 100.0, None), P(2, "Rock", 50.0, None)])
    nov = S("2026-11-29", [P(1, "Sand", 110.0, [1]), P(5, "Gravel", 40.0, [])], prev=oc.path)
    empty = S("2026-12-01", [])                                # made, but not measured yet
    dec = S("2026-12-05", [P(1, "Sand", 130.0, [1]), P(2, "Rock", 45.0, [2]), P(3, "New pile 3", 20.0, [])],
            prev=oc.path)
    seq, tracks, ref = L.site_history([dec, empty, nov, oc])
    assert [s.date for s in seq] == ["2026-10-30", "2026-11-29", "2026-12-05"]   # (unmeasured left out)
    assert ref == 0                                            # December follows on from October
    t = {x.name: x for x in tracks}
    assert t["Sand"].m3 == [100.0, 110.0, 130.0]
    assert t["Rock"].m3 == [50.0, None, 45.0] and t["Rock"].present == [True, False, True]
    assert t["Gravel"].present == [False, True, False]
    assert t["New pile 3"].m3 == [None, None, 20.0]
    assert [x.name for x in tracks][-1] == "Gravel"            # piles that are gone come last
    # the library was moved since: the link is found by the file's name
    dec.previous_survey = os.path.join(os.sep, "old drive", "Yard 2026-10-30.tpm")
    assert L.site_history([dec, nov, oc])[2] == 0
    # a single measured survey has nothing to follow on from
    assert L.site_history([oc, empty])[2] is None


def test_point_cloud_left_in_place_and_cached(tmp_path):
    import laspy
    from cairn.core.pointcloud import load_cloud_cached
    from pyproj import CRS
    rng = np.random.default_rng(1)
    n = 40000
    x, y = 500000 + rng.random(n) * 50, 4000000 + rng.random(n) * 30
    z = 100 + np.clip(4 - np.hypot(x - 500025, y - 4000015) / 2, 0, None)
    hdr = laspy.LasHeader(point_format=3, version="1.2")
    hdr.scales, hdr.offsets = [0.001] * 3, [500000, 4000000, 0]
    hdr.add_crs(CRS.from_epsg(32617))
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = x, y, z
    src = str(tmp_path / "clouds" / "yard.laz")
    os.makedirs(os.path.dirname(src))
    las.write(src)
    p = L.create_survey(str(tmp_path / "lib"), "C", "S", "2026-11-01")
    found = L.attach_results(p, src, copy=False)               # the cloud stays where it is
    assert p.cloud_path == src and not os.path.exists(os.path.join(p.folder, "Results"))
    assert found["dsm"] == os.path.join(p.folder, "surfaces", "yard_dsm.tif") and os.path.exists(found["dsm"])
    cache = str(tmp_path / "cache")
    a = load_cloud_cached(src, 10000, cache)
    assert 8000 < a.count <= 10000 and len(os.listdir(cache)) == 1     # thinned to about 10,000
    b = load_cloud_cached(src, 10000, cache)                   # second time: from the cache
    assert b.count == a.count and np.allclose(np.sort(a.xyz[:, 2]), np.sort(b.xyz[:, 2]), atol=1e-3)
    assert abs(b.xyz[:, 0].min() - a.xyz[:, 0].min()) < 1e-3   # real coordinates, not offsets


def test_sections_new_customers_sites_and_delete(tmp_path):
    """Customer > Site > Stockpiles / Site Maps / Other Projects > date; customers and sites can be
    added before they have surveys, and deleted (only inside the library)."""
    root = str(tmp_path / "lib")
    a = L.create_survey(root, "Granite Co", "North Pit", "2026-10-30").path
    b = L.create_survey(root, "Granite Co", "North Pit", "2026-11-02", section="Site Maps").path
    assert b == os.path.join(root, "Granite Co", "North Pit", "Site Maps", "2026-11-02",
                             "Granite Co_North Pit_Site Maps_2026-11-02.tpm")
    L.add_customer(root, "Bluestone LLC")
    L.add_site(root, "Bluestone LLC", "Main Yard")
    assert all(os.path.isdir(os.path.join(root, "Bluestone LLC", "Main Yard", s)) for s in L.SECTIONS)
    lib = L.Library([root], index_path=str(tmp_path / "idx.json"))
    lib.scan()
    groups = {c.name: c for c in lib.groups()}
    assert set(groups) == {"Granite Co", "Bluestone LLC"}
    blue = groups["Bluestone LLC"]
    assert [g.site for g in blue.sites] == ["Main Yard"] and blue.sites[0].latest is None
    pit = groups["Granite Co"].sites[0]
    assert [s.path for s in pit.in_section("Stockpiles")] == [a]
    assert [s.path for s in pit.in_section("Site Maps")] == [b]
    assert lib.previous_of("Granite Co", "North Pit", "2026-12-01", section="Stockpiles").path == a
    # a survey filed before sections existed counts as Stockpiles
    old = os.path.join(root, "Granite Co", "North Pit", "2026-09-01")
    os.makedirs(old)
    p = Project(name="old")
    p.path = os.path.join(old, "old.tpm")
    p.report.customer, p.report.site = "Granite Co", "North Pit"
    p.save()
    lib.scan()
    assert next(s for s in lib.surveys if s.path == p.path).section_label == "Stockpiles"
    # delete: only inside a library folder
    with pytest.raises(ValueError):
        L.delete_folder(root, [root])
    L.delete_folder(os.path.join(root, "Bluestone LLC"), [root])
    lib.scan()
    assert [c.name for c in lib.groups()] == ["Granite Co"]
