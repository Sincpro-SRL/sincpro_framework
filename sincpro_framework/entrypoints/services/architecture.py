"""The architecture map of a composition: what each bounded context is made of and how the
contexts meet — one document, for a review, a CI artifact or an agent that has to judge a design.

    architecture_of([billing, payments])
        ->  {"version": "4f0a…",
             "contexts": {
                 "billing": {
                     "use_cases": {"billing.CommandIssueInvoice": {
                         "kind": "feature", "role": "command", "entities": ["Invoice"],
                         "access": "billing.invoice.issue", "uses": ["payments", "repository"],
                         "reads": ["active_record"], "as_system": 0, …}},
                     "entities": {"Invoice": {"active_record": True, "hooks": ["StampTotals"],
                                              "record_rules": […], "field_rules": {…},
                                              "records": ["billing.invoice.v1.issued"], …}},
                     "events": {"billing.invoice.v1.issued": {"deliverable": True,
                                                               "recorded_by": ["Invoice"],
                                                               "handled_by": ["payments.…"]}},
                     "dependencies": {"repository": {"kind": "repository", "transacts": True,
                                                     "publishes_on_commit": True, …},
                                      "payments": {"kind": "bounded_context",
                                                   "context": "payments"}}}},
             "integrations": [{"from": "billing", "to": "payments", "by": "bus", …}],
             "patterns": {"reads": {"mechanisms": {"active_record": 3, "repository": 1},
                                    "effective": 1.75}, …},
             "problems": ["billing.CommandIssueInvoice reads payments's Payment through …"]}
    export_architecture([billing, payments], "architecture.json")    the same, written

Context: `metamodel_of` is a context's contract — what a client calls and the shapes it trades;
the service map (`entrypoints map`) is the deployment — where each operation runs. Neither says
how a context is built: which use cases it has and of which kind, which aggregates read
themselves (Active Record), which hooks and rules sit on each, which facts it records and who
hears them, which other contexts it calls. That is what a design review reads, and what two
people reading the source by hand count differently.

Read off the registries the runtime keeps — the bus's handlers and dependencies, the models bound
to a repository, a repository's hooks and publication, the `AccessControl` and the `Tenancy`
guarding a bus — and, for what only the code says, off each handler's and each aggregate's own
source, parsed and never run: the dependencies it names (`self.payments`), the models it reads
(`Invoice.get`), `as_system`, and the events it records (`record(InvoiceIssued(…))`).

Deterministic: everything is ordered by name and nothing depends on memory addresses, so the same
code writes the same bytes; the version is the fingerprint of the content, and two maps diff line
by line between releases.
"""

import ast
import hashlib
import inspect
import json
import math
import re
import sys
import textwrap
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from sincpro_framework import exceptions
from sincpro_framework.auth.access_control.entrypoint.access_control import AccessControl
from sincpro_framework.common.naming import registered_name
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.ddd.events.mixins.deliverable import DeliverableEventMixin
from sincpro_framework.ddd.reads.reads import EntityReads
from sincpro_framework.ddd.repositories.active_record import ActiveRecordMixin
from sincpro_framework.ddd.repositories.capabilities import (
    Analyzes,
    Extends,
    Transacts,
    WritesInBulk,
)
from sincpro_framework.ddd.repositories.repository import IRepository
from sincpro_framework.entrypoints.services.gateway import Gateway
from sincpro_framework.interactions import Interaction
from sincpro_framework.interactions.entrypoint.problems import (
    find_problems as interaction_problems,
)
from sincpro_framework.introspection.entity_tags import entities_of, role_of
from sincpro_framework.introspection.inspector import response_of
from sincpro_framework.tenancy.entrypoint.tenancy import Tenancy
from sincpro_framework.use_bus import UseFramework

"""The class-level calls of `ActiveRecordMixin`: `Invoice.get(…)` is a read through the model."""
REPOSITORY_READS = frozenset(
    {
        "get",
        "get_by",
        "one",
        "first",
        "search",
        "browse",
        "fetch_all",
        "stream",
        "count",
        "exists",
        "pluck",
        "fingerprint",
        "measures",
        "group_by",
        "group_by_levels",
        "count_groups",
        "distinct",
    }
)
"""What `ReadsAggregates` and `Analyzes` answer: `self.repository.exists(…)` reads through the
repository."""
WRITES = frozenset({"save", "remove", "archive"})
"""The calls a use case writes with — on a repository or on a record."""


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


