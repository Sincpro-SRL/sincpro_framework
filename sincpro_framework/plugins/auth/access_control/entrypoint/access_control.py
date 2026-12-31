"""`AccessControl`: who is calling, and what they may do — declared on the use cases and hooks,
decided by the providers, applied by the guard.

    auth = AccessControl[BillingPermission](providers=[OdooProvider(...)])
    auth.on(billing)                   # every use case of the bus; `self.auth` in its handlers
    auth.on(billing_hooks)             # every hook of the collection

    @billing.feature(CommandIssueInvoice)
    @auth.requires(BillingPermission.ISSUE_INVOICE)
    class IssueInvoice(Feature):
        auth: AccessControl[BillingPermission]

        def execute(self, dto):
            if self.auth.allows(BillingPermission.READ_CREDIT):      # an optional step
                ...

Context: open unless it says otherwise — a use case or hook that declares nothing runs for
anyone; `authenticated` and `requires` restrict it, and `@entrypoints.internal` takes a use case
off every entrypoint. `enabled=False` checks nothing at all. Who acts is
`security.identity`; an entrypoint that verified the caller with `authenticate(...)` opens
`security.as_identity(...)`. The provider that authenticated an identity is the one asked about it; an
identity opened by hand — a test, in-process code — answers with its `permissions`.
"""

import inspect
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sincpro_framework.ddd.entity.presentation import Fields, field_name
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.plugins.auth.access_control.adapters.access_policies import (
    KeyValueAccessPolicies,
)
from sincpro_framework.plugins.auth.access_control.domain.access import DeclarationRegistry
from sincpro_framework.plugins.auth.access_control.domain.access_policies import (
    AccessPolicyStore,
)
from sincpro_framework.plugins.auth.access_control.domain.data_access import (
    FieldRule,
    RecordCondition,
    RecordRule,
)
from sincpro_framework.plugins.auth.access_control.entrypoint.runtime_policies import (
    RuntimePolicies,
)
from sincpro_framework.plugins.auth.access_control.services import authentication, description
from sincpro_framework.plugins.auth.access_control.services.data_access import RecordRules
from sincpro_framework.plugins.auth.access_control.services.decisions import Decisions
from sincpro_framework.plugins.auth.access_control.services.guard_registry import (
    GuardRegistry,
    rewire_checks,
)
from sincpro_framework.plugins.auth.access_control.services.guarded_bounded_contexts import (
    find_guarding,
    guarded_bounded_contexts,
)
from sincpro_framework.plugins.auth.administration.domain.policy import AdministrationPolicy
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.events import EventPublisher
from sincpro_framework.plugins.auth.common.domain.identity import Credentials, Identity
from sincpro_framework.plugins.auth.common.domain.permissions import (
    OPEN,
    AccessCall,
    AccessDeclaration,
    AccessDescription,
    AccessRequirement,
    AnyOf,
    AssuranceRequirement,
    ByField,
    DeclarationKind,
    Permission,
    RoleRequirement,
    Rule,
    WhenDenied,
)
from sincpro_framework.plugins.auth.common.domain.provider import AuthProvider
from sincpro_framework.plugins.auth.common.infrastructure.security_context import (
    current_identity,
)
from sincpro_framework.sincpro_logger import logger

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.ddd.criteria import Criteria
    from sincpro_framework.ddd.repositories.hooks import Hooks


POLICY_CHECK = "access policies"
"""The name `describe()` and a refusal give the check of `policies`."""


def _declared_at() -> str:
    """`path:line` of the first call outside the framework on the stack — the project's line
    that declared a rule; `""` when there is none.

        # billing/infrastructure/access.py, line 12:  access.record_rule(Payment, …)
        _declared_at()   ->  "/…/billing/infrastructure/access.py:12"

    Context: each frame names its module in its own globals, so the walk reads no source file.
    """
    frame = inspect.currentframe()
    frame = frame.f_back if frame is not None else None
    while frame is not None:
        name = frame.f_globals.get("__name__") or ""
        if not frame.f_code.co_filename.startswith("<") and not (
            name == "sincpro_framework" or name.startswith("sincpro_framework.")
        ):
            return f"{frame.f_code.co_filename}:{frame.f_lineno}"
        frame = frame.f_back
    return ""


