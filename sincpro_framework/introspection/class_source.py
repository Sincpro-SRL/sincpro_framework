"""The source of a class, parsed and never run: where it is, what its docstring says it is for, its
methods, and which class's method a call through `self` reaches.

    class_tree(IssueInvoice)                    ->  its ClassDef; None with no source to read
    location_of(IssueInvoice)                   ->  "billing/services/issue_invoice.py:14"
    purpose_of(IssueInvoice)                    ->  "Issue an invoice for a customer."
    dispatched(IssueInvoice, "_payment")        ->  (Payments, "_payment", its FunctionDef)
    reached_from(IssueInvoice, <execute>)       ->  execute, then every method it calls on itself

Context: a module is parsed once however many of its classes are read (`classes_in`); whoever reads
many classes clears that memory when it is done.
"""

import ast
import inspect
import re
import sys
import textwrap
from collections import ChainMap
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any


def held_by_self(node: ast.expr) -> str | None:
    """`repository` of `self.repository` — `None` for anything else."""
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    ):
        return node.attr
    return None


class _ClassIndex(ast.NodeVisitor):
    """Every class a module's source defines, by its qualified name as Python writes it —
    `Outer.Inner`, `composed.<locals>.Invoice` —; more than one when a name is defined again.
    """

    def __init__(self, module: ast.Module) -> None:
        self.classes: dict[str, list[ast.ClassDef]] = {}
        self._path: list[str] = []
        self.visit(module)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._path += [node.name, "<locals>"]
        self.generic_visit(node)
        del self._path[-2:]

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._path.append(node.name)
        self.classes.setdefault(".".join(self._path), []).append(node)
        self.generic_visit(node)
        self._path.pop()


@lru_cache(maxsize=256)
def classes_in(source: str) -> Mapping[str, list[ast.ClassDef]]:
    """The classes of a module's source, parsed once however many of them a map reads —
    `architecture_of` lets go of them when its map is written."""
    return _ClassIndex(ast.parse(source)).classes


def _first_line(node: ast.ClassDef) -> int:
    """The line a class starts on, its first decorator's when it has one — as `inspect` counts."""
    return node.decorator_list[0].lineno if node.decorator_list else node.lineno


def _class_definition(owner: type) -> ast.ClassDef | None:
    """The `ClassDef` of `owner` in its module's source; `None` when there is no source, or it
    defines no class of that name.

    1. The one class of that qualified name.
    2. Several — a class defined again, or once per branch —: the one `inspect` says is running.
    """
    try:
        source = inspect.getsource(sys.modules[owner.__module__])
        candidates = classes_in(source).get(owner.__qualname__, [])
        if len(candidates) < 2:
            return candidates[0] if candidates else None
        line = inspect.getsourcelines(owner)[1]
    except (KeyError, OSError, TypeError, SyntaxError):
        return None
    return next((one for one in candidates if _first_line(one) == line), None)


def class_tree(owner: type) -> ast.AST | None:
    """The `ClassDef` of `owner`, from its module parsed whole so indentation never trips it —
    or its own source alone when the module does not name it; `None` with no source to read.
    """
    definition = _class_definition(owner)
    if definition is not None:
        return definition
    try:
        return ast.parse(textwrap.dedent(inspect.getsource(owner)))
    except (OSError, TypeError, SyntaxError):
        return None


def _relative(path: Path, line: int) -> str:
    """`path:line`, the path relative to the working directory when under it."""
    try:
        path = path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        pass
    return f"{path.as_posix()}:{line}"


def location_of(owner: type) -> str | None:
    """`path:line` of `owner`, relative to the working directory when under it."""
    definition = _class_definition(owner) if isinstance(owner, type) else None
    try:
        path = Path(inspect.getsourcefile(owner) or "")
        line = _first_line(definition) if definition else inspect.getsourcelines(owner)[1]
    except (OSError, TypeError):
        return None
    return _relative(path, line)


def declared_at(at: str) -> str | None:
    """Where a rule was declared (`/abs/path.py:12`), relative to the working directory when
    under it; `None` when nothing says."""
    path, _, line = at.rpartition(":")
    return _relative(Path(path), int(line)) if path and line.isdigit() else None


