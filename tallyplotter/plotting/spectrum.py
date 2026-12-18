"""Prepare tally curves and draw them on caller-owned Matplotlib axes."""

from collections.abc import Mapping
from dataclasses import dataclass
from itertools import cycle
from math import isfinite, nan

from matplotlib import rcParams
from matplotlib.axes import Axes

from modules.curve_scaling_mod import ratio_label, scaled_label
from modules.moving_average_mod import centered_moving_average, validate_window
from modules.tally_data import Tally


@dataclass
class Spectrum:
    """A step curve and its bin-centered errors and optional moving average."""

    label: str
    boundaries: list[float]
    values: list[float]
    centers: list[float]
    absolute_errors: list[float]
    style: str
    average: list[float] | None


def prepare_spectra(tallies: Mapping[str, Tally], settings: dict) -> list[Spectrum]:
    """Prepare spectra by stable tally ID using the existing tally calculations."""
    ratio_id = settings['ratio']
    reference = None
    data_options = settings['data_var'], settings['first_bin']
    factors = settings['curve_multipliers']
    if ratio_id != 'no ratio':
        if ratio_id not in tallies or len(tallies) < 2:
            raise ValueError('Select a ratio reference from at least two tallies.')
        reference = tallies[ratio_id]
        _, denominator, _ = reference.get_data(*data_options)

    files = {key: key.rsplit('_', 1)[0] for key in tallies}
    styles = {}
    unique_files = dict.fromkeys(files.values())
    if reference is None and settings['line_style_by_file'] and len(unique_files) <= 4:
        styles = dict(zip(unique_files, ('-', '--', ':', '-.')))

    spectra = []
    for key, tally in tallies.items():
        if key == ratio_id:
            continue
        factor = factors.get(key, 1.0)
        if reference is None:
            scale = factor * settings['tally_multiplier']
            boundaries, values, relative = tally.apply_multiplier(scale, *data_options)
            label = scaled_label(tally.legend_name, scale)
        else:
            boundaries, values, relative, compatible = tally.calculate_ratio(reference, *data_options)
            if not compatible:
                raise ValueError(
                    f"'{tally.legend_name}' and '{reference.legend_name}' have different energy bins."
                )
            reference_factor = factors.get(ratio_id, 1.0)
            scale = factor / reference_factor
            values = [value * scale for value in values]
            label = ratio_label(tally.legend_name, factor, reference.legend_name, reference_factor)
        if not isfinite(scale):
            raise ValueError(f'The combined scale factor for {tally.legend_name} is too large.')
        centers = tally.calculate_interval_centers(settings['first_bin'])
        errors = [abs(value * error) for value, error in zip(values[1:], relative[1:])]
        average = None
        if settings['moving_average_mode'] != 'original':
            samples = values[1:]
            if reference is not None:
                samples = [value if isfinite(ref) and ref != 0 else nan
                           for value, ref in zip(samples, denominator[1:])]
            average = centered_moving_average(samples, validate_window(settings['moving_average_window']))
        spectra.append(Spectrum(label, boundaries, values, centers, errors,
                                styles.get(files[key], '-'), average))
    return spectra


def render_spectra(
    axes: Axes, spectra: list[Spectrum], settings: dict, cross_sections: Mapping | None = None,
    secondary: Axes | None = None,
) -> Axes | None:
    """Render on supplied axes and return the optional XS axes for the caller."""
    if secondary is not None:
        secondary.remove()
    axes.clear()
    colors = cycle(rcParams['axes.prop_cycle'].by_key().get('color', ['C0']))
    width = settings['line_width']
    mode = settings['moving_average_mode']
    for spectrum in spectra:
        if not spectrum.boundaries:
            continue
        color = next(colors)
        if mode != 'average':
            axes.step(spectrum.boundaries, spectrum.values, label=spectrum.label,
                      color=color, linestyle=spectrum.style, linewidth=width)
            if settings['error_bar']:
                axes.errorbar(spectrum.centers, spectrum.values[1:], yerr=spectrum.absolute_errors,
                              fmt='none', color=color, elinewidth=width * .7,
                              capthick=width * .7, capsize=width * 1.5)
        if spectrum.average is not None:
            bins = settings['moving_average_window']
            axes.plot(spectrum.centers, spectrum.average, color=color, linewidth=width,
                      linestyle=spectrum.style if mode == 'average' else '--',
                      label=f'{spectrum.label} (moving average, {bins} bins)')

    ratio = settings['ratio'] != 'no ratio'
    ylabel = 'Tally / MeV / particle' if settings['data_var'] else 'Tally / particle'
    ylabel = (settings['y_ratio_title'] or 'Ratio (-)') if ratio else (settings['y_title'] or ylabel)
    axes.set_xlabel(settings['x_title'] or 'energy (MeV)', fontsize=settings['ax_label_size'])
    axes.set_ylabel(ylabel, fontsize=settings['ax_label_size'])
    axes.tick_params(labelsize=settings['tics_size'])
    _set_axis(axes, 'x', settings, 'x')
    _set_axis(axes, 'y', settings, 'y')
    if settings['fig_title_switch']:
        axes.set_title(settings['fig_title'] or '', fontsize=settings['fig_title_size'])
    axes.grid(settings['grid_switch'], which=settings['grid_opt'], axis=settings['grid_ax'])
    if ratio and settings['ratio_reference_line']:
        axes.axhline(1.0, color='black', linestyle='--', linewidth=.75, zorder=3,
                    gid='plot-guide')

    handles, labels = axes.get_legend_handles_labels()
    secondary = None
    if cross_sections and settings['xs_switch']:
        secondary = axes.twinx()
        for label, (energy, values) in cross_sections.items():
            secondary.plot(energy, values, '--', color=next(colors), linewidth=width, label=label)
        _set_axis(secondary, 'y', settings, 'y2')
        secondary.set_ylabel(settings['y2_title'] or 'Cross Section (barns)',
                             fontsize=settings['ax_label_size'])
        secondary.tick_params(axis='y', labelsize=settings['tics_size'])
        xs_handles, xs_labels = secondary.get_legend_handles_labels()
        handles += xs_handles
        labels += xs_labels
    if handles:
        (secondary if secondary is not None else axes).legend(
            handles, labels, loc=settings['leg_pos'], fontsize=settings['leg_size']
        )
    return secondary


def _set_axis(axes: Axes, dimension: str, settings: dict, key: str) -> None:
    scale = settings[f'{key}_scale']
    set_scale = axes.set_xscale if dimension == 'x' else axes.set_yscale
    set_scale(scale)
    if scale == 'linear':
        axes.ticklabel_format(axis=dimension, style='sci', scilimits=(0, 0), useMathText=True)
    limits = settings[f'{key}_min'], settings[f'{key}_max']
    if any(limit is not None for limit in limits):
        setter = axes.set_xlim if dimension == 'x' else axes.set_ylim
        setter(*limits)
