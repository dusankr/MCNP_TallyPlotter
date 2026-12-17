"""Main-window workflow parity and stable tally ID regression checks."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from tallyplotter.application import TallyCollection
from tallyplotter.io.mcnp_output import read_directory, read_output
from tallyplotter.io.plot_settings import default_plot_settings
from tallyplotter.plotting.spectrum import prepare_spectra


def write_tally(path: Path, number: int, histories: int, value: int, second_cell=False) -> None:
    """Write a compact synthetic energy tally, optionally with a second cell."""
    text = f'1tally {number} nps = {histories}\n tally type 4\n particle(s): neutrons\n'
    for cell, flux in ((1, value), (2, value + 1)) if second_cell else ((1, value),):
        text += (f' cell {cell}\n energy\n 1.0 {flux}.0 0.1\n'
                 f' 3.0 {2 * flux}.0 0.2\n total {3 * flux}.0 0.17\n\n')
    path.write_text(text + ' end\n', encoding='utf-8')


class BackendWorkflows(unittest.TestCase):
    def test_batch_merge_legacy_legends_excel_and_ratio(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_tally(directory / 'a.o', 4, 20, 2, second_cell=True)
            write_tally(directory / 'b.o', 4, 20, 4, second_cell=True)
            config = directory / 'cfg'
            config.mkdir()
            legend_path = config / 'legend.toml'
            legend_path.with_name('config_legend').write_text(
                '[legend]\na_4_cell_1 = "Reference"\n', encoding='utf-8'
            )
            collection = TallyCollection(legend_path)
            self.assertIsNone(collection.replace(directory, read_directory(directory)))
            self.assertEqual(collection.tally('a_4_cell_1').legend_name, 'Reference')
            collection.set_legend('b_4_cell_2', '  Selected cell  ')
            self.assertIsNone(collection.replace(directory, read_directory(directory)))
            self.assertEqual(collection.tally('a_4_cell_1').legend_name, 'Reference')
            self.assertEqual(collection.tally('b_4_cell_2').legend_name, 'Selected cell')

            selected = ['a_4_cell_1', 'b_4_cell_1']
            merged = collection.merge_selected(selected, normalize_by_nps=False)
            collection.add_tallies(merged.tallies)
            self.assertEqual(list(merged.tallies), list(read_output(merged.path).tallies))
            batch = collection.merge_batch()
            self.assertEqual(batch.previously_merged, 1)
            self.assertEqual(batch.failures, [])
            reloaded = read_output(batch.path)
            self.assertEqual(set(reloaded.tallies), set(batch.tallies))
            self.assertEqual(reloaded.tallies[f'{batch.path.stem}_4_cell_2'].flux, [0, 8, 16])

            workbook = directory / 'selected.xlsx'
            collection.export(workbook, ['b_4_cell_2', 'a_4_cell_1'])
            with workbook.open('rb') as source:
                book = load_workbook(source, read_only=True)
                rows = list(book.active.values)
                book.close()
            self.assertEqual(rows[0][:6],
                             ('information', 'energy (MeV)', 'flux', 'flux norm. per MeV', 'error', ' '))
            self.assertEqual(rows[2][0:5], ('b', 1, 5, 5, 0.1))
            self.assertEqual(rows[2][6:11], ('a', 1, 2, 2, 0.1))
            self.assertEqual(rows[10][0], '---')

            settings = dict(default_plot_settings(), ratio=selected[0], data_var=False)
            ratio, = prepare_spectra({key: collection.tally(key) for key in selected}, settings)
            self.assertEqual(ratio.values[1:], [2, 2])

    def test_workflows_in_fresh_process_without_tk_or_qt(self):
        command = (
            'import sys, unittest; import test_main_workflows; '
            'suite = unittest.TestSuite([test_main_workflows.BackendWorkflows('
            '"test_batch_merge_legacy_legends_excel_and_ratio")]); '
            'result = unittest.TextTestRunner().run(suite); '
            'assert result.wasSuccessful(); '
            'assert not {"tkinter", "PySide6"}.intersection(sys.modules)'
        )
        result = subprocess.run(
            [sys.executable, '-B', '-c', 'import sys; sys.path.insert(0, "tests"); ' + command],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
            timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'PySide6 is not installed')
class QtMainWorkflows(unittest.TestCase):
    def test_sorted_edit_values_merge_export_and_refresh(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import (
            QApplication, QCheckBox, QFileDialog, QLineEdit, QMessageBox, QPushButton, QTableView,
        )

        from tallyplotter.ui.qt.main_window import MainWindow
        from tallyplotter.ui.qt.values_window import ValuesWindow

        platform = os.environ.get('QT_QPA_PLATFORM', 'offscreen')
        app = QApplication.instance() or QApplication(['tallyplotter', '-platform', platform])
        warning = self.enterContext(patch.object(QMessageBox, 'warning'))
        temporary_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_dir.cleanup)
        base = Path(temporary_dir.name)
        directory = base / 'outputs'
        directory.mkdir()
        write_tally(directory / 'a.o', 2, 20, 0)
        write_tally(directory / 'b.o', 10, 30, 6)
        write_tally(directory / 'c.o', 10, 10, 2)
        legend_path = base / 'legend.toml'
        from PySide6.QtCore import QSettings
        from tallyplotter.ui.qt.dialog_history import DialogHistory
        history = DialogHistory(QSettings(str(base/"folders.ini"), QSettings.Format.IniFormat))
        window = MainWindow(legend_path, history=history)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.close)
        window.show()
        buttons = {button.text(): button for button in window.findChildren(QPushButton)}
        options = {box.text(): box for box in window.findChildren(QCheckBox)}
        table = window.findChild(QTableView, "spectrumTallies")
        model = table.model()

        def click(text):
            QTest.mouseClick(buttons[text], Qt.MouseButton.LeftButton)

        def wait_for_file_task():
            deadline = time.monotonic() + 5
            while not buttons['Select directory'].isEnabled() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(buttons['Select directory'].isEnabled())

        def tally_ids():
            return [model.data(model.index(row, 2)) for row in range(model.rowCount())]

        def index(tally_id, column):
            return model.index(tally_ids().index(tally_id), column)

        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(directory)):
            click('Select directory')
            wait_for_file_task()
            table.sortByColumn(4, Qt.SortOrder.AscendingOrder)
            self.assertEqual(tally_ids()[0], 'a_2')
            self.assertEqual(model.data(index('a_2', 2), Qt.ItemDataRole.ForegroundRole),
                             QColor('#c00000'))

            for tally_id in ('b_10', 'c_10'):
                table.setCurrentIndex(index(tally_id, 0))
                QTest.keyClick(table, Qt.Key.Key_Space)
            table.sortByColumn(7, Qt.SortOrder.DescendingOrder)
            self.assertEqual(tally_ids(), ['b_10', 'a_2', 'c_10'])
            self.assertEqual(model.checked_ids(), ('b_10', 'c_10'))

            legend_index = index('c_10', 3)
            table.setCurrentIndex(legend_index)
            table.edit(legend_index)
            editor = table.findChild(QLineEdit)
            self.assertIsNotNone(editor)
            editor.setText('Third output')
            QTest.keyClick(editor, Qt.Key.Key_Return)
            app.processEvents()
            self.assertEqual(model.data(index('c_10', 3)), 'Third output')
            self.assertEqual(model.data(index('b_10', 3)), 'b_10')

            table.doubleClicked.emit(index('c_10', 2))
            values = window.findChild(ValuesWindow)
            self.assertIsNotNone(values)
            values_model = values.findChild(QTableView).model()
            self.assertEqual(values_model.data(values_model.index(0, 2)), '2.00000000E+00')
            self.assertEqual(values_model.data(values_model.index(2, 1)), 'Total')
            values.close()

            workbook = base / 'checked.xlsx'
            with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(workbook), '')):
                click('Export tally to XLSX')
                wait_for_file_task()
            self.assertTrue(workbook.is_file())
            book = load_workbook(workbook, read_only=True)
            try:
                self.assertEqual((book.active['A3'].value, book.active['G3'].value), ('b', 'c'))
            finally:
                book.close()

            options['Total NPS normalization'].setChecked(True)
            self.assertFalse(options['Batch merge all tallies'].isEnabled())
            click('Merge tallies')
            wait_for_file_task()
            merged_id, = model.checked_ids()
            merged_path = directory / f'{merged_id.rsplit("_", 1)[0]}.o'
            merged = read_output(merged_path).tallies[merged_id]
            self.assertEqual(merged.nps, 40)
            self.assertEqual(merged.flux, [0, 5, 10])

            write_tally(directory / 'd.o', 10, 1, 3)
            click('Update directory')
            wait_for_file_task()
            self.assertIn('d_10', tally_ids())
            self.assertEqual(model.checked_ids(), (merged_id,))
            self.assertEqual(model.data(index('c_10', 3)), 'Third output')
            write_tally(directory / 'e.o', 10, 30, 9)
            click('Update directory')
            wait_for_file_task()
            options['Total NPS normalization'].setChecked(False)
            options['Batch merge all tallies'].setChecked(True)
            self.assertFalse(options['Total NPS normalization'].isEnabled())
            with patch.object(QMessageBox, 'information') as batch_summary:
                click('Merge tallies')
                wait_for_file_task()
                batch_summary.assert_called_once()
            batch_id, = model.checked_ids()
            self.assertTrue(batch_id.endswith('_10_cell_1'))
            batch_path = directory / f'{batch_id.split("_batch_merged", 1)[0]}_batch_merged.o'
            self.assertEqual(read_output(batch_path).tallies[batch_id].flux, [0, 15, 30])
            warning.assert_not_called()
        window.close()
