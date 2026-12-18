"""Read rectilinear MCNP XDMF/HDF5 meshes and export selected slices."""

import csv
import json
import math
import re
import xml.etree.ElementTree as ET
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import NamedTuple

import numpy as np

# MCNP 6.3.1 Theory & User Manual, table 4.3. Keys are MCNP particle IDs (ipt).
_PARTICLES = {
    1: ("neutron", "N"),
    2: ("photon", "P"),
    3: ("electron", "E"),
    4: ("negative muon", "|"),
    5: ("antineutron", "Q"),
    6: ("electron neutrino", "U"),
    7: ("muon neutrino", "V"),
    8: ("positron", "F"),
    9: ("proton", "H"),
    10: ("lambda baryon", "L"),
    11: ("positive sigma baryon", "+"),
    12: ("negative sigma baryon", "-"),
    13: ("neutral xi baryon", "X"),
    14: ("negative xi baryon", "Y"),
    15: ("omega baryon", "O"),
    16: ("positive muon", "!"),
    17: ("electron antineutrino", "<"),
    18: ("muon antineutrino", ">"),
    19: ("antiproton", "G"),
    20: ("positive pion", "/"),
    21: ("neutral pion", "Z"),
    22: ("positive kaon", "K"),
    23: ("short kaon", "%"),
    24: ("long kaon", "^"),
    25: ("lambda antibaryon", "B"),
    26: ("negative sigma antibaryon", "_"),
    27: ("positive sigma antibaryon", "~"),
    28: ("neutral xi antibaryon", "C"),
    29: ("positive xi antibaryon", "W"),
    30: ("omega antibaryon", "@"),
    31: ("deuteron", "D"),
    32: ("triton", "T"),
    33: ("helion", "S"),
    34: ("alpha particle", "A"),
    35: ("negative pion", "*"),
    36: ("negative kaon", "?"),
    37: ("heavy ion", "#"),
}


class MeshDescription(NamedTuple):
    """Optional catalog metadata with a tally-wide error when supplied."""

    particle: str = ""
    tally_type: str = ""
    total_error: float | None = None
    comment: str = ""
    particle_number: int | None = None
    particle_symbol: str = ""
    tally_quantity: str = ""
    comment_line_count: int | None = None
    coordinate_system: str = ""
    has_collision_binning: bool | None = None
    has_comment_lines: bool | None = None
    has_dose_response_function: bool | None = None
    has_flagged_cells: bool | None = None
    has_flagged_surfaces: bool | None = None
    has_score_multiplier: bool | None = None
    has_transformation: bool | None = None
    is_isotopic_reaction_rate_tally: bool | None = None
    multiplicative_factor: float | None = None


@dataclass
class Mesh:
    """One FMESH tally and its metadata, with scores read on demand."""

    sidecar: Path
    source: Path
    group: str
    tally: str
    energies: dict[str, int]
    meta: dict
    description: MeshDescription = field(default_factory=MeshDescription)
    transformation_matrix: np.ndarray | None = None
    time_total_index: int | None = None

    @property
    def histories(self) -> int | None:
        """Reported number of starting histories, when present."""
        return self.meta.get("histories")

    def energy_title(self, label: str) -> str:
        if label == "total":
            return "Total"
        try:
            ranges = export_energy_ranges(self.energies, self.meta["grid_energy"])
        except ValueError:
            return f"Bin {label}"
        low, high = next((low, high) for key, low, high in ranges if key == label)
        return f"Bin {label}: {low:g}–{high:g} MeV" if high != "" else f"Bin {label}"

    @property
    def label(self):
        return f"{self.sidecar.name} / tally {self.tally}"


