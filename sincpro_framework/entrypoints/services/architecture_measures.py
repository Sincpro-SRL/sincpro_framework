"""What the facts of a composition add up to: how many patterns answer each design question, how far
each part strays from one, the counts by category and what will hurt — the numbers of the
architecture map (`architecture.py`), over the facts `architecture_facts.py` read.
"""

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from sincpro_framework.entrypoints.services.architecture_facts import (
    IntegrationKind,
    UseCaseKind,
    is_generated,
)
from sincpro_framework.interactions.entrypoint.problems import (
    find_problems as interaction_problems,
)
from sincpro_framework.plugins.auth.access_control.entrypoint.access_control import (
    AccessControl,
)
from sincpro_framework.plugins.tenancy.entrypoint.tenancy import Tenancy
from sincpro_framework.use_bus import UseFramework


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


def _handlers(use_cases: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each handler class once, with what its written use cases say together — an interaction
    is read per operation, so it writes when any of them writes, hands a write to a Feature
    when any does, and reads what any reads.

        {"AdministerInvoice": {"kind": "interaction", "writes": 2, "delegates_to_feature": False,
                               "as_system": 0, "reads": ["active_record"]}}
    """
    handlers: dict[str, dict[str, Any]] = {}
    for use_case in use_cases:
        if is_generated(use_case):
            continue
        one = handlers.setdefault(
            use_case["handler"],
            {
                "kind": use_case["kind"],
                "writes": 0,
                "delegates_to_feature": False,
                "as_system": 0,
                "reads": set(),
            },
        )
        one["writes"] += use_case["writes"]
        one["delegates_to_feature"] |= bool(use_case.get("delegates_to_feature"))
        one["as_system"] += use_case["as_system"]
        one["reads"] |= set(use_case["reads"])
    for one in handlers.values():
        one["reads"] = sorted(one["reads"])
    return dict(sorted(handlers.items()))


def _pattern(mechanisms: Counter[str]) -> dict[str, Any]:
    used = {name: count for name, count in sorted(mechanisms.items()) if count}
    return {"mechanisms": used, "effective": effective_patterns(used)}


def patterns_of(
    contexts: Mapping[str, Mapping[str, Any]], integrations: list[dict[str, Any]]
) -> dict[str, Any]:
    """Per design question, the mechanisms the composition answers it with and how many it
    really leans on (`effective_patterns`)."""
    kinds: Counter[str] = Counter()
    gates: Counter[str] = Counter()
    reads: Counter[str] = Counter()
    beyond: Counter[str] = Counter()
    materialized: Counter[str] = Counter()
    rules: Counter[str] = Counter()
    events: Counter[str] = Counter()
    for context in contexts.values():
        for handler in _handlers(context["use_cases"].values()).values():
            kinds[handler["kind"]] += 1
            if handler["kind"] == UseCaseKind.INTERACTION:
                delegated = handler["delegates_to_feature"]
                wrote = handler["writes"] > 0
                if delegated or wrote:
                    materialized[
                        (
                            "both"
                            if delegated and wrote
                            else "feature" if delegated else "operation"
                        )
                    ] += 1
            if handler["as_system"]:
                beyond["as_system"] += 1
            if handler["kind"] != UseCaseKind.RECORD_OPERATIONS and handler["reads"]:
                reads["+".join(handler["reads"])] += 1
        for use_case in context["use_cases"].values():
            if "access_kind" in use_case and not is_generated(use_case):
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


def complexity_of(
    contexts: Mapping[str, Mapping[str, Any]],
    integrations: list[dict[str, Any]],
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
            patterns_of({name: context}, [one for one in integrations if one["from"] == name])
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
            if is_generated(use_case) or use_case["kind"] == UseCaseKind.EVENT_HANDLER:
                continue
            (served if use_case["exposed"] else internal).append(identity)
    return {"served": len(served), "internal": sorted(internal)}


def summary_of(
    contexts: Mapping[str, Mapping[str, Any]], integrations: list[dict[str, Any]]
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
    untagged: list[str] = []
    generated = 0
    handler_kinds: dict[str, str] = {}
    for name, context in contexts.items():
        use_cases = context["use_cases"]
        for handler, one in _handlers(use_cases.values()).items():
            handler_kinds[handler] = one["kind"]
            rules["as_system"] += bool(one["as_system"])
        for identity, use_case in use_cases.items():
            if is_generated(use_case):
                generated += 1
                continue
            kinds[use_case["kind"]] += 1
            if "access_kind" in use_case:
                gates[use_case["access_kind"]] += 1
            if not use_case["entities"]:
                untagged.append(identity)
        for entity_name, entity in context["entities"].items():
            if entity.get("foreign"):
                continue
            if entity.get("event_log"):
                entities["event_logs"] += 1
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
            "untagged": len(untagged),
            "untagged_use_cases": sorted(untagged),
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


def problems_of(
    contexts: Mapping[str, Mapping[str, Any]],
    integrations: list[dict[str, Any]],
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
            if is_generated(use_case):
                continue
            for model in use_case["models"]:
                if model["context"] != name:
                    problems.append(
                        f"{identity} reads {model['context']}'s {model['entity']} through "
                        "Active Record: another context's records, outside its bus"
                    )
    return sorted(dict.fromkeys(problems))
