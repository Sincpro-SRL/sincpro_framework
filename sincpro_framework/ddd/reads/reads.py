"""The reads of one aggregate, written once: `Get`, `GetMany`, `LiteralSearch`, `Search`,
`Export` and `PreviewEntity`, answered by one Feature that reads what the entity answers about itself: its
`DEFAULT_*` class methods (the key, what a record brings, the order, how a text finds it).

    class ResponseAccount(ResponseRecord):
        account: Account

    class ResponseAccounts(ResponseRecords):
        accounts: list[Account]

    class ResponseListAccounts(ResponsePaginatedQuery):
        accounts: list[Account]

    class QueryGetAccount(Get[Account, ResponseAccount]):                   one record, as the entity reads it
        pass

    class QueryGetManyAccounts(GetMany[Account, ResponseAccounts]):         several, by identity
        pass

    class QueryFindAccounts(LiteralSearch[Account, ResponseListAccounts]):  a select's literal
        pass

    class QueryListAccounts(Search[Account, ResponseListAccounts]):         a page by criteria
        pass

    class QueryPreviewAccount(PreviewEntity[Account, ResponsePreviewAccount]):    a form's question
        pass

    class QueryAccountEvents(DomainEvents[Account, ResponseAccountEvents]):  its events, oldest first
        pass

    class QueryExportAccounts(Export[Account, Streamed]):                   every one, as a file
        pass

    @accounting.feature(
        [QueryGetAccount, QueryGetManyAccounts, QueryFindAccounts, QueryListAccounts]
    )
    class AccountReads(EntityReads[Account]):
        pass

Context: the DTO names the entity and the response in its base, so one Feature answers any of
them and a project names its own DTOs. Each read is a method (`get`, `get_many`,
`literal_search`, `search`, `preview`, `domain_events`): override one and call `super()` to act before or after it.
`reads_from` is the repository, the dependency named `repository` unless overridden. Nothing here is required: a
Feature written by hand with `matching`, `detail_of` and `repository.search` does the same.

**The caller's criteria wins, part by part.** What the entity answers is the default; every
part the caller's `criteria` names (`specification`, `order`, `pagination`, …) replaces it,
and its `where` adds to the read's own filter (`Criteria.replaced_by`). A `Criteria()` names
nothing, so it reads exactly what the entity says.
"""

import dataclasses
from collections.abc import Iterable, Mapping, Sequence
from enum import StrEnum
from typing import Any, ClassVar, cast

from pydantic import field_validator

from sincpro_framework.context import Draft, Owner, use_context
from sincpro_framework.context.services.drafts import Drafts
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import (
    All,
    Any_,
    Condition,
    CountMode,
    Criteria,
    Expression,
    Node,
    Operator,
    Pagination,
    Sort,
    Specification,
)
from sincpro_framework.ddd.editing.editing import (
    adapter_of,
    apply_values,
    form_values,
    holds_parts,
    recompute,
    sent_whole,
)
from sincpro_framework.ddd.editing.form_record import (
    blank,
    copied,
    dumped,
    promoted,
    relations_in_filter,
    with_relations,
    with_rule_relations,
    with_sent_relations,
    without_unread_lists,
)
from sincpro_framework.ddd.editing.preview import FormWarning, is_read_only, read_only
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity_collection import (
    Count,
    EntityCollection,
    identity_name,
    identity_of,
)
from sincpro_framework.ddd.entity.entity_meta import (
    records_class,
    related_class,
)
from sincpro_framework.ddd.entity.mixins.archivable import archived_too
from sincpro_framework.ddd.entity.relation_attribute import (
    UNREAD,
    RelationAttribute,
    held_value,
    relation_attribute,
)
from sincpro_framework.ddd.entity.relations import RelationKind, resolve_elsewhere
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.ddd.field_access import UNRESTRICTED, FieldAccess
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.query import (
    ACCEPTED_FORMATS,
    PARQUET,
    PARQUET_ABOVE,
    DraftState,
    ExportFormat,
    Query,
    ResponsePaginatedQuery,
    ResponseRecord,
    ResponseRecords,
    Streamed,
)
from sincpro_framework.ddd.reads.defaults import detail_of, literal_criteria
from sincpro_framework.ddd.reads.readable import readable_criteria, readable_groups
from sincpro_framework.ddd.repositories.capabilities import Analyzes
from sincpro_framework.ddd.repositories.data_filters import DataFilterState, holds_for
from sincpro_framework.ddd.repositories.repository import IRepository
from sincpro_framework.sincpro_abstractions import DataTransferObject, Feature


class Get[T, R: ResponseRecord](DataTransferObject):
    """One record by its key (`DEFAULT_GET_ID`), as the entity's `DEFAULT_READING` brings it.

    QueryGetAccount(id="1.2.3")                                    what the entity reads
    QueryGetAccount(id="1.2.3", criteria=Criteria(specification=…)) what the caller names instead
    """

    id: str
    """The value of the entity's `DEFAULT_GET_ID` field: its identity unless it names a key."""
    criteria: Criteria = Criteria()
    """Over the entity's `DEFAULT_READING`: every part it names replaces the default."""
    draft: bool = False
    """The caller's own draft of the record when there is one (`ResponseRecord.draft` says so),
    the stored record otherwise — a record only drafted so far is found too. Never someone
    else's: whose a draft is, the context says."""


class GetMany[T, R: ResponseRecords](DataTransferObject):
    """Several records by their keys, as a list in the order asked, each as the entity's
    `DEFAULT_READING` brings it. Not a page: every key asked is answered, or listed as missing.

    QueryGetManyAccounts(ids=["01a1…", "01a2…"])
    """

    ids: list[str]
    """Values of the entity's `DEFAULT_GET_ID` field."""
    criteria: Criteria = Criteria()
    """Over the entity's `DEFAULT_READING`: every part it names replaces the default."""


class LiteralSearch[T, R: ResponsePaginatedQuery](DataTransferObject):
    """What a select asks: the literal the user typed, matched the way the entity's `search`
    says. A short page of identity and display; a blank literal is the first page in order."""

    text: str = ""
    criteria: Criteria = Criteria()
    """Over the filled template: a filter the select adds, a page size or what each reference
    brings, each replacing the select's own."""


class Export[T, R: Streamed](Query):
    """Every record by criteria, as a file — Parquet, an Arrow stream, JSON Lines, or the CSV or
    Excel sheet an import reads back —, read a page at a time from one snapshot and streamed as
    it is written.

    QueryExportEntries(criteria=…)                                  every scalar field, Parquet
    QueryExportEntries(criteria=…, format=ExportFormat.JSON_LINES)  as an answer writes each
    QueryExportEntries(criteria=…, format=ExportFormat.EXCEL)       to edit and import again

    What a data-science notebook or a nightly dump needs, and a page of 40 over HTTP is not:
    `sincpro_framework.data_layer.data_analysis.export`. The criteria filters and orders; its
    specification, when it names fields, picks the columns. The groups a screen asks for are not
    the file's: every record of each one is written.
    """

    format: ExportFormat = ExportFormat.PARQUET
    """`PARQUET` to keep or open in a dataframe library, `ARROW` for a client that appends batch
    after batch, `JSON_LINES` for one that reads JSON, `CSV` or `EXCEL` for a person who edits
    the records and imports them again (`ddd.importing.writing`)."""


