"""`TokenIssuer`: the tokens a service that manages its own accounts hands out once a person
signed in — a short access token, an opaque refresh token rotated on every use — and what takes
them back: a logout, "sign out everywhere", a permission changed.

    issuer = TokenIssuer("https://example.com", audience="portal",
                         keys=SigningKeys.hmac({"2026-09": settings.token_secret}),
                         refresh_tokens=KeyValueRefreshTokens(), revocations=KeyValueRevocations())
    tokens = issuer.issue(Identity.user("user:ana"), assurance=Assurance(methods={"pwd"}))
    tokens.answer()        ->  {"access_token": …, "refresh_token": …, "expires_in": 600, …}
    issuer.refresh(refresh_token)                  a new pair, the old refresh token rotated
    issuer.refresh(refresh_token, tenant="globex") the same session, now in another of its tenants
    issuer.switch_tenant(identity.session, identity.subject, "globex")
                                                   the same, from the server: no client asked
    issuer.revoke(access_or_refresh_token)         the session ends, its access token at once
    issuer.revoke_session(session_id)              the same by its id — "sign out this device"
    issuer.revoke_subject("user:ana", tenant="globex")    its sessions in globex only
    auth = AccessControl(providers=[JwtProvider.for_token_issuer(issuer, resolvers=[GrantResolver(...)])])

Context: the access token lives ten minutes and carries who and how — no permissions by default:
the provider resolves them on every call, so a role taken away holds at once. A session stores
the identity as the sign-in gave it, never what `resolvers` added from a store: a role assigned
there is resolved again by whoever reads the token, and one taken away is gone at once. With
`embed_permissions`, the issuer's own `resolvers` resolve them at sign-in and again at every
refresh — never copied from the token before, which a role taken away would outlive. A refresh token is
random, stored by its digest, and rotated: every refresh hands out a new one.
Sessions end `idle_ttl` after the last refresh and `session_ttl` after they began, whatever is done
— `session_ttl=None`, only when idle; `lifetime_for` decides per session (#337).

**No session ends another, and no client of a session ends it for the others**, unless the
project says so. A person signs in as many times as they want, each a session of its own; clients
that share one credential each refresh on their own. What a refresh token used again gets is
`when_reused` (#525):

    WhenReused.ACCEPT           the default: a new pair of the same session
    WhenReused.REFUSE           that call refused past `reuse_grace`; the session goes on
    WhenReused.REVOKE_SESSION   refused, and the session ended — needs `revocations=`

Extend — every decision a public method, asked with the identity (and so its tenant):

    lifetime_for(identity, client)    how long this session lives        SessionLifetime
    when_reused_for(identity, client) what a token used again gets       when_reused=
    session_attributes_for(identity)  what it holds on the server        session_attributes=
    serves_audience(audience)         the resources its tokens are for   resources= (RFC 8707)

What a sign-in knew that no token may carry (`Identity.claims`) is stored by `session_attributes`
under the session, given back at every refresh, and at every call by
`JwtProvider.for_token_issuer` (#336); `update_session` changes it while the session lives.

**A session works in one tenant**, whichever of its tokens is presented: the one it was moved to,
stored with its attributes, else the one it signed in to. A switch therefore holds from the next
call, with the access token the client already has — a client that refreshes on its own and never
names a tenant included (#481).
"""

import hmac
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import SecretStr

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.accounts.domain.events import (
    RefreshTokenReused,
    SignedIn,
    SignedOut,
    SignedOutEverywhere,
    TenantSwitched,
)
from sincpro_framework.plugins.auth.accounts.domain.refresh_tokens import (
    RefreshRecord,
    RefreshTokens,
    WhenReused,
)
from sincpro_framework.plugins.auth.accounts.domain.sessions import (
    ACTIVE_TENANT,
    SessionAttributes,
    SessionLifetime,
    TenantMemberships,
)
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.events import SUBJECT, EventPublisher
from sincpro_framework.plugins.auth.common.domain.identity import (
    Assurance,
    Identity,
    IdentityKind,
)
from sincpro_framework.plugins.auth.common.domain.resolver import IdentityResolver, resolved
from sincpro_framework.plugins.auth.common.domain.resources import ResourcePolicy
from sincpro_framework.plugins.auth.common.domain.revocations import Revocations
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.common.infrastructure.claim_mapping import (
    ClaimMapping,
    ClaimTest,
)
from sincpro_framework.plugins.auth.common.infrastructure.digests import digest, random_token
from sincpro_framework.plugins.auth.common.infrastructure.event_publishing import (
    publish_event,
)
from sincpro_framework.plugins.auth.common.infrastructure.trusted_issuer import TrustedIssuer
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject
from sincpro_framework.sincpro_logger import logger

CLAIM_MAPPING = ClaimMapping(
    subject_prefix="",
    service_prefix="",
    service_match=ClaimTest(path="kind", equals="service"),
    tenant="tenant",
    roles=("roles",),
    scopes=("scope",),
    permissions=("permissions",),
    client=("client_id",),
)
"""How the tokens a `TokenIssuer` signs read: `sub` is the subject as given (`user:…`)."""


