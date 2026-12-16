#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# TOML-based configuration management

# libraries
from modules import config_mod
from tallyplotter.io.legends import write_label
import pathlib
import shutil
import copy
import tomllib
import tomli_w
from tallyplotter.io.presets import (
    axis_title_presets, default_axis_title_presets, default_multiplier_document, multiplier_presets,
)
import logging
import tempfile


LEGEND_CONFIG_FILE = "legend.toml"
CONFIG_FILE = "config.toml"
AXIS_TITLES_FILE = "axis_titles.toml"
MULTIPLIERS_FILE = "multipliers.toml"
last_multiplier_error = None
_multiplier_cache = {}
last_axis_titles_error = None
_axis_title_cache = {}
last_config_error = None


from tallyplotter.io.plot_settings import (
    _settings_to_toml, default_plot_settings, load_settings, save_settings,
)


def create_config(fname=CONFIG_FILE):
    """Create a new TOML config file with default values."""
    default_config = _settings_to_toml(default_plot_settings())
    with open(fname, "wb") as f:
        tomli_w.dump(default_config, f)


def reset_plot_settings_to_defaults():
    """Reset all plot settings to default values (None for limits, defaults for others)."""
    defaults = default_plot_settings()
    preserved = {key: config_mod.plot_settings.get(key) for key in (
        'work_dir_path', 'export_dir_path', 'xs_dir_path', 'fig_x_dimension',
        'fig_y_dimension', 'fig_format', 'fig_dpi',
    )}
    config_mod.plot_settings.update(defaults)
    config_mod.plot_settings.update({key: value for key, value in preserved.items() if value is not None})


def read_config(fname=CONFIG_FILE):
    """Read a complete, typed configuration and commit it only after validation."""
    global last_config_error
    try:
        if not pathlib.Path(fname).is_file():
            print(f"Creating new config file: {fname}")
            create_config(fname)
        loaded = load_settings(pathlib.Path(fname))
    except Exception as exc:
        last_config_error = f"Could not load {fname}: {exc}"
        print(last_config_error)
        if not any(value is not None for value in config_mod.plot_settings.values()):
            config_mod.plot_settings.update(default_plot_settings())
        return False

    config_mod.plot_settings.clear()
    config_mod.plot_settings.update(loaded)
    last_config_error = None
    return True


def save_config(fname=CONFIG_FILE):
    """Save configuration to TOML file."""
    save_settings(pathlib.Path(fname), config_mod.plot_settings)


def get_axis_title_presets(fname=None) -> dict:
    """Load and validate presets, keeping the last valid file on failure."""
    global last_axis_titles_error
    path = pathlib.Path(fname if fname is not None else AXIS_TITLES_FILE)
    cache_key = path.resolve()
    try:
        if not path.exists():
            with path.open('wb') as stream:
                tomli_w.dump(default_axis_title_presets(), stream)
        with path.open('rb') as stream:
            data = tomllib.load(stream)
        presets = axis_title_presets(data)
    except (OSError, ValueError) as exc:
        last_axis_titles_error = f'Could not load {path}: {exc}'
        return copy.deepcopy(_axis_title_cache.get(cache_key, default_axis_title_presets()))
    _axis_title_cache[cache_key] = presets
    last_axis_titles_error = None
    return copy.deepcopy(presets)


def create_multipliers_config(fname="multipliers.toml"):
    """Create a new multipliers config file with preset values."""
    default_multipliers = default_multiplier_document()
    with open(fname, "wb") as f:
        tomli_w.dump(default_multipliers, f)


def get_multiplier_presets(fname=None):
    """Read multiplier presets from multipliers.toml file and return as dictionary.
    Returns dict with format: {key: {'value': float, 'description': str}}
    """
    global last_multiplier_error
    path = pathlib.Path(fname if fname is not None else MULTIPLIERS_FILE)
    cache_key = path.resolve()
    try:
        if not path.is_file():
            create_multipliers_config(path)
        with open(path, "rb") as f:
            toml_data = tomllib.load(f)
        validated = multiplier_presets(toml_data)
    except (OSError, ValueError, TypeError) as exc:
        last_multiplier_error = f'Could not load {path}: {exc}'
        logging.getLogger(__name__).warning(last_multiplier_error)
        return copy.deepcopy(_multiplier_cache.get(cache_key, {}))
    _multiplier_cache[cache_key] = validated
    last_multiplier_error = None
    return copy.deepcopy(validated)


def create_legend_config(fname=LEGEND_CONFIG_FILE):
    """Create a new legend config file."""
    with open(fname, "w", encoding='utf-8') as f:
        f.write("# Legend name mappings for tallies\n")
        f.write("# Format: tally_key = \"Display Name\"\n")
        f.write("#\n")
        f.write("[legend]\n")


def readsave_legend(fname=LEGEND_CONFIG_FILE):
    """Read and save tally names to the legend config file (TOML format)."""
    if not pathlib.Path(fname).is_file():
        legacy_path = pathlib.Path(fname).with_name("config_legend")
        if pathlib.Path(fname).name == LEGEND_CONFIG_FILE and legacy_path.is_file():
            # Preserve existing mappings when upgrading to the TOML filename.
            shutil.copyfile(legacy_path, fname)
        else:
            create_legend_config(fname)
    
    # Read TOML legend file
    try:
        with open(fname, "rb") as f:
            legend_data = tomllib.load(f)
        
        legend_dict = legend_data.get("legend", {})
        
        # Apply existing mappings and track new tallies
        new_tallies = {}
        for key in config_mod.tallies.keys():
            if key in legend_dict:
                config_mod.tallies[key].legend_name = legend_dict[key]
            else:
                # New tally, use key as default
                config_mod.tallies[key].legend_name = key
                new_tallies[key] = key
        
        # If there are new tallies, save them
        if new_tallies:
            legend_dict.update(new_tallies)
            with open(fname, "wb") as f:
                tomli_w.dump({"legend": legend_dict}, f)
    
    except Exception as e:
        print(f"Warning: Could not read legend config: {e}")
        # Fallback: use keys as names
        for key in config_mod.tallies.keys():
            config_mod.tallies[key].legend_name = key


def update_tally_legend(tally_key: str, name: str, fname=LEGEND_CONFIG_FILE) -> str:
    """Persist one legend label and update the loaded tally after a successful write."""
    if tally_key not in config_mod.tallies:
        raise KeyError(f'Unknown tally: {tally_key}')
    label = write_label(pathlib.Path(fname), tally_key, name)
    config_mod.tallies[tally_key].legend_name = label
    return label
