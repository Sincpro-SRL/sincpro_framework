"""The import of one entity's records from a file, written once: `Import` reads CSV, JSON or an
Excel sheet and saves each record as a save does — its rules judged, its children with it, each
lookup to another record turned into that record's identity.

    class CommandImportPartners(Import[Partner, ResponseImport]):
        pass

    @sales.feature(CommandImportPartners)
    class PartnerImports(EntityImports[Partner]):
        pass

    sales(CommandImportPartners(content=data, format=ImportFormat.CSV), ResponseImport)
        ->  ResponseImport(created=1200, updated=30, unchanged=4, skipped=[])

Context: a file is read once, a batch at a time, inside one unit of work — the size of the file
decides how long it takes, never how much memory it holds. Five steps, each a method to override:
`rows` reads the file (`content_of` brings it: carried, or uploaded), `records` reads each row as
a record of the entity, `resolve` turns every key into an identity — the record's own, to find
the one it updates, each lookup, each child's `@key` —, `build` matches the children and puts the
values on the record and judges it, `write` saves the batch. A batch that cannot be written
whole is written a record at a time (`write_each`), so every failure is a row's. A key is looked
up once per import, with one search per entity and kind of key per batch, never one per row. A
record is one whichever class of its family a file imports: the deliveries of a module take up the
moves the core imported (`take_up`), they never import them again.
"""

from collections import Counter
from collections.abc import Generator, Iterable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import batched, chain
from typing import Any, ClassVar

from pydantic import Field

from sincpro_framework.common.failures.problem import FieldError, pointer
from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.data_layer.object_storage import Access
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    CountMode,
    Criteria,
    Operator,
    Pagination,
    Specification,
)
from sincpro_framework.ddd.editing.editing import adapter_of, apply_values, recompute_whole
from sincpro_framework.ddd.editing.form_record import (
    blank,
    copied,
    promoted,
    with_rule_relations,
)
from sincpro_framework.ddd.editing.preview import read_only
from sincpro_framework.ddd.entity import EntityID, extensions
from sincpro_framework.ddd.entity.entity_collection import (
    EntityCollection,
    identity_name,
    identity_of,
)
from sincpro_framework.ddd.importing.external_key import ExternalKey
from sincpro_framework.ddd.importing.reading import ImportFormat, ImportRow, rows_of
from sincpro_framework.ddd.importing.shaping import (
    KEY,
    CellFormat,
    Holds,
    Lookup,
    children_in,
    is_blank,
    lookups_in,
    named_as_fields,
    shaped,
    slots_of,
    spelled,
    unknown_names,
)
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.reads.reads import EntityReads, declared_by, key_of
from sincpro_framework.ddd.repositories.capabilities import Extends, Transacts
from sincpro_framework.sincpro_abstractions import DataTransferObject, DryRunnable, Preview
from sincpro_framework.sincpro_logger import logger

FLAT = (ImportFormat.CSV, ImportFormat.EXCEL)
"""The formats that write a record's children on the rows below it."""


class _Undone(Exception):
    """A savepoint rolled back on purpose: a record of it failed, and what it changed is undone
    with it."""


class ImportMode(StrEnum):
    """What an import does with a record the file names: create it, update it, or either."""

    CREATE_OR_UPDATE = "create_or_update"
    """A record found by its key is updated, any other is created."""
    CREATE = "create"
    """Every record is new: one found by its key is refused."""
    UPDATE = "update"
    """Every record exists: one that is not found is refused."""


class ImportOutcome(StrEnum):
    """What the import did with one record."""

    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    """Found, and the file holds nothing it does not already hold: not written."""


class ResponseImport(DataTransferObject):
    """What an import did: how many records it created, updated and left as they were, the
    records it left out under `skip_invalid=True`, each pointing at its cell, and the columns it
    left out because they name no field."""

    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: list[FieldError] = []
    ignored: list[str] = []
    """The columns — a nested one by its path, `lines/colour` — that name no field of the entity:
    left out, not refused. `columns={"Notas": None}` drops one on purpose."""


class ImportOptions(DryRunnable):
    """What an import is told, whatever brings it the file: how to read the file and what to do
    with each record. `dry_run=True` reads, resolves and judges them all, and writes nothing.
    """

    format: ImportFormat
    sheet: str = ""
    """The sheet of a workbook; its first sheet when blank."""
    origin: str = "import"
    """Who named the records' external keys (`@key`): `"odoo"`, `"legacy_excel"`."""
    mode: ImportMode = ImportMode.CREATE_OR_UPDATE
    skip_invalid: bool = False
    """`False`: one invalid record refuses the whole file, naming every invalid record. `True`:
    an invalid record is left out and named in the answer, the rest is written."""
    columns: dict[str, str | None] = {}
    """A header renamed to a field, or dropped with `None`: `{"Razón social": "name"}`."""
    decimal: str = "."
    """The decimal separator of the numbers written as text; with `","` the point separates
    thousands."""
    date_format: str = ""
    """The format a date or a moment written as text is read in — `"%d/%m/%Y"`; blank, ISO 8601."""
    booleans: dict[str, bool] = {}
    """The words the file writes for a boolean beyond `true/false`, `yes/no`, `1/0` —
    `{"sí": True, "x": True, "no": False}` —, read with case and accents aside."""
    encoding: str = ""
    """The encoding of a CSV or a JSON file. Blank: UTF-8, else Windows-1252 — what Excel writes
    on Windows; one named is the only one tried."""
    batch_size: int = Field(default=500, gt=0)
    """How many records are read, resolved and saved at a time."""


class Import[T, R: ResponseImport](
    ImportOptions, ser_json_bytes="base64", val_json_bytes="base64"
):
    """The records of one entity, from a file the command carries — on the bus: a console, a
    demo loader, a test. A `bytes` field travels on no JSON wire; `ImportUpload` does."""

    content: bytes
    """The file."""


class ImportUpload[T, R: ResponseImport](ImportOptions):
    """The records of one entity, from a file uploaded beforehand and named by its id — the
    command REST and MCP publish, as every file travels: uploaded once by its own `PUT`, never
    inside a command.

        ticket = storage.publish(key, Access.WRITE, timedelta(minutes=10), max_uses=1,
                                 then=Grant(access=Access.READ, expires_in=timedelta(hours=1)))
        PUT /files/uploads/{ticket.id}                       the client sends the file
        CommandImportPartners(upload=ticket.id, format=ImportFormat.CSV)
    """

    upload: str
    """The id of the publication the file was uploaded with; it must open the file to read."""


