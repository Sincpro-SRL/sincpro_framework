"""An API key as it is stored — its digest, never the secret — and the port where the keys live."""

import secrets
from abc import ABC, abstractmethod
from datetime import datetime

from sincpro_framework.plugins.auth.common.infrastructure.digests import digest
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


def api_key_digest(key: str) -> str:
    """The SHA-256 of `key`, in hex — what a store saves and looks a key up by.

    Context: an API key is a long random secret, so a plain hash is enough — no salt, no
    stretching — and it lets the store find the key in one lookup instead of comparing each.

        api_key_digest("sk_3f9…")   ->  "a1b2…" (64 hex characters)
    """
    return digest(key)


class ApiKey(ImmutableDataTransferObject):
    """Who a key stands for — never the key itself, which only its `digest` remembers."""

    subject: str
    tenant: str | None = None
    permissions: frozenset[str] = frozenset()
    digest: str = ""
    revoked: bool = False
    scopes: frozenset[str] = frozenset()
    """What the key may be used for, beside its permissions — a ceiling a resolver applies."""
    expires_at: datetime | None = None
    """When the key stops working, UTC — `None` for a key revoked only by hand."""


class ApiKeyStore(ABC):
    """The port where the keys live — `find` and `save` by digest; issuing and revoking come
    with it.

    Context: a project stores its keys in its own table by implementing the two abstract
    methods; `issue` and `revoke` are written once here, so no store can save a secret by
    mistake.
    """

    @abstractmethod
    def find(self, digest: str) -> ApiKey | None:
        """The key stored under `digest`, revoked or not; `None` when none is."""

    @abstractmethod
    def save(self, key: ApiKey) -> None:
        """Store `key` under its `digest`, replacing what was there."""

    def issue(self, key: ApiKey) -> str:
        """A new secret for `key`, stored by its digest — the only time the secret is seen."""
        secret = f"sk_{secrets.token_urlsafe(32)}"
        self.save(key.model_copy(update={"digest": api_key_digest(secret)}))
        return secret

    def revoke(self, secret_or_digest: str) -> None:
        """Mark a key revoked — by its secret, or by its digest when the secret is gone.

        Context: an operator rarely holds the secret after it was handed on; the digest, which
        the store shows, is enough. The key stays stored, flagged, so a call with it is told
        "revoked api key" instead of "unknown api key".

            keys.revoke("sk_3f9…")        # by the secret
            keys.revoke("a1b2…")          # by its digest (64 characters)

        1. A 64-character value is taken as a digest; anything else is hashed first.
        2. The key under that digest is looked up — an unknown one is left alone, no error.
        Final: the key is saved again with `revoked=True`.
        """
        digest = (
            secret_or_digest
            if len(secret_or_digest) == 64
            else api_key_digest(secret_or_digest)
        )
        found = self.find(digest)
        if found is not None:
            self.save(found.model_copy(update={"revoked": True}))