def _describe(group, information: dict) -> MeshDescription:
    """Read explicit metadata and MCNP's numbered comment datasets."""

    def values(name):
        if name in group.attrs:
            return np.asarray(group.attrs[name]).reshape(-1)
        dataset = group.get(name)
        if getattr(dataset, "size", None) is not None and dataset.size <= 1000:
            return np.asarray(dataset[()]).reshape(-1)
        return (information[name],) if name in information else ()

    def text(name):
        parts = []
        for value in values(name):
            if isinstance(value, bytes):
                value = value.decode("utf-8", errors="replace")
            if isinstance(value, (str, int, float, np.number, np.bool_)):
                parts.extend(
                    line.strip()
                    for line in str(value).replace(chr(0), "").splitlines()
                    if line.strip()
                )
        return "\n".join(parts)

    def number(name, convert):
        try:
            result = convert(text(name))
        except ValueError:
            return None
        return result if math.isfinite(result) else None

    def flag(name):
        return {"0": False, "false": False, "1": True, "true": True}.get(text(name).lower())

    comment_keys = sorted(
        (key for key in group if re.fullmatch(r"comment_lines_\d+", key)),
        key=lambda key: int(key.rsplit("_", 1)[1]),
    )
    comment = "\n".join(filter(None, (text(key) for key in comment_keys)))
    total = None
    for name in ("total_relative_standard_error", "total_relative_error", "total_error"):
        reported = number(name, float)
        if reported is not None and reported >= 0:
            total = reported
            break
    particle_number = number("particle_number", int)
    if particle_number in _PARTICLES:
        particle, symbol = _PARTICLES[particle_number]
    else:
        particle, symbol = text("particle") or text("particle_type"), ""
    return MeshDescription(
        particle=particle,
        particle_number=particle_number,
        particle_symbol=symbol,
        tally_type=text("tally_type"),
        tally_quantity=text("tally_quantity"),
        total_error=total,
        comment=comment or text("description") or text("comment"),
        comment_line_count=number("comment_line_count", int),
        coordinate_system=text("coordinate_system"),
        has_collision_binning=flag("has_collision_binning"),
        has_comment_lines=flag("has_comment_lines"),
        has_dose_response_function=flag("has_dose_response_function"),
        has_flagged_cells=flag("has_flagged_cells"),
        has_flagged_surfaces=flag("has_flagged_surfaces"),
        has_score_multiplier=flag("has_score_multiplier"),
        has_transformation=flag("has_transformation"),
        is_isotopic_reaction_rate_tally=flag("is_isotopic_reaction_rate_tally"),
        multiplicative_factor=number("multiplicative_factor", float),
    )


def parse_history_count(value: object) -> int:
    """Convert an exact, positive history count without rounding it."""
    if isinstance(value, bytes):
        value = value.decode("ascii")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError("Enter a positive whole number of completed histories.") from exc
    if not number.is_finite() or number <= 0 or number != number.to_integral_value():
        raise ValueError("Enter a positive whole number of completed histories.")
    if number > np.iinfo(np.uint64).max:
        raise ValueError("History count exceeds the supported 64-bit range.")
    return int(number)


def _reported_histories(group, information: dict) -> int | None:
    keys = ("histories_completed", "number_of_histories", "histories", "nps")
    current = group
    while True:
        for key in keys:
            value = current.attrs.get(key)
            if value is None and getattr(current.get(key), "size", None) == 1:
                value = current[key][()]
            if value is not None:
                try:
                    return parse_history_count(np.asarray(value).item())
                except ValueError:
                    continue
        if current.name == "/":
            break
        current = current.parent
    for key in keys:
        if key in information:
            try:
                return parse_history_count(information[key])
            except ValueError:
                continue
    return None


def _read_mesh_meta(
    hdf5_file: Path, group_path: str, information: dict
) -> tuple[dict, MeshDescription, np.ndarray | None]:
    """Read grid arrays and validate dataset shapes without loading mesh values."""
    import h5py

    with h5py.File(hdf5_file, "r") as f:
        group = f[group_path]
        meta = {
            key: group[key][:] for key in ("grid_x", "grid_y", "grid_z", "grid_energy", "grid_time")
        }
        mean = group["mean"]
        error = group["relative_standard_error"]
        if mean.dtype.kind not in "fiu" or error.dtype.kind not in "fiu":
            raise ValueError("Mean and relative-error datasets must be numeric")
        shape = tuple(mean.shape)
        if len(shape) != 5 or not all(shape):
            raise ValueError(f"Expected nonempty 5-D mean data, got shape {shape}")
        if error.shape != shape:
            raise ValueError("Mean and relative-error dataset shapes differ")
        for key, grid in meta.items():
            if grid.ndim != 1 or grid.dtype.kind not in "fiu" or not np.all(np.isfinite(grid)):
                raise ValueError(f"Expected finite numeric boundaries in {key}")
        for axis, length in zip("zyx", shape[2:]):
            grid = meta[f"grid_{axis}"]
            if grid.size != length + 1 or not np.all(grid[1:] > grid[:-1]):
                raise ValueError(f"Invalid grid_{axis} boundaries for {length} bins")
        meta["mean_shape"] = shape
        meta["histories"] = _reported_histories(group, information)
        meta["merge_mode"] = group.attrs.get("tallyplotter_merge_mode", "")
        if "tallyplotter_inputs" in group.attrs:
            meta["inputs"] = tuple(map(tuple, json.loads(group.attrs["tallyplotter_inputs"])))
        transform = group["transformation_matrix"][()] if "transformation_matrix" in group else None
        if transform is not None and (
            transform.dtype.kind not in "fiu" or not np.all(np.isfinite(transform))
        ):
            raise ValueError("Expected a finite numeric transformation matrix")
        return meta, _describe(group, information), transform


