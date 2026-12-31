"""What a `Tenancy` says about itself — read off the buses it is on and what was declared through
it, without building a bus: `describe()` for an admin screen, an audit or an agent writing code,
`find_problems()` for a test that keeps the wiring honest — as `AccessControl` answers for auth.

Context: a use case is named as every wire names it (`registered_name`); a replaced handler
answers what its replacement declared. Asked early, either only sees less.
"""

import typing
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from sincpro_framework.common.naming import qualified_name
from sincpro_framework.common.naming.registered_name import registered_name
from sincpro_framework.plugins.tenancy.domain.declaration import TenantDeclaration
from sincpro_framework.plugins.tenancy.domain.description import TenancyDescription
from sincpro_framework.plugins.tenancy.domain.discriminator import WhenUndeclared
from sincpro_framework.plugins.tenancy.services.discrimination import Discriminators
from sincpro_framework.plugins.tenancy.services.interception import UNDECLARED
from sincpro_framework.plugins.tenancy.services.resolution import Resolution
from sincpro_framework.plugins.tenancy.services.tenancies import tenancies

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


def decision_of(bounded_context: "BoundedContext", command: type) -> str | None:
    """What tenancy does with `command` on `bounded_context`, in `describe()`'s words — what a
    wire publishes beside each operation (`x-sincpro-tenancy`); `None` when no `Tenancy` is on
    the bus.

        decision_of(billing, CommandIssueInvoice)   ->  "isolated"
        decision_of(billing, QueryHealth)           ->  "undeclared: isolated by the bus"
        decision_of(<a bus with no Tenancy>, X)     ->  None
    """
    found = tenancies.get(bounded_context)
    if found is None:
        return None
    declared = TenantDeclaration.of(bounded_context.handler_of(command))
    return str(declared) if declared is not None else UNDECLARED[found[1]]


def describe(
    bounded_contexts: Sequence[tuple["BoundedContext", WhenUndeclared]],
    discriminators: Discriminators,
    resolution: Resolution,
) -> TenancyDescription:
    """Everything a `Tenancy` decides and where.

        describe(...)
            ->  TenancyDescription(buses={"billing": WhenUndeclared.ISOLATE},
                    use_cases={"billing.CommandIssueInvoice": "isolated", ...},
                    partitioned={"Invoice": "company_id"}, shared=["Currency"], ...)

    Context: every use case of its buses is listed — what it declared, or what it gets
    declaring nothing.
    """
    declared = discriminators.declared()
    return TenancyDescription(
        buses={
            bounded_context.name: when_undeclared
            for bounded_context, when_undeclared in bounded_contexts
        },
        use_cases={
            registered_name(command, bounded_context.name): (
                str(found)
                if (found := TenantDeclaration.of(handler)) is not None
                else UNDECLARED[when_undeclared]
            )
            for bounded_context, when_undeclared in bounded_contexts
            for command, handler in bounded_context.handlers().items()
        },
        partitioned={
            aggregate.__name__: str(discriminator)
            for aggregate, discriminator in declared.items()
            if discriminator is not None
        },
        shared=sorted(
            aggregate.__name__
            for aggregate, discriminator in declared.items()
            if discriminator is None
        ),
        identifiers=[type(one).__name__ for one in resolution.identifiers],
        memberships=(
            None if resolution.memberships is None else type(resolution.memberships).__name__
        ),
        catalog=None if resolution.catalog is None else type(resolution.catalog).__name__,
        hierarchy=resolution.hierarchy,
        cross_tenant=resolution.cross_tenant is not None,
        publisher=(
            None if resolution.publisher is None else type(resolution.publisher).__name__
        ),
    )


def find_problems(
    bounded_contexts: Sequence[tuple["BoundedContext", WhenUndeclared]],
    declared_classes: Iterable[type],
    discriminators: Discriminators,
    resolution: Resolution,
) -> list[str]:
    """What would not work as declared.

        find_problems(...)   ->  []
        find_problems(...)   ->  ["billing.Orphan declares tenancy but runs on no bus this ...",
                                  "Invoice is partitioned by company, a field it does not hold"]

    1. On no bus: nothing resolves the tenant nor runs what is declared.
    2. A use case declared that no bus it is on runs — its declaration never holds.
    3. A declaration across tenants beside another: across wins, the rest never holds.
    4. Once per tenant with no catalog to list the tenants.
    Final: an aggregate partitioned by a field it does not hold, or referring across tenants
    by a key it does not hold.
    """
    problems = (
        []
        if bounded_contexts
        else [
            "this Tenancy is on no bus: nothing resolves the tenant nor runs what is declared"
        ]
    )
    running: set[type] = set()
    replaced: set[str] = set()
    for bounded_context, _ in bounded_contexts:
        for command, handler in bounded_context.handlers().items():
            running.add(handler)
            replaced.update(bounded_context.replaced_for(command))
            declared = TenantDeclaration.of(handler)
            name = registered_name(command, bounded_context.name)
            if (
                declared is not None
                and declared.across is not None
                and str(declared) != (f"across tenants: {declared.across}")
            ):
                problems.append(
                    f"{name} declares {declared}: across tenants wins, the rest never holds"
                )
            if declared is not None and declared.each is not None and not resolution.catalog:
                problems.append(
                    f"{name} runs once per tenant and Tenancy has no catalog to list them"
                )
    for cls in declared_classes:
        dotted = qualified_name(cls)
        if cls not in running and dotted not in replaced:
            problems.append(
                f"{dotted} declares tenancy but runs on no bus this Tenancy is on"
            )
    for aggregate, discriminator in discriminators.declared().items():
        if discriminator is None:
            continue
        try:
            fields = set(typing.get_type_hints(aggregate))
        except (NameError, TypeError):
            fields = set()
        if fields and discriminator.field not in fields:
            problems.append(
                f"{aggregate.__name__} is partitioned by {discriminator.field}, a field it "
                "does not hold"
            )
        keys = {name for name, _, _ in discriminators.references_of(aggregate)}
        problems += [
            f"{aggregate.__name__} refers across tenants by {one}, which is no EntityID it "
            "holds"
            for one in discriminator.refers_across
            if one not in keys
        ]
    return problems
