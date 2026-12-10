"""Every device sees every run: notes in the projects folder (core/livestatus)."""
import os
import types

from cairn.core import livestatus as LS
from cairn.core import stages as G


def test_a_run_on_one_device_is_seen_on_another(tmp_path):
    root = tmp_path / "TPM Projects"
    survey = root / "Acme" / "North Pit" / "Stockpiles" / "2026-12-10" / "North Pit.tpm"
    survey.parent.mkdir(parents=True)
    survey.write_text("{}")
    pub = LS.Publisher()
    assert pub.publish(str(survey), [str(root)], status="processing", progress=45, where="DESKTOP",
                       user="Jordan", customer="Acme", site="North Pit")
    assert not pub.publish(str(tmp_path / "elsewhere" / "x.tpm"), [str(root)], status="queued")
    pub.flush()

    notes = LS.read_all([str(root)])          # what another device reads
    n = notes[os.path.normcase(str(survey))]
    assert n["status"] == "processing" and n["where"] == "DESKTOP" and n["rel"].startswith("Acme/North Pit/")
    assert "Processing 45%" in LS.describe(n) and "on DESKTOP" in LS.describe(n)
    assert G.job_status_for({}, str(survey), notes) == "processing"

    info = types.SimpleNamespace(path=str(survey), dsm_path="", cloud_path="", n_images=120, piles=[], work="",
                                 section_label="Stockpiles", piles_checked="")
    assert G.stage(info, G.job_status_for({}, str(survey), notes)) == G.PROCESSING

    pub.clear(str(survey), [str(root)])
    pub.flush()
    assert LS.read_all([str(root)]) == {}
    assert G.stage(info, G.job_status_for({}, str(survey), {})) == G.NEEDS_PROCESSING


def test_repeats_are_not_rewritten_and_old_notes_are_quiet(tmp_path):
    writes = []
    pub = LS.Publisher(writer=lambda root, data, rel: writes.append(data))
    p = str(tmp_path / "a" / "s.tpm")
    for _ in range(3):
        pub.publish(p, [str(tmp_path)], status="processing", progress=10)
    pub.publish(p, [str(tmp_path)], status="processing", progress=11)
    pub.flush()
    assert len(writes) == 2
    old = {"status": "processing", "updated": "2020-01-01T00:00:00"}
    assert LS.is_quiet(old) and "not heard from" in LS.describe(old)


def test_no_surface_reason(tmp_path):
    from cairn.engine import odm
    (tmp_path / "log.txt").write_text("...\n[INFO] fast_orthophoto: True\n")
    assert "fast orthophoto" in odm.why_no_surface(str(tmp_path), str(tmp_path / "log.txt"))
    (tmp_path / "log.txt").write_text("[ERROR] Not enough supported images in /var/www/data/x/images\n")
    assert "photos" in odm.why_no_surface(str(tmp_path), str(tmp_path / "log.txt"))
    (tmp_path / "log.txt").write_text("done")
    assert "Nothing came back" in odm.why_no_surface(str(tmp_path), str(tmp_path / "log.txt"))


def test_automatic_base_picks_plane_on_even_ground_and_tin_on_uneven():
    import numpy as np
    from cairn.core.volumes import choose_base
    t = np.linspace(0, 2 * np.pi, 200, endpoint=False)
    xy = np.c_[20 * np.cos(t), 20 * np.sin(t)]
    rng = np.random.default_rng(1)
    flat = 100 + 0.02 * xy[:, 0] + rng.normal(0, 0.02, len(t))          # a sloping but even pad
    assert choose_base(xy, flat) == "plane"
    uneven = 100 + 0.8 * np.sin(2 * t) + rng.normal(0, 0.02, len(t))      # a saddle: not a plane
    assert choose_base(xy, uneven) == "tin"


def test_automatic_base_on_the_demo_site(tmp_path):
    from cairn.core.project import Project
    from cairn.demo import make_demo
    p = Project.load(make_demo(str(tmp_path)))
    for q in p.stockpiles:
        q.base_method = "auto"
    res = p.compute_piles(list(p.stockpiles))
    for _pid, r, err in res:
        assert err in (None, "") and r.auto and r.method in ("plane", "tin") and r.cut_m3 > 0


def test_pasted_tokens_are_cleaned():
    from cairn.engine.odm import NodeOdmClient, clean_token
    t = "0f3a9c2e7b1d4e8fa6c5b2d9e0f1a2b3"
    for pasted in (t, f"  {t}\n", f"Token:    {t}", f'"{t}"', f"token = {t} ", f"0f3a9c2e 7b1d4e8f a6c5b2d9e0f1a2b3"):
        assert clean_token(pasted) == t
    assert clean_token("") == "" and clean_token(None) == ""
    assert NodeOdmClient("desktop:3000", f"Token: {t}").token == t
