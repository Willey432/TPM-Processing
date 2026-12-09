"""Entry point for frozen (PyInstaller) builds."""
import multiprocessing
import sys

from cairn.gui.main_window import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
