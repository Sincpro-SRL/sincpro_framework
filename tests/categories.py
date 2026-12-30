"""Which tests run on every push, and which ones only when somebody asks for them.

A test that is not here is a **unit** test: Python alone, in memory or on a SQLite file, and in moments.
The CI runs them on every push, and nothing else. The others:

    integration   a real server, other processes, or a whole system          make test-integration
    load          many records, timed                                        make test-load
    desktop       the program of a customer: its process, its installer,     make test-desktop
                  its window

On GitHub they are the workflow *Integration tests*: "Run workflow", on the branch that is chosen.

A name is a folder or a file of `tests/`, and the longest one that fits a test is its category.
"""

from pathlib import Path

ON_REQUEST = {
    "integration": (
        "entrypoints/adapters/cron/test_process.py",
        "event_driven/test_queue.py",
        "realworld",
        "remote_execution/test_hosts.py",
        "remote_execution/test_two_processes.py",
        "test_environment",
        "typing_and_linter",
    ),
    "load": ("realworld/test_stress.py",),
    "desktop": (
        "desktop/core/test_power_cuts.py",
        "desktop/core/test_starting.py",
        "desktop/delivery/test_checking_a_project.py",
        "desktop/delivery/test_command_line.py",
        "desktop/packed",
    ),
}
"""What a push does not wait for, by category."""

HERE = Path(__file__).parent


def category_of(file: Path) -> str | None:
    """The category of a test by its file; none when it is a unit test."""
    found = [
        (len(name), category)
        for category, names in ON_REQUEST.items()
        for name in names
        if file.is_relative_to(HERE / name)
    ]
    return max(found, default=(0, None))[1]
