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
from sincpro_framework.interactions import Interaction
from sincpro_framework.interactions.entrypoint.problems import (
    find_problems as interaction_problems,
)
from sincpro_framework.introspection.entity_tags import entities_of, role_of
from sincpro_framework.tenancy.entrypoint.tenancy import Tenancy
from sincpro_framework.use_bus import UseFramework

ACTIVE_RECORD_CALLS = frozenset(
    {
        "get",
        "search",
        "browse",
        "fetch_all",
        "count",
        "measures",
        "group_by",
        "group_by_levels",
        "count_groups",
        "distinct",
        "repository_session",
    }
)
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
    """What a class's own source says that no registry knows — parsed, never run; empty when the
    source cannot be read (a class built at runtime, a module without a file).

        SourceFacts.of(IssueInvoice)
            ->  SourceFacts(attributes={"payments", "repository"},
                            model_calls={"Invoice"}, writes=1, as_system=0, records=[])
    """

    attributes: set[str] = field(default_factory=set)
    """Every `self.<name>` it reads."""
    read_through: set[str] = field(default_factory=set)
    """Every `self.<name>` it reads records through — `self.repository.get(…)`, or the unit of
    work it opened (`with self.repository.context() as repository: repository.get(…)`)."""
    model_calls: set[str] = field(default_factory=set)
    """Every `<Name>.<active record call>(…)` — the names, resolved later against the models."""
    writes: int = 0
    """Calls to `save`, `remove` or `archive`, on anything."""
    as_system: int = 0
    """Calls to `as_system(…)`."""
    records: list[type[DomainEvent]] = field(default_factory=list)
    """The domain events built inside a `record(…)` call, resolved in the class's module."""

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
        try:
            tree = ast.parse(textwrap.dedent(inspect.getsource(owner)))
        except (OSError, TypeError, SyntaxError):
            return cls()
        names = vars(sys.modules[owner.__module__]) if owner.__module__ in sys.modules else {}
        facts = cls()
        aliases: dict[str, str] = {}
        for node in ast.walk(tree):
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
                    facts.writes += 1
                if called.attr in ACTIVE_RECORD_CALLS and isinstance(called.value, ast.Name):
                    facts.model_calls.add(called.value.id)
                if called.attr in REPOSITORY_READS:
                    held = _held_by_self(called.value)
                    if held is None and isinstance(called.value, ast.Name):
                        held = aliases.get(called.value.id)
                    if held is not None:
                        facts.read_through.add(held)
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
    owners: dict[int, str] = {}
    for bus in buses:
        for dependency in bus.dynamic_dep_registry.values():
            if isinstance(dependency, IRepository):
                owners.setdefault(id(dependency), bus.name)
    models: dict[type, str] = {}
    for model in _every_subclass(ActiveRecordMixin):
        bound = getattr(model, "_bound_repository", None)
        if issubclass(model, Entity) and bound is not None and id(bound) in owners:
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
    identities: dict[type, str]
    """Each Command, and each handler, by the identity its use case is listed under — what a
    rule's `within` names either way."""
    facts: dict[type, SourceFacts] = field(default_factory=dict)

    def facts_of(self, owner: type) -> SourceFacts:
        if owner not in self.facts:
            self.facts[owner] = SourceFacts.of(owner)
        return self.facts[owner]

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
        facts = composition.facts_of(handler)
        models = composition.models_named(handler, facts.model_calls)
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
            "as_system": facts.as_system,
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
            entry["writes"] = facts.writes
        use_cases[registered_name(dto, bus.name)] = entry
    return dict(sorted(use_cases.items()))


