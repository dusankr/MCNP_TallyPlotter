"""Own the working settings, controls, canvas and navigation of one plot."""

from collections.abc import Mapping
from copy import deepcopy
import logging
from pathlib import Path
import tempfile
import tomllib

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog, QLineEdit,
    QListWidget, QListWidgetItem, QAbstractItemView, QGroupBox, QLabel, QMainWindow,
    QMessageBox,
    QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from matplotlib.figure import Figure
import tomli_w

from modules.curve_scaling_mod import validate_curve_multipliers
from modules.tally_data import Tally
from tallyplotter.io.cross_sections import identify_library, read_library, selected_curves
from tallyplotter.ui.qt.appearance import PlotCanvas
from tallyplotter.ui.qt.file_job import file_job
from tallyplotter.io.legends import (
    LEGEND_FILENAME, read_labels, read_legend_document, validate_legend_document,
)
from tallyplotter.io.plot_settings import (
    TOML_TO_SETTINGS, default_plot_settings, load_settings_document, parse_settings,
    plot_presets, save_plot_preset, validate_settings_document,
)
from tallyplotter.io.presets import (
    axis_title_presets, default_axis_title_presets, default_multiplier_document,
    load_multiplier_presets, multiplier_presets,
)
from tallyplotter.plotting.spectrum import prepare_spectra, render_spectra
from tallyplotter.ui.qt.dialog_history import DialogHistory
from tallyplotter.ui.qt.plot_controls import PlotControls


logger = logging.getLogger(__name__)


class PlotToolbar(NavigationToolbar2QT):
    """Synchronize completed toolbar navigation with the range controls."""

    ranges_changed = Signal()

    def __init__(self, canvas, parent):
        super().__init__(canvas, parent)
        self._pan_start = ()
        self._save = parent.save_figure

    def _ranges(self):
        return tuple((axis.get_xlim(), axis.get_ylim()) for axis in self.canvas.figure.axes)

    def _notify(self, before):
        if before != self._ranges():
            self.ranges_changed.emit()

    def press_pan(self, event):
        self._pan_start = self._ranges()
        super().press_pan(event)

    def release_pan(self, event):
        super().release_pan(event)
        self._notify(self._pan_start)

    def release_zoom(self, event):
        before = self._ranges()
        super().release_zoom(event)
        self._notify(before)

    def home(self, *args):
        before = self._ranges()
        super().home(*args)
        self._notify(before)

    def back(self, *args):
        before = self._ranges()
        super().back(*args)
        self._notify(before)

    def forward(self, *args):
        before = self._ranges()
        super().forward(*args)
        self._notify(before)

    def save_figure(self, *args):
        self._save()