@dataclass
class SourceFacts:
    """What a class's own source says that no registry knows — parsed, never run; unknown
    (`readable=False`) when the source cannot be read (a class built at runtime, a module
    without a file).

        SourceFacts.of(IssueInvoice)
            ->  SourceFacts(attributes={"payments", "repository"},
                            model_calls={("Invoice", "fetch_all")},
                            writes_through={"repository": 1},
                            calls={"payments": {"QueryPaidAmount"}}, …)
    """

    attributes: set[str] = field(default_factory=set)
    """Every `self.<name>` it reads."""
    read_through: set[str] = field(default_factory=set)
    """Every `self.<name>` it reads records through — `self.repository.get(…)`, or the unit of
    work it opened (`with self.repository.context() as repository: repository.get(…)`)."""
    model_calls: set[tuple[str, str]] = field(default_factory=set)
    """Every `<Name>.<method>(…)` but a write, as `(name, method)` — resolved later against the
    models: a read when the method is Active Record's own or a classmethod of the model
    (`Invoice.overdue()` as much as `Invoice.fetch_all()`), never a staticmethod that only
    builds a criteria."""
    saved_through: set[str] = field(default_factory=set)
    """The class each record a repository writes was made from (`repository.save(invoice)`,
    `invoice = Invoice(…)`) — resolved later against the models."""
    calls: dict[str, set[str]] = field(default_factory=dict)
    """By `self.<name>`, the class of each message built in a call to it —
    `self.payments(QueryPaidAmount(…))` → `{"payments": {"QueryPaidAmount"}}`."""
    writes_through: Counter[str] = field(default_factory=Counter)
    """Calls to `save`, `remove` or `archive` on a `self.<name>` — or on the unit of work it
    opened —, by that name: a write when the name is a repository."""
    writes_on: Counter[str] = field(default_factory=Counter)
    """Calls to `save`, `remove` or `archive` on a class name, or on a local made from one
    (`record = Model.get(…)`, `record = Model(…)`, `for record in Model.fetch_all()`), by that
    class name: a write when the name is an Active Record model."""
    as_system: int = 0
    """Calls to `as_system(…)`."""
    records: list[type[DomainEvent]] = field(default_factory=list)
    """The domain events built inside a `record(…)` call, resolved in the class's module."""
    readable: bool = True
    """Whether the source could be read: `False` means the facts are unknown, not empty."""
    location: str | None = None
    """`path:line` of the class, relative to the working directory when under it."""
    purpose: str | None = None
    """The first line of its docstring."""

    @classmethod
    def of(cls, owner: type) -> "SourceFacts":
        """The facts of `owner`'s own body — never of the classes it inherits.

        1. Its source, dedented and parsed; an unreadable one answers no facts.
        2. The names a `with self.<name>.context() as <alias>` binds, so a read through the
           alias counts as a read through `self.<name>`.
        3. Each `self.<name>`, each read through one, each `<Name>.<active record call>(…)`,
           each write, each `as_system(…)`.
        4. Each `record(<Event>(…))`: `<Event>` looked up in the module's globals, kept when it
           is a DomainEvent.
        Final: the facts, events in the order they first appear.
        """
        doc = vars(owner).get("__doc__")
        inherited = any(doc == vars(base).get("__doc__") for base in owner.__mro__[1:])
        doc = inspect.cleandoc(doc) if isinstance(doc, str) and not inherited else None
        written = doc and doc.strip() and not doc.startswith(f"{owner.__name__}(")
        purpose = _first_sentence(doc) if written and doc else None
        tree = _class_tree(owner)
        if tree is None:
            return cls(readable=False, purpose=purpose)
        names = vars(sys.modules[owner.__module__]) if owner.__module__ in sys.modules else {}
        facts = cls(location=_location(owner), purpose=purpose)
        aliases: dict[str, str] = {}
        made_from: dict[str, str] = {}
        for node in ast.walk(tree):
            made = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
            made = node.iter if isinstance(node, ast.For) else made
            targets = (
                node.targets
                if isinstance(node, ast.Assign)
                else [node.target] if isinstance(node, (ast.AnnAssign, ast.For)) else []
            )
            origin = _class_called(made) if made is not None else None
            if origin is not None:
                for target in targets:
                    if isinstance(target, ast.Name):
                        made_from[target.id] = origin
            if isinstance(node, ast.With):
                for item in node.items:
                    opened = item.context_expr
                    if (
                        isinstance(opened, ast.Call)
                        and isinstance(opened.func, ast.Attribute)
                        and _held_by_self(opened.func.value) is not None
                        and isinstance(item.optional_vars, ast.Name)
                    ):
                        aliases[item.optional_vars.id] = (
                            _held_by_self(opened.func.value) or ""
                        )
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
            ):
                facts.attributes.add(node.attr)
            if not isinstance(node, ast.Call):
                continue
            called = node.func
            if isinstance(called, ast.Attribute):
                if called.attr in WRITES:
                    receiver = called.value
                    through = _held_by_self(receiver)
                    if through is None and isinstance(receiver, ast.Name):
                        through = aliases.get(receiver.id)
                    if through is not None:
                        facts.writes_through[through] += 1
                        for argument in node.args[:1]:
                            if isinstance(argument, ast.Name) and argument.id in made_from:
                                facts.saved_through.add(made_from[argument.id])
                    elif isinstance(receiver, ast.Name):
                        facts.writes_on[made_from.get(receiver.id, receiver.id)] += 1
                if called.attr not in WRITES and isinstance(called.value, ast.Name):
                    facts.model_calls.add((called.value.id, called.attr))
                if called.attr in REPOSITORY_READS:
                    held = _held_by_self(called.value)
                    if held is None and isinstance(called.value, ast.Name):
                        held = aliases.get(called.value.id)
                    if held is not None:
                        facts.read_through.add(held)
            target = _held_by_self(called) or (
                _held_by_self(called.value)
                if isinstance(called, ast.Attribute) and called.attr == "execute"
                else None
            )
            if target is not None:
                for argument in node.args[:1]:
                    built = _class_called(argument)
                    if built is not None and isinstance(argument, ast.Call):
                        if isinstance(argument.func, ast.Name):
                            facts.calls.setdefault(target, set()).add(built)
            if _called_name(called) == "as_system":
                facts.as_system += 1
            if _called_name(called) == "record":
                for argument in node.args:
                    if isinstance(argument, ast.Call) and isinstance(argument.func, ast.Name):
                        event = names.get(argument.func.id)
                        if (
                            isinstance(event, type)
                            and issubclass(event, DomainEvent)
                            and event not in facts.records
                        ):
                            facts.records.append(event)
        return facts


def _held_by_self(node: ast.expr) -> str | None:
    """`repository` of `self.repository` — `None` for anything else."""
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    ):
        return node.attr
    return None


def _first_sentence(doc: str) -> str:
    """The first sentence of a docstring's first paragraph, its lines joined — what a reader
    takes the class to be for."""
    paragraph = " ".join(doc.strip().split("\n\n")[0].split())
    found = re.search(r"^(.+?[.!?])(?:\s|$)", paragraph)
    return found.group(1) if found else paragraph


def _class_tree(owner: type) -> ast.AST | None:
    """The `ClassDef` of `owner`, parsed from its whole module so indentation never trips it —
    found by name and first line; `None` when there is no source to read."""
    try:
        lines, first = inspect.getsourcelines(owner)
        module = ast.parse(inspect.getsource(inspect.getmodule(owner)))  # type: ignore[arg-type]
    except (OSError, TypeError, SyntaxError):
        try:
            return ast.parse(textwrap.dedent(inspect.getsource(owner)))
        except (OSError, TypeError, SyntaxError):
            return None
    for node in ast.walk(module):
        if isinstance(node, ast.ClassDef) and node.name == owner.__name__:
            starts = min([node.lineno, *(one.lineno for one in node.decorator_list)])
            if starts == first or node.lineno == first:
                return node
    try:
        return ast.parse(textwrap.dedent("".join(lines)))
    except SyntaxError:
        return None