def first_sentence(doc: str) -> str:
    """The first sentence of a docstring's first paragraph, its lines joined — what a reader
    takes the class to be for."""
    paragraph = " ".join(doc.strip().split("\n\n")[0].split())
    found = re.search(r"^(.+?[.!?])(?:\s|$)", paragraph)
    return found.group(1) if found else paragraph


def _documents_fields(purpose: str | None) -> bool:
    """Whether a docstring's first sentence documents a field (``id``: the due's.) rather than
    saying what the class is for."""
    return bool(purpose) and re.match(r"^`{1,2}\w+`{1,2}\s*:", purpose or "") is not None


def purpose_of(owner: type, member: str | None = None) -> str | None:
    """The first sentence of `owner`'s own docstring — or, with `member`, of that method's —;
    `None` for an inherited one, one a dataclass wrote (`Invoice(id, total)`), one that opens
    with its steps (`1. Who reviews …`: how, not what for), or one that documents a field."""
    if member is not None:
        method = inspect.unwrap(vars(owner).get(member, None) or (lambda: None))
        doc = getattr(method, "__doc__", None)
    else:
        doc = vars(owner).get("__doc__")
        if any(doc == vars(base).get("__doc__") for base in owner.__mro__[1:]):
            doc = None
    doc = inspect.cleandoc(doc) if isinstance(doc, str) else None
    if not doc or not doc.strip() or doc.startswith(f"{owner.__name__}("):
        return None
    if re.match(r"^(?:\d+(?:\.\d+)*\.|[-*•])\s", doc.strip()):
        return None
    purpose = first_sentence(doc)
    return None if _documents_fields(purpose) else purpose


def methods_of(tree: ast.AST) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """The methods a class's own body defines, by name."""
    body = tree if isinstance(tree, ast.ClassDef) else None
    if body is None:
        body = next((one for one in ast.walk(tree) if isinstance(one, ast.ClassDef)), None)
    if body is None:
        return {}
    return {
        one.name: one
        for one in body.body
        if isinstance(one, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def module_names(classes: Iterable[type]) -> Mapping[str, Any]:
    """The globals of the modules `classes` are defined in, the first class's first — where
    the names their source uses resolve."""
    return ChainMap(
        *(
            vars(sys.modules[one.__module__])
            for one in dict.fromkeys(classes)
            if one.__module__ in sys.modules
        )
    )


Method = tuple[type, str, ast.FunctionDef | ast.AsyncFunctionDef]
"""A method as read: the class whose source defines it, its name, its parsed body."""


def dispatched(owner: type, name: str, after: type | None = None) -> Method | None:
    """The method `self.<name>` runs on `owner` — or `super().<name>` from a method of
    `after`: the first class past it in the MRO —, read from the class that defines it;
    `None` when that is the framework's own, or has no source to read."""
    order = owner.__mro__
    if after is not None and after in order:
        order = order[order.index(after) + 1 :]
    definer = next((base for base in order if name in vars(base)), None)
    if (
        definer is None
        or definer is object
        or definer.__module__.startswith(("sincpro_framework", "typing"))
    ):
        return None
    tree = class_tree(definer)
    method = methods_of(tree).get(name) if tree is not None else None
    return None if method is None else (definer, name, method)


def reached_from(owner: type, start: Method) -> list[Method]:
    """`start` and every method it calls, at any depth, in the order first reached — each as
    Python dispatches it on `owner`: `self.<name>(…)` from the top of the MRO, so a subclass's
    override; `super().<name>(…)` from past the class of the method that calls it;
    `super(Named, self).<name>(…)` from past `Named`."""
    reached = [start]
    for definer, _, method in reached:
        module = module_names([definer])
        for node in ast.walk(method):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            called = node.func
            above = (
                isinstance(called.value, ast.Call)
                and isinstance(called.value.func, ast.Name)
                and called.value.func.id == "super"
            )
            if held_by_self(called) is None and not above:
                continue
            past: type | None = None
            if above and isinstance(called.value, ast.Call):
                named = called.value.args[0] if called.value.args else None
                past = (
                    definer
                    if named is None
                    else module.get(named.id) if isinstance(named, ast.Name) else None
                )
                if not isinstance(past, type):
                    continue  # a super() the source cannot place is no edge
            found = dispatched(owner, called.attr, past)
            if found is not None and all(
                (one[0], one[1]) != (found[0], found[1]) for one in reached
            ):
                reached.append(found)
    return reached
