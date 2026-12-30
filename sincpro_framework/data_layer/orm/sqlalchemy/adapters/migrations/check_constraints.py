"""The CHECK constraints a chain declares, compared with the ones its store has — an Alembic
plugin, so a new step writes the difference and `check` reports it.

Context: Alembic compares a CHECK by its name only, when asked to, and never its condition: a new
value of an `Enum(native_enum=False, create_constraint=True)` changes nothing but the condition.
PostgreSQL stores a condition rewritten — `total BETWEEN 1 AND 5` as `total >= 1 AND total <= 5`
— so the declared one is given to a temporary table and read back as PostgreSQL writes it; the
table is undone. SQLite stores the text it was given. On any other engine only the names are
compared.

A CHECK without a name is not compared: nothing tells which one of the store it is.
"""

from collections.abc import Iterator, Mapping
from typing import Any

from alembic.autogenerate.api import AutogenContext
from alembic.operations import ops
from alembic.runtime.plugins import Plugin
from alembic.util import PriorityDispatchResult
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Connection,
    Dialect,
    Enum,
    MetaData,
    String,
    Table,
    TypeDecorator,
    inspect,
    text,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.schema import AddConstraint
from sqlalchemy.sql.naming import conv
from sqlalchemy.types import TypeEngine

CHECK_CONSTRAINTS_PLUGIN = "sincpro_framework.check_constraints"

COMPARISON_TABLE = "sincpro_check_constraint_comparison"
"""The temporary table a declared condition is given to; it lives inside one savepoint."""


def _checks_of(table: Table) -> Iterator[CheckConstraint]:
    """Every CHECK of a table: its own, the ones its columns declare and the ones their types
    bring."""
    for constraint in table.constraints:
        if isinstance(constraint, CheckConstraint):
            yield constraint
    for column in table.columns:
        for constraint in column.constraints:
            if isinstance(constraint, CheckConstraint):
                yield constraint


def _declared_checks(table: Table, dialect: Dialect) -> dict[str | None, CheckConstraint]:
    """The CHECKs this store is given for the table, by the name it knows each by; `None` stands
    for the ones without a name.

    Context: some are for one kind of store only — `ddl_if(dialect="postgresql")`, the CHECK of a
    `Boolean` where there is no such type —, so SQLAlchemy is asked what it would create.
    """
    compiler: Any = dialect.ddl_compiler(dialect, None)  # type: ignore[arg-type]
    declared: dict[str | None, CheckConstraint] = {}
    for constraint in _checks_of(table):
        if not constraint._should_create_for_compiler(compiler):
            continue
        name = None
        if constraint.name is not None:
            name = dialect.identifier_preparer.format_constraint(
                constraint, _alembic_quote=False
            )
        declared[name] = constraint
    return declared


def _comparable(condition: str) -> list[str]:
    """A condition without what is no difference: its spacing, and the `%` Alembic doubles when
    it writes a step for a driver whose parameters start with one."""
    return condition.replace("%%", "%").split()


def _as_postgresql_writes_them(
    connection: Connection, stored_table: Table, checks: Mapping[str, CheckConstraint]
) -> dict[str, str]:
    """Each condition as PostgreSQL stores it over the stored columns; one the stored columns
    cannot hold is left out.

        {"ck_invoice_total": CheckConstraint("total BETWEEN 1 AND 5")}
            ->  {"ck_invoice_total": "total >= 1::numeric AND total <= 5::numeric"}

    1. A savepoint, and a temporary table with the stored columns.
    2. Each CHECK added to it, in a savepoint of its own.
    3. They are read back.
    Final: the savepoint is undone, and the table with it.
    """
    columns_of = connection.dialect.identifier_preparer.format_table(stored_table)
    comparison = Table(COMPARISON_TABLE, MetaData())
    savepoint = connection.begin_nested()
    try:
        connection.execute(
            text(f"CREATE TEMPORARY TABLE {COMPARISON_TABLE} (LIKE {columns_of})")
        )
        for name, check in checks.items():
            constraint = CheckConstraint(check.sqltext, name=conv(name), table=comparison)
            try:
                with connection.begin_nested():
                    connection.execute(AddConstraint(constraint))
            except DBAPIError:
                continue
        written = inspect(connection).get_check_constraints(COMPARISON_TABLE)
    finally:
        savepoint.rollback()
    return {str(one["name"]): one["sqltext"] for one in written}


def _changed(
    connection: Connection,
    stored_table: Table,
    declared: Mapping[str, CheckConstraint],
    stored: Mapping[str, str],
) -> set[str]:
    """The names whose declared condition is not the one the store has."""
    if not declared:
        return set()
    if connection.dialect.name == "postgresql":
        written = _as_postgresql_writes_them(connection, stored_table, declared)
    elif connection.dialect.name == "sqlite":
        compiler: Any = connection.dialect.statement_compiler(connection.dialect, None)
        written = {
            name: compiler.process(check.sqltext, include_table=False, literal_binds=True)
            for name, check in declared.items()
        }
    else:
        return set()
    return {
        name
        for name in declared
        if name not in written or _comparable(written[name]) != _comparable(stored[name])
    }


def _without_its_check(type_: TypeEngine[Any], dialect: Dialect) -> TypeEngine[Any]:
    """The type of a column a step adds or alters, without the CHECK it brings: that one is
    written on its own.

        Enum("draft", "done", native_enum=False, create_constraint=True)  ->  String(5)

    Context: Alembic creates the CHECK of a type along with the column, so writing both would
    create it twice, and undoing the step would drop the column and leave its CHECK behind.
    """
    implemented = (
        type_.load_dialect_impl(dialect) if isinstance(type_, TypeDecorator) else type_
    )
    if isinstance(implemented, Boolean) and implemented.create_constraint:
        return Boolean()
    native = (
        isinstance(implemented, Enum)
        and implemented.native_enum
        and dialect.supports_native_enum
    )
    if isinstance(implemented, Enum) and implemented.create_constraint and not native:
        return String(implemented.length)
    return type_


def compare_check_constraints(
    context: AutogenContext,
    operations: ops.ModifyTableOps,
    schema: str | None,
    table_name: str,
    stored_table: Table | None,
    declared_table: Table | None,
) -> PriorityDispatchResult:
    """Adds to a table's changes the CHECKs to drop, to change and to create.

    1. A table no longer declared: its CHECKs go with it.
    2. A new table: the CHECKs its columns declare, which the step that creates it does not
       write.
    3. Any other: every column added or altered is given its type without its CHECK, and the
       CHECKs are compared by name, then by condition.
       3.1 One the store has and nobody declares is dropped, unless the table declares one
           without a name — it could be that one.
       3.2 One that differs is dropped and created again.
       3.3 One the store lacks is created.
    """
    connection, dialect, inspector = context.connection, context.dialect, context.inspector
    if declared_table is None or connection is None:
        return PriorityDispatchResult.CONTINUE

    declared = _declared_checks(declared_table, dialect)
    named = {name: check for name, check in declared.items() if name is not None}
    if stored_table is None:
        operations.ops += [
            ops.AddConstraintOp.from_constraint(check)
            for check in named.values()
            if check not in declared_table.constraints
        ]
        return PriorityDispatchResult.CONTINUE

    for operation in operations.ops:
        if isinstance(operation, ops.AddColumnOp):
            operation.column = operation.column._copy()
            operation.column.type = _without_its_check(operation.column.type, dialect)
        elif isinstance(operation, ops.AlterColumnOp) and operation.modify_type is not None:
            operation.modify_type = _without_its_check(operation.modify_type, dialect)

    stored = {
        str(one["name"]): one["sqltext"]
        for one in inspector.get_check_constraints(table_name, schema=schema)
        if one["name"] is not None
    }
    in_both = {name: check for name, check in named.items() if name in stored}
    changed = _changed(connection, stored_table, in_both, stored)
    for name, condition in stored.items():
        if name in named and name not in changed:
            continue
        if name not in named and None in declared:
            continue
        reflected = CheckConstraint(text(condition), name=conv(name), table=stored_table)
        if context.run_object_filters(
            reflected, conv(name), "check_constraint", True, named.get(name)
        ):
            operations.ops.append(ops.DropConstraintOp.from_constraint(reflected))
    for name, check in named.items():
        if name in changed or name not in stored:
            operations.ops.append(ops.AddConstraintOp.from_constraint(check))
    return PriorityDispatchResult.CONTINUE


def setup(plugin: Plugin) -> None:
    """What Alembic calls to register the comparison."""
    plugin.add_autogenerate_comparator(compare_check_constraints, "table", "checkconstraints")