class PageFormat(StrEnum):
    """How a search's page travels."""

    AUTO = "auto"
    """JSON, unless more records are asked for than the search's `parquet_above`, over a wire
    whose caller reads Parquet, with pyarrow installed."""
    JSON = "json"
    PARQUET = "parquet"
    """The same records, cursor and count, as a Parquet file."""


class Search[T, R: ResponsePaginatedQuery](Query):
    """A page by criteria: each record as the entity's `DEFAULT_READING` brings it, in its
    `DEFAULT_ORDER`, unless the criteria names its own.

    QueryListInvoices(criteria=…)                   the stored records
    QueryListInvoices(criteria=…, drafts=True)      the caller's drafts of them, by the same criteria
    QueryListInvoices(criteria={"grouping": {"group_by": [{"field": "state"}]}})
        its groups too, in `groups`: each one's value, count, measures and the criteria that
        opens it, as many levels deep as `group_by` names
    """

    drafts: bool = False
    """The caller's drafts instead of the stored records: filtered and ordered by the same
    criteria, the most recently saved first when it names no order — one page, an owner's
    drafts being few. What a client asks after it lost its state: what was I editing?"""

    format: PageFormat = PageFormat.AUTO
    """How the page travels. `JSON`, or `PARQUET`: the same records, cursor and count, as a
    Parquet file (the cursor and the count in its footer). `AUTO`, the default: JSON, unless more
    than `parquet_above` records are asked for, over a wire whose caller reads Parquet, with
    pyarrow installed — inside the process an answer is always objects."""

    parquet_above: ClassVar[int | None] = PARQUET_ABOVE
    """Past how many records asked for `auto` answers Parquet; `None` on a search that never
    does. Published in the contract, so a client knows before it asks."""


class DomainEvents[T, R: ResponsePaginatedQuery](Query):
    """A record's domain events, oldest first: what its context's event table holds about it.

    QueryIssueEvents(id="01a1…")                                      every event, oldest first
    QueryIssueEvents(id="01a1…", names=["project.issue.v1.closed"])   only those wire names
    QueryIssueEvents(id="01a1…", criteria=Criteria(selection=…))          a time range: added

    The record is named by its key (`DEFAULT_GET_ID`), as `Get` reads it, and its type is the
    class the DTO names — never what a caller sends — so two kinds of record that share an id
    never mix. Where the events live is the class the response holds:
    `events: list[ProjectEvent]` reads the context's table, a narrower class only those events.
    """

    id: str
    """The value of the entity's `DEFAULT_GET_ID` field: its identity unless it names a key."""
    names: list[str] | str = []
    """Wire names to select (`name in names`); empty selects every event. A name no class
    records answers no rows — it is not checked against the classes imported, which may not be
    yet."""

    @field_validator("names", mode="before")
    @classmethod
    def _one_or_several(cls, value: Any) -> Any:
        """`names="InvoicePaid"` read as `["InvoicePaid"]` — one name is a list of one."""
        return [value] if isinstance(value, str) else value


class FieldState(DataTransferObject):
    """How a form shows one field for the record a preview built: its hints, evaluated."""

    readonly: bool = False
    required: bool = False
    visible: bool = True
    items: dict[str, dict[str, "FieldState"]] = {}
    """For a list of records — an invoice's lines —, how a form shows each one's fields, by the
    record: its identity, or its position for a record that has none (`"2"`). Empty for any
    other field, for a relation nobody read and for the records a many-to-many references."""


class ResponsePreviewEntity(DataTransferObject):
    """What a preview answers: the values the form does not have yet, each field's state over
    the new record, and what the domain warned.

    class ResponsePreviewInvoice(ResponsePreviewEntity):
        pass
    """

    values: dict[str, Any] = {}
    """Every value that differs from what the form sent — computed fields included — as JSON.
    For a new record with nothing changed yet, every value: the form it starts from."""
    states: dict[str, FieldState] = {}
    """Each field's state — read-only, required, visible — evaluated over the new record; a
    list of records carries each one's own in `items`, by its identity."""
    warnings: list[FormWarning] = []
    """What the domain warned the form about (`warn_form`), each saying where it points."""


class PreviewEntity[T, R: ResponsePreviewEntity](DataTransferObject):
    """A form's question: these values, this field changed — what does the record become?

    QueryPreviewInvoice(values={"discount": "50"}, changed=["discount"], id="01a1…")
    QueryPreviewInvoice()                                       a new record's defaults

    Nothing is stored: the answer is computed over a record nobody saves, and any write
    attempted while it runs raises `ProgrammingError`.
    """

    values: dict[str, Any] = {}
    changed: list[str] = []
    id: str | None = None
    """The `DEFAULT_GET_ID` of the stored record being edited; `None` for a new one."""


def key_of(entity: type) -> str:
    """The field `Get`, `GetMany` and `PreviewEntity` find a record by: the entity's
    `DEFAULT_GET_ID`, or its identity when it answers none (a plain model).

    in      Account (DEFAULT_GET_ID = "code")   →  out  "code"
    in      Note (Entity's default)             →  out  "id"
    """
    return model_of(entity).presented.get_id or identity_name(entity)


def named_in_type(dto: type) -> tuple[type, type] | None:
    """The entity and the response a DTO names in its type, or `None` when it names none.

        named_in_type(QueryGetAccount)       ->  (Account, ResponseAccount)
        # class QueryGetAccount(Get[Account, ResponseAccount])
        named_in_type(CommandEditInvoice)    ->  (Invoice, ResponseEditInvoice)
        named_in_type(CommandDeleteInvoice)  ->  (Invoice, NoneType)
        # class CommandDeleteInvoice(Delete[Invoice]): it answers nothing
        named_in_type(QueryHealth)           ->  None

    Context: the first base in the MRO parametrized with classes is the one read, so a
    subclass of a declared DTO answers what its parent named — every framework DTO of one
    entity (`Get`, `Search`, `Edit`, …) is written so, and whoever groups use cases by entity
    reads it here rather than keeping a list of them. A framework DTO that names its entity
    alone (`Delete`) answers nothing; a base of the project's own parametrized with one class
    names no entity, nor does a framework DTO outside the domain's — `GetRun[CommandRunNightly]`
    names a pipeline, and answers its run.
    """
    for base in dto.__mro__:
        generic = getattr(base, "__pydantic_generic_metadata__", None) or {}
        arguments = generic.get("args", ())
        if not arguments or not all(isinstance(one, type) for one in arguments):
            continue
        if len(arguments) == 2:
            return arguments[0], arguments[1]
        origin = generic.get("origin")
        if len(arguments) == 1 and origin.__module__.startswith("sincpro_framework.ddd."):
            return arguments[0], type(None)
    return None


def declared_by(dto: type) -> tuple[type, type]:
    """The entity and the response a DTO named in its base — refused when it names none.

    declared_by(QueryGetAccount)       ->  (Account, ResponseAccount)
    declared_by(CommandDeleteInvoice)  ->  (Invoice, NoneType)
    declared_by(QueryHealth)
        ->  raises ProgrammingError("QueryHealth does not name its entity and …")
    """
    named = named_in_type(dto)
    if named is None:
        raise exceptions.ProgrammingError(
            f"{dto.__name__} does not name its entity and response: "
            f"class {dto.__name__}(Get[Account, ResponseAccount])"
        )
    return named


