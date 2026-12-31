"""Every name a project may import, and what each one is, read from the code and never written by hand.

    public_names()                         ->  {"sincpro_framework.ddd.Entity", …}
    what_it_is("sincpro_framework.ddd", "Money")
        ->  "An amount in its currency."                    the first sentence of its docstring
    python -m tests.core.public_names      writes docs/public-names.md

Nothing is imported: a name behind an extra that is not installed is read as any other.
"""

import ast
import re
from collections import defaultdict
from functools import cache
from pathlib import Path

import sincpro_framework
from tests.core.test_exported_names import _answered_lazily as answered_lazily
from tests.docs.test_doc_imports import _imports as documented_imports
from tests.spelled_files import is_there_as_written

PACKAGE = Path(sincpro_framework.__file__).parent
WRITTEN = PACKAGE.parent / "docs" / "public-names.md"
INTRODUCTION = """# Public names

Every name a project may import, by the package it is imported from, and what it is in one line: the
first sentence of its own docstring. `make public-names` writes this page from the code.

A name that is not here is the framework's own business and may change with any version. The page of
each component says how its names are used: [every page](README.md#every-page).
"""
SECTION = re.compile(r"^## `(sincpro_framework[\w.]*)`$")
ROW = re.compile(r"^\| `(\w+)` \|")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`\"])")


@cache
def _parsed(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _file_of(module: str) -> Path | None:
    """The file of a module: its own, or the `__init__` of a package."""
    here = PACKAGE.parent.joinpath(*module.split("."))
    files = (here.with_suffix(".py"), here / "__init__.py")
    return next((one for one in files if is_there_as_written(one, PACKAGE.parent)), None)


def _listed(module: ast.Module) -> set[str]:
    """The names of a package's `__all__`."""
    return {
        name.value
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(one, ast.Name) and one.id == "__all__" for one in node.targets)
        for name in ast.walk(node.value)
        if isinstance(name, ast.Constant) and isinstance(name.value, str)
    }


def exported_names() -> set[tuple[str, str]]:
    """Each package with a name of its door: what it lists in `__all__`, and what it loads lazily."""
    names = set()
    for path in PACKAGE.rglob("__init__.py"):
        listed = _listed(_parsed(path))
        if listed:
            package = ".".join(path.parent.relative_to(PACKAGE.parent).parts)
            names |= {(package, name) for name in listed | answered_lazily(_parsed(path))}
    return names


def public_names() -> set[str]:
    """Every name a project may import, with the module it is imported from: what the doors export,
    and what the pages teach to import from any other module — `exceptions`, an adapter."""
    exported = exported_names()
    packages = {package for package, _ in exported}
    taught = {
        (module, name) for _, module, name in documented_imports() if module not in packages
    }
    return {f"{module}.{name}" for module, name in exported | taught}


def _said_after(body: list[ast.stmt], position: int) -> str:
    """The text written under a constant or a type, as a docstring."""
    following = body[position + 1] if position + 1 < len(body) else None
    said = following.value if isinstance(following, ast.Expr) else None
    return (
        said.value if isinstance(said, ast.Constant) and isinstance(said.value, str) else ""
    )


def _said_above(path: Path, node: ast.stmt) -> str:
    """The comment above a class whose docstring would be published in its JSON Schema."""
    lines = path.read_text(encoding="utf-8").splitlines()[: node.lineno - 1]
    comment: list[str] = []
    while lines and lines[-1].startswith("# "):
        comment.insert(0, lines.pop().removeprefix("# "))
    return re.sub(r"^No class docstring: .*? copies\. ", "", " ".join(comment))


def _targets(node: ast.stmt) -> list[ast.expr]:
    """What a statement gives a value to."""
    if isinstance(node, ast.Assign):
        return node.targets
    if isinstance(node, ast.AnnAssign):
        return [node.target]
    return [node.name] if isinstance(node, ast.TypeAlias) else []


def _definitions(path: Path, body: list[ast.stmt], name: str) -> list[tuple[ast.stmt, str]]:
    """Each place where a file defines a name, inside of an `if` too, with what it says there."""
    found: list[tuple[ast.stmt, str]] = []
    for position, node in enumerate(body):
        if isinstance(node, ast.If):
            found += _definitions(path, node.body, name)
            found += _definitions(path, node.orelse, name)
        elif isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name == name:
                found.append((node, ast.get_docstring(node) or _said_above(path, node)))
        elif any(isinstance(one, ast.Name) and one.id == name for one in _targets(node)):
            found.append((node, _said_after(body, position)))
    return found


def _import_of(path: Path, name: str) -> tuple[str, str] | None:
    """The module and the name a file imports `name` from."""
    for node in ast.walk(_parsed(path)):
        if not isinstance(node, ast.ImportFrom):
            continue
        for alias in node.names:
            if (alias.asname or alias.name) != name:
                continue
            if not node.level:
                return node.module or "", alias.name
            parents = path.parent.relative_to(PACKAGE.parent).parts
            above = parents[: len(parents) - node.level + 1]
            return ".".join((*above, *([node.module] if node.module else []))), alias.name
    return None


def _found(module: str, name: str) -> tuple[ast.stmt, str] | None:
    """The definition of a name, followed from the package that exports it to its file.

    1. Where the file defines it: the one that says something, when there are several.
    2. Another name for something else, `Any = Any_`: what that one says.
    3. Where the file imports it from.
    Final: a module, by its own docstring.
    """
    path = _file_of(module)
    if path is None:
        return None
    definitions = _definitions(path, _parsed(path).body, name)
    for node, said in definitions:
        if said:
            return node, said
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
            return _found(module, node.value.id)
    if definitions:
        return definitions[0]
    imported = _import_of(path, name)
    if imported is not None:
        if not imported[0].startswith("sincpro_framework"):
            return ast.Pass(), f"`{imported[0]}.{imported[1]}`, as it is."
        followed = _found(*imported)
        if followed is not None:
            return followed
        module, name = imported
    inner = _file_of(f"{module}.{name}")
    if inner is None:
        return None
    return _parsed(inner).body[0], ast.get_docstring(_parsed(inner)) or ""


def defined_in(module: str, name: str) -> str:
    """The module a name is defined in, followed from the package that exports it.

    defined_in("sincpro_framework.data_layer.orm", "Repository")
        ->  "sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository"
    """
    path = _file_of(module)
    if path is None or _definitions(path, _parsed(path).body, name):
        return module
    imported = _import_of(path, name)
    if imported is None:
        return module
    if _file_of(f"{imported[0]}.{imported[1]}") is not None:
        return f"{imported[0]}.{imported[1]}"
    return defined_in(*imported)


def is_there(dotted: str) -> bool:
    """Whether a dotted name is a module of the package, or a name one of them has.

    is_there("sincpro_framework.ddd.Entity.record")   ->  True: `Entity` is in `ddd`
    is_there("sincpro_framework.runtime")             ->  False
    """
    parts = dotted.split(".")
    for size in range(len(parts), 0, -1):
        module = ".".join(parts[:size])
        path = _file_of(module)
        if path is not None:
            return (
                size == len(parts)
                or _found(module, parts[size]) is not None
                or parts[size] in _listed(_parsed(path)) | answered_lazily(_parsed(path))
            )
    return False


def what_it_is(module: str, name: str) -> str:
    """The first sentence a name says of itself, with the members of a closed set."""
    found = _found(module, name)
    if found is None:
        return ""
    node, text = found
    sentence = SENTENCE.split(" ".join(text.split("\n\n")[0].split()))[0]
    if isinstance(node, ast.ClassDef) and any(
        "Enum" in ast.unparse(one) for one in node.bases
    ):
        members = [
            f"`{target.id}`"
            for one in node.body
            if isinstance(one, ast.Assign)
            for target in one.targets
            if isinstance(target, ast.Name) and target.id.isupper()
        ]
        sentence = " ".join((sentence, ", ".join(members))).strip()
    return sentence.replace("|", "\\|")


def written_names() -> set[str]:
    """The names the page has now."""
    names, package = set(), ""
    for line in WRITTEN.read_text(encoding="utf-8").splitlines() if WRITTEN.exists() else ():
        if section := SECTION.match(line):
            package = section[1]
        elif row := ROW.match(line):
            names.add(f"{package}.{row[1]}")
    return names


def page() -> str:
    """The page, with the names that are gone still in it: they are taken out by hand."""
    packages: dict[str, list[str]] = defaultdict(list)
    for one in public_names() | written_names():
        package, _, name = one.rpartition(".")
        packages[package].append(name)
    lines = [INTRODUCTION]
    for package, names in sorted(packages.items()):
        lines += [f"## `{package}`", "", "| Name | What it is |", "|---|---|"]
        lines += [f"| `{name}` | {what_it_is(package, name)} |" for name in sorted(names)]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


if __name__ == "__main__":
    WRITTEN.write_text(page(), encoding="utf-8")
    print(f"wrote {WRITTEN}")
