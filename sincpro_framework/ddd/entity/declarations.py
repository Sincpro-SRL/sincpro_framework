"""What an entity's class declares about itself, read once and checked against its fields.

    computations_of(Invoice)    ->  each `@compute`, in the order they run
    checks_of(Project)          ->  each `@check`, with the fields it watches
    defaults_of(Invoice)        ->  what a new record starts with, as JSON
    presentation_of(Account)    ->  how it is read and shown: `DEFAULT_*` and `presentation`

A lambda of a declaration runs here, once, against `Fields`: a name that is not a field, a cycle
or a field computed twice is refused when the class is described, never while a record is saved.
The metamodel's compiler gathers these in one `Declaration`.
"""

import ast
import dataclasses
import inspect
from collections.abc import Callable, Mapping
from functools import cache
from typing import Any, cast

from pydantic import PydanticSchemaGenerationError, TypeAdapter
from pydantic_core import PydanticSerializationError

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import (
    Any_,
    Criteria,
    Expression,
    MeasureFunction,
    Node,
    Operator,
    Predicates,
    Sort,
    Specification,
)
from sincpro_framework.ddd.entity.checks import CHECK
from sincpro_framework.ddd.entity.computations import COMPUTE
from sincpro_framework.ddd.entity.computed import computed_fields_of
from sincpro_framework.ddd.entity.entity_meta import (
    KEY_TYPES,
    TEXT_TYPES,
    FieldType,
    annotations_of,
    logical_type,
    without_optional,
)
from sincpro_framework.ddd.entity.presentation import (
    FieldRef,
    Fields,
    Presentation,
    When,
    field_name,
)


@dataclasses.dataclass(frozen=True)
class Presented:
    """What an entity answers about how it is read and shown, checked against the class: its
    `DEFAULT_*` class methods, and the form hints of its `presentation` with field names in
    place of lambdas.

        in      Account(DEFAULT_GET_ID=code, DEFAULT_ORDER=code, DEFAULT_DISPLAY=name)
        out     Presented(get_id="code", display="name", search=name like TEXT,
                          order=(Sort(code),), detail=None, …)
    """

    get_id: str = ""
    display: str = ""
    search: Criteria | None = None
    order: tuple[Sort, ...] = ()
    detail: Criteria | None = None
    readonly: frozenset[str] = frozenset()
    required: frozenset[str] = frozenset()
    readonly_when: dict[str, Expression] = dataclasses.field(default_factory=dict)
    required_when: dict[str, Expression] = dataclasses.field(default_factory=dict)
    visible_when: dict[str, Expression] = dataclasses.field(default_factory=dict)
    totals: dict[str, MeasureFunction] = dataclasses.field(default_factory=dict)
    widgets: dict[str, str] = dataclasses.field(default_factory=dict)


def _entries(answered: object) -> tuple[object, ...]:
    """What a declaration answered, as entries: a list, a tuple or one value alone.

    in      [a.code, a.name]    →  out  (a.code, a.name)
    in      a.code              →  out  (a.code,)
    """
    return tuple(answered) if isinstance(answered, (list, tuple)) else (answered,)


def _get_id_checked(owner: str, answered: object, annotations: dict[str, Any]) -> str:
    """`DEFAULT_GET_ID`: a text, integer or uuid field of the entity's own."""
    if not isinstance(answered, str) or answered not in annotations:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_GET_ID answers {answered!r}, which is not a field of {owner}"
        )
    kind = logical_type(annotations[answered])
    if kind not in KEY_TYPES:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_GET_ID answers {answered}, a {kind} field: a record is found by "
            f"a text, integer or uuid field"
        )
    return answered


def _display_checked(owner: str, answered: object, annotations: dict[str, Any]) -> str:
    """`DEFAULT_DISPLAY`: empty, or a field that is neither a relation nor embedded."""
    if answered == "":
        return ""
    if not isinstance(answered, str) or answered not in annotations:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_DISPLAY answers {answered!r}, which is not a field of {owner}"
        )
    kind = logical_type(annotations[answered])
    if kind.is_relational or kind in (FieldType.EMBEDDED, FieldType.UNKNOWN):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_DISPLAY answers {answered}, a {kind} field: what is shown beside "
            f"the identity is a value of the record itself"
        )
    return answered


