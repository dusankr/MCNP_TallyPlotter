"""Checkable table of stable tally IDs."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

from tallyplotter.application import TallyCollection


class TallyModel(QAbstractTableModel):
    """Show loaded tally metadata and track checked IDs independently of rows."""

    headings = ('Plot', 'Tally ID', 'Number', 'Type', 'Particle', 'NPS', 'Bins',
                'Cutoff (MeV)', 'Minimum (MeV)', 'Maximum (MeV)')

    def __init__(self, collection: TallyCollection, parent=None) -> None:
        super().__init__(parent)
        self._collection = collection
        self._ids: tuple[str, ...] = ()
        self._checked: set[str] = set()

    def reload(self) -> None:
        """Display the new collection and clear the previous selection."""
        self.beginResetModel()
        self._ids = self._collection.ids
        self._checked.clear()
        self.endResetModel()

    def checked_ids(self) -> tuple[str, ...]:
        """Return checked tally IDs in display order."""
        return tuple(tally_id for tally_id in self._ids if tally_id in self._checked)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._ids)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headings)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headings[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        tally_id = self._ids[index.row()]
        column = index.column()
        if column == 0 and role == Qt.ItemDataRole.CheckStateRole:
            return (Qt.CheckState.Checked if tally_id in self._checked
                    else Qt.CheckState.Unchecked)
        tally = self._collection.tally(tally_id)
        if role == Qt.ItemDataRole.ForegroundRole and tally.has_only_zero_values:
            return QColor('#c00000')
        if role == Qt.ItemDataRole.DisplayRole:
            return (None, tally_id, int(tally.tally_num), tally.tally_type, tally.particle,
                    str(tally.nps) if tally.nps is not None else 'N/A',
                    tally.num_bins, tally.cutoff_energy, tally.energy_min,
                    tally.energy_max)[column]
        return None

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if not index.isValid() or index.column() != 0 or role != Qt.ItemDataRole.CheckStateRole:
            return False
        tally_id = self._ids[index.row()]
        if Qt.CheckState(value) == Qt.CheckState.Checked:
            self._checked.add(tally_id)
        else:
            self._checked.discard(tally_id)
        self.dataChanged.emit(index, index, [role])
        return True