def held(record: Any) -> dict[str, Any]:
    """Each field's value as the record holds it, read without resolving anything; a list is
    copied, so what is later put in its place is compared with what was there.

        held(Invoice(id="F-7", total=95, lines=[l1, l2], partner=<not read>))
            ->  {"id": "F-7", …, "total": 95, "lines": [l1, l2]}   # partner left out

    Context: a relation nobody read is left out rather than read for this — holding is not
    asking.
    """
    found: dict[str, Any] = {}
    for name in model_of(type(record)).annotations:
        value = held_value(record, name)
        if value is not UNREAD:
            found[name] = (
                list(value) if isinstance(value, (list, EntityCollection)) else value
            )
    return found


def events_of(response: type) -> type:
    """The event class a `DomainEvents` response holds: where its events are read.

        events_of(ResponseIssueEvents)    ->  ProjectEvent
        # class ResponseIssueEvents: events: list[ProjectEvent]
        events_of(ResponseAccounts)       # accounts: list[Account]
            ->  raises ProgrammingError("ResponseAccounts holds list[Account], not events: …")

    The records field must be a list of a `DomainEvent` class — nothing else is read.
    """
    annotation = response.model_fields[response.records_field()].annotation
    held, many = records_class(annotation)
    held = held if many else None
    if not (isinstance(held, type) and issubclass(held, DomainEvent)):
        raise exceptions.ProgrammingError(
            f"{response.__name__} holds {annotation!r}, not events: `DomainEvents` answers "
            f"`events: list[<the context's DomainEvent>]`"
        )
    return held


def subject(entity: type, entity_id: str) -> Expression:
    """The events about one record: its type and its identity, together.

    in      Issue, "0192…"    →  out  entity_type = Issue and entity_id = 0192…
    in      Move, "0192…"     →  out  entity_type in (Move, MoveDelivery) and entity_id = 0192…

    Context: an event says the class its record was read as, and a module that extends the record
    changes that class. It is one record all along, so its events are the ones of every class it
    is read as, whichever of them is asked for.
    """
    classes = extensions.classes_of(extensions.root_of(entity))
    names = list(dict.fromkeys(one.__name__ for one in classes))
    return All(
        all=[
            (
                Condition(field="entity_type", value=names[0])
                if len(names) == 1
                else Condition(
                    field="entity_type", value=cast(Any, names), operator=Operator.IN
                )
            ),
            Condition(field="entity_id", value=entity_id),
        ]
    )


def history_of(*records: Any) -> Criteria:
    """The criteria that reads the histories of several records together, each by its type and
    identity — what one `DomainEvents` cannot ask, as an issue with its runs.

    in      issue                  →  out  entity_type = Issue and entity_id = issue.id
    in      issue, run_1, run_2    →  out  any of those three pairs
    """
    if not records:
        raise exceptions.ProgrammingError("history_of needs at least one record")
    pairs = [
        subject(type(one), str(getattr(one, identity_name(type(one))))) for one in records
    ]
    return Criteria(selection=pairs[0] if len(pairs) == 1 else Any_(any=pairs))


def told(events: Iterable[Any], entity: type) -> list[Any]:
    """The events of a record of `entity` as the caller is told them: the changes of a field it
    may not read left out, with their labels, and the record's display blank when it is one —
    in copies; the stored events are never touched.

        [EntityUpdated(changes={"margin": (10, 12), "number": ("O-1", "O-1b")})], Order
            ->  [EntityUpdated(changes={"number": ("O-1", "O-1b")})]    margin may not be read

    Context: a field is judged by the rules of every class the record is read as (`subject`): a
    module guards the fields it adds, whichever class the history is asked for.
    """
    access = FieldAccess.current()
    classes = extensions.classes_of(extensions.root_of(entity))
    unreadable = {name for one in classes for name in access.unreadable(one)}
    if not unreadable:
        return list(events)
    unnamed = {
        one.__name__ for one in classes if model_of(one).presented.display in unreadable
    }
    answered: list[Any] = []
    for event in events:
        update: dict[str, Any] = {}
        if event.entity_type in unnamed:
            update["entity_display"] = ""
        for carried in ("changes", "field_labels"):
            values = getattr(event, carried, None)
            if isinstance(values, dict) and unreadable & values.keys():
                update[carried] = {k: v for k, v in values.items() if k not in unreadable}
        answered.append(dataclasses.replace(event, **update) if update else event)
    return answered