def _location(owner: type) -> str | None:
    """`path:line` of `owner`, relative to the working directory when under it."""
    try:
        path = Path(inspect.getsourcefile(owner) or "")
        line = inspect.getsourcelines(owner)[1]
    except (OSError, TypeError):
        return None
    try:
        path = path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        pass
    return f"{path.as_posix()}:{line}"


def _class_called(node: ast.expr) -> str | None:
    """`Model` of `Model(…)`, `Model.get(…)` or `Model.fetch_all()` — the class a value is made
    from; `None` for anything else."""
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            return node.func.id
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            return node.func.value.id
    return None


def _type_name(annotation: Any) -> str:
    """How a field's type reads without its modules: `str`, `int | None`, `list[Line]`,
    `EntityID[Project]`."""
    if isinstance(annotation, type) and not getattr(annotation, "__args__", None):
        return annotation.__name__
    written = str(annotation).replace("typing.", "").replace("NoneType", "None")
    return re.sub(r"\b(?:[A-Za-z_]\w*\.)+([A-Za-z_]\w*)", r"\1", written)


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
            {name: _type_name(one.annotation) for name, one in fields.items()}
            if isinstance(fields, Mapping)
            else {}
        ),
    }


def _called_name(called: ast.expr) -> str | None:
    """`as_system` of `as_system(…)`, `security.as_system(…)` or `self.x.as_system(…)`."""
    if isinstance(called, ast.Name):
        return called.id
    if isinstance(called, ast.Attribute):
        return called.attr
    return None


def _dotted(cls: type) -> str:
    """`module.Qualname` — what names a class in the map, stable between runs."""
    return f"{cls.__module__}.{cls.__qualname__}"


def _every_subclass(base: type) -> list[type]:
    """Every subclass of `base`, at any depth, each once, ordered by its dotted name."""
    found: dict[type, None] = {}
    waiting = list(base.__subclasses__())
    while waiting:
        one = waiting.pop()
        if one not in found:
            found[one] = None
            waiting += one.__subclasses__()
    return sorted(found, key=_dotted)


def effective_patterns(mechanisms: Mapping[str, int]) -> float:
    """How many mechanisms answer one question, weighed by use: `exp(H)`, the Shannon entropy
    `H = −Σ pᵢ·ln pᵢ` of their shares (Hill number of order 1), to two decimals.

        effective_patterns({"repository": 10})                      ->  1.0
        effective_patterns({"repository": 5, "active_record": 5})   ->  2.0
        effective_patterns({"repository": 9, "active_record": 1})   ->  1.38
        effective_patterns({})                                      ->  0.0

    Context: a plain count says two patterns whether one is used once or half the time; this
    says how many the code really leans on — 1 means one pattern answers the question.
    """
    total = sum(mechanisms.values())
    if total == 0:
        return 0.0
    entropy = -sum(
        (count / total) * math.log(count / total) for count in mechanisms.values() if count
    )
    return round(math.exp(entropy), 2)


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
        "type": _dotted(type(repository)),
        "transacts": isinstance(repository, Transacts),
        "analyzes": isinstance(repository, Analyzes),
        "writes_in_bulk": isinstance(repository, WritesInBulk),
        "extends": isinstance(repository, Extends),
        "engine": asdict(repository.capabilities),
        "publishes_on_commit": repository.publishes_on_commit is not None,
        "hooks": (
            sorted(one.__name__ for one in hooks.in_force()) if hooks is not None else []
        ),
    }


def _dependencies(bus: UseFramework) -> dict[str, dict[str, Any]]:
    """Each dependency of `bus` by name, said as what it is to the design."""
    described: dict[str, dict[str, Any]] = {}
    for name, dependency in sorted(bus.dynamic_dep_registry.items()):
        if isinstance(dependency, UseFramework):
            described[name] = {
                "kind": DependencyKind.BOUNDED_CONTEXT,
                "context": dependency.name,
            }
        elif isinstance(dependency, IRepository):
            described[name] = _repository(dependency)
        else:
            described[name] = {
                "kind": DependencyKind.COMPONENT,
                "type": _dotted(type(dependency)),
            }
    return described


def _models_by_context(buses: Iterable[UseFramework]) -> dict[type, str]:
    """Every Active Record model, with the context whose repository it is bound to — a model
    bound to a repository no bus holds is left out."""
    buses = list(buses)
    configured: dict[type, str] = {
        mixin: bus.name for bus in buses for mixin in bus.active_record_mixins
    }
    owners: dict[int, str] = {}
    for bus in buses:
        for dependency in bus.dynamic_dep_registry.values():
            if isinstance(dependency, IRepository):
                owners.setdefault(id(dependency), bus.name)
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


@dataclass
class _Composition:
    """What the whole composition knows before one context is written: every model bound,
    every event handled, and the source facts of every class read once."""

    buses: tuple[UseFramework, ...]
    models: dict[type, str]
    handled: dict[str, list[dict[str, str]]]
    """By wire name — what dispatch selects a receiving bus by, whatever class each side
    declares —, the use cases that handle each event: their context and handler."""
    identities: dict[type, list[str]]
    """Each Command, and each handler, with the identities of the use cases it is — what a
    rule's `within` names either way: one for a Command, every Command a handler answers."""
    facts: dict[type, SourceFacts] = field(default_factory=dict)

    def facts_of(self, owner: type) -> SourceFacts:
        if owner not in self.facts:
            self.facts[owner] = SourceFacts.of(owner)
        return self.facts[owner]

    def models_read(self, owner: type, calls: Iterable[tuple[str, str]]) -> list[type]:
        """The Active Record models `owner` reads: each `(name, method)` whose name resolves
        to a model in its module and whose method reads — Active Record's own, or a
        classmethod of the model; a staticmethod builds, it does not read."""
        module = (
            vars(sys.modules[owner.__module__]) if owner.__module__ in sys.modules else {}
        )
        found: set[type] = set()
        for name, method in calls:
            model = module.get(name)
            if not isinstance(model, type) or model not in self.models:
                continue
            defined = next(
                (vars(one)[method] for one in model.__mro__ if method in vars(one)), None
            )
            if hasattr(ActiveRecordMixin, method) or isinstance(defined, classmethod):
                found.add(model)
        return sorted(found, key=_dotted)

    def models_named(self, owner: type, names: Iterable[str]) -> list[type]:
        """The Active Record models `names` resolve to in `owner`'s module."""
        module = (
            vars(sys.modules[owner.__module__]) if owner.__module__ in sys.modules else {}
        )
        found = [module.get(name) for name in names]
        return sorted(
            (one for one in found if isinstance(one, type) and one in self.models),
            key=_dotted,
        )


