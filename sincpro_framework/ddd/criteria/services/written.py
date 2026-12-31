"""What a condition and a formula were written as, in a program that carries no source.

    WrittenModule.of(source)          the lambdas and the computations of a module, when it is packed
    carry({"shop.sales": written})    what that program reads them from, before it loads the project

Context: a condition (`lambda sale: sale.paid > 0`) and a formula (what a `@compute` method returns)
are read from their syntax tree, and a packed program has only compiled code: one whose sale was
read only once it was paid did not start. It carries the text of those functions with the place each
one had, and of nothing else: what a customer installs does not hold the code of the project.
"""

import ast
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from pydantic import TypeAdapter

from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class WrittenFunction(ImmutableDataTransferObject):
    """A function as its file had it: its text, and where it starts."""

    line: int
    column: int
    text: str


def _computes(node: ast.AST) -> bool:
    """Whether a function is marked with `@compute`: its return may be a formula."""
    if not isinstance(node, ast.FunctionDef):
        return False
    marks = [one.func if isinstance(one, ast.Call) else one for one in node.decorator_list]
    return any(
        (isinstance(mark, ast.Name) and mark.id == "compute")
        or (isinstance(mark, ast.Attribute) and mark.attr == "compute")
        for mark in marks
    )


def _outermost_lambdas(node: ast.AST) -> Iterator[ast.Lambda]:
    """Each lambda under `node`; one inside another travels with it."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.Lambda):
            yield child
        else:
            yield from _outermost_lambdas(child)


class WrittenModule(ImmutableDataTransferObject):
    """What a module wrote that is read from its text: its lambdas, and what it computes."""

    lambdas: tuple[WrittenFunction, ...] = ()
    computations: tuple[WrittenFunction, ...] = ()

    @classmethod
    def of(cls, source: str) -> "WrittenModule":
        """The ones of a module, from its source.

        readonly_when=lambda sale: When(sale.paid > 0, sale.lines)      a lambda, from its place
        @compute(lambda sale: sale.due, depends=lambda sale: sale.paid)
        def due_of(self) -> Decimal: return self.total - self.paid      a computation, whole
        """
        tree = ast.parse(source)
        lines = source.splitlines(keepends=True)
        lambdas = [
            WrittenFunction(
                line=one.lineno,
                column=one.col_offset,
                text=ast.get_source_segment(source, one) or "",
            )
            for one in _outermost_lambdas(tree)
        ]
        computations = []
        for one in ast.walk(tree):
            if isinstance(one, ast.FunctionDef) and _computes(one):
                first = one.decorator_list[0].lineno
                computations.append(
                    WrittenFunction(
                        line=first,
                        column=0,
                        text="".join(lines[first - 1 : one.end_lineno]),
                    )
                )
        return cls(lambdas=tuple(lambdas), computations=tuple(computations))

    def lambdas_on(self, line: int) -> list[ast.Lambda]:
        """Every lambda that starts on `line`, each node with the line and the column it had."""
        found: list[ast.Lambda] = []
        for one in self.lambdas:
            if not one.line <= line <= one.line + one.text.count("\n"):
                continue
            # Inside a parenthesis its text parses alone, wherever it is put.
            before = "\n" * (one.line - 1) + " " * one.column
            opened = f"({before}" if one.line > 1 else f"({before[1:]}"
            placed = ast.parse(f"{opened}{one.text}\n)", mode="eval")
            found += [
                node
                for node in ast.walk(placed)
                if isinstance(node, ast.Lambda) and node.lineno == line
            ]
        return found

    def computation_at(self, line: int) -> str | None:
        """The text of the computation whose first line, its mark's, is `line`."""
        return next((one.text for one in self.computations if one.line == line), None)


WRITTEN_MODULES = TypeAdapter(dict[str, WrittenModule])
"""What travels: what each module wrote, by its name."""

_carried: dict[str, WrittenModule] = {}
"""What this program carries, by the name of each module; empty where the source is at hand."""


def carry(modules: Mapping[str, WrittenModule]) -> None:
    """Read from here the conditions and the formulas of `modules`: their source is not there."""
    _carried.update(modules)


def carried_with(function: Callable[..., Any]) -> WrittenModule | None:
    """What is carried of the module `function` was written in; `None` when nothing is."""
    return _carried.get(getattr(function, "__module__", ""))
