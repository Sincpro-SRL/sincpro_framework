"""`KeySources`: the keys of several sources, each verifying its own algorithms — an issuer that
moves from a shared secret to keys it publishes, or from one key server to another, is verified
by both until its last old token expired.

    KeySources(Jwks("https://auth.acme.bo/certs"), SharedSecrets({"2026-09": secret}))

Context: a source is asked only for the algorithms it verifies, so a public key is never taken for
an HMAC secret (the algorithm-confusion attack), however many sources there are.
"""

from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.keys import KeySource, VerificationKey


class KeySources(KeySource):
    """Several `KeySource`s as one, asked in the order given."""

    def __init__(self, *sources: KeySource) -> None:
        """At least one source, or `ProgrammingError`."""
        if not sources:
            raise exceptions.ProgrammingError("KeySources needs at least one source")
        self.sources = sources
        self.algorithms: frozenset[str] = frozenset(
            algorithm for source in sources for algorithm in source.algorithms
        )

    def key_for(self, key_id: str | None, algorithm: str) -> VerificationKey:
        """The key of the first source that verifies `algorithm` and holds `key_id` —
        `Unauthenticated`, as the last one asked said it, when none does."""
        refusal = exceptions.Unauthenticated(f"token signed with {algorithm}, not accepted")
        for source in self.sources:
            if algorithm not in source.algorithms:
                continue
            try:
                return source.key_for(key_id, algorithm)
            except exceptions.Unauthenticated as unknown:
                refusal = unknown
        raise refusal
