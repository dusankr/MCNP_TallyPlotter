"""Qt controls for editing one plot's settings."""

from copy import deepcopy
from math import isfinite

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from modules.moving_average_mod import validate_window
from tallyplotter.io.plot_settings import ENUM_SETTINGS


class AxisScaleChoice(QWidget):
    """An exclusive Linear/Log choice with both options visible."""

    changed = Signal()

    def __init__(self, key: str, label: str) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.buttons = QButtonGroup(self)
        for button_id, text in enumerate(('Linear', 'Log')):
            button = QRadioButton(text, self)
            button.setObjectName(f'{key}_{text.lower()}')
            button.setAccessibleName(f'{label}, {text}')
            self.buttons.addButton(button, button_id)
            layout.addWidget(button)
        layout.addStretch()
        self.buttons.button(0).setChecked(True)
        self.buttons.buttonToggled.connect(self._on_toggled)

    def _on_toggled(self, _button: QRadioButton, checked: bool) -> None:
        if checked:
            self.changed.emit()

    def value(self) -> str:
        """Return the selected Matplotlib scale."""
        return 'log' if self.buttons.checkedId() == 1 else 'linear'

    def set_value(self, value: str) -> None:
        """Select a scale from plot preferences."""
        self.buttons.button(int(value == 'log')).setChecked(True)