class EntityReads[T](Feature):
    """The Feature that answers `Get`, `LiteralSearch` and `Search` for one entity.

    @accounting.feature([QueryGetAccount, QueryFindAccounts, QueryListAccounts])
    class AccountReads(EntityReads[Account]):
        def get(self, dto: QueryGetAccount) -> ResponseAccount:
            answer = super().get(dto)        # after: the record is in hand
            ...
            return answer
    """

    drafts_by: ClassVar[Sequence[str]] = Owner.BY_TENANT_AND_USER
    """Whose the drafts of this form are — a user's within its tenant by default; `Owner.BY_TENANT`
    everybody's of the tenant, `()` nobody's: one draft of a record that every user opens."""

    def reads_from(self) -> IRepository:
        """The repository read from: the dependency named `repository`. Override it when the
        bounded context named it otherwise."""
        repository = getattr(self, "repository", None)
        if not isinstance(repository, IRepository):
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} reads from the dependency named 'repository', and the "
                "bus has none: add it, or override reads_from()"
            )
        return repository

    def drafts(self) -> Drafts:
        """The drafts this form reads and saves, owned by the keys of `drafts_by`.

        Context: whose a draft is decides who sees it — the caller alone by default, everybody
        who opens the record with `drafts_by = ()`. Declared on the class, not computed per
        call, so every action of the form (`save_draft`, `save`, `discard`) uses one owner.

            class InvoiceForms(EntityEdits[Invoice]): ...        a user's draft, in its tenant
            class SharedForms(EntityEdits[Invoice]):
                drafts_by = ()                                   one draft of a record, for all

        Final: `use_context().drafts(by=drafts_by)`, in the context's store.
        """
        return use_context().drafts(by=self.drafts_by)

    def draft_subject(self, entity: type, key: str) -> str:
        """What a draft of a record is stored as: its key under its entity and its bounded
        context — `billing.Invoice:F-7` — so two contexts that store drafts in one store, each
        with an `Invoice` of its own, never read each other's."""
        bus = use_context().bus
        return f"{bus.label if bus is not None else ''}.{entity.__name__}:{key}"

    def by_identity(
        self, entity: type, where: Expression, limit: int, asked: Criteria
    ) -> Criteria:
        """The entity's `DEFAULT_READING` with every part `asked` names in its place, filtered
        by key besides `asked`'s own filter, read as one page — archived records found too: a
        record asked by its identity is never skipped for being archived (`archived_too`).

        A page and not `repository.get`/`browse`, so the definition and the relations come
        back the same way from every store and the answer is cut by the same specification.
        """
        read = (detail_of(entity) or Criteria()).replaced_by(asked)
        return read.model_copy(
            update={
                "selection": Node.combined(archived_too(entity, where), read.expression),
                "pagination": Pagination(limit=limit),
                "count": CountMode.NONE,
            }
        )

    def by_keys(
        self, entity: type, keys: Sequence[str], asked: Criteria
    ) -> tuple[EntityCollection[Any], Criteria]:
        """The records `keys` name, read in one search as `asked` says (`by_identity`), and the
        criteria that read them.

            by_keys(Invoice, ["F-7", "F-404"], Criteria())    ->  a page of F-7 alone
            # Page: DEFAULT_GET_ID = "number", an int
            by_keys(Page, ["7", "seven"], Criteria())         ->  a page of 7 alone
            by_keys(Page, ["seven"], Criteria())              ->  an empty page

        1. One search by the key.
        2. A key its field cannot hold names no record: the store dropped the filter by key, and
           the search is asked again with the keys it can read — an empty page when none is left.

        Context: a store drops the condition it cannot read and answers the rest, saying so — a
        shared link outlives the schema it was written against. A key is no such condition: the
        search without it answers the first records there are, and a form would edit, or delete,
        one nobody named.
        """
        field = key_of(entity)
        named = list(dict.fromkeys(keys))
        while True:
            where = (
                Condition(field=field, value=named[0])
                if len(named) == 1
                else Condition(field=field, value=cast(Any, named), operator=Operator.IN)
            )
            criteria = self.by_identity(entity, where, len(named), asked)
            page = self.reads_from().search(entity, criteria)
            meta = page.meta
            if meta is None or all(one.field != field for one in page.dropped):
                return page, criteria
            held = [
                one for one in named if not meta.accept(Condition(field=field, value=one))[1]
            ]
            if len(held) == len(named):
                return page, criteria
            named = held

    def described(self, entity: type, criteria: Criteria) -> EntityCollection[Any]:
        """What the store says of `entity` for `criteria` without reading a row: its definition and
        what the criteria names that it cannot answer — what a draft, which the store does not
        hold, is answered with, so it goes out as a stored record does."""
        return self.reads_from().search(
            entity,
            criteria.model_copy(
                update={"pagination": Pagination(limit=0), "count": CountMode.NONE}
            ),
        )

    def ids_named(self, kind: type, value: list[Any]) -> list[Any]:
        """The identity each item of a form's list names, in order: the id itself, a mapping
        holding it — anything else in it is the other aggregate's, and ignored — or the record.

            ids_named(Label, ["l1", {"id": "l2", "name": "…"}, <Label l3>])
                ->  ["l1", "l2", "l3"]
            ids_named(Label, [{"name": "new"}])
                ->  raises InvalidValue(… never creates one …, (0,))

        A mapping without the identity is refused, pointing at it: a reference never creates
        the record it names.
        """
        identity = identity_name(kind)
        ids: list[Any] = []
        for index, one in enumerate(value):
            if isinstance(one, Mapping) and identity not in one:
                raise exceptions.InvalidValue(
                    f"a {kind.__name__} is referenced by its {identity}, and never creates "
                    f"one: {one!r} names none",
                    (index,),
                )
            if isinstance(one, Mapping):
                ids.append(one[identity])
            elif isinstance(one, kind):
                ids.append(identity_of(one))
            else:
                ids.append(one)
        return ids

    def records_named(self, kind: type, ids: list[Any]) -> list[Any]:
        """The records of `ids`, in that order, read in one search by identity.

            records_named(Label, ["l1", "l2"])    ->  [<Label l1>, <Label l2>]
            records_named(Label, ["l1", "l9"])    ->  raises InvalidValue("Label l9 does not
                                                      exist", (1,))

        An id with no record is refused, pointing at its position.
        """
        identity = identity_name(kind)
        wanted = list(dict.fromkeys(ids))
        criteria = Criteria(
            selection=Condition(field=identity, value=wanted, operator=Operator.IN),
            pagination=Pagination(limit=max(len(wanted), 1)),
            count=CountMode.NONE,
        )
        found = {
            str(identity_of(one)): one
            for one in self.reads_from().search(kind, criteria).items
        }
        for index, one in enumerate(ids):
            if str(one) not in found:
                raise exceptions.InvalidValue(
                    f"{kind.__name__} {one} does not exist", (index,)
                )
        return [found[str(one)] for one in ids]

    def referenced(self, owner: type, values: dict[str, Any]) -> dict[str, Any]:
        """The values with each many-to-many the form names by id as the records those ids
        name — what `apply_values` puts on a record of `owner`. The other aggregate is referenced,
        never created nor changed from here.

            # Ticket.labels: a many-to-many to Label
            referenced(Ticket, {"labels": ["l1", {"id": "l2", "name": "…"}]})
                ->  {"labels": [<Label l1>, <Label l2>]}
            referenced(Ticket, {"labels": ["l1", "l9"]})
                ->  raises InvalidValue("Label l9 does not exist", ("labels", 1))
            referenced(Invoice, {"lines": [{"qty": 2}]})    ->  as it came: lines are parts

        1. Only the list of a relation the store names by id (`named_by_id`, answered by the
           persistence adapter without reading anything) is looked at — or the collection a
           reading answered, sent back whole (`sent_whole`): the lines an aggregate owns are
           `apply_values`'s.
        2. The identity each item names (`ids_named`), then their records (`records_named`).
        Final: the values, each reference the record it names; a refusal points at the field
        and the item.
        """
        annotations = model_of(owner).annotations
        resolved = dict(values)
        for name, value in values.items():
            attribute = relation_attribute(owner, name)
            if attribute is None or not attribute.named_by_id():
                continue
            value = sent_whole(owner, name, value)
            if not isinstance(value, list):
                continue
            kind, _ = (
                related_class(annotations[name]) if name in annotations else (None, False)
            )
            if kind is None:
                continue
            try:
                resolved[name] = self.records_named(kind, self.ids_named(kind, value))
            except exceptions.InvalidValue as error:
                raise error.within(name) from error
        return resolved

    def assignable(
        self, entity: type, key: str | None, values: dict[str, Any]
    ) -> dict[str, Any]:
        """The values a form sent that its record may be assigned: what the framework writes
        left out at every level, a nested record keeping the identity it is named by.

            assignable(Invoice, "0192…", {"id": "0192…", "version": 3, "discount": "5",
                                          "lines": [{"id": "l1", "version": 2, "qty": 1}]})
                ->  {"discount": "5", "lines": [{"id": "l1", "qty": 1}]}
            assignable(Invoice, "0192…", {"id": "0193…", "discount": "5"})
                ->  raises InvalidValue at values/id

        Context: a form reads a record whole and sends it back whole, so what the framework
        writes comes back as the form read it — the record's echo, never assigned and never
        refused. Only an identity other than the record's is: it would put one record's values
        on another. Override it to leave out what else a form must not write — a file's key
        that only its upload sets —, and the form's preview and its save both leave it out.
        """
        identity = identity_name(entity)
        echoed = values.get(identity)
        if (
            key is not None
            and key_of(entity) == identity
            and echoed is not None
            and str(echoed) != key
        ):
            raise exceptions.InvalidValue(
                f"{entity.__name__} {key} was sent the values of {entity.__name__} {echoed}",
                (identity,),
            )
        return form_values(entity, values)

    def form_reading(self, entity: type, *values: Mapping[str, Any]) -> Criteria:
        """What a form reads of a record of `entity`: what its `DEFAULT_READING` brings, the parts
        whole, what its computations, checks and hints read, and the relations `values` write.

            # Sale: DEFAULT_READING names customer_id; subtotal ← lines
            form_reading(Sale)                    ->  Criteria(specification={"customer_id": {},
                                                                              "lines": <every one>})
            form_reading(Sale, {"payments": […]})     ->  the same, with every payment
        """
        reading = with_rule_relations(entity, detail_of(entity) or Criteria())
        return with_sent_relations(entity, reading, values)

    def stored_copies(
        self, entity: type, keys: Sequence[str], needed: type, reading: Criteria
    ) -> dict[str, Any]:
        """A copy of each stored record of `keys`, by its key, read in one search as `reading`
        says; one not stored — only drafted so far — is not among them.

            stored_copies(Invoice, ["F-7", "F-404"], Invoice, reading)
                ->  {"F-7": <a copy of invoice F-7, its lines read>}
            # MoveDelivery adds `route` to Move, and M-2 has no delivery yet
            stored_copies(Move, ["M-1", "M-2"], MoveDelivery, reading)
                ->  {"M-1": <a copy of that delivery>, "M-2": <M-2 as one, its route None>}

        `needed` is the class the values of a form need (`extensions.class_for`): the form of an
        entity sends the fields of every extension installed, and the extension's class is what
        holds them. A record that is not of that class yet is a copy of it as that one, the
        extension's fields at their defaults.

        Context: a copy, so whatever a form puts on it never reaches the instance a unit of work
        may be tracking.
        """
        field = key_of(entity)
        found: dict[str, Any] = {}
        for kind in dict.fromkeys((needed, entity)):
            missing = [one for one in keys if one not in found]
            if not missing:
                break
            page, _ = self.by_keys(kind, missing, reading)
            for one in page.items:
                key = missing[0] if len(missing) == 1 else str(getattr(one, field))
                copy = copied(one)
                found[key] = copy if isinstance(one, needed) else promoted(copy, needed)
        return found

    def named_by(
        self,
        kind: type,
        attribute: RelationAttribute,
        owners: Sequence[Any],
        here: str,
        there: str,
        node: Criteria,
    ) -> dict[Any, Any]:
        """The records a relation points at from `owners`, by the key each one holds, read in one
        search as the relation is read anywhere: over the scope it declares, an archived record
        found by its key too — or by its resolver, when the record lives in another store.

            named_by(SaleLine, SaleLine.product, [line 1, line 2], "product_id", "id", node)
                ->  {"desk": <Product desk>, "lamp": <Product lamp>}
        """
        keys = sorted({getattr(one, here) for one in owners} - {None}, key=str)
        if not keys:
            return {}
        relation = attribute.declared()
        asked = node if relation.scope is None else relation.scope.merged_with(node)
        if relation.kind is RelationKind.RESOLVER:
            identity = identity_name(kind)
            groups, _ = resolve_elsewhere(identity, owners, relation, asked, False, None)
            return {
                getattr(one, here): group.first()
                for one in owners
                if (group := groups.get(getattr(one, identity))) is not None
            }
        by_key = Condition(field=there, value=keys, operator=Operator.IN)
        page = self.reads_from().search(
            relation.related,
            asked.model_copy(
                update={
                    "selection": archived_too(
                        relation.related, Node.combined(by_key, asked.expression)
                    ),
                    "pagination": Pagination(limit=len(keys)),
                    "count": CountMode.NONE,
                }
            ),
        )
        return {getattr(one, there): one for one in page.items}

    def refresh_references(self, records: Sequence[Any], reading: Criteria) -> None:
        """Each record `reading` brings by a key, read again where the key names another one now: a
        form changes the customer of a sale, the product of a line, by its key, and what is
        computed, checked and shown after it is the one the key names.

            # sale read with customer c1, its line with the product desk
            sale.customer_id, line.product_id = "c2", "lamp"
            refresh_references([sale], reading)     ->  sale.customer is c2, line.product the lamp

        1. For each relation the reading names, over all the records at once: a list of parts goes
           inside them, with what its node names.
        2. A record named by a key (`foreign_keys`): the owners whose key no longer names the
           record they hold — or that hold none, a new line — are read together, in one search by
           that key, as its node says (`named_by`); an empty key holds none.
        Final: each owner holds the record its key names — `None` when no record the reader reaches
        answers it. Inside `read_only()` it is a copy: a computation of that record writes on it.

        A store that manages no relation (memory) says no key of them, and nothing is read.
        """
        nodes = reading.specification.root if reading.specification is not None else {}
        for kind in dict.fromkeys(type(one) for one in records):
            foreign_keys = model_of(kind).foreign_keys
            owners = [one for one in records if type(one) is kind]
            for name, node in nodes.items():
                attribute = relation_attribute(kind, name)
                if attribute is None:
                    continue
                if holds_parts(kind, name):
                    held = [attribute.value_held(one) for one in owners]
                    parts = [part for one in held if one is not UNREAD for part in one or ()]
                    self.refresh_references(parts, node)
                    continue
                if name not in foreign_keys:
                    continue
                here, there = foreign_keys[name]
                moved: list[Any] = []
                for owner in owners:
                    one = attribute.value_held(owner)
                    named = None if one is UNREAD or one is None else getattr(one, there)
                    if getattr(owner, here) != named:
                        moved.append(owner)
                found = self.named_by(kind, attribute, moved, here, there, node)
                for owner in moved:
                    one = found.get(getattr(owner, here))
                    attribute.hold(owner, copied(one) if is_read_only() else one)

    def draft_reading(
        self, entity: type, criteria: Criteria, *values: Mapping[str, Any]
    ) -> Criteria:
        """What is read of a stored record to answer the draft of it: what the caller asked; the
        lists the draft holds, whole and not the page the caller asked of them, since the draft's
        take their place; and the relations the filters in play look into, which judge the record
        the draft makes.

            # the draft changed the lines; the caller asked nine of them, and the customer
            draft_reading(Invoice, criteria, {"lines": […]})
                ->  Criteria(specification={"lines": <every one>, "customer": {}})
        """
        relations = model_of(entity).relations
        sent = {name for one in values for name in one if name in relations}
        asked = criteria.specification
        if asked is not None:
            asked = Specification(
                {
                    name: Criteria(specification=node.specification) if name in sent else node
                    for name, node in asked.root.items()
                }
            )
        reading = with_sent_relations(entity, Criteria(specification=asked), values)
        for judged in (DataFilterState.current().expression_for(entity), criteria.expression):
            reading = with_relations(reading, relations_in_filter(entity, judged))
        return reading

    def drafted_records(
        self, entity: type, drafts: Mapping[str, Draft], criteria: Criteria
    ) -> dict[str, Any]:
        """The record each draft holds, by its key: the stored one — or a new one, for a record
        only drafted so far — with the draft's values on it, read as the caller asked.

            drafted_records(Invoice, {"F-9": <discount 5>, "F-7": <customer c2>}, criteria)
                ->  {"F-9": <invoice F-9, discount 5>, "F-7": <invoice F-7, of c2>}

        1. The stored records in one search per class the values need (`stored_copies`), read as
           the caller asked and as the drafts need (`draft_reading`).
        2. The draft's values on each — whatever the reader may change: a draft is read here,
           never written.
        3. What their keys name now, read for all of them at once (`refresh_references`): the
           customer the draft chose, not the one stored.
        Final: only the ones within the reader's reach (`DataFilterState.admits`), in the order
        the drafts came: a draft shared with others never tells a record their reads hide.
        """
        values = {
            key: without_unread_lists(entity, one.values, None) for key, one in drafts.items()
        }
        needed = {key: extensions.class_for(entity, set(one)) for key, one in values.items()}
        records: dict[str, Any] = {}
        for kind in dict.fromkeys(needed.values()):
            drafted = {key: values[key] for key in drafts if needed[key] is kind}
            reading = self.draft_reading(kind, criteria, *drafted.values())
            stored = self.stored_copies(entity, list(drafted), kind, reading)
            for key, one in drafted.items():
                record = stored[key] if key in stored else keyed(blank(kind), entity, key)
                with FieldAccess.applied(UNRESTRICTED):
                    apply_values(record, self.referenced(kind, one))
                records[key] = record
            self.refresh_references([records[key] for key in drafted], reading)
        reach = DataFilterState.current()
        return {key: records[key] for key in drafts if reach.admits(records[key])}

    def drafted(
        self, entity: type, response: type, key: str, draft: Draft, criteria: Criteria
    ) -> Any:
        """A draft answered as the record it holds (`drafted_records`), the way the stored one is
        answered: cut by the same criteria, with the same definition — and said to be a draft,
        stale when the stored record moved on since the draft started.

            # F-7 stored at version 4; the draft saved {"discount": "5"} from version 3
            drafted(Invoice, ResponseInvoice, "F-7", draft, criteria)
                ->  ResponseInvoice(invoice=Invoice(discount=5, …),
                        draft=DraftState(version=2, origin_version=3, stale=True))
            # only drafted, never stored  ->  a blank Invoice keyed "F-7" with the values

        A draft of a record never stored is never stale: there is nothing to move on. One whose
        record was deleted since it started is. One out of the reader's reach is
        `AggregateNotFound`, as its stored record would be.
        """
        record = self.drafted_records(entity, {key: draft}, criteria).get(key)
        if record is None:
            raise exceptions.AggregateNotFound(f"{entity.__name__} {key} does not exist")
        answer = response.of(record, self.described(entity, criteria), criteria)
        answer.draft = DraftState(
            version=draft.version,
            origin_version=draft.origin_version,
            kept_at=draft.kept_at,
            stale=getattr(record, "version", 0) != draft.origin_version,
        )
        return answer

    def get(self, dto: Any) -> Any:
        """The record found by its key, as the entity reads it, or `AggregateNotFound` — the
        caller's draft of it instead when `draft` asks and one is saved.

            QueryGetAccount(id="01a1…")               ->  ResponseAccount(account=Account(…))
            QueryGetAccount(id="01a1…", draft=True)   ->  the saved draft, with `draft` state

        1. The caller's criteria held to the fields it may read (`readable_criteria`).
        2. With `draft` asked, the caller's saved draft of this record, when there is one, is
           answered instead (`drafted`), over the criteria a stored one would be read by.
        3. Otherwise a page of one, found by the entity's key and read as the entity reads
           itself, the caller's criteria replacing it part by part (`by_keys`).
        Final: an empty page is `AggregateNotFound`; else the record, its page and criteria,
        what the caller asked and may not read among the drops.
        """
        entity, response = declared_by(type(dto))
        asked, dropped = readable_criteria(entity, dto.criteria)
        draft = self.drafts().read(self.draft_subject(entity, dto.id)) if dto.draft else None
        if draft is not None:
            by_key = Condition(field=key_of(entity), value=dto.id)
            criteria = self.by_identity(entity, by_key, 1, asked)
            answer = self.drafted(entity, response, dto.id, draft, criteria)
        else:
            page, criteria = self.by_keys(entity, [dto.id], asked)
            if not page.items:
                raise exceptions.AggregateNotFound(
                    f"{entity.__name__} {dto.id} does not exist"
                )
            answer = response.of(page.items[0], page, criteria)
        answer.dropped = [*dropped, *answer.dropped]
        return answer

    def get_many(self, dto: Any) -> Any:
        """The records of `ids`, in that order, each as the entity reads it; the ids with no
        record are listed as missing.

            QueryGetManyAccounts(ids=["1.2", "9.9", "1.1", "1.2"])
                ->  ResponseAccounts(accounts=[<1.2>, <1.1>], missing=["9.9"])

        Context: a repeated id is asked once; the page is as long as the ids, and each id is
        read by the entity's key (`DEFAULT_GET_ID`), not necessarily its identity.
        """
        entity, response = declared_by(type(dto))
        asked, dropped = readable_criteria(entity, dto.criteria)
        ids = list(dict.fromkeys(dto.ids))
        page, criteria = self.by_keys(entity, ids, asked)
        answer = response.of(ids, page, criteria, key_of(entity))
        answer.dropped = [*dropped, *answer.dropped]
        return answer

    def literal_search(self, dto: Any) -> Any:
        """The short page a select shows for the literal — matched only in the fields the caller
        may read: what it typed never finds a record by a value it may not see."""
        entity, response = declared_by(type(dto))
        template = model_of(entity).presented.search
        if template is not None:
            template, _ = readable_criteria(entity, template)
        asked, dropped = readable_criteria(entity, dto.criteria)
        criteria = literal_criteria(entity, template, dto.text).replaced_by(asked)
        answer = response.of(self.reads_from().search(entity, criteria), criteria)
        answer.dropped = [*dropped, *answer.dropped]
        return answer

    def drafted_page(self, entity: type, criteria: Criteria) -> EntityCollection[Any]:
        """The caller's drafts of `entity` as one page: each as the record it holds, selected
        by the criteria's filter, in its order — the most recently saved first when it names
        none — cut to its limit.

            # drafts saved of Invoice F-9 (just now) and F-7 (earlier), and of a Partner
            drafted_page(Invoice, Criteria())
                ->  EntityCollection(items=(<F-9 drafted>, <F-7 drafted>),
                                     count=Count(2, exact=True), meta=<Invoice's>)
            drafted_page(Invoice, Criteria(selection=Condition(field="total",
                                                           operator=Operator.GT, value=100)))
                ->  only the drafted invoices above 100

        1. The caller's drafts, the most recently saved first — only those of this entity, in
           this bounded context —, each as the record it holds (`drafted_records`).
        2. The records selected by the criteria's filter, in memory, as the engine would.
        3. Sorted by each of the criteria's sorts — the last first, so the first one wins.
        4. Cut to the criteria's limit.
        Final: one exact page, with the definition and the drops the store answers for the
        same criteria.
        """
        prefix = self.draft_subject(entity, "")
        drafts = {
            draft.key.removeprefix(prefix): draft
            for draft in self.drafts().live()
            if draft.key.startswith(prefix)
        }
        records = self.drafted_records(entity, drafts, criteria)
        page = EntityCollection(items=tuple(records.values())).filtered_by(
            criteria.expression
        )
        for sort in reversed(criteria.order):
            page = page.sorted_by(
                lambda record, field=sort.field: getattr(record, field), sort.descending
            )
        page = page.take(criteria.pagination.limit)
        described = self.described(entity, criteria)
        return EntityCollection(
            items=page.items,
            count=Count(value=len(page.items), exact=True),
            meta=described.meta,
            dropped=described.dropped,
        )

    def search(self, dto: Any) -> Any:
        """The page the criteria asks for, each record as the entity reads it unless the
        criteria names what to bring. The store applies the entity's order when none is named.

            drafts_only = Criteria(selection=Condition(field="state", value="draft"))
            QuerySearchInvoices(criteria=drafts_only)
                ->  ResponseInvoices(invoices=[…], cursor=…, count=…)
            QuerySearchInvoices(criteria=…, drafts=True)
                ->  the caller's drafts of invoices instead (`drafted_page`)
            by_state = Criteria(grouping={"group_by": [{"field": "state"}]})
            QuerySearchInvoices(criteria=by_state)
                ->  ResponseInvoices(groups=[Bucket(value="paid", count=187, …), …],
                                     invoices=[…])

        The entity's `DEFAULT_READING` is the starting point; the caller's criteria replaces
        it part by part. A criteria that groups is answered with its groups
        (`group_by_levels`), as many levels deep as it named, how many groups the first level
        makes (`groups_count`, counted by the store only when the page cannot tell), and beside
        them the records the store answers for it — with a page asked, the first of every group
        on the page, which a relation resolved through the bus reads; with a page of no rows,
        none, and the count of every record. A store that cannot group (`Analyzes`) refuses it.
        """
        entity, response = declared_by(type(dto))
        asked, dropped = readable_criteria(entity, dto.criteria)
        criteria = (detail_of(entity) or Criteria()).replaced_by(asked)
        repository = self.reads_from()
        if dto.drafts:
            answer = response.of(self.drafted_page(entity, criteria), criteria)
        elif criteria.grouping.asked:
            if not isinstance(repository, Analyzes):
                raise exceptions.ProgrammingError(
                    f"{type(repository).__name__} cannot group: a store that answers a "
                    f"criteria's grouping claims Analyzes ({type(dto).__name__})"
                )
            answer = response.of(repository.search(entity, criteria), criteria)
            answer.groups = readable_groups(
                entity, criteria.grouping, repository.group_by_levels(entity, criteria)
            )
            counted = criteria.grouping.groups_count_from(len(answer.groups))
            answer.groups_count = (
                repository.count_groups(entity, criteria) if counted is None else counted
            )
        elif encoding_of(dto, criteria) == PageFormat.PARQUET:
            from sincpro_framework.data_layer.data_analysis.export import searched_as_parquet

            return searched_as_parquet(repository, entity, criteria, response)
        else:
            answer = response.of(repository.search(entity, criteria), criteria)
        answer.dropped = [*dropped, *answer.dropped]
        return answer

    def export(self, dto: Any) -> Any:
        """Every record the criteria matches, as the file its format names, streamed a page at a
        time from one snapshot of the store this Feature reads.

            QueryExportEntries(criteria=posted)
                ->  Streamed(media_type="application/vnd.apache.parquet", filename="entry.parquet")
        """
        from sincpro_framework.data_layer.data_analysis.export import exported

        entity, _ = declared_by(type(dto))
        asked, _ = readable_criteria(entity, dto.criteria)
        return exported(self.reads_from(), entity, asked, dto.format)

    def record_within_reach(self, entity: type, key: str) -> Any:
        """The record `key` finds within the caller's reach — in the trash too —, read:
        `AggregateNotFound` when the caller reaches none, whatever filter the execution applies
        (a tenant's, a record rule's) hides it.

            record_within_reach(Account, "1.2.3")   ->  account 1.2.3
            record_within_reach(Invoice, "0192…")   ->  the invoice, read: another tenant's raises
        """
        found, _ = self.by_keys(entity, [key], Criteria(specification=None))
        if not found.items:
            raise exceptions.AggregateNotFound(f"{entity.__name__} {key} does not exist")
        return found.items[0]

    def identity_within_reach(self, entity: type, key: str) -> str:
        """The identity of the record `key` finds within the caller's reach
        (`record_within_reach`)."""
        return str(getattr(self.record_within_reach(entity, key), identity_name(entity)))

    def history_identity(self, entity: type, key: str, dto: Any) -> str:
        """The identity a record's events name, for the key a caller sent.

            history_identity(Issue, "0192…", dto)     ->  "0192…"   the key is the identity
            history_identity(Account, "1.2.3", dto)   ->  the id of account 1.2.3, read first
            history_identity(Issue, "  ", dto)        ->  raises ProgrammingError

        1. A blank key is refused: it would read every event about no record.
        2. The key itself when the key is the identity and no filter the execution applied
           guards the history (`hides_history`); otherwise the identity of the record the key
           finds within reach (`identity_within_reach`) — a history never tells what its
           record's reads hide. A record no longer stored is then read with that filter off, or
           as the system.
        """
        if not key:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} needs the {entity.__name__}'s key: a blank one would read "
                "every event about no record"
            )
        if key_of(entity) == identity_name(
            entity
        ) and not DataFilterState.current().hides_history(entity):
            return key
        return self.identity_within_reach(entity, key)

    def domain_events(self, dto: Any) -> Any:
        """The record's events, oldest first, each filtered by the record's type and identity.

            QueryIssueEvents(id="0192…")
                ->  ResponseIssueEvents(events=[IssueOpened(…), IssueAssigned(…), …])
            QueryIssueEvents(id="0192…", names="IssueAssigned")   ->  only those
            QueryAccountEvents(id="1.2.3")   # Account keyed by `code`: its id read first
            QueryIssueEvents(id="  ")        ->  raises ProgrammingError("… a blank one …")

        1. The event class is what the response holds (`events: list[ProjectEvent]`); one that
           is not a `DomainEvent` is refused.
        2. The identity the events name (`history_identity`): a blank key refused, a key that
           is not the identity — or a history a filter guards — read within reach first.
        3. The events about it (`subject`), whichever class it was read as when each was
           recorded, and `name` one of `names` when any; the caller's criteria is laid over it —
           its `where` adds, its order and page replace.
        4. The events as the caller is told them (`told`): what they carry of a field of the
           record the caller may not read left out.
        Final: the page, answered as the response declares it.
        """
        entity, response = declared_by(type(dto))
        events = events_of(response)
        identity = self.history_identity(entity, dto.id.strip(), dto)
        where = subject(entity, identity)
        wanted: list[str] = [dto.names] if isinstance(dto.names, str) else list(dto.names)
        if wanted:
            where = Node.combined(
                where, Condition(field="name", value=cast(Any, wanted), operator=Operator.IN)
            )
        criteria = Criteria(selection=where, order=Sort.parse("id")).replaced_by(dto.criteria)
        page = self.reads_from().search(events, criteria)
        return response.of(page.with_items(told(page.items, entity)), criteria)

    def preview(self, dto: Any) -> Any:
        """What the record becomes with the form's values, computed over a record nobody saves.

            QueryPreviewSale(id="S-1", values={"discount": "10"}, changed=["discount"])
                ->  ResponsePreviewEntity(values={"total": 90.00}, states={…}, warnings=[])
            QueryPreviewSale(values={})    # a new sale, nothing changed yet
                ->  ResponsePreviewEntity(values={<every value of a blank sale, derived>}, …)

        1. Inside `read_only()`: every write of every store raises, warnings are collected.
        2. Start from a copy of the stored record, read as a form reads it (`form_reading`),
           as the class the values need (`stored_copies`: `AggregateNotFound` when the id has
           none), or from a new one with the class defaults.
        3. `apply_values` the form's values (`assignable`: the record's echo left out), read as
           each field's type; the records its keys name now read again (`refresh_references`);
           `recompute` what `changed` reaches, the records it owns first, as a save does — every
           computation when nothing changed yet.
        4. Events the domain recorded are dropped: nothing happened.
        Final: the values that differ from what the form sent, compared as values (`0` and
        `0.00` are one amount) — never a field the framework writes —, each field's state, the
        warnings. A list, and a relation, are compared as they are written once the form's values
        are in, so its lines come back when a computation moved one of them — each with its
        identity, which the warnings name it by —, and the customer when its key names another. A
        new record with nothing changed answers every value.
        """
        entity, response = declared_by(type(dto))
        values = self.assignable(entity, dto.id, dto.values)
        needed = extensions.class_for(entity, set(values))
        reading = self.form_reading(needed)
        values = without_unread_lists(needed, values, reading.specification, dto.changed)
        reading = with_sent_relations(needed, reading, [values])
        shown = (detail_of(needed) or Criteria()).specification
        with read_only() as warnings:
            if dto.id is None:
                record = blank(needed)
            else:
                stored = self.stored_copies(entity, [dto.id], needed, reading)
                if not stored:
                    raise exceptions.AggregateNotFound(
                        f"{entity.__name__} {dto.id} does not exist"
                    )
                record = stored[dto.id]
            sent = held(record)
            apply_values(record, self.referenced(needed, values))
            sent.update({name: held_value(record, name) for name in values})
            written = dumped(record, shown)
            self.refresh_references([record], reading)
            recompute(record, dto.changed)
            pull = getattr(record, "pull_events", None)
            if callable(pull):
                pull()
        model = model_of(needed)
        values = {
            name: one
            for name, one in dumped(record, shown).items()
            if name not in model.framework_fields
        }
        if dto.changed or dto.id is not None:
            now = held(record)
            values = {
                name: one
                for name, one in values.items()
                if (
                    one != written.get(name, UNREAD)
                    if name in model.relations or isinstance(now.get(name), list)
                    else name not in sent or sent[name] != now.get(name)
                )
            }
        return response(values=values, states=states_of(record), warnings=list(warnings))

    def execute(self, dto: Any) -> Any:
        """Routes the DTO to the read its base names — `Get` to `get`, `Search` to `search`, …
        — so one Feature answers every read of the entity and each stays overridable alone.

            execute(QueryGetAccount(id="1.2.3"))      ->  self.get(dto)
            execute(QueryIssueEvents(id="0192…"))     ->  self.domain_events(dto)
            execute(CommandIssueInvoice(…))
                ->  raises ProgrammingError("AccountReads answers Get, GetMany, …, not …")

        `DomainEvents` is matched before `Search`; any other DTO is a `ProgrammingError`.
        """
        match dto:
            case Export():
                return self.export(dto)
            case Get():
                return self.get(dto)
            case GetMany():
                return self.get_many(dto)
            case LiteralSearch():
                return self.literal_search(dto)
            case DomainEvents():
                return self.domain_events(dto)
            case Search():
                return self.search(dto)
            case PreviewEntity():
                return self.preview(dto)
            case _:
                raise exceptions.ProgrammingError(
                    f"{type(self).__name__} answers Get, GetMany, LiteralSearch, Search, Export, "
                    f"DomainEvents and PreviewEntity, not {type(dto).__name__}"
                )


