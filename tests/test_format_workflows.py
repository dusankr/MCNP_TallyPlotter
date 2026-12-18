"""Real-format file and Qt interaction regressions for the migration milestones."""

import csv
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

import numpy as np
from matplotlib.colors import LogNorm

from tallyplotter.io.cross_sections import (
    identify_library,
    read_library,
    selected_curves,
)
from tallyplotter.io.mcnp_output import read_directory
from tallyplotter.io.mesh import (
    calculate_mesh_summary,
    export_csv,
    export_csv_batch,
    merge_mesh_histories,
    merge_meshes,
    mismatch,
    read_meshes,
    read_slice,
)
from tallyplotter.io.plot_settings import (
    default_plot_settings,
    load_settings,
    save_settings,
)


def fixture_mesh(folder, name, scale=1):
    import h5py

    data = folder / "data"
    data.mkdir(exist_ok=True)
    path = data / (name + ".r.h5")
    group = "/results/mesh_tally/mesh_tally_14"
    shape = (2, 1, 2, 2, 3)
    with h5py.File(path, "w") as f:
        g = f.create_group(group)
        grids = {
            "x": [1, 2, 4, 8],
            "y": [-2, 0, 3],
            "z": [-1, 0, 1],
            "energy": [1.0, 2.0],
            "time": [0.0],
        }
        for axis, edges in grids.items():
            g["grid_" + axis] = edges
        g["mean"] = (1 + np.arange(24).reshape(shape)) * scale
        g["relative_standard_error"] = np.full(shape, 0.1)
        g.attrs["particle_number"] = np.int32(1)
        g.attrs["comment_line_count"] = np.int32(2)
        g.attrs["coordinate_system"] = np.bytes_(b"Cartesian   ")
        for flag in (
            "has_collision_binning",
            "has_dose_response_function",
            "has_flagged_cells",
            "has_flagged_surfaces",
            "has_score_multiplier",
            "is_isotopic_reaction_rate_tally",
        ):
            g.attrs[flag] = np.int32(0)
        g.attrs["has_comment_lines"] = True
        g.attrs["has_transformation"] = np.int32(1)
        g.attrs["multiplicative_factor"] = np.float64(1.25)
        g["transformation_matrix"] = [
            151.0,
            0.6457999997572681,
            -1.6537381566139782,
            -32.38883,
            0.9037092667663678,
            -0.42814665847183,
            0.0,
            0.42814665847183003,
            0.9037092667663679,
            0.0,
            0.0,
            0.0,
            1.0,
            1.0,
            -1.29165791,
            1.218001385,
            32.38883,
        ]
        g.attrs["tally_type"] = np.bytes_(b"flux    ")
        g.attrs["tally_quantity"] = np.bytes_(b"track_length_particle_flux    ")
        g["total_relative_standard_error"] = 0.08
        g["comment_lines_10"] = b"second line"
        g["comment_lines_2"] = [b"first line"]
    root = ET.Element("Xdmf")
    domain = ET.SubElement(root, "Domain")
    tally_grid = ET.SubElement(domain, "Grid", Name="mesh_tally_14")
    ET.SubElement(tally_grid, "Information", Name="Tally type", Value="legacy flux")
    for i in (0, 1):
        grid = ET.SubElement(tally_grid, "Grid", Name=f"mesh_tally_14_time_0_energy_{i}")
        ET.SubElement(grid, "Topology", TopologyType="3DRectMesh")
        geometry = ET.SubElement(grid, "Geometry", GeometryType="VXVYVZ")
        for axis in "xyz":
            ET.SubElement(
                geometry, "DataItem", Format="HDF"
            ).text = f"data/{path.name}:{group}/grid_{axis}"
        for key in ("mean", "relative_standard_error"):
            attr = ET.SubElement(grid, "Attribute", Name=key)
            slab = ET.SubElement(attr, "DataItem", ItemType="HyperSlab")
            ET.SubElement(
                slab, "DataItem", Format="XML"
            ).text = f"{i} 0 0 0 0  1 1 1 1 1  1 1 2 2 3"
            ET.SubElement(slab, "DataItem", Format="HDF").text = f"data/{path.name}:{group}/{key}"
    sidecar = folder / (name + ".xdmf")
    ET.ElementTree(root).write(sidecar)
    return read_meshes(sidecar)[0]


class FormatTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_discovery_late_header_and_recovery(self):
        source = self.folder / "outp.custom"
        header = "1tally 4 nps = 7\n tally type 4\n particle(s): neutrons\n"
        table = " cell 3\n\n energy\n 2.0 5.0 .2\n total 5.0 .2\n"
        source.write_text(
            "preamble\n" * 3000
            + header
            + table
            + " cell 4\n energy\n damaged\n"
            + header.replace("1tally 4", "1tally 14")
            + table
        )
        (self.folder / "report.o").write_bytes(bytes.fromhex("50 4b 03 04") + bytes(9000))
        (self.folder / "mesh").write_bytes(bytes.fromhex("89 48 44 46 0d 0a 1a 0a") + bytes(9000))
        result = read_directory(self.folder)
        self.assertEqual(set(result.tallies), {"outp_4_cell_3", "outp_14"})
        self.assertEqual([d.path for d in result.diagnostics if d.is_error], [source])

    @unittest.skipUnless(find_spec("h5py"), "h5py unavailable")
    def test_mesh_particle_ids_and_legacy_text(self):
        import h5py

        mesh = fixture_mesh(self.folder, "particle")
        for number, name, symbol in (
            (8, "positron", "F"),
            (9, "proton", "H"),
            (37, "heavy ion", "#"),
            (99, "", ""),
        ):
            with self.subTest(particle_number=number):
                with h5py.File(mesh.source, "r+") as source:
                    source[mesh.group].attrs["particle_number"] = np.int32(number)
                description = read_meshes(mesh.sidecar)[0].description
                self.assertEqual(description.particle_number, number)
                self.assertEqual(
                    (description.particle, description.particle_symbol), (name, symbol)
                )

        with h5py.File(mesh.source, "r+") as source:
            attrs = source[mesh.group].attrs
            del attrs["particle_number"]
            del attrs["tally_type"]
            attrs["particle"] = "photon"
        description = read_meshes(mesh.sidecar)[0].description
        self.assertEqual(description.particle, "photon")
        self.assertIsNone(description.particle_number)
        self.assertEqual(description.tally_type, "legacy flux")

    @unittest.skipUnless(find_spec("h5py"), "h5py unavailable")
    def test_mesh_summary_excludes_energy_and_time_totals(self):
        import h5py

        mesh = fixture_mesh(self.folder, "totals")
        shape = (3, 3, 2, 2, 3)
        individual = np.arange(1.0, 49.0).reshape(2, 2, 2, 2, 3)
        values = np.full(shape, 1000.0)
        values[:2, :2] = individual
        with h5py.File(mesh.source, "r+") as source:
            group = source[mesh.group]
            del group["mean"]
            del group["relative_standard_error"]
            group["mean"] = values
            group["relative_standard_error"] = np.full(shape, 0.1)
        catalog = ET.parse(mesh.sidecar)
        parent = catalog.find(".//Grid")
        original = parent.find("Grid")
        for time_label, time_index, energy_label, energy_index in (
            ("0", 0, "total", 2),
            ("total", 2, "0", 0),
        ):
            grid = deepcopy(original)
            grid.set("Name", f"mesh_tally_14_time_{time_label}_energy_{energy_label}")
            for item in grid.findall(".//DataItem[@Format='XML']"):
                item.text = f"{energy_index} {time_index} 0 0 0  1 1 1 1 1  1 1 2 2 3"
            parent.append(grid)
        catalog.write(mesh.sidecar)
        mesh = read_meshes(mesh.sidecar)[0]
        self.assertEqual(mesh.time_total_index, 2)
        summary = calculate_mesh_summary(mesh)
        self.assertEqual(summary.bin_count, 48)
        self.assertEqual(summary.summed_value, individual.sum())
        self.assertEqual(summary.mean_value, individual.mean())
        sigma = np.linalg.norm(individual.ravel() * 0.1)
        self.assertAlmostEqual(summary.sum_standard_error, sigma)
        self.assertAlmostEqual(summary.mean_standard_error, sigma / 48)
        self.assertAlmostEqual(summary.relative_error, sigma / individual.sum())

    @unittest.skipUnless(find_spec("h5py"), "h5py unavailable")
    def test_planes_zero_csv_batch_compatibility_and_merge(self):
        a = fixture_mesh(self.folder, "a")
        b = fixture_mesh(self.folder, "b", 2)
        self.assertIsNone(mismatch(a, b))
        self.assertEqual(a.description.particle, "neutron")
        self.assertEqual(a.description.particle_number, 1)
        self.assertEqual(a.description.particle_symbol, "N")
        self.assertEqual(a.description.tally_type, "flux")
        self.assertEqual(a.description.tally_quantity, "track_length_particle_flux")
        self.assertEqual(a.description.comment_line_count, 2)
        self.assertEqual(a.description.coordinate_system, "Cartesian")
        self.assertEqual(a.description.multiplicative_factor, 1.25)
        self.assertIs(a.description.has_comment_lines, True)
        self.assertIs(a.description.has_transformation, True)
        for name in (
            "has_collision_binning",
            "has_dose_response_function",
            "has_flagged_cells",
            "has_flagged_surfaces",
            "has_score_multiplier",
            "is_isotopic_reaction_rate_tally",
        ):
            self.assertIs(getattr(a.description, name), False)
        self.assertEqual(a.transformation_matrix[0], 151.0)
        np.testing.assert_array_equal(
            a.transformation_matrix[-3:], [-1.29165791, 1.218001385, 32.38883]
        )
        self.assertAlmostEqual(a.description.total_error, 0.08)
        self.assertEqual(a.description.comment.splitlines(), ["first line", "second line"])
        for plane, shape in (("XY", (2, 3)), ("XZ", (2, 3)), ("YZ", (2, 2))):
            self.assertEqual(read_slice(a, plane, 0, "0").mean.shape, shape)
        with self.assertRaises(ValueError):
            read_slice(a, "YZ", None, "0")
        zero = read_slice(a, "XY", None, "0", 3)
        self.assertEqual(zero.distance, 0)
        self.assertEqual(zero.mean[0, 0], 12)
        self.assertAlmostEqual(zero.error[0, 0], np.hypot(0.1, 0.7) / 8)
        dest = self.folder / "all.csv"
        export_csv(dest, a, "XY", None, 3)
        with dest.open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 18)
        self.assertEqual(float(rows[0]["flux"]), 12)
        self.assertEqual(float(rows[12]["flux"]), 60)
        self.assertEqual(rows[12]["flux_unc"], "")
        for _ in range(2):
            export_csv_batch(self.folder, [a, b], "XY", None, 1)
        self.assertEqual(len(list(self.folder.glob("*_zero*.csv"))), 4)
        merged = self.folder / "sum.xdmf"
        merge_meshes(merged, [a, b])
        m = read_meshes(merged)[0]
        np.testing.assert_array_equal(m.transformation_matrix, a.transformation_matrix)
        view = read_slice(m, "YZ", 1, "1")
        source = read_slice(a, "YZ", 1, "1")
        np.testing.assert_allclose(view.mean, source.mean * 3)
        np.testing.assert_allclose(view.error, np.hypot(0.1, 0.2) / 3)
        import h5py

        with h5py.File(a.source, "r+") as f:
            f[a.group + "/grid_y"][:] = [-2, 1, 3]
        shifted = read_meshes(a.sidecar)[0]
        self.assertEqual(read_slice(shifted, "XZ", None, "0").distance, 0)
        with self.assertRaises(FileExistsError):
            merge_meshes(merged, [a, b])
        b.meta["grid_time"] = np.array([3.0])
        with self.assertRaisesRegex(ValueError, "grid_time"):
            merge_meshes(self.folder / "bad.xdmf", [a, b])
        self.assertFalse((self.folder / "bad.r.h5").exists())

    @unittest.skipUnless(find_spec("endf"), "endf unavailable")
    @unittest.skipUnless(find_spec("h5py"), "h5py is not installed")
    def test_pool_mesh_histories_and_reopen_standalone_result(self):
        import h5py

        a = fixture_mesh(self.folder, "left")
        b = fixture_mesh(self.folder, "right", scale=3)
        with h5py.File(a.source, "r+") as source:
            source.attrs["number_of_histories"] = 25
        a = read_meshes(a.sidecar)[0]
        self.assertEqual(a.histories, 25)
        out = self.folder / "pooled.h5"
        with self.assertRaisesRegex(ValueError, "history count"):
            merge_mesh_histories(out, [a, b])
        self.assertFalse(out.exists())

        result = merge_mesh_histories(out, [a, b], {(b.source, b.group): 75})
        self.assertEqual(result.source, result.sidecar)
        self.assertFalse(out.with_suffix(".xdmf").exists())
        reopened, = read_meshes(out)
        self.assertEqual(reopened.histories, 100)
        self.assertEqual(reopened.description.particle, a.description.particle)
        self.assertIsNone(reopened.description.total_error)
        np.testing.assert_array_equal(reopened.transformation_matrix, a.transformation_matrix)
        with h5py.File(out, "r") as source:
            group = source[reopened.group]
            value, error = group["mean"][0, 0, 0, 0, 0], group["relative_standard_error"][0, 0, 0, 0, 0]
        second_moment = (25 * (1 + 25 * .1**2) + 75 * (3**2 + 75 * .3**2)) / 100
        self.assertAlmostEqual(value, 2.5)
        self.assertAlmostEqual(error, ((second_moment - value**2) / 100)**.5 / value)
        with self.assertRaisesRegex(ValueError, "share source tallies"):
            merge_mesh_histories(self.folder / "duplicate.h5", [reopened, a])
        with self.assertRaises(FileExistsError):
            merge_mesh_histories(out, [a, b], {(b.source, b.group): 75})

    def test_endf_and_ace_numbers_saved_choices(self):
        def record(values, mat, mf, mt):
            return "".join(f"{v:>11}" for v in values).ljust(66) + f"{mat:4}{mf:2}{mt:3}    1\n"

        lines = [record([], 1, 0, 0)] + [
            record(v, 125, 1, 451)
            for v in (
                [1001, 1, 0, 0, 0, 0],
                [0, 0, 0, 0, 0, 6],
                [1, 2e6, 0, 0, 10, 1],
                [293, 0, 0, 0, 0, 0],
            )
        ]
        lines += [record([], 125, 1, 0), record([], 125, 0, 0)]
        for mt in (1, 2, 251, 302):
            lines += [
                record(v, 125, 3, mt)
                for v in ([1001, 1, 0, 0, 0, 0], [0, 0, 0, 0, 1, 2], [2, 2], [1e5, 3, 2e6, 7])
            ]
            lines.append(record([], 125, 3, 0))
        lines += [record([], 125, 0, 0), record([], 0, 0, 0), record([], -1, 0, 0)]
        en = self.folder / "evaluation"
        en.write_text("".join(lines))
        self.assertEqual(identify_library(en), "ENDF-6")
        curves = read_library(en, "ENDF-6")
        self.assertEqual(len(curves), 2)
        for x, y in curves.values():
            np.testing.assert_allclose(x, [0.1, 2])
            np.testing.assert_allclose(y, [3, 7])
        settings = default_plot_settings()
        settings.update(
            xs_format="ENDF-6", xs_reactions=[next(iter(curves))], xs_switch=True, xs_dir_path=en
        )
        config = self.folder / "config.toml"
        save_settings(config, settings)
        loaded = load_settings(config)
        self.assertEqual(
            list(selected_curves(curves, loaded["xs_reactions"])), settings["xs_reactions"]
        )
        with self.assertRaises(ValueError):
            selected_curves(curves, ["gone"])
        ace = self.folder / "library"
        header = ["1001.80c 1.0 2.53e-8", "synthetic regression table"] + ["0 0 " * 4] * 4
        header += ["10 1001 2 0 0 0 0 0", "0 " * 8, "1 0 0 0 0 0 0 0"] + ["0 " * 8] * 3
        ace.write_text("\n".join(header + [".1 2 3 7", "1 1 2 6", "0 0"]) + "\n")
        self.assertEqual(identify_library(ace), "ACE")
        curves = read_library(ace, "ACE")
        total = next(v for k, v in curves.items() if "MT 1 " in k)
        np.testing.assert_allclose(total[0], [0.1, 2])
        np.testing.assert_allclose(total[1], [3, 7])
        self.assertFalse(any("MT 301 " in k for k in curves))

    @unittest.skipUnless(find_spec("PySide6") and find_spec("h5py"), "Qt and h5py required")
    @unittest.skipUnless(find_spec("PySide6") and find_spec("h5py"), "Qt or h5py unavailable")
    def test_pool_action_adds_hdf5_to_catalog(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QWidget

        from tallyplotter.ui.qt.dialog_history import DialogHistory
        from tallyplotter.ui.qt.mesh_window import MeshTab

        app = QApplication.instance() or QApplication(
            ["tests", "-platform", os.environ.get("QT_QPA_PLATFORM", "offscreen")]
        )
        parent = QWidget()
        self.addCleanup(parent.close)
        history = DialogHistory(QSettings(str(self.folder / "dirs.ini"), QSettings.Format.IniFormat))
        catalog = MeshTab(history, parent)
        a = fixture_mesh(self.folder, "a")
        b = fixture_mesh(self.folder, "b", scale=2)
        path = self.folder / "combined.h5"
        with patch("tallyplotter.ui.qt.mesh_window.file_job",
                   side_effect=lambda parent, label, run: run()), patch.object(
            QInputDialog, "getText", side_effect=[("10", True), ("30", True)]
        ), patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            catalog.add_files([a.sidecar, b.sidecar])
            catalog.toggle_all()
            catalog.pool_histories()
        self.assertEqual(catalog.table.rowCount(), 3)
        pooled = next(mesh for mesh in catalog.meshes if mesh.source == path)
        self.assertEqual(pooled.histories, 40)
        catalog.clear()
        with patch("tallyplotter.ui.qt.mesh_window.file_job",
                   side_effect=lambda parent, label, run: run()):
            catalog.add_files([path])
        self.assertEqual(catalog.meshes[0].histories, 40)
        app.processEvents()

    def test_mesh_viewer_history_and_toolbar(self):
        from matplotlib.colors import to_rgba
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import (
            QApplication,
            QFileDialog,
            QMessageBox,
            QPushButton,
            QWidget,
        )

        from tallyplotter.ui.qt.appearance import set_dark_mode
        from tallyplotter.ui.qt.dialog_history import DialogHistory
        from tallyplotter.ui.qt.mesh_window import MeshTab, MeshWindow

        app = QApplication.instance() or QApplication(
            ["mesh-tests", "-platform", os.environ.get("QT_QPA_PLATFORM", "offscreen")]
        )
        app.processEvents()
        settings = QSettings(str(self.folder / "folders.ini"), QSettings.Format.IniFormat)
        history = DialogHistory(settings)
        mesh = fixture_mesh(self.folder, "sample")
        parent = QWidget()
        catalog = MeshTab(history, parent)
        catalog.add_files([mesh.sidecar])
        self.assertEqual(catalog.table.item(0, 3).text(), "3")
        self.assertEqual(catalog.table.item(0, 6).text(), "2")
        self.assertEqual(catalog.table.item(0, 7).text(), "1")
        self.assertEqual(catalog.table.item(0, 9).text(), "0.08")
        self.assertEqual(catalog.table.item(0, 10).text(), "neutron (N)")
        self.assertIn("particle number 1", catalog.table.item(0, 10).toolTip())
        self.assertEqual(catalog.table.item(0, 11).text(), "flux")
        self.assertEqual(catalog.table.item(0, 12).text(), "track_length_particle_flux")
        self.assertIn("first line", catalog.table.item(0, 13).text())
        self.assertFalse(catalog.selected())
        catalog.toggle_all()
        catalog.table.sortItems(2, Qt.SortOrder.DescendingOrder)
        self.assertEqual([m.tally for m in catalog.selected()], ["14"])
        catalog.toggle_all()
        self.assertFalse(catalog.selected())
        presets = self.folder / "multipliers.toml"
        presets.write_text('[multipliers.test]\nvalue = 2.0\ndescription = "Scaled"\n')
        window = MeshWindow([mesh], history, parent, multiplier_path=presets)
        self.addCleanup(parent.close)
        self.addCleanup(window.close)
        window.multiplier.setCurrentText("Scaled")
        self.assertEqual(window.selection()[2], 2.0)
        self.assertFalse(window.factor.isEnabled())
        self.assertEqual(window.settings_tabs.tabText(0), "Configuration")
        self.assertEqual(window.settings_tabs.tabText(1), "Plot settings")
        buttons = {button.text(): button for button in window.findChildren(QPushButton)}
        for text in ("Apply", "Save figure…", "Slice CSV…"):
            self.assertFalse(window.settings_tabs.isAncestorOf(buttons[text]))
        with patch.object(QMessageBox, "information") as result:
            window.show_summary()
        self.assertIn("Sum of bin values: 300", result.call_args.args[2])
        self.assertIn("Arithmetic mean: 12.5", result.call_args.args[2])
        window.settings_tabs.setCurrentIndex(1)
        for key, value in (
            ("minimum", "1"),
            ("maximum", "50"),
            ("error_min", "0.01"),
            ("error_max", "0.9"),
        ):
            window.style_fields[key].setText(value)
        for key, value in (
            ("logarithmic", False),
            ("error_logarithmic", True),
            ("error_cmap", "cividis"),
            ("position", "bottom"),
            ("profile_grid_axis", "x"),
        ):
            widget = window.style_fields[key]
            widget.setCurrentIndex(widget.findData(value))
        window.apply()
        self.assertEqual(len(window.figure.axes), 2)
        mean = window.figure.axes[0].collections[0]
        self.assertEqual(mean.get_clim(), (1, 50))
        np.testing.assert_allclose(mean.get_array()[0, 0], 8)
        self.assertEqual(mean.colorbar.orientation, "horizontal")
        set_dark_mode(True)
        try:
            app.processEvents()
            dark = app.palette().color(QPalette.ColorRole.Base)
            self.assertLess(dark.lightness(), 128)
            self.assertEqual(window.figure.get_facecolor(), to_rgba(dark.name()))
            self.assertIs(window.figure.axes[0].collections[0], mean)
        finally:
            set_dark_mode(False)
            app.processEvents()
        window.plot_tabs.setCurrentIndex(1)
        self.assertEqual(len(window.figure.axes), 2)
        errors = window.figure.axes[0].collections[0]
        self.assertEqual(errors.get_clim(), (0.01, 0.9))
        self.assertEqual(errors.get_cmap().name, "cividis")
        self.assertIsInstance(errors.norm, LogNorm)
        np.testing.assert_allclose(errors.get_array()[0, 0], np.hypot(0.1, 0.7) / 8)
        window.mode.setCurrentIndex(1)
        window.apply()
        self.assertEqual(len(window.figure.axes), 2)
        axes = window.figure.axes[0]
        self.assertTrue(any(line.get_visible() for line in axes.get_xgridlines()))
        self.assertFalse(any(line.get_visible() for line in axes.get_ygridlines()))
        with patch.object(
            QFileDialog, "getSaveFileName", return_value=(str(self.folder / "profile.png"), "PNG")
        ):
            window.toolbar.save_figure()
        self.assertTrue((self.folder / "profile.png").exists())
        self.assertEqual(DialogHistory(settings).directory("figure"), self.folder)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.folder)):
            window.batch()
        self.assertTrue(list(self.folder.glob("*_relative_error_profiles.png")))
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            window.csv()
        self.assertFalse(settings.contains("folders/data"))

    @unittest.skipUnless(find_spec("PySide6"), "Qt required")
    def test_overlay_restore_and_missing_selection_keeps_plot(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from test_qt_plot_workflows import sample_tallies

        from tallyplotter.ui.qt.plot_window import PlotWindow

        app = QApplication.instance() or QApplication(
            ["tests", "-platform", os.environ.get("QT_QPA_PLATFORM", "offscreen")]
        )
        parent = QWidget()
        self.addCleanup(parent.close)
        xs = self.folder / "xs.txt"
        xs.write_text("name: curve one\n" + "# info\n" * 7 + "1 9\n2 8\n//\n")
        config = self.folder / "config.toml"
        settings = dict(
            default_plot_settings(),
            xs_dir_path=xs,
            xs_switch=True,
            xs_reactions=["curve one"],
            y_scale="linear",
            moving_average_mode="average",
        )
        save_settings(config, settings)
        window = PlotWindow(sample_tallies(), parent, use_saved_config=False, config_path=config)
        self.addCleanup(window.close)
        self.assertFalse(window.cross_sections)
        window.config_choices.activated.emit(window.config_choices.findText("Legacy settings"))
        self.assertEqual(list(window.secondary.lines[0].get_ydata()), [9, 8])
        settings["xs_reactions"] = ["absent reaction"]
        save_settings(config, settings)
        window.reload_settings()
        self.assertIn("absent reaction", window.statusBar().currentMessage())
        self.assertIsNone(window.secondary)
        self.assertEqual(window.axes.get_yscale(), "linear")
        self.assertTrue(window.axes.lines)
        app.processEvents()
