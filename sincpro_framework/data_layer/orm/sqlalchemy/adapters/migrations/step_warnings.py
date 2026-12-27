"""What a step's body would lose, or fail at on a table with rows — read from its source, nothing
runs."""

import ast
from collections.abc import Iterator
from pathlib import Path


def _argument(call: ast.Call, position: int) -> str:
    """The name of a table or a column as the body gives it: its text, or the expression that
    computes it."""
    if len(call.args) <= position:
        return "?"
    argument = call.args[position]
    return (
        str(argument.value) if isinstance(argument, ast.Constant) else ast.unparse(argument)
    )


def _operations(
    node: ast.AST, table: str | None = None
) -> Iterator[tuple[ast.Call, str | None]]:
    """Every call in the order it is written, with the table of the `batch_alter_table` block it
    is in — whose operations do not name one."""
    for child in ast.iter_child_nodes(node):
        inside = table
        if isinstance(child, ast.With):
            opened = child.items[0].context_expr
            if (
                isinstance(opened, ast.Call)
                and isinstance(opened.func, ast.Attribute)
                and opened.func.attr == "batch_alter_table"
            ):
                inside = _argument(opened, 0)
        if isinstance(child, ast.Call):
            yield child, inside
        yield from _operations(child, inside)


def _refuses_existing_rows(column: ast.expr) -> bool:
    """Whether a new `Column(...)` is NOT NULL and gives the rows already there no value."""
    if not isinstance(column, ast.Call):
        return False
    options = {keyword.arg: keyword.value for keyword in column.keywords}
    nullable = options.get("nullable")
    return (
        isinstance(nullable, ast.Constant)
        and nullable.value is False
        and "server_default" not in options
    )


def step_warnings(body: Path) -> list[str]:
    """What to look at in the `upgrade` of a step, as sentences.

        op.drop_column("invoice", "total")
            ->  ["drops column invoice.total with everything it holds"]

    1. Every operation of `upgrade`, in order: a table or a column it drops, a column it adds
       that a table with rows would refuse.
    Final: a table that loses a column and gains another, which is how a rename is written when
    nobody says it is one.
    """
    module = ast.parse(body.read_text(encoding="utf-8"))
    warnings: list[str] = []
    added: dict[str, list[str]] = {}
    dropped: dict[str, list[str]] = {}
    for upgrade in module.body:
        if not isinstance(upgrade, ast.FunctionDef) or upgrade.name != "upgrade":
            continue
        for call, batch_table in _operations(upgrade):
            operation = call.func.attr if isinstance(call.func, ast.Attribute) else ""
            table = batch_table or _argument(call, 0)
            position = 0 if batch_table else 1
            if operation == "drop_table":
                warnings.append(f"drops table {_argument(call, 0)} with everything it holds")
            elif operation == "drop_column":
                column = _argument(call, position)
                dropped.setdefault(table, []).append(column)
                warnings.append(f"drops column {table}.{column} with everything it holds")
            elif operation == "add_column" and len(call.args) > position:
                declared = call.args[position]
                column = _argument(declared, 0) if isinstance(declared, ast.Call) else "?"
                added.setdefault(table, []).append(column)
                if _refuses_existing_rows(declared):
                    warnings.append(
                        f"adds {table}.{column} NOT NULL without a server_default: it fails when "
                        "the table has rows"
                    )
    for table in dropped.keys() & added.keys():
        warnings.append(
            f"drops {table}.{', '.join(dropped[table])} and adds {table}."
            f"{', '.join(added[table])}: when it is a rename, "
            "alter_column(new_column_name=...) preserves what the column holds"
        )
    return warnings
