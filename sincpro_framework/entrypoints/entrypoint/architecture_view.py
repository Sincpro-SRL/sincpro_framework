"""The architecture map read by priority — what a person or an agent asks first, first: the
domain, then the use cases that serve it, the events it records, how the contexts meet, who may
call what, the surface and the health. Two levels — the whole composition, and one bounded
context — and two formats from the same structure: JSON for an agent, Markdown for a person.

    architecture_view(architecture_of(registry.all()))
        ->  {"level": "composition",
             "contexts": [{"context": "billing", "entities": ["Invoice"], …}], …}
    architecture_view(architecture_of(registry.all()), "billing")
        ->  {"level": "context", "context": "billing",
             "domain": {"entities": [{"entity": "Invoice", "fields": {…}, …}]},
             "use_cases": {"Invoice": [{"use_case": "CommandIssueInvoice", …}]}, …}
    architecture_markdown(view)     the same view, as a page a person reads

Context: the map (`architecture_of`) says everything, keyed by how the framework stores it —
use cases, entities, events, each one flat and whole —, so a reader hunts across sections for
what belongs together and an agent spends its window on fields it never reads. The view
regroups the same facts around the domain: each entity with its fields and rules, the use cases
grouped under the entity they serve — an interaction as one entry with its operations —, and
leaves out what the map keeps for completeness (the operations the framework generates, the
shapes of each Command, every route). It reads the map alone, so it is as deterministic as the
map, and it never runs or imports the application.
"""

import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from sincpro_framework import exceptions
from sincpro_framework.entrypoints.services.architecture_facts import is_generated

"""The order use case kinds are told in, most hand-written first."""
KINDS = ("feature", "app_service", "interaction", "record_operations", "event_handler")
"""Where a use case tagged with no entity is grouped."""
UNTAGGED = "(no entity)"


def _local(identity: str, bounded_context: str) -> str:
    """`CommandIssueInvoice` of `billing.CommandIssueInvoice` seen from `billing`; another
    context's identity stays whole."""
    prefix = f"{bounded_context}."
    return identity[len(prefix) :] if identity.startswith(prefix) else identity


def _event(wire: str) -> str:
    """`issued` of `billing.invoice.v1.issued` — how a fact reads inside its context."""
    return wire.rsplit(".", 1)[-1]


def _concerns(problem: str, bounded_context: str) -> bool:
    """Whether `problem` names `bounded_context` — as a whole word, never inside another context's
    name (`pay` in `payments`)."""
    return (
        re.search(rf"(?<![\w.-]){re.escape(bounded_context)}(?![\w-])", problem) is not None
    )


def _counted(kinds: Counter[str]) -> dict[str, int]:
    return {kind: kinds[kind] for kind in KINDS if kinds[kind]}


def _route(use_case: Mapping[str, Any]) -> str | None:
    """`POST /invoices` — the first way a client outside reaches the use case."""
    for one in use_case.get("exposed") or ():
        if "path" in one:
            return f"{one.get('method', '')} {one['path']}".strip()
        if "name" in one:
            return str(one["name"])
    return None


def _written(use_case: Mapping[str, Any]) -> list[str]:
    """The entities a use case writes."""
    return [one["entity"] for one in use_case.get("writes_models") or ()]


def _home(use_case: Mapping[str, Any]) -> str:
    """The entity a use case is told under, once, never under each: the first it is tagged
    with that it writes, else the first it is tagged with, else the first it writes — an
    untagged use case still sits with what it changes, and the composition names it among the
    untagged."""
    tagged = list(use_case.get("entities") or ())
    written = _written(use_case)
    both = [one for one in tagged if one in written]  # in the order the tags declare
    return (both or tagged or written or [UNTAGGED])[0]


def _rule(rule: Mapping[str, Any], bounded_context: str) -> dict[str, Any]:
    """A record rule as row access: its name, the permission that grants it (`None`: it
    restricts every caller), the use cases it holds inside alone, and where it is declared."""
    return {
        "rule": rule.get("name") or None,
        "granted_by": rule.get("granted_by"),
        "only_inside": [_local(one, bounded_context) for one in rule.get("within") or ()],
        "declared_at": rule.get("declared_at"),
    }


