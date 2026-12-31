"""What each bounded context of a composition is made of, and how the contexts meet — the facts of
the architecture map (`architecture.py`).

Read off the registries the runtime keeps — the bus's handlers and dependencies, the models bound
to a repository, a repository's hooks and publication, the `AccessControl` and the `Tenancy`
guarding a bus — and, for what only the code says, off each handler's and each aggregate's own
source, parsed and never run: the dependencies it names (`self.payments`), the models it reads
(`Invoice.get`), `as_system`, and the events it records (`record(InvoiceIssued(…))`).
"""

import ast
import inspect
import json
import typing
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass
from enum import StrEnum
from typing import Any

from sincpro_framework import exceptions
from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.common.naming import qualified_name, registered_name, type_name
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.ddd.events.mixins.deliverable import DeliverableEventMixin
from sincpro_framework.ddd.importing.imports import EntityImports
from sincpro_framework.ddd.reads.reads import EntityReads, named_in_type
from sincpro_framework.ddd.repositories.active_record import ActiveRecordMixin
from sincpro_framework.ddd.repositories.capabilities import (
    Analyzes,
    Extends,
    Transacts,
    WritesInBulk,
)
from sincpro_framework.ddd.repositories.repository import IRepository
from sincpro_framework.entrypoints.domain.surface import PublishesBoundedContexts
from sincpro_framework.interactions import Interaction
from sincpro_framework.introspection.class_source import (
    Method,
    class_tree,
    declared_at,
    dispatched,
    first_sentence,
    held_by_self,
    location_of,
    methods_of,
    module_names,
    reached_from,
)
from sincpro_framework.introspection.entity_tags import Role, entities_of, role_of
from sincpro_framework.introspection.inspector import response_of
from sincpro_framework.introspection.source_facts import (
    REPOSITORY_READS,
    WRITES,
    ScopeReader,
    SourceFacts,
    class_facts,
    declared_events,
    element_of,
    hints_of,
    method_facts,
    return_class,
)
from sincpro_framework.plugins.auth.access_control.entrypoint.access_control import (
    AccessControl,
)
from sincpro_framework.plugins.conversations.entrypoint.entity_conversation import (
    ChangeMessage,
    EditMessage,
    PostMessage,
    ReactToMessage,
    ReceiveMessage,
)
from sincpro_framework.plugins.tenancy.entrypoint.tenancy import Tenancy


class UseCaseKind(StrEnum):
    """What a handler is, as a design reads it — one word per class, most specific first."""

    INTERACTION = "interaction"
    """An `Interaction`: state driven by a client over several calls."""
    RECORD_OPERATIONS = "record_operations"
    """`EntityReads` and what extends it — reads, edits, imports, a conversation."""
    EVENT_HANDLER = "event_handler"
    """A Feature or ApplicationService registered for a domain event."""
    FEATURE = "feature"
    APP_SERVICE = "app_service"


class DependencyKind(StrEnum):
    """What a bus's dependency is to the design."""

    BOUNDED_CONTEXT = "bounded_context"
    """Another context's bus, called as `self.<name>(Command, Response)`."""
    REPOSITORY = "repository"
    COMPONENT = "component"
    """An adapter, a setting, a client — anything else."""


class IntegrationKind(StrEnum):
    """How one context reaches another."""

    BUS = "bus"
    """A use case calls the other context's bus."""
    ACTIVE_RECORD = "active_record"
    """A use case reads a model bound to the other context's repository."""
    EVENT = "event"
    """A use case of the other context handles an event this one records."""


def _shape(model: Any) -> dict[str, Any] | None:
    """A DTO's class name and its fields with their types — `None` for no class; a class with
    no fields is `{"class": "None"}` when it is `NoneType`."""
    if model is None:
        return None
    if model is type(None):
        return {"class": "None", "fields": {}}
    fields = getattr(model, "model_fields", None)
    return {
        "class": getattr(model, "__name__", str(model)),
        "fields": (
            {name: type_name(one.annotation) for name, one in fields.items()}
            if isinstance(fields, Mapping)
            else {}
        ),
    }


def _every_subclass(base: type) -> list[type]:
    """Every subclass of `base`, at any depth, each once, ordered by its dotted name."""
    found: dict[type, None] = {}
    waiting = list(base.__subclasses__())
    while waiting:
        one = waiting.pop()
        if one not in found:
            found[one] = None
            waiting += one.__subclasses__()
    return sorted(found, key=qualified_name)


def _kind(handler: type, dto: type, app_service: bool) -> UseCaseKind:
    """What `handler` is for the design, the most specific word first."""
    if issubclass(handler, Interaction):
        return UseCaseKind.INTERACTION
    if issubclass(handler, EntityReads):
        return UseCaseKind.RECORD_OPERATIONS
    if issubclass(dto, DomainEvent):
        return UseCaseKind.EVENT_HANDLER
    return UseCaseKind.APP_SERVICE if app_service else UseCaseKind.FEATURE


def _repository(repository: IRepository) -> dict[str, Any]:
    """What a repository dependency offers: its capabilities by type and by engine, whether it
    publishes on commit, and the hooks it runs."""
    hooks = repository.hooks
    return {
        "kind": DependencyKind.REPOSITORY,
        "type": qualified_name(type(repository)),
        "transacts": isinstance(repository, Transacts),
        "analyzes": isinstance(repository, Analyzes),
        "writes_in_bulk": isinstance(repository, WritesInBulk),
        "extends": isinstance(repository, Extends),
        "engine": repository.capabilities.model_dump(),
        "publishes_on_commit": repository.publishes_on_commit is not None,
        "hooks": (
            sorted(one.__name__ for one in hooks.in_force()) if hooks is not None else []
        ),
    }


