"""What the docs, the skills and the code name is there: a page, a file of the package, a module and a
name of it.

    `docs/observability/errors.md`, a page that moved          ->  fails, naming who sends to it
    `sincpro_framework.runtime.testing`, a package that moved  ->  fails, naming where it is written
    `entrypoints/services/gateway.py`, a file that moved       ->  fails, naming where it is written
    `common.reads`, a package by its short name                ->  fails, naming where it is written
    `bus.on_done`, what a bus does not answer                  ->  fails, naming where it is written

A person or an AI follows what it reads. A module is looked up without being imported, so an extra that is
not installed is read as any other.
"""

import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

from sincpro_framework import BoundedContext
from sincpro_framework.context.entrypoint.facade import Context
from tests.core.public_names import is_there
from tests.spelled_files import is_there_as_written

ROOT = Path(__file__).resolve().parents[2]
PAGE = re.compile(r"\bdocs/[\w./-]+\.md\b")
DOTTED = re.compile(r"\bsincpro_framework(?:\.(?!__)\w+)+")
PACKAGE_PATH = re.compile(r"`([a-z_]+(?:/[a-z_]+)*(?:/|\.py))`")
SHORT_NAME = re.compile(r"`((?:[a-z_]\w*\.)+\w+)(?:\([^`]*\))?`")
OF_A_BUS = re.compile(r"`@?bus\.([a-z_]\w*)(?=[(`\[ .])")
OF_THE_CONTEXT = re.compile(r"\buse_context\(\)\.([a-z_]\w*)")
CAPABILITY_MAP = ROOT / ".claude/skills/sincpro-framework/references/capability-map.md"
OF_ANOTHER_PROJECT = {"docs/browser-testing.md"}
"""A page of the web framework, named as its own."""
NAMED_BY_THEIR_SHORT_NAME = {
    "bus_pipeline",
    "common",
    "data_layer",
    "ddd",
    "entrypoints",
    "event_driven",
    "infrastructure",
    "interactions",
    "introspection",
    "remote_execution",
    "test_environment",
}
"""The packages whose name is no variable of an example: `context` and `settings` are."""
OF_A_PROJECT = {
    "common/adapters/",
    "common/domain/",
    "common/settings.py",
    "entrypoints/events.py",
    "entrypoints/http/app.py",
    "infrastructure/access.py",
    "infrastructure/dependencies.py",
    "infrastructure/framework.py",
    "infrastructure/hooks.py",
}
"""The places of a bounded context, which has folders of the same names."""
NAMES_OF_SIGNALS = {
    "sincpro_framework.check_constraints",
    "sincpro_framework.http",
    "sincpro_framework.sql",
}
"""How the framework signs a span or a log line: they look like a module and are none."""


def _written() -> Iterator[tuple[str, str]]:
    """Each line of the package, the docs and the skills, with where it is."""
    listed = subprocess.run(
        ["git", "ls-files", "sincpro_framework", "docs", ".claude", "README.md", "AGENTS.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\n")
    for name in listed:
        path = ROOT / name
        if path.suffix in (".py", ".md") and path.is_file():
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                yield f"{name}:{number}", line


def test_every_page_that_is_named_is_there() -> None:
    gone = {
        f"{where} {page}"
        for where, line in _written()
        for page in PAGE.findall(line)
        if page not in OF_ANOTHER_PROJECT and not is_there_as_written(ROOT / page, ROOT)
    }
    assert sorted(gone) == []


def test_every_module_and_name_that_is_named_is_there() -> None:
    gone = {
        f"{where} {dotted}"
        for where, line in _written()
        for dotted in DOTTED.findall(line)
        if dotted not in NAMES_OF_SIGNALS and not is_there(dotted)
    }
    assert sorted(gone) == []


def _packages_around(where: str) -> list[Path]:
    """The package, and those that hold the file a line is in: a name may be said from any of them."""
    inside = [one for one in Path(where).parents if one.parts[:1] == ("sincpro_framework",)]
    return [Path("sincpro_framework"), *inside]


def test_every_module_named_without_the_framework_is_there() -> None:
    gone = {
        f"{where} {name}"
        for where, line in _written()
        for name in SHORT_NAME.findall(line)
        if name.split(".")[0] in NAMED_BY_THEIR_SHORT_NAME
        and not re.search(r"\.v\d+\.", name)
        and not any(
            is_there(f"{'.'.join(one.parts)}.{name}") for one in _packages_around(where)
        )
    }
    assert sorted(gone) == []


def test_what_a_bus_and_the_context_are_said_to_answer_is_there() -> None:
    answered = {
        OF_A_BUS: {*dir(BoundedContext("named", log_after_execution=False)), "py"},
        OF_THE_CONTEXT: set(dir(Context)),
    }
    gone = {
        f"{where} {name}"
        for where, line in _written()
        for pattern, names in answered.items()
        for name in pattern.findall(line)
        if name not in names
    }
    assert sorted(gone) == []


def test_every_file_of_the_package_that_is_named_is_there() -> None:
    folders = {one.name for one in (ROOT / "sincpro_framework").iterdir() if one.is_dir()}
    gone = {
        f"{where} {path}"
        for where, line in _written()
        for path in PACKAGE_PATH.findall(line)
        if path.split("/")[0] in folders
        and path not in OF_A_PROJECT
        and not any(
            is_there_as_written(ROOT / one / path, ROOT) for one in _packages_around(where)
        )
    }
    assert sorted(gone) == []


def test_every_package_of_the_capability_map_is_there() -> None:
    gone = [
        path
        for line in CAPABILITY_MAP.read_text(encoding="utf-8").splitlines()
        if line.startswith("| ")
        for path in PACKAGE_PATH.findall(line.split(" | ")[1])
        if not is_there_as_written(ROOT / "sincpro_framework" / path, ROOT)
    ]
    assert gone == []
