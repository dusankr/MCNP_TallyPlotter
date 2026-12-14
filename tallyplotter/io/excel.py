"""Export selected tally values to the existing single-sheet workbook format."""

from pathlib import Path
import tempfile

from modules.tally_data import Tally
from tallyplotter.core.merge import split_tally_key


def export_tallies(path: Path, named_tallies: list[tuple[str, Tally]]) -> None:
    """Write the legacy side-by-side columns and replace the workbook on success."""
    if not named_tallies:
        raise ValueError('Check at least one tally to export.')

    import pandas as pd

    columns = []
    for tally_id, tally in named_tallies:
        source, _ = split_tally_key(tally_id, tally)
        columns.append(pd.DataFrame({
            'information': pd.Series(['Filename', source, 'Tally number', tally.tally_num,
                            'Tally type', tally.tally_type, 'Tally particle',
                            tally.particle, 'Comment', tally.comment]),
            'energy (MeV)': pd.Series(tally.energy),
            'flux': pd.Series(tally.flux),
            'flux norm. per MeV': pd.Series(tally.flux_normalized),
            'error': pd.Series(tally.error),
            ' ': '',
        }))

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.stem}.',
                                         suffix='.xlsx', delete=False) as stream:
            temporary = Path(stream.name)
        pd.concat(columns, axis=1).to_excel(temporary, index=False)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