def _dependencies(bounded_context: BoundedContext) -> dict[str, dict[str, Any]]:
    """Each dependency of `bounded_context` by name, said as what it is to the design."""
    described: dict[str, dict[str, Any]] = {}
    for name, dependency in sorted(bounded_context.dynamic_dep_registry.items()):
        if isinstance(dependency, BoundedContext):
            described[name] = {
                "kind": DependencyKind.BOUNDED_CONTEXT,
                "context": dependency.name,
            }
        elif isinstance(dependency, IRepository):
            described[name] = _repository(dependency)
        else:
            described[name] = {
                "kind": DependencyKind.COMPONENT,
                "type": qualified_name(type(dependency)),
            }
    return described


def _models_by_context(bounded_contexts: Iterable[BoundedContext]) -> dict[type, str]:
    """Every Active Record model, with the context whose repository it is bound to — a model
    bound to a repository no bus holds is left out."""
    bounded_contexts = list(bounded_contexts)
    configured: dict[type, str] = {
        mixin: bounded_context.name
        for bounded_context in bounded_contexts
        for mixin in bounded_context.active_record_mixins
    }
    owners: dict[int, str] = {}
    for bounded_context in bounded_contexts:
        for dependency in bounded_context.dynamic_dep_registry.values():
            if isinstance(dependency, IRepository):
                owners.setdefault(id(dependency), bounded_context.name)
    models: dict[type, str] = {}
    for model in _every_subclass(ActiveRecordMixin):
        bound = getattr(model, "_bound_repository", None)
        if not issubclass(model, Entity) or bound is None:
            continue
        by = next((configured[one] for one in model.__mro__ if one in configured), None)
        if by is not None:
            models[model] = by
        elif id(bound) in owners:
            models[model] = owners[id(bound)]
    return models


def _routed_classes(node: ast.AST, module: Mapping[str, Any]) -> list[type]:
    """The classes a branch of an `execute` routes: a `case Get():` of a `match dto:`, or an
    `if isinstance(dto, ImportOptions):` — one class or a tuple of them."""
    named: list[ast.expr] = []
    if isinstance(node, ast.match_case) and isinstance(node.pattern, ast.MatchClass):
        named = [node.pattern.cls]
    elif (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Call)
        and isinstance(node.test.func, ast.Name)
        and node.test.func.id == "isinstance"
        and len(node.test.args) == 2
    ):
        second = node.test.args[1]
        named = list(second.elts) if isinstance(second, ast.Tuple) else [second]
    found = [module.get(one.id) for one in named if isinstance(one, ast.Name)]
    return [one for one in found if isinstance(one, type)]


def _operation_members(handler: type, dto: type) -> list[str] | None:
    """The member `dto` is routed to by the first `execute` of `handler`'s classes whose
    `match dto:` has a case for it, and every member that member calls on `self`, at any
    depth, through the framework's methods too; `None` when the handler routes by its own
    `execute`, or no `execute` routes `dto`.

        _operation_members(PaymentConversation, CommandWriteOnPayment)
            ->  ["post_message", …, "actor_display", …]
    """
    if "execute" in vars(handler):
        return None
    entry: str | None = None
    for base in handler.__mro__:
        tree = class_tree(base) if "execute" in vars(base) else None
        method = methods_of(tree).get("execute") if tree is not None else None
        if method is None:
            continue
        module = module_names([base])
        for node in ast.walk(method):
            routed = _routed_classes(node, module)
            if any(issubclass(dto, pattern) for pattern in routed):
                entry = next(
                    (
                        one.func.attr
                        for statement in getattr(node, "body", ())
                        for one in ast.walk(statement)
                        if isinstance(one, ast.Call)
                        and isinstance(one.func, ast.Attribute)
                        and held_by_self(one.func) is not None
                    ),
                    None,
                )
                break
        if entry is not None:
            break
    if entry is None:
        return None
    members = [entry]
    for name in members:
        definer = next((base for base in handler.__mro__ if name in vars(base)), None)
        tree = class_tree(definer) if definer is not None else None
        method = methods_of(tree).get(name) if tree is not None else None
        for node in ast.walk(method) if method is not None else ():
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and held_by_self(node.func) is not None
                and node.func.attr not in members
            ):
                members.append(node.func.attr)
    return members