def _order_checked(
    owner: str, answered: object, annotations: dict[str, Any]
) -> tuple[Sort, ...]:
    """`DEFAULT_ORDER`: `Sort`s over fields of the entity."""
    entries = tuple(answered) if isinstance(answered, (list, tuple)) else (answered,)
    for entry in entries:
        if not isinstance(entry, Sort):
            raise exceptions.ProgrammingError(
                f'{owner}.DEFAULT_ORDER answers Sort, as in (Sort(field="code"),); '
                f"it was given {entry!r}"
            )
        if entry.field not in annotations:
            raise exceptions.ProgrammingError(
                f"{owner}.DEFAULT_ORDER orders by {entry.field}, which is not a field of {owner}"
            )
    return cast(tuple[Sort, ...], entries)


def _reading_checked(
    owner: str, answered: object, annotations: dict[str, Any]
) -> Criteria | None:
    """`DEFAULT_READING`: a `Specification` naming fields of the entity, as the criteria a read
    starts from; `None` is every scalar and no relation.

    Only the first level is checked here: below it a node names the related entity's fields,
    which a store answers or reports as dropped (rule 7 of the specification).
    """
    if answered is None:
        return None
    if not isinstance(answered, Specification):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_READING answers a Specification — what of each record, never "
            f"which records —; it was given {type(answered).__name__}"
        )
    unknown = sorted(set(answered.root) - set(annotations))
    if unknown:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_READING names {', '.join(unknown)}, "
            f"which {'is' if len(unknown) == 1 else 'are'} not a field of {owner}"
        )
    return Criteria(specification=answered)


def _search_checked(
    owner: str, answered: object, annotations: dict[str, Any]
) -> Criteria | None:
    """`DEFAULT_LITERAL_SEARCH`: a template with only a `where`, holding `TEXT` at least once,
    each condition on a field that can answer its operator.

    A prefix asks a text; containment asks a text or a translated text. Anything else would be
    dropped by the store and widen the search, so it is refused here.
    """
    if answered is None:
        return None
    if not isinstance(answered, Criteria):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_LITERAL_SEARCH answers a Criteria whose where holds TEXT; "
            f"it was given {type(answered).__name__}"
        )
    extra = sorted(answered.model_fields_set - {"selection"})
    if extra:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_LITERAL_SEARCH sets {', '.join(extra)}: a template is a where "
            f"alone — the page, the order and what each record brings are the read's own"
        )
    conditions = answered.selection.conditions() if answered.selection is not None else []
    if not any(one.holds_text() for one in conditions):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_LITERAL_SEARCH never uses TEXT: a template says where the typed "
            f'text goes, as in Condition(field="name", operator=Operator.LIKE, value=TEXT)'
        )
    for one in conditions:
        if one.field not in annotations:
            raise exceptions.ProgrammingError(
                f"{owner}.DEFAULT_LITERAL_SEARCH searches {one.field}, "
                f"which is not a field of {owner}"
            )
        if not one.holds_text():
            continue
        kind = logical_type(annotations[one.field])
        if (one.operator is Operator.STARTS_WITH and kind is not FieldType.TEXT) or (
            one.operator is Operator.LIKE and kind not in TEXT_TYPES
        ):
            raise exceptions.ProgrammingError(
                f"{owner}.DEFAULT_LITERAL_SEARCH searches {one.field} by "
                f"{one.operator.value}, which a {kind} field cannot answer"
            )
    return answered


def _run_part(
    written: Callable[[Any], object], node: ast.Lambda, part: ast.expr, fields: Any
) -> Any:
    """One part of a lambda run alone over `fields` — a condition built with `Condition.on`,
    `All`… beside others written as Python — in the lambda's own scope."""
    alone = ast.Expression(body=ast.Lambda(args=node.args, body=part))
    ast.fix_missing_locations(ast.copy_location(alone.body, node))
    closure = inspect.getclosurevars(written)
    scope = {**closure.builtins, **closure.globals, **closure.nonlocals}
    return eval(compile(alone, written.__code__.co_filename, "eval"), scope)(fields)