def _mesh_mismatch(first: Mesh, other: Mesh) -> str | None:
    ref, meta = first.meta, other.meta
    """Return the first difference that prevents sharing a bin selection."""
    for key in ("grid_x", "grid_y", "grid_z", "grid_energy", "grid_time"):
        if ref[key].shape != meta[key].shape or not np.allclose(
            ref[key], meta[key], rtol=1e-6, atol=1e-15
        ):
            return f"Grid mismatch ({key})"
    if ref["mean_shape"] != meta["mean_shape"]:
        return f"Data shape mismatch ({ref['mean_shape']} vs {meta['mean_shape']})"
    if first.time_total_index != other.time_total_index:
        return "Time-total bin mismatch"
    ref_transform, transform = first.transformation_matrix, other.transformation_matrix
    if ref_transform is None and transform is None:
        return None
    if (
        ref_transform is None
        or transform is None
        or ref_transform.shape != transform.shape
        or not np.allclose(ref_transform, transform, rtol=1e-6, atol=1e-15)
    ):
        return "Transformation mismatch"
    return None


def export_energy_ranges(energy_bins, boundaries):
    """Map numeric bins to MeV intervals, accepting edges or upper limits."""
    numeric_bins = sorted((b for b in energy_bins if b != "total"), key=int)
    count = len(numeric_bins)
    edges = np.asarray([] if boundaries is None else boundaries, dtype=float)
    if edges.ndim != 1 or not np.all(np.isfinite(edges)):
        raise ValueError("Invalid energy boundaries for CSV export")
    if count == 0:
        return [("total", 0.0, float(edges[-1]) if edges.size else "")]
    if edges.size == count + 1:
        upper_limits = edges[1:]
    elif edges.size == count:
        upper_limits = edges
    elif count == 1 and edges.size == 0:
        return [(numeric_bins[0], 0.0, "")]
    else:
        raise ValueError("Energy boundaries do not match the CSV energy bins")
    if np.any(upper_limits < 0) or np.any(np.diff(upper_limits) <= 0):
        raise ValueError("CSV energy upper boundaries must increase")
    lower_limits = np.concatenate(([0.0], upper_limits[:-1]))
    ranges = list(zip(numeric_bins, lower_limits, upper_limits))
    if count > 1 or "total" in energy_bins:
        ranges.append(("total", 0.0, upper_limits[-1]))
    return ranges