@dataclass
class _Composition:
    """What the whole composition knows before one context is written: every model bound,
    every event handled, and the source facts of every class read once."""

    bounded_contexts: tuple[BoundedContext, ...]
    models: dict[type, str]
    handled: dict[str, list[dict[str, str]]]
    """By wire name — what dispatch selects a receiving bus by, whatever class each side
    declares —, the use cases that handle each event: their context and handler."""
    identities: dict[type, list[str]]
    """Each Command, and each handler, with the identities of the use cases it is — what a
    rule's `within` names either way: one for a Command, every Command a handler answers."""
    tagged: dict[type, set[str]] = field(default_factory=dict)
    """Each entity a use case is tagged with, and the contexts whose use cases tag it."""
    facts: dict[tuple[type, str | None], SourceFacts] = field(default_factory=dict)
    """The facts already read, by class and — for one operation's — member."""
    of_use_case: dict[str, SourceFacts] = field(default_factory=dict)
    """Each use case's facts by its identity — one operation's, not its whole class's."""
    emitted: dict[str, list[type[DomainEvent]]] = field(default_factory=dict)
    """Each use case's events by its identity: what it records, what the entity methods it
    calls record, and what its writes record."""

    def facts_of(self, owner: type, member: str | None = None) -> SourceFacts:
        """The facts of a class — of one of its methods alone, with `member` —, read once."""
        if (owner, member) not in self.facts:
            self.facts[(owner, member)] = (
                class_facts(owner) if member is None else method_facts(owner, member)
            )
        return self.facts[(owner, member)]

    def operation_facts(self, handler: type, dto: type) -> SourceFacts:
        """The facts of the one operation a framework handler of an entity runs for `dto` —
        what its `execute` routes it to (`case PostMessage(): self.post_message(dto)`) and
        every method of the project's that path reaches (`actor_display`) —; the whole
        class's when the route cannot be read.

        1. The member `dto` is routed to, through every `execute` of the handler's classes.
        2. Each method of the project's reached from it, at any depth — the framework's in
           between read only to follow the path.
        Final: their facts, with the class's location and purpose.
        """
        whole = self.facts_of(handler)
        members = _operation_members(handler, dto)
        if members is None:
            return whole
        reached: list[Method] = []
        for name in members:
            start = dispatched(handler, name)
            if start is None:
                continue
            for one in reached_from(handler, start):
                if all((one[0], one[1]) != (other[0], other[1]) for other in reached):
                    reached.append(one)
        facts = SourceFacts(
            location=whole.location,
            purpose=whole.purpose,
            readable=whole.readable,
            read_from=tuple(dict.fromkeys([handler, *(one[0] for one in reached)])),
        )
        returns = {one[1]: return_class(one[0], one[2]) for one in reached}
        for definer, name, method in reached:
            function = inspect.getattr_static(definer, name)
            ScopeReader(facts, method, returns, module_names([definer]), function).read()
        return facts

    def emits_of(self, entity: type, identities: Iterable[str]) -> list[type[DomainEvent]]:
        """The events an entity records: in its own methods, by a class attribute the
        framework records (`change_event`), and on it by the use cases `identities` name."""
        return list(
            dict.fromkeys(
                [
                    *self.facts_of(entity).records,
                    *declared_events(entity),
                    *(
                        event
                        for identity in identities
                        if identity in self.of_use_case
                        for event in self.of_use_case[identity].recorded_on.get(entity, ())
                    ),
                ]
            )
        )

    def classmethod_reads(
        self, model: type, method: str, seen: frozenset[str] = frozenset()
    ) -> bool:
        """Whether a classmethod of a model reads: it calls one of Active Record's reads, or
        another classmethod of the model that does, on `cls`; one that only builds a record
        (`Payment.for_installments(…)`) reads nothing. One without source reads."""
        facts = self.facts_of(model, method)
        if not facts.readable:
            return True
        for holder, called in facts.model_calls:
            if holder not in ("cls", model.__name__) or called in seen | {method}:
                continue
            defined = next(
                (vars(one)[called] for one in model.__mro__ if called in vars(one)), None
            )
            if called in REPOSITORY_READS or (
                hasattr(ActiveRecordMixin, called)
                and called not in WRITES
                and not called.startswith("_")
            ):
                return True
            if isinstance(defined, classmethod) and self.classmethod_reads(
                model, called, seen | {method}
            ):
                return True
        return False

    def models_read(
        self, module: Mapping[str, Any], calls: Iterable[tuple[str, str]]
    ) -> list[type]:
        """The Active Record models a use case reads: each `(name, method)` whose name
        resolves to a model in `module` — the names its source sees — and whose method reads:
        Active Record's own, or a classmethod of the model; a staticmethod builds, it does not
        read."""
        found: set[type] = set()
        for name, method in calls:
            model = module.get(name)
            if not isinstance(model, type) or model not in self.models:
                continue
            defined = next(
                (vars(one)[method] for one in model.__mro__ if method in vars(one)), None
            )
            if hasattr(ActiveRecordMixin, method) or (
                isinstance(defined, classmethod) and self.classmethod_reads(model, method)
            ):
                found.add(model)
        return sorted(found, key=qualified_name)

    def entities_named(
        self, module: Mapping[str, Any], names: Iterable[str | type]
    ) -> list[type]:
        """The entities `names` resolve to in `module`, bound to Active Record or not — what a
        repository a use case holds saves."""
        found = [name if isinstance(name, type) else module.get(name) for name in names]
        return sorted(
            {one for one in found if isinstance(one, type) and issubclass(one, Entity)},
            key=qualified_name,
        )

    def models_named(
        self, module: Mapping[str, Any], names: Iterable[str | type]
    ) -> list[type]:
        """The Active Record models `names` resolve to in `module`."""
        found = [name if isinstance(name, type) else module.get(name) for name in names]
        return sorted(
            {one for one in found if isinstance(one, type) and one in self.models},
            key=qualified_name,
        )


def _declared_access(
    access: AccessControl[Any] | None, dto: type, bounded_context: BoundedContext
) -> dict[str, str]:
    """What a use case declared to the guard of its bus — `open` for nothing —, and nothing at
    all of a bus no guard holds."""
    if access is None:
        return {}
    declared = access.requirements_of(dto, bounded_context)
    if declared is None:
        return {"access": "open", "access_kind": "open"}
    return {"access": str(declared), "access_kind": str(declared.kind)}


def _generated_entry(
    bounded_context: BoundedContext,
    dto: type,
    handler: type,
    step: Any,
    access: AccessControl[Any] | None,
) -> dict[str, Any]:
    """An operation the framework wrote for an interaction (start, read, list, presence,
    heartbeat, history): what it is, the shapes it trades, where its interaction is and who may
    call it — the interaction's own facts are told on the operations its class wrote."""
    return {
        "kind": UseCaseKind.INTERACTION,
        "handler": qualified_name(handler),
        "interaction": handler.__name__,
        "operation": {"member": step.member, "kind": str(step.kind), "generated": True},
        "command": _shape(dto),
        "response": _shape(step.answer),
        "location": location_of(handler),
        **_declared_access(access, dto, bounded_context),
    }


