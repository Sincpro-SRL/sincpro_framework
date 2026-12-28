"""The `Import` column of a skill's table says where every name of its row is.

A person or an AI that reads the row writes the import it gives. The column holds the statement
itself (`from … import …`), or the one module — or the several — its names are in; anything else
("method of `Crons`", "on the bus") is prose, and is not read here.
"""

import importlib
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).parents[2]
COLUMN = re.compile(r"(?<!\\)\|")
STATEMENT = re.compile(r"`from (sincpro_framework[\w.]*) import ([\w, ]+)`")
MODULES = re.compile(r"`sincpro_framework[\w.]*`(?: / `sincpro_framework[\w.]*`)*")
MODULE = re.compile(r"`(sincpro_framework[\w.]*)`")
LEADING_NAME = re.compile(r"`@?([A-Za-z_]\w*)(?![\w=])")


def _rows() -> Iterator[tuple[str, str, str]]:
    """Where each row is, what it names, and what its `Import` column says."""
    for page in sorted((ROOT / ".claude" / "skills").rglob("*.md")):
        column: int | None = None
        for number, line in enumerate(page.read_text().splitlines(), 1):
            if not line.startswith("|"):
                column = None
                continue
            cells = [cell.strip() for cell in COLUMN.split(line.strip().strip("|"))]
            if "Import" in cells:
                column = cells.index("Import")
            elif column is not None and column < len(cells):
                yield f"{page.relative_to(ROOT)}:{number}", cells[0], cells[column]


def _missing(module: str, names: list[str]) -> list[str]:
    imported = importlib.import_module(module)
    return [name for name in names if not hasattr(imported, name)]


def test_every_import_statement_of_a_table_resolves():
    wrong = [
        f"{place}: {name} is not in {module}"
        for place, _, given in _rows()
        for module, names in STATEMENT.findall(given)
        for name in _missing(module, re.split(r",\s*", names.strip()))
    ]

    assert not wrong, "\n".join(wrong)


def test_every_name_of_a_row_is_in_the_module_the_row_says():
    wrong = []
    checked = 0
    for place, named, given in _rows():
        if not MODULES.fullmatch(given):
            continue
        leading = [LEADING_NAME.match(one.strip()) for one in re.split(r" / | \+ |, ", named)]
        names = [one.group(1) for one in leading if one is not None]
        modules = MODULE.findall(given)
        checked += len(names)
        missing = set(names).intersection(*(_missing(module, names) for module in modules))
        wrong += [f"{place}: {name} is not in {' nor '.join(modules)}" for name in missing]

    assert checked > 200, "the scan found no name: the pattern or the tables moved"
    assert not wrong, "\n".join(sorted(wrong))


def test_no_row_says_the_same_as_the_one_above():
    """A row added between two changes what `same` says, and nobody sees it."""
    assert [place for place, _, given in _rows() if given.lower().startswith("same")] == []
