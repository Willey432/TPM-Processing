"""Three months of one synthetic yard in a library folder: python months.py ROOT"""
import os, sys
import numpy as np
sys.path.insert(0, "/home/user/cairn/tests")
import scene
from cairn.core.surface import write_geotiff, write_rgb_geotiff
from cairn.core.project import Project


def make(root):
    z0, rgb0, tr = scene.build(blur_m=0.3)
    ny, nx = z0.shape
    xs = (np.arange(nx) + 0.5) * 0.1
    ys = scene.H_M - (np.arange(ny) + 0.5) * 0.1
    X, Y = np.meshgrid(xs, ys)
    out = []
    for k, (date, new_cone, haul) in enumerate([("2026-09-14", 0.0, 0.0), ("2026-10-12", 5.0, 0.0),
                                                 ("2026-11-16", 6.5, 1.0)]):
        z, rgb = z0.copy(), rgb0.copy()
        cone = np.clip(new_cone * (1 - np.hypot(X - 140, Y - 70) / 10), 0, None)
        z += cone
        rgb[cone > 0.05] = (176, 168, 150)
        if haul:        # most of the dozed sand pile hauled away
            cx, cy = scene.PILES["dozed sand"]
            d = np.hypot(X - cx, Y - cy) < 20
            floor = 250 + 0.012 * X - 0.008 * Y + 0.3 * np.sin(X / 40.0)
            z[d] = floor[d] + 0.6 * (z[d] - floor[d]) * 0.3
            rgb[d] = (150, 140, 120)
        folder = os.path.join(root, "Granite Co", "North Yard", date)
        os.makedirs(folder, exist_ok=True)
        dsm, ortho = os.path.join(folder, "dsm.tif"), os.path.join(folder, "ortho.tif")
        write_geotiff(dsm, z, tr, scene.CRS_UTM)
        alpha = np.full(rgb.shape[:2] + (1,), 255, np.uint8)
        write_rgb_geotiff(ortho, np.concatenate([rgb, alpha], -1), tr, scene.CRS_UTM)
        p = Project(name=f"North Yard {date[:7]}", units="us")
        p.path = os.path.join(folder, f"North Yard {date}.tpm")
        p.dsm_path, p.ortho_path = dsm, ortho
        p.report.customer, p.report.site, p.report.survey_date = "Granite Co", "North Yard", date
        p.save()
        out.append(p.path)
    return out


if __name__ == "__main__":
    print(make(sys.argv[1]))
