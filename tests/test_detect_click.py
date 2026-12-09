"""The Detect tool: one pile from a click, or every pile in a box dragged over the site."""
import math

import pytest

from cairn.core.detect import NoPileHere, detect_at, detect_in_area
from cairn.core.surface import Surface
from cairn.core.volumes import compute_volume

import yard


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    path, _ = yard.write(str(tmp_path_factory.mktemp("yard")))
    s = Surface(path)
    yield s
    s.close()


@pytest.mark.parametrize("name, at", [
    ("P1 cone", "P1 cone"), ("P1 cone", (34, 40)), ("P1 cone", (29.5, 40)),     # top, flank, near the toe
    ("P2 touching P1", "P2 touching P1"), ("P3 lumpy", (99, 40)), ("P3 lumpy", (109, 40)),
    ("P4 windrow", (35, 95)), ("P5 by truck", "P5 by truck"), ("P6 big", "P6 big"), ("P6 big", (160, 110)),
    ("P7 near bench", "P7 near bench"), ("P8 against bench", "P8 against bench"), ("P10 small", "P10 small"),
])
def test_click_outlines_the_pile(site, name, at):
    c = detect_at(site, *yard.xy(at))
    assert c.kind == "pile", c.reason
    assert yard.which(c.polygon) == name
    # (the outline runs a little outside the toe, so the base sits on the floor: a small pile's
    # ring of extra cells is a bigger share of it)
    assert yard.iou(c.polygon, yard.truth(name)) > (0.85 if name == "P10 small" else 0.9)


@pytest.mark.parametrize("name", ["truck", "building"])
def test_click_on_something_else_says_what_it_is(site, name):
    c = detect_at(site, *yard.xy(name))
    assert c.kind == "structure", c.reason
    assert yard.which(c.polygon) == name


def test_click_on_the_floor_finds_nothing(site):
    with pytest.raises(NoPileHere):
        detect_at(site, *yard.xy((80, 70)))
    with pytest.raises(NoPileHere):
        detect_at(site, *yard.xy((100, 168)))            # beyond the end of the survey


def test_touching_piles_stay_apart(site):
    a = detect_at(site, *yard.xy("P1 cone"))
    b = detect_at(site, *yard.xy("P2 touching P1"))
    from shapely.geometry import Point, Polygon
    pa, pb = Polygon(a.polygon), Polygon(b.polygon)
    assert not pa.contains(Point(*yard.xy("P2 touching P1")))
    assert not pb.contains(Point(*yard.xy("P1 cone")))
    assert pa.intersection(pb).area < 0.02 * min(pa.area, pb.area)


def test_pile_cut_by_the_survey_edge_says_so(site):
    c = detect_at(site, *yard.xy("P9 at edge"))
    assert c.kind == "pile"
    assert "edge of the survey" in c.metrics["note"]
    assert not detect_at(site, *yard.xy("P1 cone")).metrics["note"]


@pytest.mark.parametrize("name, r, h", [("P7 near bench", 12, 5), ("P6 big", 35, 14), ("P10 small", 4, 1.2)])
def test_volume_from_a_click(site, name, r, h):
    c = detect_at(site, *yard.xy(name))
    v = compute_volume(site, c.polygon, "tin").net_m3
    true = math.pi * r * r * h / 3
    assert abs(v - true) < 0.03 * true, (v, true)


def _box(x0, y0, x1, y1):
    return [yard.xy((x0, y0)), yard.xy((x1, y0)), yard.xy((x1, y1)), yard.xy((x0, y1))]


def test_box_finds_the_piles_in_it(site):
    cands = detect_in_area(site, _box(22, 22, 78, 60))
    assert sorted(yard.which(c.polygon) for c in cands) == ["P1 cone", "P2 touching P1"]
    assert all(c.kind == "pile" for c in cands)


def test_box_sets_aside_what_is_not_a_pile(site):
    cands = detect_in_area(site, _box(95, 80, 130, 110))
    kinds = {yard.which(c.polygon): c.kind for c in cands}
    assert kinds == {"P5 by truck": "pile", "truck": "structure"}


def test_box_over_the_whole_yard(site):
    cands = detect_in_area(site, _box(0, 0, 260, 170))
    found = {}
    for c in cands:
        found.setdefault(yard.which(c.polygon), []).append(c)
    for name, (_xy, is_pile) in yard.PLACES.items():
        assert name in found, f"{name} not found"
        assert len(found[name]) == 1, f"{name} found {len(found[name])} times"
        c = found[name][0]
        assert (c.kind == "pile") == is_pile, f"{name}: {c.kind} {c.reason}"
        if is_pile and name != "P9 at edge":
            assert yard.iou(c.polygon, yard.truth(name)) > 0.85, name
    # the bench itself is set aside, never a pile
    assert [c.kind for c in found.get("bench", [])] in ([], ["structure"])
    assert set(found) <= set(yard.PLACES) | {"bench"}


def test_box_on_the_floor_finds_nothing(site):
    assert detect_in_area(site, _box(70, 60, 95, 80)) == []


def test_feet_crs(tmp_path):
    """A surface in US survey feet gives the same piles, measured in m."""
    path, k = yard.write(str(tmp_path), feet=True, cell=0.25)
    s = Surface(path)
    try:
        assert abs(s.unit_m - 0.3048006) < 1e-6
        c = detect_at(s, *yard.xy("P7 near bench", k))
        assert c.kind == "pile"
        assert abs(c.area_m2 - math.pi * 12 * 12) < 0.08 * math.pi * 12 * 12, c.area_m2
        assert abs(c.height_m - 4.5) < 0.3                 # (the 99th percentile of a 5 m cone)
        assert yard.iou(c.polygon, yard.truth("P7 near bench", 0.25), 0.25, k) > 0.9
        cands = detect_in_area(s, [yard.xy(p, k) for p in ((95, 80), (130, 80), (130, 110), (95, 110))])
        assert sorted(c.kind for c in cands) == ["pile", "structure"]
    finally:
        s.close()
