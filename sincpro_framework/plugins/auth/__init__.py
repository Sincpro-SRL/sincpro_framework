"""Auth: who is calling and what they may do — the contract every door of the plugin builds on.

    class BillingPermission(Permission):
        ISSUE_INVOICE = "billing.invoice.issue"

    auth = AccessControl[BillingPermission](providers=[...])     # auth.server.adapters', or yours
    auth.on(billing)

    @billing.feature(CommandIssueInvoice)
    @auth.requires(BillingPermission.ISSUE_INVOICE)              # undeclared: open
    class IssueInvoice(Feature): ...

Here: what a use case declares and asks (`AccessControl`, `requires`, `role`, `rule`,
`every_call`, `self.auth`), who calls (`Identity`, `Credentials`, `security`), the ports a project
implements (`AuthProvider`, `IdentityResolver`, `HttpClient`, `ClientAuthentication`), which token is
believed (`TrustedIssuer`, `ClaimMapping`, the HMAC signature styles), every auth error and
`IdentityMiddleware` for an ASGI app of the project's. The adapters the four modules share are in
`auth.common.adapters`, each in its file: `revocations`, `server_metadata` (OIDC discovery),
`jose_keys`, `public_keys`, `shared_secrets`.

The auth modules are documented under `docs/application_components/identity/`:

    sincpro_framework.plugins.auth.server     verify what arrives: JWT, introspection, API keys, service
                                      tokens, webhook signatures, mTLS, DPoP proofs, policy engines
    sincpro_framework.plugins.auth.client     present what goes out: token sources, client credentials,
                                      per tenant, exchange, refresh, device code, request signing
    sincpro_framework.plugins.auth.grants     roles and groups the Odoo 20 way: a catalog in code,
                                      `Grants` to resolve, assign and define them at runtime
    sincpro_framework.plugins.auth.accounts   accounts the service manages itself: passwords, lockout,
                                      HTTP Basic, one-time links, TOTP, the token issuer

Context: this package never imports one of the four, and none of them needs an extra to be imported:
what needs `[jwt]` is an adapter. JSON-RPC, REST, FastAPI, gRPC, MCP, queues and `remote_execution`
authenticate by themselves when the bus is guarded.
"""

from sincpro_framework.plugins.auth.access_control.domain.access_policies import (
    AccessPolicy,
    AccessPolicyStore,
)
from sincpro_framework.plugins.auth.access_control.domain.tenant_selection import (
    TenantSelection,
    select_tenants,
)
from sincpro_framework.plugins.auth.access_control.entrypoint.access_control import (
    AccessControl,
)
from sincpro_framework.plugins.auth.access_control.entrypoint.asgi import IdentityMiddleware
from sincpro_framework.plugins.auth.access_control.entrypoint.runtime_policies import (
    RuntimePolicies,
)
from sincpro_framework.plugins.auth.access_control.entrypoint.security import security
from sincpro_framework.plugins.auth.administration.domain.policy import (
    AdministrationPolicy,
    DelegatedAdministration,
    UnrestrictedAdministration,
)
from sincpro_framework.plugins.auth.common.domain.claim_mapping import (
    ClaimMapping,
    ClaimTest,
)
from sincpro_framework.plugins.auth.common.domain.events import (
    AccessPolicyAdded,
    AccessPolicyRemoved,
    AccessRefused,
    AuthEvent,
    CredentialRefused,
    EventPublisher,
)
from sincpro_framework.plugins.auth.common.domain.exceptions import (
    AuthError,
    ConcurrentChange,
    CredentialsRejected,
    EndpointUnavailable,
    GrantRejected,
    InvalidGrant,
    MissingCredentials,
    OAuthError,
    OAuthErrorCode,
    PasswordRejected,
    PermissionDenied,
    Unauthenticated,
)
from sincpro_framework.plugins.auth.common.domain.http import (
    ClientAuthentication,
    HttpAnswer,
    HttpClient,
    HttpRequest,
)
from sincpro_framework.plugins.auth.common.domain.identity import (
    Assurance,
    Credentials,
    CredentialTransport,
    Identity,
    IdentityKind,
)
from sincpro_framework.plugins.auth.common.domain.keys import JwsAlgorithm
from sincpro_framework.plugins.auth.common.domain.permissions import (
    OPEN,
    AccessCall,
    AccessDeclaration,
    AccessDescription,
    AnyOf,
    AssuranceRequirement,
    ByField,
    DeclarationKind,
    Permission,
    RoleRequirement,
    Rule,
    WhenDenied,
)
from sincpro_framework.plugins.auth.common.domain.provider import AuthProvider
from sincpro_framework.plugins.auth.common.domain.resolver import IdentityResolver
from sincpro_framework.plugins.auth.common.domain.resources import (
    ResourcePolicy,
    Resources,
    canonical_resource,
)
from sincpro_framework.plugins.auth.common.domain.revocations import (
    Revocations,
    RevocationState,
    WhenUnavailable,
)
from sincpro_framework.plugins.auth.common.domain.signatures import (
    HexDigest,
    SignatureScheme,
    TimestampedSignature,
)
from sincpro_framework.plugins.auth.common.domain.trusted_issuer import TrustedIssuer

__all__ = [
    "TenantSelection",
    "select_tenants",
    "OAuthError",
    "OAuthErrorCode",
    "TrustedIssuer",
    "ClaimTest",
    "ClaimMapping",
    "OPEN",
    "AccessCall",
    "AccessControl",
    "AccessDeclaration",
    "AccessDescription",
    "AccessRefused",
    "CredentialRefused",
    "AccessPolicy",
    "AccessPolicyStore",
    "AdministrationPolicy",
    "AnyOf",
    "Assurance",
    "AssuranceRequirement",
    "AuthError",
    "AuthEvent",
    "AuthProvider",
    "DelegatedAdministration",
    "ByField",
    "ClientAuthentication",
    "ConcurrentChange",
    "Credentials",
    "CredentialsRejected",
    "CredentialTransport",
    "DeclarationKind",
    "EndpointUnavailable",
    "EventPublisher",
    "GrantRejected",
    "HexDigest",
    "HttpAnswer",
    "HttpClient",
    "HttpRequest",
    "Identity",
    "IdentityKind",
    "IdentityMiddleware",
    "IdentityResolver",
    "JwsAlgorithm",
    "InvalidGrant",
    "MissingCredentials",
    "PasswordRejected",
    "Permission",
    "PermissionDenied",
    "AccessPolicyAdded",
    "AccessPolicyRemoved",
    "Revocations",
    "RevocationState",
    "RoleRequirement",
    "Rule",
    "RuntimePolicies",
    "SignatureScheme",
    "TimestampedSignature",
    "UnrestrictedAdministration",
    "Unauthenticated",
    "ResourcePolicy",
    "Resources",
    "WhenDenied",
    "WhenUnavailable",
    "canonical_resource",
    "security",
]
