"""`Tenancy` — the doors to the use cases of tenancy. Every behaviour is one use case in
`services/`; a decorator declares it for a whole use case of the bus, a `with` runs it for a
block, `self.tenancy` reaches it from a handler — the same use case behind each door.

    tenancy = Tenancy(memberships=..., catalog=...)
    tenancy.discriminator(Invoice, field="company_id")
    tenancy.on(billing)                              resolved per call; self.tenancy

| Use case | Declared on a use case | In a block, or asked |
|---|---|---|
| isolation | `@tenancy.isolated`, `@tenancy.isolated(when_missing=...)` | `with self.tenancy.isolated():`, `self.tenancy.repository(repo)`, `self.tenancy.criteria(X, c)` |
| a tenant required | `@tenancy.required` | `with self.tenancy.required():` |
| crossing tenants | `@tenancy.without_tenant(reason=...)` | `with self.tenancy.without_tenant(reason=...):` |
| switching tenant | — | `with self.tenancy.with_tenant(t):`, `with self.tenancy.with_tenants([...]):` |
| every tenant | `@tenancy.each_tenant` | `self.tenancy.each(run)` |
| who may | — | `self.tenancy.allows(t)`, `.allowed`, `.active`, `.selected`, `.tenant()` |

The nearest declaration wins and a use case that declares nothing inherits its caller's; called
alone, it is what the bus says — `tenancy.on(bus, when_undeclared=...)`: isolated, watched (the
default) or left alone. Nothing here is required by the rest of the framework, and nothing of it
is required here.
"""

from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, overload

from pydantic import TypeAdapter

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.tenancy.domain.catalog import Tenant, TenantCatalog, TenantStatus
from sincpro_framework.tenancy.domain.discriminator import (
    Shared,
    TenantDiscriminator,
    WhenMissing,
    WhenUndeclared,
)
from sincpro_framework.tenancy.domain.exceptions import TenantNotAllowed
from sincpro_framework.tenancy.domain.identification import TenantIdentifier
from sincpro_framework.tenancy.domain.memberships import Memberships
from sincpro_framework.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.tenancy.services import crossing, fan_out, isolation, switching
from sincpro_framework.tenancy.services.discrimination import Discriminators
from sincpro_framework.tenancy.services.per_tenant import PerTenant
from sincpro_framework.tenancy.services.resolution import CrossTenant, Resolution
from sincpro_framework.tenancy.services.views import IsolatedRepository

if TYPE_CHECKING:
    from sincpro_framework.use_bus import UseFramework

TENANCY_SEQUENCE = -(10**9) + 1
"""Just inside the guard of auth: the tenant is resolved once the caller is known, and before
any interceptor of the project's reads it."""

DECLARED = "__sincpro_tenancy__"
"""The attribute a use case's declaration is held in."""


@dataclass(frozen=True)
class TenantDeclaration:
    """What a use case declared about tenants."""

    isolated: WhenMissing | None = None
    required: bool = False
    across: str | None = None
    """The reason it works across tenants, when it does."""
    each: int | None = None
    """How many tenants at once, when it runs once per tenant."""
    status: TenantStatus = TenantStatus.ACTIVE
    """The tenants it runs once for, when it does — setting new ones up, taking old ones down."""


def _declare[H](handler: H, **declared: Any) -> H:
    """Adds to what `handler` declared — its own declaration, over what it inherits. Only a
    class is declared: an option given in the handler's place is refused with how to name it.
    """
    if not isinstance(handler, type):
        raise ProgrammingError(
            f"a tenancy declaration decorates a use case class, not {handler!r} — options go by "
            "name: @tenancy.each_tenant(concurrency=8), "
            "@tenancy.isolated(when_missing=WhenMissing.SKIP)"
        )
    current = getattr(handler, DECLARED, None) or TenantDeclaration()
    setattr(handler, DECLARED, replace(current, **declared))
    return handler


_entered: ContextVar[tuple[tuple["Door", AbstractContextManager[Any]], ...]] = ContextVar(
    "sincpro_tenancy_entered", default=()
)
"""The blocks entered through a door in the execution in play, the innermost last — one variable
for every door, so entering blocks never grows the context."""


