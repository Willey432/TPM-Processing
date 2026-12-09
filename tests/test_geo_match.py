from types import SimpleNamespace as NS
from cairn.core import library as L


def S(path, c, s, lat, lon, date="2026-01-01", sec="Stockpiles"):
    return L.SurveyInfo(path=path, customer=c, site=s, lat=lat, lon=lon, date=date, section=sec)


def test_photo_centre():
    imgs = [NS(lat=10.0, lon=20.0), NS(lat=12.0, lon=22.0), NS(lat=None, lon=None)]
    assert L.photo_centre(imgs) == (11.0, 21.0)
    assert L.photo_centre([]) == (None, None)


def test_nearest_survey_matches_same_site_newest():
    a = S("/x/a.tpm", "Acme", "North", 40.0, -100.0, "2026-01-01")
    b = S("/x/b.tpm", "Acme", "North", 40.0003, -100.0, "2026-03-01")
    far = S("/x/c.tpm", "Other", "Far", 41.0, -100.0)
    hit = L.nearest_survey([a, b, far], 40.0001, -100.0)
    assert hit is b
    assert L.nearest_survey([far], 40.0, -100.0) is None
    assert L.nearest_survey([a], 40.0, -100.0, exclude="/x/a.tpm") is None
    assert L.nearest_survey([a], None, None) is None
