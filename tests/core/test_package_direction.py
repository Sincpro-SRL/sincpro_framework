"""Which package knows which: an import between two packages of the framework that closes a cycle
between them — at any depth, lazy or for typing only — is one the code already has, listed here, or
a new one that fails. The list only shrinks: an import gone stops being a cycle, and the test asks
for its line to go too.

    a new import closing a cycle      ->  fails, naming it: import the other way, or move the piece
    a listed import no longer cyclic  ->  fails, naming it: drop it from KNOWN_CYCLIC

Context: the framework loads with no cycle between its modules (`import_cycles`), but its packages
still know each other both ways; this ratchet stops that from growing while it is paid down.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sincpro_framework"

KNOWN_CYCLIC = {
    ("aio", "context"),
    ("auth", "common"),
    ("auth", "context"),
    ("auth", "data_layer"),
    ("auth", "ddd"),
    ("auth", "rate_limiter"),
    ("bus_pipeline", "common"),
    ("bus_pipeline", "context"),
    ("bus_pipeline", "ddd"),
    ("circuit_breaker", "common"),
    ("circuit_breaker", "context"),
    ("circuit_breaker", "data_layer"),
    ("common", "auth"),
    ("common", "context"),
    ("common", "ddd"),
    ("common", "observability"),
    ("context", "common"),
    ("context", "data_layer"),
    ("context", "observability"),
    ("data_layer", "auth"),
    ("data_layer", "common"),
    ("data_layer", "context"),
    ("data_layer", "ddd"),
    ("data_layer", "observability"),
    ("data_layer", "runtime"),
    ("data_layer", "tenancy"),
    ("ddd", "common"),
    ("ddd", "context"),
    ("ddd", "data_layer"),
    ("event_driven", "circuit_breaker"),
    ("event_driven", "common"),
    ("event_driven", "context"),
    ("event_driven", "data_layer"),
    ("event_driven", "ddd"),
    ("event_driven", "observability"),
    ("interactions", "common"),
    ("interactions", "context"),
    ("interactions", "data_layer"),
    ("interactions", "ddd"),
    ("introspection", "bus_pipeline"),
    ("introspection", "common"),
    ("introspection", "ddd"),
    ("introspection", "interactions"),
    ("observability", "common"),
    ("observability", "context"),
    ("rate_limiter", "context"),
    ("rate_limiter", "data_layer"),
    ("rate_limiter", "observability"),
    ("remote_execution", "aio"),
    ("remote_execution", "auth"),
    ("remote_execution", "circuit_breaker"),
    ("remote_execution", "common"),
    ("remote_execution", "context"),
    ("remote_execution", "observability"),
    ("runtime", "auth"),
    ("runtime", "common"),
    ("runtime", "context"),
    ("runtime", "data_layer"),
    ("runtime", "ddd"),
    ("runtime", "event_driven"),
    ("runtime", "introspection"),
    ("runtime", "remote_execution"),
    ("runtime", "settings"),
    ("runtime", "tenancy"),
    ("settings", "common"),
    ("settings", "remote_execution"),
    ("tenancy", "auth"),
    ("tenancy", "common"),
    ("tenancy", "context"),
    ("tenancy", "data_layer"),
    ("tenancy", "ddd"),
    ("tenancy", "observability"),
}
"""`(importer, imported)` — the imports between packages that close a cycle today."""


def _package_imports() -> set[tuple[str, str]]:
    """Every `(package, other package)` one of its files imports, at any depth of the file."""
    packages = {one.name for one in ROOT.iterdir() if (one / "__init__.py").is_file()}
    found: set[tuple[str, str]] = set()
    for package in packages:
        for path in (ROOT / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    modules = [node.module]
                elif isinstance(node, ast.Import):
                    modules = [one.name for one in node.names]
                else:
                    continue
                for module in modules:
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
