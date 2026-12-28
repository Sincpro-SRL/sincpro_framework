"""`ByTenant[T]`: a value per tenant — what Odoo calls company-dependent: a product's cost, the
account an invoice posts to — one record, each company its own value, read and written in the
tenant in play.

    @dataclass
    class Product(Entity):
        cost: ByTenant[Decimal] = field(default_factory=ByTenant[Decimal])

    product.cost.current                 ->  Decimal("10.50")   acme's, the tenant in play — the
                                                                default where acme has none
    product.cost.set(Decimal("11"))      ->  acme's changed; globex's untouched
    product.cost.of("globex")            ->  globex's
    Column("cost", TypedJson(ByTenant[Decimal]))    {"acme": "10.50", "globex": "12", "@default": "9"}

Context: the tenant in play is the execution's active one (`ContextKey.TENANT_ID`). What a use
case answers is that tenant's value — `"10.50"` — never another company's, and what a form sends
sets it alone (`Edit`). Criteria filter and order by it, in memory and in SQL. What a store
holds is every tenant's value, and the default under `@default`: the stored form, which a store
asks for by serializing with `STORED` in the context.
"""

from collections.abc import Mapping
from types import UnionType
from typing import Any, ClassVar, Union, cast, get_args, get_origin

from pydantic import (
    GetCoreSchemaHandler,
    SerializationInfo,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
)
from pydantic_core import CoreSchema, core_schema

from sincpro_framework.context import ContextKey, use_context

STORED = "sincpro.stored"
"""The context key a store validates and serializes with: `{STORED: True}` reads and writes every
tenant's value; anything else — a request, a form, an answer — only the tenant in play's."""

DEFAULT_KEY = "@default"
"""The key of the default in the stored form — what a tenant with no value of its own reads. A
key no tenant id takes, and plain on every engine's JSON path (DuckDB reads `*` as a wildcard)."""


class ByTenant[T]:
    """Every tenant's value of one field, and the default a tenant with none of its own reads."""

    __hash__: ClassVar[None] = None  # type: ignore[assignment] — it changes in place

    def __init__(
        self, values: Mapping[str, T] | None = None, default: T | None = None
    ) -> None:
        """`values` by tenant id; `default`, what a tenant with none of its own reads."""
        self.values: dict[str, T] = dict(values or {})
        self.default: T | None = default

    def of(self, tenant: str) -> T | None:
        """`tenant`'s value — the default where it has none."""
        return self.values.get(tenant, self.default)

    @property
    def current(self) -> T | None:
        """The value of the tenant in play — the default with no tenant in play, or where it has
        none of its own."""
        tenant = use_context().get(ContextKey.TENANT_ID)
        return self.of(tenant) if tenant else self.default

    def set(self, value: T | None, tenant: str | None = None) -> None:
        """`value` as `tenant`'s — the tenant in play's when none is named; `None` removes it, so
        the tenant reads the default. With no tenant named nor in play, the default is set: what
        `current` reads there too."""
        named = tenant or use_context().get(ContextKey.TENANT_ID)
        if not named:
            self.default = value
        elif value is None:
            self.values.pop(named, None)
        else:
            self.values[named] = value

    def __eq__(self, other: object) -> bool:
        """Equal when every tenant's value and the default are."""
        return (
            isinstance(other, ByTenant)
            and self.values == other.values
            and self.default == other.default
        )

    def __str__(self) -> str:
        """The value of the tenant in play, as text — what a display shows."""
        found = self.current
        return "" if found is None else str(found)

    def __repr__(self) -> str:
        return f"ByTenant({self.values!r}, default={self.default!r})"

    @classmethod
    def _from_stored(cls, stored: dict[str, Any]) -> "ByTenant[Any]":
        """The stored form back: every tenant's value, the default under `@default`."""
        values = {key: value for key, value in stored.items() if key != DEFAULT_KEY}
        return cls(
            {key: value for key, value in values.items() if value is not None},
            stored.get(DEFAULT_KEY),
        )

    @classmethod
    def _in_play(cls, value: Any) -> "ByTenant[Any]":
        """A value sent as one — a form's, a request's: the tenant in play's, or the default
        with none in play."""
        sent = cls()
        sent.set(value)
        return sent

    def _serialized(self, info: SerializationInfo) -> Any:
        """The stored form when a store asks (`STORED`), the tenant in play's value otherwise."""
        context = info.context if isinstance(info.context, Mapping) else {}
        if not context.get(STORED):
            return self.current
        stored: dict[str, Any] = dict(self.values)
        if self.default is not None:
            stored[DEFAULT_KEY] = self.default
        return stored

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source: Any, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        """What pydantic validates and writes. In: a `ByTenant`, or one value — the tenant in
        play's —; the stored form only when a store validates (`STORED`), so a caller never
        writes another company's value by sending the map. Out: the tenant in play's value — the
        stored form for a store. Its JSON schema is one value's: what a client sends and reads.
        """
        held = get_args(source)[0] if get_args(source) else Any
        # A type built at runtime from the declared parameter: no type checker can see it.
        one: TypeAdapter[Any] = TypeAdapter(cast(Any, held | None))
        stored: TypeAdapter[dict[str, Any]] = TypeAdapter(dict[str, cast(Any, held | None)])

        def validated(sent: Any, info: ValidationInfo) -> "ByTenant[Any]":
            if isinstance(sent, cls):
                return sent
            context = info.context if isinstance(info.context, Mapping) else {}
            try:
                if context.get(STORED):
                    return cls._from_stored(
                        stored.validate_python(sent, context=info.context)
                    )
                return cls._in_play(one.validate_python(sent, context=info.context))
            except ValidationError as refused:
                raise ValueError(refused.errors()[0]["msg"]) from refused

        value = core_schema.nullable_schema(handler.generate_schema(held))
        return core_schema.with_info_plain_validator_function(
            validated,
            serialization=core_schema.plain_serializer_function_ser_schema(
                cls._serialized, info_arg=True
            ),
            metadata={"pydantic_js_functions": [lambda _schema, write: write(value)]},
        )


def by_tenant_value(annotation: Any) -> Any | None:
    """The type each tenant's value has, when `annotation` is a `ByTenant` — optional or not —,
    `None` otherwise.

        by_tenant_value(ByTenant[Decimal])           ->  Decimal
        by_tenant_value(ByTenant[Decimal] | None)    ->  Decimal
        by_tenant_value(Decimal)                     ->  None
    """
    optional = get_origin(annotation) in (Union, UnionType)
    for one in get_args(annotation) if optional else (annotation,):
        if get_origin(one) is ByTenant:
            held = get_args(one)
            return held[0] if held else Any
        if one is ByTenant:
            return Any
    return None
