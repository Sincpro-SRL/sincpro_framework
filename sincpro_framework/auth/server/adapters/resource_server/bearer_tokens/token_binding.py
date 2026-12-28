"""What a token presented over HTTP is bound to, checked the same way whoever says so: the claims of
a JWT or the answer of an introspection endpoint carry the same `cnf`.

Context: proofs need the `[jwt]` extra and introspection does not, so `DpopProofs` is only named
here."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from sincpro_framework.auth.common.domain import exceptions
from sincpro_framework.auth.common.domain.identity import Credentials
from sincpro_framework.auth.common.infrastructure import jws

if TYPE_CHECKING:
    from sincpro_framework.auth.server.adapters.resource_server.bearer_tokens.dpop_proofs import (
        DpopProofs,
    )


def presented_token(credentials: Credentials, dpop: "DpopProofs | None") -> str | None:
    """The token of `Authorization: Bearer …` — or `DPoP …` when proofs are checked."""
    scheme, _, token = credentials.headers.get("authorization", "").partition(" ")
    accepted = ("bearer",) if dpop is None else ("bearer", "dpop")
    return token.strip() or None if scheme.lower() in accepted else None


def verify_binding(
    credentials: Credentials,
    token: str,
    claims: Mapping[str, Any],
    dpop: "DpopProofs | None",
) -> None:
    """A token bound to a client certificate (RFC 8705, `cnf.x5t#S256`) is accepted only over that
    certificate; one bound to a key (RFC 9449, `cnf.jkt`) only with its proof."""
    confirmation = claims.get("cnf")
    pinned = confirmation.get("x5t#S256") if isinstance(confirmation, dict) else None
    if pinned is not None and (
        credentials.peer_certificate is None
        or jws.certificate_thumbprint(credentials.peer_certificate) != pinned
    ):
        raise exceptions.Unauthenticated("token is bound to another client certificate")
    if dpop is not None:
        dpop.check(credentials, token, claims)
    elif isinstance(confirmation, dict) and "jkt" in confirmation:
        raise exceptions.Unauthenticated("a DPoP-bound token, and no proofs are checked")
