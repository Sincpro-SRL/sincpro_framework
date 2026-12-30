"""What the registered claims of a JWT say (RFC 7519 §4.1): dates, audiences and names read from the
payload, and the rules it is accepted by. Nothing here signs or verifies: a payload that reaches it was
verified already."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sincpro_framework.plugins.auth.common.domain import exceptions


def numeric_date(claims: Mapping[str, Any], name: str, what: str = "token") -> float | None:
    """The NumericDate `claims[name]` — seconds since the epoch — or `None` when absent;
    `Unauthenticated` when it is there and not a number.

    Context: `True` is an `int` to Python and never a date to JOSE.
    """
    value = claims.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise exceptions.Unauthenticated(f"{what}'s {name} is not a date")
    return float(value)


def claim_datetime(claims: Mapping[str, Any], name: str) -> datetime | None:
    """The NumericDate `claims[name]` as a UTC `datetime`, or `None` when absent."""
    seconds = numeric_date(claims, name)
    return None if seconds is None else datetime.fromtimestamp(seconds, UTC)


def audiences_of(claims: Mapping[str, Any]) -> frozenset[str]:
    """The `aud` claim as a set — RFC 7519 allows a string or an array."""
    aud = claims.get("aud")
    if aud is None:
        return frozenset()
    if isinstance(aud, str):
        return frozenset({aud})
    if isinstance(aud, list) and all(isinstance(one, str) for one in aud):
        return frozenset(aud)
    raise exceptions.Unauthenticated("token's aud is not a string or a list of strings")


@dataclass(frozen=True)
class ClaimRules:
    """What a JWT's registered claims must say to be accepted — RFC 7519 §4.1, with `leeway`
    seconds of clock skew either way.

        ClaimRules(issuer="https://auth.sincpro.com.bo/realms/sincpro",
                   audiences=frozenset({"billing"}), required=frozenset({"exp", "sub"}))
            .check(claims, now=time.time())

    Context: `audiences=None` does not check `aud` — only for a token whose audience is checked
    another way (the service token's own `aud`); an empty set is never what anyone means.
    """

    issuer: str | None = None
    audiences: frozenset[str] | None = None
    leeway: float = 60.0
    required: frozenset[str] = frozenset({"exp"})
    what: str = "token"
    """How a refusal names the credential: `token`, `service token`, `DPoP proof`."""
    accepts_audience: Callable[[str], bool] | None = field(default=None, compare=False)
    """An audience accepted besides `audiences` — the resources an issuer serves when they are
    not a fixed list: one per tenant, say (#335)."""

    def __post_init__(self) -> None:
        """An empty set of audiences is a `ProgrammingError`: it would accept no token, and is
        always a configuration that forgot to say which."""
        if self.audiences is not None and not self.audiences:
            raise exceptions.ProgrammingError("ClaimRules(audiences=…) names no audience")

    def names_an_audience(self, claims: Mapping[str, Any]) -> bool:
        """Whether `aud` names one of `audiences`, or one `accepts_audience` accepts."""
        named = audiences_of(claims)
        if self.audiences is not None and named & self.audiences:
            return True
        return self.accepts_audience is not None and any(
            self.accepts_audience(one) for one in named
        )

    def check(self, claims: Mapping[str, Any], now: float) -> None:
        """Refuse `claims` with `Unauthenticated` saying why, or accept them silently.

        1. Every required claim is present.
        2. `iss` is the issuer, when one is named.
        3. `aud` names one of the audiences, when they are named.
        4. `exp`: refused from `exp + leeway` on.
        5. `nbf`: refused before `nbf - leeway`.
        Final: `iat` later than `now + leeway` is refused — a token from the future is forged
        or comes from a clock that cannot be trusted.
        """
        for name in sorted(self.required):
            if claims.get(name) is None:
                raise exceptions.Unauthenticated(f"{self.what} lacks {name}")
        if self.issuer is not None and claims.get("iss") != self.issuer:
            raise exceptions.Unauthenticated(f"{self.what} is from another issuer")
        if self.audiences is not None and not self.names_an_audience(claims):
            raise exceptions.Unauthenticated(f"{self.what} is for another audience")
        expires = numeric_date(claims, "exp", self.what)
        if expires is not None and now >= expires + self.leeway:
            raise exceptions.Unauthenticated(f"{self.what} expired")
        not_before = numeric_date(claims, "nbf", self.what)
        if not_before is not None and now < not_before - self.leeway:
            raise exceptions.Unauthenticated(f"{self.what} is not valid yet")
        issued = numeric_date(claims, "iat", self.what)
        if issued is not None and issued > now + self.leeway:
            raise exceptions.Unauthenticated(f"{self.what} was issued in the future")


def claim_names(value: Any) -> frozenset[str]:
    """A claim that holds names as a set: a space-separated string (`scope`) or a list of
    strings (`scp`, `roles`); anything else is no names.

        claim_names("openid billing:read")       ->  {"openid", "billing:read"}
        claim_names(["admin", "accountant"])     ->  {"admin", "accountant"}
    """
    if isinstance(value, str):
        return frozenset(value.split())
    if isinstance(value, Iterable) and not isinstance(value, (bytes, Mapping)):
        return frozenset(one for one in value if isinstance(one, str))
    return frozenset()
