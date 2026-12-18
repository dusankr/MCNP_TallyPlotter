"""Render time-zero FMESH slices on caller-owned Matplotlib figures."""

from dataclasses import dataclass

import numpy as np
from matplotlib import colormaps
from matplotlib.colors import LogNorm, Normalize
from matplotlib.ticker import LogLocator, MaxNLocator


@dataclass(frozen=True)
class MeshStyle:
    label: str = "Mean tally"
    logarithmic: bool = True
    error_logarithmic: bool = False
    cmap: str = "viridis"
    error_cmap: str = "plasma"
    position: str = "right"
    cuts: bool = True
    minimum: float | None = None
    maximum: float | None = None
    error_min: float | None = None
    error_max: float | None = 1.0
    percentile: float | None = None
    hmin: float | None = None
    hmax: float | None = None
    vmin: float | None = None
    vmax: float | None = None
    horizontal_cut: float | None = None
    vertical_cut: float | None = None
    profile_min: float | None = None
    profile_max: float | None = None
    error_profile_min: float | None = None
    error_profile_max: float | None = None
    levels: int | None = None
    error_levels: int | None = None

    color_ticks: int | None = None
    error_ticks: int | None = None
    profile_ticks: int | None = None
    position_ticks: int | None = None
    profile_grid: str = "major"
    profile_grid_axis: str = "both"

    def validate(self):
        for low, high in (
            (self.minimum, self.maximum),
            (self.error_min, self.error_max),
            (self.hmin, self.hmax),
            (self.vmin, self.vmax),
            (self.profile_min, self.profile_max),
            (self.error_profile_min, self.error_profile_max),
        ):
            if low is not None and high is not None and low >= high:
                raise ValueError("Each minimum must be below its maximum")
        for title, enabled, limits in (
            ("Mean", self.logarithmic, (self.minimum, self.maximum)),
            ("Relative error", self.error_logarithmic, (self.error_min, self.error_max)),
        ):
            if enabled and any(value is not None and value <= 0 for value in limits):
                raise ValueError(f"{title} color limits must be positive on a log scale")
        if self.percentile is not None and not 0 < self.percentile <= 100:
            raise ValueError("Maximum percentile must be in (0, 100]")
        if any(
            n is not None and n < 2
            for n in (
                self.levels,
                self.error_levels,
                self.color_ticks,
                self.error_ticks,
                self.profile_ticks,
                self.position_ticks,
            )
        ):
            raise ValueError("Levels and tick counts must be at least two")


def _color_norm(values, low, high, logarithmic, percentile):
    """Choose a nondegenerate color norm, honoring any explicit bound."""
    available = values.compressed()
    if available.size:
        data_min = available.min()
        data_max = (
            np.percentile(available, percentile) if percentile is not None else available.max()
        )
    else:
        data_min, data_max = (1.0, 10.0) if logarithmic else (0.0, 1.0)
    minimum = data_min if low is None else low
    maximum = data_max if high is None else high
    if minimum >= maximum:
        if high is None:
            maximum = minimum * 1.01 if logarithmic else minimum + max(abs(minimum) * 0.01, 1e-12)
        else:
            minimum = maximum / 1.01 if logarithmic else maximum - max(abs(maximum) * 0.01, 1e-12)
    return LogNorm(minimum, maximum) if logarithmic else Normalize(minimum, maximum)


