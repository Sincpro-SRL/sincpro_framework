"""What a session of a `TokenIssuer` holds on the server beside its tokens: how long it lives,
what the sign-in knew that never goes in a token, and the tenant it was moved to (#336, #337,
#481).

    SessionLifetime(idle=timedelta(days=30))                       only while it is used
    SessionLifetime(idle=timedelta(days=14), at_most=timedelta(days=90))

    attributes.save("sid_9f…", {"credential": "…"}, ttl=timedelta(days=30))
    attributes.find("sid_9f…")      ->  {"credential": "…"}      every refresh and every call
    attributes.extend("sid_9f…", ttl=timedelta(days=30))          its life alone, at a refresh
    attributes.update("sid_9f…", change, ttl=timedelta(days=30))  read, changed, written at once
    attributes.delete("sid_9f…")                                  the session revoked

Context: an access token is read by whoever holds it — the client, its logs. What a sign-in
learned that the service needs on every call but nobody else may read (the customer's credential
to its ERP, the plan it bought, the agents it enabled) stays on the server, keyed by the
session's digest, and comes back into the identity when the token is verified. A session is
written from two sides at once — a client refreshing on its own, a use case changing it —: what
only extends its life never writes its values, and what changes them compares before it writes.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any, Protocol

from pydantic import ConfigDict

from sincpro_framework.sincpro_abstractions import DataTransferObject

ACTIVE_TENANT = "sincpro:active_tenant"
"""The attribute holding the tenant a session was moved to — written by `TokenIssuer` alone, and
never shown as a claim. Absent, the session works in the tenant its tokens name."""


class SessionLifetime(DataTransferObject):
    """How long one session lives: `idle` after its last refresh, and never past `at_most` after
    it began — `None`, no absolute end: it lasts while it is used."""

    model_config = ConfigDict(frozen=True)

    idle: timedelta
    at_most: timedelta | None = None


class SessionAttributes(ABC):
    """The port: what a session holds on the server, by its id — stored by digest."""

    @abstractmethod
    def save(self, session: str, values: Mapping[str, Any], ttl: timedelta) -> None:
        """Store `values` for `session` for `ttl` — replacing what it held."""

    @abstractmethod
    def find(self, session: str) -> dict[str, Any] | None:
        """What `session` holds — `None` when nothing: never saved, expired or deleted."""

    @abstractmethod
    def extend(self, session: str, ttl: timedelta) -> bool:
        """Give what `session` holds `ttl` from now, its values not written — so a change made
        at the same time is never lost; `False` when it holds nothing."""

    @abstractmethod
    def update(
        self,
        session: str,
        change: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        ttl: timedelta,
    ) -> dict[str, Any] | None:
        """What `session` holds replaced by what `change` answers for it, for `ttl` — atomically:
        of two changes at once neither is lost, so `change` may be asked again and does nothing
        else. What it holds now; `None`, nothing written, when it held nothing.

            attributes.update("sid_9f…", lambda held: {**held, "plan": "pro"}, a_month)
                ->  {"credential": "…", "plan": "pro"}
        """

    @abstractmethod
    def delete(self, session: str) -> None:
        """Remove what `session` holds — the session revoked; nothing when it held nothing."""


class TenantMemberships(Protocol):
    """The tenants each subject belongs to — the ones a session may switch to
    (`TokenIssuer.switch_tenant(...)`, `refresh(token, tenant=...)`). Tenancy's `Memberships` answers it:
    `TokenIssuer(..., memberships=tenancy.memberships)`."""

    def tenants_of(self, subject: str) -> Mapping[str, Any]:
        """The tenants `subject` belongs to, by id."""
        ...
