"""Write merge results in the existing reloadable MCNP output format."""

from collections.abc import Mapping
from pathlib import Path

from modules.tally_data import Tally
from tallyplotter.core.merge import BatchEntry, merge_tallies, prepare_batch_merge, split_tally_key


def _file_preamble(description, error_description):
    return [
        'MCNP TallyPlotter merged tally output (postprocessed)\n',
        description,
        error_description,
        'Original MCNP statistical checks are not applicable to this merged tally.\n',
        'particle energy cutoffs                                     print table 101\n',
        '\n', '\n', '\n', '\n', '\n',
    ]


def _tally_data_lines(merged, item=''):
    """Serialize one tally's data table, optionally retaining a cell/surface item."""
    if item:
        item_name, item_number = item.rsplit('_', 1)
        item_line = f' {item_name} {item_number}\n'
    else:
        item_line = ' cell 1\n'
    lines = [
        item_line,
        ' energy         tally         relative error\n',
    ]
    for energy, value, error in zip(merged.energy[1:], merged.flux[1:], merged.error[1:]):
        lines.append(f' {energy:.17e} {value:.17e} {error:.17e}\n')
    lines.extend([f' total {merged.total:.17e} {merged.total_error:.17e}\n', '\n'])
    return lines


def _tally_header_lines(merged, comment=None):
    return [
        f'1tally {merged.tally_num}       nps = {merged.nps}\n',
        '+ ' + (comment or merged.comment).replace('\n', ' ').replace('\r', ' ') + '\n',
        f' tally type {merged.tally_type}\n',
        f' particle(s): {merged.particle}\n',
    ]


def save_merged_tally(named_tallies: list[tuple[str, Tally]], directory: Path,
                      normalize_by_nps: bool = False) -> tuple[Path, Tally]:
    """Write a new output exclusively, after validating the selected merge mode."""
    merged = merge_tallies(named_tallies, normalize_by_nps=normalize_by_nps)
    if normalize_by_nps:
        description = 'NPS-normalized mean = sum(NPS_i * value_i) / sum(NPS_i); NPS summed.\n'
        error_description = 'MCNP pooled-history errors; assumes independent, non-overlapping histories.\n'
    else:
        description = 'Per-history source contributions summed; common NPS retained, no averaging.\n'
        error_description = 'Independent-source uncertainty propagation; common NPS is not pooled histories.\n'
    # 17 significant digits preserve float values and exact bin boundaries on reload.
    lines = _file_preamble(description, error_description)
    lines.extend([
        f' 1 0 {merged.particle.removesuffix("s")} {merged.cutoff_energy:.17e}\n',
        '\n',
    ])
    lines.extend(_tally_header_lines(merged))
    lines.extend(_tally_data_lines(merged))
    lines.append(' end of merged tally\n')
    suffix = '_NPSnorm' if normalize_by_nps else ''
    source_items = [split_tally_key(key, tally) for key, tally in named_tallies]
    source_names = [source for source, _ in source_items]
    item_suffix = f'_{source_items[0][1]}' if source_items and all(
        item == source_items[0][1] for _, item in source_items
    ) and source_items[0][1] else ''
    output = Path(directory) / f'{"+".join(source_names)}_{merged.tally_num}{item_suffix}{suffix}.o'
    # Keep existing files intact when the same sources are merged again.
    with output.open('x', encoding='utf-8') as stream:
        try:
            stream.writelines(lines)
            stream.flush()
        except OSError:
            stream.close()
            output.unlink()
            raise
    return output, merged


def save_batch_merged_tallies(entries: list[BatchEntry], directory: Path) -> Path:
    """Save multiple compatible merged tally blocks in one reloadable output file."""
    if not entries:
        raise ValueError('No merged tally groups are available for batch output.')

    source_names = []
    for entry in entries:
        for key, tally in entry['named_tallies']:
            source_name, _ = split_tally_key(key, tally)
            if source_name not in source_names:
                source_names.append(source_name)
    output = Path(directory) / f'{"+".join(source_names)}_batch_merged.o'

    first = entries[0]['merged']
    lines = _file_preamble(
        'Batch source-sum tally merge; each tally keeps its common NPS.\n',
        'Independent-source uncertainty propagation; no averaging or multiplier applied.\n',
    )
    lines.extend([f' 1 0 {first.particle.removesuffix("s")} {first.cutoff_energy:.17e}\n', '\n'])

    for index, entry in enumerate(entries):
        merged = entry['merged']
        if index:
            lines.append('\n')
        lines.extend(_tally_header_lines(merged))
        lines.extend(_tally_data_lines(merged, entry['item']))
    lines.append(' end of merged tally batch\n')

    with output.open('x', encoding='utf-8') as stream:
        try:
            stream.writelines(lines)
            stream.flush()
        except OSError:
            stream.close()
            output.unlink()
            raise
    return output


def save_batch_merge(tallies: Mapping[str, Tally], directory: Path) -> tuple[
    Path | None, list[BatchEntry], int, int, list[str]
]:
    """Calculate compatible batch groups and write them together if possible."""
    completed, unmatched, skipped_merged, failures = prepare_batch_merge(tallies)
    if not completed:
        return None, [], unmatched, skipped_merged, failures
    try:
        output = save_batch_merged_tallies(completed, directory)
    except OSError as exc:
        failures.append(str(exc))
        return None, [], unmatched, skipped_merged, failures
    return output, completed, unmatched, skipped_merged, failures
