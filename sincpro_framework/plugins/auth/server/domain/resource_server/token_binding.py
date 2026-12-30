"""What a token bound to its holder — to a key (DPoP, RFC 9449) or to a client certificate
(mutual TLS, RFC 8705) — gets when nothing in the call proves who holds it."""

from enum import StrEnum


class WhenUnproven(StrEnum):
    """What a bound token gets when this service cannot verify the binding: no `dpop=` was given,
    or the connection brought no certificate. A proof or a certificate that is there and does not
    match is always refused."""

    ADMIT = "admit"
    """Let in, as any bearer token — so an identity provider starts binding its tokens and the
    services that do not verify it yet go on working (RFC 9449 §7.2)."""
    REFUSE = "refuse"
    """Refused: a token that leaks is of no use without what it is bound to."""
