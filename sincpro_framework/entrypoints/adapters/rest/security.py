"""What the OpenAPI document says of who may call each operation: the schemes of the providers of the guarded
buses, what each operation requires — the declarations `AccessControl` holds, readable by a person, a gateway
or an agent — and what tenancy does with it.
"""

from collections.abc import Iterable
from typing import Any

from sincpro_framework.plugins.auth import OPEN, AccessControl, DeclarationKind
from sincpro_framework.plugins.tenancy import Tenancy


def operation_security(bounded_context: Any, dto: type) -> dict[str, Any]:
    """`security` and `x-sincpro-requires` of the operation answering `dto` on
    `bounded_context`, when the bus is guarded — the fragment every OpenAPI host of the REST
    wire shares.

        operation_security(billing, CommandIssueInvoice)    # @auth.requires("invoice.issue")
        ->  {"security": [{"static": []}], "x-sincpro-requires": ["invoice.issue"],
             "x-sincpro-when-denied": "raise"}
        operation_security(billing, QueryHealth)            # nothing declared
        ->  {"security": [], "x-sincpro-access": "open"}
        operation_security(billing, QueryHealth)            # … and an `every_call` check
        ->  {"security": [{}, {"static": []}], "x-sincpro-access": "open"}
        operation_security(<a bus with no AccessControl>, CommandIssueInvoice)
        ->  {"security": [], "x-sincpro-access": "open"}

    1. A bus with no `AccessControl`: open — an empty `security` says no credential is asked,
       and `x-sincpro-access` says so plainly.
    2. Nothing declared for the DTO: open too; when an `every_call` check may still refuse,
       a credential is optional — `{}` beside each scheme — not unasked.
    3. Otherwise one requirement per provider that has a security scheme.
    Final: a `requires` declaration also says its requirements and what happens when they
    are denied.
    """
    access = AccessControl.of(bounded_context)
    if access is None:
        return {"security": [], "x-sincpro-access": OPEN}
    declaration = access.requirements_of(dto)
    schemes = [one.name for one in access.providers if one.security_scheme() is not None]
    if declaration is None:
        optional = [{}, *({name: []} for name in schemes)] if access.checks else []
        return {"security": optional, "x-sincpro-access": OPEN}
    described: dict[str, Any] = {"security": [{name: []} for name in schemes]}
    if declaration.kind == DeclarationKind.REQUIRES:
        described["x-sincpro-requires"] = [str(one) for one in declaration.requirements]
        described["x-sincpro-when-denied"] = declaration.when_denied.value
    return described


def operation_tenancy(bounded_context: Any, dto: type) -> dict[str, str]:
    """`x-sincpro-tenancy` of the operation answering `dto` on `bounded_context` — what tenancy
    does with it, in `tenancy.describe()`'s words —, when a `Tenancy` is on the bus: a frontend
    reads whether it must name a tenant; nothing when no `Tenancy` is.

        operation_tenancy(billing, CommandIssueInvoice)   ->  {"x-sincpro-tenancy": "isolated"}
        operation_tenancy(<a bus with no Tenancy>, X)     ->  {}
    """
    tenancy = Tenancy.of(bounded_context)
    decided = None if tenancy is None else tenancy.decision_of(bounded_context, dto)
    return {} if decided is None else {"x-sincpro-tenancy": decided}


def security_schemes(bounded_contexts: Iterable[Any]) -> dict[str, Any]:
    """Every provider of the guarded `bounded_contexts` as an OpenAPI security scheme, once each.

        security_schemes([billing, sales])      # StaticProvider and an ApiKeyProvider
        ->  {"static": {"type": "http", "scheme": "bearer"},
             "api-keys": {"type": "apiKey", "in": "header", "name": "x-api-key"}}

    A provider name two buses share is described by the first; one with no scheme is left
    out.
    """
    schemes: dict[str, Any] = {}
    for bounded_context in bounded_contexts:
        access = AccessControl.of(bounded_context)
        for provider in access.providers if access else ():
            scheme = provider.security_scheme()
            if scheme is not None:
                schemes.setdefault(provider.name, scheme)
    return schemes