def _calls(
    bounded_context: BoundedContext, module: Mapping[str, Any], facts: SourceFacts
) -> list[dict[str, str]]:
    """The messages a use case sends: to another context's bus or through `self.feature_bus` —
    each with the context it reaches and the Command's identity there, when the name resolves
    to a class in `module`, the names its source sees."""
    found: list[dict[str, str]] = []
    for through, names in facts.calls.items():
        reached = (
            bounded_context
            if through == "feature_bus"
            else bounded_context.dynamic_dep_registry.get(through)
        )
        if not isinstance(reached, BoundedContext):
            continue
        for name in names:
            message = name if isinstance(name, type) else module.get(name)
            found.append(
                {
                    "through": through,
                    "context": reached.name,
                    "command": (
                        registered_name(message, reached.name)
                        if isinstance(message, type)
                        else str(name)
                    ),
                }
            )
    return sorted(found, key=lambda one: (one["through"], one["command"]))


WRITING_ROLES = {Role.EDIT, Role.DELETE, Role.ARCHIVE, Role.RESTORE, Role.PURGE}
"""The framework operations on one entity that write it."""


MESSAGE_WRITES = (PostMessage, EditMessage, ChangeMessage, ReactToMessage, ReceiveMessage)
"""The conversation operations that write a message."""


ON_WRITE: Mapping[str, tuple[str, ...]] = {
    "save": ("change_event", "event_class"),
    "remove": ("delete_event", "event_class"),
    "archive": ("archive_event",),
    "restore": ("restore_event",),
}
"""The class attribute naming the event an entity records for each way it is written: a save
that changes it, a removal, an archive, a restore; a message's `event_class` on any change."""


def _events_on_write(entity: type, verbs: Iterable[str]) -> list[type[DomainEvent]]:
    """The events `entity` names for the framework to record (`declared_events`) that the
    ways it is written (`verbs`) record."""
    declared = declared_events(entity)
    return list(
        dict.fromkeys(
            event
            for verb in verbs
            for attribute in ON_WRITE.get(verb, ())
            if (event := getattr(entity, attribute, None)) in declared
        )
    )


def _operated(handler: type, dto: type) -> type | None:
    """The entity a framework operation loads and saves — the one its DTO's type names
    (`Edit[Invoice, …]`), else the one its handler is written for (`EntityImports[Invoice]`) —,
    never the tags that only say what the use case concerns."""
    named = named_in_type(dto)
    if named is not None and isinstance(named[0], type) and issubclass(named[0], Entity):
        return named[0]
    for cls in handler.__mro__:
        for base in getattr(cls, "__orig_bases__", ()):
            origin, arguments = typing.get_origin(base), typing.get_args(base)
            if (
                isinstance(origin, type)
                and issubclass(origin, EntityReads)
                and arguments
                and isinstance(arguments[0], type)
                and issubclass(arguments[0], Entity)
            ):
                return arguments[0]
    return None


def _framework_reads(handler: type, dto: type) -> list[type]:
    """What a framework operation on an entity reads with no line of the project saying so:
    the entity a get, a list, a search, its history, an export, a preview or an edit names;
    the record a conversation is about.

        _framework_reads(Installments, QueryGetInstallment)     ->  [Installment]
        _framework_reads(Conversation, CommandWriteOnPayment)   ->  [Payment]
    """
    if not issubclass(handler, EntityReads):
        return []
    conversation = any(
        base.__module__.startswith("sincpro_framework.plugins.conversations")
        for base in dto.__mro__
    )
    if role_of(dto) is Role.COMMAND and not conversation:
        return []
    operated = _operated(handler, dto)
    return [] if operated is None else [operated]


def _framework_writes(handler: type, dto: type) -> list[type]:
    """What a framework operation writes with no line of the project saying so: the entity an
    edit, a delete, an archive, a restore, a purge or an import names; the message a
    conversation's post, edit, change, reaction or receipt writes (the answer's `message`).

        _framework_writes(EditCharge, CommandEditCharge)        ->  [SectionCharge]
        _framework_writes(Conversation, CommandWriteOnPayment)  ->  [PaymentMessage]
    """
    if not issubclass(handler, EntityReads):
        return []
    if issubclass(dto, MESSAGE_WRITES):
        message = element_of(hints_of(response_of(handler, dto)).get("message"))
        return [message] if message is not None and issubclass(message, Entity) else []
    if role_of(dto) in WRITING_ROLES or (
        issubclass(handler, EntityImports) and role_of(dto) is Role.COMMAND
    ):
        operated = _operated(handler, dto)
        return [] if operated is None else [operated]
    return []


def _framework_verbs(handler: type, dto: type) -> set[str]:
    """How a framework operation writes its entity: an edit or a message saves it, a delete or
    a purge removes it, an archive archives it, a restore restores it."""
    if not _framework_writes(handler, dto):
        return set()
    verbs: dict[StrEnum, set[str]] = {
        Role.DELETE: {"remove"},
        Role.PURGE: {"remove"},
        Role.ARCHIVE: {"archive"},
        Role.RESTORE: {"restore"},
    }
    return verbs.get(role_of(dto), {"save"})


@dataclass(frozen=True)
class _Effects:
    """What one use case reads, writes and records, whoever does it: its own source, or the
    framework for it."""

    reads: list[str]
    """How it reads: through a repository it holds, through Active Record."""
    models: list[type]
    written: list[type]
    writes: int
    """In how many places it writes."""
    emitted: list[type[DomainEvent]]


