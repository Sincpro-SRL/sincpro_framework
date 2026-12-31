"""What an `AccessControl` says about itself — read off the buses and collections it guards,
without building a bus nor closing a collection.

Context: a use case is named by its Command's dotted name, and a replaced handler answers what
its replacement declared — or, declaring nothing, what the one it replaced did. Calling any of
these early changes nothing; it only sees less.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

from sincpro_framework.common.naming import qualified_name
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.plugins.auth.access_control.domain.access import DeclarationRegistry
from sincpro_framework.plugins.auth.access_control.domain.data_access import (
    FieldRule,
    RecordRule,
)
from sincpro_framework.plugins.auth.common.domain.permissions import (
    OPEN,
    AccessDeclaration,
    AccessDescription,
    Rule,
)
from sincpro_framework.plugins.auth.common.domain.provider import AuthProvider

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.ddd.repositories.hooks import Hooks


def find_declared_use_cases(
    declarations: DeclarationRegistry, bounded_contexts: Iterable["BoundedContext"]
) -> dict[str, AccessDeclaration | None]:
    """What each use case of `bounded_contexts` declared, by its Command's dotted name — `None`
    for one that declared nothing; a replaced use case answers its replacement's."""
    declared: dict[str, AccessDeclaration | None] = {}
    for bounded_context in bounded_contexts:
        for command, handler in bounded_context.handlers().items():
            declared[qualified_name(command)] = declarations.find(
                handler, bounded_context.replaced_for(command)
            )
    return declared


def find_requirements(
    declarations: DeclarationRegistry,
    bounded_contexts: Iterable["BoundedContext"],
    cls: type,
    bounded_context: "BoundedContext | None" = None,
) -> AccessDeclaration | None:
    """What a Command's use case, a handler or a hook declared — `None` for nothing.

        find_requirements(declarations, buses, CommandIssueInvoice)  ->  AccessDeclaration(...)
        find_requirements(declarations, buses, QueryHealth)          ->  None

    1. With `bounded_context`: the handler that bus answers `cls` with.
    2. A Command a guarded bus runs: its handler's declaration — its replacement's when
       replaced.
    Final: any other class, looked up as it is.
    """
    if bounded_context is not None:
        handler = bounded_context.handlers().get(cls)
        return (
            None
            if handler is None
            else declarations.find(handler, bounded_context.replaced_for(cls))
        )
    for guarded in bounded_contexts:
        handler = guarded.handlers().get(cls)
        if handler is not None:
            return declarations.find(handler, guarded.replaced_for(cls))
    return declarations.find(cls)


def _unknown_fields(rule: RecordRule) -> list[str]:
    """The fields a rule written out names that its aggregate does not have — what a rule that is
    a function of the identity names is known only when it runs."""
    condition = rule.condition
    expression = condition.expression if isinstance(condition, Criteria) else condition
    if expression is None or callable(expression):
        return []
    held = model_of(rule.aggregate).annotations
    return sorted({one.field for one in expression.conditions() if one.field not in held})


def _hints_over_restricted(aggregate: type, rules: Sequence[FieldRule]) -> list[str]:
    """Each form hint of `aggregate` — `readonly_when`, `required_when`, `visible_when` — whose
    condition reads a field more restricted than the one it covers: a caller who reads the field
    and not the condition's cannot tell when the hint holds, and its form breaks.

        visible_when=lambda o: When(o.margin > 0, o.discount), margin read-restricted
            ->  ["SalesOrder.discount is visible_when over margin, which takes …"]
    """
    read = {name: taken for rule in rules for name, taken in rule.read.items()}
    presented = model_of(aggregate).presented
    hints = {
        "readonly_when": presented.readonly_when,
        "required_when": presented.required_when,
        "visible_when": presented.visible_when,
    }
    found = [
        f"{aggregate.__name__}.{field} is {kind} over {one.field}, which takes "
        f"{read[one.field]} to read and {field} does not: a caller who reads {field} without "
        "it cannot tell when the hint holds"
        for kind, covered in hints.items()
        for field, expression in covered.items()
        for one in expression.conditions()
        if one.field in read and read.get(field) != read[one.field]
    ]
    return list(dict.fromkeys(found))


def _defaults_over_restricted(aggregate: type, rules: Sequence[FieldRule]) -> list[str]:
    """Each way `aggregate` is read by default — found by (`DEFAULT_GET_ID`), ordered by
    (`DEFAULT_ORDER`), named by (`DEFAULT_DISPLAY`) — over a field a field rule restricts: a
    caller without the requirement would find, order or name records by a value it may not see.

        DEFAULT_GET_ID = national_id, national_id read-restricted
            ->  ["Employee is found by national_id (DEFAULT_GET_ID), which takes …"]
    """
    read = {name: taken for rule in rules for name, taken in rule.read.items()}
    presented = model_of(aggregate).presented
    named = [
        ("found by", "DEFAULT_GET_ID", [presented.get_id]),
        ("ordered by", "DEFAULT_ORDER", [sort.field for sort in presented.order]),
        ("named by", "DEFAULT_DISPLAY", [presented.display]),
    ]
    return [
        f"{aggregate.__name__} is {how} {field} ({default}), which takes {read[field]} to "
        "read: a caller without it would reach records by a value it may not see"
        for how, default, fields in named
        for field in fields
        if field in read
    ]


