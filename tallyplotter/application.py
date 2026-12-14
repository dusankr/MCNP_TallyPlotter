"""Own loaded tallies and resolve selections by their reader IDs."""

from collections.abc import Iterable
from pathlib import Path

from modules.tally_data import Tally
from tallyplotter.io.mcnp_output import ReadResult


class TallyCollection:
    """The currently loaded directory and its tally datasets."""

    def __init__(self) -> None:
        self.directory: Path | None = None
        self._tallies: dict[str, Tally] = {}

    @property
    def ids(self) -> tuple[str, ...]:
        """Return the tally IDs in load order."""
        return tuple(self._tallies)

    def replace(self, directory: Path, result: ReadResult) -> None:
        """Replace the collection after a directory read completes."""
        self.directory = directory
        self._tallies = dict(result.tallies)
        for tally_id, tally in self._tallies.items():
            tally.legend_name = tally_id

    def tally(self, tally_id: str) -> Tally:
        """Return the dataset identified by its full tally ID."""
        return self._tallies[tally_id]

    def select(self, tally_ids: Iterable[str]) -> tuple[Tally, ...]:
        """Resolve selected IDs in the caller's requested order."""
        return tuple(self.tally(tally_id) for tally_id in tally_ids)
