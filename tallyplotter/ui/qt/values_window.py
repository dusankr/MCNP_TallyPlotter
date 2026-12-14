"""Scrollable read-only tally values and reported total."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QLabel, QTableView, QVBoxLayout, QWidget,
)

from modules.tally_data import Tally
from tallyplotter.core.spectrum import format_number, tally_value_rows


class ValuesModel(QAbstractTableModel):
    """Present real tally bins and the reported energy-integrated total."""

    headings = ('Bin', 'Energy upper bound (MeV)', 'Tally value', 'Relative error', 'Value / MeV')

    def __init__(self, tally: Tally, parent: QWidget) -> None:
        super().__init__(parent)
        self._rows = tally_value_rows(tally)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headings)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headings[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        row, column = index.row(), index.column()
        values = self._rows[row]
        if column == 0:
            return '' if values[0] == 'Total' else row + 1
        return format_number(values[column - 1])


class ValuesWindow(QDialog):
    """Show the values of the tally activated in the main table."""

    def __init__(self, tally_id: str, tally: Tally, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f'Tally values - {tally_id}')
        self.resize(760, 400)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f'Tally {tally.tally_num}   Particle: {tally.particle}', self))
        table = QTableView(self)
        table.setModel(ValuesModel(tally, table))
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)
