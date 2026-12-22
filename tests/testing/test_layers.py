"""The testing components' layers point one way: a layer imports only the ones below it.

entrypoint      →  every one       what a project holds: environment, exposure, proxy, system
services        →  adapters, infrastructure, domain    recording, cleaning, publishing
adapters        →  infrastructure, domain              databases, stores, brokers, services
infrastructure  →  domain                              variables, server, admission
domain          →  itself                              flows, seeds, simulations, holds
"""

import ast
from pathlib import Path

import pytest

PACKAGES = ("testing", "test_environment")
FRAMEWORK = Path(__file__).parents[2] / "sincpro_framework"
BELOW = {
    "domain": {"domain"},
    "infrastructure": {"infrastructure", "domain"},
    "adapters": {"adapters", "infrastructure", "domain"},
    "services": {"services", "adapters", "infrastructure", "domain"},
    "entrypoint": {"entrypoint", "services", "adapters", "infrastructure", "domain"},
}


def imported_by(node: ast.AST) -> list[str]:
    """The modules `node` imports, a relative one with its dots: a layer names what it imports in
    full."""
    if isinstance(node, ast.Import):
        return [one.name for one in node.names]
    if isinstance(node, ast.ImportFrom):
        return ["." * node.level + (node.module or "")]
    return []


@pytest.mark.parametrize("package", PACKAGES)
@pytest.mark.parametrize("layer", sorted(BELOW))
def test_a_layer_imports_only_the_layers_below_it(layer, package):
    full_name = f"sincpro_framework.{package}"
    wrong = [
        f"{path.name} imports {imported}"
        for path in (FRAMEWORK / package / layer).rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        for imported in imported_by(node)
        if imported.startswith(".")
        or imported.startswith(f"{full_name}.")
        and imported.removeprefix(f"{full_name}.").split(".")[0] not in BELOW[layer]
    ]

    assert wrong == []


@pytest.mark.parametrize("package", PACKAGES)
def test_only_doors_live_outside_a_layer(package):
    assert sorted(path.name for path in (FRAMEWORK / package).glob("*.py")) == [
        "__init__.py",
        "__main__.py",
        "plugin.py",
    ]
