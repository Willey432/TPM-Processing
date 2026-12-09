"""Where a survey belongs: customer, site, section and the day it was flown, all picked
(dropdowns and a calendar), nothing typed except a new customer's or site's name."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ..core import library as L
from .common import muted


def find_library(widget) -> L.Library | None:
    """The Projects page's library, from any widget in the main window."""
    w = widget.window() if widget is not None else None
    pages = getattr(w, "pages", None) or {}
    pg = pages.get("projects") if isinstance(pages, dict) else None
    return getattr(pg, "lib", None)


class DateButton(QtWidgets.QPushButton):
    """A date shown on a button; clicking it opens a calendar to pick another."""
    dateChanged = QtCore.Signal(QtCore.QDate)

    def __init__(self, date: QtCore.QDate | None = None, parent=None):
        super().__init__(parent)
        self._date = date if date is not None and date.isValid() else QtCore.QDate.currentDate()
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip("Pick the day on a calendar")
        self.clicked.connect(self._open)
        self._show()

    def date(self) -> QtCore.QDate:
        return self._date

    def iso(self) -> str:
        return self._date.toString("yyyy-MM-dd")

    def setDate(self, d: QtCore.QDate):
        if d is None or not d.isValid() or d == self._date:
            return
        self._date = d
        self._show()
        self.dateChanged.emit(d)

    def _show(self):
        self.setText(f"📅  {self._date.toString('ddd d MMMM yyyy')}")

    def _open(self):
        pop = QtWidgets.QMenu(self)
        cal = QtWidgets.QCalendarWidget()
        cal.setGridVisible(False)
        cal.setVerticalHeaderFormat(QtWidgets.QCalendarWidget.NoVerticalHeader)
        cal.setSelectedDate(self._date)
        cal.setMinimumSize(320, 240)
        act = QtWidgets.QWidgetAction(pop)
        act.setDefaultWidget(cal)
        pop.addAction(act)

        def picked(d):
            self.setDate(d)
            pop.close()

        cal.clicked.connect(picked)
        cal.activated.connect(picked)
        pop.exec(self.mapToGlobal(QtCore.QPoint(0, self.height())))


class PlaceForm(QtWidgets.QWidget):
    """Customer / Site / Section dropdowns and the flight date."""
    changed = QtCore.Signal()

    NEW = "＋ New…"

    def __init__(self, lib: L.Library | None, customer="", site="", section="", day="", parent=None):
        super().__init__(parent)
        self.lib = lib
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.customer = QtWidgets.QComboBox()
        self.site = QtWidgets.QComboBox()
        self.section = QtWidgets.QComboBox()
        self.section.addItems(L.SECTIONS)
        self.day = DateButton(QtCore.QDate.fromString(day, "yyyy-MM-dd") if day else None)
        form.addRow("Customer", self.customer)
        form.addRow("Site", self.site)
        form.addRow("Section", self.section)
        form.addRow("Flight date", self.day)
        self._fill_customers(customer)
        self._fill_sites(site)
        self.section.setCurrentText(L.section_of(section) or L.DEFAULT_SECTION)
        self.customer.activated.connect(self._customer_picked)
        self.site.activated.connect(self._site_picked)
        self.section.currentTextChanged.connect(lambda _t: self.changed.emit())
        self.day.dateChanged.connect(lambda _d: self.changed.emit())

    # ------------------------------------------------------------------ fill
    def _customers(self) -> list[str]:
        return self.lib.customers() if self.lib is not None else []

    def _fill_customers(self, keep=""):
        names = self._customers()
        if keep and not any(L.norm(keep) == L.norm(n) for n in names):
            names = [keep] + names
        self.customer.blockSignals(True)
        self.customer.clear()
        if not keep:
            self.customer.addItem("Choose a customer…", "")
        for n in names:
            self.customer.addItem(n, n)
        self.customer.addItem(self.NEW, "__new__")
        i = next((k for k in range(self.customer.count()) if L.norm(self.customer.itemData(k) or "") == L.norm(keep)
                  and keep), 0)
        self.customer.setCurrentIndex(i)
        self.customer.blockSignals(False)

    def _fill_sites(self, keep=""):
        cust = self.customer_name()
        names = self.lib.sites_of(cust) if (self.lib is not None and cust) else []
        if keep and not any(L.norm(keep) == L.norm(n) for n in names):
            names = [keep] + names
        self.site.blockSignals(True)
        self.site.clear()
        if not keep:
            self.site.addItem("Choose a site…" if cust else "Choose the customer first", "")
        for n in names:
            self.site.addItem(n, n)
        if cust:
            self.site.addItem(self.NEW, "__new__")
        i = next((k for k in range(self.site.count()) if keep and L.norm(self.site.itemData(k) or "") == L.norm(keep)),
                 0)
        self.site.setCurrentIndex(i)
        self.site.setEnabled(bool(cust))
        self.site.blockSignals(False)

    # ---------------------------------------------------------------- events
    def _ask(self, title, label) -> str:
        name, ok = QtWidgets.QInputDialog.getText(self, title, label)
        return name.strip() if ok else ""

    def _customer_picked(self, _i):
        if self.customer.currentData() == "__new__":
            name = self._ask("New customer", "Customer name:")
            self._fill_customers(name or "")
            self._fill_sites("")
            if name:
                self._site_picked_new()
        else:
            self._fill_sites("")
        self.changed.emit()

    def _site_picked_new(self):
        name = self._ask(f"New site for {self.customer_name()}", "Site name:")
        self._fill_sites(name or "")

    def _site_picked(self, _i):
        if self.site.currentData() == "__new__":
            self._site_picked_new()
        self.changed.emit()

    # ---------------------------------------------------------------- values
    def customer_name(self) -> str:
        d = self.customer.currentData()
        return d if d and d != "__new__" else ""

    def site_name(self) -> str:
        d = self.site.currentData()
        return d if d and d != "__new__" else ""

    def values(self) -> dict:
        return {"customer": self.customer_name(), "site": self.site_name(),
                "section": self.section.currentText(), "date": self.day.iso()}

    def complete(self) -> bool:
        return bool(self.customer_name() and self.site_name())


class PhotosPlaceDialog(QtWidgets.QDialog):
    """Asked when photos are added: which customer, site and section they are for, and the day."""

    def __init__(self, lib, n_photos: int, customer="", site="", section="", day="", photo_day="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Where do these photos belong?")
        self.resize(480, 300)
        lay = QtWidgets.QVBoxLayout(self)
        t = QtWidgets.QLabel(f"{n_photos:,} photo{'s' * (n_photos != 1)}: where do they belong?")
        t.setObjectName("emptytitle")
        lay.addWidget(t)
        lay.addWidget(muted("The survey is filed and named from these: "
                            "<i>Customer › Site › Section › date</i>."
                            + (f" The photos say they were taken on {photo_day}." if photo_day else "")))
        self.form = PlaceForm(lib, customer, site, section, day or photo_day)
        lay.addWidget(self.form)
        self.where = muted("")
        lay.addWidget(self.where)
        lay.addStretch(1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = bb.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setText("Use these")
        bb.button(QtWidgets.QDialogButtonBox.Cancel).setText("Later")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.form.changed.connect(self._update)
        self._update()

    def _update(self):
        v = self.form.values()
        self.ok.setEnabled(self.form.complete())
        if self.form.complete():
            self.where.setText(f"Saved as <b>{L.survey_name(v['site'], v['date'], v['section'])}</b> in "
                               f"{v['customer']} › {v['site']} › {v['section']} › {v['date']}")
        else:
            self.where.setText("Choose the customer and the site.")

    def values(self) -> dict:
        return self.form.values()