@dataclass
class ImportRecord:
    """One record of the file on its way to the store: where it is, its values, how the file
    names it, and what became of it."""

    at: tuple[str | int, ...]
    values: dict[str, Any] = field(default_factory=dict)
    """As `apply_values` takes them, each record they name a `Lookup` until it is resolved."""
    keys: list[tuple[str, str]] = field(default_factory=list)
    """How the file names the record, in the order it is found by: its external key (`@key`),
    its identity, its natural key."""
    identity: str = ""
    """Its identity, once resolved: the stored record's, the one the file gives, or a new one."""
    new_key: bool = False
    """It has an external key the store does not hold yet: written with it."""
    stored: Any = None
    """The stored record it updates; `None` for a new one."""
    repeats: "ImportRecord | None" = None
    """The record above it in the batch the file names by the same key: this one updates it,
    as it would update it stored."""
    record: Any = None
    """The aggregate to save, once built."""
    lookups: list[Lookup] = field(default_factory=list)
    """Every record it names, its children's included."""
    child_keys: list[tuple[type, str, str]] = field(default_factory=list)
    """The external keys of the new children it writes — `(entity, identity, @key)` —, stored
    with it."""
    ignored: set[str] = field(default_factory=set)
    """The names it holds that the entity has no field for: left out."""
    outcome: ImportOutcome | None = None
    failure: exceptions.InvalidValue | None = None

    @property
    def same_record(self) -> list["ImportRecord"]:
        """This one and those above it in the batch that the file names by the same key, the
        nearest first: all of them are one record of the store, read for the last of the list.
        """
        same: list[ImportRecord] = [self]
        while (above := same[-1].repeats) is not None:
            same.append(above)
        return same

    def saved_as(self, entity: type) -> type:
        """The class the record is saved as: `entity`, or the module's whose fields the file
        fills, here or in those above that are the same record.

        {"number": "F-1", "route": "R7"}, Move    ->  MoveDelivery
        {"number": "F-1", "route": ""}, Move      ->  Move          a blank cell asks for no delivery
        """
        filled = {
            name
            for one in self.same_record
            for name, value in one.values.items()
            if not is_blank(value)
        }
        return extensions.class_for(entity, filled)


def whole_records(
    entity: type, rows: Iterable[ImportRow], flat: bool
) -> Iterator[tuple[tuple[str | int, ...], dict[str, Any]]]:
    """Each record of the file with its values, its children gathered from the rows below it.

        # number,lines/product_id,lines/quantity  —  F-1,SKU-7,2  ·  ,SKU-9,1
        ->  ((2,), {"number": "F-1", "lines": [{"product_id": "SKU-7", "quantity": "2"},
                                                {"product_id": "SKU-9", "quantity": "1"}]})

    1. A flat row whose own cells are all blank continues the record above it: the children it
       holds are added to that record's.
    Final: a JSON record comes as it is, nested already.
    """
    if not flat:
        for row in rows:
            yield row.at, row.cells
        return
    children = [
        name
        for name, slot in slots_of(entity).items()
        if slot.holds == Holds.RECORDS and not slot.by_id
    ]
    held: tuple[tuple[str | int, ...], dict[str, Any]] | None = None
    for row in rows:
        values = dict(row.cells)
        owned = {
            name: values.pop(name) for name in children if isinstance(values.get(name), dict)
        }
        if held is not None and is_blank(values):
            for name, child in owned.items():
                if not is_blank(child):
                    held[1].setdefault(name, []).append(child)
            continue
        if held is not None:
            yield held
        values.update(
            {name: [] if is_blank(child) else [child] for name, child in owned.items()}
        )
        held = (row.at, values)
    if held is not None:
        yield held


def _positions(record: Any, path: tuple[str | int, ...]) -> tuple[str | int, ...]:
    """A path into the record with each child named by its position, as the file holds it,
    instead of by its identity, as a check names it: `("lines", "0192…", "qty")` → `("lines", 1,
    "qty")`."""
    found: list[str | int] = []
    value = record
    for part in path:
        items = list(value) if isinstance(value, (list, EntityCollection)) else None
        if items is not None and isinstance(part, str):
            part = next(
                (at for at, one in enumerate(items) if str(identity_of(one)) == part), part
            )
        found.append(part)
        if items is not None and isinstance(part, int):
            value = items[part] if part < len(items) else None
        else:
            value = getattr(value, str(part), None)
    return tuple(found)


def located(
    error: exceptions.InvalidValue, at: tuple[str | int, ...], record: Any
) -> list[exceptions.InvalidValue]:
    """Each failure of a record as a cell of the file: its position, then the field it names —
    a child by its position in the record.

        located(InvalidValue("must be > 0", ("lines", "0192…", "quantity")), (12,), invoice)
            ->  [InvalidValue("must be > 0", (12, "lines", 1, "quantity"), "content")]
    """
    failures = error.failures if isinstance(error, exceptions.ChecksFailed) else (error,)
    return [
        exceptions.InvalidValue(
            str(one), (*at, *_positions(record, one.path)), "content", one.rule
        )
        for one in failures
    ]


def leave_out_dependents(
    batch: list[ImportRecord], keys: dict[tuple[type, str, str], list[str]]
) -> None:
    """A record that names a record of this import left out is left out too, and the keys of
    every new record left out are forgotten — no record, in this batch or a later one, points at
    a record that is never written.

    1. The new records of the batch that failed.
    2. Each record that names one of them fails, naming it; a new one joins them, so a chain
       (C → B → A) is followed to its end.
    Final: their keys dropped from the import's.
    """
    gone = {
        one.identity
        for one in batch
        if one.failure is not None and one.outcome == ImportOutcome.CREATED
    }
    reached = set(gone)
    while reached:
        reached = set()
        for one in batch:
            lookup = next((named for named in one.lookups if named.identity in gone), None)
            if one.failure is not None or lookup is None:
                continue
            one.failure = exceptions.InvalidValue(
                f"the {lookup.entity.__name__} {lookup.by} {lookup.key!r} names is left out",
                lookup.path,
            )
            if one.outcome == ImportOutcome.CREATED:
                reached.add(one.identity)
        gone |= reached
    if gone:
        for named in [named for named, ids in keys.items() if ids and ids[0] in gone]:
            del keys[named]


