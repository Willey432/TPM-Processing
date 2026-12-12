"""Windows taskbar identity: TPM Processing's own icon on the taskbar, not Python's.

The program runs inside pythonw.exe, so Windows would group its window with Python and show Python's
logo. Giving the process an app ID of its own (and the same ID to its shortcuts, including one pinned to
the taskbar) makes Windows show it as TPM Processing, with the icon of the shortcut and the window.
Everything here does nothing on other systems and never raises.
"""
from __future__ import annotations

import glob
import os
import sys

APP_ID = "TPMProcessing.TPMProcessing"


def set_process_app_id():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # noqa: BLE001
        pass


def our_shortcuts() -> list[str]:
    """Shortcuts that may start this program: desktop, Start menu and pinned to the taskbar."""
    if sys.platform != "win32":
        return []
    out = []
    home = os.path.expanduser("~")
    appdata = os.environ.get("APPDATA", os.path.join(home, "AppData", "Roaming"))
    for d in (os.path.join(home, "Desktop"), os.path.join(home, "OneDrive", "Desktop"),
              os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs"),
              os.path.join(appdata, "Microsoft", "Internet Explorer", "Quick Launch", "User Pinned", "TaskBar")):
        out += glob.glob(os.path.join(d, "*.lnk"))
    return [p for p in out if "tpm" in os.path.basename(p).lower()]


def set_shortcut_app_id(lnk: str, app_id: str = APP_ID) -> bool:
    """Write the app ID into a .lnk (IShellLink > IPropertyStore, System.AppUserModel.ID)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import POINTER, byref, c_void_p, c_wchar_p, c_ulong, c_ushort, Structure, WINFUNCTYPE
        from ctypes import HRESULT
        import uuid

        class GUID(Structure):
            _fields_ = [("b", ctypes.c_ubyte * 16)]

            def __init__(self, s):
                super().__init__()
                ctypes.memmove(self.b, uuid.UUID(s).bytes_le, 16)

        class PROPERTYKEY(Structure):
            _fields_ = [("fmtid", GUID), ("pid", c_ulong)]

        class PROPVARIANT(Structure):
            _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort),
                        ("val", c_void_p), ("pad", c_void_p)]

        ole = ctypes.windll.ole32
        ole.CoInitialize(None)

        def method(obj, index, *argtypes):
            vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
            return WINFUNCTYPE(HRESULT, c_void_p, *argtypes)(vtbl[index])

        link = c_void_p()
        ole.CoCreateInstance(byref(GUID("00021401-0000-0000-C000-000000000046")), None, 1,
                             byref(GUID("000214F9-0000-0000-C000-000000000046")), byref(link))
        pf, ps = c_void_p(), c_void_p()
        method(link, 0, c_void_p, c_void_p)(link, byref(GUID("0000010B-0000-0000-C000-000000000046")), byref(pf))
        method(pf, 5, c_wchar_p, c_ulong)(pf, lnk, 2)                                   # IPersistFile::Load
        method(link, 0, c_void_p, c_void_p)(link, byref(GUID("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")), byref(ps))
        key = PROPERTYKEY(GUID("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5)
        buf = ctypes.create_unicode_buffer(app_id)
        pv = PROPVARIANT(31, 0, 0, 0, ctypes.cast(buf, c_void_p), None)                 # VT_LPWSTR
        method(ps, 6, c_void_p, c_void_p)(ps, byref(key), byref(pv))                    # IPropertyStore::SetValue
        method(ps, 7)(ps)                                                               # ::Commit
        method(pf, 6, c_wchar_p, ctypes.c_int)(pf, lnk, 1)                              # IPersistFile::Save
        for o in (ps, pf, link):
            method(o, 2)(o)                                                             # Release
        return True
    except Exception:  # noqa: BLE001
        return False


def fix_shortcuts() -> int:
    """Give this program's shortcuts its app ID (so a pinned one and the window are one taskbar button)."""
    return sum(1 for p in our_shortcuts() if set_shortcut_app_id(p))
