"""Own loaded tallies and resolve selections by their reader IDs."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from modules.tally_data import Tally
from tallyplotter.io.excel import export_tallies
from tallyplotter.io.legends import LEGEND_FILENAME, read_labels, write_label
from tallyplotter.io.mcnp_output import ReadResult
from tallyplotter.io.merge_output import save_batch_merge, save_merged_tally


@dataclass
class MergeResult:
    """Saved merge output, its loaded entries, and any skipped groups."""

    path: Path | None
    tallies: dict[str, Tally] = field(default_factory=dict)
    unmatched: int = 0
    previously_merged: int = 0
    failures: list[str] = field(default_factory=list)


class TallyCollection:
    """The currently loaded directory and its tally datasets."""

    def __init__(self, legend_path: Path | None = None) -> None:
        self.directory: Path | None = None
        self._tallies: dict[str, Tally] = {}
        self.legend_path = legend_path if legend_path is not None else Path.cwd() / LEGEND_FILENAME
        self._labels: dict[str, str] = {}

    @property
    def ids(self) -> tuple[str, ...]:
        """Return the tally IDs in load order."""
        return tuple(self._tallies)

    def replace(self, directory: Path, result: ReadResult) -> str | None:
        """Replace loaded tallies and report a legend read error if one occurred."""
        self.directory = directory
        self._tallies.clear()
        error = None
        try:
            self._labels = read_labels(self.legend_path)
        except (OSError, ValueError) as exc:
            error = f'Could not read {self.legend_path}: {exc}'
        self.add_tallies(result.tallies)
        return error

    def reload_labels(self) -> None:
        """Refresh saved labels for the loaded tallies."""
        self._labels = read_labels(self.legend_path)
        for tally_id, tally in self._tallies.items():
            tally.legend_name = self._labels.get(tally_id, tally_id)

    def add_tallies(self, tallies: dict[str, Tally]) -> None:
        """Add new tallies with their saved labels or IDs as defaults."""
        for tally_id, tally in tallies.items():
            tally.legend_name = self._labels.get(tally_id, tally_id)
        self._tallies.update(tallies)

    def tally(self, tally_id: str) -> Tally:
        """Return the dataset identified by its full tally ID."""
        return self._tallies[tally_id]

    def select(self, tally_ids: Iterable[str]) -> tuple[Tally, ...]:
        """Resolve selected IDs in the caller's requested order."""
        return tuple(self.tally(tally_id) for tally_id in tally_ids)

    def set_legend(self, tally_id: str, name: str) -> None:
        """Persist the label before changing the loaded tally."""
        tally = self.tally(tally_id)
        label = write_label(self.legend_path, tally_id, name)
        self._labels[tally_id] = label
        tally.legend_name = label

    def merge_selected(self, tally_ids: Iterable[str], normalize_by_nps: bool) -> MergeResult:
        """Save the selected merge and return its new tally for the GUI to add."""
        if self.directory is None:
            raise ValueError('Load a directory before merging tallies.')
        named = [(tally_id, self.tally(tally_id)) for tally_id in tally_ids]
        output, merged = save_merged_tally(named, self.directory, normalize_by_nps)
        return MergeResult(output, {f'{output.stem}_{merged.tally_num}': merged})

    def merge_batch(self) -> MergeResult:
        """Save compatible source groups and return their reloadable IDs."""
        if self.directory is None:
            raise ValueError('Load a directory before merging tallies.')
        path, entries, unmatched, previous, failures = save_batch_merge(self._tallies, self.directory)
        tallies = {}
        for entry in entries:
            tally = entry['merged']
            item = entry['item'] or 'cell_1'
            tallies[f'{path.stem}_{tally.tally_num}_{item}'] = tally
        return MergeResult(path, tallies, unmatched, previous, failures)

    def export(self, path: Path, tally_ids: Iterable[str]) -> None:
        """Write an Excel workbook for the given tally IDs."""
        export_tallies(path, [(tally_id, self.tally(tally_id)) for tally_id in tally_ids])
