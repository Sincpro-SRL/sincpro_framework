"""The `.pyi` stubs say what the runtime classes are: what an editor offers is what a call can reach.
A method added at runtime and not to its stub is invisible to the type checker; one left in a stub
after the runtime dropped it type-checks and fails when called."""

import ast
import importlib
import inspect
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STUBS = sorted((ROOT / "sincpro_framework").rglob("*.pyi"))

PYDANTIC_CONFIG = frozenset({"model_config"})
"""What a `DataTransferObject` declares for pydantic, not for whoever calls it."""


def _members_of(node: ast.ClassDef) -> tuple[set[str], set[str]]:
    """The public `(methods, attributes)` a stub class declares."""
    methods = {
        one.name
        for one in node.body
        if isinstance(one, ast.FunctionDef | ast.AsyncFunctionDef)
        and not one.name.startswith("_")
    }
    attributes = {
        one.target.id
        for one in node.body
        if isinstance(one, ast.AnnAssign)
        and isinstance(one.target, ast.Name)
        and not one.target.id.startswith("_")
    }
    return methods, attributes


def _stubbed_classes() -> dict[str, ast.ClassDef]:
    """Every class the stubs declare, by name."""
    return {
        node.name: node
        for stub in STUBS
        for node in ast.parse(stub.read_text(encoding="utf-8")).body
        if isinstance(node, ast.ClassDef)
    }


def _is_for_type_checkers(node: ast.ClassDef) -> bool:
    """Whether a stub says the class does not exist at runtime (`typing.type_check_only`)."""
    return any(
        isinstance(one, ast.Name) and one.id == "type_check_only"
        for one in node.decorator_list
    )


def _runtime_pairs() -> list[tuple[str, type | None]]:
    """`(stub, runtime class)` for every class a stub declares — but the ones it says only a
    type checker sees."""
    pairs: list[tuple[str, type | None]] = []
    for stub in STUBS:
        module = importlib.import_module(
            ".".join(stub.relative_to(ROOT).with_suffix("").parts)
        )
        for node in ast.parse(stub.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.ClassDef) and not _is_for_type_checkers(node):
                pairs.append((str(stub.relative_to(ROOT)), getattr(module, node.name, None)))
    return pairs


@pytest.mark.parametrize(
    ("stub", "runtime"), _runtime_pairs(), ids=lambda one: getattr(one, "__name__", one)
)
def test_a_stub_class_declares_what_its_runtime_class_has(stub, runtime):
    """1. The class a stub declares exists at runtime.
    2. Every public method or property the framework defines on it — itself or a base — is in
       its stub or a stubbed base, and every method the stubs declare exists at runtime.
    3. Every attribute the stubs declare is one the runtime class has: on the class, as a field,
       or assigned on the instance.
    """
    assert runtime is not None, f"{stub} declares a class its module does not define"
    stubbed = _stubbed_classes()
    own = [one for one in runtime.__mro__ if one.__module__.startswith("sincpro_framework")]
    methods: set[str] = set()
    attributes: set[str] = set()
    for one in runtime.__mro__:
        if one.__name__ in stubbed:
            declared_methods, declared_attributes = _members_of(stubbed[one.__name__])
            methods |= declared_methods
            attributes |= declared_attributes
    defined = {
        name
        for one in own
        for name, value in vars(one).items()
        if not name.startswith("_")
        and name not in PYDANTIC_CONFIG
        and (callable(value) or isinstance(value, property | classmethod | staticmethod))
    }
    source = "".join(inspect.getsource(one) for one in own)
    unassigned = [
        name
        for name in sorted(attributes)
        if not hasattr(runtime, name)
        and name not in getattr(runtime, "model_fields", {})
        and not re.search(rf"self\.{name}\b\s*(:[^=]*)?=|^\s+{name}\s*:", source, re.M)
    ]

    assert sorted(defined - methods - attributes) == [], f"missing from {stub}"
    assert sorted(name for name in methods if not hasattr(runtime, name)) == []
    assert unassigned == []
