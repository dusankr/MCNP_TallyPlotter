"""Read and update the legend labels shared by Tkinter and Qt."""

from pathlib import Path
import tempfile
import tomllib

import tomli_w


LEGEND_FILENAME = 'legend.toml'


def _read_document(path: Path) -> dict:
    legacy = path.with_name('config_legend')
    if not path.exists() and path.name == LEGEND_FILENAME and legacy.is_file():
        path = legacy
    try:
        with path.open('rb') as source:
            return tomllib.load(source)
    except FileNotFoundError:
        return {}


def _labels(document: dict) -> dict[str, str]:
    labels = document.get('legend', {})
    if not isinstance(labels, dict):
        raise ValueError('The [legend] section must be a TOML table.')
    return labels


def read_labels(path: Path) -> dict[str, str]:
    """Read saved labels, falling back to the old config filename if needed."""
    return {key: name for key, name in _labels(_read_document(path)).items()
            if isinstance(name, str) and name.strip()}


def write_label(path: Path, tally_id: str, name: str) -> str:
    """Update one label atomically, preserving other entries and TOML sections."""
    label = name.strip()
    if not label:
        raise ValueError('Legend description cannot be empty.')
    document = _read_document(path)
    labels = _labels(document)
    labels[tally_id] = label
    document['legend'] = labels

    temporary = None
    try:
        with tempfile.NamedTemporaryFile('wb', dir=path.parent, prefix=f'.{path.name}.',
                                         suffix='.tmp', delete=False) as destination:
            temporary = Path(destination.name)
            tomli_w.dump(document, destination)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return label
