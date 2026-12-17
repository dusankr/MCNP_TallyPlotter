"""Own the working settings, controls, canvas and navigation of one plot."""

from collections.abc import Mapping
from copy import deepcopy
import logging
from pathlib import Path
import tempfile
import tomllib

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog, QLineEdit,
    QListWidget, QAbstractItemView, QGroupBox, QMainWindow, QMessageBox, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
import tomli_w

from modules.curve_scaling_mod import validate_curve_multipliers
from modules.tally_data import Tally
from tallyplotter.io.cross_sections import identify_library, read_library, selected_curves
from tallyplotter.ui.qt.file_job import file_job
from tallyplotter.io.plot_settings import default_plot_settings, load_settings, parse_settings, save_settings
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

    def __init__(
        self, tallies: Mapping[str, Tally], parent: QWidget, *,
        use_saved_config: bool = False, config_path: Path | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('MCNP tally plot')
        self.resize(1390, 850)
        self.history = getattr(parent, "history", None) or DialogHistory()
        self.tallies = dict(tallies)
        self.config_path = config_path or Path.cwd() / 'config.toml'
        self.title_path = self.config_path.with_name('axis_titles.toml')
        self.multiplier_path = self.config_path.with_name('multipliers.toml')
        self.settings = default_plot_settings()
        self.cross_sections = {}
        self._curve_factors = {}
        self.secondary = None
        self.figure = Figure(layout='constrained')
        self.axes = self.figure.add_subplot()
        self.canvas = FigureCanvasQTAgg(self.figure)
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
        side.setMinimumWidth(420)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(2, 4, 4, 4)
        layout.setSpacing(6)
        self.controls = PlotControls(self.tallies, side)
        layout.addWidget(self.controls, 1)
        for group, text, action in (
            ('Save figure', 'Save figure…', self.save_figure),
            ('Cross sections', 'Read XS…', self._choose_xs),
            ('Configuration', 'Edit configuration…', self._edit_config),
            ('Configuration', 'Reload settings', self.reload_settings),
            ('Configuration', 'Save settings', self.save_settings),
            ('Tally multiplier', 'Edit multiplier presets…', self._edit_multiplier_presets),
            ('Tally multiplier', 'Curve scaling…', self._edit_scale_factors),
            ('Axis and plot titles', 'Edit title presets…', self._edit_title_presets),
        ):
            self.controls.add_action(group, text, action)
        footer = QGroupBox('Replot', side)
        buttons = QHBoxLayout(footer)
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
        split.setSizes([910, 480])
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        self.setCentralWidget(split)
        self.controls.changed.connect(self._auto_replot)
        if not self._load_preferences(use_saved_config):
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
            settings = supplied if supplied is not None else (
                load_settings(self.config_path) if use_saved and self.config_path.exists()
                else default_plot_settings()
            )
            self._set_tallies_reference(settings)
            titles = self._presets(self.title_path, default_axis_title_presets, axis_title_presets)
            multipliers = load_multiplier_presets(self.multiplier_path)
            xs, xs_warning = {}, ""
            if settings['xs_switch']:
                try:
                    xs = file_job(self, f"Loading cross sections from {settings['xs_dir_path']}",
                                  lambda: selected_curves(
                        read_library(settings['xs_dir_path'], settings['xs_format']), settings['xs_reactions']))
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
        self.cross_sections = xs
        self._curve_factors = settings['curve_multipliers'].copy()
        self._draw(settings, spectra)
        if use_saved:
            logger.info("Reloaded plot settings and presets from %s", self.config_path.parent)
        if xs_warning:
            self.statusBar().showMessage(xs_warning)
        return True

    def reload_settings(self) -> None:
        """Reload TOML preferences and presets, keeping the last valid plot on failure."""
        self._load_preferences(True)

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
        self.canvas.draw_idle()
        self.statusBar().clearMessage()

    def _sync_ranges(self):
        for key, limits in [('x', self.axes.get_xlim()), ('y', self.axes.get_ylim())] + (
            [('y2', self.secondary.get_ylim())] if self.secondary is not None else []
        ):
            self.controls.set_range(key, limits)
            self.settings[f'{key}_min'], self.settings[f'{key}_max'] = limits

    def save_settings(self) -> None:
        """Save this window's validated preferences to the shared TOML file."""
        try:
            settings = self._draft()
            prepare_spectra(self.tallies, settings)
            save_settings(self.config_path, settings)
        except (OSError, ValueError) as exc:
            logger.warning("Could not save %s: %s", self.config_path, exc)
            QMessageBox.warning(self, 'Could not save settings', str(exc))
        else:
            logger.info("Saved plot settings to %s", self.config_path)
            self.statusBar().showMessage(f'Saved {self.config_path.name}.')

    def _choose_xs(self):
        path = self.settings['xs_dir_path']
        filename, selected_filter = QFileDialog.getOpenFileName(
            self, 'Read cross sections', str(self.history.directory('xs', path if path.is_dir() else path.parent)),
            "Auto detect (*);;IAEA text export (*);;ENDF-6 evaluation (*);;ACE neutron library (*)",
        )
        if not filename:
            return
        path = Path(filename).resolve()
        try:
            kind = selected_filter.split()[0] if selected_filter else "IAEA"
            if kind == "Auto":
                kind = identify_library(path)
            curves = file_job(self, f"Reading {kind} cross sections from {path}",
                              lambda: read_library(path, kind))
            names = []
            if kind != "IAEA":
                dialog = QDialog(self)
                dialog.setWindowTitle("Select neutron reactions")
                dialog.resize(520, 380)
                layout = QVBoxLayout(dialog)
                choices = QListWidget(dialog)
                choices.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
                choices.addItems(list(curves))
                choices.setCurrentRow(0)
                layout.addWidget(choices)
                buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                buttons.accepted.connect(dialog.accept)
                buttons.rejected.connect(dialog.reject)
                layout.addWidget(buttons)
                if not dialog.exec():
                    return
                names = [item.text() for item in choices.selectedItems()]
                if not names:
                    return
                curves = selected_curves(curves, names)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Could not read cross sections', str(exc))
            return
        self.cross_sections = curves
        self.history.remember('xs', path.parent)
        self.settings.update(xs_dir_path=path, xs_format=kind, xs_reactions=names)
        logger.info("Loaded %s cross-section curves from %s", len(curves), path)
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
        self._edit_toml(self.config_path, dict, parse_settings)

    def _edit_toml(self, path, defaults, validator):
        try:
            initial = path.read_text(encoding='utf-8') if path.exists() else tomli_w.dumps(defaults())
        except (OSError, UnicodeError) as exc:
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
            if path == self.config_path:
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
