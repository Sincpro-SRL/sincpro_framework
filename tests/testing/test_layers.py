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

PACKAGE = "sincpro_framework.testing"
MODULE = Path(__file__).parents[2] / "sincpro_framework" / "testing"
BELOW = {
    "domain": {"domain"},
    "infrastructure": {"infrastructure", "domain"},
    "adapters": {"adapters", "infrastructure", "domain"},
    "services": {"services", "adapters", "infrastructure", "domain"},
    "entrypoint": {"entrypoint", "services", "adapters", "infrastructure", "domain"},
}


@pytest.mark.parametrize("layer", sorted(BELOW))
def test_a_layer_imports_only_the_layers_below_it(layer):
    wrong = [
        f"{path.name} imports {node.module}"
        for path in (MODULE / layer).glob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith(f"{PACKAGE}.")
        and (node.module or "").removeprefix(f"{PACKAGE}.").split(".")[0] not in BELOW[layer]
    ]

    assert wrong == []


def test_only_doors_live_outside_a_layer():
    assert sorted(path.name for path in MODULE.glob("*.py")) == [
        "__init__.py",
        "__main__.py",
        "plugin.py",
    ]
