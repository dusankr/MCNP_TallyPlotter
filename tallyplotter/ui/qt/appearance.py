"""Application palette and the colors of live Matplotlib figures."""

from PySide6.QtCore import QEvent
from PySide6.QtGui import QColor, QHideEvent, QPalette, QShowEvent
from PySide6.QtWidgets import QApplication
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure


DARK_MODE_KEY = "appearance/dark_mode"
Role = QPalette.ColorRole


def set_dark_mode(enabled: bool) -> None:
    """Apply a light or dark Qt palette to all application windows."""
    app = QApplication.instance()
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    palette = app.style().standardPalette()
    if enabled:
        colors = {
            Role.Window: "#26282c", Role.WindowText: "#f1f1f1",
            Role.Base: "#191b1f", Role.AlternateBase: "#22252a",
            Role.Text: "#f1f1f1", Role.Button: "#34383e", Role.ButtonText: "#f1f1f1",
            Role.ToolTipBase: "#35393f", Role.ToolTipText: "#f1f1f1",
            Role.PlaceholderText: "#b0b4bc", Role.Highlight: "#3768a1",
            Role.HighlightedText: "#ffffff", Role.Link: "#82bcfe",
        }
        for role, color in colors.items():
            palette.setColor(role, QColor(color))
        for role in (Role.WindowText, Role.Text, Role.ButtonText, Role.PlaceholderText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#8a9099"))
    else:
        # Give plots an explicitly white background in light mode.
        palette.setColor(Role.Base, QColor("#ffffff"))
    app.setPalette(palette)


class PlotCanvas(FigureCanvasQTAgg):
    """Color the displayed chart with the application palette."""

    def __init__(self, figure: Figure) -> None:
        super().__init__(figure)
        # Matplotlib's canvas starts with its own white palette.
        self.setPalette(QPalette())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self.apply_appearance()
            if self.isVisible():
                self.draw_idle()

    def hideEvent(self, event: QHideEvent) -> None:
        # A deferred canvas draw must not outlive a closing plot window.
        self._draw_pending = False
        super().hideEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.figure.stale:
            self.draw_idle()

    def apply_appearance(self) -> None:
        """Recolor existing artists without changing any data or axes limits."""
        palette = self.palette()
        base = palette.color(Role.Base)
        background = base.name()
        foreground = palette.color(Role.Text).name()
        grid = "#565a61" if base.lightness() < 128 else "#b0b0b0"

        self.figure.set_facecolor(background)
        for text in self.figure.texts:
            text.set_color(foreground)
        for axis in self.figure.axes:
            axis.set_facecolor(background)
            axis.tick_params(which="both", colors=foreground, grid_color=grid)
            for text in (axis.title, axis.xaxis.label, axis.yaxis.label, *axis.texts):
                text.set_color(foreground)
            for spine in axis.spines.values():
                spine.set_edgecolor(foreground)
            for line in axis.lines:
                if line.get_gid() == "plot-guide":
                    line.set_color(foreground)
            if legend := axis.get_legend():
                legend.get_frame().set_facecolor(background)
                legend.get_frame().set_edgecolor(grid)
                for text in legend.get_texts():
                    text.set_color(foreground)
