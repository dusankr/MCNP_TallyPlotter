# -*- coding: utf-8 -*-
# TODO_list:
# TODO replace all the functions with classes
# TODO replace variables with dictionary (can I work with widget variables all the time instead current solution?)
# TODO replace tally to plot with config_mod.tally_to_plot
# TODO reload settings from last session
# TODO change font in export settings window
# TODO turn on/off LaTeX in the export settings window
# cross section data
# TODO data source: ACE
# TODO choose XS data for plotting (more complicated)
# TODO step vs. point plot

# libraries
import matplotlib.style
from modules import (config_mod, editor_mod, plot_core, read_mod, settings_mod,
                     axis_titles_mod, moving_average_mod, window_mod, toolbar_mod,
                     curve_scaling_dialog)
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
import matplotlib
import matplotlib.pyplot as plt     # MUST stay here!!!
import tkinter as tk
import logging
from pathlib import Path
from ttkwidgets.frames import ScrolledFrame


#  Functions  ##########################################################################################################
def convert_none_string(value, parent=None):
    """Convert string 'None' or 'none' to Python None, try to convert to float if possible."""
    if isinstance(value, str):
        if value.strip().lower() in ('none', ''):
            return None
        try:
            return float(value)
        except ValueError:
            # If it's not a valid number, show error and return None
            tk.messagebox.showerror('Input Error', f'Invalid numeric value: "{value}"\nPlease enter a number or "None" for auto limits.', parent=parent)
            return None
    return value


def add_write_traces(variables, callback, trace_handles):
    """Install one write trace per variable and retain its exact handle."""
    if trace_handles:
        return
    for variable in variables:
        trace_handles.append((variable, variable.trace_add('write', callback)))


def remove_write_traces(trace_handles):
    """Remove only traces installed by add_write_traces()."""
    for variable, trace_id in trace_handles:
        variable.trace_remove('write', trace_id)
    trace_handles.clear()


