"""Read the existing energy-binned MCNP output format without a GUI."""

import codecs
import logging
import re
import stat
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from modules.tally_data import Tally
from tallyplotter.core.spectrum import flux_norm

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Diagnostic:
    """An input path and the reason it was skipped or could not be read."""

    path: Path
    message: str
    is_error: bool = False


@dataclass
class ReadResult:
    """Tallies and diagnostics collected while reading one or more files."""

    tallies: dict[str, Tally] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)


def file_is_hidden(path: Path) -> bool:
    """Skip dot files and files with the Windows hidden attribute."""
    attributes = getattr(path.stat(), "st_file_attributes", 0)
    return path.name.startswith(".") or bool(attributes & stat.FILE_ATTRIBUTE_HIDDEN)


def read_directory(path: Path) -> ReadResult:
    """Read regular, visible files and collect results even if one fails."""
    result = ReadResult()
    for file in path.iterdir():
        try:
            if not file.is_file() or file_is_hidden(file):
                continue
        except OSError as exc:
            result.diagnostics.append(Diagnostic(file, str(exc), is_error=True))
            continue
        source = read_output(file)
        result.tallies.update(source.tallies)
        result.diagnostics.extend(source.diagnostics)
    return result


def parse_tally_nps(header):
    """Read actual histories from a tally header, never from the input NPS card."""
    match = re.search(r"\bnps\s*=\s*(\S+)", header, re.IGNORECASE)
    if match is None:
        return None
    try:
        value = Decimal(match[1].replace("D", "E").replace("d", "e"))
        if value.is_finite() and value > 0 and value == value.to_integral_value():
            return int(value)
    except InvalidOperation:
        pass
    return None


def parse_tally_total(line):
    """Keep a tally plottable even when its printed total is unavailable."""
    parts = line.split()
    try:
        return float(parts[1]), float(parts[2])
    except (ValueError, IndexError):
        return None, None


DEFAULT_CUTOFFS = {
    "neutron": 0.0000e00,
    "photon": 1.0000e-03,
    "electron": 1.0000e-03,
    "mu_minus": 1.1261e-01,
    "Aneutron": 0.0000e00,
    "nu_e": 0.0000e00,
    "nu_m": 0.0000e00,
    "proton": 1.0000e00,
    "lambda0": 1.0000e00,
    "sigma+": 1.2676e00,
    "sigma-": 1.2762e00,
    "xi0": 1.0000e00,
    "xi_minus": 1.4082e00,
    "omega-": 1.7825e00,
    "mu_plus": 1.1261e-01,
    "Anu_e": 0.0000e00,
    "Anu_m": 0.0000e00,
    "Aproton": 1.0000e00,
    "pi_plus": 1.4875e-01,
    "pi_zero": 0.0000e00,
    "k_plus": 5.2614e-01,
    "k0_short": 0.0000e00,
    "k0_long": 0.0000e00,
    "Alambda0": 1.0000e00,
    "Asigma+": 1.2676e00,
    "Asigma-": 1.2762e00,
    "Axi0": 1.0000e00,
    "xi_plus": 1.4082e00,
    "Aomega-": 1.7825e00,
    "deuteron": 2.0000e00,
    "triton": 3.0000e00,
    "helion": 3.0000e00,
    "alpha": 4.0000e00,
    "pi_minus": 1.4875e-01,
    "k_minus": 5.2614e-01,
    "heavyion": 5.0000e00,
}


def cutoff_func(content):
    """Overlay printed table 101 values on the MCNP transport defaults."""
    cutoffs = DEFAULT_CUTOFFS.copy()
    inside = found = False
    for line in content:
        if "print table 101" in line:
            inside = True
        elif inside:
            words = line.split()
            if len(words) >= 4 and words[0].isdigit():
                cutoffs[words[2]] = float(words[3])
                found = True
            elif found:
                break
    return cutoffs


def parse_statistical_checks(content, start_index, tally_num):
    """Read the reported TFC diagnostics in the existing post-table search window."""
    checks = relative_error = variance = fom = slope = "N/A"
    heading = "results of 10 statistical checks for the estimated answer for the tally fluctuation chart (tfc) bin of tally"
    section = content[start_index : start_index + 200]
    for index, line in enumerate(section):
        text = line.strip().lower()
        if text.startswith("fom =") and "(histories/minute)" in text:
            fom = line.rsplit("=", 1)[-1].strip()
        if heading not in text or not re.search(rf"\btally\s+{re.escape(str(tally_num))}\b", text):
            continue
        for row in range(index + 1, min(index + 50, len(section))):
            fields = section[row].split()
            if fields[:1] != ["observed"]:
                continue
            if len(fields) >= 11:
                relative_error, variance, slope = fields[2], fields[5], fields[10]
            for verdict in section[row + 1 : row + 5]:
                if verdict.lstrip().startswith("passed?"):
                    checks = f"{verdict.split().count('yes')}/10"
                    break
            break
    return checks, relative_error, variance, fom, slope


