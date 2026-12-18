"""Read IAEA plot exports, ENDF-6 evaluations, and ACE neutron tables."""

import math
import pathlib
import re


_CURVE_HEADER = re.compile(r"^\s*#?\s*name:\s*(.*?)\s*$", re.IGNORECASE)
_EXPORT_METADATA = re.compile(r"^(?:[xy]\.axis:|[lw]data:|data\.\.\.)", re.IGNORECASE)


def load_xs_file(path: pathlib.Path) -> dict[str, list[list[float]]]:
    """Read every named dataset in an IAEA Plotter/ZVView text export."""
    curves = {}
    name = None
    with path.open(encoding="utf-8-sig") as source:
        for number, line in enumerate(source, 1):
            if header := _CURVE_HEADER.match(line):
                if name is not None:
                    raise ValueError(f"Missing end marker for {name} before line {number}.")
                name = header[1]
                if not name:
                    raise ValueError(f"Missing cross-section name at line {number}.")
                energy, values = [], []
                continue
            if name is None:
                continue
            text = line.strip()
            commented = text.startswith("#")
            fields = text.removeprefix("#").split()
            if fields == ["//"]:
                if not energy:
                    raise ValueError(f"Missing data for {name} at line {number}.")
                label, occurrence = name, 2
                while label in curves:
                    label = f"{name} ({occurrence})"
                    occurrence += 1
                curves[label] = [energy, values]
                name = None
                continue
            if (not fields or _EXPORT_METADATA.match(text)
                    or fields in (["X", "Y"], ["MeV", "barns"])):
                continue
            try:
                x, y = map(float, fields[:2])
            except ValueError as exc:
                if commented:
                    continue
                raise ValueError(f"Invalid data row for {name} at line {number}.") from exc
            if not math.isfinite(x) or not math.isfinite(y):
                raise ValueError(f"Nonfinite data for {name} at line {number}.")
            energy.append(x)
            values.append(y)
    if name is not None:
        raise ValueError(f"Missing end marker for {name}.")
    if not curves:
        raise ValueError("No named cross-section datasets were found in the file.")
    return curves


def identify_library(path: pathlib.Path) -> str:
    """Recognize common headers while allowing an explicit format in the picker."""
    with path.open("rb") as stream:
        prefix = stream.read(8192)
    lines = prefix.splitlines()
    if any(_CURVE_HEADER.match(line.decode("utf-8-sig", errors="replace")) for line in lines):
        return "IAEA"
    if any(line[70:75] == b" 1451" for line in lines):
        return "ENDF-6"
    if re.search(rb"\b\d+\.\d+c\b", prefix[:128]):
        return "ACE"
    return "IAEA"


def _barn_reaction(mt: int) -> bool:
    # ENDF-102, section 0.4.3: exclude auxiliary scattering parameters,
    # energy production and covariance identifiers from the cross-section axis.
    return 1 <= mt < 250 or 600 <= mt <= 849 or 875 <= mt <= 891


def read_library(path: pathlib.Path, kind: str) -> dict:
    """Return selectable neutron reaction tables on the plot's MeV/barn axes."""
    if kind == "IAEA":
        return load_xs_file(path)
    import endf
    from endf.data import gnds_name

    curves = {}
    if kind == "ENDF-6":
        # The library expects complete ENDF records and a TEND record.
        with path.open("rb") as source:
            source.seek(max(0, path.stat().st_size - 4096))
            if not any(line[66:70].strip() == b"-1" for line in source):
                raise ValueError("Missing ENDF tape end record")
        for material in endf.get_materials(path):
            info = material[1, 451]
            if info["NSUB"] != 10:
                continue
            z, a = divmod(info["ZA"], 1000)
            name = gnds_name(z, a, info["LISO"])
            for mf, mt in material.sections:
                if mf == 3 and _barn_reaction(mt):
                    table = material[mf, mt]["sigma"]
                    label = (
                        f"{name} MAT {material.MAT}, MT {mt} (MF=3 tabulation, {info['TEMP']:g} K)"
                    )
                    curves[label] = (table.x / 1e6, table.y)
    elif kind == "ACE":
        for source in endf.ace.get_tables(path):
            if not source.name.endswith("c"):
                continue
            material = endf.IncidentNeutron.from_ace(source)
            for rx in material:
                # Heating and damage-energy production have different dimensions.
                if not _barn_reaction(rx.MT):
                    continue
                for temp, table in rx.xs.items():
                    label = f"{material.name} {source.name}, MT {rx.MT} ({temp})"
                    curves[label] = (table.x / 1e6, table.y)
    else:
        raise ValueError(f"Unknown XS format {kind}")
    if not curves:
        raise ValueError("No supported neutron reaction tables found")
    return curves


def selected_curves(curves: dict, labels: list[str]) -> dict:
    if missing := set(labels).difference(curves):
        raise ValueError("Unavailable cross sections: " + ", ".join(sorted(missing)))
    return {name: curves[name] for name in labels} if labels else curves
