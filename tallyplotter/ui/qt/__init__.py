"""Entry point for the opt-in Qt interface."""


def run() -> int:
    """Create the Qt application and start its event loop."""
    from PySide6.QtWidgets import QApplication

    from tallyplotter.ui.qt.main_window import MainWindow

    application = QApplication([])
    window = MainWindow()
    window.show()
    return application.exec()
