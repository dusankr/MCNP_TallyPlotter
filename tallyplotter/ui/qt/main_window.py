"""The first Qt workflow: load a directory, check tally IDs and plot."""

import logging
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QHeaderView, QMainWindow, QMessageBox, QPushButton,
    QTableView, QVBoxLayout, QWidget,
)

from tallyplotter.application import TallyCollection
from tallyplotter.io.mcnp_output import ReadResult, read_directory
from tallyplotter.ui.qt.plot_window import PlotWindow
from tallyplotter.ui.qt.tally_model import TallyModel


logger = logging.getLogger(__name__)


class DirectoryReader(QThread):
    """Read the directory off the GUI thread and post its result."""

    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, directory: Path, parent: QWidget) -> None:
        super().__init__(parent)
        self.directory = directory

    def run(self) -> None:
        try:
            result = read_directory(self.directory)
        except OSError as exc:
            self.failed.emit(str(exc))
        except Exception:
            logger.exception('Unexpected error reading %s', self.directory)
            self.failed.emit('An unexpected error occurred while reading this directory.')
        else:
            self.loaded.emit(result)


class MainWindow(QMainWindow):
    """Show the loaded tallies and open plots for checked entries."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('MCNP 2D tally plotter (Qt preview)')
        self.resize(1050, 420)
        self._collection = TallyCollection()
        self._reader: DirectoryReader | None = None
        self._closing = False

        content = QWidget(self)
        layout = QVBoxLayout(content)
        self._model = TallyModel(self._collection, self)
        table = QTableView(content)
        table.setModel(self._model)
        table.setAlternatingRowColors(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)

        buttons = QHBoxLayout()
        self._choose = QPushButton('Select directory', content)
        self._choose.clicked.connect(self.choose_directory)
        buttons.addWidget(self._choose)
        self._plot = QPushButton('Plot data', content)
        self._plot.setEnabled(False)
        self._plot.clicked.connect(self.open_plot)
        buttons.addWidget(self._plot)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.setCentralWidget(content)
        self.statusBar().showMessage('Select a directory with MCNP output files.')

    @Slot()
    def choose_directory(self) -> None:
        """Start reading the chosen directory after a successful dialog."""
        if self._reader is not None:
            return
        start = self._collection.directory or Path.cwd()
        directory = QFileDialog.getExistingDirectory(self, 'Choose MCNP output directory', str(start))
        if not directory:
            return
        self._reader = DirectoryReader(Path(directory), self)
        self._reader.loaded.connect(self._show_tallies)
        self._reader.failed.connect(self._show_load_error)
        self._reader.finished.connect(self._finish_loading)
        self._reader.finished.connect(self._reader.deleteLater)
        self._choose.setEnabled(False)
        self._plot.setEnabled(False)
        self.statusBar().showMessage(f'Reading {directory}…')
        self._reader.start()

    @Slot(object)
    def _show_tallies(self, result: ReadResult) -> None:
        if self._closing:
            return
        directory = self._reader.directory
        self._collection.replace(directory, result)
        self._model.reload()
        errors = sum(diagnostic.is_error for diagnostic in result.diagnostics)
        for diagnostic in result.diagnostics:
            level = logging.WARNING if diagnostic.is_error else logging.INFO
            logger.log(level, '%s: %s', diagnostic.path, diagnostic.message)
        summary = f'Loaded {len(result.tallies)} tallies from {directory}'
        if errors:
            summary += f' ({errors} files could not be read completely)'
        self.statusBar().showMessage(summary)
        if not result.tallies:
            QMessageBox.warning(self, 'No tallies loaded', summary)

    @Slot(str)
    def _show_load_error(self, message: str) -> None:
        if not self._closing:
            self.statusBar().showMessage('Directory load failed.')
            QMessageBox.warning(self, 'Could not read directory', message)

    @Slot()
    def _finish_loading(self) -> None:
        self._reader = None
        if self._closing:
            self.close()
        else:
            self._choose.setEnabled(True)
            self._plot.setEnabled(bool(self._collection.ids))

    @Slot()
    def open_plot(self) -> None:
        """Open a separate spectrum window for the checked datasets."""
        tally_ids = self._model.checked_ids()
        if not tally_ids:
            QMessageBox.information(self, 'Select tallies', 'Check at least one tally to plot.')
            return
        window = PlotWindow(self._collection.select(tally_ids), self)
        window.show()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._reader is not None:
            self._closing = True
            self.statusBar().showMessage('Waiting for the directory read to finish…')
            event.ignore()
        else:
            super().closeEvent(event)
