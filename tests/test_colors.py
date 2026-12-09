"""Custom pile/material colours and elevation colouring."""
import numpy as np

from cairn.core.elevation import ElevationRamp, ElevationStyle, elevation_rgba, plane
from cairn.core.project import Material, Project, Stockpile, ink_on, valid_color


def test_pile_and_material_colours_persist(tmp_path):
    p = Project()
    p.materials = [Material("57 Stone", 1500, 0, "#7A5230"), Material("Sand", 1600)]
    a = Stockpile(id=1, name="North 57", polygon=[(0, 0), (10, 0), (10, 10)], material="57 Stone")
    b = Stockpile(id=2, name="Bin 3", polygon=[(20, 0), (30, 0), (30, 10)], material="Sand", color="#F5D90A")
    c = Stockpile(id=3, name="Bin 4", polygon=[(40, 0), (50, 0), (50, 10)], material="Sand")
    p.stockpiles = [a, b, c]
    assert p.pile_color(a) == "#7a5230"                 # material's chosen colour
    assert p.pile_color(b) == "#f5d90a"                 # pile's own colour wins
    auto = p.pile_color(c)                              # automatic palette colour
    path = str(tmp_path / "x.cairn")
    p.save(path)
    q = Project.load(path)
    assert [q.pile_color(s) for s in q.stockpiles] == ["#7a5230", "#f5d90a", auto]
    q.stockpiles[1].color = ""                          # back to the material colour
    assert q.pile_color(q.stockpiles[1]) == auto


def test_text_contrast_and_validation():
    assert ink_on("#f5d90a") == "#0b0b0b" and ink_on("#0f4a96") == "#ffffff"
    assert valid_color("#ABCDEF") == "#abcdef" and valid_color("red") == "" and valid_color("#12345") == ""


def test_equalized_stretch_spreads_a_flat_site():
    rng = np.random.default_rng(1)
    z = 250 + rng.normal(0, 0.15, (200, 200))           # a flat yard ...
    z[90:110, 90:110] += 12                              # ... with one tall pile
    lin = ElevationRamp(z, ElevationStyle(stretch="manual", lo=float(z.min()), hi=float(z.max())))
    eq = ElevationRamp(z, ElevationStyle(stretch="equalize"))
    flat = z[:50, :50]
    # linear min-max squeezes the yard into a sliver of the colour scale, equalized uses most of it
    assert np.ptp(lin(flat)) < 0.1 and np.ptp(eq(flat)) > 0.6
    rgba, _ = elevation_rgba(z, 0.5, ElevationStyle(), None)
    assert rgba.shape == (200, 200, 4) and rgba.dtype == np.uint8


def test_detrend_removes_site_tilt():
    yy, xx = np.mgrid[0:100, 0:120].astype(float)
    z = 100 + 0.05 * xx - 0.02 * yy
    flat = z - plane(z, 1.0)
    assert np.ptp(flat) < 1e-6