def _xdmf_energy_grid_block(
    tname: str,
    bin_label: str,
    tally_num: str,
    eidx: int,
    h5_name: str,
    topo_dims: str,
    gx: int,
    gy: int,
    gz: int,
    data_dims: str,
    full_dims: str,
    *,
    time_label: str = "0",
    time_index: int = 0,
) -> str:
    """Return the XDMF XML fragment for one energy-bin sub-grid."""
    grid_name = f"{tname}_time_{time_label}_energy_{bin_label}"
    tpath = f"/results/mesh_tally/mesh_tally_{tally_num}"
    a_mean = (
        f"{tally_num}_tally_energy_bin_{bin_label}"
        if bin_label != "total"
        else f"{tally_num}_tally_energy_total"
    )
    a_err = (
        f"{tally_num}_relative_standard_deviation_energy_bin_{bin_label}"
        if bin_label != "total"
        else f"{tally_num}_relative_standard_deviation_energy_total"
    )
    start = f"{eidx} {time_index} 0 0 0"
    count = f"1 1 {data_dims}"

    def attr_block(attr_name: str, dataset: str) -> str:
        return (
            f'          <Attribute Name="{attr_name}" Center="Cell" Type="Scalar">\n'
            f'            <DataItem ItemType="HyperSlab" Dimensions="{data_dims}" Type="HyperSlab">\n'
            f'              <DataItem Dimensions="5 3" Format="XML">\n'
            f"                {start}\n"
            f"                1 1 1 1 1\n"
            f"                {count}\n"
            f"              </DataItem>\n"
            f'              <DataItem ItemType="Uniform" Format="HDF" NumberType="Float"'
            f' Precision="8" Dimensions="{full_dims}">\n'
            f"                {h5_name}:{tpath}/{dataset}\n"
            f"              </DataItem>\n"
            f"            </DataItem>\n"
            f"          </Attribute>\n"
        )

    return (
        f'        <Grid Name="{grid_name}" GridType="Uniform">\n'
        f'          <Topology TopologyType="3DRectMesh" NumberOfElements="{topo_dims}"/>\n'
        f'          <Geometry GeometryType="VXVYVZ">\n'
        f'            <DataItem Dimensions="{gx}" NumberType="Float" Precision="8" Format="HDF">\n'
        f"              {h5_name}:{tpath}/grid_x\n"
        f"            </DataItem>\n"
        f'            <DataItem Dimensions="{gy}" NumberType="Float" Precision="8" Format="HDF">\n'
        f"              {h5_name}:{tpath}/grid_y\n"
        f"            </DataItem>\n"
        f'            <DataItem Dimensions="{gz}" NumberType="Float" Precision="8" Format="HDF">\n'
        f"              {h5_name}:{tpath}/grid_z\n"
        f"            </DataItem>\n"
        f"          </Geometry>\n"
        + attr_block(a_mean, "mean")
        + attr_block(a_err, "relative_standard_error")
        + "        </Grid>\n\n"
    )


def read_meshes(sidecar: Path) -> list[Mesh]:
    """Read XDMF catalogs or standalone HDF5 files produced by history pooling."""
    if sidecar.suffix.lower() in (".h5", ".hdf5"):
        return [_read_pooled_mesh(sidecar)]
    try:
        root = ET.parse(sidecar)
    except ET.ParseError as exc:
        raise ValueError(f"{sidecar.name}: invalid XDMF: {exc}") from exc
    catalog = {}
    grids = list(root.iter("Grid"))
    tally_information = {
        match[1]: {
            item.get("Name", "").lower().replace(" ", "_"): item.get("Value", item.text or "")
            for item in grid.findall("Information")
        }
        for grid in grids
        if (match := re.fullmatch(r"mesh_tally_(\d+)", grid.get("Name", "")))
    }
    for grid in grids:
        match = re.fullmatch(
            r"mesh_tally_(\d+)_time_(0|total)_energy_(\d+|total)", grid.get("Name", "")
        )
        if not match:
            continue
        tally, time_label, label = match.groups()
        refs = {}
        for attr in grid.findall("Attribute"):
            for ref in attr.iter("DataItem"):
                if ref.get("Format", "").upper() != "HDF":
                    continue
                filename, sep, dataset = (ref.text or "").strip().rpartition(":/")
                if not sep:
                    raise ValueError(f"Invalid HDF reference in {grid.get('Name')}")
                key = PurePosixPath(dataset).name
                if key in ("mean", "relative_standard_error"):
                    slab = attr.find(".//DataItem[@Format='XML']")
                    if slab is None:
                        raise ValueError(f"Missing hyperslab in {grid.get('Name')}")
                    numbers = list(map(int, (slab.text or "").split()))
                    if (
                        len(numbers) != 15
                        or numbers[2:5] != [0] * 3
                        or numbers[5:10] != [1] * 5
                        or numbers[10:12] != [1, 1]
                    ):
                        raise ValueError(f"Unsupported hyperslab in {grid.get('Name')}")
                    refs[key] = (
                        (sidecar.parent / filename).resolve(),
                        "/" + str(PurePosixPath(dataset).parent),
                        numbers[0],
                        numbers[1],
                        numbers[12:],
                    )
        if "mean" not in refs or refs.get("relative_standard_error") != refs["mean"]:
            raise ValueError(f"Missing or inconsistent mean/error references in {grid.get('Name')}")
        source, group, index, time_index, shape = refs["mean"]
        geometry = grid.find("Geometry")
        topology = grid.find("Topology")
        if (
            geometry is None
            or geometry.get("GeometryType", geometry.get("Type", "")).upper() != "VXVYVZ"
            or topology is None
            or topology.get("TopologyType", topology.get("Type", "")).lower() != "3drectmesh"
        ):
            raise ValueError(f"Unsupported mesh geometry in {grid.get('Name')}")
        coordinates = []
        for ref in geometry.findall("DataItem"):
            filename, sep, dataset = (ref.text or "").strip().rpartition(":/")
            if not sep or ref.get("Format", "").upper() != "HDF":
                raise ValueError(f"Expected HDF coordinate reference in {grid.get('Name')}")
            coordinates.append(((sidecar.parent / filename).resolve(), "/" + dataset))
        if coordinates != [(source, group + "/grid_" + axis) for axis in "xyz"]:
            raise ValueError(
                f"Coordinate references disagree with tally grid in {grid.get('Name')}"
            )
        if tally not in catalog:
            try:
                information = {
                    item.get("Name", "").lower().replace(" ", "_"): item.get(
                        "Value", item.text or ""
                    )
                    for item in grid.findall("Information")
                }
                information.update(tally_information.get(tally, {}))
                meta, description, transform = _read_mesh_meta(source, group, information)
            except (KeyError, OSError) as exc:
                raise ValueError(f"{source}: {group}: {exc}") from exc
            catalog[tally] = Mesh(sidecar, source, group, tally, {}, meta, description, transform)
        mesh = catalog[tally]
        if (
            (source, group) != (mesh.source, mesh.group)
            or index not in range(mesh.meta["mean_shape"][0])
            or time_index not in range(mesh.meta["mean_shape"][1])
            or tuple(shape) != mesh.meta["mean_shape"][2:]
        ):
            raise ValueError(f"Inconsistent hyperslab in {grid.get('Name')}")
        if time_label == "total":
            if time_index == 0 or mesh.time_total_index not in (None, time_index):
                raise ValueError(f"Inconsistent time-total index in {grid.get('Name')}")
            mesh.time_total_index = time_index
        else:
            if time_index != 0 or label in mesh.energies or index in mesh.energies.values():
                raise ValueError(f"Inconsistent energy selection in {grid.get('Name')}")
            mesh.energies[label] = index
    meshes = [mesh for mesh in catalog.values() if mesh.energies]
    if not meshes:
        raise ValueError(f"{sidecar.name}: no supported time-zero energy grids")
    return meshes


