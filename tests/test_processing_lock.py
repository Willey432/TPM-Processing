"""While a folder is being processed its results stay closed (on Windows ODM cannot replace an open
file), and earlier results are checked before a run starts."""
import os

import numpy as np
from affine import Affine
from rasterio.crs import CRS

from cairn.core.project import Project
from cairn.core.surface import write_geotiff
from cairn.engine import odm


def test_results_stay_closed_while_processing(tmp_path):
    wd = tmp_path / "processing"
    dsm = wd / "odm_dem" / "dsm.tif"
    write_geotiff(str(dsm), np.full((20, 20), 5.0), Affine(1, 0, 0, 0, -1, 20), CRS.from_epsg(32617))
    p = Project(name="t")
    p.dsm_path = str(dsm)
    assert p.dsm() is not None
    p.close()
    p._hold_dir = str(wd)
    assert p.dsm() is None and not p._cache        # nothing in the folder being processed is opened
    p._hold_dir = ""
    assert p.dsm() is not None
    p.close()
    assert odm.locked_outputs(str(wd)) == []
    assert os.path.exists(dsm) and not os.path.exists(str(dsm) + ".tpm_check")
    assert odm.locked_outputs(str(tmp_path / "none")) == []
