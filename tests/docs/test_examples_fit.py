"""What an example shows is taken by the framework: the options of a call, the members of a class, the
files a guide draws.

    `bus.context(skip_checks="…")`, an option it has not        ->  fails, naming where it is written
    `Criteria(order_by=["due"])`, a field it has not            ->  fails, naming where it is written
    a row of `Context` that names `.loaded`, which it has not   ->  fails, naming where it is written
    `consumer.py` in the tree of a package that has none        ->  fails, naming where it is written

A person or an AI copies what it reads. The python blocks of a page run on their own
(`test_persistence_guide.py`); the docstrings, the skills and what is said inside a line do not.
"""

import ast
import importlib
import inspect
import re
import subprocess
from collections import defaultdict
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from sincpro_framework import BoundedContext
from tests.core.public_names import exported_names

ROOT = Path(__file__).resolve().parents[2]
A_BUS = BoundedContext("examples", log_after_execution=False)
CALL = re.compile(r"(?<![\w.])(?:bus\.([a-z_]\w*)|([A-Za-z_]\w*))\(")
MEMBER = re.compile(r"`\.([a-z_]\w*)[^`]*`")
ONE_NAME = re.compile(r"`([A-Z]\w+)`")
TREE = re.compile(
    r"\*\*In the framework\*\* \(`(sincpro_framework/[\w/]*)`.*?```text\n(.*?)```", re.S
)
FILE = re.compile(r"(?<![\w./])((?:[a-z_]+/)*[a-z_]+\.py)\b")
LONGEST_CALL = 600


@cache
def _exported() -> dict[str, list[Any]]:
    """Each name a project may import, with every class or function that has it. One behind an extra that
    is not installed is left out."""
    found: dict[str, list[Any]] = defaultdict(list)
    for package, name in exported_names():
        try:
            one = getattr(importlib.import_module(package), name)
        except ImportError:
            continue
        if inspect.isclass(one) or inspect.isfunction(one):
            found[name].append(one)
    return found


@cache
def _options(called: Any) -> set[str] | None:
    """The options a call takes; `None` when it takes any, or Python does not say. Read from its code: a
    signature evaluates the annotations, and some name a type of an extra."""
    if inspect.isclass(called):
        if issubclass(called, BaseModel) and called.__init__ is BaseModel.__init__:
            return set(called.model_fields)
        called = called.__init__
    elif not inspect.isroutine(called):
        called = called.__call__
    code = getattr(inspect.unwrap(called), "__code__", None)
    if code is None or code.co_flags & inspect.CO_VARKEYWORDS:
        return None
    return set(code.co_varnames[: code.co_argcount + code.co_kwonlyargcount])


def _named_options(text: str, start: int) -> set[str]:
    """The options named by the call whose parenthesis opens before `start`: `limit` of `limit=20`.
    With spaces, `total = 20` is a condition written as SQL does, and names none.

    The call ends at the first parenthesis that leaves it whole: one inside a text or of another call does
    not."""
    for closing in re.finditer(r"\)", text[start : start + LONGEST_CALL]):
        written = text[start : start + closing.start()].replace("…", "...")
        try:
            call = ast.parse(f"call({written})", mode="eval").body
        except SyntaxError:
            continue
        named = {one.arg for one in getattr(call, "keywords", []) if one.arg}
        return {one for one in named if f"{one}=" in written}
    return set()


def _has(owner: Any, member: str) -> bool:
    """Whether a class has a member: an attribute, or a field with no value of its own."""
    fields = {
        **getattr(owner, "__dataclass_fields__", {}),
        **getattr(owner, "model_fields", {}),
    }
    return hasattr(owner, member) or member in fields


@cache
def _shown() -> list[tuple[str, int, str]]:
    """Each text the package explains itself with — of a module, a class, a function or an attribute — and
    each page, with the file and the line it begins at."""
    listed = subprocess.run(
        ["git", "ls-files", "sincpro_framework", "docs", ".claude", "README.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\n")
    shown = []
    for name in listed:
        path = ROOT / name
        if path.suffix == ".md" and path.is_file():
            shown.append((name, 1, path.read_text(encoding="utf-8")))
        elif path.suffix == ".py" and path.is_file():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                said = node.value if isinstance(node, ast.Expr) else None
                if isinstance(said, ast.Constant) and isinstance(said.value, str):
                    shown.append((name, said.lineno, said.value))
    return shown


def _refused(text: str) -> Iterator[tuple[int, str]]:
    """Where in `text` a call of the framework names an option it does not take, and which."""
    of_the_page = set(re.findall(r"^\s*(?:class|def) (\w+)", text, re.M))
    for found in CALL.finditer(text):
        method, name = found.groups()
        called = [getattr(A_BUS, method, None)] if method else _exported().get(name, [])
        if not called or name in of_the_page:
            continue
        named = _named_options(text, found.end())
        taken = [_options(one) for one in called]
        if named and not any(one is None or named <= one for one in taken):
            yield found.start(), f"{found[0]}{', '.join(sorted(named))})"


def test_every_call_that_is_shown_names_options_there_are() -> None:
    wrong = [
        f"{name}:{line + text.count(chr(10), 0, position)} {call}"
        for name, line, text in _shown()
        for position, call in _refused(text)
    ]
    assert wrong == []


def test_every_member_a_row_gives_to_a_class_is_there() -> None:
    """A row whose first cell is one class and nothing else speaks of that class."""
    gone = []
    for name, line, text in _shown():
        for number, row in enumerate(text.splitlines(), line):
            cells = [cell.strip() for cell in row.strip().strip("|").split(" | ")]
            of_one_class = ONE_NAME.fullmatch(cells[0]) if len(cells) > 1 else None
            classes = _exported().get(of_one_class[1], []) if of_one_class else []
            gone += [
                f"{name}:{number} {cells[0]} has no .{member}"
                for member in MEMBER.findall(" ".join(cells[1:]))
                if classes and not any(_has(one, member) for one in classes)
            ]
    assert gone == []


def test_every_file_a_guide_draws_in_a_package_is_there() -> None:
    """`node.py`, anywhere in the package. `settings/config.py`, from the package or from its parent."""
    gone = []
    for name, _, text in _shown():
        for folder, drawn in TREE.findall(text):
            package = ROOT / folder
            gone += [
                f"{name}: {folder} has no {file}"
                for file in FILE.findall(drawn)
                if not any(package.rglob(file))
                and not ("/" in file and (package.parent / file).is_file())
            ]
    assert gone == []
