"""Real-format file and Qt interaction regressions for the migration milestones."""

import csv
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

import numpy as np

from tallyplotter.io.cross_sections import (
    identify_library,
    read_library,
    selected_curves,
)
from tallyplotter.io.mcnp_output import read_directory
from tallyplotter.io.mesh import (
    export_csv,
    export_csv_batch,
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
    root = ET.Element("Xdmf")
    domain = ET.SubElement(root, "Domain")
    for i in (0, 1):
        grid = ET.SubElement(domain, "Grid", Name=f"mesh_tally_14_time_0_energy_{i}")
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
    def test_planes_zero_csv_batch_compatibility_and_merge(self):
        a = fixture_mesh(self.folder, "a")
        b = fixture_mesh(self.folder, "b", 2)
        self.assertIsNone(mismatch(a, b))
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
    def test_mesh_viewer_history_and_toolbar(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

        from tallyplotter.ui.qt.dialog_history import DialogHistory
        from tallyplotter.ui.qt.mesh_window import MeshWindow

        app = QApplication.instance() or QApplication(
            ["mesh-tests", "-platform", os.environ.get("QT_QPA_PLATFORM", "offscreen")]
        )
        app.processEvents()
        settings = QSettings(str(self.folder / "folders.ini"), QSettings.Format.IniFormat)
        history = DialogHistory(settings)
        mesh = fixture_mesh(self.folder, "sample")
        parent = QWidget()
        window = MeshWindow([mesh], history, parent)
        self.addCleanup(parent.close)
        self.addCleanup(window.close)
        window.apply()
        self.assertEqual(len(window.figure.axes), 4)
        window.mode.setCurrentIndex(1)
        window.apply()
        self.assertEqual(len(window.figure.axes), 2)
        with patch.object(
            QFileDialog, "getSaveFileName", return_value=(str(self.folder / "profile.png"), "PNG")
        ):
            window.toolbar.save_figure()
        self.assertTrue((self.folder / "profile.png").exists())
        self.assertEqual(DialogHistory(settings).directory("figure"), self.folder)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.folder)):
            window.batch()
        self.assertTrue(list(self.folder.glob("*_profiles.png")))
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
        window.reload_settings()
        self.assertEqual(list(window.secondary.lines[0].get_ydata()), [9, 8])
        settings["xs_reactions"] = ["absent reaction"]
        save_settings(config, settings)
        window.reload_settings()
        self.assertIn("absent reaction", window.statusBar().currentMessage())
        self.assertIsNone(window.secondary)
        self.assertEqual(window.axes.get_yscale(), "linear")
        self.assertTrue(window.axes.lines)
        app.processEvents()