def parquet_written() -> bool:
    """Whether this process writes Parquet — pyarrow, the `[data-analysis]` extra, installed."""
    try:
        import pyarrow  # noqa: F401
    except ImportError:
        return False
    return True


def encoding_of(dto: Any, criteria: Criteria) -> PageFormat:
    """How a search's page travels: what the caller chose, or — `auto` — Parquet when more than
    the search's `parquet_above` records are asked for, the caller reads Parquet (`Accept`, as
    a wire writes it in the context) and this process writes it; JSON otherwise.

        format=PARQUET                                   ->  PARQUET
        format=AUTO, limit 2 000 000, Accept: parquet    ->  PARQUET
        format=AUTO, limit 2 000 000, inside the process ->  JSON     (objects, never bytes)
        format=AUTO, limit 50                            ->  JSON
    """
    if dto.format == PageFormat.PARQUET and not parquet_written():
        raise exceptions.InvalidCriteria(
            "this service writes no Parquet (pyarrow, the [data-analysis] extra, is not "
            "installed): ask format=json"
        )
    if dto.format != PageFormat.AUTO:
        return PageFormat(dto.format)
    above = type(dto).parquet_above
    if above is None or criteria.limit <= above:
        return PageFormat.JSON
    accepted = use_context().get(ACCEPTED_FORMATS) or {}
    # What the caller of the wire reads is for the use case it asked, never for one that use case
    # calls inside the process.
    reads = accepted.get("types", ()) if accepted.get("for") == type(dto).__name__ else ()
    if PARQUET in reads and parquet_written():
        return PageFormat.PARQUET
    return PageFormat.JSON


