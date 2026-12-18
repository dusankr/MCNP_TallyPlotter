# MCNP Tally Plotter Qt migration

The Qt migration starts from Tkinter revision `8b7e7be`, which includes editable legends, individual curve scaling, and shared line width for tally and XS curves. Use this revision for comparisons. Phase 1 plotting work is recorded below, and the existing parser and format roadmap follows the migration milestones.

## Phase 1 — Small fixes and plotting features

**Status: Steps 1–3 completed.** The original requirements below are retained as the milestone record; the follow-up replaces the initial average checkbox. The original two-tab layout is retained.

### Step 1: Tkinter guidance, figure saving, and ratio titles

- Adapt `AGENTS.md` from PySide6 to Tkinter/ttk: one `Tk` root, owned `Toplevel` windows, layout managers, explicit dialog parents, controlled grabs, and main-thread-only widget updates.
- Specify Matplotlib’s Tk canvas, TOML configuration, and the existing `unittest` suite. Keep the current project layout; do not require an immediate directory migration.
- Remove the successful-picture-save confirmation. Retain the filename dialog, overwrite protection, and actionable error dialogs.
- Parent save dialogs to the plot window. Review editor ownership and grab restoration on both button-close and window-close paths. Avoid permanent “always on top” settings.
- Treat save cancellation as normal. Restore figure dimensions and clear save state on success, cancellation, and failure.
- Default the ratio Y title to **`Ratio (-)`**, with the existing separate custom ratio title taking precedence. Restore the ordinary Y title when ratio mode ends.

### Step 2: Independent axis-title presets

- Add an **Axis titles** frame with independent X, Y, and secondary-Y controls supporting **Auto**, named presets, and **Custom**.
- Store named presets in `axis_titles.toml`, using named entries with a label value and description, similar to multiplier presets.
- Start with the existing automatic labels as examples. Title presets change labels only.
- During ratio mode, the primary Y control edits the separate ratio title; ordinary Y settings remain preserved.
- Support editing the preset file through the existing editor and reloading external edits through **Reload settings**.
- Preserve existing configuration compatibility. Missing new settings use defaults; invalid preset files retain the last valid presets and report the problem.

### Step 3: Moving-average overlay

- Add a **Moving average** frame with an enable checkbox and odd-number bin-window control. Default: disabled, window size **5**.
- Calculate a centered, equal-weight arithmetic average of adjacent real bins. Use shorter windows at dataset boundaries; exclude the artificial cutoff placeholder.
- Apply it after normalization/multiplier processing, or after ratio calculation in ratio mode. Changing axis limits must not change the computed average.
- Draw a distinguishable overlay in the original curve’s color, with a legend suffix showing its window size. Position values at bin centers.
- Keep original curves and their error bars. Do not assign uncertainty estimates to the overlay.
- Treat zero-denominator ratio bins and nonfinite values as gaps in the overlay; do not smooth across those gaps.
- Persist controls through configuration reload and restart. Include overlays in saved figures; leave source data, merges, and numerical exports unchanged.

### Completed follow-up: display modes and F8 cleanup

- Replaced the average checkbox with **Original only**, **Original + average**, and **Average only**. Average only hides original curves and error bars, preserves the error-bar preference, and uses the normal line styles. Averaging, ratio gaps, and saved figures retain their existing behavior.
- Added `plot.moving_average_mode` (`original`, `both`, `average`). Legacy booleans migrate to `original`/`both`; explicit new modes take precedence and saves write only the new key.
- The four-tab reorganization was reversed at the user's request. The current tabs are **Plot settings** and **Average**. Plot settings retains two columns, with **Axis and plot titles** in its scrollable second column; Average contains the curve-display controls. Replot/quit controls remain below both tabs.
- Removed the disabled F8-specific first-two-row skipping blocks. Imports retain all reported rows; the general first-bin visibility control remains available.
- Regression coverage includes display modes, legacy configuration, restored preferences, the restored two-tab layout, and F8 row retention for single and multiple cells.

## Phase 2 — Qt migration and application boundaries