def find_problems(
    declarations: DeclarationRegistry,
    bounded_contexts: Iterable["BoundedContext"],
    hooks: Iterable["Hooks"],
    enabled: bool,
    record_rules: Mapping[type, Sequence[RecordRule]],
    field_rules: Mapping[type, Sequence[FieldRule]],
) -> list[str]:
    """What would not work as declared.

        find_problems(...)   ->  []
        # disabled, and a class declared that no guarded bus runs
            ->  ["access control is disabled",
                 "billing.Orphan declares access but runs on no bus or hooks this ..."]

    1. Disabled: said first — at runtime nothing is checked; the rest is still listed.
    2. A record rule written out naming a field its aggregate does not have — no record would
       answer it —, or `within` a use case no guarded bus runs — it would never apply.
    3. A form hint whose condition reads a field more restricted than the one it covers.
    4. A field rule over a field the entity is found, ordered or named by by default.
    Final: a class declared that no guarded bus or collection runs — its declaration never
    holds.
    """
    running: set[type] = set()
    commands: set[type] = set()
    replaced: set[str] = set()
    for bounded_context in bounded_contexts:
        for command, handler in bounded_context.handlers().items():
            running.add(handler)
            commands.add(command)
            replaced.update(bounded_context.replaced_for(command))
    for collection in hooks:
        running.update(collection.registered())
    orphans = []
    for cls in declarations.classes():
        name = qualified_name(cls)
        if cls not in running and name not in replaced:
            orphans.append(
                f"{name} declares access but runs on no bus or hooks this AccessControl guards"
            )
    unknown = [
        f"the record rule {rule.name or 'of ' + aggregate.__name__} names {field}, which "
        f"{aggregate.__name__} does not have"
        for aggregate, rules in record_rules.items()
        for rule in rules
        for field in _unknown_fields(rule)
    ]
    hinted = [
        problem
        for aggregate, rules in field_rules.items()
        for problem in [
            *_hints_over_restricted(aggregate, rules),
            *_defaults_over_restricted(aggregate, rules),
        ]
    ]
    outside = [
        f"the record rule {rule.name or 'of ' + aggregate.__name__} is within "
        f"{qualified_name(one)}, which runs on no bus this AccessControl guards: it never applies"
        for aggregate, rules in record_rules.items()
        for rule in rules
        for one in rule.within
        if one not in running and one not in commands
    ]
    disabled = [] if enabled else ["access control is disabled"]
    return disabled + unknown + outside + hinted + sorted(orphans)


def describe(
    declarations: DeclarationRegistry,
    bounded_contexts: Iterable["BoundedContext"],
    hooks: Iterable["Hooks"],
    enabled: bool,
    providers: Iterable[AuthProvider],
    checks: Iterable[Rule],
    record_rules: Mapping[type, Sequence[RecordRule]],
    field_rules: Mapping[type, Sequence[FieldRule]],
) -> AccessDescription:
    """Everything an `AccessControl` guards and how.

        describe(...)
            ->  AccessDescription(enabled=True, providers=["odoo"],
                    use_cases={"billing.CommandIssueInvoice": "billing.invoice.issue",
                               "billing.QueryHealth": "open"},
                    hooks={"billing.hooks.NotifyCustomer": "authenticated"})

    Context: every use case is listed, `open` when it declared nothing — anyone may run it;
    only the hooks that declared something are. The data rules come by aggregate: each record
    rule and what grants it, each field with what reading and changing it take.
    """
    return AccessDescription(
        enabled=enabled,
        providers=[one.name for one in providers],
        every_call=[one.name for one in checks],
        use_cases={
            name: str(declaration) if declaration else OPEN
            for name, declaration in find_declared_use_cases(
                declarations, bounded_contexts
            ).items()
        },
        hooks={
            qualified_name(hook): str(declaration)
            for collection in hooks
            for hook in collection.registered()
            if (declaration := declarations.find(hook)) is not None
        },
        record_rules={
            aggregate.__name__: [
                f"{rule.name or 'a rule'} — "
                + (
                    "every caller"
                    if rule.granted_by is None
                    else f"granted by {rule.granted_by}"
                )
                + (
                    " — within " + ", ".join(qualified_name(one) for one in rule.within)
                    if rule.within
                    else ""
                )
                for rule in rules
            ]
            for aggregate, rules in record_rules.items()
        },
        field_rules={
            aggregate.__name__: {
                name: " · ".join(
                    [f"read: {rule.read[name]}" for rule in rules if name in rule.read]
                    + [f"change: {rule.write[name]}" for rule in rules if name in rule.write]
                )
                for name in sorted(
                    {name for rule in rules for name in (*rule.read, *rule.write)}
                )
            }
            for aggregate, rules in field_rules.items()
        },
    )