def _field_access(rules: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Field rules as field access: each field with the permission reading it takes, the one
    changing it takes, and where it is declared."""
    return [
        {
            "field": name,
            "read": list(one.get("read") or ()),
            "change": list(one.get("change") or ()),
            "declared_at": list(one.get("declared_at") or ()),
        }
        for name, one in sorted(rules.items())
    ]


def _field(described: Mapping[str, Any]) -> str:
    """`str — What the customer reads. (from Reviewed)`: a field's type, its docstring when it
    has one, and the application's mixin that declares it."""
    said = str(described["type"])
    if described.get("purpose"):
        said += f" — {described['purpose']}"
    if described.get("declared_in"):
        said += f" (from {described['declared_in']})"
    return said


def _use_case(
    identity: str, use_case: Mapping[str, Any], bounded_context: str
) -> dict[str, Any]:
    return {
        "use_case": _local(identity, bounded_context),
        "kind": use_case["kind"],
        "purpose": use_case.get("purpose"),
        "entities": list(use_case.get("entities") or ()),
        "tagged": bool(use_case.get("entities")),
        "access": use_case.get("access"),
        "access_kind": use_case.get("access_kind"),
        "as_system": bool(use_case.get("as_system")),
        "reads": sorted({one["entity"] for one in use_case.get("models") or ()}),
        "writes": _written(use_case),
        "calls": [
            _local(one["command"], bounded_context) for one in use_case.get("calls") or ()
        ],
        "emits": [_event(one) for one in use_case.get("records") or ()],
        "route": _route(use_case),
        "location": use_case.get("location"),
    }


def _representative(operations: list[tuple[str, Mapping[str, Any]]]) -> Mapping[str, Any]:
    """The operation an interaction is told by — grouped under its entity, described by its
    purpose and tags: its written `start`, else its first written operation, else its first.
    """
    written = [one for _, one in operations if not is_generated(one)]
    return next(
        (one for one in written if one.get("operation", {}).get("kind") == "start"),
        written[0] if written else operations[0][1],
    )


def _interaction(
    name: str, operations: list[tuple[str, Mapping[str, Any]]], bounded_context: str
) -> dict[str, Any]:
    """An interaction as one use case: what its operations do — each written one with who may
    call it, what it reads, writes, calls and records, and where its method is —, the operations
    the framework generated and who may call them, and which write without handing the write to
    a Feature."""
    written = [(identity, one) for identity, one in operations if not is_generated(one)]
    generated = [one for _, one in operations if is_generated(one)]
    start = _representative(operations)
    told = [
        {
            "operation": one.get("operation", {}).get("member"),
            "use_case": _local(identity, bounded_context),
            "purpose": one.get("purpose"),
            "access": one.get("access"),
            "access_kind": one.get("access_kind"),
            "reads": sorted({model["entity"] for model in one.get("models") or ()}),
            "writes": _written(one),
            "calls": [
                _local(call["command"], bounded_context) for call in one.get("calls") or ()
            ],
            "emits": [_event(event) for event in one.get("records") or ()],
            "as_system": bool(one.get("as_system")),
            "writes_itself": bool(one.get("writes")) and not one.get("delegates_to_feature"),
            "location": one.get("location"),
        }
        for identity, one in written
    ]
    return {
        "use_case": name,
        "kind": "interaction",
        "purpose": start.get("purpose"),
        "entities": list(start.get("entities") or ()),
        "tagged": bool(start.get("entities")),
        "operations": told,
        "generated_operations": sorted(
            one.get("operation", {}).get("member") for one in generated
        ),
        "generated_access": sorted(
            {str(one.get("access")) for one in generated if one.get("access")}
        ),
        "writes_itself": [one["operation"] for one in told if one["writes_itself"]],
        "route": _route(start),
        "location": next((one.get("location") for one in generated), start.get("location")),
    }


def _interactions(
    use_cases: Mapping[str, Mapping[str, Any]],
) -> dict[str, list[tuple[str, Mapping[str, Any]]]]:
    """The operations of each interaction by its name: a reader takes it as one use case."""
    found: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for identity, one in use_cases.items():
        if one["kind"] == "interaction":
            found.setdefault(one.get("interaction") or identity, []).append((identity, one))
    return found


def _writers(architecture: Mapping[str, Any], bounded_context: str) -> dict[str, set[str]]:
    """The use cases that write each entity of `bounded_context`, of every context — another context's
    under its own name."""
    found: dict[str, set[str]] = {}
    for home, other in architecture["contexts"].items():
        for identity, one in other["use_cases"].items():
            if is_generated(one):
                continue
            if home == bounded_context:
                told = one.get("interaction") or _local(identity, home)
            else:
                told = f"{home}.{one['interaction']}" if one.get("interaction") else identity
            for model in one.get("writes_models") or ():
                if model.get("context") == bounded_context:
                    found.setdefault(model["entity"], set()).add(told)
    return found


def _domain(architecture: Mapping[str, Any], bounded_context: str) -> dict[str, Any]:
    """The entities of a context — fields, Active Record, the events each records, rules, hooks,
    who writes it and how many use cases of each kind serve it —, its event tables apart, and the
    entities of other contexts its use cases are tagged with.

    An interaction is one use case of each entity it is tagged with, however many operations it
    has; one listed under another entity is named where it is (`use_cases_told_elsewhere`)."""
    described = architecture["contexts"][bounded_context]
    use_cases: Mapping[str, Mapping[str, Any]] = described["use_cases"]
    homes = {
        name: _home(_representative(operations))
        for name, operations in _interactions(use_cases).items()
    }
    kinds_by_entity: dict[str, Counter[str]] = {}
    elsewhere: dict[str, set[str]] = {}
    counted: set[tuple[str, str]] = set()
    for identity, one in use_cases.items():
        if is_generated(one):
            continue
        told = one.get("interaction") or _local(identity, bounded_context)
        home = homes.get(told) or _home(one)  # where the use cases list it
        for entity in one.get("entities") or ():
            if (entity, told) in counted:
                continue
            counted.add((entity, told))
            kinds_by_entity.setdefault(entity, Counter())[one["kind"]] += 1
            if home != entity:
                elsewhere.setdefault(entity, set()).add(f"{told} (under {home})")
    writers = _writers(architecture, bounded_context)
    return {
        "entities": [
            {
                "entity": name,
                "purpose": entity.get("purpose"),
                "active_record": entity.get("active_record", False),
                "mixins": list(entity.get("mixins") or ()),
                "fields": {
                    field: _field(one) for field, one in (entity.get("fields") or {}).items()
                },
                "emits": [_event(one) for one in entity.get("records") or ()],
                "row_access": [
                    _rule(one, bounded_context) for one in entity.get("record_rules", ())
                ],
                "field_access": _field_access(entity.get("field_rules") or {}),
                "lifecycle_hooks": list(entity.get("hooks") or ()),
                "use_cases": _counted(kinds_by_entity.get(name, Counter())),
                "use_cases_told_elsewhere": sorted(elsewhere.get(name, ())),
                "written_by": sorted(writers.get(name, ())),
                "location": entity.get("location"),
            }
            for name, entity in sorted(described["entities"].items())
            if not entity.get("foreign") and not entity.get("event_log")
        ],
        "event_logs": sorted(
            name for name, entity in described["entities"].items() if entity.get("event_log")
        ),
        "foreign": [
            {
                "entity": name,
                "context": entity["context"],
                "use_cases": len(entity.get("use_cases") or ()),
                "row_access": [
                    _rule(one, bounded_context) for one in entity.get("record_rules", ())
                ],
            }
            for name, entity in sorted(described["entities"].items())
            if entity.get("foreign")
            and (entity.get("use_cases") or entity.get("record_rules"))
        ],
    }


def _by_entity(
    use_cases: Mapping[str, Mapping[str, Any]], bounded_context: str
) -> dict[str, list[dict[str, Any]]]:
    """The use cases under the entity each serves, those of none last; an interaction as one
    entry, after the rest."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for identity, one in use_cases.items():
        if one["kind"] != "interaction" and not is_generated(one):
            grouped.setdefault(_home(one), []).append(
                _use_case(identity, one, bounded_context)
            )
    for name, operations in sorted(_interactions(use_cases).items()):
        grouped.setdefault(_home(_representative(operations)), []).append(
            _interaction(name, operations, bounded_context)
        )
    ordered = sorted(grouped, key=lambda entity: (entity == UNTAGGED, entity))
    return {entity: grouped[entity] for entity in ordered}


def _events(described: Mapping[str, Any], bounded_context: str) -> list[dict[str, Any]]:
    """The events of a context: who records each, who handles it, whether it leaves the process."""
    return [
        {
            "event": _event(wire),
            "wire": wire,
            "purpose": event.get("purpose"),
            "emitted_by": list(event.get("recorded_by") or ())
            + [_local(one, bounded_context) for one in event.get("recorded_in") or ()],
            "handled_by": [one["use_case"] for one in event.get("handled_by") or ()],
            "published": bool(event.get("deliverable")),
        }
        for wire, event in described["events"].items()
    ]


def _integrations(architecture: Mapping[str, Any], bounded_context: str) -> dict[str, Any]:
    """The contexts it calls, with the use cases that do, and those calling it, with the Commands
    it receives."""
    return {
        "outgoing": [
            {
                "to": one["to"],
                "by": one["by"],
                "receives": list(one.get("receives") or ()),
                "use_cases": [_local(name, bounded_context) for name in one["use_cases"]],
            }
            for one in architecture["integrations"]
            if one["from"] == bounded_context
        ],
        "incoming": [
            {
                "from": one["from"],
                "by": one["by"],
                "receives": [
                    _local(name, bounded_context) for name in one.get("receives") or ()
                ],
            }
            for one in architecture["integrations"]
            if one["to"] == bounded_context
        ],
    }


def _rules_within(
    architecture: Mapping[str, Any], bounded_context: str
) -> list[dict[str, Any]]:
    """The record rules that hold only inside some Commands, when the entity or one of those
    Commands is of `bounded_context` — each with the context that owns its entity."""
    use_cases = architecture["contexts"][bounded_context]["use_cases"]
    return [
        {
            "entity": name,
            "context": entity.get("context", home),
            **_rule(rule, bounded_context),
            "only_inside": [
                _local(command, bounded_context)
                for command in rule["within"]
                if home == bounded_context or command in use_cases
            ],
        }
        for home, other in sorted(architecture["contexts"].items())
        for name, entity in sorted(other["entities"].items())
        for rule in entity.get("record_rules", ())
        if any(
            home == bounded_context or one in use_cases for one in rule.get("within") or ()
        )
    ]


def _access(written: Mapping[str, Mapping[str, Any]], bounded_context: str) -> dict[str, Any]:
    """Who may call the use cases a context wrote: the gates by kind, those open to anyone, those
    asking for a permission, those running as the system."""
    gates = Counter(one["access_kind"] for one in written.values() if "access_kind" in one)
    return {
        "permission_checks": dict(sorted(gates.items())),
        "open_to_anyone": sorted(
            _local(identity, bounded_context)
            for identity, one in written.items()
            if one.get("access_kind") == "open"
        ),
        "requires_permission": {
            _local(identity, bounded_context): str(one["access"])
            for identity, one in sorted(written.items())
            if one.get("access_kind") == "requires"
        },
        "as_system": sorted(
            _local(identity, bounded_context)
            for identity, one in written.items()
            if one.get("as_system")
        ),
    }


def _surface(
    written: Mapping[str, Mapping[str, Any]], bounded_context: str
) -> dict[str, Any] | None:
    """How many use cases a gateway serves, and the internal ones — an event handler is never
    called from outside, so it is none —; `None` when no gateway was given."""
    judged = {identity: one for identity, one in written.items() if "exposed" in one}
    if not judged:
        return None
    return {
        "exposed": sum(1 for one in judged.values() if one["exposed"]),
        "internal": sorted(
            _local(identity, bounded_context)
            for identity, one in judged.items()
            if not one["exposed"] and one["kind"] != "event_handler"
        ),
    }


def _bounded_context_view(
    architecture: Mapping[str, Any], bounded_context: str
) -> dict[str, Any]:
    """One bounded context by priority.

    1. Domain: its entities, its event tables, and the entities of others it serves.
    2. Use cases, under the entity each serves; an interaction as one entry.
    3. Events: who records each, who handles it, whether it leaves the process.
    4. Integrations: the contexts it calls and those calling it, with the Commands received.
    5. Access: the gates by kind, the open use cases, those running as the system, the
       `within` Commands.
    6. Surface: how many use cases a gateway serves, the internal ones.
    7. Health: its dispersion and the problems that name it.
    Final: the view.
    """
    described = architecture["contexts"][bounded_context]
    use_cases: Mapping[str, Mapping[str, Any]] = described["use_cases"]
    written = {identity: one for identity, one in use_cases.items() if not is_generated(one)}
    domain = _domain(architecture, bounded_context)
    events = _events(described, bounded_context)
    integrations = _integrations(architecture, bounded_context)
    complexity = (
        architecture.get("complexity", {}).get("by_context", {}).get(bounded_context, {})
    )
    problems = [
        one for one in architecture.get("problems", ()) if _concerns(one, bounded_context)
    ]
    return {
        "level": "context",
        "context": bounded_context,
        "version": architecture.get("version"),
        "overview": {
            "entities": len(domain["entities"]),
            "use_cases": _counted(Counter(one["kind"] for one in written.values())),
            "generated_operations": len(use_cases) - len(written),
            "events": len(events),
            "calls": sorted({one["to"] for one in integrations["outgoing"]}),
            "called_by": sorted({one["from"] for one in integrations["incoming"]}),
            "dispersion": complexity.get("dispersion"),
            "problems": len(problems),
        },
        "domain": domain,
        "use_cases": _by_entity(use_cases, bounded_context),
        "events": events,
        "integrations": integrations,
        "access": {
            **_access(written, bounded_context),
            "row_access_only_inside": _rules_within(architecture, bounded_context),
        },
        "surface": _surface(written, bounded_context),
        "health": {
            "dispersion": complexity.get("dispersion"),
            "widest": complexity.get("widest"),
            "effective": complexity.get("effective", {}),
            "problems": problems,
        },
    }


def _composition_view(architecture: Mapping[str, Any]) -> dict[str, Any]:
    """The whole composition by priority: each context in one row — its entities, use cases by
    kind, events, whom it calls and who calls it, its dispersion and problems —, then how the
    contexts meet, the events, access, surface and the health of the whole."""
    summary = architecture.get("summary", {})
    complexity = architecture.get("complexity", {})
    rows = []
    for bounded_context, described in architecture["contexts"].items():
        written = [one for one in described["use_cases"].values() if not is_generated(one)]
        rows.append(
            {
                "context": bounded_context,
                "entities": sorted(
                    name
                    for name, entity in described["entities"].items()
                    if not entity.get("foreign") and not entity.get("event_log")
                ),
                "use_cases": _counted(Counter(one["kind"] for one in written)),
                "events": len(described["events"]),
                "calls": sorted(
                    {
                        one["to"]
                        for one in architecture["integrations"]
                        if one["from"] == bounded_context
                    }
                ),
                "called_by": sorted(
                    {
                        one["from"]
                        for one in architecture["integrations"]
                        if one["to"] == bounded_context
                    }
                ),
                "dispersion": complexity.get("by_context", {})
                .get(bounded_context, {})
                .get("dispersion"),
                "problems": sum(
                    1
                    for one in architecture.get("problems", ())
                    if _concerns(one, bounded_context)
                ),
            }
        )
    events = summary.get("events", {})
    return {
        "level": "composition",
        "version": architecture.get("version"),
        "contexts": rows,
        "integrations": [
            {
                "from": one["from"],
                "to": one["to"],
                "by": one["by"],
                "receives": list(one.get("receives") or ()),
                "use_cases": len(one["use_cases"]),
            }
            for one in architecture["integrations"]
        ],
        "events": {
            "total": events.get("total", 0),
            "published": events.get("deliverable", 0),
            "without_handler": len(events.get("without_handler", ())),
        },
        "use_cases": {
            key: summary.get("use_cases", {}).get(key)
            for key in ("total", "by_kind", "generated", "untagged_use_cases")
        },
        "permission_checks": summary.get("access", {}),
        "data_access": {
            "row_access_rules": summary.get("data_rules", {}).get("record_rules", 0),
            "field_access_rules": summary.get("data_rules", {}).get("field_rules", 0),
            "as_system": summary.get("data_rules", {}).get("as_system", 0),
            "row_access_only_inside": list(
                summary.get("data_rules", {}).get("within_commands") or ()
            ),
        },
        "surface": summary.get("exposure"),
        "health": {
            "dispersion": complexity.get("dispersion"),
            "widest": complexity.get("widest"),
            "problems": len(architecture.get("problems", ())),
            "outside_any_context": [
                one
                for one in architecture.get("problems", ())
                if not any(
                    _concerns(one, bounded_context)
                    for bounded_context in architecture["contexts"]
                )
            ],
        },
    }


def architecture_view(
    architecture: Mapping[str, Any], bounded_context: str | None = None
) -> dict[str, Any]:
    """The map (`architecture_of`) read by priority: the whole composition, or `bounded_context` alone
    — domain, use cases, events, integrations, access, surface, health, in that order.

        architecture_view(architecture_of(registry.all()))              the composition
        architecture_view(architecture_of(registry.all()), "billing")   one context
    """
    if bounded_context is None:
        return _composition_view(architecture)
    if bounded_context not in architecture["contexts"]:
        raise exceptions.ProgrammingError(
            f"the map has no bounded context {bounded_context!r}: it has "
            f"{', '.join(sorted(architecture['contexts']))}"
        )
    return _bounded_context_view(architecture, bounded_context)


def _cell(value: Any) -> str:
    """A value as one Markdown table cell: lists joined, pipes and line breaks escaped."""
    if value is None or value == [] or value == {}:
        return "—"
    if isinstance(value, bool):
        return "✓" if value else ""
    if isinstance(value, Mapping):
        value = ", ".join(f"{count} {kind}" for kind, count in value.items())
    elif isinstance(value, (list, tuple)):
        value = ", ".join(str(one) for one in value)
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    return [
        "| " + " | ".join(headers) + " |",
        "|" + "---|" * len(headers),
        *("| " + " | ".join(_cell(one) for one in row) + " |" for row in rows),
    ]


HOW = {
    "bus": "calls",
    "active_record": "reads the records of",
    "event": "handles the events of",
}
"""How one context reaches another, as a sentence says it."""

CHECKS = {
    "requires": "need a permission",
    "authenticated": "need a signed-in caller",
    "open": "open to anyone",
}
"""What each kind of permission check asks of a caller."""

GLOSSARY = [
    (
        "Entity",
        "a business object with its own identity and lifecycle (an aggregate root when "
        "others hang from it); its use cases change it.",
    ),
    ("feature", "a use case: one Command in, one business action — the rule lives here."),
    (
        "app_service",
        "a use case that orchestrates others (calls several Features), no rule of its own.",
    ),
    (
        "interaction",
        "a use case a client drives over several calls (a screen, a wizard), with state "
        "between them; each operation is one call.",
    ),
    (
        "record_operations",
        "reading or editing one aggregate through the framework (get, list, edit, history, "
        "import): little or no code of its own.",
    ),
    ("event_handler", "a use case that runs when an event is emitted."),
    (
        "Active Record",
        "the entity reads and saves itself (`Payment.get(…)`, `payment.save()`).",
    ),
    (
        "Emits",
        "the domain events the entity or use case may record — every branch counted (an "
        "`if` that picks one of two events lists both), the ones its entities' methods record "
        "included, and an entity's `change_event` wherever it is saved — an overestimate: "
        "a first save, and a save that changes nothing tracked, record none.",
    ),
    (
        "Reads / writes",
        "the entities a use case reads or saves — through a repository, Active Record, a "
        "relation (`payment.installments`), or the framework itself for a get, a list, an "
        "edit or a conversation.",
    ),
    (
        "Published",
        "the event leaves its context (an outbox delivers it); otherwise it stays a local log.",
    ),
    (
        "Permission",
        "who may call a use case: a named permission, any signed-in caller, or anyone (open).",
    ),
    (
        "Row access",
        "which records a caller reads and writes (record rules): «granted by» a permission, "
        "or held by every caller; «only inside» a use case means it exists there alone.",
    ),
    ("Field access", "which fields a caller reads or changes (field rules)."),
    (
        "As system",
        "the use case reads or writes past row and field access, on purpose; each one is a "
        "place to review by hand, so fewer is safer.",
    ),
    (
        "Writes itself",
        "an interaction operation saves through what it holds, in its own unit of work, "
        "instead of calling a Feature — right for a write only that process makes; a write "
        "other use cases also make belongs in one Feature they all call.",
    ),
    (
        "Framework-generated",
        "operations the framework wrote (read, list, heartbeat…): no code to review.",
    ),
    (
        "Dispersion",
        "how many different patterns answer the same design question (how a use case is "
        "built, how access is checked…): for each question, the effective number of patterns "
        "minus one, added up — 0 when every question has one pattern; lower is more uniform. "
        "A context's page measures its own use cases, the composition's all of them pooled, "
        "so the two are different numbers. «The most varied question» is the one with the "
        "most patterns.",
    ),
]
"""The terms a page uses, each in one line — the same words in the JSON keys."""


def _permission(access: str | None, kind: str | None = None) -> str:
    """A use case's permission as a reader says it."""
    if access in (None, "open") or kind == "open":
        return "open (anyone)"
    if kind == "authenticated":
        return "signed in"
    return str(access)


def _row_access(rule: Mapping[str, Any]) -> str:
    """`«their own» granted by billing.customer — `billing/infrastructure/access.py:12``."""
    said = f"«{rule['rule']}»" if rule.get("rule") else "a rule"
    said += (
        f" granted by {rule['granted_by']}" if rule.get("granted_by") else ", every caller"
    )
    if rule.get("only_inside"):
        said += f", only inside {', '.join(rule['only_inside'])}"
    return said + (f" — `{rule['declared_at']}`" if rule.get("declared_at") else "")


def _field_line(one: Mapping[str, Any]) -> str:
    said = f"`{one['field']}`"
    if one["read"]:
        said += f" read with {' or '.join(one['read'])}"
    if one["change"]:
        said += f"; changed with {' or '.join(one['change'])}"
    if one["declared_at"]:
        said += f" — `{', '.join(one['declared_at'])}`"
    return said


def _facts(one: Mapping[str, Any]) -> str:
    """` · reads Installment · writes Payment · calls … · emits … · as system`: what a use case
    or an operation does, the empty facts left out."""
    said = ""
    for label, key in (("reads", "reads"), ("writes", "writes"), ("calls", "calls")):
        if one.get(key):
            said += f" · {label} {', '.join(one[key])}"
    if one.get("emits"):
        said += f" · emits {', '.join(one['emits'])}"
    return said + (" · **as system**" if one.get("as_system") else "")


def _glossary() -> list[str]:
    return [
        "",
        "---",
        "",
        "**Terms**",
        "",
        *(f"- **{term}**: {said}" for term, said in GLOSSARY),
    ]


def _overview_lines(view: Mapping[str, Any]) -> list[str]:
    """The title of the page and what the context amounts to."""
    overview = view["overview"]
    return [
        f"# {view['context']}",
        "",
        f"**{overview['entities']} entities · use cases: {_cell(overview['use_cases'])} · "
        f"{overview['events']} events · {overview['generated_operations']} "
        "framework-generated operations**  ",
        f"Calls {_cell(overview['calls'])} · called by {_cell(overview['called_by'])} · "
        f"dispersion {overview['dispersion']} · {overview['problems']} problems "
        "(terms at the end of the page)",
        "",
    ]


def _entity_lines(entity: Mapping[str, Any]) -> list[str]:
    """One entity: what it is, its fields, who reads and writes it, the use cases it has."""
    lines = [
        f"### {entity['entity']}{' · Active Record' if entity['active_record'] else ''}"
        f" — `{entity['location']}`",
        "",
        entity["purpose"] or "_No docstring: what it is is not written down._",
        "",
    ]
    if entity["mixins"]:
        lines += [f"Built from: {_cell(entity['mixins'])}", ""]
    if entity["fields"]:
        lines += [f"- `{name}`: {said}" for name, said in entity["fields"].items()]
        lines.append("")
    elsewhere = entity["use_cases_told_elsewhere"]
    return [
        *lines,
        f"- **Emits**: {_cell(entity['emits'])}",
        "- **Row access**:" + ("" if entity["row_access"] else " —"),
        *(f"  - {_row_access(one)}" for one in entity["row_access"]),
        "- **Field access**:" + ("" if entity["field_access"] else " —"),
        *(f"  - {_field_line(one)}" for one in entity["field_access"]),
        f"- **Lifecycle hooks**: {_cell(entity['lifecycle_hooks'])}",
        f"- **Written by**: {_cell(entity['written_by'])}",
        "- **Use cases tagged with it**: "
        + (_cell(entity["use_cases"]) if entity["use_cases"] else "**none**")
        + (
            f" — listed under another entity in section 2: {', '.join(elsewhere)}"
            if elsewhere
            else ""
        ),
        "",
    ]


def _domain_lines(domain: Mapping[str, Any]) -> list[str]:
    """Section 1: the entities, the tables of events, and the entities of others it touches."""
    lines = ["## 1. Domain", ""]
    for entity in domain["entities"]:
        lines += _entity_lines(entity)
    if domain["event_logs"]:
        lines += [f"Event tables: {_cell(domain['event_logs'])}", ""]
    if domain["foreign"]:
        lines += ["Other contexts' entities its use cases touch:", ""]
        lines += [
            f"- {one['entity']} ({one['context']}, {one['use_cases']} use cases)"
            + (
                f"; row access here: {'; '.join(_row_access(rule) for rule in one['row_access'])}"
                if one["row_access"]
                else ""
            )
            for one in domain["foreign"]
        ]
        lines.append("")
    return lines


def _interaction_lines(one: Mapping[str, Any]) -> list[str]:
    """An interaction with the operations it declares, and those the framework adds to it."""
    flagged = (
        f" · writes itself: {', '.join(one['writes_itself'])}" if one["writes_itself"] else ""
    )
    generated_access = one["generated_access"]
    return [
        f"**{one['use_case']}** — interaction{'' if one['tagged'] else ', no entity tagged'}"
        f"{flagged} — `{one['location']}`",
        "",
        *(
            f"- `{operation['operation']}` "
            f"({_permission(operation['access'], operation['access_kind'])}): "
            f"{operation['purpose'] or '_no purpose written_'}{_facts(operation)}"
            + (f" · `{operation['location']}`" if operation["location"] else "")
            for operation in one["operations"]
        ),
        f"- framework-generated: {_cell(one['generated_operations'])}"
        + (f" ({', '.join(generated_access)})" if generated_access else ""),
        "",
    ]


def _use_case_lines(use_cases_by_entity: Mapping[str, list[Mapping[str, Any]]]) -> list[str]:
    """Section 2: under each entity, a table of its use cases and then its interactions."""
    lines = ["## 2. Use cases, by the entity they serve", ""]
    for entity, use_cases in use_cases_by_entity.items():
        lines += [f"### {entity}", ""]
        plain = [one for one in use_cases if one["kind"] != "interaction"]
        if plain:
            lines += _table(
                ["Use case", "Kind", "Purpose", "Permission", "Does", "Source"],
                [
                    [
                        one["use_case"] + ("" if one["tagged"] else " _(no entity tagged)_"),
                        one["kind"],
                        one["purpose"],
                        _permission(one["access"], one["access_kind"]),
                        _facts(one).removeprefix(" · ") or None,
                        f"`{one['location']}`" if one["location"] else None,
                    ]
                    for one in plain
                ],
            )
            lines.append("")
        for one in use_cases:
            if one["kind"] == "interaction":
                lines += _interaction_lines(one)
    return lines


def _event_lines(events: list[Mapping[str, Any]]) -> list[str]:
    """Section 3: every event, who records it, who hears it and whether it leaves."""
    return [
        "## 3. Events",
        "",
        *_table(
            ["Event", "Emitted by", "Handled by", "Published", "Purpose"],
            [
                [
                    one["event"],
                    one["emitted_by"],
                    one["handled_by"] or "**nobody**",
                    "yes" if one["published"] else "no — a local log",
                    one["purpose"],
                ]
                for one in events
            ],
        ),
    ]


def _integration_lines(integrations: Mapping[str, list[Mapping[str, Any]]]) -> list[str]:
    """Section 4: the contexts it calls and those that call it."""
    outgoing = [
        f"- → {HOW.get(one['by'], one['by'])} **{one['to']}**: "
        f"{_cell([name.removeprefix(one['to'] + '.') for name in one['receives']])} "
        f"(from {', '.join(one['use_cases'])})"
        for one in integrations["outgoing"]
    ]
    incoming = [
        f"- ← **{one['from']}** {HOW.get(one['by'], one['by'])} it: {_cell(one['receives'])}"
        for one in integrations["incoming"]
    ]
    return ["", "## 4. Integrations", "", *(outgoing + incoming or ["- none"])]


def _access_lines(access: Mapping[str, Any], bounded_context: str) -> list[str]:
    """Section 5: what is checked, what is open, and what runs past every rule."""
    checks = access["permission_checks"]
    inside = access["row_access_only_inside"]
    return [
        "",
        "## 5. Who may do what",
        "",
        "- Permission checks: "
        + (
            ", ".join(f"{count} {CHECKS.get(kind, kind)}" for kind, count in checks.items())
            or "—"
        ),
        f"- Open to anyone: {_cell(access['open_to_anyone'])}",
        "- Need a permission:",
        *(f"  - `{name}`: {gate}" for name, gate in access["requires_permission"].items()),
        f"- As system (past row and field access): {_cell(access['as_system'])}",
        "- Row access that holds only inside some use cases:" + ("" if inside else " —"),
        *(
            f"  - on {one['entity']}"
            + ("" if one["context"] == bounded_context else f" ({one['context']})")
            + f": {_row_access(one)}"
            for one in inside
        ),
    ]


def _surface_lines(surface: Mapping[str, Any] | None) -> list[str]:
    """Section 6: what a gateway reaches and what stays inside — nothing without a gateway."""
    if surface is None:
        return []
    return [
        "",
        "## 6. Surface",
        "",
        f"- {surface['exposed']} reached by a gateway; internal: {_cell(surface['internal'])}",
    ]


def _health_lines(health: Mapping[str, Any]) -> list[str]:
    """Section 7: how many ways one question is answered, and every problem found."""
    return [
        "",
        "## 7. Health",
        "",
        f"Dispersion {health['dispersion']} — the most varied question: {health['widest']}",
        "",
        *(f"- {one}" for one in health["problems"]),
    ]


def _markdown_bounded_context(view: Mapping[str, Any]) -> str:
    """The page of one context, a section after another, and the terms at its end."""
    lines = [
        *_overview_lines(view),
        *_domain_lines(view["domain"]),
        *_use_case_lines(view["use_cases"]),
        *_event_lines(view["events"]),
        *_integration_lines(view["integrations"]),
        *_access_lines(view["access"], view["context"]),
        *_surface_lines(view["surface"]),
        *_health_lines(view["health"]),
        *_glossary(),
    ]
    return "\n".join(lines).rstrip() + "\n"


def _node(bounded_context: str, ids: Mapping[str, str]) -> str:
    """A context as a Mermaid node: its own identifier — `c0`, `c1`…, never two contexts one —,
    labelled with its name."""
    return f'{ids[bounded_context]}["{bounded_context}"]'


def _markdown_composition(view: Mapping[str, Any]) -> str:
    lines = ["# Architecture", "", "## 1. Bounded contexts", ""]
    lines += _table(
        [
            "Context",
            "Entities",
            "Use cases",
            "Events",
            "Calls",
            "Called by",
            "Dispersion",
            "Problems",
        ],
        [
            [
                f"**{one['context']}**",
                one["entities"],
                one["use_cases"],
                one["events"],
                one["calls"],
                one["called_by"],
                one["dispersion"],
                one["problems"],
            ]
            for one in view["contexts"]
        ],
    )
    lines += ["", "## 2. Integrations", "", "```mermaid", "flowchart LR"]
    named = [one["context"] for one in view["contexts"]] + [
        end for one in view["integrations"] for end in (one["from"], one["to"])
    ]
    ids = {
        bounded_context: f"c{at}" for at, bounded_context in enumerate(dict.fromkeys(named))
    }
    lines += [
        f'  {_node(one["from"], ids)} -->|{HOW.get(one["by"], one["by"])}| '
        f'{_node(one["to"], ids)}'
        for one in view["integrations"]
    ]
    lines += ["```", ""]
    lines += [
        f"- {one['from']} {HOW.get(one['by'], one['by'])} {one['to']}: "
        f"{_cell(one['receives'])}"
        for one in view["integrations"]
    ] or ["- none"]
    events, use_cases, health = view["events"], view["use_cases"], view["health"]
    data = view["data_access"]
    lines += [
        "",
        "## 3. Use cases and events",
        "",
        f"- {use_cases['total']} use cases written ({_cell(use_cases['by_kind'])}), "
        f"{use_cases['generated']} framework-generated",
        f"- No entity tagged: {_cell(use_cases['untagged_use_cases'])}",
        f"- {events['total']} events: {events['published']} published, "
        f"{events['without_handler']} that nobody handles",
        "",
        "## 4. Who may do what",
        "",
        "- Permission checks: "
        + (
            ", ".join(
                f"{count} {CHECKS.get(kind, kind)}"
                for kind, count in view["permission_checks"].items()
            )
            or "—"
        ),
        f"- {data['row_access_rules']} row access rules, {data['field_access_rules']} "
        f"field access rules, {data['as_system']} use cases as system",
        f"- Row access that holds only inside: {_cell(data['row_access_only_inside'])}",
        "",
        "## 5. Health",
        "",
        f"Dispersion {health['dispersion']} — the most varied question: {health['widest']}; "
        f"{health['problems']} problems — each context's page lists its own.",
        *(f"- {one}" for one in health["outside_any_context"]),
        *_glossary(),
    ]
    return "\n".join(lines).rstrip() + "\n"


def architecture_markdown(view: Mapping[str, Any]) -> str:
    """A view (`architecture_view`) as a Markdown page: tables a person scans, the integrations
    drawn as a Mermaid graph — the same facts, in the same order, as the JSON an agent reads.
    """
    if view.get("level") == "context":
        return _markdown_bounded_context(view)
    return _markdown_composition(view)