def _whens(written: Callable[[Any], object], fields: Any) -> object:
    """What a `*_when` lambda answers: run over `fields` when its conditions are built
    (`Condition.on(a.state, …)`, `All`…); read from its syntax tree when one is written as Python
    (`a.state != State.DRAFT`), which cannot be run over field names.

        lambda a: When(Condition.on(a.state, Operator.NE, State.DRAFT), a.partner_id)   run
        lambda a: When(a.state != State.DRAFT, a.partner_id)                           read

    1. The lambda's `When(…)` calls — the body itself, or the items of a list or a tuple; a body
       of another shape, or no source to read, is run as it always was.
    2. Every condition built with a call: run.
    3. Otherwise each `When` read: a condition written as Python compiled (`read_inside`), a built
       one run alone over `fields`; each field it covers read as its name.
    """
    try:
        node, _ = Predicates.lambda_of(written)
    except exceptions.ProgrammingError:
        return written(fields)
    body = node.body
    items = list(body.elts) if isinstance(body, (ast.List, ast.Tuple)) else [body]
    calls = [
        one
        for one in items
        if isinstance(one, ast.Call)
        and isinstance(one.func, ast.Name)
        and one.func.id == "When"
    ]
    if (
        not calls
        or len(calls) != len(items)
        or all(isinstance(call.args[0], ast.Call) for call in calls)
    ):
        return written(fields)
    root = node.args.args[0].arg
    read: list[When] = []
    for call in calls:
        first = call.args[0]
        condition = (
            _run_part(written, node, first, fields)
            if isinstance(first, ast.Call)
            else Predicates.read_inside(written, first)
        )
        names: list[FieldRef] = []
        for covered in call.args[1:]:
            if not (
                isinstance(covered, ast.Attribute)
                and isinstance(covered.value, ast.Name)
                and covered.value.id == root
            ):
                raise exceptions.ProgrammingError(
                    f"`{ast.unparse(covered)}` is not a field of the entity: When covers fields "
                    f"read through it, as in When({root}.state != …, {root}.partner_id)"
                )
            names.append(FieldRef(covered.attr))
        read.append(When(condition, *names))
    return read


def _while(
    owner: str, answered: object, part: str, annotations: dict[str, Any]
) -> dict[str, Expression]:
    """Each field a `When` covers, with its condition. A field covered twice is covered while
    either holds. The condition is a criteria's own, over fields the entity has.

        [When(state = draft, a.partner_id), When(locked = true, a.partner_id, a.date)]
        ->  {"partner_id": Any([state = draft, locked = true]), "date": locked = true}

    1. Each entry must be a `When` whose condition is a `Condition`, `All`, `Any` or `Not` —
       anything else is refused with the spelling that works.
    2. Every field the condition asks about must be a field of the entity.
    3. Each covered field collects the conditions that cover it.
    Final: one condition per field — itself alone, or an `Any` of all of them.
    """
    covered: dict[str, list[Expression]] = {}
    for entry in _entries(answered):
        if not isinstance(entry, When):
            raise exceptions.ProgrammingError(
                f"{owner}.presentation {part} takes When, as in "
                f"lambda a: [When(a.state == State.DRAFT, a.partner_id)]; "
                f"it was given {entry!r}"
            )
        if not isinstance(entry.condition, Node):
            raise exceptions.ProgrammingError(
                f"{owner}.presentation {part} takes a condition written over the entity, as in "
                f"When(a.state == State.DRAFT, a.partner_id), or built (Condition, All, Any, "
                f"Not); it was given {entry.condition!r} — a condition written as Python needs "
                "the lambda's source to read"
            )
        for leaf in entry.condition.conditions():
            if leaf.field not in annotations:
                raise exceptions.ProgrammingError(
                    f"{owner}.presentation {part} asks about {leaf.field}, "
                    f"which is not a field of {owner}"
                )
        for one in entry.fields:
            covered.setdefault(
                field_name(one, "lambda a: When(..., a.partner_id)"), []
            ).append(entry.condition)
    return {
        name: conditions[0] if len(conditions) == 1 else Any_(any=conditions)
        for name, conditions in covered.items()
    }


def _named(answered: object, form: str) -> frozenset[str]:
    """The fields a lambda listed."""
    return frozenset(field_name(one, form) for one in _entries(answered))


def _totals_checked(owner: str, answered: object) -> dict[str, MeasureFunction]:
    """The function each field is added up with, by field name — refused here when it is no
    total at all, so a typo fails when the class is read.

        {i.amount: MeasureFunction.SUM, i.weight: "avg"}   ->  {"amount": SUM, "weight": AVG}
        {i.amount: "total"}        ->  ProgrammingError: adds up amount by 'total' …
        {i.rate: "percentile"}     ->  ProgrammingError: … a total takes no fraction
        [i.amount]                 ->  ProgrammingError: takes a mapping …

    1. A mapping of field to function, each field read through the entity.
    2. Each function a `MeasureFunction` that needs nothing but a column — `percentile` needs
       the fraction a total does not carry.
    Final: the totals; whether the field's type takes each one depends on how it is stored,
    so that is checked when the class is described (`hinted`).
    """
    if not isinstance(answered, Mapping):
        raise exceptions.ProgrammingError(
            f"{owner}.presentation totals takes a mapping of field to function, as in "
            f"lambda i: {{i.amount: MeasureFunction.SUM}}; it was given {answered!r}"
        )
    offered = [one for one in MeasureFunction if one is not MeasureFunction.PERCENTILE]
    totals: dict[str, MeasureFunction] = {}
    for one, function in answered.items():
        name = field_name(one, "lambda i: {i.amount: MeasureFunction.SUM}")
        if function not in offered:
            raise exceptions.ProgrammingError(
                f"{owner}.presentation adds up {name} by {function!r}; a total is one of "
                f"{', '.join(offered)} — a percentile takes a fraction a total does not carry"
            )
        totals[name] = MeasureFunction(function)
    return totals


