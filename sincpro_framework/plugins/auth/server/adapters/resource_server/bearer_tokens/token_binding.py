"""What a token presented over HTTP is bound to, checked the same way whoever says so: the claims of
a JWT or the answer of an introspection endpoint carry the same `cnf`.

Context: proofs need the `[jwt]` extra and introspection does not, so `DpopProofs` is only named
here."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.identity import Credentials
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.server.domain.resource_server.token_binding import (
    WhenUnproven,
)

if TYPE_CHECKING:
    from sincpro_framework.plugins.auth.server.adapters.resource_server.bearer_tokens.dpop_proofs import (
        DpopProofs,
    )


def presented_token(
    credentials: Credentials,
    dpop: "DpopProofs | None",
    when_unproven: WhenUnproven,
) -> str | None:
    """The token of `Authorization: Bearer …` — or `DPoP …`, when proofs are verified or a token
    is let in without them."""
    scheme, _, token = credentials.headers.get("authorization", "").partition(" ")
    reads_dpop = dpop is not None or when_unproven is WhenUnproven.ADMIT
    accepted = ("bearer", "dpop") if reads_dpop else ("bearer",)
    return token.strip() or None if scheme.lower() in accepted else None


def verify_binding(
    credentials: Credentials,
    token: str,
    claims: Mapping[str, Any],
    dpop: "DpopProofs | None",
    when_unproven: WhenUnproven,
) -> None:
    """The proof of what `token` is bound to, by its `cnf` — `Unauthenticated` when it fails.

    1. A client certificate (RFC 8705, `x5t#S256`): the connection's must be that one; a
       connection that brought none proves nothing.
    2. A key (RFC 9449, `jkt`): proved to `dpop`; with no `dpop`, nothing is verified.
    Final: unproven, what `when_unproven` says.
    """
    confirmation = claims.get("cnf")
    bound_to = confirmation if isinstance(confirmation, dict) else {}
    certificate = bound_to.get("x5t#S256")
    if certificate is not None and credentials.peer_certificate is not None:
        if jws.certificate_thumbprint(credentials.peer_certificate) != certificate:
            raise exceptions.Unauthenticated("token is bound to another client certificate")
    elif certificate is not None and when_unproven is WhenUnproven.REFUSE:
        raise exceptions.Unauthenticated(
            "token is bound to a client certificate, and the connection brought none"
        )
    if dpop is not None:
        dpop.check(credentials, token, claims)
    elif "jkt" in bound_to and when_unproven is WhenUnproven.REFUSE:
        raise exceptions.Unauthenticated("a DPoP-bound token, and no proofs are verified")
