"""Qt mesh catalog and slice viewer."""

import math
from dataclasses import replace
from datetime import datetime
from functools import partial
from itertools import pairwise
from pathlib import Path

from matplotlib import colormaps
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from tallyplotter.io.mesh import (
    export_csv,
    export_csv_batch,
    merge_meshes,
    mismatch,
    read_meshes,
    read_slice,
)
from tallyplotter.plotting.mesh import MeshStyle, draw_mesh, export_figures
from tallyplotter.ui.qt.file_job import file_job


def _button(layout, label, slot):
    button = QPushButton(label)
    button.clicked.connect(slot)
    layout.addWidget(button)
    return button


def _combo(options):
    field = QComboBox()
    field.addItems(options)
    return field


def _catalog(paths):
    found, errors = [], []
    for path in paths:
        try:
            found.extend(read_meshes(path))
        except (ValueError, OSError) as exc:
            errors.append(f"{path.name}: {exc}")
    return found, errors


class MeshTab(QWidget):
    """Choose XDMF files and select independent mesh tallies."""

    def __init__(self, history, parent):
        super().__init__(parent)
        self.history = history
        self.meshes = []
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.list)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        _button(bar, "Add XDMF files…", self.choose_files)
        _button(bar, "Select all", self.list.selectAll)
        _button(bar, "Plot selected", self.plot)
        _button(bar, "Merge selected…", self.merge)
        _button(bar, "Clear catalog", self.clear)
        bar.addStretch()
        self.list.itemDoubleClicked.connect(self.plot)

    def clear(self):
        self.meshes.clear()
        self.list.clear()

    def add_files(self, paths):
        try:
            found, errors = file_job(self, "Reading mesh catalogs", partial(_catalog, paths))
        except ValueError as exc:
            QMessageBox.warning(self, "Mesh catalogs", str(exc))
            return
        known = {(m.sidecar, m.tally) for m in self.meshes}
        for mesh in found:
            if (mesh.sidecar, mesh.tally) not in known:
                self.meshes.append(mesh)
                self.list.addItem(f"{mesh.label}    {mesh.source}")
                known.add((mesh.sidecar, mesh.tally))
        if found:
            self.history.remember("mesh", found[-1].sidecar.parent)
            if not self.list.selectedItems():
                self.list.setCurrentRow(0)
        if errors:
            QMessageBox.warning(self, "Skipped mesh files", "\n".join(errors))

    def choose_files(self):
        names, _ = QFileDialog.getOpenFileNames(
            self,
            "Select XDMF catalogs",
            str(self.history.directory("mesh")),
            "XDMF (*.xdmf *.xmf);;All files (*)",
        )
        if names:
            self.add_files([Path(n).resolve() for n in names])

    def selected(self):
        return [
            self.meshes[row.row()]
            for row in sorted(self.list.selectedIndexes(), key=lambda i: i.row())
        ]

    def plot(self, *_):
        selected = self.selected()
        if not selected:
            QMessageBox.information(self, "Plot meshes", "Select at least one mesh tally.")
            return
        groups, by_id, skipped = [], {}, []
        for mesh in selected:
            reference = by_id.setdefault(mesh.tally, mesh)
            reason = mismatch(reference, mesh)
            if reason:
                skipped.append(f"{mesh.label}: {reason}")
                continue
            group = next((g for g in groups if not mismatch(g[0], mesh)), None)
            if group is None:
                groups.append([mesh])
            else:
                group.append(mesh)
        available = {(m.sidecar, m.tally) for m in self.meshes}
        for path in dict.fromkeys(m.sidecar for m in selected):
            for tally in by_id:
                if (path, tally) not in available:
                    skipped.append(f"{path.name}: tally {tally} is absent")
        if skipped:
            QMessageBox.information(self, "Incompatible mesh selections", "\n".join(skipped))
        for group in groups:
            window = MeshWindow(group, self.history, self)
            window.show()
            window.apply()

    def merge(self):
        meshes = self.selected()
        if len(meshes) < 2:
            QMessageBox.information(self, "Merge meshes", "Select at least two mesh tallies.")
            return
        directory = self.history.directory("mesh_merge", meshes[0].sidecar.parent)
        name, _ = QFileDialog.getSaveFileName(
            self, "New additive mesh pair", str(directory / "merged.xdmf"), "XDMF (*.xdmf)"
        )
        if name:
            path = Path(name)
            if path.suffix.lower() != ".xdmf":
                path = Path(str(path) + ".xdmf")
            try:
                file_job(self, "Merging mesh tallies", partial(merge_meshes, path, meshes))
            except ValueError as exc:
                QMessageBox.warning(self, "Merge meshes", str(exc))
                return
            self.history.remember("mesh_merge", path.parent)
            self.add_files([path])


