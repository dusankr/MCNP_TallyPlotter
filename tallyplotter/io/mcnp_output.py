"""Read the existing energy-binned MCNP output format without a GUI."""

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import logging
from pathlib import Path
import re
import stat

from modules.tally_data import Tally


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
    attributes = getattr(path.stat(), 'st_file_attributes', 0)
    return path.name.startswith('.') or bool(attributes & stat.FILE_ATTRIBUTE_HIDDEN)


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
        value = Decimal(match[1].replace('D', 'E').replace('d', 'e'))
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


# return cutoff value from output or use a default value
def cutoff_func(content):
    # default values table 2-2. in MCNP6.2 manual (MeV):
    cutoff_dict = {
        "neutron": 0.0000E+00,
        "photon": 1.0000E-03,
        "electron": 1.0000E-03,
        "mu_minus": 1.1261E-01,
        "Aneutron": 0.0000E+00,
        "nu_e": 0.0000E+00,
        "nu_m": 0.0000E+00,
        "proton": 1.0000E+00,
        "lambda0": 1.0000E+00,
        "sigma+": 1.2676E+00,
        "sigma-": 1.2762E+00,
        "xi0": 1.0000E+00,
        "xi_minus": 1.4082E+00,
        "omega-": 1.7825E+00,
        "mu_plus": 1.1261E-01,
        "Anu_e": 0.0000E+00,
        "Anu_m": 0.0000E+00,
        "Aproton": 1.0000E+00,
        "pi_plus": 1.4875E-01,
        "pi_zero": 0.0000E+00,
        "k_plus": 5.2614E-01,
        "k0_short": 0.0000E+00,
        "k0_long": 0.0000E+00,
        "Alambda0": 1.0000E+00,
        "Asigma+": 1.2676E+00,
        "Asigma-": 1.2762E+00,
        "Axi0": 1.0000E+00,
        "xi_plus": 1.4082E+00,
        "Aomega-": 1.7825E+00,
        "deuteron": 2.0000E+00,
        "triton": 3.0000E+00,
        "helion": 3.0000E+00,
        "alpha": 4.0000E+00,
        "pi_minus": 1.4875E-01,
        "k_minus": 5.2614E-01,
        "heavyion": 5.0000E+00
    }

    for k in range(0, len(content)):
        if "print table 101" in str(content[k]):
            y = k + 6
            line = content[y].split()
            while len(line) != 0:
                cutoff_dict[line[2]] = float(line[3])
                y += 1
                line = content[y].split()
            return cutoff_dict
        if k == len(content) - 1:
            return cutoff_dict


# calculate flux bin normalization per 1 MeV
def flux_norm(energy, flux):
    fl_n = [0]
    for i in range(1, len(flux)):
        if (energy[i] - energy[i - 1]) == 0:
            fl_n.append(0)
        else:
            fl_n.append(flux[i] / (energy[i] - energy[i - 1]))

    return fl_n


# parse statistical check information from MCNP output
def parse_statistical_checks(content, start_index, tally_num):
    """
    Parse the statistical check table that appears after tally data.

    Args:
        content: List of lines from MCNP output file
        start_index: Index to start searching from (after 'total' line)
        tally_num: Tally number to verify in table title

    Returns:
        Tuple of (checks_passed, relative_error, variance_of_variance, figure_of_merit, slope)
        All as strings, or 'N/A' if parsing fails
    """
    checks_passed = "N/A"
    relative_error = "N/A"
    variance_of_variance = "N/A"
    figure_of_merit = "N/A"
    slope = "N/A"

    try:
        # Search for the statistical check table header
        i = start_index
        max_search_lines = 200  # Extended search range for tables that appear later
        table_found = False

        while i < len(content) and i < start_index + max_search_lines:
            line = content[i].lower()

            # Look for the specific table header string
            if not table_found and "results of 10 statistical checks for the estimated answer for the tally fluctuation chart (tfc) bin of tally" in line:
                # Verify tally number matches in the header
                if str(tally_num) in content[i]:
                    table_found = True
                    # Found the correct table, now look for the "observed" row
                    j = i
                    while j < len(content) and j < i + 50:
                        obs_line = content[j]
                        # Check if line starts with "observed" after optional spaces
                        if obs_line.lstrip().startswith("observed"):
                            # Parse the observed line by splitting on whitespace
                            parts = obs_line.split()
                            # Index 0: "observed"
                            # Index 1: behavior (e.g., "random")
                            # Index 2: relative error value
                            # Index 3-4: yes/no indicators
                            # Index 5: variance of variance value
                            # Index 6-9: more indicators
                            # Index 10: slope value
                            if len(parts) >= 11:
                                relative_error = parts[2]
                                variance_of_variance = parts[5]
                                slope = parts[10]

                            # Now look for "passed?" line to count checks
                            k = j + 1
                            while k < len(content) and k < j + 5:
                                passed_line = content[k]
                                if passed_line.lstrip().startswith("passed?"):
                                    # Count "yes" occurrences
                                    pass_parts = passed_line.split()
                                    yes_count = pass_parts.count("yes")
                                    total_checks = 10  # Standard MCNP statistical checks
                                    checks_passed = f"{yes_count}/{total_checks}"
                                    break
                                k += 1
                            break
                        j += 1
                    # Don't break here - continue searching for FoM

            # Look for FoM line (can appear before or after the table)
            # Line format:   fom = (histories/minute)*(f(x) signal-to-noise ratio)**2 = (1.966E+05)*( 4.088E-03)**2 = (1.966E+05)*(1.671E-05) = 3.284E+00
            line_stripped = content[i].strip()
            if line_stripped.startswith("fom =") and "(histories/minute)" in line_stripped:
                # Extract the final value after the last '='
                parts = line_stripped.split('=')
                if len(parts) >= 4:
                    figure_of_merit = parts[-1].strip()

            i += 1

    except (IndexError, ValueError) as exc:
        # If parsing fails, return N/A values
        logger.warning("Could not parse statistical checks for tally %s: %s", tally_num, exc)

    return checks_passed, relative_error, variance_of_variance, figure_of_merit, slope