def _effects(
    bounded_context: BoundedContext,
    dto: type,
    handler: type,
    facts: SourceFacts,
    source: Mapping[str, Any],
    composition: _Composition,
) -> _Effects:
    """What `handler` does for `dto`, by its `facts`; `source` is the names its source sees.

    1. Read: the models it names and those a relation or a helper answers, and what the
       framework reads for it (`_framework_reads`).
    2. Written: the records it saves itself, what a repository of the bus saves for it, and
       what the framework writes for it (`_framework_writes`).
    Final: the events it records, those of the entity methods it calls, and those each entity
    names for the way it is written (`_events_on_write`).
    """
    repositories = {
        name
        for name, dependency in bounded_context.dynamic_dep_registry.items()
        if isinstance(dependency, IRepository)
    }
    by_active_record = composition.models_read(source, facts.model_calls)
    models = {
        *by_active_record,
        *(one for one in facts.read_models if one in composition.models),
        *_framework_reads(handler, dto),
    }
    on_records = composition.models_named(source, facts.writes_on)
    by_framework = _framework_writes(handler, dto)
    written = sorted(
        {
            *on_records,
            *composition.entities_named(source, facts.saved_through),
            *by_framework,
        },
        key=qualified_name,
    )
    emitted = [*facts.records, *facts.emits_through]
    for model in written:
        verbs = {
            verb
            for target, verb in facts.written_with
            if (target if isinstance(target, type) else source.get(target)) is model
        }
        if model in by_framework:
            verbs |= _framework_verbs(handler, dto)
        emitted += _events_on_write(model, verbs)
    reads = {"repository"} if facts.read_through & repositories else set()
    if by_active_record:
        reads.add("active_record")
    return _Effects(
        reads=sorted(reads),
        models=sorted(models, key=qualified_name),
        written=written,
        writes=sum(facts.writes_through[one] for one in repositories)
        + sum(facts.writes_on[one] + facts.writes_on[one.__name__] for one in on_records)
        + len(by_framework),
        emitted=list(dict.fromkeys(emitted)),
    )


def _use_cases(
    bounded_context: BoundedContext,
    composition: _Composition,
    access: AccessControl[Any] | None,
) -> dict[str, dict[str, Any]]:
    """Every use case `bounded_context` answers, by its Command's identity.

    1. Each DTO the bus answers, its handler and its kind; its role (`role_of`) and the
       entities it concerns (`entities_of`) — read off the registrations, never building the
       bus. An operation the framework wrote for an interaction is told apart
       (`_generated_entry`).
    2. Its facts, from its own source: for an interaction and for an operation on an entity, of
       the method and the helpers it calls, not of the whole class.
    3. What it does (`_effects`), and what it declared to `access` (`_declared_access`).
    Final: by identity.
    """

    def told(models: Iterable[type]) -> list[dict[str, str]]:
        """Each entity with the context it is bound to — this one when none holds it."""
        return [
            {
                "context": composition.models.get(model, bounded_context.name),
                "entity": model.__name__,
            }
            for model in models
        ]

    app_services = bounded_context.app_service_handlers()
    dependencies = {*bounded_context.dynamic_dep_registry, "feature_bus"}
    use_cases: dict[str, dict[str, Any]] = {}
    for dto, handler in bounded_context.handlers().items():
        identity = registered_name(dto, bounded_context.name)
        kind = _kind(handler, dto, dto in app_services)
        step = handler.declaration.steps.get(dto) if kind is UseCaseKind.INTERACTION else None
        if step is not None and step.method is None:
            use_cases[identity] = _generated_entry(
                bounded_context, dto, handler, step, access
            )
            continue
        if step is not None:
            facts = composition.facts_of(handler, step.member)
            purposes = (facts, composition.facts_of(dto), composition.facts_of(handler))
        else:
            facts = (
                composition.operation_facts(handler, dto)
                if issubclass(handler, EntityReads)
                else composition.facts_of(handler)
            )
            purposes = (composition.facts_of(dto), facts)
        source = module_names(facts.read_from or (handler,))
        effects = _effects(bounded_context, dto, handler, facts, source, composition)
        composition.of_use_case[identity] = facts
        composition.emitted[identity] = effects.emitted
        entry: dict[str, Any] = {
            "kind": kind,
            "handler": qualified_name(handler),
            "role": str(role_of(dto)),
            "entities": [one.__name__ for one in entities_of(handler, dto)],
            "uses": sorted(facts.attributes & dependencies),
            "reads": effects.reads,
            "models": told(effects.models),
            "writes": effects.writes,
            "writes_models": told(effects.written),
            "records": sorted({event.name for event in effects.emitted}),
            "calls": _calls(bounded_context, source, facts),
            "command": _shape(dto),
            "response": _shape(response_of(handler, dto)),
            "replaces": list(bounded_context.replaced_for(dto)),
            "as_system": facts.as_system,
            "purpose": next((one.purpose for one in purposes if one.purpose), None),
            "location": facts.location,
            "source_read": facts.readable,
            **_declared_access(access, dto, bounded_context),
        }
        if kind is UseCaseKind.EVENT_HANDLER:
            entry["reacts_to"] = dto.name
        if kind is UseCaseKind.INTERACTION:
            entry["interaction"] = handler.__name__
            entry["delegates_to_feature"] = "feature_bus" in facts.attributes
            entry["operation"] = {
                "member": step.member if step is not None else None,
                "kind": str(step.kind) if step is not None else None,
                "generated": False,
            }
        use_cases[identity] = entry
    return dict(sorted(use_cases.items()))


