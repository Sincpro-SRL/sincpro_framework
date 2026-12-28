"""Every name a package exports resolves, and has its type for whoever imports it.

Context: a package that loads its names lazily — a map from the name to the module it lives in —
answers an import error only when the name is first asked for; a module moved without its map
updated passes every test that never imports it from there. This asks each one. And a type checker
reads no `__getattr__`: a name nobody imports under `TYPE_CHECKING` is `Any` in every project.
"""

import ast
import importlib
import pkgutil
from pathlib import Path

import pytest

import sincpro_framework


def _packages() -> list[str]:
    """Every package of the framework that imports — one behind an extra not installed is left
    out, as a project without that extra never imports it."""
    found = ["sincpro_framework"]
    for info in pkgutil.walk_packages(sincpro_framework.__path__, "sincpro_framework."):
        if not info.ispkg:
            continue
        try:
            importlib.import_module(info.name)
        except ImportError:
            continue
        found.append(info.name)
    return found


@pytest.mark.parametrize("package", _packages())
def test_every_exported_name_resolves(package: str) -> None:
    """1. The package imported.
    2. Final: each name of its `__all__` read from it — `pkg.store_context_in` answers the
       function, never `ModuleNotFoundError`."""
    module = importlib.import_module(package)
    unresolved = []
    for name in getattr(module, "__all__", []):
        try:
            getattr(module, name)
        except (AttributeError, ImportError) as error:
            unresolved.append(f"{name}: {error}")
    assert not unresolved, unresolved


PACKAGE = Path(sincpro_framework.__file__).parent


def _answered_lazily(module: ast.Module) -> set[str]:
    """The names a package's `__getattr__` answers: the texts it compares the name with, and the
    keys of its `_LAZY` map."""
    names: set[str] = set()
    for node in module.body:
        if isinstance(node, ast.FunctionDef) and node.name == "__getattr__":
            compared = [one for one in ast.walk(node) if isinstance(one, ast.Compare)]
            names |= {
                part.value
                for one in compared
                for part in ast.walk(one)
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            }
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            if any(isinstance(one, ast.Name) and one.id == "_LAZY" for one in node.targets):
                names |= {
                    key.value
                    for key in node.value.keys
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)
                }
    return names


def _imported_for_a_type_checker(module: ast.Module) -> set[str]:
    """The names imported under `if TYPE_CHECKING:`."""
    return {
        alias.name
        for node in module.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "TYPE_CHECKING"
        for one in node.body
        if isinstance(one, ast.ImportFrom)
        for alias in one.names
    }


@pytest.mark.parametrize(
    "package",
    [
        str(path.relative_to(PACKAGE.parent))
        for path in sorted(PACKAGE.rglob("__init__.py"))
        if "\ndef __getattr__(" in path.read_text()
    ],
)
def test_a_name_loaded_lazily_has_its_type(package: str) -> None:
    module = ast.parse((PACKAGE.parent / package).read_text())
    names = _answered_lazily(module)
    assert names
    assert names - _imported_for_a_type_checker(module) == set()
