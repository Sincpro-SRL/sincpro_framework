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
| switching tenant, for a block | — | `with self.tenancy.with_tenant(t):`, `with_tenant(dto.company, validated=True)`, `with_tenants([...])` |
| switching the caller's session | the built-in `SwitchTenant` | `self.tenancy.switch_session(t)` |
| every tenant | `@tenancy.each_tenant` | `self.tenancy.each(run)` |
| who may | — | `self.tenancy.allows(t)`, `.allowed`, `.active`, `.selected`, `.tenant()` |
| a tenant's lifecycle, told | the built-in `PutTenant` | `self.tenancy.put_tenant(tenant)` |

The nearest declaration wins and a use case that declares nothing inherits its caller's; called
alone, it is what the bus says — `tenancy.on(billing, when_undeclared=...)`: isolated (the
default), watched or left alone. Nothing here is required by the rest of the framework, and
nothing of it is required here.
"""

from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager, nullcontext
from contextvars import ContextVar
from datetime import timedelta
from typing import TYPE_CHECKING, Any, overload

from sincpro_framework.context import use_context
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.plugins.auth import select_tenants
from sincpro_framework.plugins.tenancy.adapters.support import SupportAccesses
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.active_tenants import ActiveTenants
from sincpro_framework.plugins.tenancy.domain.catalog import (
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.declaration import TenantDeclaration
from sincpro_framework.plugins.tenancy.domain.description import TenancyDescription
from sincpro_framework.plugins.tenancy.domain.discriminator import (
    Shared,
    TenantDiscriminator,
    WhenMissing,
    WhenUndeclared,
)
from sincpro_framework.plugins.tenancy.domain.events import EventPublisher
from sincpro_framework.plugins.tenancy.domain.identification import TenantIdentifier
from sincpro_framework.plugins.tenancy.domain.identity_tenant import (
    IdentityTenant,
    IdentityTenantPolicy,
)
from sincpro_framework.plugins.tenancy.domain.memberships import Memberships
from sincpro_framework.plugins.tenancy.domain.sessions import TenantSessions
from sincpro_framework.plugins.tenancy.domain.support import SupportAccess
from sincpro_framework.plugins.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.plugins.tenancy.services import (
    crossing,
    description,
    fan_out,
    isolation,
    lifecycle,
    session_switch,
    support_access,
    switching,
    tenant_settings,
)
from sincpro_framework.plugins.tenancy.services.discrimination import Discriminators
from sincpro_framework.plugins.tenancy.services.interception import TenantInterceptor
from sincpro_framework.plugins.tenancy.services.migrations_per_tenant import (
    MigrationsPerTenant,
)
from sincpro_framework.plugins.tenancy.services.per_tenant import PerTenant
from sincpro_framework.plugins.tenancy.services.resolution import CrossTenant, Resolution
from sincpro_framework.plugins.tenancy.services.tenancies import tenancies
from sincpro_framework.plugins.tenancy.services.views import IsolatedRepository

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.data_layer.migrations import Migrations

TENANCY_SEQUENCE = -(10**9) + 1
"""Just inside the guard of auth: the tenant is resolved once the caller is known, and before
any interceptor of the project's reads it."""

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
        declared_into: set[type],
        refused_in_a_block: str | None = None,
        **declared: Any,
    ) -> None:
        self._run = run
        self._declared_into = declared_into
        self._refused_in_a_block = refused_in_a_block
        self._declared = declared

    def __call__[H: type](self, handler: H) -> H:
        TenantDeclaration.add(handler, **self._declared)
        self._declared_into.add(handler)
        return handler

    def __enter__(self) -> Any:
        if self._refused_in_a_block is not None:
            raise exceptions.ProgrammingError(self._refused_in_a_block)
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
    Tenancy(catalog=..., publisher=Publisher(queue))   a tenant's changes and support access told
    Tenancy(memberships=..., support=SupportAccesses(store))   support let in for a reason, a while
    Tenancy(memberships=..., sessions=issuer)       a member who leaves is signed out of it, and
                                                    moves its session to another of its own
    Tenancy(memberships=..., active_tenants=KeyValueActiveTenants())   the same choice remembered
                                                    for sessions somebody else issues
    Tenancy(memberships=..., identity_tenant=IdentityTenant.DEFAULT)   the caller names another
                                                    of its tenants than its token's
    """

    def __init__(
        self,
        memberships: Memberships | None = None,
        catalog: TenantCatalog | None = None,
        identifiers: Sequence[TenantIdentifier] = (),
        cross_tenant: CrossTenant | None = None,
        hierarchy: bool = False,
        shared: Shared = Shared.NEVER,
        publisher: EventPublisher | None = None,
        support: SupportAccesses | None = None,
        sessions: TenantSessions | None = None,
        active_tenants: ActiveTenants | None = None,
        identity_tenant: IdentityTenantPolicy = IdentityTenant.FIXED,
    ) -> None:
        """`memberships` says which tenants a subject may name, `catalog` which tenants exist
        and are served; `identifiers` find the tenant when the context names none — the first
        that answers; `cross_tenant` who may work in any tenant, auth's to answer; `hierarchy`
        whether a tenant's branches go with it; `shared` whether an empty tenant is everyone's,
        for what is declared without saying; `publisher` where what happened to a tenant is
        told — added, its status changed, entered by someone of no membership there; `support`
        the support accesses that let a caller into a tenant for a reason, until each ends;
        `sessions` where a member who leaves a tenant is signed out of it, and where its session
        is moved to another — auth's `TokenIssuer`; `active_tenants` where the tenant a person
        chose is remembered instead, whoever issued the session; `identity_tenant` whether the
        tenant of a credential is the only one its calls work in, or where they start."""
        self.resolution: Resolution = Resolution(
            memberships,
            catalog,
            cross_tenant,
            identifiers,
            hierarchy,
            publisher,
            support,
            active_tenants,
            identity_tenant,
        )
        self.sessions = sessions
        self.discriminators: Discriminators = Discriminators(
            shared, self.resolution.ancestors
        )
        self._warned: set[tuple[str, type]] = set()
        """The undecided use cases already logged, with the aggregate each touched."""
        self._bounded_contexts: list[tuple[BoundedContext, WhenUndeclared]] = []
        """The buses it is on, with what their undeclared use cases get."""
        self._declared: set[type] = set()
        """The use cases declared through its decorators."""

    @property
    def memberships(self) -> Memberships | None:
        """The memberships a caller is validated against."""
        return self.resolution.memberships

    @property
    def catalog(self) -> TenantCatalog | None:
        """The tenants this service knows."""
        return self.resolution.catalog

    @property
    def publisher(self) -> EventPublisher | None:
        """Where what happened to a tenant is told."""
        return self.resolution.publisher

    @property
    def support(self) -> SupportAccesses | None:
        """The support accesses open now."""
        return self.resolution.support

    # --- configuration ------------------------------------------------------------------
    def discriminator(
        self,
        aggregate: type,
        field: str = "tenant_id",
        shared: Shared | None = None,
        criteria: "Callable[[TenantContext], Criteria] | None" = None,
        read_by_branches: bool = False,
        mutable: bool = False,
        refers_across: Sequence[str] = (),
    ) -> None:
        """Declares that `aggregate` — and what inherits it — is partitioned by `field`; an
        empty one everyone's when `shared` says so — written by every tenant, or read-only;
        `criteria` a rule of the project's own; `read_by_branches`, a company's records read in
        the branches under it; `mutable`, a stored record that may change tenant inside an
        isolation selecting both — otherwise it moves only across tenants; `refers_across`, the
        fields that may name another tenant's record — every other `EntityID[X]` of a
        partitioned X names a record its tenant reaches.

            tenancy.discriminator(Invoice)                                  by tenant_id
            tenancy.discriminator(Branch, field="company_id")
            tenancy.discriminator(Currency, shared=Shared.READ_ONLY_WHEN_EMPTY)
            tenancy.discriminator(Account, field="company_id", read_by_branches=True)
            tenancy.discriminator(Purchase, refers_across=["source_sale_id"])
            tenancy.discriminator(Project, criteria=lambda tenants: Project.seen_by(tenants))
        """
        if read_by_branches and self.resolution.catalog is None:
            raise exceptions.ProgrammingError(
                f"{aggregate.__name__} is read by branches, and branches are read from the "
                "catalog — Tenancy(catalog=...)"
            )
        self.discriminators.declare(
            aggregate,
            TenantDiscriminator(
                field,
                shared if shared is not None else self.discriminators.shared,
                criteria,
                read_by_branches=read_by_branches,
                mutable=mutable,
                refers_across=tuple(refers_across),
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
        return tenant_settings.read(self.resolution, shape, section)

    def put_tenant(self, tenant: Tenant) -> TenantStatus | None:
        """Adds `tenant` to the catalog, or replaces the one of its id, and tells the publisher
        what changed (`TenantAdded`, `TenantStatusChanged`) — the door a provisioning listens
        behind. Answers the status it had; `None` when it was added.

            self.tenancy.put_tenant(replace(self.tenancy.tenant(), status=TenantStatus.ACTIVE))
        """
        catalog = self.catalog
        if catalog is None:
            raise exceptions.ProgrammingError(
                "put_tenant writes the tenant catalog and Tenancy has none — "
                "Tenancy(catalog=...)"
            )
        return lifecycle.put(catalog, tenant, self.publisher)

    def leave(self, subject: str, tenant: str) -> None:
        """`subject` taken out of `tenant`: its membership ended and — with `sessions` — its
        sessions working there signed out at once (`TokenIssuer.revoke_subject(subject,
        tenant=...)`); its other tenants untouched. The memberships' port written by hand
        (`memberships.leave`) signs nobody out.

            tenancy.leave("user:ana", "globex")
        """
        memberships = self.memberships
        if memberships is None:
            raise exceptions.ProgrammingError(
                "a member leaves the memberships — Tenancy(memberships=...)"
            )
        lifecycle.left(memberships, self.sessions, subject, tenant)

    def switch_session(self, tenant: str) -> str | None:
        """The caller's session moved to `tenant`, another of its own, from its next call on —
        with the same credential, whatever client it is; the call in play ends where it began.
        Answers the tenant it worked in. `TenantNotAllowed` for a tenant the caller may not work
        in, one that is not served, or a credential with no session.

            self.tenancy.switch_session("globex")   ->  "acme"
        """
        return session_switch.switched(self.resolution, self.sessions, tenant)

    def open_support_access(
        self, tenant: str, reason: str, lasting: timedelta = timedelta(minutes=30)
    ) -> SupportAccess:
        """The caller in play let into `tenant` — of which it is no member — for `reason`, until
        `lasting` from now: a support agent of the platform entering a customer's tenant to help
        it. Refused again once it ends or is closed; every execution in it is recorded with the
        reason (`TenantEnteredAcross`), and `SupportAccessOpened` is told. Who may open one is
        auth's: guard the use case that calls it.

            self.tenancy.open_support_access("acme", "ticket #4127: the invoice will not print")
        """
        return support_access.opened(self.resolution, tenant, reason, lasting)

    def close_support_access(self, tenant: str) -> None:
        """The caller's support access to `tenant` ended now — `SupportAccessClosed` told."""
        support_access.closed(self.resolution, tenant)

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

    def migrations(
        self, migrations_of: Callable[[Tenant], "Migrations"]
    ) -> MigrationsPerTenant:
        """Each tenant's own stores migrated tenant by tenant — `migrations_of(tenant)` answers
        the `Migrations` of one, on its database: what a deploy runs for every customer, and
        what a command line reaches with `--tenant` / `--every-tenant`. One tenant that stops
        never stops the others.

            tenants = tenancy.migrations(lambda tenant: billing_migrations(databases.of(tenant.id)))
            tenants.upgrade()                                          every active tenant
            tenants.upgrade(tenants=["nuevo"], status=TenantStatus.PROVISIONING)
            tenants.status()                                           where each one stands
            command_line(migrations, tenants=tenants)
        """
        return MigrationsPerTenant(self.resolution, migrations_of)

    # --- isolation ----------------------------------------------------------------------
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
        door = Door(
            lambda: isolation.isolated_in(self.resolution, self.discriminators, when_missing),
            self._declared,
            refused,
            isolated=when_missing,
        )
        return door if handler is None else door(handler)

    def criteria(self, aggregate: type, criteria: Criteria | None = None) -> Criteria:
        """`criteria` with the tenant's AND-ed — the isolation written out, for a read of the
        project's own: `self.repository.measures(Invoice, self.tenancy.criteria(Invoice, c))`.
        An aggregate not partitioned answers `criteria` as given. The execution counts as having
        decided about `aggregate`: a bus that warns about undecided reads says nothing of it.
        """
        return isolation.tenant_criteria(
            self.discriminators, self.tenants, aggregate, criteria or Criteria()
        )

    def repository[R](
        self, repository: R, when_missing: WhenMissing = WhenMissing.RAISE
    ) -> R:
        """A view of `repository` whose every call runs isolated; the rest of the use case does
        not. Typed as the repository it wraps."""
        view = IsolatedRepository(
            repository,
            lambda: isolation.isolated_in(self.resolution, self.discriminators, when_missing),
        )
        return view  # type: ignore[return-value]

    # --- a tenant required, crossing, switching, every tenant ---------------------------
    @overload
    def required[H: type](self, handler: H) -> H: ...

    @overload
    def required(self, handler: None = None) -> Door: ...

    def required(self, handler: Any = None) -> Any:
        """The use case, or the block, runs only with an active tenant — `TenantRequired` before it
        starts; nothing is filtered."""
        door = Door(
            lambda: nullcontext(self.resolution.require(use_context(), "this block")),
            self._declared,
            required=True,
        )
        return door if handler is None else door(handler)

    def without_tenant(self, reason: str) -> Door:
        """Across tenants, by name and logged — a use case (`@`) or a block (`with`). Whether the
        caller may is auth's to decide."""
        return Door(lambda: crossing.across_tenants(reason), self._declared, across=reason)

    def with_tenants(
        self,
        tenants: Iterable[str],
        active: str | None = None,
        branches: bool = False,
        status: TenantStatus = TenantStatus.ACTIVE,
        validated: bool = False,
    ) -> AbstractContextManager[TenantContext]:
        """A block that works in these tenants — reading all of them, writing to `active` — and,
        with `branches`, in the active branches under them. What the code names is exact; a
        tenant may also be in `status` — one being set up, or taken down. `validated` judges
        them as the caller's word first, as `with_tenant` does."""
        return switching.working_in(
            self.resolution, tenants, active, branches, status, validated
        )

    def with_tenant(
        self,
        tenant: str,
        branches: bool = False,
        status: TenantStatus = TenantStatus.ACTIVE,
        validated: bool = False,
    ) -> AbstractContextManager[TenantContext]:
        """A block that works in one tenant — ABP's `CurrentTenant.Change` —, and in its active
        branches with `branches`; with `status`, also while it is in that status — migrating a
        tenant still `PROVISIONING`, exporting one `OFFBOARDED`.

        What the code names is the code's decision. A tenant read from the request — a DTO's
        company — is the caller's word: `validated=True` judges it first, as an entrance does
        (Odoo's `with_company`) — `TenantNotAllowed` outside the caller's memberships or not
        served.

            with self.tenancy.with_tenant("acme"):                           the code's decision
            with self.tenancy.with_tenant(dto.company, validated=True):      the caller's word
        """
        return switching.working_in(
            self.resolution, [tenant], tenant, branches, status, validated
        )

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
        door = Door(
            nullcontext,
            self._declared,
            "a block cannot run once per tenant — self.tenancy.each(run)",
            each=concurrency,
            status=status,
        )
        return door if handler is None else door(handler)

    # --- what the bus runs --------------------------------------------------------------
    def _attach(
        self, bounded_context: "BoundedContext", when_undeclared: WhenUndeclared
    ) -> None:
        """What `on(billing)` wires, and every generation of the bus wires again: the interceptor
        that resolves the tenant and runs what each use case declared — asked by the guard of
        auth too, when there is one —, and `self.tenancy`."""
        interceptor = TenantInterceptor(
            bounded_context,
            self.resolution,
            self.discriminators,
            when_undeclared,
            self._warned,
        )
        bounded_context.interceptor(sequence=TENANCY_SEQUENCE)(interceptor)
        select_tenants(bounded_context, interceptor)
        bounded_context.add_dependency("tenancy", self)
        tenancies[bounded_context] = (self, when_undeclared)

    def on(
        self,
        bounded_context: "BoundedContext",
        when_undeclared: WhenUndeclared = WhenUndeclared.ISOLATE,
    ) -> "Tenancy":
        """Resolves and validates the tenant context of every execution of `bounded_context`,
        runs what its use cases declare, and injects this object in its handlers as
        `self.tenancy`. `when_undeclared` is what a use case that declares nothing gets, called
        alone:

            tenancy.on(billing)                                        ISOLATE — isolated
            tenancy.on(billing, when_undeclared=WhenUndeclared.WARN)   as written, logged once
            tenancy.on(billing, when_undeclared=WhenUndeclared.IGNORE) as written, nothing said
        """
        self._bounded_contexts.append((bounded_context, when_undeclared))
        bounded_context.extend(lambda one: self._attach(one, when_undeclared))
        return self

    # --- what it says about itself ------------------------------------------------------
    @classmethod
    def of(cls, bounded_context: "BoundedContext") -> "Tenancy | None":
        """The `Tenancy` on `bounded_context`, or `None` when none is — what a wire asks to
        publish what each use case decided, as `AccessControl.of(billing)` for auth."""
        found = tenancies.get(bounded_context)
        return found[0] if found is not None and isinstance(found[0], Tenancy) else None

    def decision_of(self, bounded_context: "BoundedContext", command: type) -> str | None:
        """What it does with `command` on `bounded_context`, in `describe()`'s words — what a
        wire publishes beside the operation (`x-sincpro-tenancy`).

            Tenancy.of(billing).decision_of(billing, CommandIssueInvoice)   ->  "isolated"
        """
        return description.decision_of(bounded_context, command)

    def describe(self) -> TenancyDescription:
        """Everything this tenancy decides and where — read without building a bus: for an admin
        screen, an audit, an agent writing code.

            tenancy.describe().use_cases
                ->  {"billing.CommandIssueInvoice": "isolated",
                     "billing.QueryCurrencies": "undeclared: isolated by the bus"}
        """
        return description.describe(
            self._bounded_contexts, self.discriminators, self.resolution
        )

    def find_problems(self) -> list[str]:
        """What would not work as declared — a use case declared on no bus this tenancy is on,
        declarations that cancel each other, a run per tenant with no catalog, an aggregate
        partitioned by a field it does not hold. Empty when the wiring is sound: what a test
        asserts.

            assert tenancy.find_problems() == []
        """
        return description.find_problems(
            self._bounded_contexts, self._declared, self.discriminators, self.resolution
        )
