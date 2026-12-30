"""Who knows whom: the framework does not know there are desktop programs, and what a customer has —
`core` — does not know what only our machines do — `delivery`."""

import ast
from pathlib import Path

import sincpro_framework

FRAMEWORK = Path(sincpro_framework.__file__).parent


def importers_of(package: str) -> list[str]:
    """The files of the framework that import something of `package`, at any depth of the file."""
    found = set()
    for file in FRAMEWORK.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            modules = []
            if isinstance(node, ast.Import):
                modules = [one.name for one in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module, *(f"{node.module}.{one.name}" for one in node.names)]
            if any(f"{module}.".startswith(f"{package}.") for module in modules):
                found.add(file.relative_to(FRAMEWORK).as_posix())
    return sorted(found)


def test_the_framework_does_not_know_there_are_desktop_programs():
    importers = importers_of("sincpro_framework.desktop")

    assert [file for file in importers if not file.startswith("desktop/")] == []


def test_the_desktop_has_three_parts_and_no_layer_outside_of_them():
    folders = {one.name for one in (FRAMEWORK / "desktop").iterdir() if one.is_dir()}

    assert folders - {"__pycache__"} == {"core", "delivery", "runtime"}


def test_what_a_customer_has_never_imports_what_only_our_machines_do():
    importers = importers_of("sincpro_framework.desktop.delivery")

    assert [file for file in importers if not file.startswith("desktop/delivery/")] == [
        "desktop/__main__.py"
    ]