class Door:
    """A use case of tenancy reached two ways: called on a class, it is declared for that whole
    use case; entered with `with`, it runs for the block.

    Context: what a block entered is held per thread and per task, so one door shared by
    concurrent requests never exits another's block."""

    def __init__(
        self,
        run: Callable[[], AbstractContextManager[Any]],
        refused_in_a_block: str | None = None,
        **declared: Any,
    ) -> None:
        self._run = run
        self._refused_in_a_block = refused_in_a_block
        self._declared = declared

    def __call__[H](self, handler: H) -> H:
        return _declare(handler, **self._declared)

    def __enter__(self) -> Any:
        if self._refused_in_a_block is not None:
            raise ProgrammingError(self._refused_in_a_block)
        entered = self._run()
        answered = entered.__enter__()
        _entered.set((*_entered.get(), (self, entered)))
        return answered

    def __exit__(self, *raised: Any) -> Any:
        blocks = _entered.get()
        last = max(at for at, (door, _) in enumerate(blocks) if door is self)
        _entered.set(blocks[:last] + blocks[last + 1 :])
        return blocks[last][1].__exit__(*raised)


class Tenancy:
    """Multi-tenancy for the buses it is put on — every step optional:

    Tenancy()                                       the context names the tenant
    Tenancy(identifiers=[ByHeader(), BySubdomain("app.sincpro.com")])   or the request does
    Tenancy(memberships=..., catalog=...)           what a caller may name, validated
    Tenancy(cross_tenant=lambda: auth.allows(P.SUPPORT))   who may work in any tenant
    Tenancy(catalog=..., hierarchy=True)            a company's branches selected with it
    """

    def __init__(
        self,
        memberships: Memberships | None = None,
        catalog: TenantCatalog | None = None,
        identifiers: Sequence[TenantIdentifier] = (),
        cross_tenant: CrossTenant | None = None,
        hierarchy: bool = False,
        shared: Shared = Shared.NEVER,
    ) -> None:
        """`memberships` says which tenants a subject may name, `catalog` which tenants exist
        and are served; `identifiers` find the tenant when the context names none — the first
        that answers; `cross_tenant` who may work in any tenant, auth's to answer; `hierarchy`
        whether a tenant's branches go with it; `shared` whether an empty tenant is everyone's,
        for what is declared without saying."""
        self.resolution = Resolution(
            memberships, catalog, cross_tenant, identifiers, hierarchy
        )
        self.discriminators = Discriminators(shared)
        self._warned: set[tuple[str, type]] = set()
        """The undecided use cases already logged, with the aggregate each touched."""

    @property
    def memberships(self) -> Memberships | None:
        """The memberships a caller is validated against."""
        return self.resolution.memberships

    @property
    def catalog(self) -> TenantCatalog | None:
        """The tenants this service knows."""
        return self.resolution.catalog

    # --- configuration ------------------------------------------------------------------
    def discriminator(
        self,
        aggregate: type,
        field: str = "tenant_id",
        shared: Shared | None = None,
        criteria: "Callable[[TenantContext], Criteria] | None" = None,
    ) -> None:
        """Declares that `aggregate` — and what inherits it — is partitioned by `field`; an
        empty one everyone's when `shared` says so; `criteria` a rule of the project's own.

            tenancy.discriminator(Invoice)                                  by tenant_id
            tenancy.discriminator(Branch, field="company_id")
            tenancy.discriminator(Project, criteria=lambda tenants: Project.seen_by(tenants))
        """
        self.discriminators.declare(
            aggregate,
            TenantDiscriminator(
                field, shared if shared is not None else self.discriminators.shared, criteria
            ),
        )

    def shared(self, *aggregates: type) -> None:
        """Declares aggregates every tenant reads — a catalog of currencies — though they, or a
        class they inherit, are partitioned."""
        for one in aggregates:
            self.discriminators.declare(one, None)

    # --- the tenant context -------------------------------------------------------------
    @property
    def tenants(self) -> TenantContext:
        """The tenant context of the execution in play — validated, once per execution, by
        whichever door reads it first."""
        return self.resolution.resolved(use_context())

    @property
    def active(self) -> str | None:
        """Where a write goes."""
        return self.tenants.active

    @property
    def selected(self) -> tuple[str, ...]:
        """What a read sees."""
        return self.tenants.selected

    @property
    def allowed(self) -> frozenset[str] | None:
        """What the caller may select — `None` when nothing limits it."""
        return self.resolution.allowed(use_context())

    def allows(self, tenant: str) -> bool:
        """Whether the caller may work in `tenant` — without raising, as `auth.allows`."""
        return self.resolution.allows(use_context(), tenant)

    def tenant(self) -> Tenant | None:
        """The active tenant as the catalog knows it — the record this execution validated."""
        active = self.active
        return None if active is None else self.resolution.record_of(use_context(), active)

    def settings[S](self, shape: type[S], section: str | None = None) -> S:
        """The active tenant's settings read as `shape` — a DTO, a dataclass, a TypedDict — its
        defaults where the tenant says nothing; `section` reads one part of them.
        `TenantRequired` with no active tenant: a default is never taken for a tenant's own.

            self.tenancy.settings(InvoicingSettings, "invoicing").series   ->  "F-ACME"
        """
        context = use_context()
        self.resolution.refuse_without_active(context, self.tenants, "the tenant's settings")
        tenant = self.tenant()
        values: Any = dict(tenant.settings) if tenant is not None else {}
        if section is not None:
            values = values.get(section) or {}
        return TypeAdapter(shape).validate_python(values)

    def per_tenant[T](
        self,
        build: Callable[[Tenant], T],
        max_tenants: int = 256,
        close: Callable[[T], Any] | None = None,
        kind: type | None = None,
    ) -> PerTenant[T]:
        """A resource per tenant — its database, its Odoo, its bucket — built by `build` from the
        tenant's record (`Tenant.placement`); `.current` is the active tenant's, `.routed()` an
        object standing for it wherever the resource is expected — reporting to `isinstance`
        the class `build` is annotated to answer, or `kind`.

            def repository_of(tenant: Tenant) -> Repository:
                return Repository(Database(tenant.placement["url"]))

            billing.add_dependency("repository", tenancy.per_tenant(repository_of).routed())
        """
        return PerTenant(build, self.resolution, max_tenants, close, kind)

    # --- isolation ----------------------------------------------------------------------
    @contextmanager
    def _isolating(
        self, when_missing: WhenMissing, up_front: bool = True
    ) -> Generator[TenantContext]:
        """The isolation use case, with what it does when no tenant is named — over the tenant
        context validated first, on a bus `on(...)` never reached too. Outside an execution,
        where resolution writes nothing, the block opens a scope that names it."""
        context = use_context()
        tenants = self.resolution.resolved(context)
        if tenants == TenantContext.of(context):
            with isolation.isolated(self.discriminators, when_missing, up_front) as isolated:
                yield isolated
            return
        named = {
            ContextKey.TENANT_ID: tenants.active,
            ContextKey.TENANT_IDS: list(tenants.selected),
        }
        with (
            context.scoped(named),
            isolation.isolated(self.discriminators, when_missing, up_front) as isolated,
        ):
            yield isolated

    @overload
    def isolated[H: type](self, handler: H) -> H: ...

    @overload
    def isolated(
        self, handler: None = None, when_missing: WhenMissing = WhenMissing.RAISE
    ) -> Door: ...

    def isolated(
        self, handler: Any = None, when_missing: WhenMissing = WhenMissing.RAISE
    ) -> Any:
        """Isolation: every read narrowed to the selected tenants, every new record stamped with
        the active one, every write outside answered as not found.

            @tenancy.isolated                                   the whole use case
            @tenancy.isolated(when_missing=WhenMissing.SKIP)    no tenant: it does not run
            with self.tenancy.isolated():                       a block
        """
        refused = (
            "WhenMissing.SKIP skips a whole use case (@tenancy.isolated(when_missing=SKIP)); "
            "a block asks `if self.tenancy.active is None: ...` before it"
            if when_missing is WhenMissing.SKIP
            else None
        )
        door = Door(lambda: self._isolating(when_missing), refused, isolated=when_missing)
        return door if handler is None else door(handler)

    def criteria(self, aggregate: type, criteria: Criteria | None = None) -> Criteria:
        """`criteria` with the tenant's AND-ed — the isolation written out, for a read of the
        project's own: `self.repository.measures(Invoice, self.tenancy.criteria(Invoice, c))`.
        An aggregate not partitioned answers `criteria` as given. The execution counts as having
        decided about `aggregate`: a bus that warns about undecided reads says nothing of it.
        """
        given = criteria or Criteria()
        scope = self.discriminators.criteria(aggregate, self.tenants, WhenMissing.RAISE)
        isolation.decided_by_hand(aggregate)
        return given if scope is None else scope.merged_with(given)

    def repository[R](
        self, repository: R, when_missing: WhenMissing = WhenMissing.RAISE
    ) -> R:
        """A view of `repository` whose every call runs isolated; the rest of the use case does
        not. Typed as the repository it wraps."""
        view = IsolatedRepository(repository, lambda: self._isolating(when_missing))
        return view  # type: ignore[return-value]

    # --- a tenant required, crossing, switching, every tenant ---------------------------
    @contextmanager
    def _requiring(self) -> Generator[TenantContext]:
        """The use case of a tenant required, for a block."""
        context = use_context()
        tenants = self.resolution.resolved(context)
        self.resolution.refuse_without_active(context, tenants, "this block")
        yield tenants

    @overload
    def required[H: type](self, handler: H) -> H: ...

    @overload
    def required(self, handler: None = None) -> Door: ...

    def required(self, handler: Any = None) -> Any:
        """The use case, or the block, runs only with an active tenant — `TenantRequired` before it
        starts; nothing is filtered."""
        door = Door(self._requiring, required=True)
        return door if handler is None else door(handler)

    def without_tenant(self, reason: str) -> Door:
        """Across tenants, by name and logged — a use case (`@`) or a block (`with`). Whether the
        caller may is auth's to decide."""
        return Door(lambda: crossing.across_tenants(reason), across=reason)

    def with_tenants(
        self,
        tenants: Iterable[str],
        active: str | None = None,
        branches: bool = False,
        status: TenantStatus = TenantStatus.ACTIVE,
    ) -> AbstractContextManager[TenantContext]:
        """A block that works in these tenants — reading all of them, writing to `active` — and,
        with `branches`, in the active branches under them. What the code names is exact; a
        tenant may also be in `status` — one being set up, or taken down."""
        return switching.working_in(self.resolution, tenants, active, branches, status)

    def with_tenant(
        self,
        tenant: str,
        branches: bool = False,
        status: TenantStatus = TenantStatus.ACTIVE,
    ) -> AbstractContextManager[TenantContext]:
        """A block that works in one tenant — ABP's `CurrentTenant.Change` —, and in its active
        branches with `branches`; with `status`, also while it is in that status — migrating a
        tenant still `PROVISIONING`, exporting one `OFFBOARDED`."""
        return switching.working_in(self.resolution, [tenant], tenant, branches, status)

    def each(
        self,
        run: Callable[[], Any],
        tenants: Iterable[str] | None = None,
        concurrency: int = 1,
        status: TenantStatus = TenantStatus.ACTIVE,
    ) -> dict[str, Any]:
        """`run` once per tenant — every one of the catalog in `status` when none are named,
        the active ones by default —, `concurrency` at a time; `{tenant: answer}`. Above one,
        each tenant commits on its own: never inside a unit of work holding the rows they
        write."""
        return fan_out.each(self.resolution, run, tenants, concurrency, status)

    @overload
    def each_tenant[H: type](self, handler: H) -> H: ...

    @overload
    def each_tenant[H: type](
        self,
        handler: None = None,
        concurrency: int = 1,
        status: TenantStatus = TenantStatus.ACTIVE,
    ) -> Callable[[H], H]: ...

    def each_tenant(
        self,
        handler: Any = None,
        concurrency: int = 1,
        status: TenantStatus = TenantStatus.ACTIVE,
    ) -> Any:
        """The use case runs once per tenant of the catalog in `status` — the active ones by
        default —, each in its own tenant context, `concurrency` at a time: a cron's work for
        every customer. It answers nothing: an answer per tenant is `self.tenancy.each(run)`.
        Above one, each tenant commits on its own: never inside a unit of work holding the rows
        they write.

            @tenancy.each_tenant
            @tenancy.each_tenant(concurrency=8)
            @tenancy.each_tenant(status=TenantStatus.PROVISIONING)    setting new ones up
        """
        if handler is None:
            return lambda one: _declare(one, each=concurrency, status=status)
        return _declare(handler, each=concurrency, status=status)

    # --- what the bus runs --------------------------------------------------------------
    def _run(
        self,
        declared: TenantDeclaration,
        name: str,
        dto: Any,
        call_next: Callable[[Any], Any],
    ) -> Any:
        """One execution, as its use case declared.

        1. Every tenant: once per tenant, each run as the rest declares.
        2. Across tenants: the tenant filter off, logged.
        3. A tenant required: refused before it runs when none is active.
        4. Isolated: skipped when it skips and no tenant is named; else isolated.
        Final: the use case — no longer watched as its caller is, having declared.
        """
        if declared.each is not None:
            once = replace(declared, each=None)

            def run_once() -> None:
                if self._run(once, name, dto, call_next) is not None:
                    raise ProgrammingError(
                        f"{name} runs once per tenant and answers nothing; collect an answer "
                        "per tenant with self.tenancy.each(...)"
                    )

            self.each(run_once, concurrency=declared.each, status=declared.status)
            return None
        with isolation.unwatched():
            if declared.across is not None:
                with crossing.across_tenants(declared.across):
                    return call_next(dto)
            if declared.required:
                self.resolution.refuse_without_active(use_context(), self.tenants, name)
            if declared.isolated is not None:
                if isolation.skips(declared.isolated):
                    return None
                with self._isolating(declared.isolated):
                    return call_next(dto)
            return call_next(dto)

    def _attach(self, bus: "UseFramework", when_undeclared: WhenUndeclared) -> None:
        """What `on(bus)` wires, and every generation of the bus wires again: the interceptor
        that resolves the tenant and runs what the use case declared, and `self.tenancy`."""

        def resolve_tenant(dto: Any, call_next: Callable[[Any], Any]) -> Any:
            """Context: a tenant the caller may not use is refused — unless the use case names
            its own tenants (across them, once per tenant): then it runs without it.

            1. The tenant context resolved and validated.
            2. Declared: run as the use case declared (`_run`).
            3. Undeclared, inside an execution that decided already: it inherits that.
            Final: undeclared and alone — as the bus says: isolated (refused only when it touches
            something partitioned with no tenant), watched, or left as written.
            """
            handler = bus.handler_of(type(dto))
            declared = getattr(handler, DECLARED, None)
            context = use_context()
            try:
                self.resolution.resolved(context)
            except TenantNotAllowed as refusal:
                if declared is None or (declared.across is None and declared.each is None):
                    raise
                self.resolution.dropped(context, refusal)
            name = getattr(handler, "__name__", "the use case")
            with isolation.extended(self.discriminators):
                if declared is not None:
                    return self._run(declared, name, dto, call_next)
                if when_undeclared is WhenUndeclared.IGNORE or isolation.decided():
                    return call_next(dto)
                if when_undeclared is WhenUndeclared.ISOLATE:
                    with self._isolating(WhenMissing.RAISE, up_front=False):
                        return call_next(dto)
                with isolation.watched(
                    self.discriminators, f"{bus.name}.{name}", self._warned
                ):
                    return call_next(dto)

        bus.interceptor(sequence=TENANCY_SEQUENCE)(resolve_tenant)
        bus.add_dependency("tenancy", self)

    def on(
        self, bus: "UseFramework", when_undeclared: WhenUndeclared = WhenUndeclared.WARN
    ) -> "Tenancy":
        """Resolves and validates the tenant context of every execution of `bus`, runs what its
        use cases declare, and injects this object in its handlers as `self.tenancy`.
        `when_undeclared` is what a use case that declares nothing gets, called alone:

            tenancy.on(billing)                                        WARN — logged, as written
            tenancy.on(billing, when_undeclared=WhenUndeclared.ISOLATE)   isolated
            tenancy.on(billing, when_undeclared=WhenUndeclared.IGNORE)    as written, nothing said
        """
        bus.extend(lambda one: self._attach(one, when_undeclared))
        return self
