"""Read rectilinear MCNP XDMF/HDF5 meshes and export selected slices."""

import csv
import re
import xml.etree.ElementTree as ET
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

import numpy as np


@dataclass
class Mesh:
    sidecar: Path
    source: Path
    group: str
    tally: str
    energies: dict[str, int]
    meta: dict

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


def _read_mesh_meta(hdf5_file: Path, group_path: str) -> dict:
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
        meta["transform"] = (
            group["transformation_matrix"][:] if "transformation_matrix" in group else None
        )
        transform = meta["transform"]
        if transform is not None and (
            transform.dtype.kind not in "fiu" or not np.all(np.isfinite(transform))
        ):
            raise ValueError("Expected a finite numeric transformation matrix")
        return meta


def _mesh_mismatch(ref: dict, meta: dict) -> str | None:
    """Return the first difference that prevents sharing a bin selection."""
    for key in ("grid_x", "grid_y", "grid_z", "grid_energy", "grid_time"):
        if ref[key].shape != meta[key].shape or not np.allclose(
            ref[key], meta[key], rtol=1e-6, atol=1e-15
        ):
            return f"Grid mismatch ({key})"
    if ref["mean_shape"] != meta["mean_shape"]:
        return f"Data shape mismatch ({ref['mean_shape']} vs {meta['mean_shape']})"
    ref_transform, transform = ref["transform"], meta["transform"]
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
) -> str:
    """Return the XDMF XML fragment for one energy-bin sub-grid."""
    grid_name = f"{tname}_time_0_energy_{bin_label}"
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
    start = f"{eidx} 0 0 0 0"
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
    """Resolve time-zero energy hyperslabs from an MCNP XDMF catalog."""
    try:
        root = ET.parse(sidecar)
    except ET.ParseError as exc:
        raise ValueError(f"{sidecar.name}: invalid XDMF: {exc}") from exc
    catalog = {}
    for grid in root.iter("Grid"):
        match = re.fullmatch(r"mesh_tally_(\d+)_time_0_energy_(\d+|total)", grid.get("Name", ""))
        if not match:
            continue
        tally, label = match.groups()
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
                        or numbers[1:5] != [0] * 4
                        or numbers[5:10] != [1] * 5
                        or numbers[10:12] != [1, 1]
                    ):
                        raise ValueError(f"Unsupported hyperslab in {grid.get('Name')}")
                    refs[key] = (
                        (sidecar.parent / filename).resolve(),
                        "/" + str(PurePosixPath(dataset).parent),
                        numbers[0],
                        numbers[12:],
                    )
        if "mean" not in refs or refs.get("relative_standard_error") != refs["mean"]:
            raise ValueError(f"Missing or inconsistent mean/error references in {grid.get('Name')}")
        source, group, index, shape = refs["mean"]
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
                meta = _read_mesh_meta(source, group)
            except (KeyError, OSError) as exc:
                raise ValueError(f"{source}: {group}: {exc}") from exc
            catalog[tally] = Mesh(sidecar, source, group, tally, {}, meta)
        mesh = catalog[tally]
        if (
            (source, group) != (mesh.source, mesh.group)
            or index not in range(mesh.meta["mean_shape"][0])
            or tuple(shape) != mesh.meta["mean_shape"][2:]
            or label in mesh.energies
            or index in mesh.energies.values()
        ):
            raise ValueError(f"Inconsistent energy selection in {grid.get('Name')}")
        mesh.energies[label] = index
    if not catalog:
        raise ValueError(f"{sidecar.name}: no supported time-zero energy grids")
    return list(catalog.values())


def mismatch(first: Mesh, other: Mesh) -> str | None:
    return _mesh_mismatch(first.meta, other.meta) or (
        "Energy label mismatch" if first.energies != other.energies else None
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
            for key in ("grid_x", "grid_y", "grid_z", "grid_time", "grid_energy"):
                group[key] = meta[key]
            if meta["transform"] is not None:
                group["transformation_matrix"] = meta["transform"]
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
            )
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