def _generated_entry(
    bus: UseFramework,
    dto: type,
    handler: type,
    step: Any,
    access: AccessControl[Any] | None,
) -> dict[str, Any]:
    """An operation the framework wrote for an interaction (start, read, list, presence,
    heartbeat, history): what it is and who may call it — the interaction's own facts are told
    once, on the operations its class wrote."""
    entry: dict[str, Any] = {
        "kind": UseCaseKind.INTERACTION,
        "handler": _dotted(handler),
        "interaction": handler.__name__,
        "operation": {"member": step.member, "kind": str(step.kind), "generated": True},
    }
    if access is not None:
        declared = access.requirements_of(dto, bus)
        entry["access"] = str(declared) if declared is not None else "open"
        entry["access_kind"] = str(declared.kind) if declared is not None else "open"
    return entry


def _calls(bus: UseFramework, handler: type, facts: SourceFacts) -> list[dict[str, str]]:
    """The messages a use case sends: to another context's bus or through `self.feature_bus` —
    each with the context it reaches and the Command's identity there, when the name resolves
    to a class in the handler's module."""
    module = (
        vars(sys.modules[handler.__module__]) if handler.__module__ in sys.modules else {}
    )
    found: list[dict[str, str]] = []
    for through, names in facts.calls.items():
        reached = bus if through == "feature_bus" else bus.dynamic_dep_registry.get(through)
        if not isinstance(reached, UseFramework):
            continue
        for name in names:
            message = module.get(name)
            found.append(
                {
                    "through": through,
                    "context": reached.name,
                    "command": (
                        registered_name(message, reached.name)
                        if isinstance(message, type)
                        else name
                    ),
                }
            )
    return sorted(found, key=lambda one: (one["through"], one["command"]))


def _use_cases(
    bus: UseFramework, composition: _Composition, access: AccessControl[Any] | None
) -> dict[str, dict[str, Any]]:
    """Every use case `bus` answers, by its Command's identity.

    1. Each DTO the bus answers, its handler and its kind; its role (`role_of`) and the
       entities it concerns (`entities_of`) — read off the registrations, never building the
       bus.
    2. What it declared to `access` — `open` for nothing —, when a guard holds the bus.
    3. From its own source: the dependencies it names, how it reads (through a repository it
       holds, through Active Record), how often it runs as the system; for an interaction,
       whether it hands its write to a Feature.
    Final: by identity.
    """
    app_services = bus.app_service_handlers()
    dependencies = bus.dynamic_dep_registry
    repositories = {
        name for name, one in dependencies.items() if isinstance(one, IRepository)
    }
    use_cases: dict[str, dict[str, Any]] = {}
    for dto, handler in bus.handlers().items():
        kind = _kind(handler, dto, dto in app_services)
        step = handler.declaration.steps.get(dto) if kind is UseCaseKind.INTERACTION else None
        if step is not None and step.method is None:
            use_cases[registered_name(dto, bus.name)] = _generated_entry(
                bus, dto, handler, step, access
            )
            continue
        facts = composition.facts_of(handler)
        models = composition.models_read(handler, facts.model_calls)
        written = composition.models_named(
            handler, set(facts.writes_on) | facts.saved_through
        )
        writes = sum(facts.writes_through[one] for one in repositories) + sum(
            facts.writes_on[model.__name__] for model in written
        )
        reads = sorted(
            ({"repository"} if facts.read_through & repositories else set())
            | ({"active_record"} if models else set())
        )
        entry: dict[str, Any] = {
            "kind": kind,
            "handler": _dotted(handler),
            "role": str(role_of(dto)),
            "entities": sorted(one.__name__ for one in entities_of(handler, dto)),
            "uses": sorted(facts.attributes & (set(dependencies) | {"feature_bus"})),
            "reads": reads,
            "models": [
                {"context": composition.models[model], "entity": model.__name__}
                for model in models
            ],
            "writes": writes,
            "writes_models": [
                {"context": composition.models[model], "entity": model.__name__}
                for model in written
            ],
            "records": sorted(event.name for event in facts.records),
            "calls": _calls(bus, handler, facts),
            "command": _shape(dto),
            "response": _shape(response_of(handler, dto)),
            "replaces": list(bus.replaced_for(dto)),
            "as_system": facts.as_system,
            "purpose": composition.facts_of(dto).purpose or facts.purpose,
            "location": facts.location,
            "source_read": facts.readable,
        }
        if access is not None:
            declared = access.requirements_of(dto, bus)
            entry["access"] = str(declared) if declared is not None else "open"
            entry["access_kind"] = str(declared.kind) if declared is not None else "open"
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
        use_cases[registered_name(dto, bus.name)] = entry
    return dict(sorted(use_cases.items()))


