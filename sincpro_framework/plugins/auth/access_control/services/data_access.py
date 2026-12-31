"""The data a caller may touch, applied to every call a guard lets run: which records of each
aggregate (`RecordRules`, a data filter) and which of their fields (`FieldRules`, a field
access), for the identity in play — the framework's reads and the project's alike.

    with DataFilters.applied(RecordRules(access, decisions)):
        billing(QueryListOrders())         ->  the seller's own orders

Context: each is built for one call, and what it asks of the providers is asked once per
identity and tenant within it — a block that enters another company asks again. The identity is
read when a statement runs, so a block that acts as the system inside the call reads every
record and every field.
"""

import hashlib
import json
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sincpro_framework.common.naming import qualified_name
from sincpro_framework.context import ContextLevel, context_scopes, use_context
from sincpro_framework.ddd.criteria import (
    Any_,
    Condition,
    Criteria,
    Expression,
    Node,
    Operator,
)
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.repositories.data_filters import DataFilter
from sincpro_framework.plugins.auth.access_control.domain.access import Access
from sincpro_framework.plugins.auth.access_control.services.decisions import Decisions
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.identity import Identity, IdentityKind
from sincpro_framework.plugins.auth.common.domain.provider import (
    AuthProvider,
    DelegatingProvider,
)
from sincpro_framework.plugins.auth.common.infrastructure.security_context import (
    acting_tenant,
    current_identity,
)


@dataclass(frozen=True)
class RunningUseCases:
    """The use cases in play — the Command and the handler of each, the outermost to the
    nearest —, as the guard entered them: what a record rule `within` some of them asks.

        with RunningUseCases.entered(CommandGenerateDues, GenerateDues):
            RunningUseCases.current().classes   ->  {CommandGenerateDues, GenerateDues}

    Context: kept in the context under this class, which no caller can write — a caller's
    context is text it sent —, in this process only, so a rule never applies because of what
    a request said.
    """

    classes: frozenset[type] = frozenset()

    @staticmethod
    def current() -> "RunningUseCases":
        """The use cases in play — none outside every guarded call."""
        found = use_context().get(RunningUseCases)
        return found if isinstance(found, RunningUseCases) else NO_USE_CASE

    @staticmethod
    @contextmanager
    def entered(*classes: type) -> Generator[None]:
        """`classes` in play for the block and everything it calls, beside those already."""
        running = RunningUseCases(RunningUseCases.current().classes | frozenset(classes))
        with context_scopes.child(
            ContextLevel.SCOPE,
            {RunningUseCases: running},
            label="use cases in play",
            saved=False,
            transparent=True,
        ):
            yield


NO_USE_CASE = RunningUseCases()
"""Outside every guarded call: no rule `within` a use case applies."""


def rules_of[R](rules: Mapping[type, Sequence[R]], aggregate: type) -> list[R]:
    """The rules declared for `aggregate` or a class it inherits — an extension's type is held
    to its entity's."""
    return [rule for kind in aggregate.__mro__ for rule in rules.get(kind, ())]


