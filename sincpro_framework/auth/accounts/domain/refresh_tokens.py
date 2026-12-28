"""The refresh tokens this service issued: what is stored of each — never the token, its digest —
and the store that rotates them atomically. Every token rotated from a session's first shares
its `session`.

    rt_<session>~<family>~<secret>     what the client holds

Context: a token used again is recognized for as long as its session lives — without a record per
refresh —, and what it gets is the project's choice (`WhenReused`). The token says its session and
its family, a secret only the session's own tokens carry: once the store forgot a rotated token,
the family still proves it was one of them. The session alone proves nothing — it is in every
access token.
"""

from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import ConfigDict

from sincpro_framework.auth.common.domain.identity import Assurance
from sincpro_framework.sincpro_abstractions import DataTransferObject


class WhenReused(StrEnum):
    """What a refresh token already used gets when it is presented again —
    `TokenIssuer(when_reused=...)`, or per client and tenant with `TokenIssuer.when_reused_for`.
    """

    ACCEPT = "accept"
    """A new pair of the same session, like any refresh: clients that share a credential all go
    on, and none of them ends another."""
    REFUSE = "refuse"
    """That call is refused, and nothing else: the session goes on with its newest token."""
    REVOKE_SESSION = "revoke_session"
    """Refused, and its session ends for everybody who holds a token of it — against a stolen
    token (RFC 9700 §4.14.2)."""


class RefreshRecord(DataTransferObject):
    """A refresh token this service issued, stored by its digest — never the token. Every token
    rotated from a session's first one shares its `session` (the token family of RFC 9700)."""

    model_config = ConfigDict(frozen=True)

    digest: str
    session: str
    subject: str
    kind: str = "user"
    tenant: str | None = None
    client: str | None = None
    audience: str | None = None
    """The resource the session's tokens are for (RFC 8707) — the issuer's own when `None`."""
    roles: frozenset[str] = frozenset()
    """The roles the identity carried at sign-in — carried again by every refreshed token."""
    scopes: frozenset[str] = frozenset()
    assurance: Assurance = Assurance()
    authenticated_at: datetime
    issued_at: datetime
    expires_at: datetime
    """When this token stops working unused — `idle_ttl` after it was issued."""
    session_ends: datetime | None = None
    """When the session ends whatever is done — `at_most` after it started; `None`, it lasts
    while it is used (#337)."""
    rotated_at: datetime | None = None
    family: str | None = None
    """The digest of the secret every refresh token of the session carries — what proves a token
    the store no longer has was one of them."""
    idle_ttl: timedelta | None = None
    """How long each of the session's tokens lives unused — chosen at sign-in
    (`TokenIssuer.lifetime_for`); `None`, the issuer's `idle_ttl`."""

    @property
    def ends_at(self) -> datetime:
        """When this token stops working, whatever else happens — its idle expiry, never past
        its session's end."""
        if self.session_ends is None:
            return self.expires_at
        return min(self.expires_at, self.session_ends)


class RefreshTokens(ABC):
    """The port: refresh tokens by digest, rotated atomically."""

    @abstractmethod
    def save(self, record: RefreshRecord) -> None:
        """Store `record` — a session's first refresh token."""

    @abstractmethod
    def find(self, digest: str) -> RefreshRecord | None:
        """The record under `digest`, rotated or not; `None` when there is none — a store may
        forget a rotated one some time after, once it answers `find_session`."""

    @abstractmethod
    def rotate(self, digest: str, successor: RefreshRecord, at: datetime) -> bool:
        """Mark `digest` rotated at `at` and store `successor` — only when it was not rotated yet,
        atomically: of two refreshes racing with one token, exactly one wins."""

    def find_session(self, session: str) -> RefreshRecord | None:
        """The newest live token of `session` — what recognizes a token used before that the
        store forgot. `None`, the default, is a store that forgets none."""
        return None

    @abstractmethod
    def sessions_of(self, subject: str) -> list[RefreshRecord]:
        """The live refresh token of each session `subject` holds — a "signed in on" screen."""
