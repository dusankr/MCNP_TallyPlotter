"""Exercise plot settings at their GUI and renderer boundaries."""

import importlib.util
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from matplotlib.figure import Figure

from modules.tally_data import Tally
from tallyplotter.io.plot_settings import (
    default_plot_settings, load_settings, load_settings_document, parse_settings,
    plot_presets, save_settings,
)
from tallyplotter.plotting.spectrum import prepare_spectra, render_spectra


def sample_tallies():
    return {
        key: Tally(4, 4, 'neutrons', [0., 1., 2.], values, [0., .1, .1],
                   0., values, legend_name=key)
        for key, values in [('source', [0., 4., 8.]), ('reference', [0., 2., 0.])]
    }


class RenderControlsTests(unittest.TestCase):
    def test_ratio_scale_average_gaps_and_secondary_axis_are_headless(self):
        settings = dict(default_plot_settings(), ratio='reference', moving_average_mode='both',
                        curve_multipliers={'source': 4., 'reference': 2.},
                        line_width=3., ratio_reference_line=True, xs_switch=True)
        tallies = sample_tallies()
        spectra = prepare_spectra(tallies, settings)
        self.assertEqual(spectra[0].values, [0., 4., 0.])
        self.assertEqual(spectra[0].average[0], 4.)
        self.assertTrue(math.isnan(spectra[0].average[1]))
        axes = Figure().add_subplot()
        secondary = render_spectra(axes, spectra, settings, {'XS': ([1., 2.], [3., 4.])})
        self.assertEqual(axes.get_ylabel(), 'Ratio (-)')
        self.assertIn('source × 4', axes.lines[0].get_label())
        self.assertEqual(list(axes.lines[-1].get_ydata()), [1., 1.])
        self.assertEqual(secondary.lines[0].get_linewidth(), 3.)
        self.assertEqual(list(secondary.lines[0].get_ydata()), [3., 4.])
        self.assertEqual(tallies['source'].flux, [0., 4., 8.])


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'PySide6 is not installed')
class PlotControlsTests(unittest.TestCase):
    def test_saved_settings_manual_replot_and_export_are_isolated(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QPushButton, QWidget
        from tallyplotter.ui.qt.plot_window import PlotWindow

        app = QApplication.instance() or QApplication([
            'tallyplotter', '-platform', os.environ.get('QT_QPA_PLATFORM', 'offscreen')
        ])
        parent = QWidget()
        self.addCleanup(app.processEvents)
        with tempfile.TemporaryDirectory() as directory:
            from PySide6.QtCore import QSettings
            from tallyplotter.ui.qt.dialog_history import DialogHistory
            parent.history = DialogHistory(QSettings(str(Path(directory)/"folders.ini"), QSettings.Format.IniFormat))
            path = Path(directory) / 'config.toml'
            settings = dict(default_plot_settings(), y_scale='linear', export_dir_path=path.parent,
                            curve_multipliers={'source': 2.})
            save_settings(path, settings)
            tallies = sample_tallies()
            first = PlotWindow(tallies, parent, use_saved_config=True, config_path=path)
            second = PlotWindow(tallies, parent, config_path=path)
            self.assertEqual(list(first.axes.lines[0].get_ydata()), [0., 8., 16.])
            self.assertEqual(list(second.axes.lines[0].get_ydata()), [0., 4., 8.])
            first.controls.fields['Auto replot'].setChecked(False)
            choice = first.controls.fields['moving_average_mode']
            choice.setCurrentIndex(choice.findData('average'))
            first.controls.fields['y_max'].setText('22')
            self.assertEqual(first.settings['moving_average_mode'], 'original')
            first.replot()
            self.assertIn('moving average', first.axes.lines[0].get_label())
            self.assertEqual(first.axes.get_ylim()[1], 22)
            self.assertNotEqual(second.axes.get_ylim()[1], 22)
            self.assertEqual(
                [first.controls.tabText(i) for i in range(first.controls.count())],
                ['Plot', 'Data', 'Appearance', 'XS', 'Export'],
            )
            for index, field in ((0, 'xs_switch'), (1, 'tally_multiplier'),
                                 (2, 'leg_pos'), (4, 'fig_dpi')):
                self.assertTrue(first.controls.widget(index).isAncestorOf(first.controls.fields[field]))
            with patch.object(QInputDialog, 'getText', return_value=('Comparison run', True)):
                first.save_settings()
            document = load_settings_document(path)
            preset = plot_presets(document)['Comparison run']
            self.assertEqual(parse_settings(preset)['y_max'], 22)
            self.assertIsNone(load_settings(path)['y_max'])
            index = second.config_choices.findText('Comparison run')
            if index < 0:
                second.reload_settings()
                index = second.config_choices.findText('Comparison run')
            self.assertGreater(index, 0)
            second.config_choices.activated.emit(index)
            self.assertEqual(second.axes.get_ylim()[1], 22)
            self.assertEqual(second.settings['moving_average_mode'], 'average')
            self.assertEqual(second.settings['curve_multipliers'], {'source': 2.})

            editor, = (button for button in second.findChildren(QPushButton)
                       if button.text() == 'Legend editor…')
            with patch.object(QInputDialog, 'getMultiLineText',
                              return_value=('[legend]\nsource = "Reference"\n', True)):
                editor.click()
            self.assertIn('Reference', second.axes.lines[0].get_label())
            path.write_text('[broken', encoding='utf-8')
            first.reload_settings()
            self.assertEqual(first.axes.get_ylim()[1], 22)
            self.assertIn('Could not load', first.statusBar().currentMessage())
            figure_path = path.parent / 'spectrum'
            before = tuple(first.figure.get_size_inches())
            with patch.object(QFileDialog, 'getSaveFileName',
                              return_value=(str(figure_path), 'PNG (*.png)')):
                first.toolbar.save_figure()
            self.assertTrue(figure_path.with_suffix('.png').is_file())
            self.assertEqual(tuple(first.figure.get_size_inches()), before)
            first.close()
            second.close()
            app.processEvents()
            self.assertFalse(first.canvas._draw_pending)


    def test_choose_and_change_curves_from_iaea_export(self):
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtWidgets import (
            QApplication, QDialog, QFileDialog, QListWidget, QPushButton, QWidget,
        )

        from tallyplotter.ui.qt.dialog_history import DialogHistory
        from tallyplotter.ui.qt.plot_window import PlotWindow

        app = QApplication.instance() or QApplication([
            'tallyplotter', '-platform', os.environ.get('QT_QPA_PLATFORM', 'offscreen'),
        ])
        parent = QWidget()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            history = QSettings(str(folder / 'folders.ini'), QSettings.Format.IniFormat)
            parent.history = DialogHistory(history)
            path = folder / 'xs.txt'
            path.write_text(
                '#name: library one\n#data...\n1 2\n2 3\n//\n'
                'name: library two\n1 8\n2 9\n//\n'
                '#name: library three\n1 4\n2 5\n//\n', encoding='utf-8',
            )
            window = PlotWindow(sample_tallies(), parent, config_path=folder / 'config.toml')
            window.show()

            def choose(dialog, rows):
                choices = dialog.findChild(QListWidget)
                self.assertEqual([choices.item(i).text() for i in range(choices.count())],
                                 ['library one', 'library two', 'library three'])
                for i in range(choices.count()):
                    choices.item(i).setCheckState(
                        Qt.CheckState.Checked if i in rows else Qt.CheckState.Unchecked
                    )
                return QDialog.DialogCode.Accepted

            with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), 'Auto detect (*)')), \
                    patch('tallyplotter.ui.qt.plot_window.file_job', side_effect=lambda owner, label, run: run()), \
                    patch.object(QDialog, 'exec', new=lambda dialog: choose(dialog, {1, 2})):
                window._choose_xs()
            self.assertEqual(window.settings['xs_reactions'], ['library two', 'library three'])
            self.assertEqual([line.get_label() for line in window.secondary.lines],
                             ['library two', 'library three'])

            button, = (button for button in window.findChildren(QPushButton)
                       if button.text() == 'Choose curves…')
            self.assertTrue(button.isEnabled())
            with patch.object(QDialog, 'exec', new=lambda dialog: choose(dialog, {0})):
                button.click()
            self.assertEqual(window.settings['xs_reactions'], ['library one'])
            self.assertEqual(list(window.secondary.lines[0].get_ydata()), [2, 3])
            with patch.object(QDialog, 'exec', return_value=QDialog.DialogCode.Rejected):
                button.click()
            self.assertEqual(window.settings['xs_reactions'], ['library one'])
            window.close()
            app.processEvents()


    def test_scale_buttons_and_persistent_main_appearance(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QApplication, QCheckBox, QRadioButton
        from matplotlib.colors import to_rgba

        from tallyplotter.ui.qt.appearance import set_dark_mode
        from tallyplotter.ui.qt.dialog_history import DialogHistory
        from tallyplotter.ui.qt.main_window import MainWindow
        from tallyplotter.ui.qt.plot_window import PlotWindow

        app = QApplication.instance() or QApplication([
            'tallyplotter', '-platform', os.environ.get('QT_QPA_PLATFORM', 'offscreen'),
        ])
        self.addCleanup(set_dark_mode, False)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            preferences = folder / 'app.ini'
            history = DialogHistory(QSettings(str(preferences), QSettings.Format.IniFormat))
            main = MainWindow(history=history)
            window = PlotWindow(sample_tallies(), main, config_path=folder / 'config.toml')
            main.show()
            window.show()
            try:
                linear = window.controls.findChild(QRadioButton, 'y_scale_linear')
                logarithmic = window.controls.findChild(QRadioButton, 'y_scale_log')
                self.assertTrue(logarithmic.isChecked())
                self.assertEqual(window.axes.get_yscale(), 'log')
                linear.click()
                self.assertEqual(window.axes.get_yscale(), 'linear')
                self.assertFalse(logarithmic.isChecked())

                window.controls.fields['Auto replot'].setChecked(False)
                logarithmic.click()
                self.assertEqual(window.axes.get_yscale(), 'linear')
                window.axes.set_xlim(0.8, 2.4)
                dark, = (box for box in main.findChildren(QCheckBox) if box.text() == 'Dark mode')
                dark.click()
                app.processEvents()
                base = main.palette().color(QPalette.ColorRole.Base)
                self.assertLess(base.lightness(), 128)
                self.assertEqual(window.axes.get_facecolor(), to_rgba(base.name()))
                self.assertEqual(window.axes.get_yscale(), 'linear')
                self.assertEqual(window.axes.get_xlim(), (0.8, 2.4))
                self.assertTrue(logarithmic.isChecked())
                self.assertEqual(window.axes.get_legend().get_texts()[0].get_color(),
                                 main.palette().color(QPalette.ColorRole.Text).name())

                new_history = DialogHistory(QSettings(str(preferences), QSettings.Format.IniFormat))
                reopened = MainWindow(history=new_history)
                try:
                    saved, = (box for box in reopened.findChildren(QCheckBox)
                              if box.text() == 'Dark mode')
                    self.assertTrue(saved.isChecked())
                finally:
                    reopened.close()

                window.replot()
                self.assertEqual(window.axes.get_yscale(), 'log')
                self.assertEqual(window.axes.get_facecolor(), to_rgba(base.name()))
                dark.click()
                app.processEvents()
                self.assertEqual(window.axes.get_facecolor(), to_rgba('white'))
            finally:
                window.close()
                main.close()
                app.processEvents()
