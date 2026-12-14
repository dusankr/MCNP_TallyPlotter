"""Calculate source sums and NPS-normalized merges without file or GUI state."""

from collections import defaultdict
from collections.abc import Mapping
import math
import re
from typing import TypedDict

from modules.tally_data import Tally
from tallyplotter.core.spectrum import flux_norm


class BatchEntry(TypedDict):
    """One merged tally and the source tallies it represents."""

    named_tallies: list[tuple[str, Tally]]
    merged: Tally
    item: str


def split_tally_key(key: str, tally: Tally) -> tuple[str, str]:
    """Return the source-file stem and an optional cell/surface item suffix."""
    match = re.match(
        rf'^(?P<source>.+)_{re.escape(str(tally.tally_num))}'
        r'(?P<item>_[^_]+_\d+)?$', key,
    )
    if match is None:
        return key, ''
    return match.group('source'), (match.group('item') or '').lstrip('_')


def _is_previously_merged(tally):
    """Do not include prior generated results in a new batch and double-count them."""
    return tally.comment.startswith(('Merged source sum:', 'Merged NPS-normalized:'))


def _combine_with_error(values, errors, histories=None):
    """Add independent means, or reconstruct pooled MCNP history statistics."""
    if histories is None:
        total = math.fsum(values)
        sigma = math.hypot(*(value * error for value, error in zip(values, errors)))
    else:
        nps = sum(histories)
        weights = [count / nps for count in histories]
        total = math.fsum(weight * value for weight, value in zip(weights, values))
        # Equivalent to pooling first/second history moments (MCNP eq. 2.226b).
        # The centered form avoids subtracting nearly equal second moments.
        within = [weight * value * error
                  for weight, value, error in zip(weights, values, errors)]
        between = [math.sqrt(weight / nps) * (value - total)
                   for weight, value in zip(weights, values)]
        sigma = math.hypot(*within, *between)
    if total == 0 and sigma != 0:
        raise ValueError('A merged bin or total is zero but has nonzero uncertainty. '
                         'Its relative error cannot be represented in the output file.')
    return total, sigma / abs(total) if total else 0.0


def merge_tallies(named_tallies: list[tuple[str, Tally]],
                  normalize_by_nps: bool = False) -> Tally:
    """Validate all inputs before summing; leave the source tallies untouched."""
    if len(named_tallies) < 2:
        raise ValueError('Check at least two tallies to merge.')
    if len({name for name, _ in named_tallies}) != len(named_tallies):
        raise ValueError('The same tally cannot be selected more than once.')

    reference_name, reference = named_tallies[0]
    for name, tally in named_tallies:
        if not isinstance(tally.nps, int) or isinstance(tally.nps, bool) or tally.nps <= 0:
            raise ValueError(f'{name}: NPS is missing or invalid; merge statistics cannot be verified.')
        if not normalize_by_nps and tally.nps != reference.nps:
            raise ValueError(f'NPS differs: {reference_name} has {reference.nps}, {name} has {tally.nps}.')
        if tally.tally_type != reference.tally_type:
            raise ValueError(f'Tally types differ: {reference_name} and {name}.')
        if tally.particle.lower().removesuffix('s') != reference.particle.lower().removesuffix('s'):
            raise ValueError(f'Particles differ: {reference_name} and {name}.')
        if not (len(tally.energy) == len(tally.flux) == len(tally.error) == len(reference.flux)):
            raise ValueError(f'{name}: number of values or energy bins differs.')
        if tally.energy != reference.energy:
            raise ValueError(f'Energy bin boundaries differ: {reference_name} and {name}.')
        if len(tally.energy) < 2 or tally.flux[0] != 0 or tally.error[0] != 0:
            raise ValueError(f'{name}: missing energy-bin data or invalid leading placeholder.')
        if any(not math.isfinite(value) for value in tally.energy + tally.flux + tally.error):
            raise ValueError(f'{name}: data contains non-finite values.')
        if any(error < 0 for error in tally.error):
            raise ValueError(f'{name}: relative errors must be nonnegative.')
        if any(right < left for left, right in zip(tally.energy, tally.energy[1:])):
            raise ValueError(f'{name}: energy boundaries are not ordered.')
        if (tally.total is None or tally.total_error is None
                or not math.isfinite(tally.total) or not math.isfinite(tally.total_error)
                or tally.total_error < 0 or not math.isfinite(tally.cutoff_energy)):
            raise ValueError(f'{name}: missing or invalid total/error or cutoff data.')

    tallies = [tally for _, tally in named_tallies]
    histories = [t.nps for t in tallies] if normalize_by_nps else None
    flux, errors = [], []
    for index in range(len(reference.flux)):
        value, error = _combine_with_error([t.flux[index] for t in tallies],
                                           [t.error[index] for t in tallies], histories)
        flux.append(value)
        errors.append(error)
    total, total_error = _combine_with_error([t.total for t in tallies],
                                            [t.total_error for t in tallies], histories)
    normalized = flux_norm(reference.energy, flux)
    if any(not math.isfinite(value) for value in flux + errors + normalized + [total, total_error]):
        raise ValueError('The merged values or uncertainties exceed the supported numeric range.')

    return Tally(
        tally_num=reference.tally_num, tally_type=reference.tally_type,
        particle=reference.particle, energy=list(reference.energy), flux=flux,
        error=errors, cutoff_energy=reference.cutoff_energy, flux_normalized=normalized,
        comment=('Merged NPS-normalized: ' if normalize_by_nps else 'Merged source sum: ')
                + ', '.join(f'{name} (NPS={t.nps})' for name, t in named_tallies),
        nps=sum(histories) if normalize_by_nps else reference.nps,
        total=total, total_error=total_error,
    )


