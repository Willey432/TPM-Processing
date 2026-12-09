"""Where photos belong (step 2 of Photos & processing): customer, site and section from dropdowns, the date from a calendar."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


def test_place_dialog_and_calendar_button(tmp_path, monkeypatch):
    from PySide6 import QtCore
    from cairn.core import library as L
    from cairn.gui import place_picker as PP

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = str(tmp_path / "lib")
    L.add_site(root, "Granite Co", "North Yard")
    L.add_site(root, "Granite Co", "South Pit")
    L.add_customer(root, "Bluestone LLC")
    lib = L.Library([root], index_path=str(tmp_path / "idx.json"))
    lib.scan()

    f = PP.PlaceForm(lib, day="2026-12-03")
    assert not f.complete()                            # nothing chosen yet
    i = f.customer.findData("Granite Co")
    f.customer.setCurrentIndex(i)
    f._customer_picked(i)
    assert [f.site.itemData(k) for k in range(f.site.count())] == ["", "North Yard", "South Pit", "__new__"]
    f.site.setCurrentIndex(2)
    f._site_picked(2)
    f.section.setCurrentText("Site Maps")
    assert f.complete()
    assert f.values() == {"customer": "Granite Co", "site": "South Pit", "section": "Site Maps",
                          "date": "2026-12-03"}              # the day the photos were taken
    # a new site is named, not picked
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *a, **k: ("East Bench", True))
    k = f.site.findData("__new__")
    f.site.setCurrentIndex(k)
    f._site_picked(k)
    assert f.site_name() == "East Bench"
    # the date button: shown as words, changed on the calendar (never typed)
    seen = []
    f.day.dateChanged.connect(seen.append)
    f.day.setDate(QtCore.QDate(2026, 11, 30))
    assert f.values()["date"] == "2026-11-30" and seen and "November 2026" in f.day.text()
    f.close()