def mismatch(first: Mesh, other: Mesh) -> str | None:
    return _mesh_mismatch(first, other) or (
        "Energy label mismatch" if first.energies != other.energies else None
    )


@dataclass(frozen=True)
class MeshSummary:
    """Unweighted bin statistics with uncertainty estimated as if bins were independent."""

    bin_count: int
    summed_value: float
    mean_value: float
    sum_standard_error: float | None
    mean_standard_error: float | None
    relative_error: float | None


def calculate_mesh_summary(mesh: Mesh) -> MeshSummary:
    """Summarize all individual bins without counting redundant XDMF total bins."""
    import h5py

    energy_count, time_count, z_count, ny, nx = mesh.meta["mean_shape"]
    energy_total = mesh.energies.get("total") if energy_count > 1 else None
    summed = sigma = 0.0
    count = 0
    uncertainty_available = True
    with h5py.File(mesh.source, "r") as source:
        group = source[mesh.group]
        means, errors = group["mean"], group["relative_standard_error"]
        for energy in range(energy_count):
            if energy == energy_total:
                continue
            for time in range(time_count):
                if time == mesh.time_total_index:
                    continue
                for z in range(z_count):
                    values = means[energy, time, z].astype(float)
                    if not np.isfinite(values).all():
                        raise ValueError("Mesh summary requires finite tally values")
                    summed += float(values.sum())
                    count += ny * nx
                    relative = errors[energy, time, z].astype(float)
                    if not np.isfinite(relative).all() or (relative < 0).any():
                        uncertainty_available = False
                    else:
                        sigma = math.hypot(
                            sigma, float(np.hypot.reduce(values * relative, axis=None))
                        )

    if count == 0 or not math.isfinite(summed):
        raise ValueError("Could not calculate a finite mesh summary")
    uncertainty_available = uncertainty_available and math.isfinite(sigma)
    return MeshSummary(
        count,
        summed,
        summed / count,
        sigma if uncertainty_available else None,
        sigma / count if uncertainty_available else None,
        sigma / abs(summed) if uncertainty_available and summed != 0 else None,
    )


@dataclass
class Slice:
    plane: str
    horizontal: np.ndarray
    vertical: np.ndarray
    distance: float
    mean: np.ndarray
    error: np.ndarray