def _read_block(path, lines, cutoffs, batch, result):
    """Collect complete energy tables inside one numbered tally record."""
    number = lines[0].split()[1]
    nps = parse_tally_nps(lines[0])
    tables = []
    item = None
    comment = "---"
    particle = ""
    kind = None
    rows = None
    try:
        for index, line in enumerate(lines[1:], 1):
            words = line.split()
            if not words:
                continue
            first = words[0]
            if rows is not None:
                if first == "total":
                    if not rows:
                        raise ValueError("empty energy table")
                    tables.append((item, rows, parse_tally_total(line), index))
                    rows = None
                    item = None
                else:
                    if len(words) != 3:
                        raise ValueError("expected energy, value and relative error")
                    rows.append(tuple(map(float, words)))
            elif words[:2] == ["tally", "type"]:
                kind = int(words[2])
                if kind == 6:
                    result.diagnostics.append(Diagnostic(path, f"Skipped tally {number} (type 6)"))
                    return
            elif first == "particle(s):":
                particle = words[1]
            elif first == "+" and not tables:
                comment = " ".join(words[1:])
            elif first in ("cell", "surface") and len(words) >= 2 and words[1].isdigit():
                item = (first, words[1])
            elif (
                first == "energy"
                and (len(words) == 1 or words[1] == "tally")
                and (item is not None or not tables)
            ):
                rows = []
        if rows is not None:
            raise ValueError("energy table ended before total")
        if not tables:
            result.diagnostics.append(
                Diagnostic(path, f"Tally {number}: no supported energy table")
            )
    except (ValueError, IndexError) as exc:
        result.diagnostics.append(Diagnostic(path, f"Tally {number}: {exc}", True))
    if not tables:
        return
    cutoff = cutoffs.get(particle, cutoffs.get(particle.removesuffix("s")))
    if kind is None or cutoff is None:
        result.diagnostics.append(
            Diagnostic(path, f"Tally {number}: missing type or unknown particle {particle!r}", True)
        )
        return
    multiple = len(tables) > 1 or (rows is not None and item is not None)
    checks, rel, vov, fom, slope = parse_statistical_checks(lines, tables[0][3], number)
    for item, data, (total, total_error), end in tables:
        edges, values, errors = map(list, zip(*data))
        edges.insert(0, cutoff if edges[0] > cutoff else 0)
        values.insert(0, 0)
        errors.insert(0, 0)
        key = f"{path.stem}_{number}"
        if item and (batch or multiple):
            key += "_" + "_".join(item)
        result.tallies[key] = Tally(
            number,
            kind,
            particle,
            edges,
            values,
            errors,
            cutoff,
            flux_norm(edges, values),
            comment=comment,
            checks_passed=checks,
            relative_error=rel,
            variance_of_variance=vov,
            figure_of_merit=fom,
            slope=slope,
            nps=nps,
            total=total,
            total_error=total_error,
        )


def read_output(path: Path) -> ReadResult:
    """Scan incrementally, keeping at most one tally record in memory."""
    result = ReadResult()
    block = []
    recognized = batch = in_cutoffs = found_cutoff = False
    cutoffs = DEFAULT_CUTOFFS.copy()
    try:
        with path.open("rb") as stream:
            prefix = stream.peek(4096)[:4096]
            if (
                b"\x00" in prefix
                or prefix.startswith((b"PK\x03\x04", b"\x89HDF", b"%PDF-"))
                or b"<xdmf" in prefix.lower()
            ):
                return ReadResult(diagnostics=[Diagnostic(path, "Skipped unrelated file")])
            recognized = b"mcnp" in prefix.lower()
            for raw in stream:
                if raw.lstrip().startswith(b"1tally"):
                    if block:
                        _read_block(path, block, cutoffs, batch, result)
                    fields = raw.split(None, 2)
                    block = []
                    if len(fields) >= 2 and fields[0] == b"1tally" and fields[1].isdigit():
                        recognized = True
                        block.append(raw.decode())
                elif block:
                    block.append(raw.decode())
                elif b"print table 101" in raw:
                    in_cutoffs, found_cutoff = True, False
                elif in_cutoffs:
                    fields = raw.split()
                    if len(fields) >= 4 and fields[0].isdigit():
                        cutoffs[fields[2].decode()] = float(fields[3])
                        found_cutoff = True
                    elif found_cutoff:
                        in_cutoffs = False
                elif b"Batch source-sum tally merge;" in raw:
                    batch = True
            if block:
                _read_block(path, block, cutoffs, batch, result)
            if not recognized:
                # An undecodable putative output is actionable even without a tally.
                codecs.getincrementaldecoder("utf-8-sig")().decode(prefix, final=len(prefix) < 4096)
    except (OSError, ValueError) as exc:
        result.diagnostics.append(Diagnostic(path, str(exc), is_error=True))
    if not result.tallies and not result.diagnostics:
        message = (
            "No supported energy-binned tallies found" if recognized else "Skipped unrelated file"
        )
        result.diagnostics.append(Diagnostic(path, message))
    return result
