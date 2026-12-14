#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# TODO_list:

# libraries
from modules import config_mod
import tkinter as tk
import pathlib
from tallyplotter.io.excel import export_tallies


# save selected tallies
def save_to_xlsx(sel_tally):
    # return to the main window if no tally is selected
    if sel_tally == None:
        return

    export_path = pathlib.Path(tk.filedialog.asksaveasfilename(title='Choose directory and file name without an extension:', initialdir=config_mod.plot_settings["export_dir_path"], defaultextension=".xlsx", filetypes=[("export", "*.xlsx"), ("all files", "*.*")]))
    config_mod.plot_settings["export_dir_path"] = export_path.parent

    if str(export_path) == '.':
        tk.messagebox.showerror('Input error', 'No directory and file were selected.')
        return

    export_tallies(export_path, [(key, config_mod.tallies[key]) for key in sel_tally])

    tk.messagebox.showinfo(title='Export to XLSX', message='Tally export has been completed.')
