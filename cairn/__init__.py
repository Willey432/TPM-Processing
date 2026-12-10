"""TPM Processing - drone photogrammetry & stockpile volumetrics for aggregate sites.

The product name lives in one place (APP_NAME) so it can be rebranded easily.
The program was called Cairn before: its settings, folders and project files
(LEGACY_NAME, ".cairn") are still found and used, so nothing made earlier is lost.
"""
import os

APP_NAME = "TPM Processing"
APP_TAGLINE = "Drone volumetrics for aggregate sites"
LEGACY_NAME = "Cairn"
SETTINGS_NAME = LEGACY_NAME     # where settings (registry) and caches are kept: unchanged, so they carry over
__version__ = "0.33.6"
PROJECT_EXT = ".tpm"            # new projects
PROJECT_EXTS = (".tpm", ".cairn")   # every project file the program opens (".cairn": saved under the earlier name)


def is_project_file(path: str) -> bool:
    return str(path).lower().endswith(PROJECT_EXTS)


def project_filter() -> str:
    """File-dialog filter for project files."""
    return f"{APP_NAME} project (" + " ".join("*" + e for e in PROJECT_EXTS) + ")"


def named_folder(parent: str, kind: str) -> str:
    """parent/"<APP_NAME> <kind>" (e.g. Documents/TPM Processing Surveys), or the folder of that kind
    made under the program's earlier name if that one exists and the new one doesn't."""
    new = os.path.join(parent, f"{APP_NAME} {kind}")
    old = os.path.join(parent, f"{LEGACY_NAME} {kind}")
    return old if os.path.isdir(old) and not os.path.exists(new) else new


def documents_folder(kind: str) -> str:
    return named_folder(os.path.join(os.path.expanduser("~"), "Documents"), kind)
