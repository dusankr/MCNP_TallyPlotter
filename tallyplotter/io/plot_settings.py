"""Read and write plot preferences without application or GUI state."""

import pathlib
import tempfile
import tomllib

import tomli_w

from modules.curve_scaling_mod import validate_curve_multipliers
from modules.moving_average_mod import validate_window


_MISSING = object()

# Mapping between TOML structure and flat plot_settings dictionary
TOML_TO_SETTINGS = {
    # Paths
    ("paths", "work_dir_path"): "work_dir_path",
    ("paths", "export_dir_path"): "export_dir_path",
    ("paths", "xs_dir_path"): "xs_dir_path",
    ("xs", "format"): "xs_format",
    ("xs", "reactions"): "xs_reactions",
    # Figure
    ("figure", "x_dimension"): "fig_x_dimension",
    ("figure", "y_dimension"): "fig_y_dimension",
    ("figure", "format"): "fig_format",
    ("figure", "dpi"): "fig_dpi",
    # Plot
    ("plot", "data_var"): "data_var",
    ("plot", "ratio"): "ratio",
    ("plot", "ratio_reference_line"): "ratio_reference_line",
    ("plot", "error_bar"): "error_bar",
    ("plot", "first_bin"): "first_bin",
    ("plot", "latex"): "latex",
    ("plot", "moving_average_mode"): "moving_average_mode",
    ("plot", "moving_average_window"): "moving_average_window",
    ("plot", "curve_multipliers"): "curve_multipliers",
    # Axes
    ("axes", "x_scale"): "x_scale",
    ("axes", "y_scale"): "y_scale",
    ("axes", "y2_scale"): "y2_scale",
    ("axes", "x_title"): "x_title",
    ("axes", "y_title"): "y_title",
    ("axes", "y2_title"): "y2_title",
    ("axes", "y_ratio_title"): "y_ratio_title",
    ("axes", "x_title_preset"): "x_title_preset",
    ("axes", "y_title_preset"): "y_title_preset",
    ("axes", "y2_title_preset"): "y2_title_preset",
    ("axes", "y_ratio_title_preset"): "y_ratio_title_preset",
    # Axes limits
    ("axes", "limits", "x_min"): "x_min",
    ("axes", "limits", "x_max"): "x_max",
    ("axes", "limits", "y_min"): "y_min",
    ("axes", "limits", "y_max"): "y_max",
    ("axes", "limits", "y2_min"): "y2_min",
    ("axes", "limits", "y2_max"): "y2_max",
    # Legend
    ("legend", "position"): "leg_pos",
    ("legend", "size"): "leg_size",
    # Grid
    ("grid", "switch"): "grid_switch",
    ("grid", "option"): "grid_opt",
    ("grid", "axis"): "grid_ax",
    # Fonts
    ("fonts", "ax_label_size"): "ax_label_size",
    ("fonts", "tics_size"): "tics_size",
    # Title
    ("title", "fig_title"): "fig_title",
    ("title", "fig_title_switch"): "fig_title_switch",
    ("title", "fig_title_size"): "fig_title_size",
    # Cross section
    ("cross_section", "xs_switch"): "xs_switch",
    # Line
    ("line", "style_by_file"): "line_style_by_file",
    ("line", "width"): "line_width",
    # Advanced
    ("advanced", "tally_multiplier"): "tally_multiplier",
}


def get_nested_value(data, keys, default=None):
    """Get value from nested dictionary using tuple of keys."""
    value = data
    for key in keys:
        if isinstance(value, dict) and key in value:
            value = value[key]
        else:
            return default
    return value


def set_nested_value(data, keys, value):
    """Set value in nested dictionary using tuple of keys."""
    for key in keys[:-1]:
        if key not in data:
            data[key] = {}
        data = data[key]
    data[keys[-1]] = value


