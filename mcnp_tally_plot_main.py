"""Launch the reference interface or opt in to the Qt migration preview."""

import argparse


def main(argv: list[str] | None = None) -> int:
    """Select a toolkit only when starting the application."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qt', action='store_true', help='Open the Qt preview')
    options = parser.parse_args(argv)
    if options.qt:
        from tallyplotter.ui.qt import run
    else:
        from tallyplotter.ui.tk import run
    return run()


if __name__ == '__main__':
    raise SystemExit(main())
