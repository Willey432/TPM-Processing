"""Entry point for frozen (PyInstaller) builds."""
import multiprocessing
import os
import sys

if sys.platform == "darwin":
    # An app opened from the Finder or the Dock gets a bare PATH: add where Docker Desktop and Homebrew put
    # their commands, so local processing (docker) is found as it is from a Terminal.
    extra = ["/usr/local/bin", "/opt/homebrew/bin", "/Applications/Docker.app/Contents/Resources/bin"]
    have = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(have + [p for p in extra if p not in have])

from cairn.gui.main_window import main  # noqa: E402

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
