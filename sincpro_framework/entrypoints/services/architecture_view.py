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

"""The order use case kinds are told in, most hand-written first."""
KINDS = ("feature", "app_service", "interaction", "record_operations", "event_handler")
"""Where a use case tagged with no entity is grouped."""
UNTAGGED = "(no entity)"


def _local(identity: str, context: str) -> str:
    """`CommandIssueInvoice` of `billing.CommandIssueInvoice` seen from `billing`; another
    context's identity stays whole."""
    prefix = f"{context}."
    return identity[len(prefix) :] if identity.startswith(prefix) else identity


def _event(wire: str) -> str:
    """`issued` of `billing.invoice.v1.issued` — how a fact reads inside its context."""
    return wire.rsplit(".", 1)[-1]


def _concerns(problem: str, context: str) -> bool:
    """Whether `problem` names `context` — as a whole word, never inside another context's
    name (`pay` in `payments`)."""
    return re.search(rf"(?<![\w.-]){re.escape(context)}(?![\w-])", problem) is not None


def _counted(kinds: Counter[str]) -> dict[str, int]:
    return {kind: kinds[kind] for kind in KINDS if kinds[kind]}


def _generated(use_case: Mapping[str, Any]) -> bool:
    return bool(use_case.get("operation", {}).get("generated"))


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
    both = [one for one in written if one in tagged]
    return (both or tagged or written or [UNTAGGED])[0]


def _rule(rule: Mapping[str, Any], context: str) -> str:
    said = rule.get("name") or "rule"
    if rule.get("granted_by") and rule["granted_by"] not in said:
        said += f" — {rule['granted_by']}"
    if rule.get("within"):
        said += f" (within {', '.join(_local(one, context) for one in rule['within'])})"
    return said


def _field(described: Mapping[str, Any]) -> str:
    """`str — What the customer reads. (from Reviewed)`: a field's type, its docstring when it
    has one, and the application's mixin that declares it."""
    said = str(described["type"])
    if described.get("purpose"):
        said += f" — {described['purpose']}"
    if described.get("declared_in"):
        said += f" (from {described['declared_in']})"
    return said


def _use_case(identity: str, use_case: Mapping[str, Any], context: str) -> dict[str, Any]:
    return {
        "use_case": _local(identity, context),
        "kind": use_case["kind"],
        "purpose": use_case.get("purpose"),
        "entities": list(use_case.get("entities") or ()),
        "tagged": bool(use_case.get("entities")),
        "access": use_case.get("access"),
        "as_system": bool(use_case.get("as_system")),
        "reads": sorted({one["entity"] for one in use_case.get("models") or ()}),
        "writes": _written(use_case),
        "calls": [_local(one["command"], context) for one in use_case.get("calls") or ()],
        "records": [_event(one) for one in use_case.get("records") or ()],
        "route": _route(use_case),
        "location": use_case.get("location"),
    }


def _representative(operations: list[tuple[str, Mapping[str, Any]]]) -> Mapping[str, Any]:
    """The operation an interaction is told by — grouped under its entity, described by its
    purpose and tags: its written `start`, else its first written operation, else its first.
    """
    written = [one for _, one in operations if not _generated(one)]
    return next(
        (one for one in written if one.get("operation", {}).get("kind") == "start"),
        written[0] if written else operations[0][1],
    )


