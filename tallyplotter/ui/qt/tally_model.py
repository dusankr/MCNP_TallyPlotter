"""Checkable, sortable table of stable tally IDs."""

import math

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from tallyplotter.application import TallyCollection
from tallyplotter.core.merge import split_tally_key


class TallyModel(QAbstractTableModel):
    """Show loaded tally metadata and track checked IDs independently of rows."""

    legend_column = 3
    headings = ('Plot', 'File', 'Tally ID', 'Legend', 'Number', 'Type', 'Particle',
                'NPS', 'Bins', 'Cutoff (MeV)', 'Minimum (MeV)', 'Maximum (MeV)',
                'Checks', 'Rel. Error', 'VoV', 'Slope', 'FoM', 'Comment')
    numeric_columns = frozenset((4, 5, 7, 8, 9, 10, 11, 13, 14, 15, 16))
    edit_failed = Signal(str)

    def __init__(self, collection: TallyCollection, parent=None) -> None:
        super().__init__(parent)
        self._collection = collection
        self._ids: tuple[str, ...] = ()
        self._checked: set[str] = set()
        self._zero_values: set[str] = set()

    def reload(self, checked_ids=()) -> None:
        """Display the current collection and check the requested IDs."""
        self.beginResetModel()
        self._ids = self._collection.ids
        self._checked = set(checked_ids).intersection(self._ids)
        self._zero_values = {
            tally_id for tally_id in self._ids
            if self._collection.tally(tally_id).has_only_zero_values
        }
        self.endResetModel()

    def checked_ids(self) -> tuple[str, ...]:
        """Return checked tally IDs in load order."""
        return tuple(tally_id for tally_id in self._ids if tally_id in self._checked)

    def toggle_all(self) -> None:
        """Clear a full selection, or check every tally."""
        if not self._ids:
            return
        self._checked = set() if len(self._checked) == len(self._ids) else set(self._ids)
        self.dataChanged.emit(self.index(0, 0), self.index(len(self._ids) - 1, 0),
                              [Qt.ItemDataRole.CheckStateRole])

    def tally_id(self, index: QModelIndex) -> str:
        """Resolve a source model index to its stable tally ID."""
        return self._ids[index.row()]

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._ids)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headings)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headings[section]
        return super().headerData(section, orientation, role)

    def sort_value(self, index: QModelIndex):
        """Return raw values, preserving exact Python integers for large NPS."""
        tally_id = self.tally_id(index)
        tally = self._collection.tally(tally_id)
        return (
            tally_id in self._checked, split_tally_key(tally_id, tally)[0],
            tally_id, tally.legend_name, int(tally.tally_num), tally.tally_type, tally.particle,
            tally.nps, tally.num_bins, tally.cutoff_energy, tally.energy_min, tally.energy_max,
            tally.checks_passed, tally.relative_error, tally.variance_of_variance,
            tally.slope, tally.figure_of_merit, tally.comment,
        )[index.column()]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        tally_id = self.tally_id(index)
        column = index.column()
        if column == 0 and role == Qt.ItemDataRole.CheckStateRole:
            return (Qt.CheckState.Checked if tally_id in self._checked
                    else Qt.CheckState.Unchecked)
        if role == Qt.ItemDataRole.ForegroundRole and tally_id in self._zero_values:
            base = QApplication.palette().color(QPalette.ColorRole.Base)
            return QColor('#ff8b8b' if base.lightness() < 128 else '#c00000')
        if role == Qt.ItemDataRole.DisplayRole or (
            role == Qt.ItemDataRole.EditRole and column == self.legend_column
        ):
            if column == 0:
                return None
            value = self.sort_value(index)
            if column == 7 or value is None:
                return str(value) if value is not None else 'N/A'
            return value
        return None

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid():
            if index.column() == 0:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            elif index.column() == self.legend_column:
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if not index.isValid():
            return False
        tally_id = self.tally_id(index)
        if index.column() == 0 and role == Qt.ItemDataRole.CheckStateRole:
            if Qt.CheckState(value) == Qt.CheckState.Checked:
                self._checked.add(tally_id)
            else:
                self._checked.discard(tally_id)
            roles = [role]
        elif index.column() == self.legend_column and role == Qt.ItemDataRole.EditRole:
            try:
                self._collection.set_legend(tally_id, value)
            except (OSError, ValueError) as exc:
                self.edit_failed.emit(str(exc))
                return False
            roles = [Qt.ItemDataRole.DisplayRole, role]
        else:
            return False
        self.dataChanged.emit(index, index, roles)
        return True


def _number(value):
    if isinstance(value, int):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class TallySortModel(QSortFilterProxyModel):
    """Sort metadata while preserving source indexes and keeping missing values last."""

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        model = self.sourceModel()
        first = model.sort_value(left)
        second = model.sort_value(right)
        if left.column() in model.numeric_columns:
            first, second = _number(first), _number(second)
            if first is None or second is None:
                if first is None and second is None:
                    return False
                return (first is None) == (self.sortOrder() == Qt.SortOrder.DescendingOrder)
            return first < second
        return str(first).casefold() < str(second).casefold()

    def checked_ids(self) -> tuple[str, ...]:
        """Return checked tally IDs in the table's current display order."""
        model = self.sourceModel()
        checked = set(model.checked_ids())
        ordered = (model.tally_id(self.mapToSource(self.index(row, 0)))
                   for row in range(self.rowCount()))
        return tuple(tally_id for tally_id in ordered if tally_id in checked)