def written_relations(entity: type, records: list[dict[str, Any]]) -> Specification | None:
    """The relations the file writes on `records`, at every level — what a stored record is read
    with, so each child, and each child's child, is matched to the one it names.

        written_relations(Invoice, [{"lines": [{"taxes": [{…}]}]}])
            ->  Specification({"lines": Criteria(specification=Specification({"taxes": …}))})
    """
    slots = slots_of(entity)
    children: dict[str, list[dict[str, Any]]] = {}
    for values in records:
        for name, value in values.items():
            slot = slots.get(name)
            if slot is None or slot.holds != Holds.RECORDS:
                continue
            held = children.setdefault(name, [])
            if not slot.by_id and isinstance(value, list):
                held.extend(one for one in value if isinstance(one, dict))
    if not children:
        return None
    return Specification(
        {
            name: Criteria(
                specification=written_relations(slots[name].target or entity, held)
            )
            for name, held in children.items()
        }
    )


@contextmanager
def failing(one: ImportRecord) -> Generator[None]:
    """The block where what refuses `one` — a value its field cannot take, a rule of its own — is
    its failure, at its row, and the import goes on with the others."""
    try:
        yield
    except exceptions.InvalidValue as error:
        one.failure = error
    except exceptions.DomainError as error:
        one.failure = exceptions.InvalidValue(str(error))


def matched_children(
    entity: type, values: dict[str, Any], record: Any
) -> Iterator[tuple[type, str, str]]:
    """Each child the file writes made the child of `record` it names — that child's identity
    put among its values, so `apply_values` edits it in place —, and the external key of each new
    child yielded, for `write` to store with it.

        record.lines = [L1(code="A"), L2(code="B")]
        values["lines"] = [{"code": "B", "qty": 3}, {"qty": 1}, {"@key": "x-9", "qty": 2}]
            ->  [{"id": L2.id, …}, {"id": L1.id, …}, {"id": <new>, …}]
                yields (InvoiceLine, <new>, "x-9")

    1. A child the file names by its `id` — or by an `@key` `resolve` found — is that child.
    2. One naming its natural key (`DEFAULT_GET_ID`, when it is not the identity) is the child
       holding it, or a new one.
    3. One naming no key takes the place of the child at its position among those no key
       named, in the order they were created — a UUID v7 orders by time —: the same file
       imported twice changes nothing, and a line added at the end is one new line.
    4. A new one with an `@key` takes a new identity, and its key is yielded.
    Final: the children of each matched child matched the same way, against that child.
    """
    for name, slot in slots_of(entity).items():
        children = values.get(name)
        if slot.holds != Holds.RECORDS or slot.by_id or not isinstance(children, list):
            continue
        kind: type = slot.target or entity
        identity, natural = identity_name(kind), key_of(kind)
        try:
            held = list(getattr(record, name, None) or ()) if record is not None else []
        except exceptions.RelationNotResolved:
            held = []
        by_identity = {str(identity_of(one)): one for one in held}
        by_natural = (
            {str(getattr(one, natural)): one for one in held} if natural != identity else {}
        )
        mappings = [one for one in children if isinstance(one, dict)]
        unnamed: list[dict[str, Any]] = []
        for child in mappings:
            if child.get(identity) or KEY in child:
                continue
            if natural != identity and not is_blank(child.get(natural)):
                found = by_natural.get(str(child[natural]))
                if found is not None:
                    child[identity] = str(identity_of(found))
                continue
            unnamed.append(child)
        taken = {str(child[identity]) for child in mappings if child.get(identity)}
        free = sorted(
            (one for one in held if str(identity_of(one)) not in taken),
            key=lambda one: str(identity_of(one)),
        )
        for child, one in zip(unnamed, free):
            child[identity] = str(identity_of(one))
        for child in mappings:
            key = child.pop(KEY, None)
            if key is not None and not child.get(identity):
                child[identity] = new_entity_id()
                yield kind, child[identity], key
            elif key is not None:
                yield kind, str(child[identity]), key
            yield from matched_children(
                kind, child, by_identity.get(str(child.get(identity)))
            )


def applied(value: Any, records: dict[type, dict[str, Any]]) -> Any:
    """The values with each record they name resolved: the identity a key field holds, the record
    a relation holds."""
    if isinstance(value, Lookup):
        return records[value.entity][value.identity] if value.record else value.identity
    if isinstance(value, dict):
        return {name: applied(one, records) for name, one in value.items()}
    if isinstance(value, list):
        return [applied(one, records) for one in value if one is not None]
    return value


def identity_read(kind: type, value: Any) -> Any:
    """An identity as the file writes it, read as `kind` holds it: a UUID v7 in its one
    spelling, whatever spelling the file uses; any other value as `kind`'s identity field reads
    it — an `Entity`'s is a text, so a fixed record keeps the project's own (`DIRECTORIO`).

        identity_read(Country, "01A23786-4575-75AD-…")    ->  "01a23786457575ad…"
        identity_read(Organo, "DIRECTORIO")               ->  "DIRECTORIO"

    Raises `ValueError` when the identity field does not read it either."""
    try:
        return adapter_of(EntityID).validate_python(value)
    except ValueError:
        held = model_of(kind).annotations[identity_name(kind)]
        return adapter_of(held).validate_python(value)