def _hooked(bus: UseFramework, found: dict[str, type]) -> dict[str, set[str]]:
    """Each aggregate's hooks in force, by aggregate name — a hook runs on every record that is
    an instance of what it is registered on (`HookChain.fire`), so one registered on a base
    class, or on `object`, is told on each known aggregate it covers. A model bound to a
    repository through Active Record writes through that repository's chain alone, so only its
    hooks are told on it. A class a hook names directly, that no other aggregate or hook target
    descends from, joins `found` as an aggregate — whatever the order hooks registered in.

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
        covers_another = any(
            one is not target and issubclass(one, target) for one in (*known, *targets)
        )
        if target is not object and not covers_another:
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
        for name in entry["entities"]:
            tagged.setdefault(name, []).append(identity)
    for dto, handler in bus.handlers().items():
        for entity in entities_of(handler, dto):
            found.setdefault(entity.__name__, entity)
    hooked = _hooked(bus, found)
    record_rules = access.record_rules if access is not None else {}
    field_rules = access.field_rules if access is not None else {}
    entities: dict[str, dict[str, Any]] = {}
    for name, entity in sorted(found.items()):
        entities[name] = {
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
                        composition.identities.get(one, _dotted(one)) for one in rule.within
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
    return entities, dict(sorted(found.items()))


def _events(
    classes: Mapping[str, type], composition: _Composition
) -> dict[str, dict[str, Any]]:
    """The events this context's aggregates record, by wire name: deliverable or not, who
    records it and which use cases of the composition handle it."""
    events: dict[str, dict[str, Any]] = {}
    for name, entity in classes.items():
        for event in composition.facts_of(entity).records:
            held = events.setdefault(
                event.name,
                {
                    "class": _dotted(event),
                    "deliverable": issubclass(event, DeliverableEventMixin),
                    "recorded_by": [],
                    "handled_by": sorted(
                        composition.handled.get(event.name, ()),
                        key=lambda one: (one["context"], one["handler"]),
                    ),
                },
            )
            held["recorded_by"].append(name)
    return events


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
            if use_case["handler"] not in seen:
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
            if "access_kind" in use_case:
                gates[use_case["access_kind"]] += 1
        for entity in context["entities"].values():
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
    deliverable = 0
    rules: Counter[str] = Counter()
    within: set[str] = set()
    untagged = 0
    for name, context in contexts.items():
        use_cases = context["use_cases"]
        for use_case in use_cases.values():
            kinds[use_case["kind"]] += 1
            if "access_kind" in use_case:
                gates[use_case["access_kind"]] += 1
            if not use_case["entities"]:
                untagged += 1
            if use_case["as_system"]:
                rules["as_system"] += 1
        for entity_name, entity in context["entities"].items():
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
            deliverable += bool(event["deliverable"])
    return {
        "contexts": len(contexts),
        "entities": dict(sorted(entities.items())),
        "use_cases": {
            "total": sum(kinds.values()),
            "by_kind": dict(sorted(kinds.items())),
            "untagged": untagged,
            "by_entity": {
                name: dict(sorted(counted.items()))
                for name, counted in sorted(per_entity.items())
            },
        },
        "access": dict(sorted(gates.items())),
        "events": {
            "total": len(handlers),
            "deliverable": deliverable,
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


def architecture_of(buses: UseFramework | Iterable[UseFramework]) -> dict[str, Any]:
    """The architecture map of `buses` — one bus, or every bus a process serves
    (`registry.all()`).

        architecture_of(billing)                 one context
        architecture_of(registry.all())          the whole composition, and how it meets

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
    chosen = (buses,) if isinstance(buses, UseFramework) else tuple(buses)
    chosen = tuple(
        sorted({id(bus): bus for bus in chosen}.values(), key=lambda bus: bus.name)
    )
    named = Counter(bus.name for bus in chosen)
    repeated = sorted(name for name, count in named.items() if count > 1)
    if repeated:
        raise exceptions.ProgrammingError(
            f"two buses are named {', '.join(repeated)}: a map names each bounded context "
            "once — pass one of them"
        )
    handled: dict[str, list[dict[str, str]]] = {}
    identities: dict[type, str] = {}
    for bus in chosen:
        for dto, handler in bus.handlers().items():
            identity = registered_name(dto, bus.name)
            identities[dto] = identity
            identities.setdefault(handler, identity)
            if isinstance(dto, type) and issubclass(dto, DomainEvent):
                handled.setdefault(dto.name, []).append(
                    {"context": bus.name, "handler": handler.__qualname__}
                )
    composition = _Composition(chosen, _models_by_context(chosen), handled, identities)
    contexts: dict[str, dict[str, Any]] = {}
    for bus in chosen:
        access = AccessControl.of(bus)
        use_cases = _use_cases(bus, composition, access)
        entities, classes = _entities(bus, use_cases, composition, access)
        tenancy = Tenancy.of(bus)
        contexts[bus.name] = {
            "use_cases": use_cases,
            "entities": entities,
            "events": _events(classes, composition),
            "dependencies": _dependencies(bus),
            "guarded": access is not None,
            "tenancy": tenancy.describe().model_dump(mode="json") if tenancy else None,
        }
    integrations: dict[tuple[str, str, str], set[str]] = {}
    for name, context in contexts.items():
        others = {
            dependency: one["context"]
            for dependency, one in context["dependencies"].items()
            if one["kind"] == DependencyKind.BOUNDED_CONTEXT
        }
        for identity, use_case in context["use_cases"].items():
            for dependency in use_case["uses"]:
                if dependency in others:
                    key = (name, others[dependency], IntegrationKind.BUS)
                    integrations.setdefault(key, set()).add(identity)
            for model in use_case["models"]:
                if model["context"] != name:
                    key = (name, model["context"], IntegrationKind.ACTIVE_RECORD)
                    integrations.setdefault(key, set()).add(identity)
        for event in context["events"].values():
            for handler in event["handled_by"]:
                if handler["context"] != name:
                    key = (name, handler["context"], IntegrationKind.EVENT)
                    integrations.setdefault(key, set()).add(handler["handler"])
    edges = [
        {"from": source, "to": target, "by": str(kind), "use_cases": sorted(identities)}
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


def export_architecture(
    buses: UseFramework | Iterable[UseFramework], path: str | Path
) -> str:
    """Write the architecture map of `buses` to `path` as JSON — keys sorted, indented, ending in
    a newline, so the same code writes the same bytes and a diff shows only what changed — and
    answer its version.

        export_architecture(registry.all(), "docs/architecture.json")    ->  "4f0a…"
    """
    architecture = architecture_of(buses)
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

Review it by category, citing the keys and names you rely on, and say nothing the map does not
support:

1. Bounded contexts and integrations: the layering, cycles, which contexts call which and how
   (bus, Active Record read of another context's model, event). Are the dependencies the ones
   the domain implies?
2. Entities: which are Active Record, which carry hooks, which no use case is tagged with, and
   which use cases are tagged with none (`summary.use_cases.untagged`).
3. Use cases: features, app services, interactions, record operations and event handlers per
   entity (`summary.use_cases.by_entity`). Where one entity is served by several kinds, could
   one kind serve it?
4. Events: recorded and deliverable, handlers per event, events without a handler, deliverable
   events no repository publishes.
5. Access and data rules: requires / authenticated / open per Command, record rules (grant,
   every caller, `within` Commands), field rules, `as_system` reaches. Where one question is
   answered by many mechanisms, could a single one do?
6. Complexity: the contexts and questions with the highest dispersion, and what would lower it.

Finish with a short list of concrete changes, most valuable first, each naming the context and
the classes it touches.

Architecture map:
"""


def architecture_review(buses: UseFramework | Iterable[UseFramework]) -> str:
    """A prompt for an agent to review the architecture of `buses`: what to look at, category by
    category, followed by the map itself as JSON — `python -m sincpro_framework.entrypoints
    architecture --review app.main:buses | claude -p`.

        architecture_review(registry.all())   ->  "You review the architecture of ..."
    """
    return ARCHITECTURE_REVIEW + json.dumps(
        architecture_of(buses), indent=2, sort_keys=True, ensure_ascii=False, default=str
    )
