"""A sample of the surface (for sending in a pile that Detect gets wrong) is one small zip with the
heights and the pile outlines in it."""
import json
import zipfile

import numpy as np
import pytest
import rasterio
from affine import Affine
from rasterio.crs import CRS

from cairn.core.exports import export_sample
from cairn.core.project import Stockpile
from cairn.core.surface import Surface, write_geotiff


def test_sample_zip(tmp_path):
    z = np.full((500, 500), 100.0)
    yy, xx = np.mgrid[0:500, 0:500]
    z += np.clip(4 - np.hypot(xx - 250, yy - 250) * 0.2 / 2, 0, None)
    tr = Affine(0.2, 0, 1000.0, 0, -0.2, 2100.0)
    write_geotiff(str(tmp_path / "dsm.tif"), z, tr, CRS.from_epsg(32617))
    s = Surface(str(tmp_path / "dsm.tif"))
    piles = [Stockpile(id=1, name="P1", polygon=[(1045, 2045), (1055, 2045), (1055, 2055), (1045, 2055)]),
             Stockpile(id=2, name="far", polygon=[(1090, 2090), (1095, 2090), (1095, 2095)])]
    out = export_sample(s, (1030, 2030, 1070, 2070), str(tmp_path / "sample.zip"), piles, note="pile 1 stops")
    with zipfile.ZipFile(out) as zf:
        assert sorted(zf.namelist()) == ["about.txt", "piles.geojson", "surface.tif"]
        zf.extractall(tmp_path / "x")
        assert "pile 1 stops" in zf.read("about.txt").decode()
        names = [f["properties"]["name"] for f in json.loads(zf.read("piles.geojson"))["features"]]
    assert names == ["P1"]
    with rasterio.open(tmp_path / "x" / "surface.tif") as ds:
        assert abs(ds.res[0] - 0.2) < 1e-9                  # full detail
        b = ds.bounds
        assert b.left <= 1030 + 0.5 and b.right >= 1070 - 0.5 and b.bottom <= 2030 + 0.5
        assert ds.crs.to_epsg() == 32617
        assert np.nanmax(ds.read(1)) > 103
    with pytest.raises(ValueError):
        export_sample(s, (5000, 5000, 5100, 5100), str(tmp_path / "none.zip"))
    s.close()