class PlotControls(QTabWidget):
    """Group plot settings and keep axis navigation in sync."""

    changed = Signal()
    EDITABLE_NUMBERS = {
        'line_width', 'tally_multiplier', 'ax_label_size', 'tics_size', 'leg_size',
        'fig_title_size', 'fig_x_dimension', 'fig_y_dimension', 'fig_dpi', 'moving_average_window',
    }
    INTEGER_NUMBERS = {'ax_label_size', 'tics_size', 'leg_size', 'fig_title_size'}
    TITLES = ('x_title', 'y_title', 'y_ratio_title', 'y2_title')

    def __init__(self, tally_ids, parent=None):
        super().__init__(parent)
        self._syncing = True
        self.fields = {}
        self.forms = {}
        self.title_presets = {}
        self.multiplier_presets = {}

        main = self._tab('Plot')
        data = self._tab('Data')
        appearance = self._tab('Appearance')
        xs = self._tab('XS')
        export = self._tab('Export')

        form = self._group(main, 'Axis scale')
        for axis in ('x', 'y', 'y2'):
            key, label = f'{axis}_scale', f'{axis.upper()} axis'
            self.fields[key] = scale = AxisScaleChoice(key, label)
            form.addRow(label, scale)
            scale.changed.connect(self._changed)

        form = self._group(appearance, 'Axis and plot titles')
        for key, label in zip(self.TITLES, ('X', 'Y', 'Ratio Y', 'XS Y')):
            self.choice(form, key + '_preset', label, [])
            self.entry(form, key, '')
            self.fields[key].setAccessibleName(f'{label} title text')
        self.check(form, 'fig_title_switch', 'Show plot title')
        self.entry(form, 'fig_title', 'Title')
        self.entry(form, 'fig_title_size', 'Font size')

        form = self._group(appearance, 'Legend')
        self.choice(form, 'leg_pos', 'Position', [
            (value, value) for value in sorted(ENUM_SETTINGS['leg_pos'])
        ])
        self.entry(form, 'leg_size', 'Font size')

        form = self._group(appearance, 'Axis fonts')
        self.entry(form, 'ax_label_size', 'Label size')
        self.entry(form, 'tics_size', 'Tick size')

        form = self._group(appearance, 'Grid')
        self.check(form, 'grid_switch', 'Show grid')
        for key, label in (('grid_opt', 'Ticks'), ('grid_ax', 'Axes')):
            self.choice(form, key, label, [(value, value) for value in sorted(ENUM_SETTINGS[key])])

        form = self._group(export, 'Save figure')
        dimensions = QHBoxLayout()
        for key, label in (('fig_x_dimension', 'W'), ('fig_y_dimension', 'H')):
            field = self._text_entry(key)
            field.setAccessibleName('Width (cm)' if label == 'W' else 'Height (cm)')
            field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            field.setMinimumWidth(36)
            dimensions.addWidget(QLabel(label))
            dimensions.addWidget(field, 1)
        form.addRow('Size (cm)', dimensions)
        self.entry(form, 'fig_dpi', 'DPI')

        self._group(xs, 'Cross sections')

        form = self._group(main, 'Axis limits')
        limits = QGridLayout()
        limits.setContentsMargins(0, 0, 0, 0)
        limits.setHorizontalSpacing(4)
        limits.addWidget(QLabel('Min'), 0, 1)
        limits.addWidget(QLabel('Max'), 0, 2)
        limits.setColumnStretch(1, 1)
        limits.setColumnStretch(2, 1)
        for row, axis in enumerate(('x', 'y', 'y2'), start=1):
            label = axis.upper()
            limits.addWidget(QLabel(label), row, 0)
            for column, edge in ((1, 'min'), (2, 'max')):
                entry = self._text_entry(f'{axis}_{edge}')
                entry.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                entry.setMinimumWidth(38)
                entry.setAccessibleName(f'{label} {edge}')
                entry.setPlaceholderText('Auto')
                entry.setToolTip('Leave blank for automatic scaling.')
                limits.addWidget(entry, row, column)
            reset = QToolButton()
            reset.setText('Auto')
            reset.setAccessibleName(f'Reset {label} range')
            reset.clicked.connect(lambda checked=False, name=axis: self.reset_range(name))
            limits.addWidget(reset, row, 3)
        form.addRow(limits)

        form = self._group(main, 'Data input')
        self.check(form, 'data_var', 'Normalize per MeV')
        self.check(form, 'error_bar', 'Error bars')
        self.check(form, 'first_bin', 'Show first bin')
        self.check(form, 'xs_switch', 'Show cross sections')
        self.choice(form, 'ratio', '', [('No ratio', 'no ratio')] +
                    [(key, key) for key in tally_ids])
        self.fields['ratio'].setAccessibleName('Ratio reference')
        self.check(form, 'ratio_reference_line', 'Ratio guide (y = 1)')

        form = self._group(data, 'Tally multiplier')
        self.choice(form, 'multiplier_preset', '', [])
        self.fields['multiplier_preset'].setAccessibleName('Multiplier preset')
        self.entry(form, 'tally_multiplier', 'Value')

        form = self._group(appearance, 'Line options')
        self.check(form, 'line_style_by_file', 'Line style by file')
        self.entry(form, 'line_width', 'Line width')

        form = self._group(data, 'Moving average')
        self.choice(form, 'moving_average_mode', 'Display',
                    [('Original only', 'original'), ('Original + average', 'both'),
                     ('Average only', 'average')])
        self.entry(form, 'moving_average_window', 'Window (bins)')
        self.fields['moving_average_window'].setToolTip('Enter an odd number of bins.')
        for column in (main, data, appearance, xs, export):
            column.addStretch()

        auto = QCheckBox('Auto replot', self)
        auto.setChecked(True)
        auto.toggled.connect(self._changed)
        self.fields['Auto replot'] = auto
        self._syncing = False

    def _tab(self, title: str) -> QVBoxLayout:
        scroll = QScrollArea(self)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        body = QWidget()
        stack = QVBoxLayout(body)
        stack.setContentsMargins(4, 4, 4, 4)
        stack.setSpacing(6)
        scroll.setWidget(body)
        self.addTab(scroll, title)
        return stack

    def _group(self, layout: QVBoxLayout, title: str) -> QFormLayout:
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setContentsMargins(6, 6, 6, 6)
        form.setSpacing(4)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addWidget(box)
        self.forms[title] = form
        return form

    def add_action(self, group: str, text: str, callback) -> QPushButton:
        """Place an action alongside the settings it operates on."""
        button = QPushButton(text)
        button.clicked.connect(callback)
        self.forms[group].addRow(button)
        return button

    def check(self, form, key, label):
        widget = QCheckBox(label)
        self.fields[key] = widget
        form.addRow(widget)
        widget.toggled.connect(self._changed)

    def _text_entry(self, key: str) -> QLineEdit:
        widget = QLineEdit()
        widget.setObjectName(key)
        widget.setMinimumWidth(0)
        self.fields[key] = widget
        widget.editingFinished.connect(self._changed)
        return widget

    def entry(self, form, key, label):
        widget = self._text_entry(key)
        if label:
            form.addRow(label, widget)
        else:
            form.addRow(widget)

    def choice(self, form, key, label, items):
        widget = QComboBox()
        widget.setObjectName(key)
        widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        widget.setMinimumContentsLength(6)
        self.fields[key] = widget
        if label:
            form.addRow(label, widget)
        else:
            form.addRow(widget)
        for text, value in items:
            widget.addItem(text, value)
        widget.currentIndexChanged.connect(self._changed)

    def _changed(self):
        if not self._syncing:
            self._update_enabled()
            self.changed.emit()

    def _update_enabled(self):
        mode = self.fields['moving_average_mode'].currentData()
        self.fields['moving_average_window'].setEnabled(mode != 'original')
        self.fields['error_bar'].setEnabled(mode != 'average')
        for key in self.TITLES:
            self.fields[key].setEnabled(self.fields[key + '_preset'].currentData() == 'custom')
        self.fields['tally_multiplier'].setEnabled(self.fields['multiplier_preset'].currentData() == 'custom')

    def show_settings(self, settings: dict, titles: dict, multipliers: dict) -> None:
        """Synchronize controls as a single operation without triggering a redraw."""
        self._syncing = True
        self.title_presets, self.multiplier_presets = titles, multipliers
        try:
            for key in self.TITLES:
                presets = self._presets_for(key)
                entries = [('Auto', 'auto'), ('Custom', 'custom')] + [
                    (entry['description'], f'preset:{name}') for name, entry in presets.items()
                ]
                self._replace_choices(key + '_preset', entries)
            self._replace_choices('multiplier_preset', [('Default (1)', 'default'), ('Custom', 'custom')] + [
                (entry['description'], f'preset:{name}') for name, entry in multipliers.items()
            ])
            current_multiplier = settings['tally_multiplier']
            mode = next((f'preset:{name}' for name, entry in multipliers.items()
                         if entry['value'] == current_multiplier), 'custom')
            self._choose('multiplier_preset', 'default' if current_multiplier == 1 else mode)
            for key, widget in self.fields.items():
                if key not in settings:
                    continue
                value = settings[key]
                if isinstance(widget, QCheckBox):
                    widget.setChecked(value)
                elif isinstance(widget, AxisScaleChoice):
                    widget.set_value(value)
                elif isinstance(widget, QComboBox):
                    if key.endswith('_preset') and widget.findData(value) < 0:
                        value = 'custom'
                    self._choose(key, value)
                else:
                    widget.setText('' if value is None else str(value))
        finally:
            self._syncing = False
        self._update_enabled()

    def _replace_choices(self, key, entries):
        widget = self.fields[key]
        widget.clear()
        for text, value in entries:
            widget.addItem(text, value)

    def _choose(self, key, value):
        widget = self.fields[key]
        widget.setCurrentIndex(max(0, widget.findData(value)))

    def _presets_for(self, key):
        axis = 'y' if key == 'y_ratio_title' else key.split('_')[0]
        return self.title_presets.get(axis, {})

    def settings_from_fields(self, current: dict) -> dict:
        """Return validated settings without mutating the last applied state."""
        settings = deepcopy(current)
        for key, widget in self.fields.items():
            if key not in current:
                continue
            if isinstance(widget, QCheckBox):
                settings[key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                settings[key] = widget.currentData()
            elif isinstance(widget, AxisScaleChoice):
                settings[key] = widget.value()
            elif key in ('tally_multiplier', 'moving_average_window') and not widget.isEnabled():
                continue
            elif key in self.EDITABLE_NUMBERS or key.endswith(('_min', '_max')):
                settings[key] = self._number(key, widget.text().strip())
            else:
                settings[key] = widget.text().strip() or None
        for key in self.TITLES:
            selection = settings[key + '_preset']
            if selection == 'auto':
                settings[key] = None
            elif selection.startswith('preset:'):
                settings[key] = self._presets_for(key)[selection[7:]]['value']
        mode = self.fields['multiplier_preset'].currentData()
        if mode == 'default':
            settings['tally_multiplier'] = 1.0
        elif mode != 'custom':
            settings['tally_multiplier'] = self.multiplier_presets[mode[7:]]['value']
        for axis in ('x', 'y', 'y2'):
            limits = settings[f'{axis}_min'], settings[f'{axis}_max']
            if settings[f'{axis}_scale'] == 'log' and any(v is not None and v <= 0 for v in limits):
                raise ValueError(f'{axis.upper()} limits must be positive on a log scale.')
            if limits[0] is not None and limits[0] == limits[1]:
                raise ValueError(f'{axis.upper()} limits must differ.')
        return settings

    def _number(self, key, text):
        if not text and key.endswith(('_min', '_max')):
            return None
        if key == 'moving_average_window':
            return validate_window(text)
        try:
            value = float(text)
        except ValueError as exc:
            raise ValueError(f'{key.replace("_", " ")} requires a number.') from exc
        if not isfinite(value):
            raise ValueError(f'{key.replace("_", " ")} requires a finite number.')
        if key in self.INTEGER_NUMBERS:
            if not value.is_integer() or value <= 0:
                raise ValueError(f'{key.replace("_", " ")} requires a positive integer.')
            return int(value)
        if key in {'line_width', 'fig_x_dimension', 'fig_y_dimension', 'fig_dpi'} and value <= 0:
            raise ValueError(f'{key.replace("_", " ")} must be positive.')
        return value

    def set_range(self, axis, limits):
        for edge, value in zip(('min', 'max'), limits):
            self.fields[f'{axis}_{edge}'].setText('' if value is None else str(value))

    def reset_range(self, axis):
        self.set_range(axis, (None, None))
        self._changed()
