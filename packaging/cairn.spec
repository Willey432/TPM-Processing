# PyInstaller spec - builds a standalone folder ("dist/TPM Processing/TPM Processing.exe").
# Usage (from the project root, inside the .venv):
#     pip install pyinstaller
#     pyinstaller packaging/cairn.spec --noconfirm
# The output folder can be zipped or wrapped with an installer (e.g. Inno Setup).
import os
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas, binaries, hiddenimports = [], [], []
for pkg in ("rasterio", "pyproj", "laspy", "lazrs", "shapely", "reportlab", "ezdxf",
            "openpyxl", "contourpy"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h
# pyqtgraph: skip its bundled examples / jupyter widgets (they import extra GUI toolkits)
hiddenimports += collect_submodules("pyqtgraph", filter=lambda n: not any(
    k in n for k in (".examples", ".jupyter", "canvas.TransformGuiTemplate_pyqt", "Template_pyqt")))
datas += collect_data_files("pyqtgraph", excludes=["**/examples/**"])
datas += [(os.path.join(SPECPATH, "..", "cairn", "gui", "fonts"), "cairn/gui/fonts")]   # Inter (SIL OFL)
datas += [(os.path.join(SPECPATH, "..", "cairn", "web", "static"), "cairn/web/static")]   # phone & tablet pages
datas += [(os.path.join(SPECPATH, "tpm.ico"), "packaging")]                                # window / tray icon
hiddenimports += collect_submodules("OpenGL") + ["scipy.special._cdflib"]

a = Analysis(
    ["cairn_entry.py"],
    pathex=[os.path.join(SPECPATH, "..")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PyQt5", "PyQt6", "IPython", "pytest"],
    noarchive=False,
)
import sys
MAC = sys.platform == "darwin"
ICON = os.path.join(SPECPATH, "tpm.icns" if MAC else "tpm.ico")    # (tpm.icns: made from tpm.ico by the Mac build)

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="TPM Processing", console=False,
          icon=ICON, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="TPM Processing")
if MAC:
    sys.path.insert(0, os.path.join(SPECPATH, ".."))
    from cairn import __version__
    app = BUNDLE(
        coll, name="TPM Processing.app", icon=ICON, bundle_identifier="com.tpmprocessing.app",
        info_plist={
            "CFBundleName": "TPM Processing", "CFBundleDisplayName": "TPM Processing",
            "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__,
            "NSHighResolutionCapable": True, "LSMinimumSystemVersion": "14.0",
            "NSRequiresAquaSystemAppearance": False,          # follows Light / Dark mode
            "LSApplicationCategoryType": "public.app-category.productivity",
            "CFBundleDocumentTypes": [{"CFBundleTypeName": "TPM Processing survey", "CFBundleTypeRole": "Editor",
                                       "LSHandlerRank": "Owner", "CFBundleTypeExtensions": ["tpm"],
                                       "CFBundleTypeIconFile": "tpm.icns"}],
            "NSDocumentsFolderUsageDescription": "TPM Processing keeps its surveys in Documents.",
            "NSDownloadsFolderUsageDescription": "To open photos and point clouds you downloaded.",
            "NSRemovableVolumesUsageDescription": "To read drone photos from an SD card.",
            "NSNetworkVolumesUsageDescription": "To use a shared survey library on the network.",
            "NSLocalNetworkUsageDescription": "To reach your TPM Processing server on the office network.",
        })