# create new Top level window and plot data
def plot_window(root, tally_to_plot, *, use_saved_config=True):
    def quit_m():
        plot_win.grab_release()
        plt.close(config_mod.fig_id)
        plot_win.destroy()
        if previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()

    # close the plot window if there are no tallies
    if tally_to_plot == None:
        return

    # region Tkinter local variables ----------------------------------------------------------------------------------
    
    legend_options = ['best', 'upper right', 'upper left', 'lower left', 'lower right', 'right', 'center left',
                      'center right', 'lower center', 'upper center', 'center']
    legend_pos = tk.StringVar(value=config_mod.plot_settings.get('leg_pos', 'best'))

    # create a list of values for the ratio menu
    if len(tally_to_plot) > 1:
        ratio_options = ['no ratio'] + tally_to_plot
    else:
        ratio_options = ['no ratio']

    # radio button variable - load from config
    x_axis_var = tk.StringVar(value=config_mod.plot_settings.get('x_scale', 'log'))
    y_axis_var = tk.StringVar(value=config_mod.plot_settings.get('y_scale', 'log'))
    y2_axis_var = tk.StringVar(value=config_mod.plot_settings.get('y2_scale', 'log'))
    data_var = tk.BooleanVar(value=config_mod.plot_settings.get('data_var', True))

    ratio_sel = tk.StringVar(value=config_mod.plot_settings.get('ratio', 'no ratio'))
    ratio_reference_line_var = tk.BooleanVar(
        value=config_mod.plot_settings.get('ratio_reference_line', False)
    )
    replot_var = tk.BooleanVar(value=False)

    # font size variables - load from config
    axis_var = tk.StringVar(value=str(config_mod.plot_settings.get('ax_label_size', 12)))
    leg_var = tk.StringVar(value=str(config_mod.plot_settings.get('leg_size', 10)))
    ticks_var = tk.StringVar(value=str(config_mod.plot_settings.get('tics_size', 10)))

    # grid variables - load from config
    grid_options = ['major', 'minor', 'both']
    grid_axis_options = ['both', 'x', 'y']
    grid_var = tk.StringVar(value=config_mod.plot_settings.get('grid_opt', 'major'))
    grid_axis_var = tk.StringVar(value=config_mod.plot_settings.get('grid_ax', 'both'))
    grid_on_var = tk.BooleanVar(value=config_mod.plot_settings.get('grid_switch', True))
    
    # additional data modifiers - load from config
    error_var = tk.BooleanVar(value=config_mod.plot_settings.get('error_bar', True))
    bin_var = tk.BooleanVar(value=config_mod.plot_settings.get('first_bin', True))
    
    # XS data - load from config
    xs_var = tk.BooleanVar(value=config_mod.plot_settings.get('xs_switch', False))
    
    # Axes limits - initialize from config (None = auto, keep as string "None")
    x_min_val = config_mod.plot_settings.get('x_min')
    x_max_val = config_mod.plot_settings.get('x_max')
    y_min_val = config_mod.plot_settings.get('y_min')
    y_max_val = config_mod.plot_settings.get('y_max')
    y2_min_val = config_mod.plot_settings.get('y2_min')
    y2_max_val = config_mod.plot_settings.get('y2_max')
    
    x_min_var = tk.StringVar(value='None' if x_min_val is None else str(x_min_val))
    x_max_var = tk.StringVar(value='None' if x_max_val is None else str(x_max_val))
    y_min_var = tk.StringVar(value='None' if y_min_val is None else str(y_min_val))
    y_max_var = tk.StringVar(value='None' if y_max_val is None else str(y_max_val))
    y2_min_var = tk.StringVar(value='None' if y2_min_val is None else str(y2_min_val))
    y2_max_var = tk.StringVar(value='None' if y2_max_val is None else str(y2_max_val))
    limit_variables = {
        'x': (x_min_var, x_max_var), 'y': (y_min_var, y_max_var),
        'y2': (y2_min_var, y2_max_var),
    }
    auto_limit_vars = {
        axis: tk.BooleanVar(value=config_mod.plot_settings.get(axis + '_min') is None
                            and config_mod.plot_settings.get(axis + '_max') is None)
        for axis in limit_variables
    }

    # Tally multiplier - load from config and get presets
    initial_multiplier = float(config_mod.plot_settings.get('tally_multiplier', 1.0))
    multiplier_var = tk.StringVar(value=str(initial_multiplier))
    multiplier_presets = settings_mod.get_multiplier_presets()
    initial_multiplier_mode = "custom"
    if initial_multiplier == 1.0:
        initial_multiplier_mode = "default"
    else:
        for preset_key, preset_data in multiplier_presets.items():
            if float(preset_data["value"]) == initial_multiplier:
                initial_multiplier_mode = f"preset_{preset_key}"
                break
    multiplier_mode_var = tk.StringVar(value=initial_multiplier_mode)
  
    # Line options - load from config
    line_style_var = tk.BooleanVar(value=config_mod.plot_settings.get('line_style_by_file', True))
    line_width_var = tk.DoubleVar(value=config_mod.plot_settings.get('line_width', 1.5))

    # figure export variables - load from config
    x_fig_var = tk.DoubleVar(value=config_mod.plot_settings.get('fig_x_dimension', 25))
    y_fig_var = tk.DoubleVar(value=config_mod.plot_settings.get('fig_y_dimension', 20))
    dpi_var = tk.DoubleVar(value=config_mod.plot_settings.get('fig_dpi', 150))
    latex_var = tk.BooleanVar(value=config_mod.plot_settings.get('latex', False))
    updating_widgets = False
    title_controls = None
    axis_title_presets = settings_mod.get_axis_title_presets()
    average_modes = {'Original only': 'original', 'Original + average': 'both', 'Average only': 'average'}
    average_labels = {mode: label for label, mode in average_modes.items()}
    average_mode_var = tk.StringVar(value=average_labels[config_mod.plot_settings.get('moving_average_mode', 'original')])
    average_window_var = tk.StringVar(value=str(config_mod.plot_settings.get('moving_average_window', 5)))

    # endregion

    # ------------------------------------------------------------------------------------------------------------------
    # NEW Window definition---------------------------------------------------------------------------------------------
    previous_grab = window_mod.current_grab(root)
    plot_win = tk.Toplevel(root)
    plot_win.transient(root)
    plot_win.protocol('WM_DELETE_WINDOW', quit_m)
    plot_win.grab_set()      # the main window is locked until the new window is closed
    plot_win.geometry('1200x700')

    plot_win.title('Plotting window')

    # layout FOR all the main containers
    plot_win.columnconfigure(0, weight=1)
    plot_win.columnconfigure(1, weight=0)
    plot_win.rowconfigure(0, weight=1)

    # MAIN frames ------------------------------------------------------------------------------------------------------
    plot_frame = tk.ttk.Frame(plot_win)
    plot_frame.grid(column=0, row=0, sticky='nswe', padx=2, pady=2)  # set the margins between window and content
    plot_frame.columnconfigure(0, weight=1)
    plot_frame.rowconfigure(0, weight=1)
    # plot_frame.grid_propagate(False)      # Turn of auto resize of plot frame

    # PLOT_OPTION both columns
    options_container = tk.ttk.Frame(plot_win)
    options_container.grid(column=1, row=0, sticky='nswe', padx=2, pady=2)
    options_container.rowconfigure(0, weight=1)
    options_container.columnconfigure(0, weight=1)
    settings_tabs = tk.ttk.Notebook(options_container)
    settings_tabs.grid(column=0, row=0, sticky='nswe')
    option_frame = tk.ttk.Frame(settings_tabs)
    settings_tabs.add(option_frame, text='Plot settings')
    title_average_frame = tk.ttk.Frame(settings_tabs, padding=4)
    title_average_frame.columnconfigure(0, weight=1)
    settings_tabs.add(title_average_frame, text='Average')
    option_frame.columnconfigure(0, weight=1)
    option_frame.columnconfigure(1, weight=1)
    option_frame.rowconfigure(0, weight=1)  # weight=0 means no stretching...

    # first column
    plot_option_frame = tk.LabelFrame(option_frame, text='Plot settings I', width=20)
    plot_option_frame.grid(column=0, row=0, sticky='nswe', padx=2, pady=2)
    # plot_option_frame.columnconfigure(0, weight=1)
    # plot_option_frame.rowconfigure(0, weight=0)  # weight=0 means no stretching...

    # second column
    settings_ii = tk.LabelFrame(option_frame, text='Plot settings II')
    settings_ii.grid(column=1, row=0, sticky='nswe', padx=2, pady=2)
    settings_ii.columnconfigure(0, weight=1)
    settings_ii.rowconfigure(0, weight=1)
    settings_ii_scroll = ScrolledFrame(settings_ii, canvaswidth=300, canvasheight=400)
    settings_ii_scroll.grid(column=0, row=0, sticky='nswe')
    plot_option_frame2 = settings_ii_scroll.interior
    plot_option_frame2.columnconfigure(0, weight=1)
    # plot_option_frame2.columnconfigure(0, weight=1)
    # plot_option_frame2.rowconfigure(0, weight=0)  # weight=0 means no stretching...

    # new row - unused
    # bottom_opt_frame = tk.LabelFrame(option_frame)
    # bottom_opt_frame.grid(column=0, columnspan=2, row=1)

    # Canvas definition     # TODO try to define this only in plot core
    config_mod.fig_id = Figure()
    config_mod.ax = config_mod.fig_id.add_subplot()

    config_mod.canvas_id = FigureCanvasTkAgg(config_mod.fig_id, plot_frame)  # add Figure to canvas from plot function
    config_mod.canvas_id.get_tk_widget().grid(column=0, row=0, sticky='nswe')

    # Toolbar for plot
    toolbar_frame = tk.ttk.Frame(plot_frame)
    toolbar_frame.grid(column=0, row=1, sticky='nswe')
    toolbar = toolbar_mod.SyncedNavigationToolbar(
        config_mod.canvas_id, toolbar_frame, on_view_changed=lambda: capture_toolbar_limits())
    toolbar.update()

    # white background in plot on Mac
    matplotlib.rcParams['axes.facecolor'] = 'white'     # set only the background color of the plot
    # matplotlib.style.use('classic')   # set the style of the plot - global setting

    # save values from widgets into dictionary
    def plot_variables(save=False):

        try:
            average_window = moving_average_mod.validate_window(average_window_var.get())
        except ValueError as exc:
            average_window_var.set(str(config_mod.plot_settings.get('moving_average_window', 5)))
            tk.messagebox.showerror('Moving average', str(exc), parent=window_mod.dialog_parent(plot_win))
            return False

        if title_controls is not None:
            title_controls.set_ratio(ratio_sel.get() != 'no ratio')
            title_controls.apply(config_mod.plot_settings)

        config_mod.plot_settings["ratio"] = ratio_sel.get()
        config_mod.plot_settings["ratio_reference_line"] = ratio_reference_line_var.get()
        config_mod.plot_settings["data_var"] = data_var.get()
        config_mod.plot_settings["leg_pos"] = legend_pos.get()
        config_mod.plot_settings["leg_size"] = leg_var.get()
        config_mod.plot_settings["x_scale"] = x_axis_var.get()
        config_mod.plot_settings["y_scale"] = y_axis_var.get()
        config_mod.plot_settings["y2_scale"] = y2_axis_var.get()
        config_mod.plot_settings["grid_switch"] = grid_on_var.get()
        config_mod.plot_settings["grid_opt"] = grid_var.get()
        config_mod.plot_settings["grid_ax"] = grid_axis_var.get()
        config_mod.plot_settings["ax_label_size"] = axis_var.get()
        config_mod.plot_settings["tics_size"] = ticks_var.get()
        config_mod.plot_settings["xs_switch"] = xs_var.get()
        
        config_mod.plot_settings["error_bar"] = error_var.get()
        config_mod.plot_settings["first_bin"] = bin_var.get()
        config_mod.plot_settings["latex"] = latex_var.get()
        
        # limits - convert string "None" to Python None or float
        dialog_parent = window_mod.dialog_parent(plot_win)
        config_mod.plot_settings["x_min"] = convert_none_string(x_min_var.get(), dialog_parent)
        config_mod.plot_settings["x_max"] = convert_none_string(x_max_var.get(), dialog_parent)
        config_mod.plot_settings["y_min"] = convert_none_string(y_min_var.get(), dialog_parent)
        config_mod.plot_settings["y_max"] = convert_none_string(y_max_var.get(), dialog_parent)
        config_mod.plot_settings["y2_min"] = convert_none_string(y2_min_var.get(), dialog_parent)
        config_mod.plot_settings["y2_max"] = convert_none_string(y2_max_var.get(), dialog_parent)
        sync_limit_reset_states()
        
        # config_mod.plot_settings["x_lim"] = xlim_var.get()
        
        # save figure
        config_mod.plot_settings['fig_x_dimension'] = x_fig_var.get()
        config_mod.plot_settings['fig_y_dimension'] = y_fig_var.get()
        config_mod.plot_settings['save_fig'] = save
        config_mod.plot_settings['fig_dpi'] = dpi_var.get()

        # Tally multiplier - handle preset or custom value
        mode = multiplier_mode_var.get()
        if mode == "custom":
            # Use value from entry field
            try:
                config_mod.plot_settings['tally_multiplier'] = float(multiplier_var.get())
            except ValueError:
                config_mod.plot_settings['tally_multiplier'] = 1.0
        elif mode.startswith("preset_"):
            # Use preset value
            preset_key = mode.replace("preset_", "")
            if preset_key in multiplier_presets:
                config_mod.plot_settings['tally_multiplier'] = multiplier_presets[preset_key]["value"]
            else:
                config_mod.plot_settings['tally_multiplier'] = 1.0
        else:  # "default"
            config_mod.plot_settings['tally_multiplier'] = 1.0

        # Line options
        config_mod.plot_settings['line_style_by_file'] = line_style_var.get()
        config_mod.plot_settings['line_width'] = line_width_var.get()
        config_mod.plot_settings['moving_average_mode'] = average_modes[average_mode_var.get()]
        config_mod.plot_settings['moving_average_window'] = average_window

        # save values to the config file
        settings_mod.save_config()
        return True

    def redraw(save=False):
        if plot_variables(save):
            plot_core.plot_to_canvas(tally_to_plot)

    def sync_limit_reset_states():
        for axis, variable in auto_limit_vars.items():
            variable.set(config_mod.plot_settings[axis + '_min'] is None
                         and config_mod.plot_settings[axis + '_max'] is None)

    def visible_axis_limits(axis):
        if axis == 'x':
            return config_mod.ax.get_xlim()
        current = config_mod.ax2 if axis == 'y2' else config_mod.ax
        return current.get_ylim() if current is not None else None

    def capture_toolbar_limits():
        """Keep navigation ranges in controls/settings without triggering a redraw."""
        if updating_widgets:
            return
        for axis, variables in limit_variables.items():
            bounds = visible_axis_limits(axis)
            if bounds is not None:
                for side, variable, value in zip(('min', 'max'), variables, bounds):
                    config_mod.plot_settings[f'{axis}_{side}'] = float(value)
                    variable.set(repr(float(value)))
        sync_limit_reset_states()
        settings_mod.save_config()

    def reset_axis_limits(axis):
        """Return a range to automatic scaling, or freeze its current visible bounds."""
        bounds = (None, None) if auto_limit_vars[axis].get() else visible_axis_limits(axis)
        if bounds is None:
            return
        for variable, value in zip(limit_variables[axis], bounds):
            variable.set('None' if value is None else repr(float(value)))
        if replot_var.get():
            plot_variables()
        else:
            redraw()

    # The first plot is drawn after all controls and callbacks are initialized.

    # region Description: all Tkinter Widgets used for plot settings
    # PLOT OPTION FRAME ------------------------------------------------------------------------------------------------
    row_c = 0

    # SCALE frame ------------------------------------------------------------------------------------------------------
    scale_frame = tk.LabelFrame(plot_option_frame, text='Axis scale')
    scale_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    scale_frame.columnconfigure(0, weight=0)
    scale_frame.columnconfigure(0, weight=0)
    scale_frame.columnconfigure(0, weight=0)
    row_c += 1
    row_f = 0

    x_scale_label = tk.Label(scale_frame, text='X axis:')
    x_scale_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    x_lin_radio = tk.Radiobutton(scale_frame, text='linear', variable=x_axis_var, value='linear', tristatevalue="x")
    x_lin_radio.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    x_log_radio = tk.Radiobutton(scale_frame, text='log', variable=x_axis_var, value='log', tristatevalue="x")
    x_log_radio.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    y_scale_label = tk.Label(scale_frame, text='Y axis:')
    y_scale_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    y_lin_radio = tk.Radiobutton(scale_frame, text='linear', variable=y_axis_var, value='linear', tristatevalue="y")
    y_lin_radio.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    y_log_radio = tk.Radiobutton(scale_frame, text='log', variable=y_axis_var, value='log', tristatevalue="y")
    y_log_radio.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    y2_scale_label = tk.Label(scale_frame, text='Y2 axis:')
    y2_scale_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    y2_lin_radio = tk.Radiobutton(scale_frame, text='linear', variable=y2_axis_var, value='linear', tristatevalue="y2", state='disabled')
    y2_lin_radio.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    y2_log_radio = tk.Radiobutton(scale_frame, text='log', variable=y2_axis_var, value='log', tristatevalue="y2", state='disabled')
    y2_log_radio.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    # DATA input ------------------------------------------------------------------------------------------------
    data_inp_frame = tk.LabelFrame(plot_option_frame, text='Data input')
    data_inp_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    data_inp_frame.columnconfigure(0, weight=1)
    row_c += 1
    row_f = 0

    chk_norm = tk.Checkbutton(data_inp_frame, text='on/off en. normalization', var=data_var)
    chk_norm.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    chk_error = tk.Checkbutton(data_inp_frame, text='show/hide error bars', var=error_var)
    chk_error.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    chk_bin = tk.Checkbutton(data_inp_frame, text='show/hide first bin', var=bin_var)
    chk_bin.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    # plot_window(root, treeview_files, treeview_files.get_checked()
    ratio_menu = tk.ttk.Combobox(data_inp_frame, textvariable=ratio_sel,
                                 values=ratio_options, state='readonly', width=20)
    ratio_menu.grid(column=0, row=row_f, sticky='nwe', padx=2, pady=2)
    row_f += 1

    chk_ratio_reference_line = tk.Checkbutton(
        data_inp_frame,
        text='show ideal ratio (y = 1)',
        var=ratio_reference_line_var,
        state='normal' if ratio_sel.get() != 'no ratio' else 'disabled',
    )
    chk_ratio_reference_line.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    # LEGEND settings --------------------------------------------------------------------------------------------------
    legend_frame = tk.LabelFrame(plot_option_frame, text='Legend settings')
    legend_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    legend_frame.columnconfigure(0, weight=1)
    legend_frame.columnconfigure(1, weight=0)
    row_c += 1
    row_f = 0

    legend_menu = tk.ttk.Combobox(legend_frame, textvariable=legend_pos,
                                  values=legend_options, state='readonly', width=16)
    legend_menu.grid(column=0, columnspan=3, row=row_f, sticky='nwe', padx=2, pady=2)
    leg_spinbox = tk.ttk.Spinbox(legend_frame, from_=5, to=20, textvariable=leg_var, wrap=True, width=4)
    leg_spinbox.grid(column=3, row=row_f, sticky='nwe', padx=2, pady=2)
    row_f += 1

    h_sep3 = tk.ttk.Separator(legend_frame, orient='horizontal')
    h_sep3.grid(column=0, columnspan=4, row=row_f, sticky='nwe', padx=2, pady=2)
    row_f += 1

    button_legend = tk.ttk.Button(legend_frame, text='Legend editor', command=lambda: editor_mod.open_lib(settings_mod.LEGEND_CONFIG_FILE, plot_win, tally_to_plot))
    button_legend.grid(column=0, columnspan=4, row=row_f, sticky='nswe', padx=2, pady=2)
    row_f += 1  

    # FONT size frame --------------------------------------------------------------------------------------------------
    font_size_frame = tk.LabelFrame(plot_option_frame, text='Axis font size')
    font_size_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    row_c += 1
    row_f = 0

    axis_title = tk.Label(font_size_frame, text='Label')
    axis_title.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    axis_spinbox = tk.ttk.Spinbox(font_size_frame, from_=5, to=20, textvariable=axis_var, wrap=True, width=4)
    axis_spinbox.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    axis_title = tk.Label(font_size_frame, text='Tics')
    axis_title.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    ticks_spinbox = tk.ttk.Spinbox(font_size_frame, from_=5, to=20, textvariable=ticks_var, wrap=True, width=4)
    ticks_spinbox.grid(column=3, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    # GRID settings ----------------------------------------------------------------------------------------------------
    grid_frame = tk.LabelFrame(plot_option_frame, text='Grid settings')
    grid_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    grid_frame.columnconfigure(0, weight=1)
    grid_frame.columnconfigure(1, weight=1)
    row_c += 1
    row_f = 0

    grid_chk = tk.Checkbutton(grid_frame, text='show/hide grid', var=grid_on_var, command=lambda: change_state())
    grid_chk.grid(column=0, columnspan=2, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    grid_menu = tk.ttk.Combobox(grid_frame, textvariable=grid_var,
                                values=grid_options, state='readonly', width=9)
    grid_menu.grid(column=0, row=row_f, sticky='nsew', padx=2, pady=2)
    grid_axis_menu = tk.ttk.Combobox(grid_frame, textvariable=grid_axis_var,
                                     values=grid_axis_options, state='readonly', width=9)
    grid_axis_menu.grid(column=1, row=row_f, sticky='nsew', padx=2, pady=2)
    row_f += 1

    # SAVE figure frame ------------------------------------------------------------------------------------------------
    save_frame = tk.LabelFrame(plot_option_frame, text='Save')
    save_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    #save_frame.columnconfigure(0, weight=1)
    row_c += 1
    row_f = 0   

    button_save = tk.ttk.Button(save_frame, text='Save figure', command=lambda: redraw(True))
    button_save.grid(column=0, columnspan=4, row=row_f, sticky='nwse', padx=2, pady=2)
    row_f += 1

    x_size_label = tk.Label(save_frame, text='X (cm)')
    x_size_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    x_size_spinbox = tk.ttk.Spinbox(save_frame, from_=4, to=50, textvariable=x_fig_var , wrap=True, width=5)
    x_size_spinbox.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    y_size_label = tk.Label(save_frame, text='Y (cm)')
    y_size_label.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    y_size_spinbox = tk.ttk.Spinbox(save_frame, from_=4, to=50, textvariable=y_fig_var, wrap=True, width=5)
    y_size_spinbox.grid(column=3, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    dpi_label = tk.Label(save_frame, text='DPI')
    dpi_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    dpi_spinbox = tk.ttk.Spinbox(save_frame, from_=50, to=1000, textvariable=dpi_var , wrap=True, width=5)
    dpi_spinbox.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    chk_latex = tk.Checkbutton(save_frame, text='On/Off LaTeX', var=latex_var, state='disabled')
    chk_latex.grid(column=2, columnspan=2, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    # NEW COLUMN -------------------------------------------------------------------------------------------------------
    # ------------------------------------------------------------------------------------------------------------------
    
    # cross sections frame ---------------------------------------------------------------------------------------------
    row_c = 0
    
    xs_frame = tk.LabelFrame(plot_option_frame2, text='Cross Section')
    xs_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    xs_frame.columnconfigure(0, weight=1)
    row_c += 1
    row_f = 0

    button_xs = tk.ttk.Button(xs_frame, text='Read XS', command=lambda: read_cross_sections())
    button_xs.grid(column=0, columnspan=4, row=row_f, sticky='nswe', padx=2, pady=2)
    row_f += 1

    file_label = tk.Label(xs_frame, text='File name:')
    file_label.grid(column=0, columnspan=4, row=row_f, sticky='wn')
    row_f += 1

    name_label = tk.Label(xs_frame, text=' ')
    name_label.grid(column=0, columnspan=4, row=2, sticky='wn')
    row_f += 1

    h_sep1 = tk.ttk.Separator(xs_frame, orient='horizontal')
    h_sep1.grid(column=0, columnspan=4, row=row_f, sticky='nswe', padx=2, pady=2)
    row_f += 1

    chk_xs = tk.Checkbutton(xs_frame, text='show/hide XS Y axis', var=xs_var, state="disabled", command=lambda: change_state3())
    chk_xs.grid(column=0, columnspan=4, row=row_f, sticky='nsw', padx=2, pady=2)
    row_f += 1

    # config (editor) --------------------------------------------------------------------------------------------
    config_frame = tk.LabelFrame(plot_option_frame2, text='Settings')
    config_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    config_frame.columnconfigure(0, weight=1)
    row_c += 1
    row_f = 0   

    button_settings = tk.ttk.Button(
        config_frame,
        text='Settings editor',
        command=lambda: editor_mod.open_lib(
            settings_mod.CONFIG_FILE, plot_win, tally_to_plot, on_save=reload_config
        ),
    )
    button_settings.grid(column=0, columnspan=4, row=row_f, sticky='nswe', padx=2, pady=2)
    row_f += 1

    button_reload = tk.ttk.Button(config_frame, text='Reload settings', command=lambda: reload_config())
    button_reload.grid(column=0, columnspan=4, row=row_f, sticky='nswe', padx=2, pady=2)
    row_f += 1

    # LIMITS frame --------------------------------------------------------------------------------------------
    limits_frame = tk.LabelFrame(plot_option_frame2, text='Axes limits')
    limits_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    limits_frame.columnconfigure(0, weight=1)
    row_c += 1
    row_f = 0   

    limits1_label = tk.Label(limits_frame, text='Usage:')
    limits1_label.grid(column=0, columnspan=5, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    limits2_label = tk.Label(limits_frame, text='None / Auto = reset range')
    limits2_label.grid(column=0, columnspan=5, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1
    
    limits3_label = tk.Label(limits_frame, text='apply: active cursor + hit Enter')
    limits3_label.grid(column=0, columnspan=5, row=row_f, sticky='nw', padx=2, pady=2)
    row_f += 1

    h_sep_5 = tk.ttk.Separator(limits_frame, orient='horizontal')
    h_sep_5.grid(column=0, columnspan=5, row=row_f, sticky='nswe', padx=2, pady=2)
    row_f += 1

    x_min_label = tk.Label(limits_frame, text='X min')
    x_min_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    x_min_entry = tk.Entry(limits_frame, width=6, textvariable=x_min_var)
    x_min_entry.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    x_min_entry.bind('<Return>', lambda event: redraw())
    x_min_entry.bind('<FocusOut>', lambda event: plot_variables())
    x_max_label = tk.Label(limits_frame, text='X max')
    x_max_label.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    x_max_entry = tk.Entry(limits_frame, width=6, textvariable=x_max_var)
    x_max_entry.grid(column=3, row=row_f, sticky='nw', padx=2, pady=2)
    x_max_entry.bind('<Return>', lambda event: redraw())
    x_max_entry.bind('<FocusOut>', lambda event: plot_variables())
    auto_x = tk.ttk.Checkbutton(limits_frame, text='Auto X', variable=auto_limit_vars['x'],
                                command=lambda: reset_axis_limits('x'))
    auto_x.grid(column=4, row=row_f, sticky='w', padx=2)
    row_f += 1

    y_min_label = tk.Label(limits_frame, text='Y min')
    y_min_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    y_min_entry = tk.Entry(limits_frame, width=6, textvariable=y_min_var)
    y_min_entry.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    y_min_entry.bind('<Return>', lambda event: redraw())
    y_min_entry.bind('<FocusOut>', lambda event: plot_variables())
    y_max_label = tk.Label(limits_frame, text='Y max')
    y_max_label.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    y_max_entry = tk.Entry(limits_frame, width=6, textvariable=y_max_var)
    y_max_entry.bind('<Return>', lambda event: redraw())
    y_max_entry.bind('<FocusOut>', lambda event: plot_variables())
    y_max_entry.grid(column=3, row=row_f, sticky='nw', padx=2, pady=2)
    auto_y = tk.ttk.Checkbutton(limits_frame, text='Auto Y', variable=auto_limit_vars['y'],
                                command=lambda: reset_axis_limits('y'))
    auto_y.grid(column=4, row=row_f, sticky='w', padx=2)
    row_f += 1

    xs_min_label = tk.Label(limits_frame, text='Y2 min')
    xs_min_label.grid(column=0, row=row_f, sticky='nw', padx=2, pady=2)
    xs_min_entry = tk.Entry(limits_frame, width=6, textvariable=y2_min_var, state='disabled')
    xs_min_entry.grid(column=1, row=row_f, sticky='nw', padx=2, pady=2)
    xs_min_entry.bind('<Return>', lambda event: redraw())
    xs_min_entry.bind('<FocusOut>', lambda event: plot_variables())
    xs_max_label = tk.Label(limits_frame, text='Y2 max')
    xs_max_label.grid(column=2, row=row_f, sticky='nw', padx=2, pady=2)
    xs_max_entry = tk.Entry(limits_frame, width=6, textvariable=y2_max_var, state='disabled')
    xs_max_entry.grid(column=3, row=row_f, sticky='nw', padx=2, pady=2)
    xs_max_entry.bind('<Return>', lambda event: redraw())
    xs_max_entry.bind('<FocusOut>', lambda event: plot_variables())
    auto_y2 = tk.ttk.Checkbutton(limits_frame, text='Auto Y2', variable=auto_limit_vars['y2'],
                                 command=lambda: reset_axis_limits('y2'), state='disabled')
    auto_y2.grid(column=4, row=row_f, sticky='w', padx=2)
    row_f += 1

    # tally multiplier frame -----------------------------------------------------------------------------------
    multiplier_frame = tk.LabelFrame(plot_option_frame2, text='Tally multiplier')
    multiplier_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    multiplier_frame.columnconfigure(0, weight=1)
    row_c += 1
    row_f = 0

    def on_multiplier_preset_change(*args):
        """Update entry field when preset is selected."""
        mode = multiplier_mode_var.get()
        modes = [value for label, value in preset_options]
        multiplier_preset_menu.current(modes.index(mode) if mode in modes else len(modes) - 1)
        if mode == "custom":
            multiplier_entry['state'] = 'normal'
        elif mode.startswith("preset_"):
            preset_key = mode.replace("preset_", "")
            if preset_key in multiplier_presets:
                multiplier_var.set(str(multiplier_presets[preset_key]["value"]))
                multiplier_entry['state'] = 'disabled'
        else:  # "default"
            multiplier_var.set("1.0")
            multiplier_entry['state'] = 'disabled'
    
    multiplier_mode_var.trace_add('write', on_multiplier_preset_change)

    # Build preset menu options - Default first, then presets, then custom
    preset_options = [("Default (1.0)", "default")]
    for key, data in multiplier_presets.items():
        preset_options.append((data["description"], f"preset_{key}"))
    preset_options.append(("Custom value", "custom"))
    
    multiplier_preset_menu = tk.ttk.Combobox(multiplier_frame, state='readonly', width=20,
                                            values=[label for label, value in preset_options])
    multiplier_preset_menu.grid(column=0, row=row_f, sticky='ew', padx=2, pady=2)
    multiplier_preset_menu.bind('<<ComboboxSelected>>', lambda event:
                               multiplier_mode_var.set(preset_options[multiplier_preset_menu.current()][1]))
    row_f += 1

    # label with description and entry for multiplier value, default value is 1.0
    # this value is used to multiply the tally values before plotting
    multiplier_entry = tk.ttk.Entry(multiplier_frame, width=20, textvariable=multiplier_var, justify="right", state='disabled')
    multiplier_entry.grid(column=0, row=row_f, sticky='ew', padx=2, pady=2)

    def apply_multiplier_edit(event=None):
        if not updating_widgets and multiplier_mode_var.get() == 'custom':
            if replot_var.get():
                plot_variables()
            else:
                redraw()

    multiplier_entry.bind('<Return>', apply_multiplier_edit)
    multiplier_entry.bind('<FocusOut>', apply_multiplier_edit)
    row_f += 1
    tk.ttk.Button(multiplier_frame, text='Presets editor', command=lambda: editor_mod.open_lib(
        settings_mod.MULTIPLIERS_FILE, plot_win, tally_to_plot, on_save=reload_multiplier_presets)
    ).grid(column=0, row=row_f, sticky='ew', padx=2, pady=2)

    def apply_curve_factors(factors):
        previous = config_mod.plot_settings.get('curve_multipliers', {})
        try:
            if not plot_variables():
                return False
            config_mod.plot_settings['curve_multipliers'] = {**previous, **factors}
            settings_mod.save_config()
        except OSError as exc:
            config_mod.plot_settings['curve_multipliers'] = previous
            logging.getLogger(__name__).exception('Could not save curve factors')
            tk.messagebox.showerror('Curve scaling save failed', str(exc),
                                    parent=window_mod.dialog_parent(plot_win))
            return False
        if not replot_var.get():
            plot_core.plot_to_canvas(tally_to_plot)
        return True

    def open_curve_scaling():
        curve_scaling_dialog.CurveScalingDialog(
            plot_win, {key: config_mod.tallies[key].legend_name for key in tally_to_plot},
            config_mod.plot_settings.get('curve_multipliers', {}), ratio_sel.get(),
            apply_curve_factors)

    row_f += 1
    tk.ttk.Button(multiplier_frame, text='Curve scaling…', command=open_curve_scaling).grid(
        column=0, row=row_f, sticky='ew', padx=2, pady=2)

    # Line options frame -----------------------------------------------------------------------------------------------
    line_options_frame = tk.LabelFrame(plot_option_frame2, text='Line options')
    line_options_frame.grid(column=0, row=row_c, sticky='nswe', padx=2, pady=2)
    line_options_frame.columnconfigure(0, weight=1)
    row_c += 1
    row_f = 0

    # Checkbox for unique line style based on filename
    chk_line_style = tk.Checkbutton(line_options_frame, text='Unique linestyle by file', var=line_style_var)
    chk_line_style.grid(column=0, columnspan=2, row=row_f, sticky='w', padx=2, pady=2)
    row_f += 1

    # Line width spinbox on same row as label
    line_width_label = tk.Label(line_options_frame, text='Line width:')
    line_width_label.grid(column=0, row=row_f, sticky='w', padx=2, pady=2)
    
    line_width_spinbox = tk.ttk.Spinbox(line_options_frame, from_=0.1, to=5.0, increment=0.1, textvariable=line_width_var, wrap=True, width=6)
    line_width_spinbox.grid(column=1, row=row_f, sticky='w', padx=2, pady=2)
    line_width_spinbox.bind('<Return>', lambda event: redraw())
    row_f += 1

    # ------------------------------------------------------------------------------------------------------------------
    # replot frame -----------------------------------------------------------------------------------------------------
    replot_frame = tk.LabelFrame(options_container, text='Replot')
    replot_frame.grid(column=0, row=1, sticky='swe', padx=2, pady=2)
    replot_frame.columnconfigure(0, weight=1)
    replot_frame.columnconfigure(1, weight=1)

    chk_replot = tk.Checkbutton(replot_frame, text='disable instant changes', var=replot_var, command=lambda: turn_off_replot())
    chk_replot.grid(column=0, row=0, sticky='swe', padx=2, pady=2)

    button_replot = tk.ttk.Button(replot_frame, text='Replot', command=redraw, state='disabled')
    button_replot.grid(column=0, row=1, sticky='swen', padx=2, pady=2)
    
    button_quit = tk.ttk.Button(replot_frame, width=24, text='Quit', command=lambda: quit_m())
    button_quit.grid(column=1, row=0, rowspan=2, sticky='swen', padx=2, pady=2)
    
    # endregion all tkinter widgets for

    # FUNCTIONS conected to MAIN function ------------------------------------------------------------------------------

    # call replot when Option Menu is changed
    def my_callback(*args):
        if updating_widgets:
            return
        change_ratio_reference_line_state()
        redraw()

    def title_changed():
        if not updating_widgets and not replot_var.get():
            my_callback()

    def reload_title_presets():
        nonlocal axis_title_presets
        title_controls.apply(config_mod.plot_settings)
        axis_title_presets = settings_mod.get_axis_title_presets()
        title_controls.sync(config_mod.plot_settings, axis_title_presets)
        title_controls.apply(config_mod.plot_settings)
        if settings_mod.last_axis_titles_error:
            tk.messagebox.showerror('Title presets reload failed',
                                    settings_mod.last_axis_titles_error,
                                    parent=window_mod.dialog_parent(plot_win))
            return False
        plot_core.plot_to_canvas(tally_to_plot)
        return True

    def refresh_multiplier_options():
        nonlocal preset_options
        preset_options = [('Default (1.0)', 'default')]
        preset_options += [(entry['description'], 'preset_' + name)
                           for name, entry in multiplier_presets.items()]
        preset_options.append(('Custom value', 'custom'))
        multiplier_preset_menu.configure(values=[label for label, value in preset_options])

    def reload_multiplier_presets():
        nonlocal multiplier_presets, updating_widgets
        loaded = settings_mod.get_multiplier_presets()
        if settings_mod.last_multiplier_error:
            tk.messagebox.showerror('Multiplier presets reload failed', settings_mod.last_multiplier_error,
                                    parent=window_mod.dialog_parent(plot_win))
            return False
        mode = multiplier_mode_var.get()
        if mode.startswith('preset_') and mode[7:] not in loaded:
            mode = 'custom'
        multiplier_presets = loaded
        updating_widgets = True
        try:
            refresh_multiplier_options()
            multiplier_mode_var.set(mode)
        finally:
            updating_widgets = False
        if replot_var.get():
            return plot_variables()
        redraw()
        return True

    title_controls = axis_titles_mod.AxisTitleControls(
        plot_option_frame2, config_mod.plot_settings, axis_title_presets,
        on_change=title_changed,
        on_edit=lambda: editor_mod.open_lib(
            settings_mod.AXIS_TITLES_FILE, plot_win, tally_to_plot,
            on_save=reload_title_presets),
    )
    title_controls.grid(column=0, row=row_c, sticky='new', padx=2, pady=2)
    ratio_sel.trace_add('write', lambda *_: title_controls.set_ratio(ratio_sel.get() != 'no ratio'))

    average_frame = tk.ttk.LabelFrame(title_average_frame, text='Curve display', padding=6)
    average_frame.grid(column=0, row=0, sticky='new', padx=2, pady=6)
    average_menu = tk.ttk.Combobox(average_frame, state='readonly',
                                 textvariable=average_mode_var, values=list(average_modes))
    average_menu.grid(column=0, columnspan=2, row=0, sticky='ew')
    tk.ttk.Label(average_frame, text='Window (odd number of bins):').grid(column=0, row=1, sticky='w')
    average_spinbox = tk.ttk.Spinbox(average_frame, from_=1, to=999, increment=2,
                                    textvariable=average_window_var, width=7,
                                    command=lambda: apply_average_window())
    average_spinbox.grid(column=1, row=1, sticky='w', padx=5, pady=5)
    tk.ttk.Label(average_frame, text='Centered average; shorter windows at edges.\n'
                 'Average only hides original curves and error bars.\n'
                 'Applies to tally values, including ratios.\n'
                 'Cross-section curves are not averaged.', justify='left').grid(
                     column=0, columnspan=2, row=2, sticky='w')

    def apply_average_window(event=None):
        if not updating_widgets:
            if replot_var.get():
                plot_variables()
            else:
                redraw()

    average_spinbox.bind('<Return>', apply_average_window)
    average_spinbox.bind('<FocusOut>', apply_average_window)

    def update_average_controls(*args):
        mode = average_modes[average_mode_var.get()]
        average_spinbox.configure(state='disabled' if mode == 'original' else 'normal')
        chk_error.configure(state='disabled' if mode == 'average' else 'normal')

    # Widget state must follow the selection even when automatic plotting is off.
    average_mode_var.trace_add('write', update_average_controls)
    update_average_controls()

    replot_trace_vars = (
        legend_pos, ratio_sel, x_axis_var, y_axis_var, y2_axis_var, data_var,
        axis_var, leg_var, grid_on_var, grid_var, grid_axis_var, ticks_var,
        xs_var, error_var, bin_var, line_style_var,
        line_width_var, multiplier_mode_var, ratio_reference_line_var, average_mode_var,
    )
    replot_trace_handles = []

    def enable_replot_traces():
        add_write_traces(replot_trace_vars, my_callback, replot_trace_handles)

    def disable_replot_traces():
        remove_write_traces(replot_trace_handles)

    # turn on-off online replot
    def turn_off_replot():
        if replot_var.get() is True:
            button_replot['state'] = 'normal'
            disable_replot_traces()
        else:
            button_replot['state'] = 'disabled'
            enable_replot_traces()


    # enable/disable grid settings
    def change_state():
        if grid_on_var.get():
            grid_menu['state'] = 'readonly'
            grid_axis_menu['state'] = 'readonly'
        else:
            grid_menu['state'] = 'disabled'
            grid_axis_menu['state'] = 'disabled'


    # enable/disable XS checkbox if XS data are available
    def read_cross_sections():
        if read_mod.read_xs(name_label):
            change_state2()
            change_state3()
            if replot_var.get():
                plot_variables()
            else:
                redraw()

    def restore_cross_sections():
        """Restore data as well as the visibility flag when loading settings."""
        settings = config_mod.plot_settings
        path = Path(settings['xs_dir_path'])
        curves = {}
        if settings['xs_switch'] or path.is_file():
            try:
                curves = read_mod.load_xs_file(path)
            except (OSError, ValueError) as exc:
                logging.getLogger(__name__).warning('Could not restore cross sections from %s: %s', path, exc)
                if settings['xs_switch']:
                    tk.messagebox.showerror(
                        'Cross-section load failed',
                        f'Could not restore the saved XS file {path}:\n{exc}\n\n'
                        'Use Read XS to select a cross-section file.',
                        parent=window_mod.dialog_parent(plot_win),
                    )
                settings['xs_switch'] = False
        config_mod.xs_data.clear()
        config_mod.xs_data.update(curves)
        name_label['text'] = path.name if curves else ' '

    def change_state2():
        if len(config_mod.xs_data.keys()) > 0:
            chk_xs['state'] = 'normal'
        else:
            chk_xs['state'] = 'disabled'
    
    # enable/disable widgets connected to XS data based on
    def change_state3():
        if xs_var.get() and config_mod.xs_data:
            # active y2 scale, y2 limits
            y2_lin_radio['state'] = 'normal'
            y2_log_radio['state'] = 'normal'
            xs_min_entry['state'] = 'normal'
            xs_max_entry['state'] = 'normal'
            auto_y2.configure(state='normal')
        else:
            y2_lin_radio['state'] = 'disabled'
            y2_log_radio['state'] = 'disabled'
            xs_min_entry['state'] = 'disabled'
            xs_max_entry['state'] = 'disabled'
            auto_y2.configure(state='disabled')

    def change_ratio_reference_line_state():
        if ratio_sel.get() == 'no ratio':
            chk_ratio_reference_line['state'] = 'disabled'
        else:
            chk_ratio_reference_line['state'] = 'normal'

    def sync_widgets_from_config(*, restore_saved_xs=True):
        """Copy loaded settings into all controls without triggering a save/replot."""
        nonlocal updating_widgets
        settings = config_mod.plot_settings
        if restore_saved_xs:
            restore_cross_sections()
        else:
            config_mod.xs_data.clear()
            settings['xs_switch'] = False
            name_label['text'] = ' '
        ratio = settings['ratio'] if settings['ratio'] in ratio_options else 'no ratio'
        settings['ratio'] = ratio
        multiplier = float(settings['tally_multiplier'])
        multiplier_mode = 'custom'
        if multiplier == 1.0:
            multiplier_mode = 'default'
        else:
            for preset_key, preset_data in multiplier_presets.items():
                if float(preset_data['value']) == multiplier:
                    multiplier_mode = f'preset_{preset_key}'
                    break

        direct_values = (
            (legend_pos, settings['leg_pos']),
            (ratio_sel, ratio),
            (ratio_reference_line_var, settings['ratio_reference_line']),
            (x_axis_var, settings['x_scale']),
            (y_axis_var, settings['y_scale']),
            (y2_axis_var, settings['y2_scale']),
            (data_var, settings['data_var']),
            (axis_var, str(settings['ax_label_size'])),
            (leg_var, str(settings['leg_size'])),
            (ticks_var, str(settings['tics_size'])),
            (grid_on_var, settings['grid_switch']),
            (grid_var, settings['grid_opt']),
            (grid_axis_var, settings['grid_ax']),
            (xs_var, settings['xs_switch']),
            (error_var, settings['error_bar']),
            (bin_var, settings['first_bin']),
            (line_style_var, settings['line_style_by_file']),
            (line_width_var, settings['line_width']),
            (x_fig_var, settings['fig_x_dimension']),
            (y_fig_var, settings['fig_y_dimension']),
            (dpi_var, settings['fig_dpi']),
            (latex_var, settings['latex']),
            (multiplier_var, str(multiplier)),
            (multiplier_mode_var, multiplier_mode),
            (average_mode_var, average_labels[settings['moving_average_mode']]),
            (average_window_var, str(settings['moving_average_window'])),
        )
        limit_values = (
            (x_min_var, settings['x_min']), (x_max_var, settings['x_max']),
            (y_min_var, settings['y_min']), (y_max_var, settings['y_max']),
            (y2_min_var, settings['y2_min']), (y2_max_var, settings['y2_max']),
        )

        updating_widgets = True
        try:
            for variable, value in direct_values:
                variable.set(value)
            for variable, value in limit_values:
                variable.set('None' if value is None else str(value))
            title_controls.sync(settings, axis_title_presets)
            title_controls.apply(settings)
            sync_limit_reset_states()
        finally:
            updating_widgets = False

        change_state()
        change_state2()
        change_state3()
        change_ratio_reference_line_state()

    def reload_config():
        """Reload config.toml, synchronize controls, and redraw the current plot."""
        nonlocal axis_title_presets, multiplier_presets
        if not settings_mod.read_config(settings_mod.CONFIG_FILE):
            tk.messagebox.showerror(
                title='Config reload failed',
                message=settings_mod.last_config_error or 'The configuration could not be loaded.',
                parent=window_mod.dialog_parent(plot_win),
            )
            return False
        axis_title_presets = settings_mod.get_axis_title_presets()
        multiplier_presets = settings_mod.get_multiplier_presets()
        refresh_multiplier_options()
        sync_widgets_from_config()
        try:
            plot_core.plot_to_canvas(tally_to_plot)
        except Exception as exc:
            tk.messagebox.showerror(
                title='Config reload failed',
                message=f'The configuration was loaded, but the plot could not be updated: {exc}',
                parent=window_mod.dialog_parent(plot_win),
            )
            return False
        if settings_mod.last_axis_titles_error:
            tk.messagebox.showerror('Title presets reload failed',
                                    settings_mod.last_axis_titles_error,
                                    parent=window_mod.dialog_parent(plot_win))
            return False
        if settings_mod.last_multiplier_error:
            tk.messagebox.showerror('Multiplier presets reload failed', settings_mod.last_multiplier_error,
                                    parent=window_mod.dialog_parent(plot_win))
            return False
        return True

    # Install automatic replot callbacks only after every callback they can
    # reach has been defined. This keeps all button commands valid even if a
    # future trace setup error occurs.
    sync_widgets_from_config(restore_saved_xs=use_saved_config)
    plot_variables()
    plot_core.plot_to_canvas(tally_to_plot)
    if settings_mod.last_axis_titles_error:
        tk.messagebox.showerror('Title presets load failed', settings_mod.last_axis_titles_error,
                                parent=plot_win)
    if settings_mod.last_multiplier_error:
        tk.messagebox.showerror('Multiplier presets load failed', settings_mod.last_multiplier_error,
                                parent=plot_win)
    enable_replot_traces()

