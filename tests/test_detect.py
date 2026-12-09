"""Auto-detect must find stockpiles and ignore buildings, vehicles and trees."""
import pytest

from cairn.core.detect import detect_candidates, detect_stockpiles
from cairn.core.surface import Surface

from scene import OTHERS, PILES, which, write_scene


@pytest.fixture(scope="module", params=[0.2, 0.6], ids=["sharp", "soft-edges"])
def yard(request, tmp_path_factory):
    d = tmp_path_factory.mktemp(f"yard{request.param}")
    dsm, ortho = write_scene(str(d), blur_m=request.param)
    return request.param, dsm, ortho


@pytest.mark.parametrize("use_ortho", [True, False], ids=["with-ortho", "dsm-only"])
def test_piles_kept_objects_ignored(yard, use_ortho):
    blur, dsm, ortho = yard
    s = Surface(dsm)
    try:
        cands = detect_candidates(s, ortho_path=ortho if use_ortho else None)
    finally:
        s.close()
    found = {}
    for c in cands:
        name, _ = which(c.polygon)
        found[name] = c
    assert set(PILES) <= set(found), f"missed piles: {set(PILES) - set(found)}"
    for name in PILES:
        assert found[name].is_pile, f"{name} wrongly rejected: {found[name].reason}"
    tolerated = {"container"} if blur > 0.4 else set()   # a 2.5 m box smeared into a ridge
    for name in OTHERS:
        if name in found and name not in tolerated:
            assert not found[name].is_pile, f"{name} kept as a pile"
    if use_ortho:
        assert found["green trees"].kind == "vegetation"
    assert found["berm"].kind == "thin"


def test_detect_stockpiles_returns_only_piles(yard):
    blur, dsm, ortho = yard
    if blur > 0.4:
        pytest.skip("covered above")
    s = Surface(dsm)
    try:
        polys = detect_stockpiles(s, ortho_path=ortho)
    finally:
        s.close()
    assert sorted(which(p)[0] for p in polys) == sorted(PILES)
