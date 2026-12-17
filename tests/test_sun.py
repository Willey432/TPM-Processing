"""Where the sun was when the site was flown, the shadows it cast, and their use in detection: a patch in
the shadow worked out from the sun is the pile's material in shade, a dark patch in full sun is not."""
import os
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from cairn.core import sun as SU
from cairn.core.surface import Surface, write_geotiff


def test_sun_position():
    # Huntsville, Texas, 21 June, 18:20 UTC (about 1:20 pm summer time): the sun is high, nearly south
    az, el = SU.sun_position(datetime(2026, 6, 21, 18, 20), 30.72, -95.55)
    assert 78 < el < 84 and 120 < az < 240
    # ... and at 23:30 UTC (6:30 pm) low in the west-north-west
    az, el = SU.sun_position(datetime(2026, 6, 21, 23, 30), 30.72, -95.55)
    assert 10 < el < 25 and 280 < az < 305
    # winter afternoon, 21 December 21:00 UTC (3 pm): low in the south-west
    az, el = SU.sun_position(datetime(2026, 12, 21, 21, 0), 30.72, -95.55)
    assert 15 < el < 25 and 215 < az < 240


def test_a_wall_casts_its_shadow_away_from_the_sun():
    z = np.zeros((60, 60))
    z[:, 20:22] = 2.0                                   # a wall 2 m tall running north-south, 0.5 m cells
    sh = SU.shadows(z, 0.5, 270.0, 45.0)                # sun in the west, 45 degrees up
    row = sh[30]
    assert row[22:25].all() and not row[27:].any()      # 2 m of shadow to the east of it
    assert not row[:20].any()                           # nothing on the sunny side
    assert not SU.shadows(z, 0.5, 90.0, 45.0)[30, 22:].any()


def _site(tmp_path, az=225.0, el=25.0, dark=0.45):
    """Blocks in a yard, photographed with the shadows of a sun at (az, el)."""
    cell, n = 0.25, 480
    z = np.full((n, n), 50.0)
    rng = np.random.default_rng(3)
    for _ in range(14):
        r, c = rng.integers(40, n - 60, 2)
        z[r:r + rng.integers(8, 30), c:c + rng.integers(8, 30)] += rng.uniform(1.5, 4.0)
    dsm = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(dsm, z, from_origin(500000, 3400000, cell, cell), "EPSG:32615")
    sh = SU.shadows(z - 50.0, cell, az, el)
    img = np.stack([np.full(z.shape, v) for v in (170.0, 160.0, 150.0)]) + rng.normal(0, 6, (3, n, n))
    img[:, sh] *= dark
    ortho = os.path.join(tmp_path, "ortho.tif")
    with rasterio.open(ortho, "w", driver="GTiff", width=n, height=n, count=3, dtype="uint8", crs="EPSG:32615",
                       transform=from_origin(500000, 3400000, cell, cell)) as dst:
        dst.write(np.clip(img, 1, 255).astype("uint8"))
    return dsm, ortho


def test_the_sun_is_found_from_the_shadows(tmp_path):
    dsm, ortho = _site(tmp_path)
    s = Surface(dsm)
    sun = SU.find_sun(s, ortho)
    assert sun is not None and sun.how == "shadows"
    assert abs((sun.azimuth - 225.0 + 180) % 360 - 180) <= 15 and abs(sun.elevation - 25.0) <= 10
    assert "south-west" in sun.describe()
    s.close()


def test_the_photos_time_is_used_when_it_matches_and_not_when_it_does_not(tmp_path):
    # the sun of a winter afternoon at this site, from the photos' time and place
    when = datetime(2026, 12, 21, 15, 0)                # local (the drone's clock), Central time = UTC-6
    lat, lon = 30.72, -95.55
    az, el = SU.sun_position(datetime(2026, 12, 21, 21, 0), lat, lon)
    dsm, ortho = _site(tmp_path, az, el)
    s = Surface(dsm)
    photos = [SimpleNamespace(timestamp=when.isoformat(), lat=lat, lon=lon)]
    sun = SU.find_sun(s, ortho, photos)
    assert sun.how == "photos" and abs(sun.azimuth - az) < 1 and abs(sun.elevation - el) < 1
    morning = [SimpleNamespace(timestamp="2026-12-21T09:00:00", lat=lat, lon=lon)]   # (a clock set wrong)
    sun = SU.find_sun(s, ortho, morning)
    assert sun.how == "shadows" and abs((sun.azimuth - az + 180) % 360 - 180) <= 15
    s.close()


def test_no_sun_on_an_overcast_day(tmp_path):
    dsm, ortho = _site(tmp_path, dark=1.0)
    s = Surface(dsm)
    assert SU.find_sun(s, ortho) is None
    s.close()