def default_plot_settings():
    """Return a complete, independently mutable set of runtime defaults."""
    current_dir = pathlib.Path.cwd()
    return {
        "work_dir_path": current_dir,
        "export_dir_path": current_dir,
        "xs_dir_path": current_dir,
        "xs_format": "IAEA",
        "xs_reactions": [],
        "fig_x_dimension": 20.0,
        "fig_y_dimension": 15.0,
        "fig_format": "png",
        "fig_dpi": 150.0,
        "x_title": None,
        "y_title": None,
        "ratio": "no ratio",
        "ratio_reference_line": False,
        "data_var": True,
        "leg_pos": "best",
        "leg_size": 10,
        "grid_switch": True,
        "grid_opt": "major",
        "grid_ax": "both",
        "ax_label_size": 12,
        "tics_size": 10,
        "save_fig": False,
        "error_bar": True,
        "latex": False,
        "x_min": None,
        "x_max": None,
        "y_min": None,
        "y_max": None,
        "y2_min": None,
        "y2_max": None,
        "xs_switch": False,
        "y2_title": None,
        "fig_title": None,
        "fig_title_switch": False,
        "fig_title_size": 14,
        "first_bin": True,
        "y2_scale": "log",
        "y_scale": "log",
        "x_scale": "log",
        "tally_multiplier": 1.0,
        "curve_multipliers": {},
        "y_ratio_title": None,
        "line_style_by_file": True,
        "line_width": 1.5,
        "moving_average_mode": "original",
        "moving_average_window": 5,
        "x_title_preset": "auto",
        "y_title_preset": "auto",
        "y2_title_preset": "auto",
        "y_ratio_title_preset": "auto",
    }


PATH_SETTINGS = {"work_dir_path", "export_dir_path", "xs_dir_path"}
BOOLEAN_SETTINGS = {
    "data_var", "ratio_reference_line", "error_bar", "first_bin", "latex", "grid_switch",
    "fig_title_switch", "xs_switch", "line_style_by_file",
}
INTEGER_SETTINGS = {"leg_size", "ax_label_size", "tics_size", "fig_title_size"}
FLOAT_SETTINGS = {
    "fig_x_dimension", "fig_y_dimension", "fig_dpi", "x_min", "x_max",
    "y_min", "y_max", "y2_min", "y2_max", "tally_multiplier", "line_width",
}
OPTIONAL_SETTINGS = {
    "x_title", "y_title", "y2_title", "y_ratio_title", "fig_title",
    "x_min", "x_max", "y_min", "y_max", "y2_min", "y2_max",
}
ENUM_SETTINGS = {
    "xs_format": {"IAEA", "ENDF-6", "ACE"},
    "moving_average_mode": {"original", "both", "average"},
    "x_scale": {"linear", "log"},
    "y_scale": {"linear", "log"},
    "y2_scale": {"linear", "log"},
    "grid_opt": {"major", "minor", "both"},
    "grid_ax": {"x", "y", "both"},
    "leg_pos": {
        "best", "upper right", "upper left", "lower left", "lower right", "right",
        "center left", "center right", "lower center", "upper center", "center",
    },
}


def _coerce_setting(settings_key, value, toml_keys):
    """Convert legacy string values using the expected type for each setting."""
    label = ".".join(toml_keys)
    if settings_key == 'xs_reactions':
        if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
            raise ValueError(f"{label} must be a list of reaction names")
        return list(value)
    if settings_key == 'curve_multipliers':
        return validate_curve_multipliers(value)
    if settings_key == 'moving_average_window':
        return validate_window(value)
    if settings_key in OPTIONAL_SETTINGS and isinstance(value, str) and value.strip().lower() in ('none', ''):
        return None
    if settings_key in PATH_SETTINGS:
        if not isinstance(value, (str, pathlib.Path)):
            raise ValueError(f"{label} must be a path string")
        return pathlib.Path(value)
    if settings_key in BOOLEAN_SETTINGS:
        if not isinstance(value, bool):
            raise ValueError(f"{label} must be true or false")
        return value
    if settings_key in INTEGER_SETTINGS:
        if isinstance(value, bool):
            raise ValueError(f"{label} must be an integer")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be an integer") from exc
        if not number.is_integer():
            raise ValueError(f"{label} must be an integer")
        return int(number)
    if settings_key in FLOAT_SETTINGS:
        if isinstance(value, bool):
            raise ValueError(f"{label} must be a number")
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be a number or 'None'") from exc
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    if settings_key in ENUM_SETTINGS and value not in ENUM_SETTINGS[settings_key]:
        choices = ", ".join(sorted(ENUM_SETTINGS[settings_key]))
        raise ValueError(f"{label} must be one of: {choices}")
    return value