def read_slice(
    mesh: Mesh, plane: str, index: int | None, energy: str, factor: float = 1.0
) -> Slice:
    """Read only the selected cells. None selects the perpendicular zero plane."""
    import h5py

    if plane not in ("XY", "XZ", "YZ") or energy not in mesh.energies:
        raise ValueError("Unknown mesh plane or energy")
    if not np.isfinite(factor):
        raise ValueError("Multiplier must be finite")
    axis = next(axis for axis in "XYZ" if axis not in plane)
    grid = mesh.meta["grid_" + axis.lower()]
    if index is None:
        indices = np.flatnonzero((grid[:-1] <= 0) & (0 <= grid[1:]))
        if len(grid) == 2:
            indices = [0]
        if not len(indices):
            raise ValueError(f"Zero lies outside the {axis} grid. Select a cell.")
    elif 0 <= index < len(grid) - 1:
        indices = [index]
    else:
        raise ValueError(f"Invalid {axis} cell index {index}")
    means, errors = [], []
    with h5py.File(mesh.source, "r") as f:
        group = f[mesh.group]
        for cell in indices:
            slab = [mesh.energies[energy], 0, slice(None), slice(None), slice(None)]
            slab[2 + "ZYX".index(axis)] = cell
            means.append(group["mean"][tuple(slab)].astype(float))
            errors.append(group["relative_standard_error"][tuple(slab)].astype(float))
    if len(indices) == 1:
        mean, error = means[0], errors[0]
        distance = (
            0.0
            if index is None and len(grid) > 2
            else (grid[indices[0]] + grid[indices[0] + 1]) / 2
        )
    else:
        total = means[0] + means[1]
        sigma = np.hypot(means[0] * errors[0], means[1] * errors[1])
        error = np.divide(sigma, abs(total), out=np.zeros_like(total), where=total != 0)
        mean, distance = total / 2, 0.0
    return Slice(
        plane,
        mesh.meta["grid_" + plane[0].lower()],
        mesh.meta["grid_" + plane[1].lower()],
        distance,
        mean * factor,
        error,
    )


def export_csv(path: Path, mesh: Mesh, plane: str, index: int | None, factor: float) -> None:
    """Write one energy at a time and publish the complete CSV on success."""
    ranges = export_energy_ranges(mesh.energies, mesh.meta["grid_energy"])
    with TemporaryDirectory(dir=path.parent) as directory:
        pending = Path(directory) / path.name
        with pending.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                ["X", "Y", "Z", "lower_energy_bin", "upper_energy_bin", "flux", "flux_unc"]
            )
            total = None
            for label, low, high in ranges:
                if label in mesh.energies:
                    view = read_slice(mesh, plane, index, label, factor)
                    mean, error = view.mean, view.error
                    if "total" not in mesh.energies:
                        total = mean.copy() if total is None else total + mean
                else:
                    mean, error = total, None
                hx = (view.horizontal[:-1] + view.horizontal[1:]) / 2
                vy = (view.vertical[:-1] + view.vertical[1:]) / 2
                for row, y in enumerate(vy):
                    for col, x in enumerate(hx):
                        xyz = dict.fromkeys("XYZ", view.distance)
                        xyz.update(zip(plane, (x, y)))
                        writer.writerow(
                            [
                                *xyz.values(),
                                low,
                                high,
                                mean[row, col],
                                "" if error is None else error[row, col],
                            ]
                        )
        pending.replace(path)


@contextmanager
def new_batch_path(folder: Path, stem: str, suffix: str):
    """Reserve a unique output name and remove incomplete files on failure."""
    from itertools import count

    for serial in count():
        ending = f"_{serial}" if serial else ""
        path = folder / f"{stem}{ending}.{suffix}"
        try:
            path.touch(exist_ok=False)
        except FileExistsError:
            continue
        try:
            yield path
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return


def export_csv_batch(
    folder: Path, meshes: list[Mesh], plane: str, index: int | None, factor: float
):
    label = "zero" if index is None else f"cell{index}"
    for mesh in meshes:
        with new_batch_path(
            folder, f"{mesh.sidecar.stem}_{mesh.tally}_{plane}_{label}", "csv"
        ) as path:
            export_csv(path, mesh, plane, index, factor)