def _widgets_checked(owner: str, answered: object) -> dict[str, str]:
    """The widget each field is shown with instead of its type's, by field name — any name a
    screen registers, a `Widget` or its own; refused when it is not a mapping or names nothing.

        {i.notes: Widget.TEXTAREA, i.signature: "signature-pad"}
            ->  {"notes": "textarea", "signature": "signature-pad"}
    """
    if not isinstance(answered, Mapping):
        raise exceptions.ProgrammingError(
            f"{owner}.presentation widgets takes a mapping of field to widget, as in "
            f"lambda i: {{i.notes: Widget.TEXTAREA}}; it was given {answered!r}"
        )
    widgets: dict[str, str] = {}
    for one, widget in answered.items():
        name = field_name(one, "lambda i: {i.notes: Widget.TEXTAREA}")
        if not isinstance(widget, str) or not widget:
            raise exceptions.ProgrammingError(
                f"{owner}.presentation shows {name} with {widget!r}; a widget is a name"
            )
        widgets[name] = str(widget)
    return widgets


def framework_fields(declared: type) -> frozenset[str]:
    """The fields a framework class declares — `Entity`'s, a mixin's: written by the framework,
    so a form shows them read-only. Found by the class that declares each one, never by name.

        framework_fields(Invoice)       # class Invoice(Entity)
            ->  frozenset({"id", "created_at", "updated_at", "version", "presentation"})
        framework_fields(Client)        # class Client(ArchivableMixin, Entity)
            ->  the same, plus "archived_at"

    Context: every annotation of a framework class counts, its class variables
    (`presentation`) included — a caller intersects with the fields it has.
    """
    found: set[str] = set()
    for owner in declared.__mro__:
        if owner.__module__.startswith("sincpro_framework."):
            found.update(inspect.get_annotations(owner))
    return frozenset(found)


def _required_by_structure(declared: type, system: frozenset[str]) -> frozenset[str]:
    """The fields a record cannot be built without: no default, no factory, not optional."""
    if not dataclasses.is_dataclass(declared):
        return frozenset()
    annotations = annotations_of(declared)
    return frozenset(
        one.name
        for one in dataclasses.fields(declared)
        if one.name not in system
        and one.name in annotations
        and one.default is dataclasses.MISSING
        and one.default_factory is dataclasses.MISSING
        and annotations[one.name] == without_optional(annotations[one.name])
    )


@dataclasses.dataclass(frozen=True)
class Computation:
    """One `@compute`, read: field names in place of lambdas, and the method by its name, so a
    subclass that overrides the method is the one called."""

    field: str
    depends: tuple[str, ...]
    method: str
    editable: bool


def declared_methods(declared: type, marker: str) -> dict[str, Any]:
    """The declarations a decorator left on the methods of a class and of its bases, by method
    name, bases first and each class in the order its methods are written.

        # Invoice: @compute on subtotal_of, then total_of; Refund(Invoice) overrides total_of
        declared_methods(Refund, COMPUTE)
            ->  {"subtotal_of": ComputeDeclaration(…), "total_of": ComputeDeclaration(…)}

    Context: a method a subclass overrides without the decorator keeps the declaration of the
    one it overrides — the subclass changes how, not what — and one it decorates again replaces
    it, in the place the first one had.
    """
    found: dict[str, Any] = {}
    for owner in reversed(declared.__mro__):
        for name, value in vars(owner).items():
            declaration = getattr(value, marker, None)
            if declaration is not None:
                found[name] = declaration
    return found


