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
    cmap: str = "viridis"
    error_cmap: str = "plasma"
    position: str = "right"
    cuts: bool = True
    minimum: float | None = None
    maximum: float | None = None
    error_min: float | None = 0.0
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
    levels: int | None = None
    error_levels: int | None = None

    color_ticks: int | None = None
    error_ticks: int | None = None
    profile_ticks: int | None = None
    position_ticks: int | None = None

    def validate(self):
        for low, high in (
            (self.minimum, self.maximum),
            (self.error_min, self.error_max),
            (self.hmin, self.hmax),
            (self.vmin, self.vmax),
            (self.profile_min, self.profile_max),
        ):
            if low is not None and high is not None and low >= high:
                raise ValueError("Each minimum must be below its maximum")
        if self.logarithmic and any(x is not None and x <= 0 for x in (self.minimum, self.maximum)):
            raise ValueError("Logarithmic color limits must be positive")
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


def draw_mesh(figure, label, slices, style, profiles=False):
    """Render heatmaps or perpendicular profiles for the same physical cells."""
    style.validate()
    figure.clear()
    figure.suptitle(label + "  ·  time index 0")
    axes = figure.subplots(len(slices), 2, squeeze=False, sharey="row")
    for (energy, view), (left, right) in zip(slices, axes):
        hx = (view.horizontal[1:] + view.horizontal[:-1]) / 2
        vy = (view.vertical[1:] + view.vertical[:-1]) / 2
        h = (
            len(vy) // 2
            if style.horizontal_cut is None
            else np.argmin(abs(vy - style.horizontal_cut))
        )
        v = len(hx) // 2 if style.vertical_cut is None else np.argmin(abs(hx - style.vertical_cut))
        heading = f"{energy} · {view.plane} at {view.distance:g} cm"
        if profiles:
            for axis, coords, values, name, cut in (
                (left, hx, view.mean[h, :], view.plane[0], vy[h]),
                (right, vy, view.mean[:, v], view.plane[1], hx[v]),
            ):
                axis.plot(coords, values)
                axis.set_xlabel(f"{name} (cm)")
                axis.set_title(f"{heading}\ncut at {cut:g} cm")
            if style.position_ticks:
                for axis in (left, right):
                    axis.xaxis.set_major_locator(MaxNLocator(style.position_ticks))
            if style.profile_ticks:
                left.yaxis.set_major_locator(MaxNLocator(style.profile_ticks))
            left.set_ylabel(style.label)
            left.set_xlim(style.hmin, style.hmax)
            right.set_xlim(style.vmin, style.vmax)
            left.set_ylim(style.profile_min, style.profile_max)
            continue
        for axis, values, title, name, levels, low, high, log in (
            (
                left,
                view.mean,
                style.label,
                style.cmap,
                style.levels,
                style.minimum,
                style.maximum,
                style.logarithmic,
            ),
            (
                right,
                np.ma.masked_where(view.error == 0, view.error),
                "Relative error",
                style.error_cmap,
                style.error_levels,
                style.error_min,
                style.error_max,
                False,
            ),
        ):
            values = np.ma.masked_invalid(values)
            if log:
                values = np.ma.masked_less_equal(values, 0)
            available = values.compressed()
            if available.size:
                if axis is left and high is None and style.percentile is not None:
                    high = np.percentile(available, style.percentile)
                if low is None:
                    low = min(available.min(), high) if high is not None else available.min()
                if high is None:
                    high = max(available.max(), low)
            else:
                low = low if low is not None else (high / 10 if log and high else 1 if log else 0)
                high = high if high is not None else (10 * low if log else low + 1)
            if low >= high:
                high = low * 1.01 if log else low + max(abs(low) * 0.01, 1e-12)
            norm = LogNorm(low, high) if log else Normalize(low, high)
            cmap = colormaps[name]
            if levels:
                cmap = cmap.resampled(levels)
            image = axis.pcolormesh(view.horizontal, view.vertical, values, cmap=cmap, norm=norm)
            bar = figure.colorbar(image, ax=axis, label=title, location=style.position)
            ticks = style.color_ticks if axis is left else style.error_ticks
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
                axis.axvline(hx[v], color="black", linestyle="--", linewidth=0.7)
                axis.axhline(vy[h], color="black", linestyle="--", linewidth=0.7)


def export_figures(
    folder, meshes, groups, plane, index, factor, style, profiles, suffix, dpi, width, height, stamp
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
            draw_mesh(fig, mesh.label, views, style, profiles)
            label = group[0] if len(group) == 1 else "combined"
            stem = f"{mesh.sidecar.stem}_{mesh.tally}_{plane}_{views[0][1].distance:g}_{label}"
            if profiles:
                stem += "_profiles"
            stem += stamp
            with new_batch_path(folder, stem, suffix) as path:
                fig.savefig(path, format=suffix, dpi=dpi)
            count += 1
    return count