def keyed(record: Any, entity: type, key: str) -> Any:
    """A new record answering `key`: what a caller named a record it is creating by, read as the
    field that holds it.

        keyed(Invoice(), Invoice, "0192…")    ->  Invoice(id="0192…")
        # Page: DEFAULT_GET_ID = "number", an int
        keyed(Page(), Page, "7")              ->  Page(number=7)
        keyed(Page(), Page, "seven")          ->  raises InvalidValue, pointing at the id
    """
    name = key_of(entity)
    value: Any = key
    if name != identity_name(entity):
        try:
            value = adapter_of(model_of(entity).annotations[name]).validate_python(key)
        except ValueError as error:
            raise exceptions.InvalidValue(
                f"{entity.__name__}.{name} cannot take {key!r}", field="id"
            ) from error
    setattr(record, name, value)
    return record


def _holds(record: Any, condition: Any) -> bool:
    """Whether a hint's condition holds over the record, its dynamic values — today, the user —
    read now (`holds_for`). No condition never holds, nor one over a relation nobody read or a
    value the context does not have: a hint that cannot be told is no reason to refuse a read.
    """
    if condition is None:
        return False
    try:
        return holds_for(record, condition)
    except (exceptions.RelationNotResolved, exceptions.InvalidCriteria):
        return False