def _hooked(
    bus: UseFramework, found: dict[str, type], composition: "_Composition"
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
    for dependency in bus.dynamic_dep_registry.values():
        hooks = dependency.hooks if isinstance(dependency, IRepository) else None
        if hooks is None:
            continue
        for hook in hooks.in_force():
            placed += [
                (hook.__name__, target, dependency) for target in hooks.entities_of(hook)
            ]
    targets = {target for _, target, _ in placed}
    known = list(found.values())
    for target in sorted(targets, key=_dotted):
        if target is object:
            continue
        if not issubclass(target, Entity):
            inheriting = [one for one in _every_subclass(target) if issubclass(one, Entity)]
            for one in inheriting:
                leaf = not any(
                    other is not one and issubclass(other, one) for other in inheriting
                )
                if leaf and composition.models.get(one, bus.name) == bus.name:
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


def _entities(
    bus: UseFramework,
    use_cases: Mapping[str, Mapping[str, Any]],
    composition: _Composition,
    access: AccessControl[Any] | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, type]]:
    """Every aggregate of `bus`: the models bound to its repositories, the entities its use
    cases are tagged with and those its hooks run on — each with its Active Record binding, its
    hooks, its record and field rules and the events its source records —, and each class by
    name."""
    found: dict[str, type] = {
        model.__name__: model
        for model, owner in composition.models.items()
        if owner == bus.name
    }
    tagged: dict[str, list[str]] = {}
    for identity, entry in use_cases.items():
        for name in entry.get("entities", ()):
            tagged.setdefault(name, []).append(identity)
    for dto, handler in bus.handlers().items():
        for entity in entities_of(handler, dto):
            found.setdefault(entity.__name__, entity)
    record_rules = access.record_rules if access is not None else {}
    field_rules = access.field_rules if access is not None else {}
    for entity in sorted({*record_rules, *field_rules}, key=_dotted):
        found.setdefault(entity.__name__, entity)
    hooked = _hooked(bus, found, composition)
    entities: dict[str, dict[str, Any]] = {}
    own: dict[str, type] = {}
    for name, entity in sorted(found.items()):
        owner = composition.models.get(entity, bus.name)
        if owner != bus.name:
            entities[name] = {
                "foreign": True,
                "context": owner,
                "use_cases": sorted(tagged.get(name, ())),
            }
            continue
        own[name] = entity
        facts = composition.facts_of(entity)
        entities[name] = {
            "purpose": facts.purpose,
            "location": facts.location,
            "module": entity.__module__,
            "active_record": entity in composition.models,
            "hooks": sorted(hooked.get(name, ())),
            "use_cases": sorted(tagged.get(name, ())),
            "records": [event.name for event in composition.facts_of(entity).records],
            "record_rules": [
                {
                    "name": rule.name or None,
                    "granted_by": None if rule.granted_by is None else str(rule.granted_by),
                    "within": sorted(
                        {
                            identity
                            for one in rule.within
                            for identity in composition.identities.get(one, [_dotted(one)])
                        }
                    ),
                }
                for rule in record_rules.get(entity, ())
            ],
            "field_rules": {
                one: {
                    "read": [str(rule.read[one]) for rule in rules if one in rule.read],
                    "change": [str(rule.write[one]) for rule in rules if one in rule.write],
                }
                for rules in [field_rules.get(entity, ())]
                for one in sorted({n for rule in rules for n in (*rule.read, *rule.write)})
            },
        }
    return entities, own


