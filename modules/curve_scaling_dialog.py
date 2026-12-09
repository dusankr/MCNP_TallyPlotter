"""Owned table editor for the scale factors of the selected tally curves."""

from collections.abc import Callable, Mapping, Sequence
import tkinter as tk
from tkinter import messagebox, ttk

from modules import window_mod
from modules.curve_scaling_mod import validate_curve_multipliers


class CurveScalingDialog(tk.Toplevel):
    """Edit a draft of listed factors and submit validated changes on Apply."""

    def __init__(self, parent: tk.Misc, labels: Mapping[str, str],
                 factors: Mapping[str, float], reference: str,
                 on_apply: Callable[[dict[str, float]], bool]):
        super().__init__(parent)
        self.title('Curve scaling')
        self.geometry('760x360')
        self.minsize(520, 240)
        self.transient(parent)
        self.previous_grab = window_mod.current_grab(parent)
        self.grab_set()
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.on_apply = on_apply
        self.draft = {key: str(factors.get(key, 1.0)) for key in labels}
        self.editor = None
        self.editing_key = None
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        ttk.Label(self, text='Double-click a factor to edit. Apply saves all factors. '
                  'Only finite values greater than zero are accepted.', wraplength=700).grid(
                      row=0, column=0, columnspan=2, sticky='w', padx=10, pady=8)
        self.table = ttk.Treeview(self, columns=('tally', 'legend', 'role', 'factor'),
                                  show='headings', selectmode='extended')
        for column, heading, width in (
                ('tally', 'Tally ID', 200), ('legend', 'Legend', 260),
                ('role', 'Role', 90), ('factor', 'Factor', 120)):
            self.table.heading(column, text=heading)
            self.table.column(column, width=width, minwidth=60)
        for key, label in labels.items():
            self.table.insert('', 'end', iid=key,
                              values=(key, label, 'Reference' if key == reference else '', self.draft[key]))
        self.table.grid(row=1, column=0, sticky='nsew', padx=(10, 0))
        scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.scroll)
        scrollbar.grid(row=1, column=1, sticky='ns', padx=(0, 10))
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.bind('<Double-1>', self.edit_factor)
        self.table.bind('<MouseWheel>', self.finish_edit, add='+')
        self.table.bind('<Configure>', self.finish_edit, add='+')
        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, columnspan=2, sticky='ew', padx=10, pady=10)
        ttk.Button(buttons, text='Reset selected', command=lambda: self.reset(
            self.table.selection())).pack(side='left')
        ttk.Button(buttons, text='Reset all', command=lambda: self.reset(
            tuple(self.draft))).pack(side='left', padx=5)
        ttk.Button(buttons, text='Close', command=self.close).pack(side='right')
        ttk.Button(buttons, text='Apply', command=self.apply).pack(side='right', padx=5)

    def edit_factor(self, event) -> None:
        """Place a one-line editor over the factor cell under the pointer."""
        self.finish_edit()
        key = self.table.identify_row(event.y)
        if (self.table.identify_region(event.x, event.y) != 'cell'
                or self.table.identify_column(event.x) != '#4' or not key):
            return
        bounds = self.table.bbox(key, 'factor')
        if not bounds:
            return
        self.editing_key = key
        self.editor = ttk.Entry(self.table)
        self.editor.insert(0, self.draft[key])
        self.editor.place(x=bounds[0], y=bounds[1], width=bounds[2], height=bounds[3])
        self.editor.focus_set()
        self.editor.select_range(0, tk.END)
        self.editor.bind('<Return>', self.finish_edit)
        self.editor.bind('<FocusOut>', self.finish_edit)
        self.editor.bind('<Escape>', lambda _event: self.finish_edit(keep=False))

    def finish_edit(self, _event=None, *, keep: bool = True) -> None:
        """Move cell text into the draft without applying it to the plot."""
        if self.editor is None:
            return
        editor, key = self.editor, self.editing_key
        self.editor = None
        self.editing_key = None
        if keep:
            self.draft[key] = editor.get()
            self.table.set(key, 'factor', self.draft[key])
        editor.destroy()

    def scroll(self, *args) -> None:
        """Finish the active cell edit before moving the visible rows."""
        self.finish_edit()
        self.table.yview(*args)

    def reset(self, keys: Sequence[str]) -> None:
        """Reset the specified draft rows to unity."""
        self.finish_edit()
        for key in keys:
            self.draft[key] = '1'
            self.table.set(key, 'factor', '1')

    def apply(self) -> bool:
        """Validate the whole draft before passing any factors to the owner."""
        self.finish_edit()
        try:
            factors = validate_curve_multipliers(self.draft)
        except ValueError as exc:
            messagebox.showerror('Invalid curve factor', str(exc), parent=self)
            return False
        return self.on_apply(factors)

    def close(self) -> None:
        """Discard unapplied edits and restore the owning window's grab."""
        self.finish_edit(keep=False)
        self.grab_release()
        self.destroy()
        if self.previous_grab is not None and self.previous_grab.winfo_exists():
            self.previous_grab.grab_set()
