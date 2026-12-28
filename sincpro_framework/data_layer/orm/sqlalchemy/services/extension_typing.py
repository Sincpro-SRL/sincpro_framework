"""The type of a stored row: the most derived extension it has, worked out when it is read.

    Move ← MoveDelivery ← MoveTracking        three classes, three tables, one id

    a row in move only                   →  Move
    a row in move and move_delivery      →  MoveDelivery
    a row in all three                   →  MoveTracking

There is no column that says it. `ExtensionType` is a SQL expression the mapper reads as the
discriminator of the root entity, and it is written when a statement is compiled from the
extensions registered *by then* — so a module installed after the core was mapped is part of the
answer without the core knowing it exists.

An extension whose columns live in the root's own table has no row to look for: it is present when
any column it owns is not NULL.
"""

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Column, String, Table, case, exists, literal, null, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.util import ClauseAdapter
from sqlalchemy.sql.visitors import InternalTraversal
from sqlalchemy.types import TypeEngine

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import ENGINES
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.entity.extensions import identity_of

STRICT: set[type] = set()
"""Roots that answer only themselves: a read of the root never returns an extension."""

TYPE_ATTRIBUTE = "_extension_type"
"""Where the expression is mapped on the record: not a field, never written or described."""

STORED_ATTRIBUTE = "extension_type"
"""The column a core may declare to store the type of each row, instead of working it out."""

HIDDEN = frozenset({TYPE_ATTRIBUTE, STORED_ATTRIBUTE})
"""Attributes the engine holds for the type of a row: not fields of the entity."""

STORED_TYPE: dict[type, Column[Any]] = {}
"""Per root, the column that stores the type of its rows, when its table declares one."""

ROOT_OF: dict[type, type] = {}
"""The entity at the top of each mapped class's chain of extensions: itself for a root, the one
whose rows it is read from for a consolidated class."""

PROOFS: dict[type, ColumnElement[bool]] = {}
"""Per extension, the condition that says a row of its root has it."""

STORED_IN: dict[type, tuple[Table, Column[Any] | None]] = {}
"""Where each extension lives: its table and, when the table is its own, its key column."""

CONSOLIDATED: dict[type, list[tuple[Table, Column[Any], tuple[str, ...], type]]] = {}
"""By consolidated class: each extension's table, its key, the fields of the class it holds and
the extension itself."""

MADE_OF: dict[type, tuple[type, ...]] = {}
"""By consolidated class: the entity and the extensions it is made of."""


def classes_of_row(entity: type) -> list[type]:
    """Every class a row `entity` is read from may have: `entity` first, then the root and
    whatever extends it, the deepest first.

        classes_of_row(MoveDelivery)   ->  [MoveDelivery, Move, MoveTracking, MoveFiscal]
        classes_of_row(MoveAll)        ->  [MoveAll, Move, MoveTracking, …]    a consolidated class
        classes_of_row(Partner)        ->  [Partner]                           nothing extends it
    """
    root = ROOT_OF.get(entity, entity)
    others = [root, *(one.entity for one in extensions.chain(root, root))]
    return [entity, *(one for one in others if one is not entity)]


def refuse_another_class(entity: type, records: Iterable[Any]) -> None:
    """The records of a read of an extension are of its class.

        an order two modules extend, in hand in this unit of work as OrderDelivery
        unit.get(OrderFiscal, order.id)   ->  ProgrammingError, naming how to go on with it

    Context: a session holds one object per row, whatever class it is read as, so the row of a
    record in hand as one extension comes back as that object to whoever reads another.
    """
    if entity not in PROOFS:
        return
    for one in records:
        if not isinstance(one, entity):
            identity = getattr(one, identity_name(type(one)))
            raise exceptions.ProgrammingError(
                f"this unit of work holds {ROOT_OF[entity].__name__} {identity} as "
                f"{type(one).__name__}, and one object stands for a record in it: go on with it "
                f"as {entity.__name__} through extend(record, {entity.__name__}), or read a "
                "Consolidated class of both"
            )


def has_the_row_of(
    root_table: Table, table: Table, *such_that: ColumnElement[bool]
) -> ColumnElement[bool]:
    """Whether the root's row has a row in the extension's own table — one that holds what
    `such_that` says, when the table is shared by several extensions."""
    key = list(table.primary_key.columns)[0]
    root_key = list(root_table.primary_key.columns)[0]
    return exists(select(literal(1)).where(key == root_key, *such_that).correlate(root_table))


def register(
    entity: type, proof: ColumnElement[bool], table: Table, key: Column[Any] | None
) -> None:
    """Notes how a row of the root is recognised as `entity`, and where `entity` is stored."""
    PROOFS[entity] = proof
    STORED_IN[entity] = (table, key)
    # A compiled `select(Root)` is keyed by the mapper, not by what the mapper reads: one
    # compiled before this extension existed would go on answering without it.
    for engine in ENGINES:
        engine.clear_compiled_cache()


