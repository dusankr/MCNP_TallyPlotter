"""Validation and labels for plot-specific tally scale factors."""

import math


def validate_curve_multipliers(values: dict) -> dict[str, float]:
    """Return finite positive factors, rejecting the entire mapping on error."""
    if not isinstance(values, dict):
        raise ValueError('Curve multipliers must be a table keyed by tally ID.')
    result = {}
    for key, value in values.items():
        try:
            factor = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{key}: scale factor must be a positive number.') from exc
        if isinstance(value, bool) or not math.isfinite(factor) or factor <= 0:
            raise ValueError(f'{key}: scale factor must be finite and greater than zero.')
        result[key] = factor
    return result


def scaled_label(label: str, factor: float) -> str:
    """Annotate a display label without changing its persisted legend name."""
    return label if factor == 1 else f'{label} × {factor:g}'


def ratio_label(label: str, factor: float, reference: str, reference_factor: float) -> str:
    """Show numerator and denominator factors unambiguously."""
    numerator = scaled_label(label, factor)
    denominator = scaled_label(reference, reference_factor)
    if factor != 1:
        numerator = f'({numerator})'
    if reference_factor != 1:
        denominator = f'({denominator})'
    return f'{numerator}/{denominator}'