def _caller_key(identity: Identity) -> str:
    """Context: record and field rules are computed from the verified identity — its subject,
    permissions, roles, scopes and claims — in the tenant it acts in; two callers share a key
    only when every rule sees them alike. Sets are sorted, so every replica writes one key.

        _caller_key(<user:ana, a seller acting in acme>)   ->  "5d41…" (sha256, hex)
    """
    written = json.dumps(
        [
            identity.kind,
            identity.subject,
            acting_tenant(identity),
            sorted(identity.permissions),
            sorted(identity.roles),
            sorted(identity.scopes),
            identity.claims,
            None if identity.actor is None else identity.actor.subject,
        ],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(written.encode()).hexdigest()


def scopes(provider: AuthProvider) -> bool:
    """Whether `provider` may narrow what an identity reads: it answers `scope` itself, or hands
    it to one that does — a provider that only delegates is asked through.

        scopes(JwtProvider(...))                       ->  False   the default: every record
        scopes(ResolvingProvider(TenantScoped(...)))   ->  True    its inner provider scopes
    """
    answered = type(provider).scope
    if answered is AuthProvider.scope:
        return False
    if answered is DelegatingProvider.scope and isinstance(provider, DelegatingProvider):
        return scopes(provider.provider)
    return True


class RecordRules(DataFilter):
    """Which records of each aggregate the identity in play reads and writes: what its provider
    scopes, what every rule that restricts names, and what the rules it meets grant."""

    name = "auth.record_rules"
    guards_history = True
    """A record's history is read once the record is found within reach: no event carries the
    seller, the company or the state a rule names."""

    def __init__(self, access: Access, decisions: Decisions) -> None:
        self.access = access
        self.decisions = decisions
        self._granted: dict[tuple[str, str | None, int], bool] = {}
        """Whether an identity meets what a rule is granted by, in a tenant — once per call."""
        self._scopes: dict[tuple[str, str | None, type], Expression | None] = {}
        """What a provider scoped an aggregate to for an identity, in a tenant — once per call."""

    def _scope(self, identity: Identity, aggregate: type) -> Expression | None:
        """What the provider that vouched for `identity` narrows `aggregate` to — nothing for a
        caller nobody vouched for: no provider scopes nobody."""
        if identity.is_anonymous:
            return None
        key = (identity.subject, acting_tenant(identity), aggregate)
        if key not in self._scopes:
            found = self.decisions.scope_of(aggregate)
            self._scopes[key] = None if found is None else found.expression
        return self._scopes[key]

    def _grants(self, identity: Identity, granted_by: Any) -> bool:
        """Whether `identity` meets `granted_by` — as `AccessControl.allows` decides it, in the
        tenant it acts in."""
        key = (identity.subject, acting_tenant(identity), id(granted_by))
        if key not in self._granted:
            self._granted[key] = self.decisions.evaluate_current(granted_by, None) is None
        return self._granted[key]

    def _inside(self) -> frozenset[type]:
        """The use cases in play that some record rule is `within`."""
        within = {
            one
            for rules in self.access.record_rules.values()
            for rule in rules
            for one in rule.within
        }
        if not within:
            return frozenset()
        return RunningUseCases.current().classes & within

    def caller_key(self) -> str | None:
        """The identity in play (`_caller_key`), and the use cases in play some rule is
        `within` — `None` for the system, which reads every record. A read inside a use case
        that widens or narrows it is never served what the same caller read outside it."""
        identity = current_identity()
        if identity.kind is IdentityKind.SYSTEM:
            return None
        key = _caller_key(identity)
        inside = self._inside()
        if not inside:
            return key
        named = sorted(qualified_name(one) for one in inside)
        return hashlib.sha256(json.dumps([key, named]).encode()).hexdigest()

    def criteria(self, aggregate: type) -> Criteria | None:
        """What a read of `aggregate` adds for the identity in play.

        1. The system: nothing — it reads every record. A rule `within` use cases none of
           which is in play (`RunningUseCases`) does not exist here.
        2. What the identity's provider scopes it to.
        3. What each rule every caller is held to names.
        4. With rules that grant: what each one the identity meets names, together — every
           record when one names them all; none met, no record.
        Final: joined with AND — `None` when nothing applies.
        """
        identity = current_identity()
        if identity.kind is IdentityKind.SYSTEM:
            return None
        running = RunningUseCases.current().classes
        rules = [
            rule
            for rule in rules_of(self.access.record_rules, aggregate)
            if rule.applies_inside(running)
        ]
        parts = [self._scope(identity, aggregate)]
        parts += [rule.expression_for(identity) for rule in rules if rule.granted_by is None]
        granting = [rule for rule in rules if rule.granted_by is not None]
        if granting:
            met = [
                rule.expression_for(identity)
                for rule in granting
                if self._grants(identity, rule.granted_by)
            ]
            if not met:
                first = next(iter(model_of(aggregate).annotations))
                parts.append(Condition(field=first, operator=Operator.IN, value=[]))
            elif None not in met:
                named = [one for one in met if one is not None]
                parts.append(named[0] if len(named) == 1 else Any_(any=named))
        expression: Expression | None = None
        for part in parts:
            if part is not None:
                expression = Node.combined(expression, part)
        return None if expression is None else Criteria(selection=expression)

    def scope_of(self, aggregate: type) -> Criteria | None:
        """What `AccessControl.scope_of` answers: `criteria`, refused to nobody — what a read by
        hand applies where the store sees no ORM (`text()`), narrowed as every read of a guarded
        call is.

            scope_of(Order)   # user:ana, a seller   ->  seller_id = 'user:ana' AND private = false
            scope_of(Order)   # the system           ->  None
            scope_of(Order)   # nobody               ->  raises Unauthenticated

        Context: a guarded call open to anyone still reads, for nobody, what the rules let anyone
        read — no provider scopes nobody. Asked by hand, nobody is refused: a read scoped by
        identity with no identity would otherwise read everything.
        """
        if current_identity().is_anonymous:
            raise exceptions.Unauthenticated(
                f"authenticate to read {aggregate.__name__}", anonymous=True
            )
        return self.criteria(aggregate)

    def refusal(self, record: Any) -> Exception:
        """A record written outside what the identity in play may write: `PermissionDenied`."""
        identity = current_identity()
        return exceptions.PermissionDenied(
            identity.subject,
            "its record rules",
            f"{type(record).__name__} {getattr(record, 'id', '')} is not among the records "
            f"{identity.subject} may write",
        )


class FieldRules(FieldAccess):
    """Which fields of each aggregate `identity` — the one the call began with — may not read,
    and may not change: the ones whose requirement it does not meet. A field it may not read it
    may not change.

    Context: the identity is the call's, not the one in play when a field is asked about — an
    answer is written after its use case returned, by a wire under whatever identity is then in
    play; it is written for the caller it was built for. A block acting as the system inside
    the call reads and changes every field."""

    def __init__(self, access: Access, decisions: Decisions, identity: Identity) -> None:
        self.access = access
        self.decisions = decisions
        self.identity = identity
        self._refused: dict[tuple[type, bool, str | None], frozenset[str]] = {}
        """The fields refused, by aggregate, reading or writing and tenant — once per call."""

    def _requirements(self, aggregate: type, reading: bool) -> dict[str, Any]:
        """Each field of `aggregate` with what reading — or changing — it takes."""
        return {
            name: requirement
            for rule in rules_of(self.access.field_rules, aggregate)
            for name, requirement in (rule.read if reading else rule.write).items()
        }

    def _not_met(self, aggregate: type, reading: bool) -> frozenset[str]:
        """The fields whose requirement the call's identity does not meet — none while the
        system acts."""
        if current_identity().kind is IdentityKind.SYSTEM:
            return frozenset()
        key = (aggregate, reading, acting_tenant(self.identity))
        if key not in self._refused:
            self._refused[key] = frozenset(
                name
                for name, requirement in self._requirements(aggregate, reading).items()
                if self.decisions.evaluate_for(self.identity, requirement) is not None
            )
        return self._refused[key]

    def unreadable(self, aggregate: type) -> frozenset[str]:
        return self._not_met(aggregate, True)

    def unwritable(self, aggregate: type) -> frozenset[str]:
        return self._not_met(aggregate, False) | self._not_met(aggregate, True)

    def caller_key(self) -> str | None:
        """The call's identity (`_caller_key`) — `None` while the system acts, which reads every
        field."""
        if current_identity().kind is IdentityKind.SYSTEM:
            return None
        return _caller_key(self.identity)

    def refusal(self, aggregate: type, field: str, writing: bool) -> Exception:
        """`PermissionDenied`, naming what the field takes — to change it, what changing it
        takes when declared, else what reading it takes."""
        identity = self.identity
        verb = "change" if writing else "read"
        written = self._requirements(aggregate, False).get(field) if writing else None
        requirement = (
            written
            if written is not None
            else self._requirements(aggregate, True).get(field, f"{verb} {field}")
        )
        return exceptions.PermissionDenied(
            identity.subject,
            str(requirement),
            f"{identity.subject} may not {verb} {aggregate.__name__}.{field}: it takes "
            f"{requirement}",
        )