def _fields_of(entity: type) -> dict[str, dict[str, str | None]]:
    """The fields an aggregate declares — its own and those of the application's mixins it
    inherits, the framework's aside —, each with its type, the first sentence of the
    docstring written under it and, for a mixin's, the mixin that declares it.

        {"total": {"type": "Decimal", "purpose": "What the customer owes, taxes included."}}
    """
    if not is_dataclass(entity):
        return {}
    framework = {
        one.name
        for base in entity.__mro__
        if base.__module__.startswith("sincpro_framework") and is_dataclass(base)
        for one in fields(base)
    }
    documented: dict[str, str] = {}
    declared: dict[str, str] = {}
    for base in reversed(entity.__mro__):
        if base is object or base.__module__.startswith("sincpro_framework"):
            continue
        tree = class_tree(base)
        body = tree.body if isinstance(tree, ast.ClassDef) else []
        for at, statement in enumerate(body):
            if not (
                isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
            ):
                continue
            name = statement.target.id
            declared[name] = base.__name__  # a redeclaration takes the field over
            documented.pop(name, None)
            after = body[at + 1] if at + 1 < len(body) else None
            if (
                isinstance(after, ast.Expr)
                and isinstance(after.value, ast.Constant)
                and isinstance(after.value.value, str)
            ):
                documented[name] = first_sentence(inspect.cleandoc(after.value.value))
    told: dict[str, dict[str, str | None]] = {}
    for one in fields(entity):
        if one.name in framework or one.name.startswith("_"):
            continue
        told[one.name] = {"type": type_name(one.type), "purpose": documented.get(one.name)}
        if declared.get(one.name, entity.__name__) != entity.__name__:
            told[one.name]["declared_in"] = declared[one.name]
    return told


def _hooked(
    bounded_context: BoundedContext, found: dict[str, type], composition: "_Composition"
) -> dict[str, set[str]]:
    """Each aggregate's hooks in force, by aggregate name — a hook runs on every record that is
    an instance of what it is registered on (`HookChain.fire`), so one registered on a base
    class, or on `object`, is told on each known aggregate it covers. A model bound to a
    repository through Active Record writes through that repository's chain alone, so only its
    hooks are told on it. A class a hook names directly, that no other aggregate or hook target
    descends from, joins `found` as an aggregate — whatever the order hooks registered in; a
    hook on a mixin that is no entity (`Audited`) brings the entities that inherit it, those of
    another context aside.

        @hooks.on(Invoice)  ->  {"Invoice": {"StampsTotal"}}
        @hooks.on(object)   ->  {"Invoice": {"Audit"}, "Payment": {"Audit"}}
    """
    placed: list[tuple[str, type, IRepository]] = []
    for dependency in bounded_context.dynamic_dep_registry.values():
        hooks = dependency.hooks if isinstance(dependency, IRepository) else None
        if hooks is None:
            continue
        for hook in hooks.in_force():
            placed += [
                (hook.__name__, target, dependency) for target in hooks.entities_of(hook)
            ]
    targets = {target for _, target, _ in placed}
    known = list(found.values())
    for target in sorted(targets, key=qualified_name):
        if target is object:
            continue
        if not issubclass(target, Entity):
            inheriting = [one for one in _every_subclass(target) if issubclass(one, Entity)]
            for one in inheriting:
                leaf = not any(
                    other is not one and issubclass(other, one) for other in inheriting
                )
                if (
                    leaf
                    and composition.models.get(one, bounded_context.name)
                    == bounded_context.name
                ):
                    found.setdefault(one.__name__, one)
            continue
        covers_another = any(
            one is not target and issubclass(one, target) for one in (*known, *targets)
        )
        if not covers_another:
            found.setdefault(target.__name__, target)
    hooked: dict[str, set[str]] = {}
    for hook, target, repository in placed:
        for name, entity in found.items():
            bound = getattr(entity, "_bound_repository", None)
            if issubclass(entity, target) and (bound is None or bound is repository):
                hooked.setdefault(name, set()).add(hook)
    return hooked


def _rule_home(
    entity: type, access: AccessControl[Any] | None, composition: "_Composition"
) -> str | None:
    """The one context the rules a guard declares on `entity` are told in, however many buses
    share that guard: the context bound to the entity — else the first whose use cases tag it —
    when that context is guarded by it; else the first context it guards.

        rule on Payment, guard shared by billing and payments, Payment bound to payments
            ->  "payments"
    """
    guarded = [
        one.name for one in composition.bounded_contexts if AccessControl.of(one) is access
    ]
    owner = composition.models.get(entity)
    candidates = [owner] if owner is not None else sorted(composition.tagged.get(entity, ()))
    sharing = [name for name in candidates if name in guarded]
    return sharing[0] if sharing else (guarded[0] if guarded else None)


def _rules(
    entity: type,
    record_rules: Mapping[type, Any],
    field_rules: Mapping[type, Any],
    composition: "_Composition",
) -> dict[str, Any]:
    """The record rules (`name`, `granted_by`, the `within` Commands by identity) and the field
    rules (`read`, `change` per field) a guard declares on `entity`."""
    rules = field_rules.get(entity, ())
    return {
        "record_rules": [
            {
                "name": rule.name or None,
                "granted_by": None if rule.granted_by is None else str(rule.granted_by),
                "within": sorted(
                    {
                        identity
                        for one in rule.within
                        for identity in composition.identities.get(one, [qualified_name(one)])
                    }
                ),
                "declared_at": declared_at(rule.declared_at),
            }
            for rule in record_rules.get(entity, ())
        ],
        "field_rules": {
            one: {
                "read": [str(rule.read[one]) for rule in rules if one in rule.read],
                "change": [str(rule.write[one]) for rule in rules if one in rule.write],
                "declared_at": sorted(
                    {
                        at
                        for rule in rules
                        if one in rule.read or one in rule.write
                        for at in [declared_at(rule.declared_at)]
                        if at is not None
                    }
                ),
            }
            for one in sorted({name for rule in rules for name in (*rule.read, *rule.write)})
        },
    }


