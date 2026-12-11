# AGENTS.md

## Project Overview

MCNP Tally Plotter is a Python desktop application for inspecting and plotting MCNP tally output. This branch migrates the Tkinter interface to PySide6 (Qt 6 Widgets). Use the existing Tkinter application and its tests as the reference for behavior during the port.

## Technology Stack

- Python 3.12+ and PySide6 Widgets.
- Matplotlib embedded through the QtAgg backend with FigureCanvasQTAgg and NavigationToolbar2QT.
- Existing numerical libraries and TOML files using tomllib and tomli_w.
- MCNP output inputs and existing merged output and Excel exports. Add separate readers when new input formats are approved.
- Standard-library unittest. Use Qt test utilities for widget interactions when needed.

## Architecture

- Keep the current project layout. Introduce modules as workflows are migrated.
- Keep parsing, merge validation, numerical transformations, and file serialization independent of GUI libraries. Pass data, settings, and paths explicitly as these boundaries are extracted.
- Reuse the Tally model and existing calculations. Preserve tally keys, including cell and surface suffixes, and existing configuration and preset formats.
- Let the UI choose files and present errors. Let the renderer draw into supplied Matplotlib figures and axes. Each plot window owns its canvas, toolbar, and view state.

## Coding Conventions

- Follow PEP 8.
- Use descriptive names for variables, functions, and classes.
- Use type hints for public functions and methods.
- Prefer standard Python libraries where practical.
- Use `pathlib` for filesystem operations.
- Use Python logging instead of print statements for diagnostics.
- Write docstrings for public classes and nontrivial functions.
- Avoid unnecessary comments explaining obvious code.
- Prefer straightforward implementations over clever abstractions.
- Preserve existing conventions unless there is a good reason to change them.

## Qt Guidelines

- Create one QApplication inside a guarded entry point. Importing modules must leave the GUI unopened.
- Use QMainWindow, reusable QWidget components, standard Qt Widgets, and programmatic layouts.
- Use QTableView and QAbstractTableModel for the main tally table. Preserve tally identity when sorting, checking rows, or editing legend labels.
- Use signals and slots for user actions. Block widget signals during configuration synchronization, then refresh deliberately. Respect automatic updates and manual Replot.
- Parent dialogs to their owning windows. Handle Apply, Cancel, and window closure consistently.
- Run lengthy file operations in workers. Pass results and errors back through queued signals, update widgets on the GUI thread, and clean up workers during shutdown.

## Error Handling

- Handle expected errors explicitly.
- Do not silently suppress exceptions.
- Provide understandable error messages to users.
- Log technical details useful for debugging.
- Avoid broad `except Exception` blocks unless handling an application boundary.
- Do not hide failures by returning fabricated or placeholder results.

## Testing

- Run the existing unittest suite with the worktree's Python environment, for example `python -m unittest discover -s tests -v`.
- Keep data and numerical tests runnable without a GUI. Port Tk widget tests to Qt as their workflows are migrated.
- Use temporary directories for tests that write configuration or output. Keep regression coverage for invalid inputs and existing file formats.
- Report which tests ran and which Windows interactions were checked manually.

## Working with the Existing Codebase

Before making changes:

1. Inspect relevant files and understand the existing implementation.
2. Reuse existing functions and components where appropriate.
3. Identify potential impacts on other modules.
4. Prefer targeted modifications over unnecessary rewrites.

When implementing changes:

1. Keep changes focused on the requested task.
2. Preserve existing functionality unless a change is explicitly requested.
3. Update affected imports, tests, and documentation.
4. Avoid unrelated refactoring.
5. Do not delete existing functionality without explaining the reason.

## Agent Workflow

- For complex tasks, briefly outline the proposed implementation before making substantial changes.
- For straightforward tasks, implement directly.
- Make reasonable implementation decisions without asking about every minor detail.
- Ask for clarification when requirements are genuinely ambiguous or a decision would significantly affect architecture.
- Do not claim that code has been tested unless tests were actually executed.
- After making changes, summarize:
  - What changed.
  - Which files were modified.
  - What tests or checks were performed.
  - Any remaining limitations or known issues.

## Git and File Safety

- Do not overwrite or discard unrelated user changes.
- Do not run destructive Git commands without explicit approval.
- Do not commit or push changes unless requested.
- Do not modify dependency lockfiles unnecessarily.
- Do not add generated files, caches, or temporary artifacts to version control.
- Never hardcode passwords, API keys, or other secrets.

## Documentation

- Keep README.md updated when installation or usage changes.
- Document non-obvious design decisions.
- Update relevant documentation when public APIs or configuration change.
- Avoid excessive documentation for trivial implementation details.