def test_a_survey_s_sun_is_worked_out_once(tmp_path, monkeypatch):
    dsm, ortho = _site(tmp_path)
    s = Surface(dsm)
    calls = []
    real = SU.find_sun
    monkeypatch.setattr(SU, "find_sun", lambda *a: calls.append(1) or real(*a))
    first = SU.for_survey(s, ortho)
    assert SU.for_survey(s, ortho) is first and SU.known(ortho) is first and len(calls) == 1
    s.close()


def _texture(n=80):
    """A pile's look on a grid: tan, grainy; (rows, cols, 4) as detect._ortho_texture gives it."""
    rng = np.random.default_rng(5)
    t = np.empty((n, n, 4), np.float32)
    t[..., 0] = 0.41 + rng.normal(0, 0.01, (n, n))
    t[..., 1] = 0.35 + rng.normal(0, 0.01, (n, n))
    t[..., 2] = 160 + rng.normal(0, 8, (n, n))
    t[..., 3] = 0.15 + rng.normal(0, 0.015, (n, n))
    return t


def test_a_dark_patch_in_full_sun_is_not_taken_for_shadow():
    from cairn.core.detect import texture_trim
    n, cell = 80, 0.25
    yy, xx = np.mgrid[:n, :n]
    out = (yy - 40) ** 2 + (xx - 40) ** 2 <= 36 ** 2
    core = (yy - 40) ** 2 + (xx - 40) ** 2 <= 22 ** 2
    tex = _texture(n)
    patch = out & (xx > 66)                              # at the east foot: the same colour, much darker
    tex[..., 2][patch] *= 0.55
    tex[..., 0][patch] -= 0.03                           # (a little bluer, as in shadow)
    # by brightness alone it could be shadow: kept
    kept, _ = texture_trim(out, core, tex, cell)
    assert kept[patch].mean() > 0.9
    # the sun shows nothing there to cast a shadow: it is another (darker) material, left out
    no_shade = np.zeros((n, n), bool)
    trimmed, left = texture_trim(out, core, tex, cell, light=(no_shade, np.ones((n, n))))
    assert trimmed[patch].mean() < 0.1 and left > 0.05
    assert trimmed[out & ~patch].mean() > 0.95
    # ... and where the sun does cast a shadow there, it is the pile's material in shade: kept
    shaded, _ = texture_trim(out, core, tex, cell, light=(patch | (out & (xx > 64)), np.ones((n, n))))
    assert shaded[patch].mean() > 0.9


def test_detection_uses_the_sun_of_the_survey(tmp_path):
    """Clicked on a pile whose east foot runs on into a darker material: with the sun known (and nothing
    there to cast a shadow) the outline stops at the pile's own material."""
    from cairn.core.detect import detect_at
    cell, n = 0.1, 800
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 80 - xs)
    cx, cy, r, h = 40.0, 40.0, 9.0, 4.0
    z = 10.0 + np.clip(h * (1 - np.hypot(X - cx, Y - cy) / r), 0, None)
    mound = np.clip(2.0 * (1 - np.hypot((X - (cx + r - 1.0)) / 6.0, (Y - cy) / 5.0)), 0, None)
    z = np.maximum(z, 10.0 + mound)
    dsm = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(dsm, z, from_origin(0, 80, cell, cell), "EPSG:32615")
    rng = np.random.default_rng(2)
    grain = rng.normal(0, 22, (n, n))
    img = np.stack([np.full((n, n), v) for v in (150.0, 145.0, 135.0)])
    on = np.hypot(X - cx, Y - cy) < r + 4
    for b, v in enumerate((190.0, 160.0, 115.0)):
        img[b][on] = v + grain[on]
    other = (10.0 + mound > z - 0.01) & (mound > 0.02)
    for b, k in enumerate((0.5, 0.55, 0.58)):            # the same colour, much darker: another material
        img[b][other] *= k
    ortho = os.path.join(tmp_path, "ortho.tif")
    with rasterio.open(ortho, "w", driver="GTiff", width=n, height=n, count=3, dtype="uint8", crs="EPSG:32615",
                       transform=from_origin(0, 80, cell, cell)) as dst:
        dst.write(np.clip(img, 1, 255).astype("uint8"))
    s = Surface(dsm)
    SU.remember(ortho, None)                             # (no sun known: brightness alone)
    plain = detect_at(s, cx, cy, ortho_path=ortho)
    SU.remember(ortho, SU.Sun(250.0, 60.0, "photos", 2.0))   # high in the west: no shadow on the east foot
    lit = detect_at(s, cx, cy, ortho_path=ortho)
    s.close()
    east = lambda c: max(x for x, _ in c.polygon)       # noqa: E731
    assert east(plain) > cx + r + 2.0
    assert east(lit) < cx + r + 1.0, east(lit)