def _entities(
    bounded_context: BoundedContext,
    use_cases: Mapping[str, Mapping[str, Any]],
    composition: _Composition,
    access: AccessControl[Any] | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, type]]:
    """Every aggregate of `bounded_context`: the models bound to its repositories, the entities
    its use cases are tagged with, those its hooks run on and those its rules name — each with
    its fields, its Active Record binding, its hooks, its record and field rules and the events
    its source records —, and each class by name. A rule on another context's entity — one guard
    shared by every bus — is that context's, and is told there alone."""
    found: dict[str, type] = {
        model.__name__: model
        for model, owner in composition.models.items()
        if owner == bounded_context.name
    }
    tagged: dict[str, list[str]] = {}
    for identity, entry in use_cases.items():
        for name in entry.get("entities", ()):
            tagged.setdefault(name, []).append(identity)
    for dto, handler in bounded_context.handlers().items():
        for entity in [*entities_of(handler, dto), *_framework_writes(handler, dto)]:
            found.setdefault(entity.__name__, entity)
    record_rules = access.record_rules if access is not None else {}
    field_rules = access.field_rules if access is not None else {}
    ruled_here = {
        entity
        for entity in {*record_rules, *field_rules}
        if _rule_home(entity, access, composition) == bounded_context.name
    }
    for entity in sorted(ruled_here, key=qualified_name):
        found.setdefault(entity.__name__, entity)
    hooked = _hooked(bounded_context, found, composition)
    entities: dict[str, dict[str, Any]] = {}
    own: dict[str, type] = {}
    for name, entity in sorted(found.items()):
        owner = composition.models.get(entity, bounded_context.name)
        if owner != bounded_context.name:
            entities[name] = {
                "foreign": True,
                "context": owner,
                "use_cases": sorted(tagged.get(name, ())),
                **(
                    _rules(entity, record_rules, field_rules, composition)
                    if entity in ruled_here
                    else {}
                ),
            }
            continue
        own[name] = entity
        facts = composition.facts_of(entity)
        entities[name] = {
            "purpose": facts.purpose,
            "location": facts.location,
            "module": entity.__module__,
            "event_log": issubclass(entity, DomainEvent),
            "mixins": [
                base.__name__
                for base in entity.__mro__[1:]
                if base is not object
                and not base.__module__.startswith("sincpro_framework")
                and base not in composition.models
                and not issubclass(base, ActiveRecordMixin)  # the binding, not the domain
            ],
            "fields": _fields_of(entity),
            "active_record": entity in composition.models,
            "hooks": sorted(hooked.get(name, ())),
            "use_cases": sorted(tagged.get(name, ())),
            "records": [event.name for event in composition.emits_of(entity, use_cases)],
            **(
                _rules(entity, record_rules, field_rules, composition)
                if entity in ruled_here
                else {"record_rules": [], "field_rules": {}}
            ),
        }
    return entities, own


def _events(
    bounded_context: BoundedContext, classes: Mapping[str, type], composition: _Composition
) -> dict[str, dict[str, Any]]:
    """The events this context records, by wire name: deliverable or not, the aggregates whose
    own methods record it (`recorded_by`), the use cases that record it on a record they hold
    (`recorded_in`: `invoice.record(InvoiceSent(…))`), and the use cases of the composition
    that handle it."""
    events: dict[str, dict[str, Any]] = {}

    def held(event: type[DomainEvent]) -> dict[str, Any]:
        return events.setdefault(
            event.name,
            {
                "class": qualified_name(event),
                "purpose": composition.facts_of(event).purpose,
                "location": composition.facts_of(event).location,
                "deliverable": issubclass(event, DeliverableEventMixin),
                "recorded_by": [],
                "recorded_in": [],
                "handled_by": sorted(
                    composition.handled.get(event.name, ()),
                    key=lambda one: (one["context"], one["use_case"]),
                ),
            },
        )

    identities = [
        registered_name(dto, bounded_context.name) for dto in bounded_context.handlers()
    ]
    for name, entity in classes.items():
        for event in composition.emits_of(entity, identities):
            held(event)["recorded_by"].append(name)
    for dto, handler in bounded_context.handlers().items():
        identity = registered_name(dto, bounded_context.name)
        emitted = composition.emitted.get(identity)
        for event in (
            emitted if emitted is not None else composition.facts_of(handler).records
        ):
            if identity not in held(event)["recorded_in"]:
                held(event)["recorded_in"].append(identity)
    for one in events.values():
        one["recorded_in"].sort()
    return dict(sorted(events.items()))


def is_generated(use_case: Mapping[str, Any]) -> bool:
    """Whether the framework generated this operation of an interaction (start, read, list,
    presence, heartbeat, history) — nobody wrote it, so nobody tags or guards it by hand."""
    return bool(use_case.get("operation", {}).get("generated"))


def composition_of(
    targets: Any,
) -> tuple[list[BoundedContext], list[PublishesBoundedContexts]]:
    """The buses and gateways `targets` names — a bus, a gateway, a registry (`.all()`), or
    any collection mixing them —, every bus a gateway was given included, each once, in order.

        composition_of([api, billing])   ->  ([billing, payments], [api])
    """
    bounded_contexts: dict[int, BoundedContext] = {}
    gateways: dict[int, PublishesBoundedContexts] = {}
    waiting: list[Any] = [targets]
    while waiting:
        one = waiting.pop(0)
        if isinstance(one, BoundedContext):
            bounded_contexts.setdefault(id(one), one)
        elif isinstance(one, PublishesBoundedContexts):
            gateways.setdefault(id(one), one)
            waiting[:0] = list(one.bounded_contexts())
        elif callable(getattr(one, "all", None)):
            waiting[:0] = list(one.all())
        elif isinstance(one, Iterable) and not isinstance(one, (str, bytes, Mapping)):
            waiting[:0] = list(one)
        else:
            raise exceptions.ProgrammingError(
                f"{one!r} is no bus, gateway, registry or collection of them"
            )
    return list(bounded_contexts.values()), list(gateways.values())


