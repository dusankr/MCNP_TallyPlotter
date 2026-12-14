# -*- coding: utf-8 -*-
"""Legacy Tkinter adapters for loading output and cross-section files."""

from modules import config_mod, settings_mod
from tallyplotter.io.mcnp_output import (
    cutoff_func, file_is_hidden, flux_norm, parse_statistical_checks,
    parse_tally_nps, parse_tally_total, read_output,
)
import pathlib
import tkinter as tk
from tkinter import filedialog, messagebox
import logging


# chose folder with MCNP outputs, read all files
def open_folder(treeview_files, workdir_label, button_update):
    config_mod.plot_settings["work_dir_path"] = pathlib.Path(tk.filedialog.askdirectory(title='Choose a directory with MCNP output files', initialdir=config_mod.plot_settings["work_dir_path"]))

    if str(config_mod.plot_settings["work_dir_path"]) == '.':
        tk.messagebox.showerror('Input error', 'No directory was selected.')
        return

    workdir_label['text'] = 'Work directory: ' + str(config_mod.plot_settings["work_dir_path"])
    button_update['state'] = 'normal'

    read_folder(treeview_files)


# read file names in chosen folder and skip hidden files and subdirectories
# TODO maybe this one could be deleted and work only with try-except...
def read_folder(treeview_files):
    config_mod.tallies.clear()  # clear tallies dict before read new directory
    config_mod.output_files = []

    for file in pathlib.Path.iterdir(config_mod.plot_settings["work_dir_path"]):
        if file.is_dir() or (file.stem[0] == '.') or file_is_hidden(file):  # UNIX/Mac/Windows hidden files and directories are skipped
            config_mod.non_output.append(file.name)
            continue  # skip to the next iteration
        else:
            config_mod.output_files.append(file)

    # run function for separating tally data from output files
    read_tallies(treeview_files)


# read outputs from a directory (go through all relevant outputs and read tallies via the next function)
def read_tallies(treeview_files):

    for fname in config_mod.output_files:
        read_tally(config_mod.plot_settings["work_dir_path"], fname)  # read tallies from output files

    # print list of non MCNP files OR empty outputs
    print('\nList of non MCNP output files OR empty outputs:')
    for file in config_mod.non_output:
        print("\t" + file)

    # read legend names
    settings_mod.readsave_legend()

    refresh_tally_tree(treeview_files)


def refresh_tally_tree(treeview_files):
    """Refresh displayed rows without re-reading the source files."""
    # fill treeview part
    x = treeview_files.get_children()  # get id of all items in treeview
    for i in x:  # delete all items
        treeview_files.delete(i)

    row_count = 0
    for key in config_mod.tallies.keys():  # fill treeview with new values
        fname = key.rsplit('_', 1)[0]  # get file name from tally name
        tally = config_mod.tallies[key]

        # Alternate between evenrow and oddrow tags for light gray stripes
        row_tag = "oddrow" if row_count % 2 == 0 else "evenrow"
        row_count += 1

        # Replace empty or --- comments with N/A
        comment_display = tally.comment if tally.comment and tally.comment != "---" else "N/A"
        
        # Keep the warning tag first on the item as well as giving it the
        # earliest creation priority in the main Treeview setup.
        tags = (("zero_values",) if tally.has_only_zero_values else ()) + ("unchecked", row_tag)

        treeview_files.insert('', index='end', iid=key,
                              values=[fname, tally.tally_num, tally.legend_name,
                                      tally.tally_type, tally.particle,
                                      tally.nps if tally.nps is not None else 'N/A',
                                      tally.num_bins, tally.cutoff_energy,
                                      tally.energy_min, tally.energy_max,
                                      tally.checks_passed, tally.relative_error,
                                      tally.variance_of_variance, tally.slope,
                                      tally.figure_of_merit, comment_display],
                              tags=tags)


def read_tally(f_path, fname):
    """Adapt the shared MCNP reader to the legacy Tkinter state."""
    result = read_output(f_path / fname)
    config_mod.tallies.update(result.tallies)
    for diagnostic in result.diagnostics:
        if diagnostic.is_error:
            config_mod.non_output.append(diagnostic.path.name)
            logging.getLogger(__name__).warning("%s: %s", diagnostic.path, diagnostic.message)


def load_xs_file(path: pathlib.Path) -> dict:
    """Read active curves from the existing IAEA ENDF export format."""
    with open(path, 'r', encoding='utf-8') as source:
        content = source.readlines()
    curves = {}
    index = 0
    while index < len(content):
        fields = content[index].split()
        if not fields or fields[0] != 'name:':
            index += 1
            continue
        name = ' '.join(fields[1:])
        if not name:
            raise ValueError('A cross-section curve has no name.')
        # This export format has seven metadata lines after each active name.
        index += 8
        energy, values = [], []
        while index < len(content) and content[index].strip() != '//':
            fields = content[index].split()
            if len(fields) < 2:
                raise ValueError(f'Invalid data row for {name} at line {index + 1}.')
            energy.append(float(fields[0]))
            values.append(float(fields[1]))
            index += 1
        if index == len(content) or not energy:
            raise ValueError(f'Missing data or end marker for {name}.')
        curves[name] = [energy, values]
        index += 1
    if not curves:
        raise ValueError('No active cross-section curves were found in the file.')
    return curves


def read_xs(name_label) -> bool:
    """Choose an XS file and replace loaded data only after a successful read."""
    parent = name_label.winfo_toplevel()
    previous_path = pathlib.Path(config_mod.plot_settings['xs_dir_path'])
    filename = filedialog.askopenfilename(
        parent=parent, title='Choose XS file',
        initialdir=previous_path if previous_path.is_dir() else previous_path.parent,
    )
    if not filename:
        return False
    path = pathlib.Path(filename).resolve()
    try:
        curves = load_xs_file(path)
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning('Could not load cross sections from %s: %s', path, exc)
        messagebox.showerror('Cross-section load failed', f'Could not load {path}:\n{exc}', parent=parent)
        return False
    config_mod.xs_data.clear()
    config_mod.xs_data.update(curves)
    config_mod.plot_settings['xs_dir_path'] = path
    name_label['text'] = path.name
    return True