class IssuedTokens(ImmutableDataTransferObject):
    """What was handed out — its secrets as `SecretStr`, shown by no `repr`."""

    access_token: SecretStr
    refresh_token: SecretStr | None = None
    expires_in: int
    session: str
    scope: frozenset[str] = frozenset()

    def answer(self) -> dict[str, Any]:
        """The OAuth token response a client is sent — the one place the secrets are revealed."""
        said: dict[str, Any] = {
            "access_token": self.access_token.get_secret_value(),
            "token_type": "Bearer",
            "expires_in": self.expires_in,
        }
        if self.refresh_token is not None:
            said["refresh_token"] = self.refresh_token.get_secret_value()
        if self.scope:
            said["scope"] = " ".join(sorted(self.scope))
        return said


class TokenIssuer:
    """Access tokens signed by `keys`, refresh tokens stored in `refresh_tokens`, taken back
    through `revocations`."""

    mapping = CLAIM_MAPPING
    """How another service's `TrustedIssuer` reads these tokens — `TrustedIssuer(..., mapping=TokenIssuer.mapping)`."""

    def __init__(
        self,
        issuer: str,
        audience: str,
        keys: SigningKeys,
        refresh_tokens: RefreshTokens | None = None,
        revocations: Revocations | None = None,
        access_ttl: timedelta = timedelta(minutes=10),
        idle_ttl: timedelta = timedelta(days=14),
        session_ttl: timedelta | None = timedelta(days=30),
        when_reused: WhenReused = WhenReused.ACCEPT,
        reuse_grace: timedelta = timedelta(seconds=10),
        embed_permissions: bool = False,
        resolvers: Sequence[IdentityResolver] = (),
        clock: Callable[[], float] = time.time,
        publisher: EventPublisher | None = None,
        resources: ResourcePolicy | None = None,
        session_attributes: SessionAttributes | None = None,
        memberships: TenantMemberships | None = None,
    ) -> None:
        """`access_ttl` is how long an access token lives; `idle_ttl` how long a refresh token
        lives unused; `session_ttl` how long a session lasts however it is refreshed — `None`,
        while it is used (`lifetime_for` decides per session). `when_reused` is what a refresh
        token used again gets (`when_reused_for` decides per session) — `REVOKE_SESSION` needs
        `revocations`, or `ProgrammingError` —, and `reuse_grace` how long after its first use it
        still counts as that same use, whatever `when_reused` says: two tabs refreshing at once.
        `resources` are the RFC 8707
        resources its tokens may be issued for, besides its `audience`; `session_attributes`
        hold on the server what a sign-in knew that no token carries, and the tenant a session
        was moved to; `memberships` say which tenants a session may switch to (`switch_tenant`,
        `refresh(token, tenant=...)`).
        `embed_permissions` puts the permissions in the access token with the subject's
        permission version — for a verifier that resolves nothing; a version bumped refuses it.
        `resolvers` resolve what a token carries when it is issued — at sign-in and at every
        refresh; embedding permissions with refresh tokens needs them (`ProgrammingError`
        otherwise): a refresh resolves the permissions again, it never copies the old ones.
        """
        if when_reused is WhenReused.REVOKE_SESSION and revocations is None:
            raise exceptions.ProgrammingError(
                "when_reused=WhenReused.REVOKE_SESSION needs revocations=: that is where a "
                "session is ended"
            )
        if embed_permissions and refresh_tokens is not None and not resolvers:
            raise exceptions.ProgrammingError(
                "embed_permissions with refresh tokens needs resolvers=: a refresh resolves "
                "the permissions again, it never copies the old ones"
            )
        self.issuer = issuer
        self.audience = audience
        self.keys = keys
        self.refresh_tokens = refresh_tokens
        self.revocations = revocations
        self.access_ttl = access_ttl
        self.idle_ttl = idle_ttl
        self.session_ttl = session_ttl
        self.when_reused = when_reused
        self.reuse_grace = reuse_grace
        self.embed_permissions = embed_permissions
        self.resolvers: tuple[IdentityResolver, ...] = tuple(resolvers)
        self.clock = clock
        self.publisher = publisher
        self.resources = resources
        self.session_attributes = session_attributes
        self.memberships = memberships

    def _now(self) -> datetime:
        """This moment, by `clock`."""
        return datetime.fromtimestamp(self.clock(), UTC)

    def _resolve_claims(self, signed_in: Identity) -> Identity:
        """What a token of `signed_in` carries: resolved by `resolvers` — its roles as the
        sign-in gave them unless permissions are embedded. A role a store assigns is resolved
        again by whoever verifies the token, so one taken away there is gone at once; embedded,
        the permission version refuses the token instead.

        Context: resolved for the tenant the token is issued for, never the one the sign-in
        request happens to name — a token of no tenant embeds what holds in no tenant."""
        with use_context().scoped(
            {ContextKey.TENANT_ID: signed_in.tenant, ContextKey.TENANT_IDS: None}
        ):
            issued = resolved(signed_in, self.resolvers)
        if self.embed_permissions:
            return issued
        return issued.model_copy(update={"roles": signed_in.roles})

    def _sign_access_token(
        self,
        identity: Identity,
        session: str,
        authenticated_at: datetime,
        assurance: Assurance,
        scopes: frozenset[str],
        client: str | None,
        audience: str | None,
    ) -> str:
        """An access token: who, which session, when and how they authenticated, what scopes,
        for which audience — the issuer's own unless one was asked for (RFC 8707)."""
        now = int(self.clock())
        claims: dict[str, Any] = {
            "iss": self.issuer,
            "aud": audience or self.audience,
            "sub": identity.subject,
            "kind": identity.kind.value,
            "sid": session,
            "jti": random_token(length=12),
            "iat": now,
            "exp": now + int(self.access_ttl.total_seconds()),
            "auth_time": int(authenticated_at.timestamp()),
        }
        if identity.tenant is not None:
            claims["tenant"] = identity.tenant
        if identity.roles:
            claims["roles"] = sorted(identity.roles)
        if scopes:
            claims["scope"] = " ".join(sorted(scopes))
        if client is not None:
            claims["client_id"] = client
        if assurance.level is not None:
            claims["acr"] = assurance.level
        if assurance.methods:
            claims["amr"] = sorted(assurance.methods)
        if self.embed_permissions:
            claims["permissions"] = sorted(identity.permissions)
            claims["pv"] = (
                0 if self.revocations is None else self.revocations.permission_epoch(identity)
            )
        return self.keys.sign(claims)

    def lifetime_for(self, identity: Identity, client: str | None) -> SessionLifetime:
        """How long the session `identity` signs in to with `client` lives — the issuer's
        `idle_ttl` and `session_ttl`. Override to decide per tenant (`identity.tenant`), per
        client or per assurance; the choice is recorded with the session and every refresh
        honours it.

            class Issuer(TokenIssuer):
                def lifetime_for(self, identity, client):
                    if identity.tenant in LONG_LIVED:
                        return SessionLifetime(idle=timedelta(days=30))   # while it is used
                    return super().lifetime_for(identity, client)
        """
        return SessionLifetime(idle=self.idle_ttl, at_most=self.session_ttl)

    def when_reused_for(self, identity: Identity, client: str | None) -> WhenReused:
        """What a refresh token of `identity`'s session with `client` gets when it was used
        already — the issuer's `when_reused`. Override to decide per client, per tenant
        (`identity.tenant`) or per assurance. An authorization code works once whatever this
        says, and used again it ends the session it opened only with `REVOKE_SESSION`.

            class Issuer(TokenIssuer):
                def when_reused_for(self, identity, client):
                    if client == "public-web":
                        return WhenReused.REVOKE_SESSION
                    return super().when_reused_for(identity, client)
        """
        return self.when_reused

    def session_attributes_for(self, identity: Identity) -> Mapping[str, Any]:
        """What the session of `identity` holds on the server — its `claims`, as the sign-in gave
        them. Override to store less, or more. Asked only with `session_attributes`."""
        return dict(identity.claims)

    def serves_audience(self, audience: str) -> bool:
        """Whether a token whose `aud` is `audience` is one this issuer's verifier accepts: its
        own `audience`, or a resource its `resources` serve (RFC 8707)."""
        return audience == self.audience or (
            self.resources is not None and self.resources.serves(audience)
        )

    def verification_resolvers(self) -> tuple[IdentityResolver, ...]:
        """What a verifier of these tokens runs before any resolver of the project's — the
        session's attributes and its active tenant, with `session_attributes` (#336, #481)."""
        if self.session_attributes is None:
            return ()
        return (SessionAttributesResolver(self.session_attributes),)

    def _attributes_ttl(self, ends_at: datetime | None) -> timedelta:
        """How long what a session holds is stored from now: while a token of it may still be
        presented — its refresh token's end, then one more access token."""
        if ends_at is None:
            return self.access_ttl
        return ends_at - self._now() + self.access_ttl

    def _ends_if_idle(self, record: RefreshRecord, since: datetime) -> datetime:
        """When `record`'s session stops working if nobody uses it after `since` — its idle
        lifetime, never past its end."""
        ends = since + (record.idle_ttl or self.idle_ttl)
        return ends if record.session_ends is None else min(ends, record.session_ends)

    def _build_refresh_record(
        self, token: str, base: RefreshRecord, issued_at: datetime
    ) -> RefreshRecord:
        """A record for `token`, of `base`'s session and family, alive its idle lifetime — never
        past its end."""
        return base.model_copy(
            update={
                "digest": digest(token),
                "family": digest(_family_in(token)),
                "issued_at": issued_at,
                "expires_at": self._ends_if_idle(base, issued_at),
                "rotated_at": None,
            }
        )

    def issue(
        self,
        identity: Identity,
        scopes: Iterable[str] = (),
        assurance: Assurance | None = None,
        client: str | None = None,
        audience: str | None = None,
        session: str | None = None,
    ) -> IssuedTokens:
        """A new session for `identity` — just authenticated: an access token, and a refresh
        token when there is a refresh token store, which stores the identity as the sign-in gave
        it; what it holds on the server, with `session_attributes`.

        Context: what `resolvers` see is what a verifier and every refresh see — the scopes
        chosen, the client (the identity's own when `client` is not given), the session and how
        the subject authenticated — so a scope limit decides the same at sign-in and after, and
        so do `lifetime_for` and `when_reused_for`. `audience` is the resource the
        tokens are for (RFC 8707) — every refresh of the session carries it; the issuer's own
        when `None`. `session` is the id the session takes when it was chosen beforehand.

        1. The session opened: its id, its lifetime (`lifetime_for`).
        2. The access token signed for the identity resolved.
        3. With a refresh token store, its first refresh token, recording the lifetime chosen.
        4. With `session_attributes`, what `session_attributes_for` answers, until it ends.
        Final: `SignedIn` announced, the tokens answered.
        """
        chosen = frozenset(scopes)
        client = identity.client if client is None else client
        session = session or random_token("sid_", 16)
        how = assurance or identity.assurance
        signed_in = identity.model_copy(
            update={
                "scopes": chosen,
                "client": client,
                "session": session,
                "assurance": how,
            }
        )
        lifetime = self.lifetime_for(signed_in, client)
        now = self._now()
        session_ends = None if lifetime.at_most is None else now + lifetime.at_most
        expires_at = now + lifetime.idle
        if session_ends is not None:
            expires_at = min(expires_at, session_ends)
        access = self._sign_access_token(
            self._resolve_claims(signed_in), session, now, how, chosen, client, audience
        )
        refresh: str | None = None
        if self.refresh_tokens is not None:
            refresh = _refresh_token(session, random_token("", 16))
            first = RefreshRecord(
                digest=digest(refresh),
                family=digest(_family_in(refresh)),
                session=session,
                subject=identity.subject,
                kind=identity.kind.value,
                tenant=identity.tenant,
                client=client,
                audience=audience,
                roles=identity.roles,
                scopes=chosen,
                assurance=how,
                authenticated_at=now,
                issued_at=now,
                expires_at=expires_at,
                session_ends=session_ends,
                idle_ttl=lifetime.idle,
            )
            self.refresh_tokens.save(first)
        if self.session_attributes is not None:
            self.session_attributes.save(
                session,
                self.session_attributes_for(signed_in),
                self._attributes_ttl(expires_at if self.refresh_tokens is not None else None),
            )
        publish_event(
            self.publisher,
            SignedIn(
                entity_type=SUBJECT,
                entity_id=identity.subject,
                tenant=identity.tenant,
                session=session,
                client=client,
                methods=sorted(how.methods),
                scopes=sorted(chosen),
            ),
        )
        return IssuedTokens(
            access_token=SecretStr(access),
            refresh_token=SecretStr(refresh) if refresh else None,
            expires_in=int(self.access_ttl.total_seconds()),
            session=session,
            scope=chosen,
        )

    def _require_revocations(self) -> Revocations:
        """The revocations given — `ProgrammingError` without them: nothing can be taken back."""
        if self.revocations is None:
            raise exceptions.ProgrammingError("taking tokens back needs revocations=")
        return self.revocations

    def _require_refresh_tokens(self) -> RefreshTokens:
        """The refresh token store given — `ProgrammingError` without it: a session is only what
        its access token says."""
        if self.refresh_tokens is None:
            raise exceptions.ProgrammingError(
                "this TokenIssuer has no refresh token store: give it refresh_tokens="
            )
        return self.refresh_tokens

    def _revocation_reason(self, record: RefreshRecord) -> str | None:
        """Why `record`'s session was taken back — `None` when it was not, or nothing can be."""
        if self.revocations is None:
            return None
        state = self.revocations.state(record.subject, session=record.session)
        return state.revocation_reason(record.authenticated_at)

    def _longest_session(self) -> timedelta:
        """The longest a session of the issuer's own lifetime may still last from now."""
        return (self.session_ttl or self.idle_ttl) + self.access_ttl

    def _in_active_tenant(
        self, record: RefreshRecord, held: Mapping[str, Any]
    ) -> RefreshRecord:
        """`record` in the tenant its session works in now, by what it `held` — the roles of its
        sign-in left in the tenant they were given for."""
        active = held.get(ACTIVE_TENANT, record.tenant)
        if active == record.tenant:
            return record
        return record.model_copy(update={"tenant": active, "roles": frozenset()})

    def _newest_sessions(self, subject: str) -> dict[str, RefreshRecord]:
        """Each session `subject` holds a refresh token of, by its newest record — where the
        session stands: its active tenant, its end. Revoked ones too; none without a store."""
        if self.refresh_tokens is None or not subject:
            return {}
        newest: dict[str, RefreshRecord] = {}
        for one in self.refresh_tokens.sessions_of(subject):
            found = newest.get(one.session)
            if found is None or one.issued_at >= found.issued_at:
                newest[one.session] = one
        if self.session_attributes is None:
            return newest
        return {
            session: self._in_active_tenant(one, self.session_attributes.find(session) or {})
            for session, one in newest.items()
        }

    def _newest_token(self, session: str, subject: str) -> RefreshRecord | None:
        """The newest live token of `session`, one of `subject`'s — where the session stands: its
        active tenant, its end. A revoked one too; `None` once it ended, or without a store.

        Context: looked up by its session, so leaving one of a hundred open sessions costs what
        leaving the only one does. A store that finds none that way is asked for all of the
        subject's."""
        if self.refresh_tokens is None or not subject:
            return None
        newest = self.refresh_tokens.find_session(session)
        if newest is None:
            return self._newest_sessions(subject).get(session)
        ended = newest.rotated_at is not None or self._now() >= newest.ends_at
        if ended or newest.subject != subject:
            return None
        if self.session_attributes is None:
            return newest
        return self._in_active_tenant(newest, self.session_attributes.find(session) or {})

    def _end_session(self, session: str, until: datetime) -> None:
        """`session` refused until `until`, and what it held removed."""
        self._require_revocations().revoke_session(session, until)
        if self.session_attributes is not None:
            self.session_attributes.delete(session)

    def _revoked_until(self, newest: RefreshRecord | None) -> datetime:
        """How long the revocation of a session must hold: until its `newest` token stops
        working, then one more access token — the issuer's longest session without its record.
        """
        if newest is None:
            return self._now() + self._longest_session()
        return newest.ends_at + self.access_ttl

    def _signed_out(self, session: str, subject: str, found: RefreshRecord | None) -> None:
        """`session` ended, and `SignedOut` announced with the tenant it worked in."""
        self._end_session(session, self._revoked_until(found))
        publish_event(
            self.publisher,
            SignedOut(
                entity_type=SUBJECT,
                entity_id=subject,
                tenant=None if found is None else found.tenant,
                session=session,
            ),
        )

    def revoke_session(self, session: str, subject: str = "") -> None:
        """End `session` now — a logout, "sign out this device" from `sessions_of`: its refresh
        tokens and access tokens refused at once, what it held removed. `subject` names whose it
        was in the `SignedOut` announced, and finds how long the revocation must hold and the
        tenant it worked in."""
        self._signed_out(session, subject, self._newest_token(session, subject))

    def _refuse_reused(
        self, session: str, signed_in: Identity, answer: WhenReused
    ) -> exceptions.Unauthenticated:
        """The refusal of a refresh token of `session` used again, logged and announced; the
        session ended first when `answer` is `REVOKE_SESSION`."""
        revoked = answer is WhenReused.REVOKE_SESSION
        logger.warning(
            "a refresh token was used again: refused",
            subject=signed_in.subject,
            session=session[:12],
            session_revoked=revoked,
        )
        if revoked:
            newest = self._newest_token(session, signed_in.subject)
            self._end_session(session, self._revoked_until(newest))
        publish_event(
            self.publisher,
            RefreshTokenReused(
                entity_type=SUBJECT,
                entity_id=signed_in.subject,
                tenant=signed_in.tenant,
                session=session,
                session_revoked=revoked,
            ),
        )
        return exceptions.Unauthenticated(
            "refresh token reused: the session was revoked"
            if revoked
            else "refresh token already used"
        )

    def _find_by_family(
        self, refresh_tokens: RefreshTokens, token: str
    ) -> RefreshRecord | None:
        """The newest token of the session `token` was one of — it was rotated, maybe so long ago
        that the store forgot it —, `None` when its family is not that session's: anybody may
        write a session in a token."""
        newest = (
            refresh_tokens.find_session(_session_in(token)) if _family_in(token) else None
        )
        if newest is None or newest.family is None:
            return None
        same = hmac.compare_digest(digest(_family_in(token)), newest.family)
        return newest if same else None

    def _find_live(
        self,
        refresh_tokens: RefreshTokens,
        token: str,
        client: str | None,
        now: datetime,
    ) -> RefreshRecord:
        """The record a refresh with `token` continues from — its own; used before, its session's
        newest — `Unauthenticated` when it is unknown, past its idle time or its session's end,
        another client's than the one named, or taken back."""
        record = refresh_tokens.find(digest(token))
        if record is None or record.rotated_at is not None:
            record = self._find_by_family(refresh_tokens, token) or record
        if record is None:
            raise exceptions.Unauthenticated("unknown refresh token")
        if now >= record.ends_at:
            raise exceptions.Unauthenticated("session expired")
        if client is not None and record.client != client:
            raise exceptions.Unauthenticated("refresh token issued to another client")
        revoked = self._revocation_reason(record)
        if revoked is not None:
            raise exceptions.Unauthenticated(revoked)
        return record

    def _held_by(self, session: str) -> Mapping[str, Any]:
        """What `session` holds on the server — nothing without `session_attributes`,
        `Unauthenticated` once it ended."""
        if self.session_attributes is None:
            return {}
        held = self.session_attributes.find(session)
        if held is None:
            raise exceptions.Unauthenticated("the session ended")
        return held

    def _admit_reused(
        self,
        refresh_tokens: RefreshTokens,
        token: str,
        signed_in: Identity,
        successor: RefreshRecord,
        now: datetime,
    ) -> None:
        """`successor` stored for a `token` used already — before, or by a refresh racing this
        one —, when `when_reused_for` admits it.

        1. Accepted: `successor` takes the place of the session's newest token, whoever holds
           that one. Every token of the session is good, so it stays one record however many
           clients refresh it.
        2. Not accepted, and past `reuse_grace` of its first use: refused (`_refuse_reused`).
        Final: one client refreshing twice at once — two tabs, requests in parallel —:
        `successor` beside the token the other refresh got, which is still to be used.
        """
        answer = self.when_reused_for(signed_in, signed_in.client)
        if answer is WhenReused.ACCEPT:
            newest = refresh_tokens.find_session(successor.session)
            if (
                newest is not None
                and newest.family == successor.family
                and refresh_tokens.rotate(newest.digest, successor, now)
            ):
                return
        else:
            used = refresh_tokens.find(digest(token))
            if (
                used is None
                or used.rotated_at is None
                or now - used.rotated_at > self.reuse_grace
            ):
                raise self._refuse_reused(successor.session, signed_in, answer)
        refresh_tokens.save(successor)

    def _require_member(self, subject: str, tenant: str) -> None:
        """`PermissionDenied` unless `subject` belongs to `tenant` — `ProgrammingError` with no
        `memberships` to say so."""
        if self.memberships is None:
            raise exceptions.ProgrammingError(
                "switching a session's tenant needs memberships= — the tenants each subject "
                "belongs to: TokenIssuer(..., memberships=tenancy.memberships)"
            )
        if tenant not in self.memberships.tenants_of(subject):
            raise exceptions.PermissionDenied(
                subject, f"a member of {tenant}", f"{subject} is no member of {tenant}"
            )

    def _require_session_attributes(self, what: str) -> SessionAttributes:
        """The session attributes given — `ProgrammingError` without them: `what` is written
        there."""
        if self.session_attributes is None:
            raise exceptions.ProgrammingError(
                f"{what} needs session_attributes= — what a session holds on the server: "
                "TokenIssuer(..., session_attributes=KeyValueSessionAttributes())"
            )
        return self.session_attributes

    def _store_active_tenant(self, session: str, tenant: str, lives: timedelta) -> bool:
        """`tenant` stored as the one `session` works in, its other attributes as they are —
        `False` when the session ended."""
        attributes = self._require_session_attributes("moving a session to another tenant")
        return (
            attributes.update(session, lambda held: {**held, ACTIVE_TENANT: tenant}, lives)
            is not None
        )

    def _announce_switch(
        self, record: RefreshRecord, previous: str | None, tenant: str
    ) -> None:
        """`TenantSwitched` told: the session of `record`, from `previous` to `tenant`."""
        publish_event(
            self.publisher,
            TenantSwitched(
                entity_type=SUBJECT,
                entity_id=record.subject,
                session=record.session,
                previous=previous,
                tenant=tenant,
            ),
        )

    def refresh(
        self,
        refresh_token: str,
        client: str | None = None,
        scopes: Iterable[str] | None = None,
        tenant: str | None = None,
    ) -> IssuedTokens:
        """A new pair for a refresh token, which is rotated — for `client` alone when it is
        named: a refresh token issued to one client is never another's (RFC 6749 §6). `scopes`,
        when given, narrows the access token to a subset of what the session was granted; the
        refresh token keeps the whole grant. `tenant`, when it names another than the session's,
        moves the session there — a member of several companies switching without signing in
        again (WorkOS's `switchToOrganization`). The roles the sign-in gave held in the tenant it
        signed in to: a moved session carries none of them, and its roles in the new tenant are
        the resolvers' (`MembershipRoles` reads the member's role there).

        1. Unknown, past its idle time or its session's end, issued to another client than the
           one named, its session revoked or its subject signed out everywhere since:
           `Unauthenticated`, the token left unused. One used before continues from its session's
           newest.
        2. `scopes` beyond the grant: `OAuthError(invalid_scope)`, the token left unused.
        3. With `session_attributes`, what the session holds — gone, the session ended:
           `Unauthenticated` — and the tenant it was moved to since this token was issued.
        4. A `tenant` its subject is no member of — `memberships` say so —: `PermissionDenied`,
           the token left unused.
        5. Rotated atomically — of refreshes racing with one token, one wins; used already, what
           `when_reused_for` says —, a switch recorded with it, so every later refresh is in the
           new tenant.
        Final: a new access token of the same session — the identity of its sign-in, in its
        tenant, with what it holds, resolved again by `resolvers` — and a new refresh token; what
        the session holds lives as long as the new one, its values written by nobody but a
        switch. A switch is announced: `TenantSwitched`.
        """
        refresh_tokens = self._require_refresh_tokens()
        now = self._now()
        record = self._find_live(refresh_tokens, refresh_token, client, now)
        granted = record.scopes if scopes is None else frozenset(scopes)
        if not granted <= record.scopes:
            raise exceptions.OAuthError(
                exceptions.OAuthErrorCode.INVALID_SCOPE,
                "a scope the session was not granted",
            )
        held = self._held_by(record.session)
        current = self._in_active_tenant(record, held)
        signed_in = Identity(
            subject=record.subject,
            kind=IdentityKind(record.kind),
            tenant=current.tenant,
            roles=current.roles,
            scopes=granted,
            client=record.client,
            claims=_claims_in(held),
            session=record.session,
            assurance=record.assurance,
        )
        switched_to = tenant if tenant is not None and tenant != current.tenant else None
        if switched_to is not None:
            self._require_member(record.subject, switched_to)
            current = current.model_copy(update={"tenant": switched_to, "roles": frozenset()})
        same_family = digest(_family_in(refresh_token)) == record.family
        successor_token = _refresh_token(
            record.session, _family_in(refresh_token) if same_family else random_token("", 16)
        )
        successor = self._build_refresh_record(successor_token, current, now)
        first_use = record.digest == digest(refresh_token) and record.rotated_at is None
        if not first_use or not refresh_tokens.rotate(record.digest, successor, now):
            self._admit_reused(refresh_tokens, refresh_token, signed_in, successor, now)
        if self.session_attributes is not None:
            lives = self._attributes_ttl(successor.ends_at)
            still_open = (
                self.session_attributes.extend(record.session, lives)
                if switched_to is None
                else self._store_active_tenant(record.session, switched_to, lives)
            )
            if not still_open:
                raise exceptions.Unauthenticated("the session ended")
        if switched_to is not None:
            self._announce_switch(record, signed_in.tenant, switched_to)
            signed_in = signed_in.in_tenant(switched_to)
        access = self._sign_access_token(
            self._resolve_claims(signed_in),
            record.session,
            record.authenticated_at,
            record.assurance,
            granted,
            record.client,
            record.audience,
        )
        return IssuedTokens(
            access_token=SecretStr(access),
            refresh_token=SecretStr(successor_token),
            expires_in=int(self.access_ttl.total_seconds()),
            session=record.session,
            scope=granted,
        )

    def sessions_of(self, subject: str) -> list[RefreshRecord]:
        """The sessions `subject` is signed in on — one each, its newest token; none it signed
        out of, nor any begun before it signed out everywhere — oldest first."""
        return sorted(
            (
                one
                for one in self._newest_sessions(subject).values()
                if self._revocation_reason(one) is None
            ),
            key=lambda one: one.authenticated_at,
        )

    def _live_session(self, session: str, subject: str) -> RefreshRecord:
        """The live session `session` of `subject` — `Unauthenticated` when it is none of
        theirs, ended, was revoked or signed out everywhere."""
        self._require_refresh_tokens()
        newest = self._newest_token(session, subject)
        if newest is None or self._revocation_reason(newest) is not None:
            raise exceptions.Unauthenticated("the session ended")
        return newest

    def switch_tenant(self, session: str, subject: str, tenant: str) -> None:
        """`session` of `subject` moved to `tenant` from the server: from the next call on, every
        token of it works there — the access token its client already holds, and whatever a
        client that refreshes on its own gets later, though it never names a tenant (an MCP
        connector, a mobile app). The call in play ends in the tenant it began.

            identity = security.identity
            issuer.switch_tenant(identity.session, identity.subject, "globex")

        What the sign-in gave for its own tenant — roles, embedded permissions — stays there, as
        with `refresh(token, tenant=...)`: in the new one they are the resolvers'.

        Context: a service that verifies the token by its signature alone — another service of
        the platform, by `trusted_issuer()` — reads the tenant the token names until it is
        refreshed, `access_ttl` at most.

        1. No `session_attributes`, where the active tenant is stored: `ProgrammingError`.
        2. Not a live session of `subject`: `Unauthenticated`.
        3. The tenant it already works in: nothing.
        4. A tenant `subject` is no member of — `memberships` say so —: `PermissionDenied`.
        5. Stored, atomically, for as long as a refresh at this moment would make it last — one
           racing this is never cut short —; a session ended meanwhile is not opened again.
        Final: `TenantSwitched` announced.
        """
        self._require_session_attributes("switching a session's tenant")
        record = self._live_session(session, subject)
        if tenant == record.tenant:
            return
        self._require_member(subject, tenant)
        if not self._store_active_tenant(
            session, tenant, self._attributes_ttl(self._ends_if_idle(record, self._now()))
        ):
            raise exceptions.Unauthenticated("the session ended")
        self._announce_switch(record, record.tenant, tenant)

    def update_session(
        self, session: str, subject: str, attributes: Mapping[str, Any]
    ) -> None:
        """What `session` of `subject` holds on the server, with `attributes` written over it —
        the others as they are —: every identity of it carries them in its `claims` from the next
        call on. Atomic: a refresh or another change at the same time loses nothing.

            issuer.update_session(identity.session, identity.subject, {"plan": "pro"})

        `Unauthenticated` when it is no live session of `subject`. A change that reads what is
        there first is `issuer.session_attributes.update(session, change, ttl)`."""
        held = self._require_session_attributes("changing what a session holds")
        record = self._live_session(session, subject)
        lives = self._attributes_ttl(self._ends_if_idle(record, self._now()))
        if held.update(session, lambda found: {**found, **attributes}, lives) is None:
            raise exceptions.Unauthenticated("the session ended")

    def revoke(self, token: str, client: str | None = None) -> None:
        """A logout: the session of `token` — an access or a refresh token — ends now, its
        access tokens refused at once (`revoke_session`). A token this issuer did not issue is
        left alone, and so is one issued to another client than `client` when it is named (RFC
        7009 §2.1): a client takes back only its own tokens, and nobody learns which tokens
        exist."""
        self._require_revocations()
        if self.refresh_tokens is not None and not jws.looks_like_jws(token):
            record = self.refresh_tokens.find(digest(token)) or self._find_by_family(
                self.refresh_tokens, token
            )
            if record is not None and (client is None or record.client == client):
                self.revoke_session(record.session, record.subject)
            return
        try:
            parsed = jws.parse(token)
            key = self.keys.verification().key_for(parsed.key_id, parsed.algorithm)
        except exceptions.Unauthenticated:
            return
        if (
            not key.verify(parsed.signing_input, parsed.signature)
            or parsed.claims.get("iss") != self.issuer
            or (client is not None and parsed.claims.get("client_id") != client)
        ):
            return
        session = parsed.claims.get("sid")
        if isinstance(session, str):
            self.revoke_session(session, str(parsed.claims.get("sub", "")))

    def revoke_subject(self, subject: str, tenant: str | None = None) -> None:
        """ "Sign out everywhere": every token of `subject` issued until now is refused — a
        password changed, an account disabled. With `tenant`, only the sessions working in it
        end — a member taken out of one company stays signed in to its others; each `SignedOut`.

        1. With `tenant`: each live session whose newest token is of that tenant ended — one
           already signed out of, or past its end, left as it is —, and nothing else.
        2. The subject revoked from this second on — what a token's `iat` can say.
        Final: each of its sessions revoked too, so one begun earlier in that same second ends.
        """
        if tenant is not None:
            now = self._now()
            for record in self.sessions_of(subject):
                if record.tenant == tenant and record.ends_at > now:
                    self._signed_out(record.session, subject, record)
            return
        revocations = self._require_revocations()
        sessions = (
            [] if self.refresh_tokens is None else self.refresh_tokens.sessions_of(subject)
        )
        until = max(
            [self._now() + self._longest_session()]
            + [record.ends_at + self.access_ttl for record in sessions]
        )
        revocations.revoke_subject(subject, until)
        for record in sessions:
            self._end_session(record.session, record.ends_at + self.access_ttl)
        publish_event(
            self.publisher,
            SignedOutEverywhere(entity_type=SUBJECT, entity_id=subject),
        )

    def trusted_issuer(self) -> TrustedIssuer:
        """What a verifier trusts about this issuer — its name, audience and the resources it
        serves, keys and how its claims
        read: `JwtProvider.for_token_issuer(issuer)` verifies by it, and another service of the
        platform by `TrustedIssuer(..., keys=PublicKeys(issuer.jwks()["keys"]), mapping=TokenIssuer.mapping)`.
        """
        return TrustedIssuer(
            self.issuer,
            audience=self.audience,
            keys=self.keys.verification(),
            mapping=CLAIM_MAPPING,
            required=frozenset({"exp", "sub", "sid"}),
            accepts_audience=self.serves_audience if self.resources is not None else None,
        )

    def jwks(self) -> dict[str, Any]:
        """The public keys other services verify these tokens with — asymmetric keys only."""
        return self.keys.jwks()


