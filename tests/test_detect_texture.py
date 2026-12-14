"""A stockpile is one material: where the photo shows a different colour or texture at its foot (a low
mound of something else against it), the outline found leaves it out."""
import os

import numpy as np
import rasterio
from rasterio.transform import from_origin

from cairn.core.detect import detect_at
from cairn.core.surface import Surface, write_geotiff

CX, CY, R, H = 50.0, 50.0, 9.0, 4.0


def _scene(tmp_path, tex: bool, shadow: bool = False, other_rgb=(85.0, 80.0, 78.0)):
    cell = 0.1
    n = 1000
    xs = (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, 100 - xs)
    z = 10.0 + np.clip(H * (1 - np.hypot(X - CX, Y - CY) / R), 0, None)
    # a low, wide mound of another material against the pile's east foot
    # (its top runs into the pile's side, so by shape alone it looks like part of the pile's slope)
    other = np.clip(2.2 * (1 - np.hypot((X - (CX + R - 1.0)) / 6.0, (Y - CY) / 5.0)), 0, None)
    z = np.maximum(z, 10.0 + other)
    dsm = os.path.join(tmp_path, "dsm.tif")
    write_geotiff(dsm, z, from_origin(0, 100, cell, cell), "EPSG:32615")
    # the photo, at 2.5 cm: tan gravel with grain on the pile, dark smooth fill on the mound, plain yard
    m = 4
    fx = (np.arange(n * m) + 0.5) * cell / m
    FX, FY = np.meshgrid(fx, 100 - fx)
    rng = np.random.default_rng(1)
    yard = np.stack([np.full(FX.shape, 150.0), np.full(FX.shape, 145.0), np.full(FX.shape, 135.0)])
    pile = np.hypot(FX - CX, FY - CY) < R
    cone = 10.0 + np.clip(H * (1 - np.hypot(FX - CX, FY - CY) / R), 0, None)
    mound_z = 10.0 + np.clip(2.2 * (1 - np.hypot((FX - (CX + R - 1.0)) / 6.0, (FY - CY) / 5.0)), 0, None)
    mound = (mound_z > cone + 0.01) & (mound_z > 10.02)
    pile = pile & ~mound
    grain = rng.normal(0, 25, FX.shape)
    img = yard.copy()
    for b, v in enumerate((190.0, 160.0, 115.0)):                  # tan gravel, grainy
        img[b][pile] = v + grain[pile]
    for b, v in enumerate(other_rgb if tex else (190.0, 160.0, 115.0)):
        img[b][mound] = v + (rng.normal(0, 3, mound.sum()) if tex else grain[mound])
    if shadow:
        # the pile's west half in shadow: much darker, and bluer (lit by the sky), the same gravel
        dark = pile & (FX < CX)
        for b, k in enumerate((0.38, 0.45, 0.5)):
            img[b][dark] *= k
    ortho = os.path.join(tmp_path, "ortho.tif")
    with rasterio.open(ortho, "w", driver="GTiff", width=n * m, height=n * m, count=3, dtype="uint8",
                       crs="EPSG:32615", transform=from_origin(0, 100, cell / m, cell / m)) as dst:
        dst.write(np.clip(img, 1, 255).astype("uint8"))
    return dsm, ortho


def _east(c):
    return max(x for x, _ in c.polygon)


def test_a_different_material_at_the_foot_is_left_out(tmp_path):
    dsm, ortho = _scene(tmp_path, tex=True)
    s = Surface(dsm)
    shape_only = detect_at(s, CX, CY)
    with_photo = detect_at(s, CX, CY, ortho_path=ortho)
    s.close()
    assert _east(shape_only) > CX + R + 2.5          # by shape alone it runs on over the mound
    assert _east(with_photo) < CX + R + 0.5, _east(with_photo)
    assert min(x for x, _ in with_photo.polygon) < CX - R + 1.0   # the rest of the toe is kept


def test_the_same_material_is_kept(tmp_path):
    dsm, ortho = _scene(tmp_path, tex=False)
    s = Surface(dsm)
    shape_only = detect_at(s, CX, CY)
    with_photo = detect_at(s, CX, CY, ortho_path=ortho)
    s.close()
    assert abs(_east(with_photo) - _east(shape_only)) < 1.0


def test_a_pile_half_in_shadow_is_one_pile_wherever_it_is_clicked(tmp_path):
    """Sun or shadow, it is one material: clicked in the shadow the sunlit half is kept, and clicked in the sun
    the shaded half is."""
    dsm, ortho = _scene(tmp_path, tex=False, shadow=True)
    s = Surface(dsm)
    shape_only = detect_at(s, CX, CY)
    in_shadow = detect_at(s, CX - 4.0, CY, ortho_path=ortho)
    in_sun = detect_at(s, CX + 4.0, CY, ortho_path=ortho)
    s.close()
    for c in (in_shadow, in_sun):
        assert abs(_east(c) - _east(shape_only)) < 1.0, _east(c)
        assert min(x for x, _ in c.polygon) < CX - R + 1.0
        assert c.area_m2 > 0.95 * shape_only.area_m2, (c.area_m2, shape_only.area_m2)


def test_another_material_is_left_out_whether_clicked_in_sun_or_shadow(tmp_path):
    dsm, ortho = _scene(tmp_path, tex=True, shadow=True, other_rgb=(60.0, 75.0, 95.0))   # a bluish-grey fill
    s = Surface(dsm)
    for x in (CX - 4.0, CX + 4.0):
        c = detect_at(s, x, CY, ortho_path=ortho)
        assert CX + R - 1.5 < _east(c) < CX + R + 0.5, (x, _east(c))
        assert min(px for px, _ in c.polygon) < CX - R + 1.0
    s.close()
