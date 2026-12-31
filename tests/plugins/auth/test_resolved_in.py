"""An identity resolved again in the tenant its call chose — what it holds there, and never more
than what it was narrowed to."""

from dataclasses import dataclass, field

from sincpro_framework.plugins.auth import Identity, Permission
from sincpro_framework.plugins.auth.common.domain.resolver import resolved, resolved_in
from sincpro_framework.plugins.auth.common.infrastructure.security_context import (
    acting_tenant,
)


class ShopPermission(Permission):
    READ = "shop.read"
    PAY = "shop.pay"
    AUDIT = "shop.audit"


@dataclass
class HeldIn:
    """The permissions held in each tenant."""

    tenants: dict[str, set[Permission]]
    asked: list[str | None] = field(default_factory=list)

    def resolve(self, identity: Identity) -> Identity:
        tenant = identity.tenant or acting_tenant(identity)
        self.asked.append(tenant)
        held = identity.permissions | self.tenants.get(tenant or "", set())
        return identity.model_copy(update={"permissions": frozenset(held)})


ANA = Identity.user(
    "user:ana", tenant="acme", roles={"admin"}, permissions={ShopPermission.AUDIT}
)


def test_what_it_holds_is_asked_again_in_the_tenant() -> None:
    held = HeldIn({"acme": {ShopPermission.READ}, "globex": {ShopPermission.PAY}})
    of_acme = resolved(ANA, [held])
    assert of_acme.permissions == {ShopPermission.AUDIT, ShopPermission.READ}
    of_globex = resolved_in(of_acme, "globex")
    assert (of_globex.tenant, of_globex.roles) == ("globex", frozenset())
    assert of_globex.permissions == {ShopPermission.PAY}
    assert resolved_in(of_globex, "acme").permissions == {ShopPermission.READ}


def test_asked_for_the_same_tenant_the_resolvers_are_not_run_again() -> None:
    held = HeldIn({})
    of_acme = resolved(ANA, [held])
    assert resolved_in(of_acme, "acme") is of_acme
    assert held.asked == ["acme"]


def test_each_provider_that_resolved_it_is_asked_again() -> None:
    """A provider wrapped to resolve further: what the inner one knows of globex counts too."""
    inner, outer = HeldIn({"globex": {ShopPermission.PAY}}), HeldIn(
        {"globex": {ShopPermission.READ}}
    )
    identity = resolved(resolved(ANA, [inner]), [outer])
    assert resolved_in(identity, "globex").permissions == {
        ShopPermission.PAY,
        ShopPermission.READ,
    }


def test_one_narrowed_after_its_resolvers_gets_nothing_back() -> None:
    """Narrowed by a provider of the project's: another tenant is no way around it."""
    held = HeldIn({"acme": {ShopPermission.READ}, "globex": {ShopPermission.PAY}})
    narrowed = resolved(ANA, [held]).model_copy(update={"permissions": frozenset()})
    assert resolved_in(narrowed, "globex").permissions == frozenset()


def test_how_it_was_resolved_is_no_part_of_who_it_is() -> None:
    plain = Identity.user("user:ana")
    through = resolved(plain, [HeldIn({})])
    assert through == plain
    assert "_resolution" not in through.model_dump_json()
