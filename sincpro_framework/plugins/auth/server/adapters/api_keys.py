"""`ApiKeyProvider`: a key per script, integration or bot, each bound to who it stands for.

    keys = InMemoryApiKeys()
    secret = keys.issue(ApiKey(subject="apikey:ops-bot", tenant="bo", permissions={...}))
    auth = AccessControl(providers=[ApiKeyProvider(keys)])

Context: a key is stored by its SHA-256, never as issued — a store that leaks leaks no key; the
secret is shown once, when issued. The key is read from `header` (`x-api-key` by default), from
`Authorization: ApiKey <key>`, and from the query parameter `query` when one is named — the
last for a legacy client that can send nothing else. `ApiKeyStore` is the port: a project stores
its keys in its own table by implementing two methods.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.identity import (
    Credentials,
    Identity,
    IdentityKind,
)
from sincpro_framework.plugins.auth.common.domain.provider import AuthProvider
from sincpro_framework.plugins.auth.server.domain.resource_server.api_keys import (
    ApiKey,
    ApiKeyStore,
    api_key_digest,
)


class InMemoryApiKeys(ApiKeyStore):
    """An `ApiKeyStore` in a dict — for tests, and for a process issuing its keys at start.

    Context: it forgets every key when the process ends; production stores them in a table.
    """

    def __init__(self) -> None:
        """An empty store."""
        self._by_digest: dict[str, ApiKey] = {}

    def find(self, digest: str) -> ApiKey | None:
        """The key under `digest` from the dict."""
        return self._by_digest.get(digest)

    def save(self, key: ApiKey) -> None:
        """Put `key` in the dict under its digest."""
        self._by_digest[key.digest] = key


class ApiKeyProvider(AuthProvider):
    """An `AuthProvider` that vouches for a caller presenting an API key from `store`.

    Context: what an integration, a script or a bot uses — no login, no expiry, revoked by
    hand. Every key it accepts is a SERVICE identity carrying the subject, tenant and
    permissions the key was issued with; the provider resolves nothing else.
    """

    def __init__(
        self,
        store: ApiKeyStore,
        header: str = "x-api-key",
        query: str | None = None,
        name: str = "api-keys",
        now: Callable[[], datetime] = partial(datetime.now, UTC),
    ) -> None:
        """A provider over `store`, reading the key from `header` and, when named, from the
        query parameter `query` — the header name is lower-cased, as `Credentials` stores them.
        `now` is the clock a key's `expires_at` is judged by.
        """
        self.store = store
        self.header: str = header.lower()
        self.query = query
        self.name = name
        self.now = now

    def security_scheme(self) -> dict[str, Any] | None:
        """An `apiKey` in `header` — the query parameter, a legacy fallback, is not shown."""
        return {"type": "apiKey", "in": "header", "name": self.header}

    def _key_in(self, credentials: Credentials) -> str | None:
        """The key the caller sent, wherever it sent it; `None` when it sent none.

            Authorization: ApiKey sk_3f9…   ->  "sk_3f9…"
            x-api-key: sk_3f9…              ->  "sk_3f9…"
            ?api_key=sk_3f9… (query named)  ->  "sk_3f9…"

        1. `Authorization: ApiKey <key>` wins when present and not blank.
        2. Else the configured `header`.
        Final: else the query parameter, only when one was named.
        """
        scheme, _, value = credentials.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "apikey" and value.strip():
            return value.strip()
        if self.header in credentials.headers:
            return credentials.headers[self.header]
        return credentials.query.get(self.query) if self.query else None

    def authenticate(self, credentials: Credentials) -> Identity | None:
        """The SERVICE identity a known, live key was issued for.

            x-api-key: <secret issued for ops-bot>
                ->  Identity(subject="apikey:ops-bot", kind=SERVICE, provider="api-keys")
            x-api-key: sk_nope        ->  raises Unauthenticated("unknown api key")
            no key at all             ->  None

        1. No key in the credentials: `None` — not this provider's kind, the next is tried.
        2. A key whose digest the store does not know: `Unauthenticated("unknown api key")`.
        3. A revoked key: `Unauthenticated("revoked api key")`.
        4. A key past its `expires_at`: `Unauthenticated("expired api key")`.
        Final: an `Identity` with the key's subject, tenant, permissions, scopes and expiry,
        `provider=name`.
        """
        key = self._key_in(credentials)
        if key is None:
            return None
        stored = self.store.find(api_key_digest(key))
        if stored is None:
            raise exceptions.Unauthenticated("unknown api key")
        if stored.revoked:
            raise exceptions.Unauthenticated("revoked api key")
        if stored.expires_at is not None and self.now() >= stored.expires_at:
            raise exceptions.Unauthenticated("expired api key")
        return Identity(
            subject=stored.subject,
            kind=IdentityKind.SERVICE,
            tenant=stored.tenant,
            permissions=stored.permissions,
            provider=self.name,
            scopes=stored.scopes,
            expires_at=stored.expires_at,
            token_id=stored.digest[:16] or None,
        )