class MeshToolbar(NavigationToolbar2QT):
    def __init__(self, canvas, window):
        self.save_view = window.save_view
        super().__init__(canvas, window)

    def save_figure(self, *args):
        self.save_view()


class MeshWindow(QMainWindow):
    """Preview and export compatible datasets using one shared slice selection."""

    def __init__(self, meshes, history, parent):
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("FMESH slice viewer")
        self.resize(1150, 720)
        self.meshes, self.history, self.style = meshes, history, MeshStyle()
        self._display_profiles = False
        self.figure = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        split = QSplitter()
        chart = QWidget()
        layout = QVBoxLayout(chart)
        layout.addWidget(self.canvas, 1)
        self.toolbar = MeshToolbar(self.canvas, self)
        layout.addWidget(self.toolbar)
        split.addWidget(chart)
        controls = QWidget()
        side = QVBoxLayout(controls)
        form = QFormLayout()
        side.addLayout(form)
        self.dataset = _combo([m.label for m in meshes])
        self.plane = _combo(["XY", "XZ", "YZ"])
        self.cell = QComboBox()
        self.energy = QComboBox()
        for energy in meshes[0].energies:
            self.energy.addItem(meshes[0].energy_title(energy), energy)
        if "total" in meshes[0].energies:
            self.energy.setCurrentIndex(self.energy.findData("total"))
        self.energy.addItem("All combined", "All combined")
        self.mode = _combo(["Heatmaps", "Line profiles"])
        self.factor = QLineEdit("1")
        for title, widget in (
            ("Dataset", self.dataset),
            ("Energy", self.energy),
            ("Plane", self.plane),
            ("Cell", self.cell),
            ("Display", self.mode),
            ("Multiplier", self.factor),
        ):
            form.addRow(title, widget)
        side.addWidget(QLabel("Time index 0 · mesh-local coordinates (cm)"))
        self.plane.currentTextChanged.connect(self.cells)
        self.cells()
        _button(side, "Plot settings…", self.edit_style)
        _button(side, "Apply", self.apply)
        _button(side, "Save displayed figure…", self.save_view)
        _button(side, "Export slice CSV…", self.csv)
        if len(meshes) > 1:
            _button(side, "Export batch CSV...", self.batch_csv)
        self.separate = QCheckBox("Individual figures for all energy bins")
        side.addWidget(self.separate)
        self.format = _combo(["png", "pdf", "svg", "jpg", "tif"])
        form.addRow("Batch format", self.format)
        self.dpi = QSpinBox()
        self.dpi.setRange(30, 1200)
        self.dpi.setValue(150)
        form.addRow("Export DPI", self.dpi)
        self.width, self.height = QDoubleSpinBox(), QDoubleSpinBox()
        for field, value, title in (
            (self.width, 10, "Figure width (in)"),
            (self.height, 4, "Height per row (in)"),
        ):
            field.setRange(1.0, 60.0)
            field.setValue(value)
            form.addRow(title, field)
        self.timestamp = QCheckBox("Timestamp batch filenames")
        side.addWidget(self.timestamp)
        _button(side, "Export batch figures…", self.batch)
        side.addStretch()
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setWidget(controls)
        split.addWidget(scroller)
        split.setSizes([830, 320])
        self.setCentralWidget(split)

    def cells(self):
        axis = next(a for a in "XYZ" if a not in self.plane.currentText())
        grid = self.meshes[0].meta["grid_" + axis.lower()]
        self.cell.clear()
        if len(grid) > 2 and grid[0] <= 0 <= grid[-1]:
            self.cell.addItem(f"{axis} = 0 cm", None)
        for i, (low, high) in enumerate(pairwise(grid)):
            self.cell.addItem(f"{i}   [{low:g}, {high:g}] cm", i)

    def edit_style(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Mesh plot settings")
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        scroll.setWidget(body)
        layout.addWidget(scroll)
        fields = {}
        for key, value in vars(self.style).items():
            if key in ("cmap", "error_cmap", "position"):
                widget = _combo(["right", "bottom"] if key == "position" else list(colormaps))
                widget.setCurrentText(value)
            elif isinstance(value, bool):
                widget = QCheckBox()
                widget.setChecked(value)
            else:
                widget = QLineEdit("" if value is None else str(value))
                widget.setPlaceholderText("Auto")
            form.addRow(key.replace("_", " ").capitalize(), widget)
            fields[key] = widget
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(420, 550)
        while dialog.exec():
            try:
                values = {}
                for key, widget in fields.items():
                    if isinstance(widget, QCheckBox):
                        value = widget.isChecked()
                    elif isinstance(widget, QComboBox):
                        value = widget.currentText()
                    else:
                        value = widget.text().strip()
                        if key != "label":
                            convert = int if key.endswith(("levels", "ticks")) else float
                            value = convert(value) if value else None
                            if value is not None and not math.isfinite(value):
                                raise ValueError(f"{key} must be finite")
                    values[key] = value
                style = replace(self.style, **values)
                style.validate()
            except ValueError as exc:
                QMessageBox.warning(self, "Mesh plot settings", str(exc))
                continue
            self.style = style
            self.apply()
            break

    def selection(self):
        factor = float(self.factor.text())
        if not math.isfinite(factor):
            raise ValueError("Multiplier must be finite")
        return self.plane.currentText(), self.cell.currentData(), factor

    def energies(self, all_bins=False):
        choice = self.energy.currentData()
        if all_bins or choice == "All combined":
            return [e for e in self.meshes[0].energies if e != "0"] or ["0"]
        return [choice]

    def apply(self):
        mesh = self.meshes[self.dataset.currentIndex()]
        try:
            plane, index, factor = self.selection()
            energies = self.energies()
            views = file_job(
                self,
                "Reading mesh slice",
                lambda: [
                    (mesh.energy_title(e), read_slice(mesh, plane, index, e, factor))
                    for e in energies
                ],
            )
            self._display_profiles = self.mode.currentIndex() == 1
            draw_mesh(self.figure, mesh.label, views, self.style, self._display_profiles)
            self.toolbar.update()
            self.canvas.draw_idle()
        except ValueError as exc:
            QMessageBox.warning(self, "Plot mesh", str(exc))

    def save_view(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save mesh figure",
            str(self.history.directory("figure", self.meshes[0].sidecar.parent) / "mesh.png"),
            "PNG (*.png);;PDF (*.pdf);;SVG (*.svg)",
        )
        if path:
            original_size = self.figure.get_size_inches().copy()
            try:
                rows = max(1, len(self.figure.axes) // (2 if self._display_profiles else 4))
                self.figure.set_size_inches(
                    self.width.value(), self.height.value() * rows, forward=False
                )
                self.figure.savefig(path, dpi=self.dpi.value())
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Save mesh figure", str(exc))
                return
            finally:
                self.figure.set_size_inches(original_size, forward=False)
                self.canvas.draw_idle()
            self.history.remember("figure", Path(path).parent)

    def csv(self):
        mesh = self.meshes[self.dataset.currentIndex()]
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export all energies for this slice",
            str(
                self.history.directory("data", mesh.sidecar.parent)
                / f"{mesh.sidecar.stem}_{mesh.tally}.csv"
            ),
            "CSV (*.csv)",
        )
        if path:
            try:
                file_job(
                    self,
                    "Exporting slice CSV",
                    partial(export_csv, Path(path), mesh, *self.selection()),
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Export CSV", str(exc))
                return
            self.history.remember("data", Path(path).parent)

    def batch_csv(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Export all selected slices",
            str(self.history.directory("data", self.meshes[0].sidecar.parent)),
        )
        if folder:
            try:
                operation = partial(export_csv_batch, Path(folder), self.meshes, *self.selection())
                file_job(self, "Exporting mesh CSV files", operation)
            except ValueError as exc:
                QMessageBox.warning(self, "Batch CSV", str(exc))
                return
            self.history.remember("data", Path(folder))
            self.statusBar().showMessage(f"Saved {len(self.meshes)} CSV files to {folder}")

    def batch(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Export batch figures",
            str(self.history.directory("figure", self.meshes[0].sidecar.parent)),
        )
        if not folder:
            return
        try:
            plane, index, factor = self.selection()
            separate = self.separate.isChecked()
            energies = self.energies(separate)
            groups = [[e] for e in energies] if separate else [energies]
            suffix, dpi = self.format.currentText(), self.dpi.value()
            profiles = self.mode.currentIndex() == 1
            width, height = self.width.value(), self.height.value()
            stamp = datetime.now().strftime("_%Y%m%d-%H%M") if self.timestamp.isChecked() else ""
            operation = partial(
                export_figures,
                Path(folder),
                self.meshes,
                groups,
                plane,
                index,
                factor,
                self.style,
                profiles,
                suffix,
                dpi,
                width,
                height,
                stamp,
            )
            count = file_job(self, "Exporting mesh figures", operation)
        except ValueError as exc:
            QMessageBox.warning(self, "Batch export", str(exc))
            return
        self.history.remember("figure", Path(folder))
        self.statusBar().showMessage(f"Saved {count} figures to {folder}")
