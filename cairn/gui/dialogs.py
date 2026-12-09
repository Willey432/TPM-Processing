"""Dialogs: materials & densities, project settings."""
from __future__ import annotations

from PySide6 import QtWidgets

from ..core import units as U
from ..core.project import Material, valid_color
from .common import ColorButton, T, ValueCombo, muted


class MaterialsDialog(QtWidgets.QDialog):
    """Edit material names, bulk densities and (optional) prices."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Materials & densities")
        self.resize(620, 520)
        self.project = project
        self.u = project.unit_system
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(muted(f"Bulk densities in {self.u.density}. Defaults are typical loose-stockpile values - "
                            "calibrate them with scale tickets or a bulk density test for accurate tonnage."))
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Material", f"Density ({self.u.density})", f"Price ($/{self.u.mass[:-1] if self.u.mass.endswith('s') else self.u.mass})"])
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.setColumnWidth(0, 64)
        self.table.horizontalHeaderItem(0).setText("Colour")
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 1)
        for m in project.materials:
            self._add_row(m)
        h = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton("Add material")
        add.clicked.connect(lambda: self._add_row(Material("New material", U.US.density_to_kgm3(1.4))))
        rem = QtWidgets.QPushButton("Remove selected")
        rem.clicked.connect(self._remove)
        h.addWidget(add)
        h.addWidget(rem)
        h.addStretch(1)
        lay.addLayout(h)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_row(self, m: Material):
        r = self.table.rowCount()
        self.table.insertRow(r)
        sw = ColorButton("Automatic")
        sw.own = valid_color(m.color)
        used = m.name in self.project.material_slots or sw.own

        def show(btn=sw):
            if btn.own:
                btn.set_color(btn.own, btn.own, " ")
            elif used or m.name in self.project.material_slots:
                btn.set_color("", self.project.material_color(m.name), " ")
            else:
                btn.set_color("", T["surface"], " ")
        sw.chosen.connect(lambda c, btn=sw: (setattr(btn, "own", c), show(btn)))
        show()
        sw.setToolTip("Colour of this material's piles on the map and in reports. "
                      "Click to change it; a pile can also have its own colour.")
        self.table.setCellWidget(r, 0, sw)
        self.table.setItem(r, 1, QtWidgets.QTableWidgetItem(m.name))
        d = QtWidgets.QDoubleSpinBox()
        d.setDecimals(3)
        d.setRange(0.05, 5.0)
        d.setValue(self.u.density_from_kgm3(m.density_kgm3))
        self.table.setCellWidget(r, 2, d)
        pr = QtWidgets.QDoubleSpinBox()
        pr.setRange(0, 100000)
        pr.setDecimals(2)
        pr.setPrefix("$ ")
        pr.setValue(m.price_per_ton)
        self.table.setCellWidget(r, 3, pr)

    def _remove(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            name = self.table.item(r, 1).text()
            if any(p.material == name for p in self.project.stockpiles):
                QtWidgets.QMessageBox.information(self, "Materials", f"'{name}' is used by a pile and can't be removed.")
                continue
            self.table.removeRow(r)

    def apply(self):
        mats = []
        renames = {}
        old = [m.name for m in self.project.materials]
        for r in range(self.table.rowCount()):
            name = self.table.item(r, 1).text().strip()
            if not name:
                continue
            dens = self.u.density_to_kgm3(self.table.cellWidget(r, 2).value())
            mats.append(Material(name, dens, self.table.cellWidget(r, 3).value(),
                                 getattr(self.table.cellWidget(r, 0), "own", "")))
            if r < len(old) and old[r] != name:
                renames[old[r]] = name
        self.project.materials = mats
        for p in self.project.stockpiles:
            if p.material in renames:
                p.material = renames[p.material]
        for a, b in renames.items():
            if a in self.project.material_slots and b not in self.project.material_slots:
                self.project.material_slots[b] = self.project.material_slots.pop(a)


class ProjectSettingsDialog(QtWidgets.QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Project settings")
        self.project = project
        lay = QtWidgets.QFormLayout(self)
        self.name = QtWidgets.QLineEdit(project.name)
        lay.addRow("Project name", self.name)
        self.units = QtWidgets.QComboBox()
        for k, s in U.SYSTEMS.items():
            self.units.addItem(s.label, k)
        self.units.setCurrentIndex(self.units.findData(project.units))
        lay.addRow("Units", self.units)
        self.vacc = ValueCombo((0.01, 0.02, 0.03, 0.04, 0.05, 0.07, 0.10, 0.15, 0.20, 0.30), "{:g} m",
                               project.vertical_accuracy_m, exact=True)
        lay.addRow("Vertical accuracy (1σ)", self.vacc)
        lay.addRow(muted("Used for the ± estimate when the base is a fixed elevation or another surface. "
                         "~0.03 m is typical for RTK with checkpoints; 0.05-0.10 m without."))
        self.cell = ValueCombo((0.0, 0.02, 0.03, 0.05, 0.10, 0.15, 0.20, 0.25, 0.50, 1.0), "{:g} m",
                               project.volume_cell_m, labels={0.0: "Native DSM resolution"}, exact=True)
        lay.addRow("Volume grid", self.cell)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    def apply(self) -> bool:
        p = self.project
        changed_calc = (abs(p.vertical_accuracy_m - self.vacc.value()) > 1e-9 or
                        abs(p.volume_cell_m - self.cell.value()) > 1e-9)
        p.name = self.name.text().strip() or p.name
        p.units = self.units.currentData()
        p.vertical_accuracy_m = self.vacc.value()
        p.volume_cell_m = self.cell.value()
        if changed_calc:
            for pile in p.stockpiles:
                pile.stale = True
        return changed_calc
