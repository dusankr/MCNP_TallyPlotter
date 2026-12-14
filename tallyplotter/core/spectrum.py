"""Shared operations on tally bins and their reported totals."""

from modules.tally_data import Tally


def flux_norm(energy: list[float], flux: list[float]) -> list[float]:
    """Normalize each tally value by its energy-bin width."""
    fl_n = [0]
    for i in range(1, len(flux)):
        if (energy[i] - energy[i - 1]) == 0:
            fl_n.append(0)
        else:
            fl_n.append(flux[i] / (energy[i] - energy[i - 1]))

    return fl_n


def tally_value_rows(tally: Tally) -> list[tuple[float | str, float, float | None, float | None]]:
    """Return the real energy-bin rows, followed by the reported total."""
    rows = list(
        zip(
            tally.energy[1:],
            tally.flux[1:],
            tally.error[1:],
            tally.flux_normalized[1:],
        )
    )

    if tally.total is not None:
        rows.append(("Total", tally.total, tally.total_error, None))

    return rows


def format_number(value: str | float | None) -> str:
    """Format a value or reported total label for display."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return f"{value:.8E}"
