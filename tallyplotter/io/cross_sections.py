"""Read the IAEA ENDF export format."""

import pathlib
import re


def load_xs_file(path: pathlib.Path) -> dict:
    """Read active curves from the existing IAEA ENDF export format."""
    with open(path, "r", encoding="utf-8") as source:
        content = source.readlines()
    curves = {}
    index = 0
    while index < len(content):
        fields = content[index].split()
        if not fields or fields[0] != "name:":
            index += 1
            continue
        name = " ".join(fields[1:])
        if not name:
            raise ValueError("A cross-section curve has no name.")
        # This export format has seven metadata lines after each active name.
        index += 8
        energy, values = [], []
        while index < len(content) and content[index].strip() != "//":
            fields = content[index].split()
            if len(fields) < 2:
                raise ValueError(f"Invalid data row for {name} at line {index + 1}.")
            energy.append(float(fields[0]))
            values.append(float(fields[1]))
            index += 1
        if index == len(content) or not energy:
            raise ValueError(f"Missing data or end marker for {name}.")
        curves[name] = [energy, values]
        index += 1
    if not curves:
        raise ValueError("No active cross-section curves were found in the file.")
    return curves


def identify_library(path: pathlib.Path) -> str:
    """Recognize common headers while allowing an explicit format in the picker."""
    with path.open("rb") as stream:
        prefix = stream.read(8192)
    lines = prefix.splitlines()
    if any(line.lstrip().startswith(b"name:") for line in lines):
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
