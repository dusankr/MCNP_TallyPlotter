"""Qt main window for working with loaded MCNP tallies."""

from collections.abc import Callable
from functools import partial
import logging
from pathlib import Path

from PySide6.QtCore import QModelIndex, QThread, Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMainWindow,
    QMessageBox, QPushButton, QTabWidget, QTableView, QVBoxLayout, QWidget,
)

from tallyplotter.application import MergeResult, TallyCollection
from tallyplotter.io.mcnp_output import ReadResult, read_directory
from tallyplotter.ui.qt.activity import ActivityPanel
from tallyplotter.ui.qt.appearance import DARK_MODE_KEY, set_dark_mode
from tallyplotter.ui.qt.mesh_window import MeshTab
from tallyplotter.ui.qt.dialog_history import DialogHistory
from tallyplotter.ui.qt.plot_window import PlotWindow
from tallyplotter.ui.qt.tally_model import TallyModel, TallySortModel
from tallyplotter.ui.qt.values_window import ValuesWindow


logger = logging.getLogger(__name__)


class FileTask(QThread):
    """Run one directory read, merge, or export outside the GUI thread."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, operation: Callable[[], object], description: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._operation = operation
        self._description = description

    def run(self) -> None:
        try:
            result = self._operation()
        except (OSError, ValueError, OverflowError, ImportError) as exc:
            self.failed.emit(str(exc))
        except Exception:
            logger.exception('Unexpected error while %s', self._description)
            self.failed.emit('An unexpected error occurred. See the application log for details.')
        else:
            self.succeeded.emit(result)


class MainWindow(QMainWindow):
    """Load, inspect, plot, merge, and export tallies by their stable IDs."""

    def __init__(self, legend_path: Path | None = None, *, history: DialogHistory | None = None) -> None:
        super().__init__()
        self.setWindowTitle('MCNP 2D tally plotter (Qt preview)')
        self.resize(1200, 560)
        self._collection = TallyCollection(legend_path)
        self._task: FileTask | None = None
        self._on_result: Callable[[object], None] | None = None
        self._task_description = ''
        self._closing = False
        self.history = history if history is not None else DialogHistory()

        content = QWidget(self)
        layout = QVBoxLayout(content)
        self._model = TallyModel(self._collection, self)
        self._model.edit_failed.connect(self._show_legend_error)
        self._sorted = TallySortModel(self)
        self._sorted.setSourceModel(self._model)
        self._table = QTableView(content)
        self._table.setObjectName("spectrumTallies")
        self._table.setModel(self._sorted)
        self._table.setAlternatingRowColors(True)
        self._table.setSortingEnabled(True)
        self._table.sortByColumn(2, Qt.SortOrder.AscendingOrder)
        self._table.doubleClicked.connect(self._open_values)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._table.setColumnWidth(2, 175)
        self._table.setColumnWidth(self._model.legend_column, 200)
        layout.addWidget(self._table)

        buttons = QHBoxLayout()
        self._choose = QPushButton('Select directory', content)
        self._choose.clicked.connect(self.choose_directory)
        buttons.addWidget(self._choose)
        self._refresh = QPushButton('Update directory', content)
        self._refresh.clicked.connect(self.refresh_directory)
        buttons.addWidget(self._refresh)
        self._toggle_all = QPushButton('Check / uncheck all', content)
        self._toggle_all.clicked.connect(self._model.toggle_all)
        buttons.addWidget(self._toggle_all)
        self._plot = QPushButton('Plot data', content)
        self._plot.clicked.connect(self.open_plot)
        buttons.addWidget(self._plot)
        self._export = QPushButton('Export tally to XLSX', content)
        self._export.clicked.connect(self.export_checked)
        buttons.addWidget(self._export)
        merge_group = QGroupBox('Tally merge', content)
        merge_controls = QHBoxLayout(merge_group)
        self._merge = QPushButton('Merge tallies', merge_group)
        self._merge.clicked.connect(self.merge_checked)
        merge_controls.addWidget(self._merge)
        self._normalize = QCheckBox('Total NPS normalization', merge_group)
        self._batch = QCheckBox('Batch merge all tallies', merge_group)
        self._normalize.toggled.connect(self._update_actions)
        self._batch.toggled.connect(self._update_actions)
        merge_controls.addWidget(self._normalize)
        merge_controls.addWidget(self._batch)
        buttons.addWidget(merge_group)
        buttons.addStretch()
        layout.addLayout(buttons)
        self._directory = QLabel('Directory: none selected', content)
        self._directory.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._directory)
        tabs = QTabWidget(self)
        tabs.addTab(content, "2D tallies")
        self.mesh_tab = MeshTab(self.history, tabs)
        tabs.addTab(self.mesh_tab, "FMESH")
        dark_mode = QCheckBox("Dark mode", tabs)
        dark_mode.setChecked(self.history.settings.value(DARK_MODE_KEY, False, type=bool))
        dark_mode.toggled.connect(self._set_dark_mode)
        tabs.setCornerWidget(dark_mode, Qt.Corner.TopRightCorner)
        set_dark_mode(dark_mode.isChecked())
        self.setCentralWidget(tabs)
        self.activity = ActivityPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.activity)
        self.resizeDocks([self.activity], [130], Qt.Orientation.Vertical)
        self.statusBar().showMessage('Select a directory with MCNP output files.')
        self._update_actions()

    @Slot(bool)
    def _set_dark_mode(self, enabled: bool) -> None:
        set_dark_mode(enabled)
        self.history.settings.setValue(DARK_MODE_KEY, enabled)
        self.history.settings.sync()

    @Slot()
    def _update_actions(self) -> None:
        active = self._task is None
        has_data = active and bool(self._collection.ids)
        self._choose.setEnabled(active)
        self._refresh.setEnabled(active and self._collection.directory is not None)
        self._table.setEnabled(active)
        for action in (self._plot, self._toggle_all, self._export, self._merge):
            action.setEnabled(has_data)
        self._normalize.setEnabled(has_data and not self._batch.isChecked())
        self._batch.setEnabled(has_data and not self._normalize.isChecked())

    def _start_task(
        self, description: str, operation: Callable[[], object], on_result: Callable[[object], None]
    ) -> None:
        if self._task is not None:
            return
        self._task_description = description
        self._on_result = on_result
        self._task = FileTask(operation, description, self)
        self._task.succeeded.connect(self._show_result)
        self._task.failed.connect(self._show_error)
        self._task.finished.connect(self._finish_task)
        self._task.finished.connect(self._task.deleteLater)
        self._update_actions()
        self.statusBar().showMessage(description)
        logger.info("%s", description)
        self._task.start()

    @Slot(object)
    def _show_result(self, result: object) -> None:
        if not self._closing and self._on_result is not None:
            self._on_result(result)

    @Slot(str)
    def _show_error(self, message: str) -> None:
        if not self._closing:
            logger.error("%s: %s", self._task_description, message)
            self.statusBar().showMessage(message)
            QMessageBox.warning(self, self._task_description, message)

    @Slot()
    def _finish_task(self) -> None:
        self._task = None
        self._on_result = None
        if self._closing:
            self.close()
        else:
            self._update_actions()

    @Slot()
    def choose_directory(self) -> None:
        """Start reading the chosen directory after a successful dialog."""
        start = self.history.directory('work', self._collection.directory)
        selected = QFileDialog.getExistingDirectory(self, 'Choose MCNP output directory', str(start))
        if selected:
            directory = Path(selected)
            self._load_directory(directory, preserve_checks=directory == self._collection.directory)

    @Slot()
    def refresh_directory(self) -> None:
        """Refresh the active directory and retain checks for IDs still present."""
        if self._collection.directory is not None:
            self._load_directory(self._collection.directory, preserve_checks=True)

    def _load_directory(self, directory: Path, preserve_checks: bool) -> None:
        checked = self._model.checked_ids() if preserve_checks else ()
        self._start_task(f'Reading {directory}', partial(read_directory, directory),
                         partial(self._show_tallies, directory, checked))

    def _show_tallies(self, directory: Path, checked: tuple[str, ...], result: ReadResult) -> None:
        legend_error = self._collection.replace(directory, result)
        if result.tallies:
            self.history.remember("work", directory)
        self._model.reload(checked)
        self._directory.setText(f'Directory: {directory}')
        errors = sum(diagnostic.is_error for diagnostic in result.diagnostics)
        for diagnostic in result.diagnostics:
            level = logging.WARNING if diagnostic.is_error else logging.INFO
            logger.log(level, '%s: %s', diagnostic.path, diagnostic.message)
        summary = f'Loaded {len(result.tallies)} tallies'
        if errors:
            summary += f' ({errors} files could not be read completely)'
        self.statusBar().showMessage(summary)
        logger.info("%s: %s", directory, summary)
        if not result.tallies:
            QMessageBox.warning(self, 'No tallies loaded', summary)
        if legend_error:
            self._show_legend_error(legend_error)

    @Slot(str)
    def _show_legend_error(self, message: str) -> None:
        logger.warning('%s', message)
        QMessageBox.warning(self, 'Legend settings', message)

    @Slot(QModelIndex)
    def _open_values(self, index: QModelIndex) -> None:
        if index.column() in (0, self._model.legend_column):
            return
        tally_id = self._model.tally_id(self._sorted.mapToSource(index))
        window = ValuesWindow(tally_id, self._collection.tally(tally_id), self)
        window.show()

    def _require_checked(self) -> tuple[str, ...]:
        tally_ids = self._sorted.checked_ids()
        if not tally_ids:
            QMessageBox.information(self, 'Select tallies', 'Check at least one tally.')
        return tally_ids

    @Slot()
    def open_plot(self) -> None:
        """Open a separate spectrum window for the checked datasets."""
        tally_ids = self._require_checked()
        if tally_ids:
            window = PlotWindow(
                {key: self._collection.tally(key) for key in tally_ids}, self,
                legend_path=self._collection.legend_path,
            )
            window.legend_changed.connect(self._refresh_legends)
            window.show()

    @Slot()
    def _refresh_legends(self) -> None:
        try:
            self._collection.reload_labels()
        except (OSError, ValueError) as exc:
            self._show_legend_error(str(exc))
            return
        self._model.reload(self._model.checked_ids())

    @Slot()
    def merge_checked(self) -> None:
        """Save a selected or batch merge using the current merge mode."""
        if self._batch.isChecked():
            self._start_task('Batch merging tallies', self._collection.merge_batch, self._show_merge)
        else:
            tally_ids = self._sorted.checked_ids()
            if len(tally_ids) < 2:
                QMessageBox.warning(self, 'Cannot merge tallies', 'Check at least two tallies to merge.')
                return
            operation = partial(self._collection.merge_selected, tally_ids, self._normalize.isChecked())
            self._start_task('Merging selected tallies', operation, self._show_merge)

    def _show_merge(self, result: MergeResult) -> None:
        self._collection.add_tallies(result.tallies)
        details = []
        if result.path is not None:
            self._model.reload(result.tallies)
            count = len(result.tallies)
            label = 'tally' if count == 1 else 'tallies'
            details.append(f'Saved {count} merged {label} to {result.path}.')
        if result.unmatched:
            details.append(f'{result.unmatched} tallies had no compatible partner.')
        if result.previously_merged:
            details.append(f'{result.previously_merged} previous merged results were excluded.')
        for detail in details:
            logger.info("%s", detail)
        for failure in result.failures:
            logger.warning("%s", failure)
        details.extend(result.failures)
        if result.path is None:
            logger.warning("No tallies merged.")
            self.statusBar().showMessage('No tallies merged.')
            QMessageBox.warning(self, 'No tallies merged',
                                '\n'.join(details) or 'No compatible group was found.')
        else:
            self.statusBar().showMessage(details[0])
            if len(details) > 1:
                QMessageBox.information(self, 'Batch merge complete', '\n'.join(details))

    @Slot()
    def export_checked(self) -> None:
        """Choose an XLSX file and export the checked tallies."""
        tally_ids = self._require_checked()
        if not tally_ids:
            return
        directory = self.history.directory('data', self._collection.directory)
        selected, _ = QFileDialog.getSaveFileName(
            self, 'Export selected tallies', str(directory / 'tallies.xlsx'), 'Excel workbook (*.xlsx)'
        )
        if not selected:
            return
        path = Path(selected)
        if path.suffix.lower() != '.xlsx':
            path = Path(str(path) + '.xlsx')
            if path.exists() and QMessageBox.question(
                self, 'Replace workbook?', f'{path} already exists. Replace it?',
            ) != QMessageBox.StandardButton.Yes:
                return
        self._start_task(f'Exporting {len(tally_ids)} tallies to {path}', partial(self._collection.export, path, tally_ids),
                         lambda result: self._show_export(path))

    def _show_export(self, path: Path) -> None:
        self.history.remember("data", path.parent)
        self.statusBar().showMessage(f'Exported to {path}.')
        logger.info("Exported selected tallies to %s", path)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._task is not None:
            self._closing = True
            logger.info("Waiting for file operation before closing: %s", self._task_description)
            self.statusBar().showMessage('Waiting for the file operation to finish.')
            event.ignore()
        else:
            super().closeEvent(event)
