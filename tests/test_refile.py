import os

from cairn.core import library as L
from cairn.core.project import Project


def _survey(folder, customer, site, day, name="s.tpm", dsm=True):
    os.makedirs(folder, exist_ok=True)
    p = Project(name=name)
    p.report.customer, p.report.site, p.report.survey_date = customer, site, day
    if dsm:
        with open(os.path.join(folder, "surface.tif"), "w") as f:
            f.write(site)
        p.dsm_path = os.path.join(folder, "surface.tif")
    p.save(os.path.join(folder, name))
    p.close()
    return os.path.join(folder, name)


def test_a_survey_in_another_sites_folder_moves_to_its_own(tmp_path):
    root = str(tmp_path)
    L.add_site(root, "Acme", "North Pit")
    wrong = os.path.join(root, "Acme", "North Pit", "Stockpiles", "2026-05-01")
    path = _survey(wrong, "Acme", "Big Quarry", "2026-05-01")
    assert L.misfiled_target(L.read_survey(path), [root])
    new = L.refile(path, [root])
    assert os.sep + os.path.join("Big Quarry", "Stockpiles") + os.sep in new
    p = Project.load(new)
    assert open(p.dsm_path).read() == "Big Quarry"
    p.close()
    assert not os.path.exists(wrong)
    assert os.path.isdir(os.path.join(root, "Acme", "North Pit"))       # the other site keeps its folder
    assert not L.misfiled_target(L.read_survey(new), [root])
    assert L.refile(new, [root]) == new


def test_two_surveys_sharing_a_folder_are_split(tmp_path):
    root = str(tmp_path)
    folder = os.path.join(root, "Acme", "North Pit", "Stockpiles", "2026-05-01")
    a = _survey(folder, "Acme", "North Pit", "2026-05-01", "a.tpm")
    b = _survey(folder, "Acme", "Big Quarry", "2026-05-01", "b.tpm", dsm=False)
    pb = Project.load(b)
    pb.dsm_path = os.path.join(folder, "surface.tif")
    pb.save()
    pb.close()
    new = L.refile(b, [root])
    assert os.path.exists(a) and not os.path.exists(b) and os.path.exists(new)
    p = Project.load(new)
    assert os.path.dirname(p.dsm_path) == os.path.dirname(new)              # its own copy now
    p.close()
    assert L.refile(a, [root]) == a                                         # filed right: left alone


def test_surveys_outside_the_library_or_without_a_site_stay(tmp_path):
    root = str(tmp_path / "lib")
    os.makedirs(root)
    out = _survey(str(tmp_path / "elsewhere"), "Acme", "Big Quarry", "2026-05-01")
    assert L.refile(out, [root]) == out
    nosite = _survey(os.path.join(root, "Acme", "North Pit", "x"), "Acme", "", "2026-05-01")
    assert L.refile(nosite, [root]) == nosite


def test_server_trash_takes_archived_photos_and_empties_after_a_week(tmp_path):
    import json
    import time
    from cairn.core import hub as H
    root, photos = tmp_path / "lib", tmp_path / "ext" / "Photos"
    sv = root / "Acme" / "Pit" / "Stockpiles" / "2026-01-01"
    sv.mkdir(parents=True)
    ph = photos / "Acme" / "Pit" / "Stockpiles" / "2026-01-01" / "Images"
    ph.mkdir(parents=True)
    (ph / "a.jpg").write_bytes(b"x" * 1000)
    (sv / "s.tpm").write_text(json.dumps({"images_dir": str(ph)}))
    other = photos / "Other" / "Images"
    other.mkdir(parents=True)
    (other / "b.jpg").write_bytes(b"y")
    H.to_trash_with_photos(str(root), "Acme/Pit/Stockpiles/2026-01-01", [str(photos)])
    assert not sv.exists() and not ph.exists() and (other / "b.jpg").exists()
    roots = [str(root), str(photos)]
    assert H.trash_size(roots) >= 1000
    assert H.empty_trash(roots) == 0                                       # kept for a week
    assert H.empty_trash(roots, now=time.time() + 8 * 24 * 3600) >= 1000    # then gone
    assert H.trash_size(roots) == 0
