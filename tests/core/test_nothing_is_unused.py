"""What the framework defines, somebody names: its code, a test or a page.

    a function nobody calls, a constant nobody reads      ->  fails, naming it: take it out
    a method several classes define and nobody calls      ->  fails, naming each one

Context: a name is looked for as a word, wherever it is written, so what fails is unused for sure and
what passes may still be. What a library calls by its name is in `CALLED_FROM_OUTSIDE`; what a
decorator hands to somebody is not looked at.
"""

import ast
import re
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CALLED_FROM_OUTSIDE = {
    "auth_flow",
    "async_auth_flow",
}
"""What `httpx.Auth` calls."""

BY_CONVENTION = re.compile(r"__|visit_|handle_|test_|pytest_")
"""How a name begins when who calls it finds it by its name: Python, a visitor, a parser, pytest."""

ONLY_DESCRIBE = {
    "abstractmethod",
    "cached_property",
    "classmethod",
    "contextmanager",
    "dataclass",
    "lru_cache",
    "overload",
    "property",
    "runtime_checkable",
    "staticmethod",
}
"""The decorators that hand what they decorate to nobody."""


def _written() -> dict[Path, str]:
    """Every text of the repository that may name something: the code, the tests and the pages."""
    listed = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return {
        Path(one): (ROOT / one).read_text(encoding="utf-8")
        for one in listed.stdout.splitlines()
        if Path(one).suffix in (".py", ".pyi", ".md", ".rs", ".js", ".ts")
        and one != "docs/public-names.md"
        and (ROOT / one).is_file()
    }


def _is_handed_over(node: ast.stmt) -> bool:
    """Whether a decorator registers it with somebody who calls it."""
    decorators = getattr(node, "decorator_list", [])
    said = {ast.unparse(one).partition("(")[0].rpartition(".")[-1] for one in decorators}
    return bool(said - ONLY_DESCRIBE)


def _defined(body: list[ast.stmt], within: str = "") -> Iterator[tuple[str, str]]:
    """The name and the whole name of what `body` defines: functions, classes, their methods and
    constants. The fields of a class are read by whoever reads its instances."""
    for node in body:
        if isinstance(node, ast.If | ast.Try):
            yield from _defined([*node.body, *node.orelse], within)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            if not _is_handed_over(node):
                yield node.name, f"{within}{node.name}"
            if isinstance(node, ast.ClassDef):
                yield from _defined(node.body, f"{node.name}.")
        elif isinstance(node, ast.Assign) and not within:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    yield target.id, target.id


def test_everything_the_framework_defines_is_named_by_somebody() -> None:
    written = _written()
    times_named = Counter(
        word for text in written.values() for word in re.findall(r"\w+", text)
    )
    places: dict[str, list[str]] = defaultdict(list)
    for path, text in written.items():
        if path.parts[0] == "sincpro_framework" and path.suffix == ".py":
            for name, whole in _defined(ast.parse(text).body):
                if not BY_CONVENTION.match(name) and name not in CALLED_FROM_OUTSIDE:
                    places[name].append(f"{path}: {whole}")

    unused = [
        place
        for name, defined in places.items()
        if times_named[name] <= len(defined)
        for place in defined
    ]
    assert sorted(unused) == [], "nobody names it: take it out"