class PlotWindow(QMainWindow):
    """Display and configure spectra for the selected tally IDs."""

    legend_changed = Signal()

    def __init__(
        self, tallies: Mapping[str, Tally], parent: QWidget, *,
        use_saved_config: bool = False, config_path: Path | None = None,
        legend_path: Path | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('MCNP tally plot')
        self.resize(1390, 850)
        self.history = getattr(parent, "history", None) or DialogHistory()
        self.tallies = dict(tallies)
        self.config_path = config_path or Path.cwd() / 'config.toml'
        self.legend_path = legend_path or self.config_path.with_name(LEGEND_FILENAME)
        self._current_preset = '' if use_saved_config else None
        self.title_path = self.config_path.with_name('axis_titles.toml')
        self.multiplier_path = self.config_path.with_name('multipliers.toml')
        self.settings = default_plot_settings()
        self.cross_sections = {}
        self._xs_catalog = {}
        self._curve_factors = {}
        self.secondary = None
        self.figure = Figure(layout='constrained')
        self.axes = self.figure.add_subplot()
        self.canvas = PlotCanvas(self.figure)
        self.toolbar = PlotToolbar(self.canvas, self)
        self.toolbar.ranges_changed.connect(self._sync_ranges)

        split = QSplitter(self)
        split.setChildrenCollapsible(False)
        chart = QWidget(split)
        chart_layout = QVBoxLayout(chart)
        chart_layout.setContentsMargins(0, 0, 0, 0)
        chart_layout.setSpacing(0)
        chart_layout.addWidget(self.canvas, 1)
        chart_layout.addWidget(self.toolbar)
        side = QWidget(split)
        side.setMinimumWidth(330)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(2, 4, 4, 4)
        layout.setSpacing(6)
        self.controls = PlotControls(self.tallies, side)
        layout.addWidget(self.controls, 1)
        for group, text, action in (
            ('Save figure', 'Save figure…', self.save_figure),
            ('Cross sections', 'Read XS…', self._choose_xs),
            ('Tally multiplier', 'Edit presets…', self._edit_multiplier_presets),
            ('Tally multiplier', 'Curve scaling…', self._edit_scale_factors),
            ('Legend', 'Legend editor…', self._edit_legend),
            ('Axis and plot titles', 'Edit title presets…', self._edit_title_presets),
        ):
            self.controls.add_action(group, text, action)
        self._choose_curves_button = self.controls.add_action(
            'Cross sections', 'Choose curves…', self._change_xs_curves,
        )
        self._choose_curves_button.setEnabled(False)
        footer = QGroupBox('Plot and configuration', side)
        footer_layout = QVBoxLayout(footer)
        preset_row = QHBoxLayout()
        preset_label = QLabel('Configuration', footer)
        self.config_choices = QComboBox(footer)
        self.config_choices.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon,
        )
        self.config_choices.addItem('Defaults', None)
        self.config_choices.setAccessibleName('Plot configuration')
        preset_label.setBuddy(self.config_choices)
        self.config_choices.activated.connect(self._choose_configuration)
        preset_row.addWidget(preset_label)
        preset_row.addWidget(self.config_choices, 1)
        footer_layout.addLayout(preset_row)

        config_actions = QHBoxLayout()
        for label, action in (
            ('Save as…', self.save_settings),
            ('Reload settings', self.reload_settings),
            ('Edit TOML…', self._edit_config),
        ):
            button = QPushButton(label, footer)
            button.clicked.connect(action)
            config_actions.addWidget(button)
        footer_layout.addLayout(config_actions)

        buttons = QHBoxLayout()
        footer_layout.addLayout(buttons)
        auto = self.controls.fields['Auto replot']
        replot = QPushButton('Replot', footer)
        replot.clicked.connect(self.replot)
        replot.setEnabled(not auto.isChecked())
        auto.toggled.connect(lambda enabled: replot.setDisabled(enabled))
        close = QPushButton('Close', footer)
        close.clicked.connect(self.close)
        buttons.addWidget(auto)
        buttons.addStretch()
        buttons.addWidget(replot)
        buttons.addWidget(close)
        layout.addWidget(footer)
        split.setSizes([1060, 330])
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        self.setCentralWidget(split)
        self.controls.changed.connect(self._auto_replot)
        if not self._apply_configuration(self._current_preset):
            message = self.statusBar().currentMessage()
            self.controls.show_settings(self.settings, default_axis_title_presets(), {})
            self.replot()
            self.statusBar().showMessage(message)

    def _set_tallies_reference(self, settings):
        if settings['ratio'] not in self.tallies or len(self.tallies) < 2:
            settings['ratio'] = 'no ratio'

    @staticmethod
    def _presets(path, defaults, validator):
        try:
            with path.open('rb') as source:
                document = tomllib.load(source)
        except FileNotFoundError:
            document = defaults()
        return validator(document)

    def _load_preferences(self, use_saved: bool, supplied: dict | None = None) -> bool:
        try:
            settings = supplied if supplied is not None else default_plot_settings()
            self._set_tallies_reference(settings)
            titles = self._presets(self.title_path, default_axis_title_presets, axis_title_presets)
            multipliers = load_multiplier_presets(self.multiplier_path)
            catalog, xs, xs_warning = {}, {}, ""
            if settings['xs_switch']:
                try:
                    catalog, xs = file_job(
                        self, f"Loading cross sections from {settings['xs_dir_path']}",
                        lambda: self._read_saved_xs(settings),
                    )
                except ValueError as exc:
                    settings['xs_switch'] = False
                    xs_warning = str(exc)
            # Validate with the same controls used to apply user edits.
            previous_titles = self.controls.title_presets
            previous_multipliers = self.controls.multiplier_presets
            self.controls.show_settings(settings, titles, multipliers)
            try:
                settings = self.controls.settings_from_fields(settings)
                spectra = prepare_spectra(self.tallies, settings)
            except ValueError:
                self.controls.show_settings(self.settings, previous_titles, previous_multipliers)
                raise
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Could not load plot settings from %s: %s", self.config_path, exc)
            self.statusBar().showMessage(f'Could not load plot settings: {exc}')
            return False
        self._xs_catalog = catalog
        self._choose_curves_button.setEnabled(bool(catalog))
        self.cross_sections = xs
        self._curve_factors = settings['curve_multipliers'].copy()
        self._draw(settings, spectra)
        if use_saved:
            logger.info("Reloaded plot settings and presets from %s", self.config_path.parent)
        if xs_warning:
            self.statusBar().showMessage(xs_warning)
        return True

    def _show_configurations(self, document: dict) -> None:
        presets = plot_presets(document)
        self.config_choices.clear()
        self.config_choices.addItem('Defaults', None)
        if any(keys[0] in document for keys in TOML_TO_SETTINGS):
            self.config_choices.addItem('Legacy settings', '')
        for name in sorted(presets, key=str.casefold):
            self.config_choices.addItem(name, name)
        index = self.config_choices.findData(self._current_preset)
        self.config_choices.setCurrentIndex(max(index, 0))

    def _apply_configuration(self, name: str | None) -> bool:
        try:
            document = load_settings_document(self.config_path)
            if name is None:
                settings = default_plot_settings()
            elif name == '':
                settings = parse_settings(document)
            else:
                settings = parse_settings(plot_presets(document)[name])
            # Validate names even when loading defaults or the legacy section.
            plot_presets(document)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Could not read plot configuration %s: %s", self.config_path, exc)
            self.statusBar().showMessage(f'Could not load plot settings: {exc}')
            return False
        if not self._load_preferences(name is not None, settings):
            return False
        self._current_preset = name
        self._show_configurations(document)
        return True

    def _choose_configuration(self, index: int) -> None:
        if not self._apply_configuration(self.config_choices.itemData(index)):
            self.config_choices.setCurrentIndex(max(
                self.config_choices.findData(self._current_preset), 0,
            ))

    def reload_settings(self) -> None:
        """Reload the selected configuration and its title and multiplier presets."""
        self._apply_configuration(self._current_preset)

    def _auto_replot(self):
        if self.controls.fields['Auto replot'].isChecked():
            self.replot()

    def _draft(self):
        settings = self.controls.settings_from_fields(self.settings)
        settings['curve_multipliers'] = self._curve_factors.copy()
        if settings['xs_switch'] and not self.cross_sections:
            raise ValueError('Choose a cross-section file with Read XS first.')
        return settings

    def replot(self) -> None:
        """Validate pending edits and redraw without replacing the figure."""
        try:
            settings = self._draft()
            spectra = prepare_spectra(self.tallies, settings)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc))
            return
        self._draw(settings, spectra)

    def _draw(self, settings, spectra):
        had_secondary = self.secondary is not None
        self.secondary = render_spectra(
            self.axes, spectra, settings, self.cross_sections, self.secondary,
        )
        if had_secondary or self.secondary is not None:
            self.toolbar.update()
        self.settings = settings
        self.canvas.apply_appearance()
        self.canvas.draw_idle()
        self.statusBar().clearMessage()

    def _sync_ranges(self):
        for key, limits in [('x', self.axes.get_xlim()), ('y', self.axes.get_ylim())] + (
            [('y2', self.secondary.get_ylim())] if self.secondary is not None else []
        ):
            self.controls.set_range(key, limits)
            self.settings[f'{key}_min'], self.settings[f'{key}_max'] = limits

    def save_settings(self) -> None:
        """Save the current plot controls as a named configuration."""
        try:
            settings = self._draft()
            prepare_spectra(self.tallies, settings)
            document = load_settings_document(self.config_path)
            presets = plot_presets(document)
            name, accepted = QInputDialog.getText(
                self, 'Save plot configuration', 'Configuration name:',
                text=self._current_preset or '',
            )
            if not accepted:
                return
            name = name.strip()
            exists = name in presets
            if exists and QMessageBox.question(
                self, 'Replace plot configuration?', f'Replace the configuration "{name}"?',
            ) != QMessageBox.StandardButton.Yes:
                return
            save_plot_preset(self.config_path, name, settings, replace=exists)
            self._current_preset = name
            self._show_configurations(load_settings_document(self.config_path))
        except (OSError, ValueError) as exc:
            logger.warning("Could not save %s: %s", self.config_path, exc)
            QMessageBox.warning(self, 'Could not save settings', str(exc))
        else:
            logger.info('Saved plot configuration "%s" to %s', name, self.config_path)
            self.statusBar().showMessage(f'Saved configuration "{name}".')

    @staticmethod
    def _read_saved_xs(settings: dict) -> tuple[dict, dict]:
        catalog = read_library(settings['xs_dir_path'], settings['xs_format'])
        return catalog, selected_curves(catalog, settings['xs_reactions'])

    def _choose_xs(self) -> None:
        path = self.settings['xs_dir_path']
        filename, selected_filter = QFileDialog.getOpenFileName(
            self, 'Read cross sections', str(self.history.directory('xs', path if path.is_dir() else path.parent)),
            "Auto detect (*);;IAEA text export (*);;ENDF-6 evaluation (*);;ACE neutron library (*)",
        )
        if not filename:
            return
        path = Path(filename).resolve()
        try:
            kind = selected_filter.split()[0] if selected_filter else "Auto"
            if kind == "Auto":
                kind = identify_library(path)
            catalog = file_job(self, f"Reading {kind} cross sections from {path}",
                               lambda: read_library(path, kind))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Could not read cross sections', str(exc))
            return
        current = set(self.cross_sections) if path == self.settings['xs_dir_path'] else set()
        names = self._pick_xs_curves(catalog, current)
        if not names:
            return
        self._xs_catalog = catalog
        self._choose_curves_button.setEnabled(True)
        self.settings.update(xs_dir_path=path, xs_format=kind)
        self.history.remember('xs', path.parent)
        self._apply_xs_curves(names)

    def _pick_xs_curves(self, catalog: dict, current: set[str]) -> list[str]:
        dialog = QDialog(self)
        dialog.setWindowTitle('Select cross sections')
        dialog.resize(650, 400)
        layout = QVBoxLayout(dialog)
        choices = QListWidget(dialog)
        choices.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        checked = current.intersection(catalog) or {next(iter(catalog))}
        for name in catalog:
            item = QListWidgetItem(name, choices)
            item.setToolTip(name)
            item.setCheckState(Qt.CheckState.Checked if name in checked else Qt.CheckState.Unchecked)
        layout.addWidget(choices)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, parent=dialog,
        )
        confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)

        def checked_names():
            return [choices.item(row).text() for row in range(choices.count())
                    if choices.item(row).checkState() == Qt.CheckState.Checked]

        choices.itemChanged.connect(lambda _: confirm.setEnabled(bool(checked_names())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return checked_names() if dialog.exec() else []

    def _change_xs_curves(self) -> None:
        if self._xs_catalog:
            names = self._pick_xs_curves(self._xs_catalog, set(self.cross_sections))
            if names:
                self._apply_xs_curves(names)

    def _apply_xs_curves(self, names: list[str]) -> None:
        self.cross_sections = selected_curves(self._xs_catalog, names)
        self.settings['xs_reactions'] = names
        logger.info("Selected %s cross-section curves from %s", len(names), self.settings['xs_dir_path'])
        checkbox = self.controls.fields['xs_switch']
        if checkbox.isChecked():
            self._auto_replot()
        else:
            checkbox.setChecked(True)

    def _edit_scale_factors(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('Curve scaling')
        dialog.resize(570, 320)
        table = QTableWidget(len(self.tallies), 2, dialog)
        table.setHorizontalHeaderLabels(['Tally', 'Scale factor'])
        table.horizontalHeader().setStretchLastSection(True)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        entries = {}
        for row, (key, tally) in enumerate(self.tallies.items()):
            item = QTableWidgetItem(f'{tally.legend_name} ({key})')
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 0, item)
            entry = QLineEdit(str(self._curve_factors.get(key, 1.0)), table)
            table.setCellWidget(row, 1, entry)
            entries[key] = entry
        table.resizeColumnToContents(0)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Reset |
            QDialogButtonBox.StandardButton.Close, dialog,
        )

        def apply():
            try:
                factors = validate_curve_multipliers({key: entry.text() for key, entry in entries.items()})
            except ValueError as exc:
                QMessageBox.warning(dialog, 'Invalid curve factor', str(exc))
                return
            self._curve_factors.update(factors)
            self._auto_replot()

        def reset():
            for entry in entries.values():
                entry.setText('1')

        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(apply)
        buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(reset)
        reset_selected = buttons.addButton('Reset selected', QDialogButtonBox.ButtonRole.ResetRole)

        def reset_rows():
            for index in table.selectionModel().selectedRows():
                entries[tuple(entries)[index.row()]].setText('1')

        reset_selected.clicked.connect(reset_rows)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(table)
        layout.addWidget(buttons)
        dialog.exec()

    def _edit_title_presets(self):
        self._edit_toml(self.title_path, default_axis_title_presets, axis_title_presets)

    def _edit_multiplier_presets(self):
        self._edit_toml(self.multiplier_path, default_multiplier_document, multiplier_presets)

    def _edit_config(self):
        self._edit_toml(self.config_path, dict, validate_settings_document)

    def _edit_legend(self):
        def apply_labels():
            labels = read_labels(self.legend_path)
            for tally_id, tally in self.tallies.items():
                tally.legend_name = labels.get(tally_id, tally_id)
            self.legend_changed.emit()
            self._auto_replot()

        def defaults():
            document = read_legend_document(self.legend_path)
            labels = document.setdefault('legend', {})
            if isinstance(labels, dict):
                for tally_id, tally in self.tallies.items():
                    labels.setdefault(tally_id, tally.legend_name)
            return document

        self._edit_toml(self.legend_path, defaults, validate_legend_document, apply_labels)


    def _edit_toml(self, path, defaults, validator, on_saved=None):
        try:
            initial = path.read_text(encoding='utf-8') if path.exists() else tomli_w.dumps(defaults())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Could not open settings', str(exc))
            return
        while True:
            content, accepted = QInputDialog.getMultiLineText(self, 'Edit TOML', path.name, initial)
            if not accepted:
                return
            try:
                validator(tomllib.loads(content))
                with tempfile.NamedTemporaryFile(
                    dir=path.parent, mode='w', encoding='utf-8', delete_on_close=False,
                ) as temporary:
                    temporary.write(content)
                    temporary.close()
                    Path(temporary.name).replace(path)
            except (OSError, ValueError, TypeError) as exc:
                QMessageBox.warning(self, 'Could not save settings', str(exc))
                initial = content
                continue
            logger.info("Saved %s", path)
            if on_saved is not None:
                on_saved()
            elif path == self.config_path:
                self.reload_settings()
            else:
                self._load_preferences(False, deepcopy(self._draft_or_applied()))
            return

    def _draft_or_applied(self):
        try:
            return self._draft()
        except ValueError:
            return self.settings

    def save_figure(self) -> None:
        """Export the displayed figure with the selected dimensions and DPI."""
        settings = self.settings
        filename, selected = QFileDialog.getSaveFileName(
            self, 'Save figure', str(self.history.directory('figure', settings['export_dir_path']) / f"plot.{settings['fig_format']}"),
            'PNG (*.png);;PDF (*.pdf);;SVG (*.svg);;EPS (*.eps);;PostScript (*.ps)',
        )
        if not filename:
            return
        path = Path(filename)
        if not path.suffix:
            path = path.with_suffix('.' + selected.split('*.')[-1].rstrip(')') if selected else '.png')
            if path.exists() and QMessageBox.question(
                self, 'Replace figure?', f'{path} already exists. Replace it?',
            ) != QMessageBox.StandardButton.Yes:
                return
        size = self.figure.get_size_inches().copy()
        try:
            self.figure.set_size_inches(settings['fig_x_dimension'] / 2.54,
                                        settings['fig_y_dimension'] / 2.54, forward=False)
            self.figure.savefig(path, dpi=settings['fig_dpi'], bbox_inches='tight')
        except (OSError, ValueError, RuntimeError) as exc:
            logger.warning("Could not save figure to %s: %s", path, exc)
            QMessageBox.warning(self, 'Could not save figure', str(exc))
        else:
            logger.info("Saved spectrum figure to %s", path)
            self.history.remember('figure', path.parent)
            settings['export_dir_path'] = path.parent
            settings['fig_format'] = path.suffix[1:].lower()
        finally:
            self.figure.set_size_inches(size, forward=False)
            self.canvas.draw_idle()


    def closeEvent(self, event):
        # Matplotlib may have queued a draw before Qt deletes the canvas.
        self.canvas._draw_pending = False
        super().closeEvent(event)
