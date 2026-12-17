"""Run modal file jobs while the Qt event loop continues to paint windows."""

import logging
from collections.abc import Callable

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout


class _Job(QThread):
    def __init__(self, operation, description: str):
        super().__init__()
        self.operation = operation
        self.description = description
        self.result = self.error = None

    def run(self):
        logger = logging.getLogger(__name__)
        logger.info("%s", self.description)
        try:
            self.result = self.operation()
        except (OSError, ValueError, ImportError) as exc:
            logger.warning("%s: %s", self.description, exc)
            self.error = exc
        except Exception as exc:
            logger.exception("%s failed", self.description)
            self.error = exc


class _BusyDialog(QDialog):
    def reject(self):
        # A file writer must finish before its window and thread are destroyed.
        pass


def file_job(parent, description: str, operation: Callable):
    """Return a worker's result or report its exception to the calling slot."""
    dialog = _BusyDialog(parent)
    dialog.setWindowTitle(description)
    dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(description))
    progress = QProgressBar()
    progress.setRange(0, 0)
    layout.addWidget(progress)
    job = _Job(operation, description)
    job.finished.connect(dialog.accept)
    job.start()
    dialog.exec()
    job.wait()
    dialog.deleteLater()
    if job.error is not None:
        raise ValueError(f"{description}: {job.error}") from job.error
    return job.result