def _exposure(
    gateways: Iterable[PublishesBoundedContexts],
) -> dict[str, list[dict[str, Any]]]:
    """By Command identity, how a client outside reaches each use case: the gateway, and what
    its wire says (`addresses`: REST's method and path, another wire's name). A gateway that
    names no wire publishes no declared surface, and says nothing here."""
    exposed: dict[str, list[dict[str, Any]]] = {}
    for gateway in gateways:
        try:
            addresses = gateway.addresses()
        except exceptions.ProgrammingError:
            continue
        for identity, reached in addresses.items():
            exposed.setdefault(identity, []).append(
                {
                    "gateway": type(gateway).__name__,
                    **{
                        key: reached[key]
                        for key in ("method", "path", "name")
                        if key in reached
                    },
                }
            )
    return {
        identity: sorted(found, key=lambda one: json.dumps(one, sort_keys=True))
        for identity, found in exposed.items()
    }


def integrations_of(facts: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """How the contexts meet, each edge once with the use cases that make it: a use case that
    calls another context's bus — with the messages it sends —, that reads a model bound to
    another context, or that handles an event another one records."""
    made_by: dict[tuple[str, str, str], set[str]] = {}
    received: dict[tuple[str, str, str], set[str]] = {}
    for name, described in facts.items():
        others = {
            dependency: one["context"]
            for dependency, one in described["dependencies"].items()
            if one["kind"] == DependencyKind.BOUNDED_CONTEXT
        }
        for identity, use_case in described["use_cases"].items():
            if is_generated(use_case):
                continue
            for dependency in use_case["uses"]:
                if dependency in others:
                    key = (name, others[dependency], IntegrationKind.BUS)
                    made_by.setdefault(key, set()).add(identity)
            for call in use_case["calls"]:
                if call["context"] != name:
                    key = (name, call["context"], IntegrationKind.BUS)
                    received.setdefault(key, set()).add(call["command"])
            for model in use_case["models"]:
                if model["context"] != name:
                    key = (name, model["context"], IntegrationKind.ACTIVE_RECORD)
                    made_by.setdefault(key, set()).add(identity)
        for event in described["events"].values():
            for handler in event["handled_by"]:
                if handler["context"] != name:
                    key = (name, handler["context"], IntegrationKind.EVENT)
                    made_by.setdefault(key, set()).add(handler["use_case"])
    edges: list[dict[str, Any]] = []
    for (source, target, kind), identities in sorted(made_by.items()):
        edge: dict[str, Any] = {
            "from": source,
            "to": target,
            "by": str(kind),
            "use_cases": sorted(identities),
        }
        if kind == IntegrationKind.BUS:
            edge["receives"] = sorted(received.get((source, target, kind), ()))
        edges.append(edge)
    return edges


def _read_composition(bounded_contexts: tuple[BoundedContext, ...]) -> _Composition:
    """What every context is written from: the models bound, the events handled and by whom, the
    identities each class answers, and the contexts whose use cases concern each entity."""
    handled: dict[str, list[dict[str, str]]] = {}
    identities: dict[type, list[str]] = {}
    tagged: dict[type, set[str]] = {}
    for bounded_context in bounded_contexts:
        for dto, handler in bounded_context.handlers().items():
            for entity in entities_of(handler, dto):
                tagged.setdefault(entity, set()).add(bounded_context.name)
            identity = registered_name(dto, bounded_context.name)
            identities.setdefault(dto, []).append(identity)
            identities.setdefault(handler, []).append(identity)
            if isinstance(dto, type) and issubclass(dto, DomainEvent):
                handled.setdefault(dto.name, []).append(
                    {
                        "context": bounded_context.name,
                        "use_case": identity,
                        "handler": qualified_name(handler),
                    }
                )
    return _Composition(
        bounded_contexts, _models_by_context(bounded_contexts), handled, identities, tagged
    )


def facts_of(
    bounded_contexts: tuple[BoundedContext, ...], gateways: Sequence[PublishesBoundedContexts]
) -> dict[str, dict[str, Any]]:
    """What each bounded context of `bounded_contexts` is made of, by its name, in the order
    given.

        contexts_of((billing, payments), [])
            ->  {"billing": {"use_cases": {…}, "entities": {…}, "events": {…},
                             "dependencies": {…}, "guarded": True, "tenancy": None},
                 "payments": {…}}

    1. Two buses with one name are refused: a map names each context once.
    2. The composition: every Active Record model and the context it is bound to, every event
       a use case handles and by whom, read once for every context.
    Final: each context, with its use cases — and how `gateways`, when there are any, serve
    each —, its aggregates, the events they record, its dependencies, and the `AccessControl`
    and the `Tenancy` that guard it, when any does.
    """
    named = Counter(bounded_context.name for bounded_context in bounded_contexts)
    repeated = sorted(name for name, count in named.items() if count > 1)
    if repeated:
        raise exceptions.ProgrammingError(
            f"two buses are named {', '.join(repeated)}: a map names each bounded context "
            "once — pass one of them"
        )
    for bounded_context in bounded_contexts:
        for dependency in bounded_context.dynamic_dep_registry.values():
            if isinstance(dependency, IRepository) and dependency.hooks is not None:
                dependency.hooks.in_force()  # walks the hook package: what it imports counts
    exposed = _exposure(gateways)
    composition = _read_composition(bounded_contexts)
    facts: dict[str, dict[str, Any]] = {}
    for bounded_context in bounded_contexts:
        access = AccessControl.of(bounded_context)
        use_cases = _use_cases(bounded_context, composition, access)
        if gateways:
            for identity, entry in use_cases.items():
                entry["exposed"] = exposed.get(identity, [])
        entities, classes = _entities(bounded_context, use_cases, composition, access)
        tenancy = Tenancy.of(bounded_context)
        facts[bounded_context.name] = {
            "use_cases": use_cases,
            "entities": entities,
            "events": _events(bounded_context, classes, composition),
            "dependencies": _dependencies(bounded_context),
            "guarded": access is not None,
            "tenancy": tenancy.describe().model_dump(mode="json") if tenancy else None,
        }
    return facts
