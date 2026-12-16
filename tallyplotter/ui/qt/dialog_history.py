"""Persistent browsing destinations shared by Qt windows."""

import logging
import tomllib
from pathlib import Path

from PySide6.QtCore import QSettings


class DialogHistory:
    """Keep successful dialog destinations separate from plot preferences."""

    def __init__(self, settings=None):
        self.settings = settings if settings is not None else QSettings("MCNP TallyPlotter", "Qt")
        self.legacy = {}
        config = Path.cwd() / "config.toml"
        if config.is_file():
            try:
                with config.open("rb") as stream:
                    paths = tomllib.load(stream).get("paths", {})
                for purpose, key in (
                    ("work", "work_dir_path"),
                    ("figure", "export_dir_path"),
                    ("data", "export_dir_path"),
                    ("xs", "xs_dir_path"),
                ):
                    if isinstance(paths, dict) and isinstance(paths.get(key), str):
                        folder = Path(paths[key])
                        self.legacy[purpose] = folder.parent if folder.is_file() else folder
            except (OSError, ValueError) as exc:
                logging.getLogger(__name__).info("Could not read legacy dialog paths: %s", exc)

    def directory(self, purpose: str, *defaults: Path) -> Path:
        saved = self.settings.value("folders/" + purpose)
        work = self.settings.value("folders/work")
        candidates = (
            (saved, work, *defaults)
            if saved
            else (self.legacy.get(purpose), *[p for p in defaults if p != Path.cwd()], work)
        )
        for candidate in candidates:
            if candidate and Path(candidate).is_dir():
                return Path(candidate)
        return Path.cwd()

    def remember(self, purpose: str, directory: Path) -> None:
        self.settings.setValue("folders/" + purpose, str(directory.resolve()))
        self.settings.sync()
