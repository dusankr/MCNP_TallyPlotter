"""Prepare tally spectra and draw them into caller-owned Matplotlib axes."""

from collections.abc import Iterable
from dataclasses import dataclass

from matplotlib.axes import Axes

from modules.tally_data import Tally


@dataclass(frozen=True)
class SpectrumSettings:
    """Settings supported by the initial Qt spectrum view."""

    normalized: bool = True
    include_first_bin: bool = True
    error_bars: bool = True
    x_scale: str = 'log'
    y_scale: str = 'log'


@dataclass
class Spectrum:
    """Step curve and bin-centered absolute errors."""

    label: str
    boundaries: list[float]
    values: list[float]
    centers: list[float]
    absolute_errors: list[float]


def prepare_spectra(
    tallies: Iterable[Tally], settings: SpectrumSettings
) -> list[Spectrum]:
    """Reuse the tally model's bin and normalization conventions."""
    spectra = []
    for tally in tallies:
        boundaries, values, relative_errors = tally.get_data(
            settings.normalized, settings.include_first_bin
        )
        centers = tally.calculate_interval_centers(settings.include_first_bin)
        errors = [abs(value * error)
                  for value, error in zip(values[1:], relative_errors[1:])]
        spectra.append(Spectrum(tally.legend_name, boundaries, values, centers, errors))
    return spectra


def render_spectra(
    axes: Axes, spectra: Iterable[Spectrum], settings: SpectrumSettings
) -> None:
    """Draw spectra with the initial Tkinter view's scales and labels."""
    axes.clear()
    has_curves = False
    for spectrum in spectra:
        if not spectrum.boundaries:
            continue
        line, = axes.step(spectrum.boundaries, spectrum.values, label=spectrum.label)
        has_curves = True
        if settings.error_bars:
            axes.errorbar(
                spectrum.centers, spectrum.values[1:], yerr=spectrum.absolute_errors,
                fmt='none', color=line.get_color(), linewidth=1.05,
                capthick=1.05, capsize=2.25,
            )
    axes.set_xscale(settings.x_scale)
    axes.set_yscale(settings.y_scale)
    axes.set_xlabel('energy (MeV)', fontsize=12)
    axes.set_ylabel('Tally / MeV / particle' if settings.normalized else 'Tally / particle',
                    fontsize=12)
    axes.grid(True)
    if has_curves:
        axes.legend()