def _states_inside(record: Any, name: str) -> dict[str, dict[str, FieldState]]:
    """The states of each record the list `name` holds, already read — the lines —, by the
    line's own class, under the line's identity: its position when it has none. A relation nobody
    read has none, and neither do the records that are another aggregate's: the ones a
    many-to-many references, the orders of a customer (`holds_parts`)."""
    value = held_value(record, name)
    if not isinstance(value, (list, EntityCollection)) or not holds_parts(type(record), name):
        return {}
    states: dict[str, dict[str, FieldState]] = {}
    for position, one in enumerate(value):
        if not dataclasses.is_dataclass(one):
            continue
        identity = identity_name(type(one))
        identified = identity in model_of(type(one)).framework_fields
        states[str(getattr(one, identity)) if identified else str(position)] = states_of(one)
    return states


def states_of(record: Any) -> dict[str, FieldState]:
    """Each field's hints, evaluated over this record: what a client with no Criteria evaluator
    shows.

        Invoice(state=confirmed, lines=[line 1, line 2])
            ->  {"partner_id": FieldState(readonly=True), …,
                 "lines": FieldState(items={"0192…": {"quantity": FieldState(…), …}, …})}

    1. Each field read-only, required and visible as its class declared, the conditions
       evaluated over this record.
    2. A list of the records it owns, each one's own states (`_states_inside`).
    Final: the states by field name.
    """
    model = model_of(type(record))
    presented = model.presented
    return {
        name: FieldState(
            readonly=name in presented.readonly
            or _holds(record, presented.readonly_when.get(name)),
            required=name in presented.required
            or _holds(record, presented.required_when.get(name)),
            visible=name not in presented.visible_when
            or _holds(record, presented.visible_when[name]),
            items=_states_inside(record, name),
        )
        for name in model.annotations
    }
