"""Exercise activity from a Qt file worker and the main-window controls."""

import logging
import os
import tempfile
import time
import unittest
from importlib.util import find_spec
from pathlib import Path
from threading import Event
from unittest.mock import patch


@unittest.skipUnless(find_spec("PySide6"), "PySide6 is unavailable")
class ActivityTests(unittest.TestCase):
    def test_background_messages_retention_and_shutdown(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton

        from tallyplotter.ui.qt.dialog_history import DialogHistory
        from tallyplotter.ui.qt.main_window import MainWindow

        app = QApplication.instance() or QApplication(
            ["activity-tests", "-platform", os.environ.get("QT_QPA_PLATFORM", "offscreen")]
        )
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(folder / "history.ini"), QSettings.Format.IniFormat)
        window = MainWindow(history=DialogHistory(settings))
        panel = window.activity
        panel.log.setMaximumBlockCount(3)
        logger = logging.getLogger("tallyplotter")
        original_level = logger.level
        handlers = tuple(logger.handlers)
        release = Event()
        finished = Event()

        def load():
            logging.getLogger("tallyplotter.test").warning(
                "Worker diagnostic for sample.o, tally 14"
            )
            if not release.wait(5):
                raise RuntimeError("Test did not release the worker")
            finished.set()

        def wait_for(condition):
            deadline = time.monotonic() + 5
            while not condition() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(condition())

        with panel.capture():
            window.show()
            self.assertTrue(panel.isVisible())
            self.assertFalse(window.menuBar().actions())
            window._start_task("Reading sample.o", load, lambda _: None)
            try:
                wait_for(lambda: "Worker diagnostic" in panel.log.toPlainText())
                self.assertTrue(panel.log.isReadOnly())
                self.assertRegex(panel.log.toPlainText(), r"\d{4}-\d{2}-\d{2} .*WARNING .*tally 14")
                buttons = {button.text(): button for button in panel.findChildren(QPushButton)}
                with patch.object(QApplication, "clipboard") as clipboard:
                    buttons["Copy"].click()
                    clipboard.return_value.setText.assert_called_once_with(panel.log.toPlainText())
                buttons["Clear"].click()
                self.assertEqual(panel.log.toPlainText(), "")
                for index in range(5):
                    logger.info("Progress %s", index)
                wait_for(lambda: "Progress 4" in panel.log.toPlainText())
                self.assertEqual(panel.log.document().blockCount(), 3)
                self.assertNotIn("Progress 1", panel.log.toPlainText())
                self.assertFalse(window.close())
                self.assertTrue(window.isVisible())
            finally:
                release.set()
                wait_for(lambda: window._task is None)
                window.close()
        self.assertTrue(finished.is_set())
        self.assertFalse(window.isVisible())
        self.assertEqual(logger.level, original_level)
        self.assertEqual(tuple(logger.handlers), handlers)
        app.processEvents()