Entities = type
"""`type` is the name of the SQL type inside `ExtensionType`; this one stays the builtin."""


class ExtensionType(ColumnElement[Any]):
    """The identity of the most derived class the row of `row_key` has.

    ExtensionType(move.c.id, Move)                  a row of move
    the same, read through aliased(Move)            the rows of the alias: SQLAlchemy puts the
                                                    alias's key in `row_key`
    """

    type: TypeEngine[Any] = String()
    inherit_cache: bool | None = True
    _traverse_internals: list[Any] = [("row_key", InternalTraversal.dp_clauseelement)]

    def __init__(
        self, row_key: ColumnElement[Any], root: Entities, within: Entities | None = None
    ) -> None:
        """`row_key` is the key column of the root's table; `root` the chain's top entity;
        `within` the class being read (the root when not given) — only it and what extends it
        are candidates."""
        super().__init__()
        self.row_key: Any = row_key
        self.root = root
        self.within: Entities = within or root

    def of_its_row(self, expression: ColumnElement[Any]) -> ColumnElement[Any]:
        """An expression over the root's table, about the row of `row_key`: the same one, unless
        the class is read through an alias or a subquery of the table."""
        read_from = self.row_key.table
        if isinstance(read_from, Table):
            return expression
        return ClauseAdapter(read_from).traverse(expression)

    def _gen_cache_key(self, anon_map: Any, bindparams: Any) -> tuple[Any, ...]:
        """The statement-cache key: whose row it is, the classes, the root's mode (strict,
        stored) and the identities registered now — so a compiled statement never outlives a new
        extension."""
        # The statement is compiled from what is registered, so what is registered is part
        # of its identity: a module installed later never meets a stale compiled statement.
        known = tuple(one.identity for one in extensions.chain(self.root, self.root))
        return (
            self.__class__,
            self.row_key._gen_cache_key(anon_map, bindparams),
            self.root.__qualname__,
            self.within.__qualname__,
            self.root in STRICT,
            self.root in STORED_TYPE,
            known,
        )


def fallback_type(within: Entities) -> ColumnElement[Any]:
    """The type of a row nothing says is any of the classes asked about: the class read, whose
    rows are what the statement reads — or `NULL` for one whose columns are in the table of what
    it extends, where a row that holds none of them is not one of its own."""
    _, key = STORED_IN.get(within, (None, within))
    return null() if key is None else literal(identity_of(within), String())


def derived(root: Entities, within: Entities | None = None) -> ColumnElement[Any]:
    """The type of a row worked out from the rows that exist: what `ExtensionType` is when the
    table stores nothing, and what `reclassify` writes when it does.

        derived(Move)
            ->  CASE WHEN EXISTS (… move_tracking …) THEN 'billing.MoveTracking'
                     WHEN EXISTS (… move_delivery …) THEN 'billing.MoveDelivery'
                     ELSE 'billing.Move' END
        derived(Partner)   ->  'contacts.Partner', a literal: nothing extends it

    The deepest extension is asked first, so a row answers the most derived class it has;
    `within` starts the choice lower down the chain.
    """
    within = within or root
    branches = [
        (PROOFS[one.entity], literal(one.identity, String()))
        for one in extensions.chain(root, within)
    ]
    if not branches:
        return literal(identity_of(within), String())
    return case(*branches, else_=fallback_type(within))


@compiles(ExtensionType)
def compile_extension_type(element: ExtensionType, compiler: Any, **kw: Any) -> str:
    """The SQL an `ExtensionType` compiles to, from what is registered at compile time.

    1. A strict root: the identity of the class read, a literal — never an extension.
    2. No stored type column: `derived` — a CASE over each extension's proof.
    3. A stored type column: only the extensions sharing the root's table (no row of their
       own) are worked out; otherwise the stored value, when it names the class read or one
       below it.
    Final: the class read itself, for a value of a class no longer installed (`fallback_type`) — all
    of it about the row the element names, whatever alias it is read through.

        select(Move) on a row in move and move_delivery   ->  'MoveDelivery'
    """
    # Reading from an extension decides only among that extension and what extends it: a sibling
    # with a row of its own is another kind of the same record, not a level below this one.
    root, within = element.root, element.within
    if root in STRICT:
        return compiler.process(literal(identity_of(within), String()), **kw)
    stored = STORED_TYPE.get(root)
    if stored is None:
        return compiler.process(element.of_its_row(derived(root, within)), **kw)
    # The table stores the type: only an extension with no row of its own is worked out. A value
    # of a class no longer installed, or outside what is read from, falls back to the level.
    below = extensions.chain(root, within)
    shared = [
        (PROOFS[one.entity], literal(one.identity, String()))
        for one in below
        if STORED_IN[one.entity][1] is None
    ]
    resolved = case(
        *shared,
        (stored.in_([identity_of(within), *(one.identity for one in below)]), stored),
        else_=fallback_type(within),
    )
    return compiler.process(element.of_its_row(resolved), **kw)
