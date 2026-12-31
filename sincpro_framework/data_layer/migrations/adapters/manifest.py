"""`meta_migration.json`: a bounded context's steps, per store, as the code knows them — written
by `revision` and `hash`, never by hand.

    {"format": 1, "context": "chat",
     "stores": {"main": {"engine": "alembic", "steps": [{"id": …, "parent": …, "message": …,
                                                          "file": …, "checksum": "v2:…"}]}},
     "sum": "v1:…"}

Context: a checksum per step catches a body edited after it was hashed; `sum` covers every step
of the bounded context, so two branches that each add a step change the same line and meet as a
git conflict instead of as two heads in production. The algorithm is named in the value — a
change of algorithm is a new prefix, never a silent mismatch — and every algorithm this
framework ever wrote still verifies, so a manifest hashed by an older release goes on working
until `hash` rewrites it:

- `v1`: the body's bytes, line endings normalised.
- `v2`: what a Python body does, not how it is laid out — `make format` rewrites generated
  bodies, and a checksum that changed with them would refuse every formatted step. Any other
  body is hashed as `v1` hashes it. A body has one `v2` on every Python, and the ones hashed with
  the `ast.dump` of 3.12 or 3.15 verify too: a service moves to another Python, or back, with the
  steps it has.
"""

import ast
import hashlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

from sincpro_framework.data_layer.migrations.domain import exceptions
from sincpro_framework.data_layer.migrations.domain.step import Step
from sincpro_framework.sincpro_abstractions import DataTransferObject

MANIFEST = "meta_migration.json"
FORMAT = 1
ALGORITHM = "v2"
SUM_ALGORITHM = "v1"


class StoreSteps(DataTransferObject):
    """One store of the manifest: the engine its step bodies were written for, and its steps
    in chain order.
    """

    engine: str
    steps: list[Step]


def _text(path: Path) -> bytes:
    """A body's bytes with CRLF line endings turned into LF, so a checkout on Windows hashes
    the same as one on Linux.
    """
    return path.read_bytes().replace(b"\r\n", b"\n")


def _used_names(tree: ast.Module) -> set[str]:
    """Every name the module reads or writes anywhere — what decides whether an import is
    used."""
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def _imports(tree: ast.Module) -> list[str]:
    """Every module-level import as one sorted line per name it binds and the code uses.

    Context: isort reorders and regroups imports and autoflake removes the unused ones; which
    names are bound to what is the only part that changes what the step does."""
    used = _used_names(tree)
    lines: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, ast.Import):
            module = ""
        elif isinstance(statement, ast.ImportFrom):
            module = f"{'.' * statement.level}{statement.module or ''}"
        else:
            continue
        for alias in statement.names:
            # The name the import binds: its `as` name, or the first part of a dotted module
            # (`import sqlalchemy.orm` binds `sqlalchemy`).
            if (alias.asname or alias.name.split(".")[0]) in used:
                lines.add(f"{module}:{alias.name}:{alias.asname}")
    return sorted(lines)


def _collapse_docstrings(tree: ast.Module) -> None:
    """A docstring stays content, its indentation and wrapping do not — black re-indents them."""
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            first.value.value = " ".join(first.value.value.split())


class _TreeText(NamedTuple):
    """What the `ast.dump` of a Python writes of a tree though the code does not say it."""

    empty_lists: bool
    """`args=[], keywords=[]`, until 3.12."""
    loads: bool
    """`ctx=Load()`, until 3.14."""
    laziness: bool
    """`is_lazy=0`, since 3.15."""


TREE_TEXTS = (
    _TreeText(empty_lists=False, loads=True, laziness=False),
    _TreeText(empty_lists=True, loads=True, laziness=False),
    _TreeText(empty_lists=False, loads=False, laziness=True),
)
"""How 3.13 and 3.14 write a tree, then 3.12, then 3.15. Every Python hashes a body with the first;
the other two only verify what those Pythons hashed."""


def _written(value: Any, text: _TreeText) -> str:
    """A tree as the `ast.dump` of that Python writes it, whichever Python runs this.

    f()  ->  "Call(func=Name(id='f', ctx=Load()))"                          3.13 and 3.14
         ->  "Call(func=Name(id='f', ctx=Load()), args=[], keywords=[])"    3.12
         ->  "Call(func=Name(id='f'))"                                      3.15
    """
    if isinstance(value, list):
        return f"[{', '.join(_written(one, text) for one in value)}]"
    if not isinstance(value, ast.AST):
        return repr(value)
    kind = type(value)
    fields = {name: getattr(value, name) for name in value._fields if name != "is_lazy"}
    if text.laziness and isinstance(value, (ast.Import, ast.ImportFrom)):
        fields["is_lazy"] = 0
    said = [
        f"{name}={_written(held, text)}"
        for name, held in fields.items()
        if not (held is None and getattr(kind, name, ...) is None)
        and (text.empty_lists or held != [])
        and (text.loads or not isinstance(held, ast.Load))
    ]
    return f"{kind.__name__}({', '.join(said)})"


def _v1_digests(path: Path) -> Iterator[str]:
    """The sha256 of a body's text, line endings normalised — `v1`, for any body that is not
    Python and for the manifest's `sum`.
    """
    yield hashlib.sha256(_text(path)).hexdigest()


