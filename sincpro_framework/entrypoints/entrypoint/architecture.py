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

Made of three parts:

    architecture_facts.py      what each context is made of and how they meet — read off the
                               registries the runtime keeps and off the source, never run
    architecture_measures.py   what those facts add up to: patterns, complexity, counts, problems
    architecture_view.py       the view a person reads, by priority, and its Markdown

Deterministic: everything is ordered by name and nothing depends on memory addresses, so the same
code writes the same bytes; the version is the fingerprint of the content, and two maps diff line
by line between releases.
"""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sincpro_framework import exceptions
from sincpro_framework.entrypoints.entrypoint.architecture_view import (
    architecture_markdown,
    architecture_view,
)
from sincpro_framework.entrypoints.services.architecture_facts import (
    composition_of,
    facts_of,
    integrations_of,
)
from sincpro_framework.entrypoints.services.architecture_measures import (
    complexity_of,
    patterns_of,
    problems_of,
    summary_of,
)
from sincpro_framework.introspection.class_source import classes_in


def architecture_of(targets: Any) -> dict[str, Any]:
    """The architecture map of `targets` — one bus, every bus a process serves
    (`registry.all()`), or the gateways that serve them, which add how each use case is
    reached from outside.

        architecture_of(billing)                 one context
        architecture_of(registry.all())          the whole composition, and how it meets
        architecture_of(rest_gateway)            the same, with each use case's route

    1. The facts: what each context is made of, read off its registries and its source
       (`facts_of`), and how they meet (`integrations_of`).
    2. The patterns: per design question, the mechanisms used and their effective number.
    3. The problems: the guards' and components' own checks, and what only the map shows.
    Final: the content — with its counts and its complexity —, and its fingerprint as the
    version.
    """
    bounded_contexts, gateways = composition_of(targets)
    chosen = tuple(sorted(bounded_contexts, key=lambda bounded_context: bounded_context.name))
    facts = facts_of(chosen, gateways)
    edges = integrations_of(facts)
    patterns = patterns_of(facts, edges)
    problems = problems_of(facts, edges, chosen)
    content = {
        "contexts": facts,
        "integrations": edges,
        "patterns": patterns,
        "problems": problems,
        "summary": summary_of(facts, edges),
        "complexity": complexity_of(facts, edges, patterns, problems),
    }
    classes_in.cache_clear()
    written = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return {"version": hashlib.sha256(written.encode()).hexdigest(), **content}


def export_architecture(targets: Any, path: str | Path) -> str:
    """Write the architecture map of `targets` to `path` as JSON — keys sorted, indented, ending in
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


def focused(architecture: Mapping[str, Any], bounded_context: str) -> dict[str, Any]:
    """The map seen from one bounded context: that one alone in `contexts`, the problems that
    name it, every integration — whole where it takes part, the bare edge elsewhere, so cycles
    and layers still read — and `summary`, `patterns` and `complexity` the composition's, so it
    is read against the whole.

        focused(architecture_of(registry.all()), "billing")["contexts"]  ->  {"billing": {…}}
    """
    if bounded_context not in architecture["contexts"]:
        raise exceptions.ProgrammingError(
            f"the map has no bounded context {bounded_context!r}: it has "
            f"{', '.join(sorted(architecture['contexts']))}"
        )
    return {
        **architecture,
        "focus": bounded_context,
        "contexts": {bounded_context: architecture["contexts"][bounded_context]},
        "integrations": [
            (
                one
                if bounded_context in (one["from"], one["to"])
                else {"from": one["from"], "to": one["to"], "by": one["by"]}
            )
            for one in architecture["integrations"]
        ],
        "problems": [one for one in architecture["problems"] if bounded_context in one],
    }


ARCHITECTURE_VIEW_REVIEW = """\
You review the architecture of an application built on sincpro_framework. Below is its
architecture view, read off what the framework registered at runtime and off the source, never
run: first the whole composition, then each bounded context in priority order — 1. domain (each
entity, its fields with their docstrings, the events it emits, its row access and field access
rules, each with the `path:line` that declares it), 2. the use cases grouped under the entity
they serve (an interaction as one entry, each operation with its own permission), 3. events
(who emits them, who handles them, whether they are published outside the context),
4. integrations, 5. who may do what, 6. surface, 7. health (the problems the framework already
flags). Each page ends with the terms it uses.

Review in that same order, domain first: a design is judged by whether its entities say the
business before anything about mechanics.

1. Domain: is each entity's purpose and each field clear? Entities no use case serves; row or
   field access declared far from the context it guards.
2. Use cases per entity: several kinds serving one entity, a write two use cases repeat (an
   interaction writing itself what a Feature or another interaction also writes: put it in one
   Feature both call), use cases tagged with no entity, duplicate paths to the same change.
3. Events: which nobody handles, which should be published, which are only a log.
4. Integrations: are the dependencies the ones the domain implies; cycles; writes sent to
   another context.
5. Who may do what: permissions that disagree for one entity, use cases open to anyone, what
   runs as system (past row and field access).
6. Surface and 7. health: what stands out.

A docstring — the entity's, a field's, a use case's — states intent: read it before calling
something a flaw. Cite names and each `path:line` when you point at code, and say nothing the
view does not support; say what you would need to read to be sure. Finish with concrete
changes by priority, domain first, each naming the context and the classes it touches.

"""


