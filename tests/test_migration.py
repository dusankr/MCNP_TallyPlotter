"""Regression tests for the shared reader and the Qt preview."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from matplotlib.figure import Figure

from tallyplotter.application import TallyCollection
from tallyplotter.io.mcnp_output import read_directory
from tallyplotter.io.plot_settings import default_plot_settings
from tallyplotter.plotting.spectrum import prepare_spectra, render_spectra


def write_multicell(directory: Path) -> Path:
    """Create two independent spectra within one tally block."""
    path = directory / 'run.o'
    path.write_text(
        '1tally 4 nps = 123456\n tally type 4\n particle(s): neutrons\n'
        ' cell 12\n energy\n 1.0 2.0 0.1\n 3.0 8.0 0.2\n total 10.0 0.17\n\n'
        ' cell 99\n energy\n 1.0 3.0 0.4\n 3.0 10.0 0.5\n total 13.0 0.42\n\n end\n',
        encoding='utf-8',
    )
    return path


class StartupTests(unittest.TestCase):
    def test_launcher_and_backend_import_without_either_toolkit(self):
        command = (
            'import sys; import mcnp_tally_plot_main; '
            'from tallyplotter import application; '
            'from tallyplotter.plotting import spectrum; '
            'assert not any(name in sys.modules for name in ("tkinter", "PySide6"))'
        )
        result = subprocess.run(
            [sys.executable, '-B', '-c', command],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
            timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class SpectrumWorkflowTests(unittest.TestCase):
    def test_directory_keeps_cells_and_reported_metadata_and_draws_selected_spectrum(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_multicell(directory)
            (directory / 'unrelated.txt').write_text('other data', encoding='utf-8')
            (directory / 'invalid.o').write_bytes(b'\xff')
            (directory / '.hidden.o').write_bytes(b'\xff')
            result = read_directory(directory)
        self.assertEqual(tuple(result.tallies), ('run_4_cell_12', 'run_4_cell_99'))
        self.assertEqual(
            {item.path.name: item.is_error for item in result.diagnostics},
            {'unrelated.txt': False, 'invalid.o': True},
        )
        for tally_id, values, errors, total, total_error in [
            ('run_4_cell_12', [0, 2, 8], [0, .1, .2], 10, .17),
            ('run_4_cell_99', [0, 3, 10], [0, .4, .5], 13, .42),
        ]:
            tally = result.tallies[tally_id]
            self.assertEqual(tally.energy, [0, 1, 3])
            self.assertEqual(tally.flux, values)
            self.assertEqual(tally.error, errors)
            self.assertEqual((tally.total, tally.total_error, tally.nps),
                             (total, total_error, 123456))

        collection = TallyCollection()
        collection.replace(directory, result)
        settings = dict(default_plot_settings(), x_scale='linear', y_scale='linear')
        spectra = prepare_spectra({'run_4_cell_99': collection.tally('run_4_cell_99')}, settings)
        axes = Figure().add_subplot()
        render_spectra(axes, spectra, settings)
        self.assertEqual(list(axes.lines[0].get_ydata()), [0, 3, 5])
        self.assertEqual(axes.lines[0].get_label(), 'run_4_cell_99')
        error_bars = axes.containers[0].lines[2][0].get_segments()
        self.assertAlmostEqual(error_bars[0][0][1], 1.8)
        self.assertAlmostEqual(error_bars[1][1][1], 7.5)


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'PySide6 is not installed')
class QtPreviewTests(unittest.TestCase):
    def test_select_directory_and_plot_checked_cell(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QTableView

        from tallyplotter.ui.qt.main_window import MainWindow
        from tallyplotter.ui.qt.plot_window import PlotWindow

        platform = os.environ.get('QT_QPA_PLATFORM', 'offscreen')
        application = QApplication.instance() or QApplication(['tallyplotter', '-platform', platform])
        from PySide6.QtCore import QSettings
        from tallyplotter.ui.qt.dialog_history import DialogHistory
        folder = self.enterContext(tempfile.TemporaryDirectory())
        history = DialogHistory(QSettings(str(Path(folder)/"folders.ini"), QSettings.Format.IniFormat))
        window = MainWindow(history=history)
        self.addCleanup(application.processEvents)
        self.addCleanup(window.close)
        window.show()
        with tempfile.TemporaryDirectory() as temporary:
            write_multicell(Path(temporary))
            buttons = {button.text(): button for button in window.findChildren(QPushButton)}
            with patch.object(QFileDialog, 'getExistingDirectory', return_value=temporary):
                QTest.mouseClick(buttons['Select directory'], Qt.MouseButton.LeftButton)
            deadline = time.monotonic() + 5
            while not buttons['Plot data'].isEnabled() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(buttons['Plot data'].isEnabled())
            table = window.findChild(QTableView, "spectrumTallies")
            self.assertEqual(table.model().rowCount(), 2)
            table.setCurrentIndex(table.model().index(1, 0))
            QTest.keyClick(table, Qt.Key.Key_Space)
            self.assertEqual(table.model().checked_ids(), ('run_4_cell_99',))
            QTest.mouseClick(buttons['Plot data'], Qt.MouseButton.LeftButton)
            plot = window.findChild(PlotWindow)
            self.assertIsNotNone(plot)
            self.assertTrue(plot.isVisible())
            self.assertEqual(plot.axes.lines[0].get_label(), 'run_4_cell_99')
            self.assertEqual(list(plot.axes.lines[0].get_ydata()), [0, 3, 5])
            plot.close()