def _v2_digests(path: Path) -> Iterator[str]:
    """Context: the syntax tree drops comments, quotes, parentheses, trailing commas and line
    wrapping; imports and docstrings are normalised on top of it.

    1. A body that is not Python is hashed as its text.
    2. Parse it; a body that does not parse is refused, naming it.
    3. Its text: its imports, then every other statement of the tree, docstrings collapsed.
    Final: the hash of that text written each way of `TREE_TEXTS`; the first is its checksum.
    """
    if path.suffix != ".py":
        yield from _v1_digests(path)
        return
    try:
        tree = ast.parse(_text(path))
    except SyntaxError as error:
        raise exceptions.MigrationRefused(
            f"{path} is not Python that parses: {error}"
        ) from error
    _collapse_docstrings(tree)
    imports = _imports(tree)
    statements = [
        one for one in tree.body if not isinstance(one, (ast.Import, ast.ImportFrom))
    ]
    for text in TREE_TEXTS:
        normalised = "\n".join([*imports, *(_written(one, text) for one in statements)])
        yield hashlib.sha256(normalised.encode()).hexdigest()


DIGESTS: dict[str, Callable[[Path], Iterator[str]]] = {"v1": _v1_digests, "v2": _v2_digests}
"""Every checksum algorithm, by the prefix it writes: the digest it gives a body, then any other
it gave the same body before."""


class Manifest(DataTransferObject):
    """A bounded context's `meta_migration.json` in memory: its stores by name, and the `sum` that
    covers every step of every store.

        manifest = Manifest.read(Path("migrations/chat"), "chat")
        manifest.stores["main"].steps.append(step)
        manifest.write(Path("migrations/chat"))       its `sum` recomputed first
    """

    bounded_context: str
    stores: dict[str, StoreSteps]
    sum: str = ""

    @classmethod
    def checksum(cls, body: Path) -> str:
        """A body's checksum with the current algorithm, prefixed with its name — so `matches`
        still verifies it after the current algorithm changes.

            Manifest.checksum(Path("chat/main/0192…_add_read_at.py"))  ->  "v2:5e1f…"
        """
        return f"{ALGORITHM}:{next(DIGESTS[ALGORITHM](body))}"

    @classmethod
    def matches(cls, body: Path, recorded: str) -> bool:
        """Whether the body still is what `recorded` hashed, by the algorithm that hashed it and
        whichever Python ran it — never, for an algorithm this framework does not know."""
        algorithm, _, digest = recorded.partition(":")
        return algorithm in DIGESTS and digest in DIGESTS[algorithm](body)

    @classmethod
    def read(cls, folder: Path, bounded_context: str) -> "Manifest":
        """The bounded context's manifest; an empty one when the bounded context has no step yet.

            Manifest.read(Path("migrations/chat"), "chat")
                ->  Manifest(bounded_context="chat", stores={"main": StoreSteps(engine="alembic", …)}, …)
            Manifest.read(Path("migrations/new"), "billing")
                ->  Manifest(bounded_context="billing", stores={}, sum="")

        A file of another format, or written for another bounded context, is refused as
        `MigrationRefused` — each one has a folder of its own —, and so is one that does not
        read, as a merge half resolved leaves it: what is wrong is named, by its place.
        """
        path = folder / MANIFEST
        if not path.exists():
            return cls(bounded_context=bounded_context, stores={})
        try:
            written = json.loads(path.read_text(encoding="utf-8"))
            if written.get("format") != FORMAT or written.get("context") != bounded_context:
                raise exceptions.MigrationRefused(
                    f"{path} is format {written.get('format')} of bounded context "
                    f"{written.get('context')}; this code reads format {FORMAT} of bounded "
                    f"context {bounded_context} — a folder for each one, and the framework that "
                    "wrote it"
                )
            for store, entry in written.get("stores", {}).items():
                for step in entry.get("steps", []):
                    # What its place in the file says, so no step repeats it.
                    step |= {"bounded_context": bounded_context, "store": store}
            return cls.model_validate({**written, "bounded_context": bounded_context})
        except ValueError as error:
            raise exceptions.MigrationRefused(f"{path} does not read: {error}") from error

    def computed_sum(self) -> str:
        """The checksum of the whole manifest as its steps are now: one line per step —
        `store/id:checksum`, stores in name order, steps in chain order — hashed as `v1`.

        Context: two branches that each add a step change this one value, so they meet as a git
        conflict on the manifest rather than as two heads in production.
        """
        lines = [
            f"{store}/{step.id}:{step.checksum}"
            for store in sorted(self.stores)
            for step in self.stores[store].steps
        ]
        return f"{SUM_ALGORITHM}:{hashlib.sha256('\n'.join(lines).encode()).hexdigest()}"

    def write(self, folder: Path) -> None:
        """The manifest written to `<folder>/meta_migration.json`, its `sum` recomputed first —
        stores in name order, two-space indented, so the same steps always write the same file;
        `requires` and `irreversible` only where a step says them, so it stays short.
        """
        self.sum = self.computed_sum()
        raw = {
            "format": FORMAT,
            "context": self.bounded_context,
            "stores": {
                store: {
                    "engine": entry.engine,
                    "steps": [
                        step.model_dump(
                            mode="json",
                            exclude={"bounded_context", "store"},
                            exclude_defaults=True,
                        )
                        for step in entry.steps
                    ],
                }
                for store, entry in sorted(self.stores.items())
            },
            "sum": self.sum,
        }
        folder.mkdir(parents=True, exist_ok=True)
        (folder / MANIFEST).write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