Adopt the package layout in [AGENTS.md](AGENTS.md#architecture) as each workflow moves. The application owns loaded tallies. Each plot window owns its working settings and view.

**Progress on steps 1 and 2.** At Tkinter revision `8b7e7be`, 83 of 119 tests
passed on Windows. The remaining 36 Tk widget tests skipped because Tcl could
not initialize under the test account. The launcher now opens no window on
import and offers the Qt preview with `--qt`. The preview loads a directory in
a worker thread and plots spectra for checked tally IDs. Both tally IDs and
every stored field matched the baseline on the same synthetic multi-cell output.
The Qt build passed 86 of 122 tests with the same 36 Tk skips. This included
a Qt interaction test and a separate startup and shutdown smoke check using
the native Windows platform plugin. Settings and other workflows will be
added in the following steps.

**Step 3 implemented.** Qt supports directory refresh, numeric sorting,
persistent legend edits, tally values, selected and batch merges, total NPS
normalization, and Excel export. The tests cover editing and merging after
sorting, legend persistence, reload of merged files, and the shared backend
workflow with neither GUI toolkit imported.

**Step 4 implemented in the Qt preview.** The plot window now exposes the Plot
settings and Average tabs, ratios, scaling, XS overlays, axis and toolbar range
controls, presets, and figure export. It owns its settings and figure and saves
preferences explicitly through **Save settings**. Qt and Tkinter use the same
TOML validation and XS reader. Automated checks cover headless rendering,
saved-setting reloads, manual Replot, independent windows, and toolbar export.
The Windows manual checks in step 5 remain open.

1. **Record the baseline.** Run the existing unittest suite at Tkinter revision `8b7e7be` and record the results. Document a separate Python 3.12+ and PySide6 environment for the Qt worktree. Add a guarded launcher and verify that importing it opens no window and that the application starts and closes on Windows.
2. **Load, select, and plot.** Let the Qt window choose a directory, the reader in `io/` return tallies and diagnostics, and `application.py` own the collection. The Qt table exposes checked tally IDs. Pass the selected data and settings to `plotting/`, then draw into the window's axes. Compare keys, bins, values, relative errors, totals, and NPS with the baseline on the same input.
3. **Port main-window workflows.** Move merge calculations into `core/` and persistence into `io/` as the Qt actions are connected. Cover directory refresh, numeric sorting, checkbox selection, zero-value highlighting, editable legends, the values table, selected and batch merges, total NPS normalization, and Excel export. Verify that sorting preserves which tally is edited or merged, edited legends survive restart, and merged output reloads with the expected results.
4. **Port plot workflows.** Keep the Plot settings and Average tabs. Cover axis scales and limits, resets and toolbar navigation, titles, legends, ratios, scaling, averaging, XS overlays, presets, configuration editors, and figure saving. Check all three average modes, undefined ratio bins, scale annotations, XS line widths, saved-config on and off, invalid TOML, external reload, and figure saving after zoom. Open two plots of the same tally and verify that changing one window's range, factor, or average leaves the other plot's values and view intact.
5. **Make Qt the default after parity.** Complete the pre-cutover milestones below before changing the launcher. Update the launcher and user documentation. Retire Tk adapters and shared figure and axes globals once the last caller has migrated. Run the full suite and manually check dialog ownership, keyboard editing, scrolling, toolbar navigation, save cancellation, and shutdown on Windows. Record deliberate behavior differences before merging.

### Pre-cutover milestones in the Qt preview

- **Output discovery and reading.** The shared reader now skips recognizable binary files before decoding and scans text incrementally for numbered tally blocks, including extensionless and merged outputs. The sibling real-output corpus contains 52 spectra. A before/after comparison matched every stored field and ID, including independent cells and surfaces. On one Windows run the process peak working set fell from 137 MiB to 40 MiB. A separate mixed-directory check with three real outputs, a workbook, a binary runtape signature, XDMF and text reproduced nine spectra exactly. The new reader skipped all four unrelated files without errors (0.23 s and 34 MiB versus 0.21 s and 75 MiB in that run). Additional tally formats and the F8 investigation remain separate work.
- **Dialog history.** Qt stores successful work, mesh input, figure, data export, XS and mesh-merge locations in per-user settings. Legacy TOML paths seed new history. Restoring a folder and restoring an XS overlay are independent.
- **HDF5 FMESH.** A dedicated main-window tab and mesh viewer support rectilinear XDMF/HDF5, time-zero slices, mean/error maps, cut profiles, per-energy and combined plots, batch figures, CSV and reloadable additive merges. Regression fixtures exercise the file references, numerical results and viewer. Acceptance still requires comparison with a representative production XDMF/runtape pair. MSHT and arbitrary-time plotting are outside this milestone.
- **Cross-section overlays.** The Qt reader accepts IAEA text, neutron ENDF-6 MF=3 tabulations and continuous-energy neutron ACE. Tests verify known points and selected reaction persistence. Raw ENDF plots represent the supplied tables.
- **Cutover.** The full Windows suite passed all 132 tests with no skips. The normal Qt launcher opened on the spectrum tab, switched to FMESH and closed cleanly on the native Windows plugin. Synthetic HDF5 slices for all three planes and two energies, plus both additive merge arrays, matched the standalone prototype. Keep the Qt launcher opt-in through the real mesh comparison and hands-on Windows acceptance.

### Architecture acceptance checks

- In a fresh Python process, exercise a unittest that loads tallies, merges a selection, exports results, and prepares a ratio with neither Tkinter nor PySide6 imported. Run this independently of GUI tests so earlier imports cannot mask a dependency.
- In a separate rendering test, supply a headless Matplotlib figure and compare spectrum and ratio curve data with expected values.
- Use Qt interaction tests for sorting and selecting the intended tally, saving a legend edit, and applying pending changes with manual Replot.

### Activity panel

**Implemented in the Qt preview.** The main window shows the latest 1,000
lines of timestamped progress, diagnostics, and output paths at the bottom. Both tabs and
their plot windows contribute to the log. Qt queues worker messages to the UI
thread. Clear and Copy are available in the panel, and actionable dialogs
remain available during the triggering workflow.

All 133 tests passed on Windows. Automated checks also exercised plot-panel
scrolling, rectangle zoom and Home, dialog ownership, and save and editor
cancellation using Qt's widget dialogs on the native Windows platform.

## Phase 3 — Parser reliability and format expansion

### Step 6: Output parser review and supported-tally expansion

**TODO — Investigate proper F8 plotting:** use representative F8 outputs and the MCNP manual to establish how special initial bins, energy normalization, and logarithmic axes should be handled. Preserve every reported row while investigating; do not reintroduce automatic first-bin skipping. This requires a separate, reviewed plotting decision after examining real examples.

**Input checkpoint:** review your real multi-cell output example before changing parsing behavior.

- Compare the example with the existing synthetic multi-cell tests and the supplied MCNP manual.
- Replace fixed line offsets with explicit tally/block boundaries and controlled parser states.
- Preserve each independent cell/surface dataset, its values, errors, totals, NPS, and identity. Prevent metadata leaking between blocks.
- Preserve existing merged-output reload compatibility and ordinary plotting behavior.
- Add unsupported energy-binned tally layouts incrementally, using representative fixtures.
- Explicitly exclude **F6, single-value tallies, and special radiography tallies**, as agreed. Report unsupported layouts without misinterpreting them as ordinary spectra.

### Step 7: MCTAL integration

**Design checkpoint:** inspect representative MCTAL files and corresponding output files, then agree on the supported dimensions and tally variants.

- Implement a separate reader behind the common parser-result interface.
- Initially target energy-binned datasets already supported by the output reader.
- Preserve cell/surface identity and other dimensions explicitly; never silently flatten multidimensional data.
- Compare values, uncertainties, bin boundaries, totals, and NPS against equivalent output-file results.
- Integrate loading, table display, plotting, and applicable merge validation through the shared application layer.
- Require a reviewed format/support specification before starting the parser implementation.

### Step 8: Fmesh integration (implemented in the pre-cutover preview)

**Acceptance checkpoint:** compare the implemented viewer and exports with the independent implementation using a representative XDMF file and referenced HDF5 runtape.

- Separate mesh loading and numerical operations from its plotting controls.
- Introduce a dedicated mesh dataset model rather than forcing mesh arrays into the current spectrum model.
- Resolve referenced files relative to the XDMF location where applicable; validate dataset paths, dimensions, and geometry.
- Load requested data slices where the file layout permits, avoiding unnecessary full-runtape reads.
- Integrate a dedicated mesh plot window using the shared settings, activity reporting, and save-dialog conventions.
- Agree on initial geometry, slicing, energy selection, and color-scale controls after reviewing the supplied code. Document this contract before implementation.

The preview now shows FMESH metadata and checkboxes in the catalog. Separate
mean and relative-error tabs have independent color limits, scales, and
colormaps. The viewer shares 2D multiplier presets and uses centimeters for
spatial controls and figure dimensions. The tally model retains the MCNP
HDF5 attributes and raw transformation data. The viewer groups options in
Configuration and Plot settings tabs, and can calculate a mesh-wide bin
summary on demand. A future viewer tab can cover 3D
visualization once representative files and display requirements are available.

**TODO: Older mesh formats.** Add readers for legacy FMESH and TMESH files.
Use representative files to verify the geometry, energy and time bins,
values, errors, and completed history counts before adding them to the catalog.

MCTAL and fmesh can proceed independently once the shared boundaries are established.

## Parser and format validation

- Use real fixtures and regression tests for multiple cells, spacing variations, malformed or truncated blocks, excluded tally types, and merged file round trips.
- Compare new input formats against independently known results before widening support.