def merge_meshes(path: Path, meshes: list[Mesh]) -> Path:
    """Write a new, reloadable source sum. Publish the XDMF only after the HDF5 closes."""
    from xml.sax.saxutils import escape

    import h5py

    if len(meshes) < 2 or len({(m.source, m.group) for m in meshes}) != len(meshes):
        raise ValueError("Select at least two distinct source tallies")
    first = meshes[0]
    for mesh in meshes[1:]:
        reason = mismatch(first, mesh)
        if reason:
            raise ValueError(f"{mesh.label}: {reason}")
    hdf = path.with_suffix(".r.h5")
    if path.exists() or hdf.exists():
        raise FileExistsError(f"Choose a new filename for the HDF5/XDMF pair: {path}")
    meta = first.meta
    shape = meta["mean_shape"]
    created = []
    try:
        with ExitStack() as stack:
            sources = [stack.enter_context(h5py.File(m.source, "r"))[m.group] for m in meshes]
            target = stack.enter_context(h5py.File(hdf, "x"))
            created.append(hdf)
            group = target.create_group(f"/results/mesh_tally/mesh_tally_{first.tally}")
            group.attrs["tallyplotter_merge_mode"] = "additive"
            for key in ("grid_x", "grid_y", "grid_z", "grid_time", "grid_energy"):
                group[key] = meta[key]
            if first.transformation_matrix is not None:
                group["transformation_matrix"] = first.transformation_matrix
            means = group.create_dataset("mean", shape, dtype="f8")
            errors = group.create_dataset("relative_standard_error", shape, dtype="f8")
            for key in np.ndindex(shape[:3]):
                summed = np.zeros(shape[3:])
                sigma = np.zeros_like(summed)
                for source in sources:
                    values = source["mean"][key].astype(float)
                    summed += values
                    sigma = np.hypot(sigma, values * source["relative_standard_error"][key])
                means[key] = summed
                errors[key] = np.divide(
                    sigma, abs(summed), out=np.zeros_like(summed), where=summed != 0
                )
        gx, gy, gz = (len(meta["grid_" + a]) for a in "xyz")
        name = "mesh_tally_" + first.tally
        time_grids = [("0", 0)]
        if first.time_total_index is not None:
            time_grids.append(("total", first.time_total_index))
        blocks = [
            _xdmf_energy_grid_block(
                name,
                label,
                first.tally,
                index,
                escape(hdf.name),
                f"{gz} {gy} {gx}",
                gx,
                gy,
                gz,
                " ".join(map(str, shape[2:])),
                " ".join(map(str, shape)),
                time_label=time_label,
                time_index=time_index,
            )
            for time_label, time_index in time_grids
            for label, index in first.energies.items()
        ]
        with path.open("x", encoding="utf-8") as stream:
            created.append(path)
            stream.write(
                f'<Xdmf Version="2.0"><Domain><Grid Name="{name}" GridType="Collection">'
                + "".join(blocks)
                + "</Grid></Domain></Xdmf>"
            )
    except BaseException:
        for entry in reversed(created):
            entry.unlink(missing_ok=True)
        raise
    return path


def _read_pooled_mesh(path: Path) -> Mesh:
    import h5py

    path = path.resolve()
    try:
        with h5py.File(path, "r") as source:
            if source.attrs.get("tallyplotter_mesh_format") != 1:
                raise ValueError("This HDF5 file needs an XDMF catalog.")
            group = source.attrs["mesh_group"]
            tally = source.attrs["tally"]
            energies = json.loads(source.attrs["energy_bins"])
            total_index = int(source.attrs["time_total_index"])
        meta, description, transform = _read_mesh_meta(path, group, {})
    except (OSError, KeyError, TypeError) as exc:
        raise ValueError(f"{path.name}: invalid pooled mesh: {exc}") from exc
    shape = meta["mean_shape"]
    if (
        not isinstance(energies, dict) or not energies
        or any(not re.fullmatch(r"\d+|total", label) or type(index) is not int
               or index not in range(shape[0]) for label, index in energies.items())
        or len(set(energies.values())) != len(energies)
        or total_index not in {-1, *range(1, shape[1])}
        or meta["histories"] is None
    ):
        raise ValueError(f"{path.name}: invalid bin or history metadata")
    return Mesh(path, path, group, tally, energies, meta, description, transform,
                None if total_index == -1 else total_index)