class AccessControl[P: Permission]:
    """The one object a bounded context guards itself with — declare, authenticate, decide.

    Context: `P` is the context's own `Permission` enum, so `requires`, `allows` and `check`
    accept only its members and a typo is a type error. The object is the decorator source
    (`requires`, `authenticated`), the entrypoints' authenticator (`authenticate`,
    `challenges`, `credentials_for`), the handlers' `self.auth` (`allows`, `check`,
    `permitted`, `scope_of`) and the auditor (`verify`, `describe`).

        auth = AccessControl[BillingPermission](providers=[jwt, api_keys])
        auth.on(billing)
        auth.verify()     ->  []    # everything declared runs on a bus it guards

    Context: the class itself knows which object guards each bus (`of`, `guarding`), so an
    entrypoint finds the one of the bus it dispatches to with no argument to pass.
    """

    def __init__(
        self,
        providers: AuthProvider | Sequence[AuthProvider] = (),
        enabled: bool = True,
        clock: Callable[[], float] = time.time,
        publisher: EventPublisher | None = None,
        policies: bool | AccessPolicyStore = False,
        administration: AdministrationPolicy | None = None,
    ) -> None:
        """`providers` are tried in order to authenticate a call; `enabled=False` checks
        nothing — a local environment, a test that is not about access. `publisher` is told
        every refused call (`AccessRefused`) and every access policy added or
        released.

        `policies=True` lets administrators require more of a use case without a deploy —
        `auth.policies` — stored on the context's store, or on the `AccessPolicyStore` given;
        `administration` bounds who may (`DelegatedAdministration()` when not given).

            AccessControl(providers=jwt).providers            ->  (jwt,)
            AccessControl(providers=[jwt, api_keys]).providers  ->  (jwt, api_keys)
            AccessControl(enabled=False)    ->  guards nothing; `on` warns it is disabled

        It starts with no declaration, no bus and no hooks guarded — `on` adds them.
        """
        self.providers: tuple[AuthProvider, ...] = (
            (providers,) if isinstance(providers, AuthProvider) else tuple(providers)
        )
        self.enabled = enabled
        self.clock = clock
        self.publisher = publisher
        self.declarations: DeclarationRegistry = DeclarationRegistry()
        self.checks: list[Rule] = []
        """What `every_call` registered — asked on every call of every bus guarded."""
        self.record_rules: dict[type, list[RecordRule]] = {}
        """Which records of each aggregate a caller reads and writes — `record_rule`."""
        self.field_rules: dict[type, list[FieldRule]] = {}
        """Which fields of each aggregate a caller reads and changes — `field_rule`."""
        self._decisions = Decisions(self)
        self._guards = GuardRegistry(self)
        self._policies: RuntimePolicies | None = None
        self._policy_check: Rule | None = None
        """The `every_call` check of `policies` — swapped by identity in a copy `using` makes."""
        if policies:
            self._policies = RuntimePolicies(
                self,
                KeyValueAccessPolicies() if policies is True else policies,
                policy=administration,
                publisher=publisher,
            )
            self._policy_check = Rule(POLICY_CHECK, self._policies.check)
            self.checks.append(self._policy_check)

    @classmethod
    def of(cls, bounded_context: "BoundedContext") -> "AccessControl[Any] | None":
        """The `AccessControl` guarding `bounded_context`, or `None` when nothing does — an
        entrypoint then leaves the identity as it found it."""
        found = guarded_bounded_contexts.get(bounded_context)
        return found if isinstance(found, AccessControl) else None

    @classmethod
    def guarding(cls, bounded_context: str) -> "list[AccessControl[Any]]":
        """Every `AccessControl` of this process, those guarding `bounded_context` first —
        what a call to the service hosting `bounded_context` asks for the credentials it sends.

            # auth_b guards the "billing" bus, auth_s the "sales" bus and its generations
            AccessControl.guarding("sales")     ->  [auth_s, auth_b]
            AccessControl.guarding("payroll")   ->  [auth_b, auth_s]    # as registered

        Context: an `AccessControl` guarding several buses — the generations `fresh()` makes —
        is listed once, where it first appears.
        """
        return [
            one for one in find_guarding(bounded_context) if isinstance(one, AccessControl)
        ]

    @property
    def needs_body(self) -> bool:
        """Whether a provider reads the request's raw body — a webhook signature — so the
        entrypoints hand it over; no wire reads it otherwise."""
        return any(one.needs_body for one in self.providers)

    @classmethod
    def any_needs_body(cls) -> bool:
        """Whether any `AccessControl` of this process reads bodies — what an entrypoint that
        does not know its bus yet asks before it reads one."""
        return any(access.needs_body for access in list(guarded_bounded_contexts.values()))

    @property
    def identity(self) -> Identity:
        """Who the execution in progress acts as — never `None`."""
        return current_identity()

    # Declaring

    def requires[T: type](
        self,
        *requirements: P | str | AccessRequirement,
        when_denied: WhenDenied = WhenDenied.RAISE,
    ) -> Callable[[T], T]:
        """Every requirement listed, and every other `requires` stacked on the same class, is
        needed — `any_of` for one among several, `role` for a group, `rule` for a check of the
        project's own. On a Feature, an ApplicationService or a Hook.

            @auth.requires(BillingPermission.ISSUE_INVOICE)   ->  "billing.invoice.issue"
            @auth.requires(auth.role("billing.manager"), auth.rule("own", is_own))
                ->  "role billing.manager and own"
            @auth.requires(READ, when_denied=WhenDenied.SKIP)
                ->  "billing.read (else skipped)"
            auth.requires()   ->  raises ProgrammingError("requires() names at least one ...")

        The class is returned as it was, its declaration stored in `declarations`. A requirement
        that reads `open` or `authenticated` is declared all the same, with a warning: the
        descriptions (`describe()`, the manifest, OpenAPI) would read it as declaring nothing,
        or anybody authenticated.
        """
        if not requirements:
            raise exceptions.ProgrammingError("requires() names at least one requirement")
        said = " and ".join(str(one) for one in requirements)
        if said in (OPEN, DeclarationKind.AUTHENTICATED):
            logger.warning(
                "a requirement reads as what a use case that declares it is described: rename "
                "the permission or the rule",
                requirement=said,
            )

        def declared(cls: T) -> T:
            return self.declarations.add(
                cls,
                AccessDeclaration(DeclarationKind.REQUIRES, tuple(requirements), when_denied),
            )

        return declared

    def by_field(
        self, field: str, permissions: Mapping[Any, P | AccessRequirement]
    ) -> ByField:
        """A requirement the Command's own `field` chooses — for `requires`: a value it does not
        name is refused; asked with no Command (`may_run`, a catalog), it is one among them.
        A value may name any requirement: a permission, a role, a rule, an `any_of`.

            @auth.requires(auth.by_field("direction", {
                Direction.INBOUND: FinancePermission.RECEIVE,
                Direction.OUTBOUND: auth.any_of(FinancePermission.PAY, own_payment),
            }))
        """
        if not permissions:
            raise exceptions.ProgrammingError("by_field() names at least one requirement")
        return ByField(field, tuple(permissions.items()))

    def assurance(
        self,
        acr: Iterable[str] = (),
        methods: Iterable[str] = (),
        max_age: timedelta | None = None,
    ) -> AssuranceRequirement:
        """A requirement on how the caller authenticated — for `requires`: a step-up (RFC 9470).
        Refused with `Unauthenticated(step_up=…, max_age=…)`, never 403: the caller can meet it
        by authenticating again.

            @auth.requires(BillingPermission.APPROVE_PAYMENT,
                           auth.assurance(methods={"mfa"}, max_age=timedelta(minutes=5)))
        """
        return AssuranceRequirement(tuple(acr), frozenset(methods), max_age)

    def any_of(self, *requirements: P | AccessRequirement) -> AnyOf:
        """A requirement met by one of `requirements` — permissions, roles, rules — for
        `requires`, `allows` and `check`.

            @auth.requires(auth.any_of(BillingPermission.ISSUE, BillingPermission.ADMIN))
            @auth.requires(auth.any_of(auth.rule("its owner", is_owner), auth.role("admin")))
        """
        if not requirements:
            raise exceptions.ProgrammingError("any_of() names at least one requirement")
        return AnyOf(tuple(requirements))

    def authenticated[T: type](self, cls: T) -> T:
        """Anyone authenticated, whatever they may do."""
        return self.declarations.add(cls, AccessDeclaration(DeclarationKind.AUTHENTICATED))

    def role(self, *roles: str) -> RoleRequirement:
        """A requirement met by holding one of `roles` — Odoo's `groups=`, for `requires`,
        `allows` and `check`. The roles are the identity's, their closure when a `GrantResolver`
        resolved them: a manager holds the clerk role its level implies.

            @auth.requires(auth.role("billing.manager", "billing.admin"))
        """
        if not roles:
            raise exceptions.ProgrammingError("role() names at least one role")
        return RoleRequirement(tuple(roles))

    def rule(self, name: str, check: Callable[[AccessCall], bool]) -> Rule:
        """A requirement of the project's own — `check` is asked with the call (`AccessCall`:
        the identity, the Command, the resource, the execution's context) and holds when it
        answers true; refused, `PermissionDenied` names it. `check` may raise an `AuthError` of
        its own to answer otherwise.

            is_own = auth.rule("its own invoice",
                               lambda call: call.dto.owner == call.identity.subject)
            @auth.requires(BillingPermission.READ, is_own)

        A rule named `open` is made all the same, with a warning: `open` is what declaring
        nothing is called, and the descriptions would read the rule as no requirement.
        """
        if name == OPEN:
            logger.warning(
                "a rule named 'open' reads as a use case that declares nothing: rename it"
            )
        return Rule(name, check)

    @property
    def policies(self) -> RuntimePolicies:
        """What administrators require of a use case at runtime, beside its code's declaration
        — `require`, `release`, `required` — asked on every call as the `every_call` check
        `access policies`. Only with `AccessControl(policies=True)`.

            auth.policies.require(CommandRefund, BillingPermission.APPROVE, tenant="bo")
        """
        if self._policies is None:
            raise exceptions.ProgrammingError(
                "access policies are added at runtime with AccessControl(policies=True)"
            )
        return self._policies

    def record_rule(
        self,
        aggregate: type,
        condition: RecordCondition = None,
        granted_by: P | str | AccessRequirement | None = None,
        name: str = "",
        within: Iterable[type] = (),
    ) -> RecordRule:
        """Which records of `aggregate` a caller reads and writes — applied to every read of every
        bus this object guards, the framework's (`Get`, `Search`, an export, a draft, a tool of an
        MCP) and the project's alike, for the identity in play: a data filter.

            auth.record_rule(Order, lambda me: Condition(field="seller_id", value=me.subject),
                             granted_by=SalesPermission.SELL, name="own orders")
            auth.record_rule(Order, granted_by=SalesPermission.SUPERVISE, name="every order")
            auth.record_rule(Note, Condition(field="private", value=False), name="never private")

        A rule with `granted_by` grants: a caller meeting it reads what `condition` names. The
        rules that grant add up — a seller who also supervises reads every order —, and a caller
        meeting none of an aggregate's reads none of it. A rule without `granted_by` restricts:
        every caller is held to it, and the rules that restrict all hold. `condition` is an
        expression, a `Criteria`, or a function of the verified identity answering one — never a
        value of the context, which a caller writes —; `None` names every record. What a
        provider's `scope()` narrows an aggregate to holds beside them. A write of a record
        outside them is `PermissionDenied`; the system (`as_system`) reads and writes every
        record. A rule every caller is held to that names nothing is refused.

        `within` names the use cases — each by its Command or its handler — the rule applies
        inside, and those they call: outside them it does not exist. What a use case reads
        beyond its caller's reach is said here, as a rule `describe()` lists, instead of
        `as_system` around the read, which reads every record and every field:

            auth.record_rule(Member, Condition(field="status", value=PAYING, operator=Operator.IN),
                             granted_by=Perm.PAYMENTS, within=(GenerateDues,), name="who pays")

        Which use case runs is the guard's to know — never what a caller wrote in the context.
        """
        if condition is None and granted_by is None:
            raise exceptions.ProgrammingError(
                f"a record rule of {aggregate.__name__} every caller is held to names the "
                "records it keeps: a condition — or granted_by, for a rule that grants"
            )
        rule = RecordRule(
            aggregate, condition, granted_by, name, tuple(within), _declared_at()
        )
        self.record_rules.setdefault(aggregate, []).append(rule)
        return rule

    def field_rule(
        self,
        aggregate: type,
        read: Callable[[Any], Mapping[Any, P | str | AccessRequirement]] | None = None,
        write: Callable[[Any], Mapping[Any, P | str | AccessRequirement]] | None = None,
    ) -> FieldRule:
        """Which fields of `aggregate` a caller reads and changes: each field read through the
        entity, with what it takes. A caller that does not meet it never sees the field — an
        answer, an export, a preview, a draft leave it out; a filter on it is dropped; an order,
        a measure, a grouping on it is refused — and a form that changes it is
        `PermissionDenied`. A field a caller may not read it may not change either.

            auth.field_rule(Invoice, read=lambda i: {i.margin: FinancePermission.READ_MARGIN},
                            write=lambda i: {i.price: SalesPermission.SET_PRICE})

        A name the entity does not have is refused here; the system reads and changes every
        field.
        """
        if read is None and write is None:
            raise exceptions.ProgrammingError(
                f"a field rule of {aggregate.__name__} names what reading or changing its "
                "fields takes: read= or write="
            )
        fields = Fields(aggregate.__name__, model_of(aggregate).annotations, "field rule")
        form = "lambda i: {i.margin: Permission.READ_MARGIN}"
        read_named = {} if read is None else read(fields)
        write_named = {} if write is None else write(fields)
        rule = FieldRule(
            aggregate,
            read={field_name(one, form): taken for one, taken in read_named.items()},
            write={field_name(one, form): taken for one, taken in write_named.items()},
            declared_at=_declared_at(),
        )
        self.field_rules.setdefault(aggregate, []).append(rule)
        return rule

    def every_call[F: Callable[[AccessCall], bool]](
        self, check: F | None = None, name: str | None = None
    ) -> Any:
        """Ask `check` on every call of every bus this object guards — declared or open, before
        it runs: an interceptor of the project's own, beside the declarations. Refused, the call
        is refused (`PermissionDenied`, or the `AuthError` the check raises); the system passes.
        A decorator, bare or named:

            @auth.every_call
            def tenant_active(call: AccessCall) -> bool:
                return call.context.get("tenant_id") not in suspended

            auth.every_call(lambda call: not maintenance(), name="not in maintenance")

        The check is answered as it was given, so it stays callable — and testable — alone.
        """

        def registered(given: F) -> F:
            self.checks.append(Rule(name or getattr(given, "__name__", repr(given)), given))
            return given

        return registered if check is None else registered(check)

    # Authenticating

    def authenticate(
        self, credentials: Credentials, bounded_context: "BoundedContext | None" = None
    ) -> Identity:
        """Who the credentials say is calling — the first provider that recognizes them, or
        `Identity.anonymous()` when none does; `Unauthenticated` when one recognizes them and
        they fail. The identity names the provider that answered: the one asked about it.

        The providers read what auth stores — revocations, refresh tokens — on the store of
        `bounded_context`, the one the call runs on; without it, of the first bus this object
        guards. A credential refused is told to the publisher (`CredentialRefused`)."""
        return authentication.authenticate(
            self.providers, credentials, bounded_context, self._guards.roots, self.publisher
        )

    def challenges(self, refusal: exceptions.Unauthenticated | None = None) -> list[str]:
        """The `WWW-Authenticate` values a 401 answers with, one per provider that has one —
        for `refusal` when the wire knows it, so a step-up names what to come back with."""
        return authentication.build_challenges(self.providers, refusal)

    def credentials_for(
        self, identity: Identity | None = None, audience: str | None = None
    ) -> Credentials | None:
        """What to send another service — `audience`, when named — so it knows who this call
        acts for, the identity in play when none is given: asked of its provider first.

            auth.credentials_for()
                ->  Credentials(transport="service", headers={"x-sp-service-token": "eyJ…"})
            auth.credentials_for(Identity.anonymous())   ->  None
        """
        return authentication.issue_credentials(
            self.providers, identity or current_identity(), audience
        )

    # Deciding

    def allows(self, requirement: P | str | AccessRequirement, resource: Any = None) -> bool:
        """Whether the identity in play meets `requirement` — a permission, a role, a rule,
        `any_of`… — on `resource`, when given. What a handler asks before an optional step.
        Nobody meets none: a rule is never asked for an anonymous caller, as in `requires`.

            self.auth.allows(BillingPermission.READ_CREDIT)
            self.auth.allows(self.auth.role("billing.manager"))
            self.auth.allows("billing.credit.read")       # a permission's value, the same
        """
        return self._decisions.evaluate_current(requirement, resource) is None

    def has_role(self, *roles: str) -> bool:
        """Whether the identity in play holds one of `roles` — `allows(role(...))`, said short."""
        return self.allows(self.role(*roles))

    def check(self, requirement: P | str | AccessRequirement, resource: Any = None) -> None:
        """`allows`, raising `PermissionDenied` — or `Unauthenticated` for nobody — when not.

        self.auth.check(BillingPermission.ISSUE_INVOICE)    # holds it  ->  None
        # lacks it   ->  raises PermissionDenied("user:42", "billing.invoice.issue")
        # nobody     ->  raises Unauthenticated("authenticate to billing.invoice.issue")
        """
        denied = self._decisions.evaluate_current(requirement, resource)
        if denied is not None:
            raise denied

    def permitted(self, permission: P | str, resources: Sequence[Any]) -> list[bool]:
        """`allows` for many resources — in one call to the provider when it answers batches.

        self.auth.permitted(BillingPermission.READ, [invoice_1, invoice_2])
            ->  [True, False]      # as the provider answered each
        """
        return self._decisions.permitted(permission, resources)

    def scope_of(self, aggregate: type) -> "Criteria | None":
        """Which records of `aggregate` the identity in play may read: what its provider scopes
        and what the record rules name (`record_rule`) — the criteria every read of a guarded
        call applies by itself, asked by hand where the store sees no ORM (`text()`). `None` for
        every record (the system; no rule declared and no provider scoping); `Unauthenticated`
        for nobody.

            self.auth.scope_of(Invoice)   ->  Criteria.where("tenant", "=", "bo")
        """
        return RecordRules(self, self._decisions).scope_of(aggregate)

    # GuardRegistry

    def refusal_of(
        self,
        bounded_context: "BoundedContext",
        command: type,
        identity: Identity | None = None,
        dto: Any = None,
    ) -> exceptions.AuthError | None:
        """Why `identity` — the one in play when none is given — may not run `command` on
        `bounded_context`, without running it: the very decision the bus's guard takes. `None`
        when it may.

            auth.refusal_of(billing, CommandIssueInvoice)
                ->  PermissionDenied("user:42", "billing.invoice.issue")   or None

        Context: a bus another `AccessControl` guards is answered by that one, and a bus nobody
        guards runs anything — `None`.
        """
        return self._guards.find_refusal(bounded_context, command, identity, dto)

    def may_run(
        self,
        bounded_context: "BoundedContext",
        command: type,
        identity: Identity | None = None,
        dto: Any = None,
    ) -> bool:
        """Whether `identity` — the one in play when none is given — may run `command` on
        `bounded_context`: what a catalog asks to list only what its caller may call, with the
        same declaration that guards the run.

            [tool for tool in tools if auth.may_run(sales, tool.command)]
        """
        return self.refusal_of(bounded_context, command, identity, dto) is None

    def using(self, providers: AuthProvider | Sequence[AuthProvider]) -> "AccessControl[P]":
        """This object with other providers — the same declarations, `enabled` and publisher, a
        copy of the `every_call` checks (one added to either is the other's no more), the
        access policies judged by the copy:
        what a test puts on a `fresh()` bus, so the rules of production are checked against
        providers of its own.

            test = billing.fresh()
            auth.using(providers=[StaticProvider(...)]).on(test, replaces=auth)
        """
        other: AccessControl[P] = AccessControl(
            providers, enabled=self.enabled, clock=self.clock, publisher=self.publisher
        )
        other.declarations = self.declarations
        other.checks = list(self.checks)
        other.record_rules = self.record_rules
        other.field_rules = self.field_rules
        if self._policies is not None:
            other._policies = self._policies.with_access(other)
            other._policy_check = Rule(POLICY_CHECK, other._policies.check)
            other.checks = rewire_checks(self.checks, self._policy_check, other._policy_check)
        return other

    def on(
        self, target: "BoundedContext | Hooks", replaces: "AccessControl[Any] | None" = None
    ) -> None:
        """Guard every use case of a bus — the bus not built yet — and inject this object in its
        handlers as `auth`; or every hook of a collection, and of every copy made of it.

            auth.on(billing)          # billing and each generation `fresh()` makes of it
            auth.on(billing_hooks)    # every hook of the collection is gated
            auth.on(billing)   # again  ->  a warning; guarded once
            auth.using(providers=[fake]).on(test, replaces=auth)   # a fresh() bus, in a test

        `replaces` names the `AccessControl` guarding the bus now — what `fresh()` repeats from
        the bus it was made of — and this one takes its place there: its guard and its `auth`.
        ActiveAccessControl the same target twice warns and guards it once; a disabled object is wired
        all the same, with a warning, and checks nothing.
        """
        self._guards.guard(target, replaces)

    # Describing — read without building a bus nor closing a collection

    def guarded_use_cases(self) -> set[str]:
        """The dotted name of every Command of every bus this object guards — what a screen
        offers to require more of."""
        return set(
            description.find_declared_use_cases(
                self.declarations, list(self._guards.bounded_contexts)
            )
        )

    def requirements_of(
        self, cls: type, bounded_context: "BoundedContext | None" = None
    ) -> AccessDeclaration | None:
        """What a Command's use case, a handler or a hook declared — `None` for nothing; with
        `bounded_context`, the handler that bus answers it with.

            auth.requirements_of(CommandIssueInvoice)  ->  AccessDeclaration(DeclarationKind.REQUIRES, (ISSUE,))
            auth.requirements_of(QueryHealth)          ->  None    # declared nothing
        """
        return description.find_requirements(
            self.declarations, list(self._guards.bounded_contexts), cls, bounded_context
        )

    def verify(self) -> list[str]:
        """What would not work as declared — for a test, or a check once everything is
        registered. It builds no bus and closes no collection, so calling it early changes
        nothing; it only sees less.

            auth.verify()   ->  []
            AccessControl(enabled=False).verify()   # once on a bus
                ->  ["access control is disabled",
                     "billing.Orphan declares access but runs on no bus or hooks this ..."]
        """
        return description.find_problems(
            self.declarations,
            list(self._guards.bounded_contexts),
            self._guards.hooks,
            self.enabled,
            self.record_rules,
            self.field_rules,
        )

    def describe(self) -> AccessDescription:
        """Everything this object guards and how — read without building a bus.

        auth.describe()
            ->  AccessDescription(enabled=True, providers=["odoo"],
                    use_cases={"billing.CommandIssueInvoice": "billing.invoice.issue",
                               "billing.QueryHealth": "open"},
                    hooks={"billing.hooks.NotifyCustomer": "authenticated"})
        """
        return description.describe(
            self.declarations,
            list(self._guards.bounded_contexts),
            self._guards.hooks,
            self.enabled,
            self.providers,
            self.checks,
            self.record_rules,
            self.field_rules,
        )