def read_output(path: Path) -> ReadResult:
    """Read one output, retaining completed tally blocks on a parse failure."""
    result = ReadResult()
    try:
        with path.open(encoding='utf-8') as source:
            content = source.readlines()
        batch_merged_file = any('Batch source-sum tally merge;' in line for line in content)

        cutoff_dict = cutoff_func(content)      # read cut-off table from output file, if does not exist then use default values

        # local variables for temporary storing of energy, flux and error from one tally
        energy = []
        flux = [0]
        error = [0]
        # josef20220202-1line
        save_talies = None  # new variable for separate more items(cells or surfaces) in one tally


        i = 0
        while i < len(content):
            line = content[i].split()

            if len(line) != 0:  # skip empty lines (try to find a better solution?)
                if '1tally' == line[0] and line[1].isdigit():
                    tally_num = line[1]
                    tally_nps = parse_tally_nps(content[i])
                    line = content[i + 1].split()

                    comment_loading = []
                    if line[0] == "+":
                        comment_loading = [line[1]]
                        for comment in range(2, len(line)):
                            comment_loading.append(line[comment])
                        comment_int = 1
                        com_loaded = " ".join(comment_loading)

                    else:
                        comment_int = 0
                        com_loaded = "---"  # IF TALLY IS COMMENTED IN MCNP, IT WILL BE WRITTEN, OTHER WAY, ONLY "--"
                    line = content[i + 1 + comment_int].split()
                    tally_type = int(line[2])

                    # Skip tally type 6 (heating tally) - it doesn't have energy bins structure
                    if tally_type == 6:
                        result.diagnostics.append(Diagnostic(path, f"Skipped tally {tally_num} (type 6)"))
                        i += 1
                        continue

                    line = content[i + 2 + comment_int].split()
                    tally_ptc = line[1]

                    # different beginning for different tally types
                    walking = 0
                    maxwalking = 50
                    # josef20220202-start
                    while walking < maxwalking:
                        line = content[i + walking].split()
                        if len(line) != 0 and "energy" == line[0]:
                            surface_or_cell = content[
                                i + walking - 1].split()  # new variable which takes first item of found tally
                            data_start = i + walking + 1
                            if len(surface_or_cell) == 0:  # some tallies of mcnp version that there is extra empty line between item description and "energy"
                                surface_or_cell = content[i + walking - 2].split()
                            walking = maxwalking
                        else:
                            walking = walking + 1

                    # find correct cut off for every tally
                    for particle in cutoff_dict:
                        if tally_ptc[-1] == "s":  # some tallies are not in plural, do not know why -> cure this difference with "s"
                            if tally_ptc[:-1] == particle:
                                cutoff_en = cutoff_dict[particle]
                        elif tally_ptc == particle:
                            cutoff_en = cutoff_dict[particle]

                    i = data_start

                    line = content[i].split()
                    while line[0] != 'total':
                        energy.append(float(line[0]))
                        flux.append(float(line[1]))
                        error.append(float(line[2]))
                        i += 1
                        line = content[i].split()
                        last = i

                    # add first energy
                    if energy[0] > cutoff_en:
                        energy = [cutoff_en] + energy
                    else:
                        energy = [0] + energy
                        logger.debug("%s: using a zero cutoff for tally %s", path, tally_num)

                    # create normalized variables for dictionary instead of rewrite original values
                    flux_n = flux_norm(energy, flux)
                    total, total_error = parse_tally_total(content[last])

                    # Parse statistical checks (after 'total' line)
                    stat_checks = parse_statistical_checks(content, last, tally_num)
                    checks_passed, rel_error, vov, fom, slope_val = stat_checks

                    control_next_tally_connection = content[last + 2].split() if last + 2 < len(content) else []
                    if len(control_next_tally_connection) >= 2 and control_next_tally_connection[0] == surface_or_cell[0] and control_next_tally_connection[1].isdigit():  # second word must be digit, for point detector (tally5) there is dvo data file for one tally - collide and uncolide results, first world is the same, but second is not digit!
                        next_tally = last + 4
                        more_items_in_one_tally = True
                    else:
                        more_items_in_one_tally = False

                    while more_items_in_one_tally == True:
                        result.tallies[path.stem + '_' + str(tally_num) + "_" + str(surface_or_cell[0]) + "_" + str(surface_or_cell[1])] = Tally(
                            tally_num=tally_num,
                            tally_type=tally_type,
                            particle=tally_ptc,
                            energy=energy,
                            flux=flux,
                            error=error,
                            cutoff_energy=cutoff_en,
                            flux_normalized=flux_n,
                            comment=com_loaded,
                            legend_name=None,
                            checks_passed=checks_passed,
                            relative_error=rel_error,
                            variance_of_variance=vov,
                            figure_of_merit=fom,
                            slope=slope_val,
                            nps=tally_nps,
                            total=total,
                            total_error=total_error
                        )

                        energy = []
                        flux = [0]
                        error = [0]
                        surface_or_cell = control_next_tally_connection

                        line = content[next_tally].split()
                        while line[0] != 'total':
                            energy.append(float(line[0]))
                            flux.append(float(line[1]))
                            error.append(float(line[2]))
                            next_tally += 1
                            line = content[next_tally].split()
                            last = next_tally

                        if energy[0] > cutoff_en:
                            energy = [cutoff_en] + energy
                        else:
                            energy = [0] + energy
                            logger.debug("%s: using a zero cutoff for tally %s", path, tally_num)

                        flux_n = flux_norm(energy, flux)
                        total, total_error = parse_tally_total(content[last])

                        control_next_tally_connection = content[last + 2].split() if last + 2 < len(content) else []

                        # temporary bug fix, solve an empty list if there is not a next tally
                        if len(control_next_tally_connection) < 2:
                            control_next_tally_connection = ["empty", 0]

                        if control_next_tally_connection[0] == surface_or_cell[0]:
                            next_tally = last + 4
                            save_talies = control_next_tally_connection[1]
                            more_items_in_one_tally = True
                        else:
                            save_talies = control_next_tally_connection[1]
                            more_items_in_one_tally = False

                    else:
                        if len(control_next_tally_connection) > 1 and save_talies == control_next_tally_connection[1]:
                            result.tallies[path.stem + '_' + str(tally_num) + "_" + str(surface_or_cell[0]) + "_" + str(surface_or_cell[1])] = Tally(
                                tally_num=tally_num,
                                tally_type=tally_type,
                                particle=tally_ptc,
                                energy=energy,
                                flux=flux,
                                error=error,
                                cutoff_energy=cutoff_en,
                                flux_normalized=flux_n,
                                comment=com_loaded,
                                legend_name=None,
                                checks_passed=checks_passed,
                                relative_error=rel_error,
                                variance_of_variance=vov,
                                figure_of_merit=fom,
                                slope=slope_val,
                                nps=tally_nps,
                                total=total,
                                total_error=total_error
                            )
                        else:
                            tally_key = path.stem + '_' + str(tally_num)
                            if batch_merged_file and len(surface_or_cell) >= 2:
                                tally_key += '_' + str(surface_or_cell[0]) + '_' + str(surface_or_cell[1])
                            result.tallies[tally_key] = Tally(
                                tally_num=tally_num,
                                tally_type=tally_type,
                                particle=tally_ptc,
                                energy=energy,
                                flux=flux,
                                error=error,
                                cutoff_energy=cutoff_en,
                                flux_normalized=flux_n,
                                comment=com_loaded,
                                legend_name=None,
                                checks_passed=checks_passed,
                                relative_error=rel_error,
                                variance_of_variance=vov,
                                figure_of_merit=fom,
                                slope=slope_val,
                                nps=tally_nps,
                                total=total,
                                total_error=total_error
                            )

                        # josef20220202-end
                        energy = []
                        flux = [0]
                        error = [0]
            i += 1
    except (OSError, ValueError, IndexError, UnboundLocalError) as exc:
        result.diagnostics.append(Diagnostic(path, str(exc), is_error=True))
        logger.debug("Could not finish reading %s", path, exc_info=True)
    if not result.tallies and not result.diagnostics:
        result.diagnostics.append(Diagnostic(path, "No supported energy-binned tallies found"))
    return result
