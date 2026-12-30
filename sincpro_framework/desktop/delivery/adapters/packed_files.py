"""The oldest system the packed files open on, read from the files themselves.

Context: a packed program inherits what the Python that built it asks for, and each library what its
own build did. A single file made for a newer system stops the program on the machine of a customer,
and never on the one of who built it.
"""

import struct
import sys
from collections.abc import Iterator
from pathlib import Path


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _macos_versions(program: Path) -> Iterator[tuple[Path, tuple[int, ...]]]:
    """Each file with code of `program`, with the macOS it asks for."""
    from macholib.mach_o import (  # pyright: ignore[reportMissingImports]
        LC_BUILD_VERSION,
        LC_VERSION_MIN_MACOSX,
    )
    from macholib.MachO import MachO  # pyright: ignore[reportMissingImports]

    for file in sorted(program.rglob("*")):
        if file.is_symlink() or not file.is_file():
            continue
        try:
            headers = MachO(str(file)).headers
        except (ValueError, struct.error):  # it has no code, or not even four bytes
            continue
        for header in headers:
            for load, command, _ in header.commands:
                if load.cmd in (LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX):
                    field = "minos" if load.cmd == LC_BUILD_VERSION else "version"
                    written = int(getattr(command, field))
                    yield file, (written >> 16, (written >> 8) & 0xFF)


def files_for_a_newer_system(program: Path, minimum: str) -> list[str]:
    """The files of `program` that do not open on the version `minimum` of macOS, with what each
    asks for. Empty on the other systems: their files do not say it."""
    if sys.platform != "darwin" or not program.exists():
        return []
    oldest = _numbers(minimum)
    return [
        f"{file.relative_to(program)} asks for macOS {'.'.join(str(part) for part in needed)}"
        for file, needed in _macos_versions(program)
        if needed > oldest
    ]
