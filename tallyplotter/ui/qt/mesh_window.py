"""Qt mesh catalog and slice viewer."""

import logging
import math
from dataclasses import replace
from datetime import datetime
from functools import partial
from itertools import pairwise
from pathlib import Path

from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tallyplotter.io.mesh import (
    Mesh,
    calculate_mesh_summary,
    export_csv,
    export_csv_batch,
    merge_mesh_histories,
    merge_meshes,
    mismatch,
    parse_history_count,
    read_meshes,
    read_slice,
)
from tallyplotter.io.presets import load_multiplier_presets
from tallyplotter.plotting.mesh import MeshStyle, draw_mesh, export_figures
from tallyplotter.ui.qt.appearance import PlotCanvas
from tallyplotter.ui.qt.file_job import file_job

logger = logging.getLogger(__name__)

COLORMAPS = (
    "viridis",
    "plasma",
    "inferno",
    "magma",
    "cividis",
    "turbo",
    "jet",
    "gray",
    "hot",
    "coolwarm",
    "RdBu",
    "Spectral",
)
CM_PER_INCH = 2.54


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
            meshes = read_meshes(path)
            found.extend(meshes)
            logger.info("%s: loaded %s mesh tallies", path, len(meshes))
        except (ValueError, OSError) as exc:
            logger.warning("%s: %s", path, exc)
            errors.append(f"{path.name}: {exc}")
    return found, errors


