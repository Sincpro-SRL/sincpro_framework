"""`TrustedIssuer`: one issuer a verifier trusts — who it is, which audience its tokens name,
the keys that verify them, how their claims read and how much clock skew is tolerated. What an
issuer and its verifiers agree on, so the issuer publishes it (`TokenIssuer.trusted_issuer()`)
and a verifier (`JwtProvider`) checks by it."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import timedelta

from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.keys import KeySource
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.common.infrastructure.claim_mapping import ClaimMapping


@dataclass(frozen=True)
class TrustedIssuer:
    """One issuer this service trusts: who it is, which audience its tokens must name, where its
    keys are, how its claims read, and how much clock skew is tolerated."""

    issuer: str
    audience: str | Iterable[str] | None
    """What its tokens must be issued for: one of these — or `None`, whatever they were issued for:
    a token for any other service of the issuer is then good here."""
    keys: KeySource
    mapping: ClaimMapping = field(default_factory=ClaimMapping)
    leeway: timedelta = timedelta(seconds=60)
    required: frozenset[str] = frozenset({"exp", "sub"})
    authorized_parties: frozenset[str] | None = None
    """The clients (`azp`) whose tokens are accepted — every client when `None`."""
    algorithms: frozenset[str] | None = None
    """The algorithms accepted — the key source's when `None`; a subset of them otherwise."""
    accepts_audience: Callable[[str], bool] | None = field(default=None, compare=False)
    """An audience accepted besides `audience` — what a `TokenIssuer`'s `resources` serve,
    a fixed list or one per tenant (RFC 8707, #335)."""

    def __post_init__(self) -> None:
        """Checked once, at construction — a `ProgrammingError` each:

        1. An empty list of audiences: no token could ever name one.
        2. `none`, or an algorithm its keys do not verify.
        Final: the audience held as a set, the algorithms resolved.
        """
        audiences = (
            frozenset({self.audience})
            if isinstance(self.audience, str)
            else None if self.audience is None else frozenset(self.audience)
        )
        if audiences is not None and not audiences:
            raise exceptions.ProgrammingError(
                f"TrustedIssuer {self.issuer!r} names no audience: audience=None accepts any"
            )
        algorithms = self.algorithms if self.algorithms is not None else self.keys.algorithms
        if not algorithms or "none" in algorithms or not algorithms <= self.keys.algorithms:
            raise exceptions.ProgrammingError(
                f"TrustedIssuer {self.issuer!r}: algorithms {sorted(algorithms)} are not all ones "
                f"its keys verify ({sorted(self.keys.algorithms)})"
            )
        object.__setattr__(self, "audience", audiences)
        object.__setattr__(self, "algorithms", algorithms)

    @property
    def audiences(self) -> frozenset[str] | None:
        """The audiences, as a set — `None` for any."""
        return None if self.audience is None else frozenset(self.audience)

    def rules(self) -> jws.ClaimRules:
        """The registered-claim rules its tokens are checked by."""
        return jws.ClaimRules(
            issuer=self.issuer,
            audiences=self.audiences,
            leeway=self.leeway.total_seconds(),
            required=self.required,
            accepts_audience=self.accepts_audience,
        )