def _computation_order(owner: str, read: dict[str, Computation]) -> list[str]:
    """The computed fields, each after the computed fields it reads (Kahn, declaration order among
    the free ones). A cycle is refused, naming it.

        total ← (subtotal, discount) · subtotal ← (lines,)   ->  ["subtotal", "total"]

    1. For each computed field, the other computed fields it reads — what it waits for; a
       field read from outside the computations waits for nothing.
    2. A field that reads itself is refused.
    3. Round by round, every field waiting for nothing is placed and freed from the rest.
    Final: a round with nothing free is a cycle, refused naming every field still waiting.
    """
    waiting = {
        name: {one for one in computation.depends if one in read and one != name}
        for name, computation in read.items()
    }
    for name, computation in read.items():
        if name in computation.depends:
            raise exceptions.ProgrammingError(
                f"{owner}.{computation.method} computes {name} from itself"
            )
    ordered: list[str] = []
    while waiting:
        free = [name for name, needs in waiting.items() if not needs]
        if not free:
            cycle = " → ".join(sorted(waiting))
            raise exceptions.ProgrammingError(
                f"{owner}'s computations depend on each other in a cycle: {cycle}"
            )
        for name in free:
            ordered.append(name)
            del waiting[name]
        for needs in waiting.values():
            needs.difference_update(free)
    return ordered


@cache
def computations_of(declared: type) -> tuple[Computation, ...]:
    """The class's `@compute` methods, read once, checked against its fields and put in the
    order they have to run.

        # Invoice: total ← (subtotal, discount), subtotal ← (lines,)
        computations_of(Invoice)
            ->  (Computation(subtotal, (lines,), "subtotal_of", False),
                 Computation(total, (subtotal, discount), "total_of", False))
        computations_of(Box)    ->  ()     # computes nothing

    1. The declarations of the class and its bases (`declared_methods`); none computes nothing.
    2. Each lambda runs once over `Fields`; an unknown name is refused, naming the method.
    3. A field computed by two methods is refused: they would race for it.
    4. Ordered so a field is computed after every computed field it reads; among the free ones,
       the order they were declared in.
       4.1 A cycle has no order and is refused, naming the fields in it.
    Final: the computations, ready for `recompute`.
    """
    declarations = declared_methods(declared, COMPUTE)
    if not declarations:
        return ()
    owner = declared.__name__
    names = annotations_of(declared)
    read: dict[str, Computation] = {}
    for method, declaration in declarations.items():
        fields = Fields(owner, names, f"{method}'s @compute")
        name = field_name(declaration.field(fields), "@compute(lambda i: i.total, ...)")
        if name in read:
            raise exceptions.ProgrammingError(
                f"{owner}.{name} is computed twice, by {read[name].method} and {method}: "
                "one method computes a field"
            )
        depends = () if declaration.depends is None else _entries(declaration.depends(fields))
        read[name] = Computation(
            field=name,
            depends=tuple(
                field_name(one, "@compute(..., depends=lambda i: [i.lines])")
                for one in depends
            ),
            method=method,
            editable=declaration.editable,
        )
    return tuple(read[name] for name in _computation_order(owner, read))


@dataclasses.dataclass(frozen=True)
class Check:
    """One `@check`, read: the fields it watches by name, and the method by its name, so a
    subclass that overrides the method is the one called."""

    watches: tuple[str, ...]
    method: str


@cache
def checks_of(declared: type) -> tuple[Check, ...]:
    """The class's `@check` methods, read once and checked against its fields, in the order they
    were declared — its bases' first.

        # Project: @check(lambda p: [p.deadline, p.state]) def deadline_when_confirmed
        checks_of(Project)  ->  (Check(("deadline", "state"), "deadline_when_confirmed"),)
        checks_of(Box)      ->  ()     # checks nothing

    1. The declarations of the class and its bases (`declared_methods`); none checks nothing.
    2. Each lambda runs once over `Fields`; an unknown name is refused, naming the method.
    Final: the checks, ready for a save and a preview.
    """
    declarations = declared_methods(declared, CHECK)
    if not declarations:
        return ()
    owner = declared.__name__
    names = annotations_of(declared)
    read: list[Check] = []
    for method, declaration in declarations.items():
        fields = Fields(owner, names, f"{method}'s @check")
        watches = tuple(
            field_name(one, "@check(lambda p: [p.deadline, p.state])")
            for one in _entries(declaration.watches(fields))
        )
        read.append(Check(watches=watches, method=method))
    return tuple(read)