class EntityImports[T](EntityReads[T]):
    """The Feature that answers `Import` for one entity — and every read `EntityReads` answers,
    so one Feature can serve an entity's screens and its imports.

    @sales.feature([QueryListPartners, CommandImportPartners])
    class PartnerImports(EntityImports[Partner]):
        def build(self, dto: CommandImportPartners, batch: list[ImportRecord]) -> None:
            super().build(dto, batch)           # the file's values on each record, judged
            ...                                 # then a rule of this import alone
    """

    external_keys: ClassVar[type[ExternalKey]] = ExternalKey
    """Where the external keys are: `ExternalKey`, or the bounded context's subclass of it when
    two contexts share a mapper registry."""

    def content_of(self, dto: Any) -> bytes:
        """The file: what an `Import` carries, or the object the publication an `ImportUpload`
        names opens to read, from the dependency named `storage` (an `ObjectStorage`) — checked
        by a dry run, which spends no use, redeemed by the import. Override it to read the file
        from elsewhere."""
        if isinstance(dto, Import):
            return dto.content
        storage = getattr(self, "storage", None)
        if storage is None:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} names an upload, and the bus has no dependency named "
                "'storage': add the ObjectStorage it was uploaded to, or override content_of()"
            )
        found = storage.check if dto.dry_run else storage.redeem
        return storage.get(found(dto.upload, Access.READ).key)

    def rows(self, dto: Any) -> Iterator[ImportRow]:
        """The rows of the file, as its format reads them. Override it to read a format of
        its own — each row's cells nested, as JSON writes a record."""
        return rows_of(self.content_of(dto), dto.format, dto.sheet, dto.columns, dto.encoding)

    def records(self, dto: Any, rows: Iterable[ImportRow]) -> Iterator[ImportRecord]:
        """Each record of the file, read as a record of the entity: each name read as the field
        it names, by its name or its label (`named_as_fields`), its values made what their
        fields read and the records they name marked (`shaped`), the keys the file names it by,
        and the names it holds that the entity has no field for — the header's, once, for a
        flat file. What the installed modules add to the entity are fields of it here. A record
        that does not read carries why."""
        entity, _ = declared_by(type(dto))
        modules = tuple(extensions.under(entity))
        natural, identity = key_of(entity), identity_name(entity)
        cells = CellFormat(
            dto.decimal,
            dto.date_format,
            {spelled(word): value for word, value in dto.booleans.items()},
        )
        flat = dto.format in FLAT
        rows = (
            ImportRow(row.at, named_as_fields(entity, row.cells, modules)) for row in rows
        )
        first = next(rows, None)
        if first is None:
            return
        header = unknown_names(entity, first.cells, modules=modules) if flat else set()
        for at, values in whole_records(entity, chain([first], rows), flat):
            one = ImportRecord(at, ignored=header if at == first.at else set())
            if not flat:
                one.ignored = unknown_names(entity, values, modules=modules)
            try:
                own = {name: values.pop(name, None) for name in (KEY, identity)}
                if not is_blank(own[identity]):
                    try:
                        own[identity] = identity_read(entity, own[identity])
                    except ValueError as error:
                        raise exceptions.InvalidValue(
                            f"{identity} {own[identity]!r} is not an identity of "
                            f"{entity.__name__}",
                            (identity,),
                        ) from error
                one.values = shaped(entity, values, cells, modules=modules)
                if natural != identity:
                    own[natural] = one.values.get(natural)
                one.keys = [(by, str(key)) for by, key in own.items() if not is_blank(key)]
                one.lookups = list(lookups_in(one.values))
            except exceptions.InvalidValue as error:
                one.failure = error
            yield one

    def identities(
        self, dto: Any, kind: type, by: str, keys: list[str]
    ) -> dict[tuple[type, str, str], list[str]]:
        """The identities of the records of `kind` each key names, in one search: by the
        external key in the import's origin, or by the field `by` — each key read as the field
        reads it (`"007"` is the code `7`), answered under the text the file wrote. A key no
        record holds names none; one two records hold names both.

            identities(dto, Country, "code", ["BO", "XX"])
                ->  {(Country, "code", "BO"): ["0192…"], (Country, "code", "XX"): []}

        An external key names a record whatever class it was imported as: the one the core gave a
        move finds its delivery, once the move is one. A key `kind` itself was imported by is
        asked before those of the other classes of the record.
        """
        repository = self.reads_from()
        found: dict[tuple[type, str, str], list[str]] = {(kind, by, one): [] for one in keys}
        page = Pagination(limit=max(len(keys), 1))
        if by == KEY:
            classes = extensions.classes_of(extensions.root_of(kind))
            criteria = Criteria(
                selection=All(
                    all=[
                        Condition(field="origin", value=dto.origin),
                        Condition(
                            field="entity_type",
                            operator=Operator.IN,
                            value=[one.__name__ for one in classes],
                        ),
                        Condition(field="key", operator=Operator.IN, value=keys),
                    ]
                ),
                pagination=page,
                count=CountMode.NONE,
            )
            try:
                stored = repository.fetch_all(self.external_keys, criteria)
            except exceptions.ProgrammingError as error:
                name = self.external_keys.__name__
                raise exceptions.ProgrammingError(
                    f"the file names records by {KEY}, and {type(repository).__name__} stores no "
                    f"{name}: map one table for them — map_aggregates(registry, {{{name}: "
                    f'external_key_table("<context>_external_keys", metadata)}})'
                ) from error
            its_own = [one for one in stored if one.entity_type == kind.__name__]
            known = {one.key for one in its_own}
            others = [one for one in stored if one.key not in known]
            if others:
                identity = identity_name(kind)
                held = self.identities(
                    dto, kind, identity, sorted({one.entity_id for one in others})
                )
                others = [one for one in others if held[(kind, identity, one.entity_id)]]
            for named in (*its_own, *others):
                holders = found[(kind, by, named.key)]
                if named.entity_id not in holders:
                    holders.append(named.entity_id)
            return found
        reader = adapter_of(model_of(kind).annotations[by])
        by_identity = by == identity_name(kind)
        typed: dict[str, Any] = {}
        written: dict[str, list[str]] = {}
        for one in keys:
            try:
                value = (
                    identity_read(kind, one) if by_identity else reader.validate_python(one)
                )
            except ValueError:
                continue
            typed[str(value)] = value
            written.setdefault(str(value), []).append(one)
        if not typed:
            return found
        criteria = Criteria(
            selection=Condition(field=by, operator=Operator.IN, value=list(typed.values())),
            pagination=page,
            count=CountMode.NONE,
        )
        for record in repository.fetch_all(kind, criteria):
            for one in written.get(str(getattr(record, by)), []):
                found[(kind, by, one)].append(str(identity_of(record)))
        return found

    def import_reading(self, entity: type, records: list[ImportRecord]) -> Criteria:
        """What is read of the stored records an import changes: the relations the file writes at
        every level (`written_relations`), whole, and what the rules of each class read
        (`with_rule_relations`)."""
        written = written_relations(entity, [one.values for one in records])
        return with_rule_relations(entity, Criteria(specification=written))

    def _read_as(self, needed: type, records: list[ImportRecord]) -> dict[str, Any]:
        """The stored records, by identity, read as `needed` — those that are not one yet, as the
        class it extends: the move the core has, when the file gives it a route.

        One that is of `needed` and is not read as it — a rule of the module leaves it out for
        this caller — is not here: read as a move, it would be written.
        """
        reading = self.import_reading(needed, records)
        stored: dict[str, Any] = {}
        asked: tuple[type, ...] = ()
        for kind in (needed, *extensions.above(needed)):
            missing = [one.identity for one in records if one.identity not in stored]
            if not missing:
                break
            criteria = reading.model_copy(
                update={
                    "selection": Condition(
                        field=identity_name(kind), operator=Operator.IN, value=missing
                    ),
                    "pagination": Pagination(limit=len(missing)),
                    "count": CountMode.NONE,
                }
            )
            for record in self.reads_from().fetch_all(kind, criteria):
                if not isinstance(record, asked):
                    stored[str(identity_of(record))] = record
            asked = (*asked, kind)
        return stored

    def _left_out(
        self, entity: type, stored: dict[str, Any], names: dict[str, set[str]]
    ) -> set[str]:
        """The identities of the stored records the file gives a field of a module, blank or not,
        that this caller does not read as the class they are.

        Context: a blank route asks for no delivery, so its row reads the core's move; on a move
        that is a delivery it clears the route, and the rule of the module says whether it may.
        """
        owners = {
            name: owner.entity
            for name in set().union(*names.values())
            if (owner := extensions.owner_of(entity, name)) is not None
        }
        by_class: dict[type, list[str]] = {}
        for identity, record in stored.items():
            if any(
                isinstance(record, owners[one]) for one in names[identity] & owners.keys()
            ):
                by_class.setdefault(type(record), []).append(identity)
        left_out: set[str] = set()
        for kind, identities in by_class.items():
            criteria = Criteria(
                selection=Condition(
                    field=identity_name(kind), operator=Operator.IN, value=identities
                ),
                pagination=Pagination(limit=len(identities)),
                count=CountMode.NONE,
            )
            read = self.reads_from().fetch_all(kind, criteria)
            left_out |= set(identities) - {str(identity_of(one)) for one in read}
        return left_out

    def read_stored(self, dto: Any, batch: list[ImportRecord]) -> None:
        """The stored records the batch updates, read as the file needs them (`import_reading`) in
        one search per class they are saved as; one that is not read, or that is left out as the
        class it is (`_left_out`), fails, naming the key that found it."""
        entity, _ = declared_by(type(dto))
        saved_as: dict[int, type] = {}
        names: dict[str, set[str]] = {}
        for one in batch:
            names.setdefault(one.identity, set()).update(one.values)
            with failing(one):
                saved_as[id(one.same_record[-1])] = one.saved_as(entity)
        by_class: dict[type, list[ImportRecord]] = {}
        for one in batch:
            is_stored = one.repeats is None and one.outcome == ImportOutcome.UPDATED
            if is_stored and one.failure is None:
                by_class.setdefault(saved_as[id(one)], []).append(one)
        for needed, records in by_class.items():
            stored = self._read_as(needed, records)
            left_out = self._left_out(
                entity,
                {key: one for key, one in stored.items() if type(one) is not needed},
                names,
            )
            for one in records:
                one.stored = None if one.identity in left_out else stored.get(one.identity)
                if one.stored is None:
                    by, key = one.keys[0]
                    one.failure = exceptions.InvalidValue(
                        f"the {needed.__name__} {by} {key!r} names is not one that can be read",
                        (by,),
                    )

    def _search_keys(
        self,
        dto: Any,
        batch: list[ImportRecord],
        keys: dict[tuple[type, str, str], list[str]],
    ) -> dict[tuple[str, str], list[str]]:
        """The identities the batch's own keys name, for this batch alone; those of the records it
        references are added to `keys`, which lasts the whole import. One search per entity and
        kind of key, for the keys not known yet.

        Context: a key no record of `entity` holds is looked for in the classes it extends, the
        nearest first — a module's file names the move the core has, before it is a delivery.
        """
        entity, _ = declared_by(type(dto))
        named: dict[str, set[str]] = {}
        asked: dict[tuple[type, str], set[str]] = {}
        for one in batch:
            for by, key in one.keys:
                named.setdefault(by, set()).add(key)
            for lookup in one.lookups:
                if (lookup.entity, lookup.by, lookup.key) not in keys:
                    asked.setdefault((lookup.entity, lookup.by), set()).add(lookup.key)
        own: dict[tuple[str, str], list[str]] = {}
        for by, wanted in named.items():
            for kind in (entity, *extensions.above(entity)):
                missing = sorted(key for key in wanted if not own.get((by, key)))
                if not missing or (by != KEY and by not in slots_of(kind)):
                    break
                found = self.identities(dto, kind, by, missing)
                own.update({(by, key): ids for (_, _, key), ids in found.items()})
        for (kind, by), wanted in asked.items():
            keys.update(self.identities(dto, kind, by, sorted(wanted)))
        return own

    def _identify_children(self, dto: Any, batch: list[ImportRecord]) -> None:
        """Each child a stored record is found for by its `@key` takes that record's identity as
        its own, in place of the key."""
        entity, _ = declared_by(type(dto))
        named: dict[type, dict[str, list[dict[str, Any]]]] = {}
        for one in batch:
            for kind, child in children_in(entity, one.values):
                if KEY in child and not child.get(identity_name(kind)):
                    named.setdefault(kind, {}).setdefault(child[KEY], []).append(child)
        for kind, by_key in named.items():
            found = self.identities(dto, kind, KEY, sorted(by_key))
            for key, children in by_key.items():
                ids = found.get((kind, KEY, key), [])
                for child in children if len(ids) == 1 else []:
                    child[identity_name(kind)] = ids[0]
                    del child[KEY]

    def _identify(
        self,
        dto: Any,
        one: ImportRecord,
        own: Mapping[tuple[str, str], list[str]],
        seen: dict[tuple[str, str], ImportRecord],
    ) -> None:
        """One record's identity and outcome, or the `InvalidValue` it is refused with.

        1. Found by the record above it in the batch with one of its keys — it updates that
           one —, else by the first of its keys a stored record holds; two records holding a
           key, or two keys naming different records, is refused.
        2. `mode` refuses one that exists, or one that does not.
        Final: the identity found; for a new one, the one the file gives, or a new one.
        """
        entity, _ = declared_by(type(dto))
        one.repeats = next((seen[named] for named in one.keys if named in seen), None)
        matched = one.repeats.identity if one.repeats is not None else ""
        for by, key in [] if one.repeats is not None else one.keys:
            found = own.get((by, key), [])
            if len(found) > 1:
                raise exceptions.InvalidValue(
                    f"{len(found)} {entity.__name__} have {by} {key!r}", (by,)
                )
            if found and matched and found[0] != matched:
                raise exceptions.InvalidValue(
                    f"{one.keys[0][0]} {one.keys[0][1]!r} names one {entity.__name__}, "
                    f"and {by} {key!r} another",
                    (by,),
                )
            matched = matched or (found[0] if found else "")
        seen.update({named: one for named in one.keys})
        one.new_key = one.repeats is None and any(
            by == KEY and not own.get((KEY, key)) for by, key in one.keys
        )
        naming = f"{one.keys[0][0]} {one.keys[0][1]!r}" if one.keys else "no key"
        where = (one.keys[0][0],) if one.keys else ()
        if matched and dto.mode == ImportMode.CREATE:
            raise exceptions.InvalidValue(
                f"a {extensions.root_of(entity).__name__} with {naming} exists already", where
            )
        if not matched and dto.mode == ImportMode.UPDATE:
            raise exceptions.InvalidValue(f"no {entity.__name__} has {naming}", where)
        given = dict(one.keys).get(identity_name(entity), "")
        one.identity = matched or given or new_entity_id()
        one.outcome = ImportOutcome.UPDATED if matched else ImportOutcome.CREATED

    def _resolve_references(
        self,
        dto: Any,
        one: ImportRecord,
        keys: Mapping[tuple[type, str, str], list[str]],
    ) -> None:
        """Each record `one` names takes the identity its key names, or is refused naming it —
        for no record with that key, or for several."""
        entity, _ = declared_by(type(dto))
        for lookup in one.lookups:
            found = keys.get((lookup.entity, lookup.by, lookup.key), [])
            if len(found) != 1:
                itself = extensions.root_of(lookup.entity) is extensions.root_of(entity)
                where = ", stored or earlier in the file" if itself else ""
                raise exceptions.InvalidValue(
                    f"{len(found) or 'no'} {lookup.entity.__name__} "
                    f"{'have' if found else 'has'} {lookup.by} {lookup.key!r}{where}",
                    lookup.path,
                )
            lookup.identity = found[0]

    def resolve(
        self,
        dto: Any,
        batch: list[ImportRecord],
        keys: dict[tuple[type, str, str], list[str]],
    ) -> None:
        """Every key of the batch turned into an identity: each record's own — finding the
        stored record it updates — and each record it names.

        1. The keys not known yet are searched, one search per entity and kind of key: the
           records' own for this batch alone, the references added to `keys` for the whole import,
           and the `@key` of each child, which a child found by it takes as its `id`.
        2. Each record, in the file's order: its identity and outcome (`_identify`), then the
           records it names (`_resolve_references`). When the entity references itself — as any
           of the classes its record is —, the keys of a record are added to `keys`, so a record
           below finds it.
        3. The stored records the batch updates (`read_stored`), with the relations the file
           writes and those their computations read.
        Final: each record with its identity and outcome, or its failure.
        """
        entity, _ = declared_by(type(dto))
        alive = [one for one in batch if one.failure is None]
        own = self._search_keys(dto, alive, keys)
        self._identify_children(dto, alive)
        referenced = {lookup.entity for one in alive for lookup in one.lookups}
        root = extensions.root_of(entity)
        itself = [kind for kind in referenced if extensions.root_of(kind) is root]
        seen: dict[tuple[str, str], ImportRecord] = {}
        for one in alive:
            with failing(one):
                self._identify(dto, one, own, seen)
                for kind in itself:
                    if one.saved_as(entity) in extensions.classes_of(kind):
                        for by, key in (*one.keys, (identity_name(entity), one.identity)):
                            if not keys.get((kind, by, key)):
                                keys[(kind, by, key)] = [one.identity]
                self._resolve_references(dto, one, keys)
        self.read_stored(dto, [one for one in alive if one.failure is None])

    def records_held(self, batch: list[ImportRecord]) -> dict[type, dict[str, Any]]:
        """The records the relations of the batch hold — a many-to-many —, by their class and
        identity, read in one search per class for all of it."""
        wanted: dict[type, set[str]] = {}
        for one in batch:
            for lookup in one.lookups:
                if lookup.record:
                    wanted.setdefault(lookup.entity, set()).add(lookup.identity)
        records: dict[type, dict[str, Any]] = {}
        for kind, ids in wanted.items():
            criteria = Criteria(
                selection=Condition(
                    field=identity_name(kind), operator=Operator.IN, value=sorted(ids)
                ),
                pagination=Pagination(limit=len(ids)),
                count=CountMode.NONE,
            )
            records[kind] = {
                str(identity_of(record)): record
                for record in self.reads_from().fetch_all(kind, criteria)
            }
        return records

    def _put_values(
        self, entity: type, one: ImportRecord, records: dict[type, dict[str, Any]]
    ) -> bool:
        """The file's values put on the record they are for — the stored one, or a new one under its
        identity —, each child matched to the child it names (`matched_children`), and whether they
        changed anything (`apply_values`). A record it references that is not stored, or a record it
        repeats that was left out, is an `InvalidValue`.

        A record that is not of the class the values need — a move of the core, given a route — is
        judged on a copy that is (`promoted`), and changes for it: `write` takes the stored one up.
        A field of a module that is blank says nothing of a record that is not of that module.

        One that repeats a record above it is built on a copy where the store has no savepoint to
        undo it with: refused, it leaves the one above as it was.
        """
        missing = next(
            (
                lookup
                for lookup in one.lookups
                if lookup.record and lookup.identity not in records.get(lookup.entity, {})
            ),
            None,
        )
        if missing is not None:
            raise exceptions.InvalidValue(
                f"the {missing.entity.__name__} {missing.by} {missing.key!r} names is not "
                "stored yet: a many-to-many names records stored before the import",
                missing.path,
            )
        if one.repeats is not None and one.repeats.failure is not None:
            raise exceptions.InvalidValue(
                f"it repeats the record at {'/'.join(map(str, one.repeats.at))}, "
                "which is left out",
                (one.keys[0][0],),
            )
        record = one.repeats.record if one.repeats is not None else one.stored
        needed = one.saved_as(entity)
        extended = record is not None and not isinstance(record, needed)
        if record is None:
            record = blank(needed)
            setattr(record, identity_name(entity), one.identity)
        elif extended:
            record = promoted(copied(record), needed)
        elif one.repeats is not None and not hasattr(self.reads_from(), "savepoint"):
            record = copied(record)
        one.record = record
        fields = model_of(type(record)).annotations
        values = applied(
            {
                name: value
                for name, value in one.values.items()
                if name in fields or extensions.owner_of(entity, name) is None
            },
            records,
        )
        one.child_keys = list(matched_children(type(record), values, record))
        return bool(apply_values(record, values)) or extended

    def build(self, dto: Any, batch: list[ImportRecord]) -> None:
        """Each record of the batch built and judged — what a save would refuse is refused here,
        at its row, before anything is written.

        1. The records a relation holds (a many-to-many) are read in one search per entity for
           the whole batch (`records_held`).
        2. The records of the batch together, and then each one that repeats another of the file,
           on the record the first one built:
           2.1 The file's values put on each (`_put_values`).
           2.2 What their keys name now read for all of them at once (`refresh_references`): the
               amount of a line is computed with the product the file names.
           2.3 The computed fields of each brought up to date and every `@check` judged
               (`recompute_whole`); one that passes is the record of those it repeats too.
        Final: a stored record the file changes nothing of is `UNCHANGED`; one refused, by its
        values or by a rule, has its failure (`failing`).
        """
        entity, _ = declared_by(type(dto))
        alive = [one for one in batch if one.failure is None]
        records = self.records_held(alive)
        readings: dict[type, Criteria] = {}
        for together in (
            [one for one in alive if one.repeats is None],
            *([one] for one in alive if one.repeats is not None),
        ):
            unchanged: list[ImportRecord] = []
            for one in together:
                with failing(one):
                    if not self._put_values(entity, one, records):
                        unchanged.append(one)
            built = [one for one in together if one.failure is None]
            by_class: dict[type, list[Any]] = {}
            for one in built:
                by_class.setdefault(type(one.record), []).append(one.record)
            for kind, its_records in by_class.items():
                if kind not in readings:
                    readings[kind] = self.import_reading(kind, alive)
                self.refresh_references(its_records, readings[kind])
            for one in built:
                with failing(one):
                    recompute_whole(one.record)
                    for same in one.same_record:
                        same.record = one.record
            for one in unchanged:
                if one.failure is None and one.outcome == ImportOutcome.UPDATED:
                    one.outcome = ImportOutcome.UNCHANGED

    def take_up(self, dto: Any, records: list[ImportRecord]) -> None:
        """Each stored record the file makes one of a module — the move the core has, given its
        route — given the rows of the module it lacks (`Extends`).

        Context: until here it was judged on a copy, so a record that is refused is left as it was.

        1. The records whose stored one is not of the class they were built as; each extended.
        2. Built again on the one the store answers for each, with those that repeat them.
        Final: each counts as updated whatever its values change, for it is a record of the module
        now; one that is refused on the way undoes the batch, to be written a record at a time.
        """
        taken = [
            one
            for one in records
            if one.stored is not None and not isinstance(one.stored, type(one.record))
        ]
        if not taken:
            return
        repository = self.reads_from()
        if not isinstance(repository, Extends):
            raise exceptions.ProgrammingError(
                f"{type(repository).__name__} cannot give a {type(taken[0].stored).__name__} the "
                f"rows of {type(taken[0].record).__name__}: it holds no extensions apart from the "
                "entity"
            )
        for one in taken:
            one.stored = repository.extend(one.stored, type(one.record))
        extended = {id(one) for one in taken}
        again = [one for one in records if id(one.same_record[-1]) in extended]
        self.build(dto, again)
        for one in taken:
            one.outcome = ImportOutcome.UPDATED
        if any(one.failure is not None for one in again):
            raise _Undone

    def write(self, dto: Any, records: list[ImportRecord]) -> None:
        """`records` saved: the stored ones the file makes records of a module taken up
        (`take_up`), the aggregates created or changed, then the external keys the store did not
        hold — the records' own and their new children's —, in the unit of work of the import, so
        a record and its keys are stored together or not at all.

        An external key is stored for the record, not for the class it was imported as: under the
        name of the entity its class extends."""
        entity, _ = declared_by(type(dto))
        repository = self.reads_from()
        self.take_up(dto, records)
        changed = list(
            {
                id(one.record): one.record
                for one in records
                if one.outcome in (ImportOutcome.CREATED, ImportOutcome.UPDATED)
            }.values()
        )
        if changed:
            repository.save(changed)
        named = [
            self.external_keys(
                origin=dto.origin,
                entity_type=extensions.root_of(entity).__name__,
                entity_id=one.identity,
                key=dict(one.keys)[KEY],
            )
            for one in records
            if one.new_key
        ] + [
            self.external_keys(
                origin=dto.origin,
                entity_type=extensions.root_of(kind).__name__,
                entity_id=identity,
                key=key,
            )
            for one in records
            for kind, identity, key in one.child_keys
        ]
        if named:
            repository.save(named)

    def write_each(self, dto: Any, batch: list[ImportRecord]) -> None:
        """The batch written a record at a time, once it could not be written whole: a record
        failed while the batch was built, or the store refused it — a value it holds unique, a
        foreign key, a `NOT NULL`, a rule a save hook enforces.

        1. Each record still alive, with the records of the file that repeat it, is one group.
        2. On a store with savepoints, each group is read, built and written in a savepoint of
           its own (`read_stored`, `build`, `write`) — the batch's was undone, so nothing it built
           is held —, and a group that fails is undone alone. On a store without them, each group
           is written again as it was built.
        3. A group that fails is failed at its rows — with the store's answer when the store
           refused it —; one naming a new record that failed fails too, naming it.
        Final: each record of the batch written, or failed. A `TransactionConflict` is the whole
        unit of work's, never a record's: it is raised, for the unit to be run again.
        """
        savepoint = getattr(self.reads_from(), "savepoint", None)
        groups: dict[int, list[ImportRecord]] = {}
        for one in batch:
            if one.failure is None:
                groups.setdefault(id(one.same_record[-1]), []).append(one)
        gone: set[str] = set()
        for group in groups.values():
            named = next(
                (
                    lookup
                    for one in group
                    for lookup in one.lookups
                    if lookup.identity in gone
                ),
                None,
            )
            try:
                if named is not None:
                    raise exceptions.InvalidValue(
                        f"the {named.entity.__name__} {named.by} {named.key!r} names is left out",
                        named.path,
                    )
                if savepoint is None:
                    self.write(dto, group)
                    continue
                with savepoint():
                    for one in group:
                        one.record = None
                        if one.stored is not None:
                            one.outcome = ImportOutcome.UPDATED
                    self.read_stored(dto, group)
                    self.build(dto, group)
                    if any(one.failure is not None for one in group):
                        raise _Undone
                    self.write(dto, group)
                continue
            except exceptions.TransactionConflict:
                raise
            except _Undone:
                failure = next(one.failure for one in group if one.failure is not None)
            except exceptions.InvalidValue as error:
                failure = error
            except exceptions.DomainError as error:
                failure = exceptions.InvalidValue(str(error))
            for one in group:
                one.failure = one.failure or failure
                if one.outcome == ImportOutcome.CREATED:
                    gone.add(one.identity)

    def write_batch(
        self,
        dto: Any,
        batch: list[ImportRecord],
        keys: dict[tuple[type, str, str], list[str]],
    ) -> bool:
        """The batch built and written — in one savepoint when the store offers them — and
        whether the import goes on writing.

        1. Built and judged; the records naming one left out are left out (`build`).
        2. With no record left out, written whole: one write per batch.
        3. A batch that cannot be written whole — a record left out while it was built, or one
           the store refused (`DomainError`, or an `InvalidValue` a save hook raised) — is
           undone, and written a record at a time (`write_each`) when the import skips invalid
           records; with a record left out and none skipped, nothing more is written.
        Final: `True` while the import may write; a `TransactionConflict` is the whole unit of
        work's, raised for it to be run again.
        """
        savepoint = getattr(self.reads_from(), "savepoint", None)
        try:
            with savepoint() if savepoint is not None else nullcontext():
                self.build(dto, batch)
                leave_out_dependents(batch, keys)
                if any(one.failure is not None for one in batch):
                    raise _Undone
                self.write(dto, batch)
            return True
        except exceptions.TransactionConflict:
            raise
        except _Undone:
            if not dto.skip_invalid:
                return False
        except (exceptions.DomainError, exceptions.InvalidValue):
            pass
        self.write_each(dto, batch)
        leave_out_dependents(batch, keys)
        return dto.skip_invalid or all(one.failure is None for one in batch)

    def import_records(self, dto: Any) -> Any:
        """The file imported, batch by batch, in one unit of work.

        1. Each batch is resolved, then built and written (`write_batch`) — unless the import is
           a dry run, or a record was invalid and the import does not skip them: from then on
           the file is only built and judged, so the refusal names every invalid record, not
           only the first.
        2. Its invalid records are located in the file.
        3. A store that does not transact writes batch by batch, and says so once.
        Final: `ImportRefused` with every failure — nothing written —, or what was done.
        """
        entity, response = declared_by(type(dto))
        repository = self.reads_from()
        transacts = isinstance(repository, Transacts)
        if not transacts and not dto.dry_run:
            logger.warning(
                f"{type(repository).__name__} does not transact: the import of {entity.__name__} "
                "writes batch by batch, and a failure leaves the batches before it written"
            )
        failures: list[exceptions.InvalidValue] = []
        ignored: set[str] = set()
        done: Counter[ImportOutcome] = Counter()
        writing = not dto.dry_run
        keys: dict[tuple[type, str, str], list[str]] = {}
        if dto.dry_run:
            unit = read_only()
        else:
            unit = repository.context() if transacts else nullcontext()
        with unit:
            for chunk in batched(self.records(dto, self.rows(dto)), dto.batch_size):
                batch = list(chunk)
                self.resolve(dto, batch, keys)
                if writing:
                    writing = self.write_batch(dto, batch, keys)
                else:
                    self.build(dto, batch)
                    leave_out_dependents(batch, keys)
                for one in batch:
                    ignored |= one.ignored
                    if one.failure is not None:
                        failures.extend(located(one.failure, one.at, one.record))
                done.update(
                    one.outcome for one in batch if one.failure is None and one.outcome
                )
            if failures and not dto.skip_invalid:
                raise exceptions.ImportRefused(tuple(failures))
        return response(
            created=done[ImportOutcome.CREATED],
            updated=done[ImportOutcome.UPDATED],
            unchanged=done[ImportOutcome.UNCHANGED],
            skipped=[
                FieldError(
                    pointer=pointer((one.field, *one.path)), detail=str(one), rule=one.rule
                )
                for one in failures
            ],
            ignored=sorted(ignored),
        )

    def preview(self, dto: Any) -> Any:
        """A dry run of an `Import`: the whole file read, resolved and judged, nothing written —
        refused as the import would refuse it, or what it would do. Any other DTO is the
        `PreviewEntity` `EntityReads` answers."""
        if not isinstance(dto, ImportOptions):
            return super().preview(dto)
        answer = self.import_records(dto)
        skipped = f", skip {len(answer.skipped)}" if answer.skipped else ""
        ignored = f"; columns left out: {', '.join(answer.ignored)}" if answer.ignored else ""
        return Preview(
            text=(
                f"Would create {answer.created}, update {answer.updated} and leave "
                f"{answer.unchanged} unchanged{skipped}{ignored}"
            ),
            data=answer.model_dump(mode="json"),
        )

    def execute(self, dto: Any) -> Any:
        """An `Import` is imported; every other DTO is a read `EntityReads` answers."""
        if isinstance(dto, ImportOptions):
            return self.import_records(dto)
        return super().execute(dto)
