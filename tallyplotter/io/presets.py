"""Defaults and validation for the shared TOML preset files."""

import math
import tomllib
from pathlib import Path


def default_axis_title_presets() -> dict:
    """Return example presets without coupling labels to data transformations."""
    return {
        'x': {'energy': {'value': 'energy (MeV)', 'description': 'Energy (MeV)'}},
        'y': {
            'per_mev': {'value': 'Tally / MeV / particle', 'description': 'Tally per MeV per particle'},
            'per_particle': {'value': 'Tally / particle', 'description': 'Tally per particle'},
            'ratio': {'value': 'Ratio (-)', 'description': 'Ratio'},
        },
        'y2': {'cross_section': {'value': 'Cross Section (barns)', 'description': 'Cross section (barns)'}},
    }



def axis_title_presets(data: dict) -> dict:
    """Validate the axis tables and return their named title entries."""
    presets = {}
    for axis in ('x', 'y', 'y2'):
        entries = data.get(axis, {})
        if not isinstance(entries, dict):
            raise ValueError(f'{axis} must be a table of presets')
        presets[axis] = {}
        for name, entry in entries.items():
            if not isinstance(entry, dict) or any(
                not isinstance(entry.get(field), str) or not entry[field].strip()
                for field in ('value', 'description')
            ):
                raise ValueError(f'{axis}.{name} needs nonempty value and description strings')
            presets[axis][name] = {field: entry[field] for field in ('value', 'description')}
    return presets


def default_multiplier_document() -> dict:
    """Return the initial multiplier TOML document."""
    return {
        "multipliers": {
            "Lujan-100uA": {"value": 6.2415091E14, "description": "Lujan Center 100 uA"},
            "Lujan-80uA": {"value": 4.9932073E14, "description": "Lujan Center 80 uA"},
        }
    }


def multiplier_presets(toml_data: dict) -> dict:
    """Validate multiplier descriptions and finite numerical values."""
    multipliers = toml_data.get("multipliers", {})
    if not isinstance(multipliers, dict):
        raise ValueError('multipliers must be a table of presets')
    validated = {}
    for name, entry in multipliers.items():
        if (not isinstance(entry, dict) or isinstance(entry.get('value'), bool)
                or not isinstance(entry.get('description'), str) or not entry['description'].strip()):
            raise ValueError(f'{name} needs a numeric value and a nonempty description')
        value = float(entry.get('value'))
        if not math.isfinite(value):
            raise ValueError(f'{name} must have a finite multiplier value')
        validated[name] = dict(value=value, description=entry['description'])
    return validated


def load_multiplier_presets(path: Path) -> dict:
    """Load the multiplier file shared by the spectrum and mesh viewers."""
    try:
        with path.open("rb") as source:
            document = tomllib.load(source)
    except FileNotFoundError:
        document = default_multiplier_document()
    return multiplier_presets(document)