def merge_mesh_histories(
    path: Path, meshes: list[Mesh], counts: dict[tuple[Path, str], int] | None = None
) -> Mesh:
    """Pool independent histories into one reloadable HDF5 file."""
    import h5py

    if len(meshes) < 2:
        raise ValueError("Select at least two distinct mesh tallies.")
    first = meshes[0]
    seen = set()
    histories = []
    for mesh in meshes:
        reason = mismatch(first, mesh)
        if reason or mesh.tally != first.tally:
            raise ValueError(f"{mesh.label}: {reason or 'Tally number mismatch'}")
        for field_name in (
            "particle", "particle_number", "tally_type", "tally_quantity", "coordinate_system",
            "multiplicative_factor", "has_collision_binning", "has_dose_response_function",
            "has_flagged_cells", "has_flagged_surfaces", "has_score_multiplier",
            "is_isotopic_reaction_rate_tally",
        ):
            left = getattr(first.description, field_name)
            right = getattr(mesh.description, field_name)
            if left not in (None, "") and right not in (None, "") and left != right:
                raise ValueError(f"{mesh.label}: {field_name.replace('_', ' ')} mismatch")
        if mesh.meta.get("merge_mode") == "additive":
            raise ValueError(f"{mesh.label}: an additive merge cannot be pooled by history.")
        key = (mesh.source, mesh.group)
        inputs = set(mesh.meta.get("inputs", ((str(mesh.source.resolve()), mesh.group),)))
        if seen.intersection(inputs):
            raise ValueError(f"{mesh.label}: selected meshes share source tallies.")
        seen.update(inputs)
        count = mesh.histories or (counts or {}).get(key)
        if count is None:
            raise ValueError(f"{mesh.label}: the completed history count is required.")
        histories.append(parse_history_count(count))
    total = parse_history_count(sum(histories))
    weights = [count / total for count in histories]
    shape = first.meta["mean_shape"]
    created = False
    try:
        with ExitStack() as stack:
            sources = [stack.enter_context(h5py.File(m.source, "r"))[m.group] for m in meshes]
            target = stack.enter_context(h5py.File(path, "x"))
            created = True
            target.attrs.update({
                "tallyplotter_mesh_format": 1,
                "mesh_group": first.group,
                "tally": first.tally,
                "energy_bins": json.dumps(first.energies),
                "time_total_index": first.time_total_index if first.time_total_index is not None else -1,
            })
            group = target.create_group(first.group)
            group.attrs["nps"] = np.uint64(total)
            group.attrs["tallyplotter_merge_mode"] = "pooled"
            group.attrs["tallyplotter_inputs"] = json.dumps(sorted(seen))
            group.attrs["comment"] = f"Pooled {total} histories from {len(meshes)} meshes"
            for field_name, value in first.description._asdict().items():
                if field_name not in (
                    "comment", "total_error", "has_comment_lines", "comment_line_count", "particle_symbol"
                ) and value is not None and value != "":
                    group.attrs[field_name] = value
            for axis in ("x", "y", "z", "time", "energy"):
                name = f"grid_{axis}"
                group[name] = first.meta[name]
            if first.transformation_matrix is not None:
                group["transformation_matrix"] = first.transformation_matrix
            means = group.create_dataset("mean", shape, dtype="f8")
            errors = group.create_dataset("relative_standard_error", shape, dtype="f8")
            for key in np.ndindex(shape[:3]):
                # Work on one plane at a time. Use the centered MCNP variance
                # convention also used for pooling the one-dimensional tallies.
                mean = np.zeros(shape[3:])
                for weight, source in zip(weights, sources):
                    mean += weight * source["mean"][key].astype(float)
                sigma = np.zeros_like(mean)
                for weight, source in zip(weights, sources):
                    value = source["mean"][key].astype(float)
                    relative = source["relative_standard_error"][key].astype(float)
                    if not np.all(np.isfinite(value) & np.isfinite(relative) & (relative >= 0)):
                        raise ValueError("The source contains nonfinite values or invalid relative errors.")
                    sigma = np.hypot(sigma, weight * (value * relative))
                    sigma = np.hypot(sigma, math.sqrt(weight / total) * (value - mean))
                if np.any((mean == 0) & (sigma != 0)):
                    raise ValueError("A pooled bin is zero with nonzero uncertainty.")
                relative = np.divide(sigma, abs(mean), out=np.zeros_like(mean), where=mean != 0)
                if not np.all(np.isfinite(mean) & np.isfinite(relative)):
                    raise ValueError("A pooled bin exceeds the supported numerical range.")
                means[key], errors[key] = mean, relative
        return _read_pooled_mesh(path)
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        raise
