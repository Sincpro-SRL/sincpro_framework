"""What the root of the framework holds, and which package knows which.

    a folder that is not in ROOT            ->  fails: it is a plugin, a way in or infrastructure
    a file that starts to know a plugin     ->  fails, naming it: a plugin is what nothing else needs
    a new import closing a cycle            ->  fails, naming it: import the other way, or move the piece
    a listed one that is gone               ->  fails, naming it: drop its line

Context: ten folders arrived at the root in six weeks, and nobody could tell the core from what hangs
from it. The framework loads with no cycle between its modules (`import_cycles`), but its packages
still know each other both ways, and some know a plugin: both lists only shrink.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sincpro_framework"

CORE = {
    "aio",
    "bus_pipeline",
    "common",
    "context",
    "ddd",
    "event_driven",
    "interactions",
    "introspection",
    "observability",
    "remote_execution",
    "settings",
}
"""With the files of the bus: what a use case is written with, and what tells another one."""

AROUND_THE_CORE = {
    "data_layer",
    "entrypoints",
    "infrastructure",
    "plugins",
    "test_environment",
}
"""Where data is stored, the ways in, what is not functional, the features nothing else needs, and
what tests an application."""

KNOW_A_PLUGIN = {
    "ddd/references/entity_refs.py",
    "entrypoints/adapters/fastapi/calling.py",
    "entrypoints/adapters/fastapi/exceptions.py",
    "entrypoints/adapters/fastapi/problems.py",
    "entrypoints/adapters/fastapi/wire.py",
    "entrypoints/adapters/grpc/exceptions.py",
    "entrypoints/adapters/grpc/wire.py",
    "entrypoints/adapters/mcp/auth.py",
    "entrypoints/adapters/mcp/exceptions.py",
    "entrypoints/adapters/mcp/mcp.py",
    "entrypoints/adapters/queue/wire.py",
    "entrypoints/adapters/rest/exceptions.py",
    "entrypoints/adapters/rest/openapi.py",
    "entrypoints/adapters/rest/routing.py",
    "entrypoints/adapters/rest/serving.py",
    "entrypoints/adapters/rpc/exceptions.py",
    "entrypoints/adapters/rpc/jrpc.py",
    "entrypoints/adapters/rpc/serving.py",
    "entrypoints/adapters/rpc/wire.py",
    "entrypoints/domain/layers.py",
    "entrypoints/entrypoint/mcp.py",
    "entrypoints/entrypoint/rest.py",
    "entrypoints/entrypoint/rpc.py",
    "entrypoints/services/architecture_facts.py",
    "entrypoints/services/architecture_measures.py",
    "entrypoints/services/gateway.py",
    "entrypoints/services/scalar_execution.py",
    "infrastructure/transport/grpc.py",
    "remote_execution/adapters/grpc.py",
    "remote_execution/adapters/http.py",
    "remote_execution/entrypoint/grpc.py",
    "remote_execution/entrypoint/http.py",
    "remote_execution/services/hosted_execution.py",
}
"""The files outside of `plugins` that import one. What tests an application knows all of it."""

KNOWN_CYCLIC = {
    ("aio", "context"),
    ("aio", "settings"),
    ("bus_pipeline", "common"),
    ("bus_pipeline", "context"),
    ("bus_pipeline", "ddd"),
    ("common", "ddd"),
    ("context", "common"),
    ("context", "data_layer"),
    ("context", "observability"),
    ("data_layer", "common"),
    ("data_layer", "context"),
    ("data_layer", "ddd"),
    ("data_layer", "infrastructure"),
    ("data_layer", "observability"),
    ("ddd", "common"),
    ("ddd", "context"),
    ("ddd", "data_layer"),
    ("ddd", "infrastructure"),
    ("ddd", "plugins"),
    ("infrastructure", "common"),
    ("infrastructure", "context"),
    ("infrastructure", "data_layer"),
    ("infrastructure", "observability"),
    ("infrastructure", "plugins"),
    ("observability", "common"),
    ("observability", "context"),
    ("observability", "settings"),
    ("plugins", "bus_pipeline"),
    ("plugins", "common"),
    ("plugins", "context"),
    ("plugins", "data_layer"),
    ("plugins", "ddd"),
    ("plugins", "infrastructure"),
    ("plugins", "observability"),
    ("remote_execution", "aio"),
    ("remote_execution", "common"),
    ("remote_execution", "context"),
    ("remote_execution", "infrastructure"),
    ("remote_execution", "observability"),
    ("remote_execution", "plugins"),
    ("remote_execution", "settings"),
    ("settings", "common"),
    ("settings", "infrastructure"),
    ("settings", "remote_execution"),
}
"""`(importer, imported)` — the imports between packages that close a cycle today."""


def _imported(path: Path, node: ast.AST) -> list[str]:
    """The absolute modules `node` of the file at `path` imports — `from sincpro_framework
    import auth` as `sincpro_framework.plugins.auth`, `from .. import auth` resolved from the file's
    place."""
    if isinstance(node, ast.Import):
        return [one.name for one in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = node.module or ""
    if node.level:
        here = path.relative_to(ROOT.parent).with_suffix("").parts
        anchor = here[: len(here) - node.level]
        base = ".".join((*anchor, *([base] if base else [])))
    return [base, *(f"{base}.{one.name}" for one in node.names)]


def _package_imports() -> set[tuple[str, str]]:
    """Every `(package, other package)` one of its files imports, at any depth of the file."""
    packages = {one.name for one in ROOT.iterdir() if (one / "__init__.py").is_file()}
    found: set[tuple[str, str]] = set()
    for package in packages:
        for path in (ROOT / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                for module in _imported(path, node):
                    parts = module.split(".")
                    if parts[0] == "sincpro_framework" and len(parts) > 1:
                        if parts[1] in packages and parts[1] != package:
                            found.add((package, parts[1]))
    return found


def _cyclic(imports: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """The imports whose imported package reaches back to its importer."""
    reaches: dict[str, set[str]] = {}
    for importer, imported in imports:
        reaches.setdefault(importer, set()).add(imported)

    def reached_from(start: str) -> set[str]:
        """Every package `start` reaches, through any number of imports."""
        seen: set[str] = set()
        pending = [start]
        while pending:
            for following in reaches.get(pending.pop(), ()):
                if following not in seen:
                    seen.add(following)
                    pending.append(following)
        return seen

    return {(a, b) for a, b in imports if a in reached_from(b)}


def test_no_new_import_closes_a_cycle_between_packages():
    cyclic = _cyclic(_package_imports())

    assert sorted(cyclic - KNOWN_CYCLIC) == [], "import the other way, or move the piece"
    assert sorted(KNOWN_CYCLIC - cyclic) == [], "no longer a cycle: drop it from KNOWN_CYCLIC"


def test_the_root_holds_the_core_and_what_is_around_it():
    folders = {
        one.name for one in ROOT.iterdir() if one.is_dir() and one.name != "__pycache__"
    }

    assert folders == CORE | AROUND_THE_CORE


def test_nothing_new_knows_a_plugin():
    know = {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*.py")
        if path.relative_to(ROOT).parts[0] not in ("plugins", "test_environment")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        for module in _imported(path, node)
        if module.startswith("sincpro_framework.plugins.")
    }

    assert sorted(know - KNOW_A_PLUGIN) == [], "a plugin is what nothing else needs"
    assert sorted(KNOW_A_PLUGIN - know) == [], "it knows none now: drop it from KNOW_A_PLUGIN"
