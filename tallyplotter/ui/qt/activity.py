"""Display recent application messages in the main window."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class _ActivityHandler(logging.Handler):
    def __init__(self, message):
        super().__init__(level=logging.INFO)
        self.message = message
        self.setFormatter(logging.Formatter(
            "%(asctime)s  %(levelname)s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S",
        ))

    def emit(self, record: logging.LogRecord) -> None:
        self.message.emit(self.format(record))


class ActivityPanel(QDockWidget):
    """Retain recent application messages and accept logging from worker threads."""

    message = Signal(str)

    def __init__(self, parent: QWidget, *, maximum_lines: int = 1000) -> None:
        super().__init__("Activity", parent)
        self.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        body = QWidget(self)
        layout = QVBoxLayout(body)
        actions = QHBoxLayout()
        actions.addStretch()
        self.log = QPlainTextEdit(body)
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(50)
        self.log.setMaximumBlockCount(maximum_lines)
        self.log.setPlaceholderText("Application activity will appear here.")
        self.log.setAccessibleName("Application activity")
        copy = QPushButton("Copy", body)
        copy.clicked.connect(self.copy)
        actions.addWidget(copy)
        clear = QPushButton("Clear", body)
        clear.clicked.connect(self.log.clear)
        actions.addWidget(clear)
        layout.addLayout(actions)
        layout.addWidget(self.log)
        self.setWidget(body)
        self.message.connect(self.append, Qt.ConnectionType.QueuedConnection)

    @Slot(str)
    def append(self, text: str) -> None:
        scroll = self.log.verticalScrollBar()
        at_end = scroll.value() == scroll.maximum()
        position = scroll.value()
        self.log.appendPlainText(text)
        scroll.setValue(scroll.maximum() if at_end else position)

    @Slot()
    def copy(self) -> None:
        """Copy the selected activity, or the entire log if there is no selection."""
        if self.log.textCursor().hasSelection():
            self.log.copy()
        else:
            QApplication.clipboard().setText(self.log.toPlainText())

    @contextmanager
    def capture(self) -> Iterator[None]:
        """Attach the activity handler for the lifetime of the Qt application."""
        logger = logging.getLogger("tallyplotter")
        original_level = logger.level
        handler = _ActivityHandler(self.message)
        logger.addHandler(handler)
        if logger.getEffectiveLevel() > logging.INFO:
            logger.setLevel(logging.INFO)
        try:
            yield
        finally:
            logger.removeHandler(handler)
            logger.setLevel(original_level)
            handler.close()