@cache
def defaults_of(declared: type) -> dict[str, Any]:
    """What a new record of `declared` starts with, as JSON: each plain dataclass default.

        # class Invoice(Entity): currency_id = "BOB"; state = InvoiceState.DRAFT;
        #                        lines = field(default_factory=list); note: str | None = None
        defaults_of(Invoice)   ->  {"version": 0, "currency_id": "BOB", "state": "draft"}
        defaults_of(dict)      ->  {}     # not a dataclass

    1. A class that is not a dataclass has no defaults to offer.
    2. Each field, in declaration order:
       2.1 no plain default, or `None` — skipped; a factory is never run here;
       2.2 the default written as JSON by its field's annotation;
       2.3 a default nothing can write as JSON is skipped, left for the client.
    Final: the defaults, by field name — read once per class.
    """
    if not dataclasses.is_dataclass(declared):
        return {}
    annotations = annotations_of(declared)
    found: dict[str, Any] = {}
    for one in dataclasses.fields(declared):
        if one.default is dataclasses.MISSING or one.default is None:
            continue
        try:
            found[one.name] = TypeAdapter(annotations.get(one.name, Any)).dump_python(
                one.default, mode="json", warnings=False
            )
        except (PydanticSerializationError, PydanticSchemaGenerationError, ValueError):
            continue  # a default nothing can write as JSON is left for the client
    return found


@cache
def presentation_of(declared: type) -> Presented:
    """What the class answers about how it is read and shown, read once and checked against
    its fields.

        presentation_of(Account)    # DEFAULT_GET_ID "code", presentation required=[a.name]
            ->  Presented(get_id="code", display="name", order=(Sort(code),), …,
                          readonly={"id", "created_at", "updated_at", "version"},
                          required={"name", …})
        presentation_of(Money)      # a value object: no DEFAULT_*, no presentation
            ->  Presented()

    1. How it is read comes from its `DEFAULT_*` class methods (every `Entity` has them, with
       their defaults); a class without them — a value object, a plain model — answers none.
    2. Each answer is checked: a key, a display and an order over fields of its own, a reading
       that is a `Specification`, a literal search that is a template holding `TEXT`.
    3. The form hints come from its `presentation`, each lambda run once over `Fields`; an
       unknown name is refused, naming it. Left alone, the fields the framework writes are
       read-only — its own (`id`, `version`, …), a `computed` one and one an `@compute` computes,
       which the next change would compute again over whatever was typed (not an editable one,
       which only proposes a value) — and a field with no
       default that cannot be `None` is required.
    Final: the names, ready for `Meta`, `matching` and `detail_of`.
    """
    owner = declared.__name__
    annotations = annotations_of(declared)
    read: dict[str, Any] = {}
    if callable(getattr(declared, "DEFAULT_GET_ID", None)):
        read = {
            "get_id": _get_id_checked(owner, declared.DEFAULT_GET_ID(), annotations),
            "display": _display_checked(owner, declared.DEFAULT_DISPLAY(), annotations),
            "search": _search_checked(owner, declared.DEFAULT_LITERAL_SEARCH(), annotations),
            "order": _order_checked(owner, declared.DEFAULT_ORDER(), annotations),
            "detail": _reading_checked(owner, declared.DEFAULT_READING(), annotations),
        }
    presentation = getattr(declared, "presentation", None)
    if not isinstance(presentation, Presentation):
        return Presented(**read)
    fields = Fields(owner, annotations)
    system = framework_fields(declared)

    computes = {one.field for one in computations_of(declared) if not one.editable} | set(
        computed_fields_of(declared)
    )
    readonly = (system & frozenset(annotations)) | computes
    if presentation.readonly is not None:
        readonly |= _named(presentation.readonly(fields), "lambda a: a.number")
    required = _required_by_structure(declared, system | computes)
    if presentation.required is not None:
        required |= _named(presentation.required(fields), "lambda a: a.partner_id")

    return Presented(
        **read,
        readonly=readonly,
        required=required,
        readonly_when=(
            _while(
                owner,
                _whens(presentation.readonly_when, fields),
                "readonly_when",
                annotations,
            )
            if presentation.readonly_when
            else {}
        ),
        required_when=(
            _while(
                owner,
                _whens(presentation.required_when, fields),
                "required_when",
                annotations,
            )
            if presentation.required_when
            else {}
        ),
        visible_when=(
            _while(
                owner, _whens(presentation.visible_when, fields), "visible_when", annotations
            )
            if presentation.visible_when
            else {}
        ),
        totals=(
            _totals_checked(owner, presentation.totals(fields)) if presentation.totals else {}
        ),
        widgets=(
            _widgets_checked(owner, presentation.widgets(fields))
            if presentation.widgets
            else {}
        ),
    )