def _interaction(
    name: str, operations: list[tuple[str, Mapping[str, Any]]], context: str
) -> dict[str, Any]:
    """An interaction as one use case: what its operations do — each written one with who may
    call it, what it reads, writes, calls and records, and where its method is —, the operations
    the framework generated and who may call them, and which write without handing the write to
    a Feature."""
    written = [(identity, one) for identity, one in operations if not _generated(one)]
    generated = [one for _, one in operations if _generated(one)]
    start = _representative(operations)
    told = [
        {
            "operation": one.get("operation", {}).get("member"),
            "use_case": _local(identity, context),
            "purpose": one.get("purpose"),
            "access": one.get("access"),
            "reads": sorted({model["entity"] for model in one.get("models") or ()}),
            "writes": _written(one),
            "calls": [_local(call["command"], context) for call in one.get("calls") or ()],
            "records": [_event(event) for event in one.get("records") or ()],
            "as_system": bool(one.get("as_system")),
            "writes_without_feature": bool(one.get("writes"))
            and not one.get("delegates_to_feature"),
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
        "writes_without_feature": [
            one["operation"] for one in told if one["writes_without_feature"]
        ],
        "route": _route(start),
        "location": next((one.get("location") for one in generated), start.get("location")),
    }


def _context_view(architecture: Mapping[str, Any], context: str) -> dict[str, Any]:
    """One bounded context by priority.

    1. Domain: its entities — fields, Active Record, the events each records, rules, hooks and
       how many use cases of each kind serve it —, its event tables apart, and the entities of
       other contexts its use cases are tagged with.
    2. Use cases, under the entity each serves; an interaction as one entry.
    3. Events: who records each, who handles it, whether it leaves the process.
    4. Integrations: the contexts it calls and those calling it, with the Commands received.
    5. Access: the gates by kind, the open use cases, those running as the system, the
       `within` Commands.
    6. Surface: how many use cases a gateway serves, the internal ones.
    7. Health: its dispersion and the problems that name it.
    Final: the view.
    """
    described = architecture["contexts"][context]
    use_cases: Mapping[str, Mapping[str, Any]] = described["use_cases"]
    kinds_by_entity: dict[str, Counter[str]] = {}
    for one in use_cases.values():
        if not _generated(one):
            for entity in one.get("entities") or ():
                kinds_by_entity.setdefault(entity, Counter())[one["kind"]] += 1
    own = {
        name: entity
        for name, entity in described["entities"].items()
        if not entity.get("foreign") and not entity.get("event_log")
    }
    domain = {
        "entities": [
            {
                "entity": name,
                "purpose": entity.get("purpose"),
                "active_record": entity.get("active_record", False),
                "mixins": list(entity.get("mixins") or ()),
                "fields": {
                    field: _field(one) for field, one in (entity.get("fields") or {}).items()
                },
                "records": [_event(one) for one in entity.get("records") or ()],
                "record_rules": [
                    _rule(one, context) for one in entity.get("record_rules", ())
                ],
                "field_rules": sorted(entity.get("field_rules") or {}),
                "hooks": list(entity.get("hooks") or ()),
                "use_cases": _counted(kinds_by_entity.get(name, Counter())),
                "location": entity.get("location"),
            }
            for name, entity in sorted(own.items())
        ],
        "event_logs": sorted(
            name for name, entity in described["entities"].items() if entity.get("event_log")
        ),
        "foreign": [
            {
                "entity": name,
                "context": entity["context"],
                "use_cases": len(entity.get("use_cases") or ()),
                "record_rules": [
                    _rule(one, context) for one in entity.get("record_rules", ())
                ],
            }
            for name, entity in sorted(described["entities"].items())
            if entity.get("foreign")
            and (entity.get("use_cases") or entity.get("record_rules"))
        ],
    }
    grouped: dict[str, list[dict[str, Any]]] = {}
    interactions: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for identity, one in use_cases.items():
        if one["kind"] == "interaction":
            interactions.setdefault(one.get("interaction") or identity, []).append(
                (identity, one)
            )
        elif not _generated(one):
            grouped.setdefault(_home(one), []).append(_use_case(identity, one, context))
    for name, operations in sorted(interactions.items()):
        grouped.setdefault(_home(_representative(operations)), []).append(
            _interaction(name, operations, context)
        )
    ordered = sorted(grouped, key=lambda entity: (entity == UNTAGGED, entity))
    events = [
        {
            "event": _event(wire),
            "wire": wire,
            "purpose": event.get("purpose"),
            "recorded_by": list(event.get("recorded_by") or ()),
            "recorded_in": [_local(one, context) for one in event.get("recorded_in") or ()],
            "handled_by": [one["use_case"] for one in event.get("handled_by") or ()],
            "deliverable": bool(event.get("deliverable")),
        }
        for wire, event in described["events"].items()
    ]
    outgoing = [one for one in architecture["integrations"] if one["from"] == context]
    incoming = [one for one in architecture["integrations"] if one["to"] == context]
    written = {identity: one for identity, one in use_cases.items() if not _generated(one)}
    complexity = architecture.get("complexity", {}).get("by_context", {}).get(context, {})
    problems = [one for one in architecture.get("problems", ()) if _concerns(one, context)]
    within = sorted(
        {
            _local(command, context)
            for entity in own.values()
            for rule in entity.get("record_rules", ())
            for command in rule.get("within", ())
        }
    )
    exposed = [one for one in written.values() if "exposed" in one]
    return {
        "level": "context",
        "context": context,
        "version": architecture.get("version"),
        "overview": {
            "entities": len(own),
            "use_cases": _counted(Counter(one["kind"] for one in written.values())),
            "generated_operations": len(use_cases) - len(written),
            "events": len(events),
            "calls": sorted({one["to"] for one in outgoing}),
            "called_by": sorted({one["from"] for one in incoming}),
            "dispersion": complexity.get("dispersion"),
            "problems": len(problems),
        },
        "domain": domain,
        "use_cases": {entity: grouped[entity] for entity in ordered},
        "events": events,
        "integrations": {
            "outgoing": [
                {
                    "to": one["to"],
                    "by": one["by"],
                    "receives": list(one.get("receives") or ()),
                    "use_cases": [_local(name, context) for name in one["use_cases"]],
                }
                for one in outgoing
            ],
            "incoming": [
                {
                    "from": one["from"],
                    "by": one["by"],
                    "receives": [_local(name, context) for name in one.get("receives") or ()],
                }
                for one in incoming
            ],
        },
        "access": {
            "by_kind": dict(
                sorted(
                    Counter(
                        one["access_kind"] for one in written.values() if "access_kind" in one
                    ).items()
                )
            ),
            "open": sorted(
                _local(identity, context)
                for identity, one in written.items()
                if one.get("access_kind") == "open"
            ),
            "requires": {
                _local(identity, context): str(one["access"])
                for identity, one in sorted(written.items())
                if one.get("access_kind") == "requires"
            },
            "as_system": sorted(
                _local(identity, context)
                for identity, one in written.items()
                if one.get("as_system")
            ),
            "within": within,
        },
        "surface": (
            {
                "exposed": sum(1 for one in exposed if one["exposed"]),
                "internal": sorted(
                    _local(identity, context)
                    for identity, one in written.items()
                    if "exposed" in one
                    and not one["exposed"]
                    and one["kind"] != "event_handler"
                ),
            }
            if exposed
            else None
        ),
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
    for context, described in architecture["contexts"].items():
        written = [one for one in described["use_cases"].values() if not _generated(one)]
        rows.append(
            {
                "context": context,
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
                        if one["from"] == context
                    }
                ),
                "called_by": sorted(
                    {
                        one["from"]
                        for one in architecture["integrations"]
                        if one["to"] == context
                    }
                ),
                "dispersion": complexity.get("by_context", {})
                .get(context, {})
                .get("dispersion"),
                "problems": sum(
                    1 for one in architecture.get("problems", ()) if _concerns(one, context)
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
            "deliverable": events.get("deliverable", 0),
            "without_handler": len(events.get("without_handler", ())),
        },
        "use_cases": {
            key: summary.get("use_cases", {}).get(key)
            for key in ("total", "by_kind", "generated", "untagged_use_cases")
        },
        "access": summary.get("access", {}),
        "data_rules": summary.get("data_rules", {}),
        "surface": summary.get("exposure"),
        "health": {
            "dispersion": complexity.get("dispersion"),
            "widest": complexity.get("widest"),
            "problems": len(architecture.get("problems", ())),
            "outside_any_context": [
                one
                for one in architecture.get("problems", ())
                if not any(_concerns(one, context) for context in architecture["contexts"])
            ],
        },
    }


def architecture_view(
    architecture: Mapping[str, Any], context: str | None = None
) -> dict[str, Any]:
    """The map (`architecture_of`) read by priority: the whole composition, or `context` alone
    — domain, use cases, events, integrations, access, surface, health, in that order.

        architecture_view(architecture_of(registry.all()))              the composition
        architecture_view(architecture_of(registry.all()), "billing")   one context
    """
    if context is None:
        return _composition_view(architecture)
    if context not in architecture["contexts"]:
        raise exceptions.ProgrammingError(
            f"the map has no context {context!r}: it has "
            f"{', '.join(sorted(architecture['contexts']))}"
        )
    return _context_view(architecture, context)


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


def _markdown_context(view: Mapping[str, Any]) -> str:
    overview = view["overview"]
    lines = [
        f"# {view['context']}",
        "",
        f"**{overview['entities']} entities · {_cell(overview['use_cases'])} · "
        f"{overview['events']} events · {overview['generated_operations']} generated "
        "operations**  ",
        f"Calls {_cell(overview['calls'])} · called by {_cell(overview['called_by'])} · "
        f"dispersion {overview['dispersion']} · {overview['problems']} problems",
        "",
        "## 1. Domain",
        "",
    ]
    for entity in view["domain"]["entities"]:
        lines += [
            f"### {entity['entity']}{' (Active Record)' if entity['active_record'] else ''}",
            "",
            entity["purpose"] or "_No docstring._",
            "",
        ]
        if entity["mixins"]:
            lines += [f"Mixins: {_cell(entity['mixins'])}", ""]
        if entity["fields"]:
            lines += [f"- `{name}`: {said}" for name, said in entity["fields"].items()]
            lines.append("")
        lines += [
            f"Records: {_cell(entity['records'])}  ",
            f"Record rules: {_cell(entity['record_rules'])}  ",
            f"Field rules: {_cell(entity['field_rules'])} · hooks: {_cell(entity['hooks'])}  ",
            f"Use cases: {_cell(entity['use_cases']) if entity['use_cases'] else '**none**'}"
            f" · `{entity['location']}`",
            "",
        ]
    if view["domain"]["event_logs"]:
        lines += [f"Event tables: {_cell(view['domain']['event_logs'])}", ""]
    if view["domain"]["foreign"]:
        lines += [
            "Other contexts' entities its use cases concern: "
            + ", ".join(
                f"{one['entity']} ({one['context']}, {one['use_cases']})"
                for one in view["domain"]["foreign"]
            ),
            "",
        ]
    lines += ["## 2. Use cases, by the entity they serve", ""]
    for entity, use_cases in view["use_cases"].items():
        lines += [f"### {entity}", ""]
        plain = [one for one in use_cases if one["kind"] != "interaction"]
        if plain:
            lines += _table(
                [
                    "Use case",
                    "Kind",
                    "Purpose",
                    "Access",
                    "Writes",
                    "Calls",
                    "Records",
                    "Where",
                ],
                [
                    [
                        one["use_case"] + ("" if one["tagged"] else " _(untagged)_"),
                        one["kind"],
                        one["purpose"],
                        f"{one['access'] or '—'}{' · as system' if one['as_system'] else ''}",
                        one["writes"],
                        one["calls"],
                        one["records"],
                        f"`{one['location']}`" if one["location"] else None,
                    ]
                    for one in plain
                ],
            )
            lines.append("")
        for one in use_cases:
            if one["kind"] != "interaction":
                continue
            flagged = (
                f" ⚠ writes without a Feature: {', '.join(one['writes_without_feature'])}"
                if one["writes_without_feature"]
                else ""
            )
            lines += [
                f"**{one['use_case']}** (interaction{'' if one['tagged'] else ', untagged'})"
                f"{flagged} — `{one['location']}`",
                "",
                *(
                    f"- `{op['operation']}` [{op['access'] or 'open'}]: {op['purpose'] or '—'}"
                    + (f" · reads {', '.join(op['reads'])}" if op["reads"] else "")
                    + (f" · writes {', '.join(op['writes'])}" if op["writes"] else "")
                    + (f" · calls {', '.join(op['calls'])}" if op["calls"] else "")
                    + (f" · records {', '.join(op['records'])}" if op["records"] else "")
                    + (" · as system" if op["as_system"] else "")
                    + (f" · `{op['location']}`" if op["location"] else "")
                    for op in one["operations"]
                ),
                f"- generated: {_cell(one['generated_operations'])}"
                + (
                    f" [{', '.join(one['generated_access'])}]"
                    if one["generated_access"]
                    else ""
                ),
                "",
            ]
    lines += ["## 3. Events", ""]
    lines += _table(
        ["Event", "Recorded by", "Handled by", "Deliverable", "Purpose"],
        [
            [
                one["event"],
                one["recorded_by"] + one["recorded_in"],
                one["handled_by"] or "**none**",
                "yes" if one["deliverable"] else "no",
                one["purpose"],
            ]
            for one in view["events"]
        ],
    )
    integrations = view["integrations"]
    lines += ["", "## 4. Integrations", ""]
    lines += [
        f"- → **{one['to']}** by {one['by']}: {_cell(one['receives'])} "
        f"(from {', '.join(one['use_cases'])})"
        for one in integrations["outgoing"]
    ]
    lines += [
        f"- ← **{one['from']}** by {one['by']}: {_cell(one['receives'])}"
        for one in integrations["incoming"]
    ]
    if not integrations["outgoing"] and not integrations["incoming"]:
        lines.append("- none")
    access = view["access"]
    lines += [
        "",
        "## 5. Access and data rules",
        "",
        f"- Gates: {_cell(access['by_kind'])}",
        f"- Open: {_cell(access['open'])}",
        *(f"- `{name}` requires {gate}" for name, gate in access["requires"].items()),
        f"- As the system: {_cell(access['as_system'])}",
        f"- `within` Commands: {_cell(access['within'])}",
    ]
    if view["surface"] is not None:
        lines += [
            "",
            "## 6. Surface",
            "",
            f"- {view['surface']['exposed']} reached by a gateway; internal: "
            f"{_cell(view['surface']['internal'])}",
        ]
    health = view["health"]
    lines += [
        "",
        "## 7. Health",
        "",
        f"Dispersion {health['dispersion']} (widest: {health['widest']})",
        "",
        *(f"- {one}" for one in health["problems"]),
    ]
    return "\n".join(lines).rstrip() + "\n"


def _node(context: str, ids: Mapping[str, str]) -> str:
    """A context as a Mermaid node: its own identifier — `c0`, `c1`…, never two contexts one —,
    labelled with its name."""
    return f'{ids[context]}["{context}"]'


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
    ids = {context: f"c{at}" for at, context in enumerate(dict.fromkeys(named))}
    lines += [
        f'  {_node(one["from"], ids)} -->|{one["by"]}| {_node(one["to"], ids)}'
        for one in view["integrations"]
    ]
    lines += ["```", ""]
    lines += [
        f"- {one['from']} → {one['to']} by {one['by']}: {_cell(one['receives'])}"
        for one in view["integrations"]
    ] or ["- none"]
    events, use_cases, health = view["events"], view["use_cases"], view["health"]
    counted_rules = {
        kind: count for kind, count in view["data_rules"].items() if kind != "within_commands"
    }
    lines += [
        "",
        "## 3. Use cases and events",
        "",
        f"- {use_cases['total']} use cases written ({_cell(use_cases['by_kind'])}), "
        f"{use_cases['generated']} generated",
        f"- Tagged with no entity: {_cell(use_cases['untagged_use_cases'])}",
        f"- {events['total']} events, {events['deliverable']} deliverable, "
        f"{events['without_handler']} with no handler",
        "",
        "## 4. Access and data rules",
        "",
        f"- Gates: {_cell(view['access'])}",
        f"- Data rules: {_cell(counted_rules)}",
        f"- `within` Commands: {_cell(view['data_rules'].get('within_commands'))}",
        "",
        "## 5. Health",
        "",
        f"Dispersion {health['dispersion']} (widest: {health['widest']}), "
        f"{health['problems']} problems — each context's page lists its own.",
        *(f"- {one}" for one in health["outside_any_context"]),
    ]
    return "\n".join(lines).rstrip() + "\n"


def architecture_markdown(view: Mapping[str, Any]) -> str:
    """A view (`architecture_view`) as a Markdown page: tables a person scans, the integrations
    drawn as a Mermaid graph — the same facts, in the same order, as the JSON an agent reads.
    """
    if view.get("level") == "context":
        return _markdown_context(view)
    return _markdown_composition(view)
