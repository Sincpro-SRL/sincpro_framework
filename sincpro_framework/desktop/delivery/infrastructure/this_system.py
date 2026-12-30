"""The machine a build runs on, with the names the installed programs ask for."""

import platform
import sys

SYSTEMS = {"win32": "windows", "darwin": "darwin"}
MACHINES = {"amd64": "x86_64", "arm64": "aarch64"}


def platform_name() -> str:
    """`windows-x86_64`, `darwin-aarch64`, `linux-x86_64`: a program is built on its own system."""
    machine = platform.machine().lower()
    return f"{SYSTEMS.get(sys.platform, 'linux')}-{MACHINES.get(machine, machine)}"