class MeshTab(QWidget):
    """Choose XDMF files and select independent mesh tallies."""

    def __init__(self, history, parent):
        super().__init__(parent)
        self.history = history
        self.meshes: list[Mesh] = []
        layout = QVBoxLayout(self)
        columns = (
            "Plot",
            "File",
            "Tally",
            "X bins",
            "Y bins",
            "Z bins",
            "Energy bins",
            "Time bins",
            "Energy total",
            "Reported error",
            "Particle",
            "Tally type",
            "Tally quantity",
            "Description",
            "Histories (NPS)",
        )
        self.table = QTableWidget(0, len(columns), self)
        self.table.setHorizontalHeaderLabels(columns)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.sortItems(1, Qt.SortOrder.AscendingOrder)
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(1, 155)
        self.table.setColumnWidth(12, 190)
        self.table.setColumnWidth(13, 240)
        layout.addWidget(self.table)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        _button(bar, "Add mesh files…", self.choose_files)
        _button(bar, "Check / uncheck all meshes", self.toggle_all)
        _button(bar, "Plot selected", self.plot)
        _button(bar, "Merge selected…", self.merge)
        _button(bar, "Pool histories…", self.pool_histories)
        _button(bar, "Clear catalog", self.clear)
        bar.addStretch()

    def clear(self):
        self.meshes.clear()
        self.table.setRowCount(0)

    def toggle_all(self) -> None:
        """Toggle all mesh checkboxes, including rows moved by sorting."""
        items = [self.table.item(row, 0) for row in range(self.table.rowCount())]
        checked = Qt.CheckState.Checked
        state = (
            Qt.CheckState.Unchecked
            if all(item.checkState() == checked for item in items)
            else checked
        )
        for item in items:
            item.setCheckState(state)

    def _add_row(self, mesh: Mesh) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        checkbox = QTableWidgetItem()
        checkbox.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsUserCheckable
        )
        checkbox.setCheckState(Qt.CheckState.Unchecked)
        checkbox.setData(Qt.ItemDataRole.UserRole, (mesh.sidecar, mesh.tally))
        self.table.setItem(row, 0, checkbox)
        _, time_bins, z_bins, y_bins, x_bins = mesh.meta["mean_shape"]
        desc = mesh.description
        particle = desc.particle
        if desc.particle_symbol:
            particle = f"{particle} ({desc.particle_symbol})"
        elif not particle and desc.particle_number is not None:
            particle = f"ID {desc.particle_number}"
        has_total = "total" in mesh.energies
        fields = (
            mesh.sidecar.name,
            int(mesh.tally),
            x_bins,
            y_bins,
            z_bins,
            len(mesh.energies) - int(has_total),
            time_bins,
            "Yes" if has_total else "—",
            desc.total_error,
            particle,
            desc.tally_type,
            desc.tally_quantity,
            " ".join(desc.comment.splitlines()),
            str(mesh.histories) if mesh.histories is not None else None,
        )
        for column, value in enumerate(fields, 1):
            item = QTableWidgetItem()
            item.setData(
                Qt.ItemDataRole.DisplayRole, value if value is not None and value != "" else "—"
            )
            if column == 1:
                item.setToolTip(f"{mesh.sidecar}\n{mesh.source}")
            elif column == 8:
                item.setToolTip("An energy-total array contains one value per mesh cell.")
            elif column == 9:
                item.setToolTip(
                    "Tally-wide error explicitly reported in the source, when available."
                )
            elif column == 10 and desc.particle_number is not None:
                item.setToolTip(f"{particle} · MCNP particle number {desc.particle_number}")
            elif column == 12:
                item.setToolTip(desc.tally_quantity)
            elif column == 13:
                item.setToolTip(desc.comment)
            self.table.setItem(row, column, item)

    def add_files(self, paths):
        try:
            found, errors = file_job(self, "Reading mesh catalogs", partial(_catalog, paths))
        except ValueError as exc:
            QMessageBox.warning(self, "Mesh catalogs", str(exc))
            return
        self._add_meshes(found)
        if found:
            self.history.remember("mesh", found[-1].sidecar.parent)
        if errors:
            QMessageBox.warning(self, "Skipped mesh files", "\n".join(errors))

    def _add_meshes(self, meshes: list[Mesh]) -> None:
        known = {(m.sidecar, m.tally) for m in self.meshes}
        self.table.setSortingEnabled(False)
        try:
            for mesh in meshes:
                if (mesh.sidecar, mesh.tally) not in known:
                    self.meshes.append(mesh)
                    self._add_row(mesh)
                    known.add((mesh.sidecar, mesh.tally))
        finally:
            self.table.setSortingEnabled(True)

    def choose_files(self):
        names, _ = QFileDialog.getOpenFileNames(
            self,
            "Select mesh catalogs or pooled HDF5 files",
            str(self.history.directory("mesh")),
            "Mesh files (*.xdmf *.xmf *.h5 *.hdf5);;All files (*)",
        )
        if names:
            self.add_files([Path(n).resolve() for n in names])

    def selected(self) -> list[Mesh]:
        checked = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item.checkState() == Qt.CheckState.Checked:
                checked.add(tuple(item.data(Qt.ItemDataRole.UserRole)))
        return [mesh for mesh in self.meshes if (mesh.sidecar, mesh.tally) in checked]

    def plot(self, *_):
        selected = self.selected()
        if not selected:
            QMessageBox.information(self, "Plot meshes", "Check at least one mesh tally.")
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
        for reason in skipped:
            logger.warning("%s", reason)
        if skipped:
            QMessageBox.information(self, "Incompatible mesh selections", "\n".join(skipped))
        for group in groups:
            window = MeshWindow(group, self.history, self)
            window.show()
            window.apply()

    def merge(self):
        meshes = self.selected()
        if len(meshes) < 2:
            QMessageBox.information(self, "Merge meshes", "Check at least two mesh tallies.")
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
                file_job(
                    self,
                    f"Merging {len(meshes)} mesh tallies to {path}",
                    partial(merge_meshes, path, meshes),
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Merge meshes", str(exc))
                return
            logger.info("Saved merged mesh pair to %s and %s", path, path.with_suffix(".r.h5"))
            self.history.remember("mesh_merge", path.parent)
            self.add_files([path])

    def pool_histories(self) -> None:
        """Combine the checked runs and add their pooled HDF5 result to the catalog."""
        meshes = self.selected()
        if len(meshes) < 2:
            QMessageBox.information(self, "Pool histories", "Check at least two mesh tallies.")
            return
        counts = {}
        for mesh in meshes:
            if mesh.histories is not None:
                continue
            if mesh.meta.get("merge_mode") == "additive":
                QMessageBox.warning(self, "Pool histories",
                                    f"{mesh.label}: an additive merge has no pooled history count.")
                return
            while True:
                value, ok = QInputDialog.getText(
                    self, "Completed histories", f"{mesh.label}\nEnter its completed NPS:"
                )
                if not ok:
                    return
                try:
                    counts[mesh.source, mesh.group] = parse_history_count(value)
                except ValueError as exc:
                    QMessageBox.warning(self, "Completed histories", str(exc))
                else:
                    break
        directory = self.history.directory("mesh_merge", meshes[0].sidecar.parent)
        name, _ = QFileDialog.getSaveFileName(
            self, "Save pooled mesh", str(directory / "pooled.h5"), "HDF5 (*.h5 *.hdf5)"
        )
        if not name:
            return
        path = Path(name).resolve()
        if path.suffix.lower() not in (".h5", ".hdf5"):
            path = Path(str(path) + ".h5")
        try:
            mesh = file_job(self, f"Pooling {len(meshes)} mesh tallies",
                            partial(merge_mesh_histories, path, meshes, counts))
        except ValueError as exc:
            QMessageBox.warning(self, "Pool histories", str(exc))
            return
        self._add_meshes([mesh])
        self.history.remember("mesh_merge", path.parent)
        logger.info("Saved %s pooled histories to %s", mesh.histories, path)


class MeshToolbar(NavigationToolbar2QT):
    def __init__(self, canvas, window):
        self.save_view = window.save_view
        super().__init__(canvas, window)

    def save_figure(self, *args):
        self.save_view()


class MeshWindow(QMainWindow):
    """Preview and export compatible datasets using one shared slice selection."""

    def __init__(self, meshes, history, parent, *, multiplier_path: Path | None = None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("FMESH slice viewer")
        self.resize(1150, 720)
        self.meshes, self.history, self.style = meshes, history, MeshStyle()
        self._display_profiles = False
        self._views = []
        self._rendered_tabs = set()
        self._pages = []
        split = QSplitter()
        self.plot_tabs = QTabWidget()
        for title in ("Mean values", "Relative errors"):
            chart = QWidget()
            layout = QVBoxLayout(chart)
            canvas = PlotCanvas(Figure(layout="constrained"))
            canvas.apply_appearance()
            toolbar = MeshToolbar(canvas, self)
            layout.addWidget(canvas, 1)
            layout.addWidget(toolbar)
            self.plot_tabs.addTab(chart, title)
            self._pages.append((canvas, toolbar))
        self.plot_tabs.currentChanged.connect(self._render_tab)
        split.addWidget(self.plot_tabs)
        controls = QWidget()
        side = QVBoxLayout(controls)
        self.settings_tabs = QTabWidget(controls)
        side.addWidget(self.settings_tabs, 1)
        configuration = QWidget()
        config = QVBoxLayout(configuration)
        self.settings_tabs.addTab(self._scroll(configuration), "Configuration")
        dataset_group = QGroupBox("Dataset and slice", configuration)
        dataset_form = QFormLayout(dataset_group)
        config.addWidget(dataset_group)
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
        self._custom_multiplier = self.factor.text()
        self.factor.textEdited.connect(self._remember_custom_multiplier)
        self.multiplier = QComboBox()
        self.multiplier.addItem("Default (1)", 1.0)
        self.multiplier.addItem("Custom", None)
        path = multiplier_path if multiplier_path is not None else Path.cwd() / "multipliers.toml"
        try:
            presets = load_multiplier_presets(path)
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Could not load multiplier presets from %s: %s", path, exc)
            self.statusBar().showMessage(f"Could not load multiplier presets: {exc}")
        else:
            for entry in presets.values():
                self.multiplier.addItem(entry["description"], entry["value"])
        self.multiplier.currentIndexChanged.connect(self._choose_multiplier)
        self._choose_multiplier()
        for title, widget in (
            ("Dataset", self.dataset),
            ("Energy", self.energy),
            ("Plane", self.plane),
            ("Cell", self.cell),
            ("Display", self.mode),
        ):
            dataset_form.addRow(title, widget)
        dataset_form.addRow(QLabel("Time index 0 · mesh-local coordinates (cm)"))
        summary = QPushButton("Calculate mesh summary…", dataset_group)
        summary.clicked.connect(self.show_summary)
        dataset_form.addRow(summary)

        multiplier_group = QGroupBox("Tally multiplier", configuration)
        multiplier_form = QFormLayout(multiplier_group)
        multiplier_form.addRow("Preset", self.multiplier)
        multiplier_form.addRow("Value", self.factor)
        config.addWidget(multiplier_group)
        self.plane.currentTextChanged.connect(self.cells)
        self.cells()
        export_group = QGroupBox("Figure export", configuration)
        form = QFormLayout(export_group)
        config.addWidget(export_group)
        self.separate = QCheckBox("Individual figures for all energy bins")
        form.addRow(self.separate)
        self.format = _combo(["png", "pdf", "svg", "jpg", "tif"])
        form.addRow("Batch format", self.format)
        self.resolution = QSpinBox()
        self.resolution.setRange(10, 500)
        self.resolution.setValue(60)
        form.addRow("Export resolution (px/cm)", self.resolution)
        self.width, self.height = QDoubleSpinBox(), QDoubleSpinBox()
        for field, value, title in (
            (self.width, 25.4, "Figure width (cm)"),
            (self.height, 10.16, "Height per row (cm)"),
        ):
            field.setRange(CM_PER_INCH, 60.0 * CM_PER_INCH)
            field.setValue(value)
            form.addRow(title, field)
        self.timestamp = QCheckBox("Timestamp batch filenames")
        form.addRow(self.timestamp)
        config.addStretch()
        plot_settings = self._build_plot_settings()
        self.settings_tabs.addTab(self._scroll(plot_settings), "Plot settings")

        actions = QHBoxLayout()
        _button(actions, "Save figure…", self.save_view)
        _button(actions, "Batch figures…", self.batch)
        side.addLayout(actions)
        exports = QHBoxLayout()
        _button(exports, "Slice CSV…", self.csv)
        if len(meshes) > 1:
            _button(exports, "Batch CSV…", self.batch_csv)
        _button(exports, "Apply", self.apply)
        side.addLayout(exports)
        split.addWidget(controls)
        split.setSizes([770, 380])
        self.setCentralWidget(split)

    @property
    def canvas(self):
        return self._pages[self.plot_tabs.currentIndex()][0]

    @property
    def toolbar(self):
        return self._pages[self.plot_tabs.currentIndex()][1]

    @property
    def figure(self):
        return self.canvas.figure

    def _choose_multiplier(self) -> None:
        value = self.multiplier.currentData()
        self.factor.setEnabled(value is None)
        self.factor.setText(self._custom_multiplier if value is None else str(value))

    def _remember_custom_multiplier(self, value: str) -> None:
        self._custom_multiplier = value

    def cells(self):
        axis = next(a for a in "XYZ" if a not in self.plane.currentText())
        grid = self.meshes[0].meta["grid_" + axis.lower()]
        self.cell.clear()
        if len(grid) > 2 and grid[0] <= 0 <= grid[-1]:
            self.cell.addItem(f"{axis} = 0 cm", None)
        for i, (low, high) in enumerate(pairwise(grid)):
            self.cell.addItem(f"{i}   [{low:g}, {high:g}] cm", i)

    @staticmethod
    def _scroll(body: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        return scroll

    def _build_plot_settings(self) -> QWidget:
        body = QWidget()
        groups = QVBoxLayout(body)
        self.style_fields = {}
        color_scale = [("Linear", False), ("Logarithmic", True)]
        choices = {
            "logarithmic": color_scale,
            "error_logarithmic": color_scale,
            "position": [("Vertical (right)", "right"), ("Horizontal (below plot)", "bottom")],
            "cmap": [(name, name) for name in COLORMAPS],
            "error_cmap": [(name, name) for name in COLORMAPS],
            "profile_grid": [(name.title(), name) for name in ("off", "major", "minor", "both")],
            "profile_grid_axis": [("Both axes", "both"), ("X axis", "x"), ("Y axis", "y")],
        }
        for title, options in (
            (
                "Mean values",
                (
                    ("label", "Colorbar and profile label"),
                    ("logarithmic", "Scale"),
                    ("minimum", "Minimum"),
                    ("maximum", "Maximum"),
                    ("cmap", "Colormap"),
                    ("levels", "Color levels"),
                    ("color_ticks", "Colorbar ticks"),
                    ("percentile", "Auto maximum percentile"),
                ),
            ),
            (
                "Relative errors",
                (
                    ("error_logarithmic", "Scale"),
                    ("error_min", "Minimum"),
                    ("error_max", "Maximum"),
                    ("error_cmap", "Colormap"),
                    ("error_levels", "Color levels"),
                    ("error_ticks", "Colorbar ticks"),
                ),
            ),
            (
                "Heatmap layout",
                (
                    ("position", "Colorbar orientation"),
                    ("cuts", "Show profile cut lines"),
                    ("hmin", "Horizontal minimum (cm)"),
                    ("hmax", "Horizontal maximum (cm)"),
                    ("vmin", "Vertical minimum (cm)"),
                    ("vmax", "Vertical maximum (cm)"),
                ),
            ),
            (
                "Line profiles",
                (
                    ("profile_grid", "Grid lines"),
                    ("profile_grid_axis", "Grid axes"),
                    ("horizontal_cut", "Horizontal cut position (cm)"),
                    ("vertical_cut", "Vertical cut position (cm)"),
                    ("profile_min", "Mean minimum"),
                    ("profile_max", "Mean maximum"),
                    ("error_profile_min", "Relative error minimum"),
                    ("error_profile_max", "Relative error maximum"),
                    ("profile_ticks", "Value ticks"),
                    ("position_ticks", "Position ticks"),
                ),
            ),
        ):
            group = QGroupBox(title, body)
            form = QFormLayout(group)
            groups.addWidget(group)
            for key, label in options:
                value = getattr(self.style, key)
                if key in choices:
                    widget = QComboBox()
                    for text, data in choices[key]:
                        widget.addItem(text, data)
                    widget.setCurrentIndex(widget.findData(value))
                elif isinstance(value, bool):
                    widget = QCheckBox()
                    widget.setChecked(value)
                else:
                    widget = QLineEdit("" if value is None else str(value))
                    widget.setPlaceholderText("Auto")
                form.addRow(label, widget)
                self.style_fields[key] = widget
        groups.addStretch()
        return body

    def _read_style(self) -> MeshStyle:
        values = {}
        for key, widget in self.style_fields.items():
            if isinstance(widget, QCheckBox):
                value = widget.isChecked()
            elif isinstance(widget, QComboBox):
                value = widget.currentData()
            else:
                value = widget.text().strip()
                if key != "label":
                    convert = int if key.endswith(("levels", "ticks")) else float
                    try:
                        value = convert(value) if value else None
                    except ValueError as exc:
                        raise ValueError(f"{key.replace('_', ' ')} requires a number") from exc
                    if value is not None and not math.isfinite(value):
                        raise ValueError(f"{key.replace('_', ' ')} must be finite")
            values[key] = value
        style = replace(self.style, **values)
        style.validate()
        return style

    def show_summary(self) -> None:
        """Read all available individual bins of the selected mesh on demand."""
        mesh = self.meshes[self.dataset.currentIndex()]
        try:
            summary = file_job(
                self, f"Calculating summary for {mesh.label}", partial(calculate_mesh_summary, mesh)
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Mesh summary", str(exc))
            return

        sum_error = summary.sum_standard_error
        mean_error = summary.mean_standard_error
        relative = summary.relative_error
        sum_text = "Unavailable" if sum_error is None else f"{sum_error:.8g}"
        mean_text = "Unavailable" if mean_error is None else f"{mean_error:.8g}"
        relative_text = "Unavailable" if relative is None else f"{relative:.4%}"
        QMessageBox.information(
            self,
            "Mesh summary",
            f"{mesh.label}\n\n"
            f"Individual bins: {summary.bin_count:,}\n"
            f"Sum of bin values: {summary.summed_value:.8g}\n"
            f"Arithmetic mean: {summary.mean_value:.8g}\n"
            f"Estimated standard error of the sum: {sum_text}\n"
            f"Estimated standard error of the mean: {mean_text}\n"
            f"Estimated relative error: {relative_text}\n\n"
            "Uses the values stored by MCNP, before the viewer multiplier. "
            "The uncertainty estimate assumes independent bins.",
        )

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
            style = self._read_style()
            energies = self.energies()
            views = file_job(
                self,
                f"Reading {plane} slice of {mesh.label}",
                lambda: [
                    (mesh.energy_title(e), read_slice(mesh, plane, index, e, factor))
                    for e in energies
                ],
            )
            self.style = style
            self._display_profiles = self.mode.currentIndex() == 1
            self._views = views
            self._mesh_label = mesh.label
            self._rendered_tabs.clear()
            self._render_tab(self.plot_tabs.currentIndex())
        except ValueError as exc:
            QMessageBox.warning(self, "Plot mesh", str(exc))

    def _render_tab(self, index: int) -> None:
        if not self._views or index < 0 or index in self._rendered_tabs:
            return
        draw_mesh(
            self.figure,
            self._mesh_label,
            self._views,
            self.style,
            self._display_profiles,
            relative_error=index == 1,
        )
        self._rendered_tabs.add(index)
        self.toolbar.update()
        self.canvas.apply_appearance()
        self.canvas.draw_idle()

    def save_view(self):
        if not self._views:
            return
        stem = "mesh_errors" if self.plot_tabs.currentIndex() == 1 else "mesh_mean"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save mesh figure",
            str(self.history.directory("figure", self.meshes[0].sidecar.parent) / f"{stem}.png"),
            "PNG (*.png);;PDF (*.pdf);;SVG (*.svg)",
        )
        if path:
            original_size = self.figure.get_size_inches().copy()
            try:
                self.figure.set_size_inches(
                    self.width.value() / CM_PER_INCH,
                    self.height.value() * len(self._views) / CM_PER_INCH,
                    forward=False,
                )
                self.figure.savefig(path, dpi=self.resolution.value() * CM_PER_INCH)
            except (OSError, ValueError) as exc:
                logger.warning("Could not save mesh figure to %s: %s", path, exc)
                QMessageBox.warning(self, "Save mesh figure", str(exc))
                return
            finally:
                self.figure.set_size_inches(original_size, forward=False)
                self.canvas.draw_idle()
            logger.info("Saved mesh figure to %s", path)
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
                    f"Exporting {mesh.label} slice to {path}",
                    partial(export_csv, Path(path), mesh, *self.selection()),
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Export CSV", str(exc))
                return
            logger.info("Saved mesh slice CSV to %s", path)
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
            logger.info("Saved %s mesh CSV files to %s", len(self.meshes), folder)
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
            style = self._read_style()
            separate = self.separate.isChecked()
            energies = self.energies(separate)
            groups = [[e] for e in energies] if separate else [energies]
            suffix = self.format.currentText()
            dpi = self.resolution.value() * CM_PER_INCH
            profiles = self.mode.currentIndex() == 1
            width = self.width.value() / CM_PER_INCH
            height = self.height.value() / CM_PER_INCH
            stamp = datetime.now().strftime("_%Y%m%d-%H%M") if self.timestamp.isChecked() else ""
            operation = partial(
                export_figures,
                Path(folder),
                self.meshes,
                groups,
                plane,
                index,
                factor,
                style,
                profiles,
                suffix,
                dpi,
                width,
                height,
                stamp,
                relative_error=self.plot_tabs.currentIndex() == 1,
            )
            count = file_job(self, "Exporting mesh figures", operation)
        except ValueError as exc:
            QMessageBox.warning(self, "Batch export", str(exc))
            return
        self.history.remember("figure", Path(folder))
        logger.info("Saved %s mesh figures to %s", count, folder)
        self.statusBar().showMessage(f"Saved {count} figures to {folder}")