def draw_mesh(figure, label, slices, style, profiles=False, *, relative_error=False):
    """Render one quantity as heatmaps or perpendicular line profiles."""
    style.validate()
    if relative_error:
        title, name, levels, low, high, log, ticks = (
            "Relative error",
            style.error_cmap,
            style.error_levels,
            style.error_min,
            style.error_max,
            style.error_logarithmic,
            style.error_ticks,
        )
    else:
        title, name, levels, low, high, log, ticks = (
            style.label,
            style.cmap,
            style.levels,
            style.minimum,
            style.maximum,
            style.logarithmic,
            style.color_ticks,
        )
    figure.clear()
    figure.suptitle(f"{label} · {title} · time index 0")
    axes = figure.subplots(
        len(slices), 2 if profiles else 1, squeeze=False, sharey="row" if profiles else False
    )
    for (energy, view), row in zip(slices, axes):
        hx = (view.horizontal[1:] + view.horizontal[:-1]) / 2
        vy = (view.vertical[1:] + view.vertical[:-1]) / 2
        h = (
            len(vy) // 2
            if style.horizontal_cut is None
            else np.argmin(abs(vy - style.horizontal_cut))
        )
        v = len(hx) // 2 if style.vertical_cut is None else np.argmin(abs(hx - style.vertical_cut))
        heading = f"{energy} · {view.plane} at {view.distance:g} cm"
        values = view.error if relative_error else view.mean
        if profiles:
            left, right = row
            for axis, coords, cuts, coordinate, position in (
                (left, hx, values[h, :], view.plane[0], vy[h]),
                (right, vy, values[:, v], view.plane[1], hx[v]),
            ):
                axis.plot(coords, cuts)
                axis.set_xlabel(f"{coordinate} (cm)")
                axis.set_title(f"{heading}\ncut at {position:g} cm")
                if style.position_ticks:
                    axis.xaxis.set_major_locator(MaxNLocator(style.position_ticks))
                if style.profile_grid != "off":
                    if style.profile_grid in ("minor", "both"):
                        axis.minorticks_on()
                    axis.grid(True, which=style.profile_grid, axis=style.profile_grid_axis)
            if style.profile_ticks:
                left.yaxis.set_major_locator(MaxNLocator(style.profile_ticks))
            left.set_ylabel(title)
            left.set_xlim(style.hmin, style.hmax)
            right.set_xlim(style.vmin, style.vmax)
            limits = (
                (style.error_profile_min, style.error_profile_max)
                if relative_error
                else (
                    style.profile_min,
                    style.profile_max,
                )
            )
            left.set_ylim(*limits)
            continue

        axis = row[0]
        values = np.ma.masked_invalid(values)
        if relative_error:
            values = np.ma.masked_equal(values, 0)
        if log:
            values = np.ma.masked_less_equal(values, 0)
        norm = _color_norm(values, low, high, log, None if relative_error else style.percentile)
        cmap = colormaps[name]
        if levels:
            cmap = cmap.resampled(levels)
        image = axis.pcolormesh(view.horizontal, view.vertical, values, cmap=cmap, norm=norm)
        bar = figure.colorbar(image, ax=axis, label=title, location=style.position)
        if ticks:
            bar.locator = LogLocator(numticks=ticks) if log else MaxNLocator(ticks)
            bar.update_ticks()
        axis.set_title(heading)
        axis.set_aspect("equal", adjustable="box")
        axis.set_xlabel(f"{view.plane[0]} (cm)")
        axis.set_ylabel(f"{view.plane[1]} (cm)")
        axis.set_xlim(style.hmin, style.hmax)
        axis.set_ylim(style.vmin, style.vmax)
        if style.cuts:
            axis.axvline(hx[v], color="black", linestyle="--", linewidth=0.7, gid="plot-guide")
            axis.axhline(vy[h], color="black", linestyle="--", linewidth=0.7, gid="plot-guide")


def export_figures(
    folder,
    meshes,
    groups,
    plane,
    index,
    factor,
    style,
    profiles,
    suffix,
    dpi,
    width,
    height,
    stamp,
    *,
    relative_error=False,
):
    """Save each source independently, preserving existing batch results."""

    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from tallyplotter.io.mesh import new_batch_path, read_slice

    count = 0
    for mesh in meshes:
        for group in groups:
            views = [
                (mesh.energy_title(e), read_slice(mesh, plane, index, e, factor)) for e in group
            ]
            fig = Figure(figsize=(width, height * len(group)), layout="constrained")
            FigureCanvasAgg(fig)
            draw_mesh(fig, mesh.label, views, style, profiles, relative_error=relative_error)
            label = group[0] if len(group) == 1 else "combined"
            stem = f"{mesh.sidecar.stem}_{mesh.tally}_{plane}_{views[0][1].distance:g}_{label}"
            stem += "_relative_error" if relative_error else "_mean"
            if profiles:
                stem += "_profiles"
            stem += stamp
            with new_batch_path(folder, stem, suffix) as path:
                fig.savefig(path, format=suffix, dpi=dpi)
            count += 1
    return count
