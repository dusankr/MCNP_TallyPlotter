"""A window that owns its Qt canvas, toolbar and spectrum settings."""

from collections.abc import Iterable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow, QVBoxLayout, QWidget
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure

from modules.tally_data import Tally
from tallyplotter.plotting.spectrum import SpectrumSettings, prepare_spectra, render_spectra


class PlotWindow(QMainWindow):
    """Display the initial spectrum view for the selected tallies."""

    def __init__(self, tallies: Iterable[Tally], parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('MCNP tally plot')
        self.resize(850, 600)
        self.settings = SpectrumSettings()
        self.figure = Figure(layout='constrained')
        self.axes = self.figure.add_subplot()
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.canvas)
        self.setCentralWidget(content)
        render_spectra(self.axes, prepare_spectra(tallies, self.settings), self.settings)
        self.canvas.draw_idle()
