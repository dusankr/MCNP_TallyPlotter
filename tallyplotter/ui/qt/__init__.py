"""Entry point for the opt-in Qt interface."""


def run() -> int:
    """Create the Qt application and start its event loop."""
    import os
    import sys
    from pathlib import Path

    # Conda ships an ICU with versioned exports, while Qt's Windows wheels use
    # the unversioned Windows ICU API. Select it before importing either toolkit.
    if os.name == "nt" and (Path(sys.prefix) / "conda-meta").is_dir():
        import ctypes
        system_icu = Path(os.environ["SystemRoot"]) / "System32" / "icuuc.dll"
        if system_icu.is_file():
            ctypes.WinDLL(str(system_icu))
    from PySide6.QtWidgets import QApplication

    from tallyplotter.ui.qt.main_window import MainWindow

    application = QApplication([])
    window = MainWindow()
    with window.activity.capture():
        window.show()
        return application.exec()