def _refresh_token(session: str, family: str) -> str:
    """A new refresh token of `session`: `rt_<session>~<family>~<secret>` — never three
    parts by dots, which is a JWT."""
    return f"rt_{session}~{family}~{random_token()}"


def _session_in(token: str) -> str:
    """The session a refresh token says it is of."""
    return token.removeprefix("rt_").partition("~")[0]


def _family_in(token: str) -> str:
    """The family secret a refresh token carries — empty for one of another shape."""
    parts = token.split("~")
    return parts[1] if len(parts) == 3 else ""


def _claims_in(held: Mapping[str, Any]) -> dict[str, Any]:
    """What a session holds, as its identity's claims — its active tenant is the identity's
    tenant, never a claim of its own."""
    return {name: value for name, value in held.items() if name != ACTIVE_TENANT}


class SessionAttributesResolver:
    """The resolver that gives a verified identity of a session what the session holds on the
    server: its attributes as claims — the token's own win a clash (#336) —, and the tenant it was
    moved to (#481).

    Context: a token whose session holds nothing any more was revoked, expired or never held
    anything under these attributes: `Unauthenticated`, so the client refreshes — and signs in
    again when its session is gone. Moved to another tenant than the token names, the identity is
    in that one, without the roles and permissions the token carries for its own.
    """

    def __init__(self, attributes: SessionAttributes) -> None:
        self.attributes = attributes

    def resolve(self, identity: Identity) -> Identity:
        if identity.session is None:
            return identity
        held = self.attributes.find(identity.session)
        if held is None:
            raise exceptions.Unauthenticated("the session ended")
        claims = {**_claims_in(held), **identity.claims}
        active = held.get(ACTIVE_TENANT, identity.tenant)
        if active == identity.tenant:
            return identity.model_copy(update={"claims": claims})
        return identity.model_copy(update={"claims": claims}).in_tenant(active)
