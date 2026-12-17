"""Requirements an administrator adds to a use case at runtime, beside what its code declares —
for every tenant (the platform's) or for one tenant (that tenant's): every permission named and,
when roles are named, one of them.

    AccessPolicy(command="billing.services.approve.CommandApprovePayment",
                     permissions=frozenset({"billing.payment.approve"}))          every tenant
    AccessPolicy(command="...CommandApprovePayment", tenant="bo",
                     roles=frozenset({"cash.supervisor@bo"}))                      tenant bo only

Context: a use case is named by its Command's dotted name — what `describe()` lists — so two
bounded contexts with a Command of one name never share what is added to either. Each scope is
one versioned document, written over the version it was read at. They only ever add: what the
code declares holds whatever is added here.
"""

from pydantic import ConfigDict

from sincpro_framework.auth.administration.domain.versioned_store import VersionedStore
from sincpro_framework.sincpro_abstractions import DataTransferObject


class AccessPolicy(DataTransferObject):
    """What a use case requires besides its code's declaration."""

    model_config = ConfigDict(frozen=True)

    command: str
    """The Command's dotted name — `module.CommandApprovePayment`, as `describe()` lists it."""
    tenant: str | None = None
    """The tenant it holds for — `None`: every tenant, the platform's."""
    permissions: frozenset[str] = frozenset()
    """Every one of them — each a permission the code declares."""
    roles: frozenset[str] = frozenset()
    """One of them, when any is named."""


class AccessPolicies(DataTransferObject):
    """The requirements added for one scope, and the version they were written under."""

    model_config = ConfigDict(frozen=True)

    version: int = 0
    requirements: tuple[AccessPolicy, ...] = ()

    def find(self, command: str) -> AccessPolicy | None:
        """What is added to `command` here — `None` when nothing is."""
        return next((one for one in self.requirements if one.command == command), None)

    def replace(self, added: AccessPolicy) -> "AccessPolicies":
        """The next version, with `added` new or in place of what its Command had."""
        others = tuple(one for one in self.requirements if one.command != added.command)
        return AccessPolicies(version=self.version + 1, requirements=(*others, added))

    def remove(self, command: str) -> "AccessPolicies":
        """The next version, with nothing added to `command`."""
        return AccessPolicies(
            version=self.version + 1,
            requirements=tuple(one for one in self.requirements if one.command != command),
        )


class AccessPolicyStore(VersionedStore[AccessPolicies]):
    """The port: the access policies, one `AccessPolicies` per scope — `None`
    for every tenant, a tenant for its own."""