def _settings_to_toml(settings):
    toml_data = {}
    for toml_keys, settings_key in TOML_TO_SETTINGS.items():
        value = settings.get(settings_key)
        if value is None:
            value = "None"
        elif isinstance(value, pathlib.Path):
            value = str(value)
        set_nested_value(toml_data, toml_keys, value)
    return toml_data



def load_settings(path: pathlib.Path) -> dict:
    """Load and validate existing TOML plot preferences."""
    with open(path, "rb") as f:
        toml_data = tomllib.load(f)
    return parse_settings(toml_data)


def parse_settings(toml_data: dict) -> dict:
    """Validate a decoded TOML settings document."""
    loaded = default_plot_settings()
    for toml_keys, settings_key in TOML_TO_SETTINGS.items():
        value = get_nested_value(toml_data, toml_keys, _MISSING)
        if value is not _MISSING:
            # Older generated configs used "None" for a few non-optional
            # fields. Treat those entries as omitted and use the default.
            if (settings_key not in OPTIONAL_SETTINGS
                    and settings_key not in ('moving_average_mode', 'curve_multipliers') and isinstance(value, str)
                    and value.strip().lower() in ('none', '')):
                continue
            loaded[settings_key] = _coerce_setting(settings_key, value, toml_keys)
    if get_nested_value(toml_data, ('plot', 'moving_average_mode'), _MISSING) is _MISSING:
        legacy_average = get_nested_value(toml_data, ('plot', 'moving_average'), False)
        if not isinstance(legacy_average, bool):
            raise ValueError('plot.moving_average must be true or false')
        loaded['moving_average_mode'] = 'both' if legacy_average else 'original'
    # Existing configs store only title strings. Preserve those as custom titles.
    for title in ('x_title', 'y_title', 'y2_title', 'y_ratio_title'):
        mode = title + '_preset'
        if get_nested_value(toml_data, ('axes', mode), _MISSING) is _MISSING:
            loaded[mode] = 'custom' if loaded[title] is not None else 'auto'
        elif loaded[mode] == 'auto' and loaded[title] is not None:
            # Editing an automatic label directly in config.toml must still work.
            loaded[mode] = 'custom'
    return loaded


def load_settings_document(path: pathlib.Path) -> dict:
    """Read a settings document, treating a missing file as empty."""
    try:
        with path.open("rb") as source:
            return tomllib.load(source)
    except FileNotFoundError:
        return {}


def plot_presets(document: dict) -> dict:
    """Return the named configurations stored alongside the legacy settings."""
    presets = document.get("plot_presets", {})
    if not isinstance(presets, dict) or any(
        not name.strip() or not isinstance(settings, dict) for name, settings in presets.items()
    ):
        raise ValueError("plot_presets must contain named configuration tables.")
    return presets


def validate_settings_document(document: dict) -> None:
    """Validate both existing preferences and named configurations."""
    parse_settings(document)
    for settings in plot_presets(document).values():
        parse_settings(settings)


def save_plot_preset(path: pathlib.Path, name: str, settings: dict, *, replace: bool = False) -> None:
    """Store one named configuration without changing other settings."""
    name = name.strip()
    if not name:
        raise ValueError("Enter a configuration name.")
    document = load_settings_document(path)
    presets = plot_presets(document)
    if name in presets and not replace:
        raise FileExistsError(f'A plot configuration named "{name}" already exists.')
    presets[name] = _settings_to_toml(settings)
    document["plot_presets"] = presets
    _write_settings_document(path, document)


def save_settings(path: pathlib.Path, settings: dict) -> None:
    """Update the legacy defaults while preserving named configurations."""
    path = pathlib.Path(path)
    document = load_settings_document(path)
    for section, values in _settings_to_toml(settings).items():
        document[section] = values
    _write_settings_document(path, document)


def _write_settings_document(path: pathlib.Path, document: dict) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as stream:
            temporary = pathlib.Path(stream.name)
            tomli_w.dump(document, stream)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
