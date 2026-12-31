"""The text of the conditions and the computations of a module, for a program with no source.

    WrittenModule.of(source)        the ones of a module, when the program is packed
    written.lambdas_on(152)         the ones a line had, read there again

Context: a condition (`lambda sale: sale.paid > 0`) and a formula (what a `@compute` method returns)
are read from their syntax tree, and a packed program has only compiled code: one whose sale was
read only once it was paid did not start. It carries the text of those functions with the place each
one had, and of nothing else: what a customer installs does not hold the code of the project.
"""

import ast
from collections.abc import Iterator
from io import StringIO

from pydantic import TypeAdapter

from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class WrittenFunction(ImmutableDataTransferObject):
    """A function as its file had it: its text, and where it starts."""

    line: int
    column: int
    text: str


def _computations(tree: ast.Module) -> Iterator[ast.FunctionDef]:
    """Each function marked with `@compute`, by the name the module gave it: its return may be a
    formula."""
    names = {
        one.asname or one.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for one in node.names
        if one.name == "compute"
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        marks = [
            one.func if isinstance(one, ast.Call) else one for one in node.decorator_list
        ]
        if any(
            (isinstance(mark, ast.Name) and mark.id in names)
            or (isinstance(mark, ast.Attribute) and mark.attr == "compute")
            for mark in marks
        ):
            yield node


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
        # The lines Python counts: a form feed ends none, as `str.splitlines` says it does.
        lines = StringIO(source, newline=None).readlines()
        lambdas = [
            WrittenFunction(
                line=one.lineno,
                column=one.col_offset,
                text=ast.get_source_segment(source, one) or "",
            )
            for one in _outermost_lambdas(tree)
        ]
        computations = []
        for one in _computations(tree):
            first = one.decorator_list[0].lineno
            text = "".join(lines[first - 1 : one.end_lineno])
            computations.append(WrittenFunction(line=first, column=0, text=text))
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