def _batch_group_key(key, tally):
    """Fields that must match before source-sum tally values can be combined."""
    _, item = split_tally_key(key, tally)
    return (
        tally.tally_num,
        item,
        tally.tally_type,
        tally.particle.lower().removesuffix('s'),
        tally.nps,
        tuple(tally.energy),
        tally.cutoff_energy,
    )


def _validate_batch_output_entries(entries):
    """Reject ambiguous repeated tally numbers that cannot reload from one file."""
    by_number = defaultdict(list)
    for entry in entries:
        by_number[entry['merged'].tally_num].append(entry)

    usable = []
    failures = []
    for tally_number, members in by_number.items():
        metadata = {
            (member['merged'].tally_type, member['merged'].particle, member['merged'].nps)
            for member in members
        }
        items = [member['item'] for member in members]
        if len(metadata) > 1:
            failures.append(
                f'Tally {tally_number}: incompatible type, particle, or NPS prevents one-file output.'
            )
        elif len(members) > 1 and (not all(items) or len(set(items)) != len(items)):
            failures.append(
                f'Tally {tally_number}: repeated tally items cannot be uniquely represented in one file.'
            )
        else:
            usable.extend(members)
    return usable, failures


def prepare_batch_merge(tallies: Mapping[str, Tally]) -> tuple[
    list[BatchEntry], int, int, list[str]
]:
    """Merge every compatible default-mode group from the currently loaded tallies.

    A group needs at least two original tallies. Existing generated merge files are
    deliberately omitted so rerunning batch merge cannot include prior sums.
    """
    groups = defaultdict(list)
    skipped_merged = 0
    for key, tally in tallies.items():
        if _is_previously_merged(tally):
            skipped_merged += 1
            continue
        groups[_batch_group_key(key, tally)].append((key, tally))

    completed = []
    failures = []
    unmatched = 0
    for named_tallies in groups.values():
        if len(named_tallies) < 2:
            unmatched += len(named_tallies)
            continue
        try:
            _, item = split_tally_key(*named_tallies[0])
            completed.append({'named_tallies': named_tallies,
                              'merged': merge_tallies(named_tallies), 'item': item})
        except (ValueError, OverflowError) as exc:
            failures.append(f'{", ".join(key for key, _ in named_tallies)}: {exc}')

    completed, representation_failures = _validate_batch_output_entries(completed)
    failures.extend(representation_failures)

    return completed, unmatched, skipped_merged, failures
