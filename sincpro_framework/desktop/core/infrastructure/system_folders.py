"""Where each operating system stores what a program writes for one person."""

import os
import sys
from pathlib import Path


def system_data_folder(identifier: str) -> Path:
    """The folder of a program, by its identifier.

        Windows   %LOCALAPPDATA%\\com.example.pos
        macOS     ~/Library/Application Support/com.example.pos
        Linux     $XDG_DATA_HOME/com.example.pos, or ~/.local/share/com.example.pos

    Context: the runtime asks Tauri for its `app_local_data_dir`, which is this same folder, so an
    installed program finds the same data opened by its window or by its own `run`.
    """
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / identifier
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / identifier
    given = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (given if given.is_absolute() else Path.home() / ".local" / "share") / identifier


def development_data_folder(identifier: str) -> Path:
    """The folder of a program opened from its sources: `com.example.pos.development`.

    Context: who develops a product may have it installed on the same machine. A model that is being
    written would move the data the installed one still reads.
    """
    return system_data_folder(f"{identifier}.development")