def architecture_views(
    architecture: Mapping[str, Any], bounded_context: str | None = None
) -> dict[str, Any]:
    """The views of a map: the whole `composition`, and each of its `contexts` by name — or,
    with `bounded_context`, that one alone (an unknown one raises `ProgrammingError`).

        architecture_views(architecture_of(registry.all()))
            ->  {"composition": {"level": "composition", …},
                 "contexts": {"billing": {…}, "payments": {…}}}
    """
    names = list(architecture["contexts"]) if bounded_context is None else [bounded_context]
    return {
        "composition": architecture_view(architecture),
        "contexts": {name: architecture_view(architecture, name) for name in names},
    }


PAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
"""What a context's page may be named: one portable path segment."""


RESERVED_PAGE_NAMES = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")
"""Names Windows keeps for devices, whatever the extension: no file can carry them."""


def _page_names(names: Iterable[str]) -> dict[str, str]:
    """The page name of each bounded context — its own name —, checked before anything is
    written: one portable path segment, never `index` (the composition's page), and no two equal
    on a filesystem that ignores case."""
    pages = {name: name for name in names}
    unfit = sorted(
        name
        for name in pages.values()
        if not PAGE_NAME.fullmatch(name) or RESERVED_PAGE_NAMES.fullmatch(name)
    )
    if unfit:
        raise exceptions.ProgrammingError(
            f"no page can be named {', '.join(map(repr, unfit))}: a context's page is one "
            "path segment of letters, digits, `_`, `.` and `-`, and no name Windows keeps "
            "for a device (`CON`, `NUL`, `COM1`…)"
        )
    folded = Counter(name.casefold() for name in [*pages.values(), "index"])
    clashing = sorted(name for name, count in folded.items() if count > 1)
    if clashing:
        raise exceptions.ProgrammingError(
            f"the pages {', '.join(clashing)} would share one file: `index` is the "
            "composition's, and two contexts' names must differ beyond their case"
        )
    return pages


def export_architecture_view(
    targets: Any, directory: str | Path, bounded_context: str | None = None
) -> str:
    """Write the architecture view of `targets` into `directory`: `index.md` and `index.json`
    for the whole composition, `<name>.md` and `<name>.json` for each bounded context — or for
    `bounded_context` alone — and answer the map's version. What a person opens and what an
    agent reads come from the same structure; every page name is checked before the first is
    written.

        export_architecture_view(registry.all(), "docs/architecture")    ->  "4f0a…"
    """
    architecture = architecture_of(targets)
    views = architecture_views(architecture, bounded_context)
    pages = {
        "index": views["composition"],
        **{
            page: views["contexts"][name]
            for name, page in _page_names(views["contexts"]).items()
        },
    }
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    for page, view in pages.items():
        (folder / f"{page}.md").write_text(architecture_markdown(view), encoding="utf-8")
        (folder / f"{page}.json").write_text(
            json.dumps(view, indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8",
        )
    return architecture["version"]


def architecture_review(
    targets: Any, bounded_context: str | None = None, full: bool = False
) -> str:
    """A prompt for an agent to review the architecture of `targets`, followed by what it
    reviews: the view by priority (`architecture_view`) as Markdown — the composition, then
    each bounded context, or `bounded_context` alone —; with `full`, the whole map as compact
    JSON instead (`focused` on it when given), for a review that needs every shape and route.

        architecture_review(registry.all())                   the composition and every context
        architecture_review(registry.all(), "billing")        the composition and billing
        architecture_review(registry.all(), full=True)        the whole map

    `python -m sincpro_framework.entrypoints architecture --review app.main:buses | claude -p`.
    """
    architecture = architecture_of(targets)
    if not full:
        views = architecture_views(architecture, bounded_context)
        pages = [views["composition"], *views["contexts"].values()]
        return ARCHITECTURE_VIEW_REVIEW + "\n\n".join(
            architecture_markdown(view) for view in pages
        )
    if bounded_context is not None:
        architecture = focused(architecture, bounded_context)
    return ARCHITECTURE_REVIEW + json.dumps(
        architecture, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )
