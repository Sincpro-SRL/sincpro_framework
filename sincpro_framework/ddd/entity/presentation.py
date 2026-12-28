"""How a form shows each field of an entity: hints a client builds from, never rules.

    @dataclass
    class Invoice(Entity):
        ...
        presentation = Presentation["Invoice"](
            readonly=lambda i: i.number,
            required=lambda i: i.partner_id,
            readonly_when=lambda i: When(
                i.state != InvoiceState.DRAFT, i.partner_id, i.amount
            ),
            visible_when=lambda i: When(
                i.payment == Payment.CARD, i.card_reference
            ),
            totals=lambda i: {i.amount: "sum", i.weight: "avg"},
        )

Each lambda names its fields through the entity, so a type checker reads `i.number` against
`Invoice` and a rename reaches it. It runs once, when the class is described, against `Fields`:
a stand-in whose attributes are the field names. It never sees a record. A `When` whose condition
is written as Python (`i.state != InvoiceState.DRAFT`) is read from the lambda's syntax tree
instead of run: compared with a field name it would mean nothing.

**These are hints, never rules.** `Meta` publishes them so a screen shows an asterisk, greys
a field, hides it or adds it up at the foot of a list without being told twice; a component that says otherwise wins. The
framework checks none of them: a save of a confirmed invoice with another partner goes
through. A rule the server enforces is the project's own hook (`before_save`), which may read
the same condition from `presentation_of(Invoice)`.

How the entity is read — its key, what a record brings, the order, the display and how a text
finds it — is not here: it is the entity's own `DEFAULT_*` class methods (`Entity`).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import Expression


class Widget(StrEnum):
    """The widgets a field is shown with by default, chosen from its type. A screen may register
    others; `presentation(widgets=…)` names any of them, these or its own."""

    TEXT = "text"
    TEXTAREA = "textarea"
    HTML = "html"
    """A `str` whose value is HTML — a notice's body, an article: an editor when written, the HTML
    cleaned of anything that runs when read. Never inferred from the type: a presentation names it.
    The service should store it cleaned (the allow-list a client's sanitiser keeps), because a page
    rendered on the server draws it before any script can clean it."""
    NUMBER = "number"
    DECIMAL = "decimal"
    MONEY = "money"
    DATE = "date"
    DATETIME = "datetime"
    CHECKBOX = "checkbox"
    SELECT = "select"
    TAGS = "tags"
    TRANSLATED = "translated"
    BY_TENANT = "by_tenant"
    """A value per tenant (`ByTenant`): the form edits the tenant in play's, as the field's type."""
    MANY2ONE = "many2one"
    LINES = "lines"
    MANY2MANY = "many2many"
    EMBEDDED = "embedded"
    IDENTIFIER = "identifier"
    FILE = "file"
    """A `StoredFile`: its name, downloading it."""
    IMAGE = "image"
    """A `StoredFile` that is a picture: the picture itself, and its name."""


class FieldRef(str):
    """A field as a presentation lambda reads it: `a.code` is `FieldRef("code")`. It is the text
    of the name, so it goes wherever a criteria takes a field."""


class Fields:
    """The stand-in a declaration's lambda runs against (`presentation`, `@compute`, `@check`). An
    unknown name fails here, naming the class, so a typo is refused when the class is described
    and not on the first empty page.
    """

    def __init__(
        self, owner: str, names: Iterable[str], declaration: str = "presentation"
    ) -> None:
        """`names` are the entity's fields; `declaration` names what a refusal points at —
        `presentation`, `total_of's @compute`."""
        self._owner = owner
        self._names = frozenset(names)
        self._declaration = declaration

    def __getattr__(self, name: str) -> FieldRef:
        """`a.code` as `FieldRef("code")`; a name the entity does not have is refused.

        Fields("Invoice", ["number"]).number   ->  FieldRef("number")
        Fields("Invoice", ["number"]).nmber    ->  ProgrammingError: Invoice.presentation
                                                   names nmber, which is not a field …
        """
        if name not in self._names:
            raise exceptions.ProgrammingError(
                f"{self._owner}.{self._declaration} names {name}, "
                f"which is not a field of {self._owner}"
            )
        return FieldRef(name)


def field_name(value: object, form: str) -> str:
    """The name behind a `FieldRef`; anything else is refused, showing the form it takes.

    in      FieldRef("number"), "lambda a: a.number"    →  out  "number"
    in      "number", "lambda a: a.number"              →  ProgrammingError: takes a field read
                                                           through the entity, as in lambda a: a.number
    """
    if isinstance(value, FieldRef):
        return str(value)
    raise exceptions.ProgrammingError(
        f"a declaration takes a field read through the entity, as in {form}; "
        f"it was given {value!r}"
    )


@dataclass(frozen=True, init=False)
class When:
    """The fields a hint covers while a condition holds — a condition of the language, written
    as Python over the entity or built.

        When(i.state != InvoiceState.DRAFT, i.partner_id, i.amount)
        When(Condition.on(i.state, Operator.NE, InvoiceState.DRAFT), i.partner_id, i.amount)
    """

    condition: Expression
    fields: tuple[object, ...]

    def __init__(self, condition: Expression | bool, *fields: object) -> None:
        """The condition first, then the fields it covers, as many as there are — read through
        the entity (`i.partner_id`), checked when the class is described.

        The condition is written as Python over the entity — `i.state != InvoiceState.DRAFT`,
        typed by the type checker — or built (`Condition.on(…)`); written as Python, the lambda's
        syntax tree is read, never run, when the class is described."""
        object.__setattr__(self, "condition", condition)
        object.__setattr__(self, "fields", fields)


@dataclass(frozen=True)
class Presentation[T]:
    """How a form shows each field: hints a client may override, none of them checked.

    `readonly` and `required` always; `readonly_when`, `required_when` and `visible_when`
    while a condition holds over the record (`When(...)`); `totals`, the function a list folds
    each field with at its foot — one of the field's own `aggregates` (`sum`, `avg`, …);
    `widgets`, the widget a field is shown with instead of the one its type gives (`Widget`, or
    any name a screen registers).

    Left alone, the fields the framework writes or computes (`id`, `version`, a `computed` one,
    one a `Compute` computes) are read-only, a field with no default that cannot be `None` is
    required, and nothing is added up: an amount is summed, a unit price is not, and only the
    entity knows which is which.
    """

    readonly: Callable[[T], object] | None = None
    required: Callable[[T], object] | None = None
    readonly_when: Callable[[T], When | Sequence[When]] | None = None
    required_when: Callable[[T], When | Sequence[When]] | None = None
    visible_when: Callable[[T], When | Sequence[When]] | None = None
    totals: Callable[[T], Mapping[object, str]] | None = None
    widgets: Callable[[T], Mapping[object, str]] | None = None
