"""Data filters executed by SQLAlchemy, on every session of the process: each ORM statement
carries the active filters as `with_loader_criteria` — a bulk `UPDATE` or `DELETE` what they let
write —, and each flush stamps and checks what it writes, a stored record against the values it
had (SQLAlchemy's history of it), and what the records point at within reach — read in one
statement per aggregate.

    with DataFilters.applied(tenant_filter):
        session.execute(select(Invoice))         ->  … WHERE invoice.tenant_id IN (…)

Context: the listeners hang on `Session` once, when the ORM package is imported — before any
`Database` exists —, so no session reads around a filter: one a `Database` opens adds its own
filters (`Session.info`), any other honours the ones applied to the execution. `text()`, a Core
statement on a `Table` and an ORM `insert()` are not filtered.
"""

from typing import Any, cast

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.sql import visitors

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import FILTERS
from sincpro_framework.data_layer.orm.sqlalchemy.services import sql_translator
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.repositories.data_filters import DataFilters

NONE = DataFilters()
"""The filters of a session no `Database` opened: only what the execution applies."""


def filters_of(session: Session) -> DataFilters:
    """The data filters a session follows."""
    return session.info.get(FILTERS) or NONE


def clause_for(
    filters: DataFilters, model: type, active: list[Any] | None = None, writing: bool = False
) -> Any:
    """Context: a filter naming a field the model cannot answer is refused, never dropped — a
    filter silently left out reads wide. `writing`: what a bulk write may reach, which a filter
    may keep narrower than what a read sees."""
    expression = (
        filters.write_expression_for(model, active=active)
        if writing
        else filters.expression_for(model, active=active)
    )
    if expression is None:
        return None
    accepted, dropped = ModelIntrospection.describe(model).accept(expression)
    if dropped or accepted is None:
        raise exceptions.ProgrammingError(
            f"{model.__name__} cannot answer the data filters "
            f"({', '.join(one.field for one in dropped) or 'nothing survived'}); "
            "reading it wide is not an option"
        )
    return sql_translator.where_clause(model, accepted)


def read_clause(filters: DataFilters, model: type) -> Any:
    """What `filters` let a read of `model` see, as a clause over its table — `None` when none of
    them filters it.

    For a table a statement reads and `with_loader_criteria` does not reach: one inside the
    `EXISTS` of a filter that crosses a relation, or joined as a plain alias, where the statement
    puts the clause itself, re-pointed at the alias. The ORM's own aliases are not used for that,
    because SQLAlchemy adds a fixed criteria to the `ON` of an alias joined by an explicit
    condition without re-pointing it at the alias.
    """
    active = filters.active()
    return clause_for(filters, model, active) if active else None


def _classes_in(state: ORMExecuteState) -> set[type]:
    """Context: a capped count reads the entity inside a subquery, where `all_mappers` does not
    look."""
    classes = {mapper.class_ for mapper in state.all_mappers}
    for element in visitors.iterate(cast(Any, state.statement)):
        annotations = getattr(element, "_annotations", None)
        if annotations and "parentmapper" in annotations:
            classes.add(annotations["parentmapper"].class_)
    return classes


@event.listens_for(Session, "do_orm_execute")
def _filtered_statement(state: ORMExecuteState) -> None:
    """Context: a column refreshed on a record already read is left alone — the record was
    filtered when it was read."""
    if state.is_column_load or not (state.is_select or state.is_update or state.is_delete):
        return
    filters = filters_of(state.session)
    active = filters.active()
    if not active:
        return
    writing = state.is_update or state.is_delete
    options = [
        with_loader_criteria(model, clause, include_aliases=True)
        for model in _classes_in(state)
        if (clause := clause_for(filters, model, active, writing)) is not None
    ]
    if options:
        state.statement = state.statement.options(*options)


def _changed(record: Any) -> frozenset[str]:
    """The attributes this flush changes of a stored record."""
    return frozenset(
        attribute.key
        for attribute in inspect(record).attrs
        if attribute.history.has_changes()
    )


PENDING_REFERENCES = "sincpro_pending_references"
"""Where a session holds what its flushes pointed at, until its transaction commits."""


def _found_in(session: Session) -> Any:
    """What a data filter asks of this session about the records a write points at: which of
    `ids` of `aggregate` it holds answering `criteria` — that criteria alone, read in one
    statement past the filters of the block in play. An aggregate this database does not map is
    no one's to judge here.
    """

    def found(aggregate: type, criteria: Criteria, ids: set[Any]) -> set[Any]:
        if inspect(aggregate, raiseerr=False) is None:
            return set(ids)
        meta = ModelIntrospection.describe(aggregate)
        identity = getattr(aggregate, meta.identity)
        statement = select(identity).where(identity.in_(list(ids)))
        accepted, dropped = meta.accept(criteria.expression)
        if dropped:
            raise exceptions.ProgrammingError(
                f"{aggregate.__name__} cannot answer what a data filter requires of the records "
                f"a write points at ({', '.join(one.field for one in dropped)})"
            )
        where = sql_translator.where_clause(aggregate, accepted)
        if where is not None:
            statement = statement.where(where)
        active = [one.key for one in filters_of(session).active()]
        with DataFilters.disabled(*active), session.no_autoflush:
            return set(session.scalars(statement))

    return found


def _stored(record: Any, names: frozenset[str]) -> dict[str, Any]:
    """The values `names` had before this flush, for the ones it changes — read from
    SQLAlchemy's history of the record."""
    attributes = inspect(record).attrs
    return {
        name: history.deleted[0]
        for name in names
        if name in attributes and (history := attributes[name].history).deleted
    }


@event.listens_for(Session, "before_flush")
def _filtered_flush(session: Session, _context: Any, _instances: Any) -> None:
    """Context: a write lands only where its reader could see it, whichever door it took,
    never changes what a filter holds once stored, and points only at what is within reach."""
    filters = filters_of(session)
    if not filters.active():
        return
    created = list(session.new)
    changed = [one for one in session.dirty if session.is_modified(one)]
    filters.check_writes(created, True)
    for one in changed:
        filters.check_write(one, False, _stored(one, filters.immutable_fields(type(one))))
    filters.check_writes(list(session.deleted), False)
    session.info.setdefault(PENDING_REFERENCES, []).extend(
        filters.references_of(
            [*((one, None) for one in created), *((one, _changed(one)) for one in changed)]
        )
    )


@event.listens_for(Session, "before_commit")
def _references_at_commit(session: Session) -> None:
    """Context: what a transaction points at is judged when it commits — a deferred foreign key
    —, so a record and the one it names are written in either order, in one save or several.
    With filters active, what the commit would flush is flushed first, so it is judged too; a
    refusal leaves the commit undone."""
    if filters_of(session).active():
        session.flush()
    pending = session.info.pop(PENDING_REFERENCES, None)
    if pending:
        DataFilters.refuse_out_of_reach(pending, _found_in(session))


@event.listens_for(Session, "after_soft_rollback")
def _references_dropped(session: Session, _previous: Any) -> None:
    """What a transaction rolled back pointed at is no one's to judge."""
    session.info.pop(PENDING_REFERENCES, None)