def _events(
    bus: UseFramework, classes: Mapping[str, type], composition: _Composition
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
                "class": _dotted(event),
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

    for name, entity in classes.items():
        for event in composition.facts_of(entity).records:
            held(event)["recorded_by"].append(name)
    for dto, handler in bus.handlers().items():
        for event in composition.facts_of(handler).records:
            identity = registered_name(dto, bus.name)
            if identity not in held(event)["recorded_in"]:
                held(event)["recorded_in"].append(identity)
    for one in events.values():
        one["recorded_in"].sort()
    return dict(sorted(events.items()))


def _cycles(edges: Iterable[tuple[str, str]]) -> list[list[str]]:
    """The groups of contexts that reach one another through their calls — the strongly
    connected components of more than one context —, each sorted, ordered by name.

        _cycles([("a", "b"), ("b", "a"), ("b", "c")])    ->  [["a", "b"]]
        _cycles([("a", "b"), ("b", "c"), ("a", "c")])    ->  []

    Context: Tarjan's algorithm, one pass over the contexts and their edges — a layered
    composition costs the same whatever its depth, where enumerating every path would not.
    """
    graph: dict[str, set[str]] = {}
    for source, target in edges:
        if source != target:
            graph.setdefault(source, set()).add(target)
            graph.setdefault(target, set())
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    found: list[list[str]] = []

    def connect(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        for target in sorted(graph[node]):
            if target not in index:
                connect(target)
                low[node] = min(low[node], low[target])
            elif target in stack:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            group: list[str] = []
            while not group or group[-1] != node:
                group.append(stack.pop())
            if len(group) > 1:
                found.append(sorted(group))

    for node in sorted(graph):
        if node not in index:
            connect(node)
    return sorted(found)


def _listed(names: list[str]) -> str:
    """`a and b`, `a, b and c`."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _generated(use_case: Mapping[str, Any]) -> bool:
    """Whether the framework generated this operation of an interaction (start, read, list,
    presence, heartbeat, history) — nobody wrote it, so nobody tags or guards it by hand."""
    return bool(use_case.get("operation", {}).get("generated"))


def _pattern(mechanisms: Counter[str]) -> dict[str, Any]:
    used = {name: count for name, count in sorted(mechanisms.items()) if count}
    return {"mechanisms": used, "effective": effective_patterns(used)}


def _patterns(contexts: Mapping[str, Mapping[str, Any]], integrations: list[dict]) -> dict:
    """Per design question, the mechanisms the composition answers it with and how many it
    really leans on (`effective_patterns`)."""
    kinds: Counter[str] = Counter()
    seen: set[str] = set()
    gates: Counter[str] = Counter()
    reads: Counter[str] = Counter()
    beyond: Counter[str] = Counter()
    materialized: Counter[str] = Counter()
    rules: Counter[str] = Counter()
    events: Counter[str] = Counter()
    for context in contexts.values():
        for use_case in context["use_cases"].values():
            if not _generated(use_case) and use_case["handler"] not in seen:
                seen.add(use_case["handler"])
                kinds[use_case["kind"]] += 1
                if use_case["kind"] == UseCaseKind.INTERACTION:
                    delegated = use_case["delegates_to_feature"]
                    wrote = use_case["writes"] > 0
                    if delegated or wrote:
                        materialized[
                            (
                                "both"
                                if delegated and wrote
                                else "feature" if delegated else "operation"
                            )
                        ] += 1
                if use_case["as_system"]:
                    beyond["as_system"] += 1
                if use_case["kind"] != UseCaseKind.RECORD_OPERATIONS and use_case["reads"]:
                    reads["+".join(use_case["reads"])] += 1
            if "access_kind" in use_case and not _generated(use_case):
                gates[use_case["access_kind"]] += 1
        for entity in context["entities"].values():
            if entity.get("foreign"):
                continue
            for rule in entity["record_rules"]:
                rules[
                    (
                        "within"
                        if rule["within"]
                        else "grant" if rule["granted_by"] else "every_caller"
                    )
                ] += 1
                if rule["within"]:
                    beyond["within"] += 1
            rules["field_rule"] += len(entity["field_rules"])
        for event in context["events"].values():
            events["deliverable" if event["deliverable"] else "recorded"] += 1
    return {
        "use_case_kinds": _pattern(kinds),
        "access": _pattern(gates),
        "reads": _pattern(reads),
        "data_rules": _pattern(rules),
        "reaching_past_the_caller": _pattern(beyond),
        "interaction_writes": _pattern(materialized),
        "events": _pattern(events),
        "integrations": _pattern(Counter(one["by"] for one in integrations)),
    }


def _complexity(
    contexts: Mapping[str, Mapping[str, Any]],
    integrations: list[dict],
    patterns: Mapping[str, Mapping[str, Any]],
    problems: list[str],
) -> dict[str, Any]:
    """How far the composition strays from one pattern per question, as numbers to compare
    between two versions of it: `dispersion = Σ (effective − 1)` over the questions a part
    answers at all — 0 when each question has one pattern —, for the whole and each context,
    the question that strays most, and how many problems the map found.

        {"use_case_kinds": 2.59, "access": 1.82, "events": 1.0}   ->  dispersion 2.41
    """

    def scored(by_question: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        effective = {
            question: one["effective"]
            for question, one in by_question.items()
            if one["effective"]
        }
        widest = max(
            sorted(effective), key=lambda question: effective[question], default=None
        )
        return {
            "dispersion": round(sum(value - 1 for value in effective.values()), 2),
            "widest": widest,
            "effective": dict(sorted(effective.items())),
        }

    by_context = {
        name: scored(
            _patterns({name: context}, [one for one in integrations if one["from"] == name])
        )
        for name, context in sorted(contexts.items())
    }
    return {**scored(patterns), "problems": len(problems), "by_context": by_context}


def _exposure_counts(contexts: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """How many written use cases a gateway serves and which none does — event handlers
    aside, which nobody calls —; `None` when the map was given no gateway."""
    served: list[str] = []
    internal: list[str] = []
    for context in contexts.values():
        for identity, use_case in context["use_cases"].items():
            if "exposed" not in use_case:
                return None
            if _generated(use_case) or use_case["kind"] == UseCaseKind.EVENT_HANDLER:
                continue
            (served if use_case["exposed"] else internal).append(identity)
    return {"served": len(served), "internal": sorted(internal)}


def _summary(
    contexts: Mapping[str, Mapping[str, Any]], integrations: list[dict]
) -> dict[str, Any]:
    """The map counted by category, for the whole composition: entities (Active Record, hooked,
    ruled), use cases by kind and by the entity they are tagged with, events with how many use
    cases handle each, the data rules and the Commands they are `within`, the access gates and
    the integrations — what a reader or an agent asks first.

        {"entities": {"total": 4, "active_record": 3, ...},
         "events": {"handlers": {"billing.invoice.v1.issued": 2}, "without_handler": [...]}}
    """
    entities: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    gates: Counter[str] = Counter()
    per_entity: dict[str, Counter[str]] = {}
    handlers: dict[str, int] = {}
    deliverable: set[str] = set()
    rules: Counter[str] = Counter()
    within: set[str] = set()
    untagged = 0
    generated = 0
    handler_kinds: dict[str, str] = {}
    for name, context in contexts.items():
        use_cases = context["use_cases"]
        for use_case in use_cases.values():
            if not _generated(use_case) and use_case["handler"] not in handler_kinds:
                handler_kinds[use_case["handler"]] = use_case["kind"]
                rules["as_system"] += bool(use_case["as_system"])
            if _generated(use_case):
                generated += 1
                continue
            kinds[use_case["kind"]] += 1
            if "access_kind" in use_case:
                gates[use_case["access_kind"]] += 1
            if not use_case["entities"]:
                untagged += 1
        for entity_name, entity in context["entities"].items():
            if entity.get("foreign"):
                continue
            entities["total"] += 1
            entities["active_record"] += bool(entity["active_record"])
            entities["with_hooks"] += bool(entity["hooks"])
            entities["with_record_rules"] += bool(entity["record_rules"])
            entities["with_field_rules"] += bool(entity["field_rules"])
            counted = per_entity.setdefault(f"{name}.{entity_name}", Counter())
            for identity in entity["use_cases"]:
                counted[use_cases[identity]["kind"]] += 1
            rules["record_rules"] += len(entity["record_rules"])
            rules["field_rules"] += len(entity["field_rules"])
            for rule in entity["record_rules"]:
                within.update(rule["within"])
        for wire, event in context["events"].items():
            handlers[wire] = len(event["handled_by"])
            if event["deliverable"]:
                deliverable.add(wire)
    return {
        "contexts": len(contexts),
        "entities": dict(sorted(entities.items())),
        "use_cases": {
            "total": sum(kinds.values()),
            "by_kind": dict(sorted(kinds.items())),
            "generated": generated,
            "handlers_by_kind": dict(sorted(Counter(handler_kinds.values()).items())),
            "untagged": untagged,
            "by_entity": {
                name: dict(sorted(counted.items()))
                for name, counted in sorted(per_entity.items())
            },
        },
        "access": dict(sorted(gates.items())),
        "exposure": _exposure_counts(contexts),
        "events": {
            "total": len(handlers),
            "deliverable": len(deliverable),
            "handlers": dict(sorted(handlers.items())),
            "without_handler": sorted(wire for wire, count in handlers.items() if not count),
        },
        "data_rules": {**dict(sorted(rules.items())), "within_commands": sorted(within)},
        "integrations": dict(sorted(Counter(one["by"] for one in integrations).items())),
    }


def _problems(
    contexts: Mapping[str, Mapping[str, Any]],
    integrations: list[dict],
    buses: tuple[UseFramework, ...],
) -> list[str]:
    """What the design declares that will hurt, one sentence each: the checks each guard and
    component already runs, and what only the whole map shows."""
    problems: list[str] = []
    guards: dict[int, AccessControl[Any]] = {}
    tenancies: dict[int, Tenancy] = {}
    for bus in buses:
        problems += interaction_problems(bus)
        guard = AccessControl.of(bus)
        if guard is not None:
            guards.setdefault(id(guard), guard)
        tenancy = Tenancy.of(bus)
        if tenancy is not None:
            tenancies.setdefault(id(tenancy), tenancy)
    for guard in guards.values():
        problems += guard.verify()
    for tenancy in tenancies.values():
        problems += tenancy.find_problems()
    for cycle in _cycles(
        (one["from"], one["to"]) for one in integrations if one["by"] != IntegrationKind.EVENT
    ):
        problems.append(
            f"the contexts {_listed(cycle)} call one another in a cycle: contexts form a "
            "layered graph, and in a cycle none of them can change or move alone"
        )
    for name, context in contexts.items():
        publishes = any(
            one.get("publishes_on_commit") for one in context["dependencies"].values()
        )
        for wire, event in context["events"].items():
            if event["deliverable"] and not publishes:
                problems.append(
                    f"{wire} is deliverable but no repository of {name} publishes on commit: "
                    "nobody hands it on"
                )
        for identity, use_case in context["use_cases"].items():
            if _generated(use_case):
                continue
            if (
                use_case["kind"] == UseCaseKind.INTERACTION
                and use_case["writes"]
                and not use_case["delegates_to_feature"]
            ):
                problems.append(
                    f"{name}.{use_case['interaction']} writes inside its operations: the "
                    "business write belongs in a Feature it calls through self.feature_bus"
                )
            for model in use_case["models"]:
                if model["context"] != name:
                    problems.append(
                        f"{identity} reads {model['context']}'s {model['entity']} through "
                        "Active Record: another context's records, outside its bus"
                    )
    return sorted(dict.fromkeys(problems))


def composition_of(targets: Any) -> tuple[list[UseFramework], list[Gateway]]:
    """The buses and gateways `targets` names — a bus, a gateway, a registry (`.all()`), or
    any collection mixing them —, every bus a gateway was given included, each once, in order.

        composition_of([api, billing])   ->  ([billing, payments], [api])
    """
    buses: dict[int, UseFramework] = {}
    gateways: dict[int, Gateway] = {}
    waiting: list[Any] = [targets]
    while waiting:
        one = waiting.pop(0)
        if isinstance(one, UseFramework):
            buses.setdefault(id(one), one)
        elif isinstance(one, Gateway):
            gateways.setdefault(id(one), one)
            waiting[:0] = list(one.buses())
        elif callable(getattr(one, "all", None)):
            waiting[:0] = list(one.all())
        elif isinstance(one, Iterable) and not isinstance(one, (str, bytes, Mapping)):
            waiting[:0] = list(one)
        else:
            raise exceptions.ProgrammingError(
                f"{one!r} is no bus, gateway, registry or collection of them"
            )
    return list(buses.values()), list(gateways.values())


def _exposure(gateways: Iterable[Gateway]) -> dict[str, list[dict[str, Any]]]:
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


def architecture_of(targets: Any) -> dict[str, Any]:
    """The architecture map of `targets` — one bus, every bus a process serves
    (`registry.all()`), or the gateways that serve them, which add how each use case is
    reached from outside.

        architecture_of(billing)                 one context
        architecture_of(registry.all())          the whole composition, and how it meets
        architecture_of(rest_gateway)            the same, with each use case's route

    1. The composition: every Active Record model and the context it is bound to, every event
       a use case handles and by whom, read once for every context.
    2. Each context: its use cases, its aggregates, the events they record and its
       dependencies; with the `AccessControl` and `Tenancy` that guard it, when any does.
    3. The integrations: a use case calling another context's bus, reading a model bound to
       another context, or another context handling an event this one records — each edge
       once, with the use cases that make it.
    4. The patterns: per design question, the mechanisms used and their effective number.
    5. The problems: the guards' and components' own checks, and what only the map shows.
    Final: the content, and its fingerprint as the version.
    """
    buses, gateways = composition_of(targets)
    chosen = tuple(sorted(buses, key=lambda bus: bus.name))
    exposed = _exposure(gateways)
    named = Counter(bus.name for bus in chosen)
    repeated = sorted(name for name, count in named.items() if count > 1)
    if repeated:
        raise exceptions.ProgrammingError(
            f"two buses are named {', '.join(repeated)}: a map names each bounded context "
            "once — pass one of them"
        )
    for bus in chosen:
        for dependency in bus.dynamic_dep_registry.values():
            if isinstance(dependency, IRepository) and dependency.hooks is not None:
                dependency.hooks.in_force()  # walks the hook package: what it imports counts
    handled: dict[str, list[dict[str, str]]] = {}
    identities: dict[type, list[str]] = {}
    for bus in chosen:
        for dto, handler in bus.handlers().items():
            identity = registered_name(dto, bus.name)
            identities.setdefault(dto, []).append(identity)
            identities.setdefault(handler, []).append(identity)
            if isinstance(dto, type) and issubclass(dto, DomainEvent):
                handled.setdefault(dto.name, []).append(
                    {"context": bus.name, "use_case": identity, "handler": _dotted(handler)}
                )
    composition = _Composition(chosen, _models_by_context(chosen), handled, identities)
    contexts: dict[str, dict[str, Any]] = {}
    for bus in chosen:
        access = AccessControl.of(bus)
        use_cases = _use_cases(bus, composition, access)
        if gateways:
            for identity, entry in use_cases.items():
                entry["exposed"] = exposed.get(identity, [])
        entities, classes = _entities(bus, use_cases, composition, access)
        tenancy = Tenancy.of(bus)
        contexts[bus.name] = {
            "use_cases": use_cases,
            "entities": entities,
            "events": _events(bus, classes, composition),
            "dependencies": _dependencies(bus),
            "guarded": access is not None,
            "tenancy": tenancy.describe().model_dump(mode="json") if tenancy else None,
        }
    integrations: dict[tuple[str, str, str], set[str]] = {}
    received: dict[tuple[str, str, str], set[str]] = {}
    for name, context in contexts.items():
        others = {
            dependency: one["context"]
            for dependency, one in context["dependencies"].items()
            if one["kind"] == DependencyKind.BOUNDED_CONTEXT
        }
        for identity, use_case in context["use_cases"].items():
            if _generated(use_case):
                continue
            for dependency in use_case["uses"]:
                if dependency in others:
                    key = (name, others[dependency], IntegrationKind.BUS)
                    integrations.setdefault(key, set()).add(identity)
            for call in use_case["calls"]:
                if call["context"] != name:
                    key = (name, call["context"], IntegrationKind.BUS)
                    received.setdefault(key, set()).add(call["command"])
            for model in use_case["models"]:
                if model["context"] != name:
                    key = (name, model["context"], IntegrationKind.ACTIVE_RECORD)
                    integrations.setdefault(key, set()).add(identity)
        for event in context["events"].values():
            for handler in event["handled_by"]:
                if handler["context"] != name:
                    key = (name, handler["context"], IntegrationKind.EVENT)
                    integrations.setdefault(key, set()).add(handler["use_case"])
    edges = [
        {
            "from": source,
            "to": target,
            "by": str(kind),
            "use_cases": sorted(identities),
            **(
                {"receives": sorted(received.get((source, target, kind), ()))}
                if kind == IntegrationKind.BUS
                else {}
            ),
        }
        for (source, target, kind), identities in sorted(integrations.items())
    ]
    content = {
        "contexts": contexts,
        "integrations": edges,
        "patterns": _patterns(contexts, edges),
        "problems": _problems(contexts, edges, chosen),
    }
    content["summary"] = _summary(contexts, edges)
    content["complexity"] = _complexity(
        contexts, edges, content["patterns"], content["problems"]
    )
    written = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return {"version": hashlib.sha256(written.encode()).hexdigest(), **content}


def export_architecture(targets: Any, path: str | Path) -> str:
    """Write the architecture map of `buses` to `path` as JSON — keys sorted, indented, ending in
    a newline, so the same code writes the same bytes and a diff shows only what changed — and
    answer its version.

        export_architecture(registry.all(), "docs/architecture.json")    ->  "4f0a…"
    """
    architecture = architecture_of(targets)
    Path(path).write_text(
        json.dumps(architecture, indent=2, sort_keys=True, ensure_ascii=False, default=str)
        + "\n",
        encoding="utf-8",
    )
    return architecture["version"]


ARCHITECTURE_REVIEW = """\
You review the architecture of an application built on sincpro_framework. The JSON below is its
architecture map, read off what the framework registered at runtime (not guessed from source):
`summary` counts each category, `contexts` holds every bounded context, `integrations` how they
meet, `patterns` how many mechanisms answer each design question, `complexity` how far each
part strays from one pattern per question, and `problems` what the framework already flags.
When `focus` names a context, `contexts` holds that one alone and `problems` what concern it;
`integrations` keeps every edge (bare where the context takes no part), and `summary`,
`patterns` and `complexity` describe the whole composition. A bus integration says the use
cases that call (`use_cases`) and the Commands the other context receives (`receives`).

Review it by category, citing the keys and names you rely on — and each class's `location`
(path:line) when you point at code —, and say nothing the map does not support. Each use case,
entity and event carries its `purpose` (its docstring's first line); one with `source_read`
false could not be read, so what its source would say is unknown, not absent:

1. Bounded contexts and integrations: the layering, cycles, which contexts call which and how
   (bus, Active Record read of another context's model, event). Are the dependencies the ones
   the domain implies?
2. Entities: which are Active Record, which carry hooks, which no use case is tagged with, and
   which use cases are tagged with none (`summary.use_cases.untagged`).
3. Use cases: features, app services, interactions, record operations and event handlers per
   entity (`summary.use_cases.by_entity`). Where one entity is served by several kinds, could
   one kind serve it?
4. Events: recorded by aggregates (`recorded_by`) or inside use cases (`recorded_in`),
   deliverable or not, handlers per event, events without a handler, deliverable events no
   repository publishes.
5. Access and data rules: requires / authenticated / open per Command, record rules (grant,
   every caller, `within` Commands), field rules, `as_system` reaches. Where one question is
   answered by many mechanisms, could a single one do?
6. Surface: when a gateway was mapped, the routes each use case is reached by (`exposed`) and
   the internal ones (`summary.exposure.internal`); the Command and response shapes
   (`command`, `response`) — fields that repeat across use cases, responses that say nothing.
7. Complexity: the contexts and questions with the highest dispersion, and what would lower it.

Finish with a short list of concrete changes, most valuable first, each naming the context and
the classes it touches.

Architecture map:
"""


def focused(architecture: Mapping[str, Any], context: str) -> dict[str, Any]:
    """The map seen from one context: that context alone in `contexts`, the problems that name
    it, every integration — whole where it takes part, the bare edge elsewhere, so cycles and
    layers still read — and `summary`, `patterns` and `complexity` the composition's, so the
    context is read against the whole.

        focused(architecture_of(registry.all()), "billing")["contexts"]  ->  {"billing": {…}}
    """
    if context not in architecture["contexts"]:
        raise exceptions.ProgrammingError(
            f"the map has no context {context!r}: it has "
            f"{', '.join(sorted(architecture['contexts']))}"
        )
    return {
        **architecture,
        "focus": context,
        "contexts": {context: architecture["contexts"][context]},
        "integrations": [
            (
                one
                if context in (one["from"], one["to"])
                else {"from": one["from"], "to": one["to"], "by": one["by"]}
            )
            for one in architecture["integrations"]
        ],
        "problems": [one for one in architecture["problems"] if context in one],
    }


def architecture_review(targets: Any, context: str | None = None) -> str:
    """A prompt for an agent to review the architecture of `targets`: what to look at, category
    by category, followed by the map as compact JSON — `python -m sincpro_framework.entrypoints
    architecture --review app.main:buses | claude -p`. With `context`, the map seen from that
    context alone (`focused`), for a composition too large to read whole.

        architecture_review(registry.all())              ->  "You review the architecture …"
        architecture_review(registry.all(), "billing")   ->  the same, focused on billing
    """
    architecture = architecture_of(targets)
    if context is not None:
        architecture = focused(architecture, context)
    return ARCHITECTURE_REVIEW + json.dumps(
        architecture, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )
