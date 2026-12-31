---
name: sincpro-framework-auth
description: Guard a sincpro_framework service — declare permissions on use cases and hooks (@auth.requires, @auth.authenticated, auth.assurance, when_denied=SKIP; open when nothing is declared), verify what arrives (JwtProvider for Keycloak/Entra/Google, introspection, API keys, webhook signatures, DPoP, mTLS, policy engines), resolve roles into permissions (GrantCatalog, GrantResolver, revocations), present what goes out (TokenSource — client credentials, token exchange, refresh, per tenant), and manage accounts (PasswordHasher, LoginAttempts, OneTimeTokens, Totp, TokenIssuer). Use whenever a task adds authorization, an identity, a token, a login, a role, or a call to another API that needs credentials.
---

# sincpro-framework-auth

A use case or a hook declares the permission it requires; a provider says who is calling and whether
they hold it; the guard applies the declaration **however** the use case is reached — an entrypoint,
a cron, another bus, an ApplicationService. A refusal is one of two errors every entrypoint already
tells the caller: `Unauthenticated` or `PermissionDenied`. This skill stands alone; the long form is
`docs/application_components/identity/README.md` in the framework repo.

## Context

- **Problem it solves:** one place, next to the use case, that says who may run it, held on every
  path into the bus — so an RPC method, a cron and a nested call cannot disagree.
- **The framework facilitates; security decisions are the service's.** Which provider, how a token
  is verified, which keys exist, what is open: the project chooses. Nothing is forced — a use
  case/hook that declares nothing is open, and a bus with no `AccessControl` checks nothing.
- **It is not** a login screen nor a user table — those are the IdP's or the project's own entity.
  It ships the building blocks a self-managed project needs (hashing, lockout, one-time links,
  TOTP, `TokenIssuer`) and verifies what an IdP issues (`JwtProvider`).
- **Two roles, one vocabulary.** *Server*: providers verify what arrives. *Client*: a `TokenSource`
  says what an outgoing request presents — injected in the adapter that calls the API, never in a
  use case. Long form: `docs/application_components/identity/README.md`.
- **Do not use it** for business validation ("amount above limit" is a domain rule, unless it is a
  permission decision the provider owns), nor duplicate it with checks in FastAPI routes.

## Abstractions

Every name below imports from `sincpro_framework.plugins.auth` — the contract — unless the Import column
names its door: `auth.server` verifies what arrives, `auth.client` presents what goes out,
`auth.grants` holds roles, `auth.accounts` the service's own accounts. One name, one door.

| Term | What it is | Kind | Import |
|---|---|---|---|
| `Permission` | `StrEnum` base a context extends; value `context.aggregate.action` | DTO (enum) | `sincpro_framework.plugins.auth` |
| `Credentials` | what arrived, normalized by the entrypoint; **not verified** | DTO | `sincpro_framework.plugins.auth` |
| `Identity` | who the caller turned out to be: subject, kind, tenant, permissions, roles, provider | DTO | `sincpro_framework.plugins.auth` |
| `IdentityKind` | `user` · `service` · `system` · `anonymous` | DTO (enum) | `sincpro_framework.plugins.auth` |
| `AuthProvider` | the one contract: `authenticate` (+ optional `has_permission`, `scope`, …) | port | `sincpro_framework.plugins.auth` |
| `StaticProvider` | fixed bearer tokens → identities (tests, local) | adapter | `sincpro_framework.plugins.auth.server.adapters.static_tokens` |
| `ApiKeyProvider` / `ApiKeyStore` / `InMemoryApiKeys` / `ApiKey` | keys stored by SHA-256; store is the port | adapter / port / adapter / DTO | `sincpro_framework.plugins.auth.server` / `sincpro_framework.plugins.auth.server.adapters.api_keys` |
| `ServiceTokenProvider` | service-to-service HS256 JWT, stdlib only, header `x-sp-service-token`; `system=SystemCalls.CROSS` lets `as_system` cross to the peer | adapter | `sincpro_framework.plugins.auth.server.adapters.service_tokens` |
| `SystemCalls` | `STAY` (default: a system call never leaves the process, warned once) or `CROSS` | StrEnum | `sincpro_framework.plugins.auth.server.adapters.service_tokens` |
| `RolePermissions` | roles → permissions, with implied roles | adapter (helper) | `sincpro_framework.plugins.auth.grants` |
| `AccessControl[P]` | holds providers + declarations, decides, `on(billing)` wires the guard; `AccessControl.of(billing)` the one guarding a bus | registry | `sincpro_framework.plugins.auth` |
| `@auth.requires(...)` / `@auth.authenticated` | restrict a Feature, ApplicationService or Hook — undeclared is open | decorator | methods of `AccessControl` |
| `AnyOf`, built by `auth.any_of(A, B)` | one among several — permissions, roles, rules mixed ("its owner, or an admin") | function / DTO | `sincpro_framework.plugins.auth` |
| `RoleRequirement`, built by `auth.role(*roles)` | Odoo's `groups=`: one of the roles held, read off their closure | function / DTO | `sincpro_framework.plugins.auth` |
| `Rule`, built by `auth.rule(name, check)` / `AccessCall` | a requirement of the project's own: `check(call) -> bool` with the identity, use case, Command, resource and the execution's context | function / DTO | `sincpro_framework.plugins.auth` |
| `@auth.every_call` | an interceptor of the project's own, asked on every use case of every guarded bus — open or declared | decorator | method of `AccessControl` |
| `WhenDenied.RAISE` / `.SKIP` | refuse, or answer `None` and log | setting | `sincpro_framework.plugins.auth` |
| `DeclarationKind.AUTHENTICATED` / `.REQUIRES` | what an `AccessDeclaration` says it declared (`requirements_of(...).kind`) | DTO (enum) | `sincpro_framework.plugins.auth` |
| `enabled=` | `False` checks nothing | setting | `AccessControl(...)` |
| `self.auth.allows` / `check` / `has_role` / `identity` / `permitted` / `scope_of` | in-handler decisions — `allows`/`check` take any requirement (permission, role, rule, `any_of`); `scope_of` answers what every read of a guarded call applies, for a `text()` read by hand | function | injected `auth` |
| `auth.record_rule(Agg, condition, granted_by=P, name=…, within=(UseCase,))` / `auth.field_rule(Agg, read=…, write=…)` | which records of an aggregate a caller reads and writes (grants add up, a rule with no `granted_by` restricts everyone) and which fields it reads and changes — applied by the guard to every read of every guarded call, a provider's `scope()` beside them | function | `AccessControl` |
| `security.identity` / `security.as_identity` / `security.as_system` | who the execution acts as (a `ContextVar`) | facade | `sincpro_framework.plugins.auth` |
| `AuthError` → `Unauthenticated` (401) / `PermissionDenied` (403) | the two refusals, `ClientError`s; `.http_status`, `.refusal_body()` (`anonymous: true` when nothing was presented); `Unauthenticated.from_error_body(body)` rebuilds one from an answer | DTO (exception) | `sincpro_framework.plugins.auth` |
| `IdentityMiddleware` | ASGI middleware for a project's own app | adapter | `sincpro_framework.plugins.auth` |
| `Credentials.from_asgi` / `Credentials.from_headers` / `security.authenticated_as` / `security.as_authenticated` / `security.challenges` / `security.identity_headers` | what an entrypoint does — `as_authenticated` for an identity the transport already verified, keeping what arrived | classmethod / facade | `sincpro_framework.plugins.auth` |
| `describe()` / `verify()` / `requirements_of()` | introspection, test-time checks | function | `AccessControl` methods |
| `JwtProvider` / `TrustedIssuer` / `ClaimMapping.keycloak()` / `.entra()` / `.google()` / `SharedSecrets` | bearer JWTs of the issuers trusted; claims → identity; HMAC keys (stdlib); `audience=None` accepts a token issued for any service | adapter / config | `from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider`; `from sincpro_framework.plugins.auth import ClaimMapping, TrustedIssuer`; `from sincpro_framework.plugins.auth.common.adapters.shared_secrets import SharedSecrets` |
| `Jwks` / `PublicKeys` / `KeySources` / `JwtProvider.from_issuer` | public keys by OIDC discovery, cached, rotated — `[jwt]`, imported on first use; several sources as one while an issuer changes its keys (`SigningKeys.accepting(previous)` on its side) | adapter | `from sincpro_framework.plugins.auth.server.adapters.jwks import Jwks`; `from sincpro_framework.plugins.auth.common.adapters.key_sources import KeySources`; `from sincpro_framework.plugins.auth.common.adapters.public_keys import PublicKeys` |
| `IntrospectionProvider` | opaque tokens (RFC 7662), cached by digest; `skip_jwts=False` asks the issuer about JWTs too, in place of `JwtProvider` — at each call (`cache_for=timedelta(0)`) or every so often; `stale_if_error=` while it does not respond | adapter | `sincpro_framework.plugins.auth.server.adapters.introspection` |
| `SignatureProvider` | a webhook signed with HMAC, verified | adapter | `sincpro_framework.plugins.auth.server.adapters.webhook_signatures` |
| `RequestSigner` | a request this service signs | adapter | `sincpro_framework.plugins.auth.client.adapters.request_signer` |
| `HexDigest` / `TimestampedSignature` | the HMAC styles both sides share | config | `sincpro_framework.plugins.auth` |
| `CertificateProvider` / `DpopProofs` / `WhenUnproven` | mTLS + SPIFFE (`[jwt]`; with `trust_domain`, SPIFFE IDs only — never a bare CN); DPoP proofs (`[jwt]`); what a bound token gets where nothing verifies it: `ADMIT` or `REFUSE` | adapter / option | `sincpro_framework.plugins.auth.server` / `sincpro_framework.plugins.auth.server.adapters.certificates` / `sincpro_framework.plugins.auth.server.adapters.dpop_proofs` |
| `BasicProvider` / `CredentialVerifier` / `HashedCredentials` | HTTP Basic against the service's own accounts | adapter / port | `sincpro_framework.plugins.auth.accounts` |
| `GrantCatalog` / `Category` / `Privilege` / `Role` / `Entitlement` | roles in code, Odoo 20's shape: implies, exclusive levels, disjoint, `describe()` | domain | `sincpro_framework.plugins.auth.grants` |
| `Grants(catalog, store=None, publisher=, administration=, role_mapping=, scope_limit=, entitlements=)` — `.resolve`, `.assign`/`.unassign`/`.set_level`/`.entitle`/`.withdraw`, `.define`/`.remove`, `.catalog(tenant)`/`.defined`/`.problems`/`.assigned`, and `.allow`, a decorator (`GrantChange`, its `action` a `GrantAction`) | roles in one object: what a provider resolves with (`resolvers=[grants]`), what the screen calls, roles defined at runtime — every tenant's or a tenant's own, named by key, held as `<key>@<tenant>`; one store for everything, the context's when not given | facade | `sincpro_framework.plugins.auth.grants` |
| `GrantStore` (`InMemoryGrants`, `KeyValueGrants`, `DatabaseGrants`) / `RoleDefinitions` (`InMemoryRoleDefinitions`, `KeyValueRoleDefinitions`) / `GrantResolver` / `RoleMapping` / `ScopeLimit` | where assignments and runtime roles are stored (`assignments=`, `definitions=` on `Grants`); `GrantResolver(catalog, source)` alone for roles another system records. Runtime roles only add; checked under the tenant's lease against what is stored; never break another role; a held role changes unless a holder would hold what the catalog says never is held together; levels are every tenant's; a shared key removed is not reused, a tenant's own is once nobody holds it; a change that may take away bumps its scope's version (`pv`) | port / adapter | `sincpro_framework.plugins.auth.grants` / `sincpro_framework.plugins.auth.grants.adapters.stores` / `sincpro_framework.plugins.auth.grants.adapters.definitions` / `sincpro_framework.plugins.auth.grants`; `from sincpro_framework.plugins.auth.grants.adapters.database_grants import DatabaseGrants` |
| `AdministrationPolicy` / `DelegatedAdministration(superadmin=None)` / `UnrestrictedAdministration()` | who administers: by default the system and a superadmin anything; anyone else only in their own tenant, never on themselves, and only give or take away a role they hold (or their tenant defined from what they hold); entitlements and every tenant's roles are the platform's; nobody known nothing — a seed runs `security.as_system` | port / policy | `from sincpro_framework.plugins.auth import AdministrationPolicy, DelegatedAdministration, UnrestrictedAdministration` — given as `administration=` to `Grants` and to `AccessControl` |
| `AccessControl(policies=True)` → `auth.policies.require(Command, P.X, auth.role(...), tenant=)` / `.release` / `.required` / `AccessPolicy` / `InMemoryAccessPolicies`, `KeyValueAccessPolicies` | an administrator requires more of a use case without a deploy — for every tenant or one; only adding, named by the Command's dotted name, judged as `requires`, bounded like every administration (only with what the actor holds); `policies=` takes a store too | property / service / DTO / adapter | `sincpro_framework.plugins.auth` / `sincpro_framework.plugins.auth.access_control.adapters.access_policies` |
| `Revocations` (`KeyValueRevocations`, `on_unavailable=WhenUnavailable.REFUSE` / `.ADMIT`) / `cached_permission_versions()` | a token, a session, a subject signed out (to the second, as `iat`), a permission version — one read per authentication inside `cached_permission_versions()` | port / adapter / function | `sincpro_framework.plugins.auth` / `sincpro_framework.plugins.auth.common.adapters.revocations` / `sincpro_framework.plugins.auth.common.infrastructure.permission_versions` |
| `auth.assurance(acr=, methods=, max_age=)` | step-up requirement (RFC 9470) | requirement | `AccessControl` method |
| `TokenSource` / `StaticToken` / `ApiKeyHeader` / `BasicCredentials` / `ClientCredentials` / `TenantTokenSources` | what an outgoing request presents | port / adapter | `sincpro_framework.plugins.auth.client` / `sincpro_framework.plugins.auth.client.adapters.static_credentials` / `sincpro_framework.plugins.auth.client.adapters.client_credentials` / `sincpro_framework.plugins.auth.client.adapters.tenant_token_sources` |
| `TokenExchange` + `OutboundCredentialsProvider` / `RefreshTokenSource` + `OAuthGrantStore` / `DeviceAuthorization` / `DpopProver` / `CachedTokenSource` | act for the caller (RFC 8693); store consent; RFC 8628; DPoP client; a project's own grant | adapter | `sincpro_framework.plugins.auth.client` / `sincpro_framework.plugins.auth.client.adapters.token_exchange` / `sincpro_framework.plugins.auth.client.adapters.outbound_provider` / `sincpro_framework.plugins.auth.client.adapters.refresh_token_source` / `sincpro_framework.plugins.auth.client.adapters.device_authorization` / `sincpro_framework.plugins.auth.client.adapters.dpop_prover` / `sincpro_framework.plugins.auth.client.adapters.cached_token_source` |
| `call_with_credentials` / `requests_auth` / `httpx_auth` | send, and once more after a 401 | function | `sincpro_framework.plugins.auth.client` |
| `PasswordHasher` (`scheme=HashScheme.AUTO` / `.SCRYPT` / `.ARGON2ID`) / `LoginAttempts` / `OneTimeTokens` / `Totp` / `TokenIssuer` / `SigningKeys` | accounts the service manages itself | adapter | `sincpro_framework.plugins.auth.accounts` / `sincpro_framework.plugins.auth.accounts.adapters.password_hasher` / `sincpro_framework.plugins.auth.accounts.adapters.signing_keys` |
| `WhenReused` / `TokenIssuer(when_reused=)` / `TokenIssuer.when_reused_for(identity, client)` | what a refresh token used again gets: a new pair (`ACCEPT`, when nothing is said), a 401 (`REFUSE`), or the end of its session (`REVOKE_SESSION`, needs `revocations=`) | option / method | `sincpro_framework.plugins.auth.accounts` |
| `SessionLifetime` / `TokenIssuer.lifetime_for` / `SessionAttributes` (`KeyValueSessionAttributes`, `InMemorySessionAttributes`) / `TokenIssuer.session_attributes_for` / `TokenIssuer.update_session(session, subject, {...})` | how long a session lives (`session_ttl=None`: while used; per tenant or client) and what it holds server-side — never in a token, back on every refresh and verified call as `identity.claims`; changed atomically while it lives | DTO / method / port / adapter | `sincpro_framework.plugins.auth.accounts` / `sincpro_framework.plugins.auth.accounts.adapters.session_attributes` |
| `TokenIssuer.switch_tenant(session, subject, tenant)` / `TokenIssuer.refresh(token, tenant=)` / `TokenIssuer(memberships=)` / `TokenIssuer.revoke_subject(subject, tenant=)` / `TenantSwitched` | a session moved to another tenant of its subject, by the server (`switch_tenant`, needs `session_attributes=`: every token of the session, the one already issued included, works there from the next call — for a client that refreshes alone and names no tenant, an MCP connector) or by the client (a member there, else `PermissionDenied`; the sign-in's roles stay behind — the new tenant's come from resolvers; `tenant` on the refresh grant's form over OAuth); a subject signed out of one tenant's live sessions only — what `Tenancy(sessions=issuer)` calls when a member leaves | method / port / event | `sincpro_framework.plugins.auth.accounts` |
| `JwtProvider.logout(logout_token, audience=)` / `JwtProvider(publisher=)` | OIDC back-channel logout: the IdP's logout token verified (signature, addressed to the client the URL is registered for, `events`, `sid`/`sub`, no `nonce`) and its session — or subject — revoked; never accepted as an access token, whatever the mapping; mounted by the project on the URL registered with Keycloak/Entra | method | `sincpro_framework.plugins.auth.server.adapters.jwt_provider` |
| `ResourcePolicy` / `Resources` / `canonical_resource` | the RFC 8707 resources a `TokenIssuer` issues for (`resources=`), refused as `invalid_target` otherwise, accepted by its own verifier | port / adapter / function | `sincpro_framework.plugins.auth` |
| `AuthorizationServer` (`authorize`/`complete`/`deny`/`token`/`revoke`/`register_from_metadata`/`metadata`), `AuthorizationRequest.from_query`, `OAuthClient.tenant`, `.accepts_identity`, `.audience_for`, `.issue_tokens` / `ClientRegistry` (`KeyValueOAuthClients`, `MetadataDocumentClients` — CIMD —, `ClientRegistries`) | an OAuth 2.1 authorization server over the `TokenIssuer`; tenants, resources and clients decided by the project in the application layer — the transport only calls these | service / port / adapter | `sincpro_framework.plugins.auth.server` / `sincpro_framework.plugins.auth.server.adapters.oauth_clients` / `sincpro_framework.plugins.auth.server.adapters.metadata_documents` |
| `AuthEvent` / `AccessRefused` / `CredentialRefused` / `EventPublisher` | the audit trail: `publisher=` on `AccessControl`, `Grants`, `TokenIssuer`, `LoginAttempts`, `OneTimeTokens`, `JwtProvider` publishes versioned `DomainEvent`s through the framework's `Publisher` — a credential refused at the door (naming its provider), grants' `RoleAssigned`, `RoleDefined`, `RoleChanged`…; `AccessPolicyAdded`…, accounts' `SignedIn`, `SignedOut`, `TenantSwitched`, `RefreshTokenReused` (each with its tenant), `AccountLocked`… | DTO (event) / port | `from sincpro_framework.plugins.auth import AccessRefused, AuthEvent, CredentialRefused, EventPublisher`; the events of a door, from that door |
| `ScriptedHttp` / `FakeTokenEndpoint` / `TokenSourceContract` / `RevocationsContract` / `GrantStoreContract` / `RefreshTokensContract` / `SessionAttributesContract` / `ApiKeyStoreContract` | test doubles and contracts | double / contract | `sincpro_framework.test_environment.unit` |
| `granting` / `RecordingProvider` / `AuthProviderContract` | test helpers | function / adapter / port | `sincpro_framework.test_environment.unit` |

Look-alikes: `auth.Identity` is **who calls**; `observability.ObservabilityIdentity` is **who the
service is** (release, version). `PermissionDenied` is not Python's `PermissionError` (an `OSError`).
`auth.AccessDeclaration` is what a use case declared about who may call it. Declaring nothing admits
anybody (`open`); `@auth.authenticated` anybody *known*. `security.as_system(reason)` passes every check for one block;
`enabled=False` turns the whole `AccessControl` off.

## Architecture

**Inside the framework** — package `sincpro_framework/plugins/auth/`, standard library only:

- One sub-context per job, each in the framework's layers — `domain/` (abstractions, ports),
  `services/` (operations), `adapters/` (what is external), `infrastructure/` (low-level
  mechanism), `entrypoint/` (facades) — only the layers it has; the root is only the public door:

  ```
  plugins/auth/common/          the shared kernel — domain/ (Identity, AuthProvider, permissions, errors,
                        revocations, keys, HTTP port), adapters/ (revocation stores, UrllibHttp,
                        JOSE keys, discovery), infrastructure/ (jws, digests, the identity ContextVar)
  plugins/auth/administration/  what an administrator changes at runtime — who may (AdministrationPolicy), the
                        versioned store per tenant (VersionedStore), leases, the tenant cache
  plugins/auth/access_control/  the guard on the bus — entrypoint/ (AccessControl, security, asgi,
                        RuntimePolicies), services/ (authentication, decisions, guard)
  plugins/auth/server/          verify what arrives — domain/ (ClaimMapping, PolicyEngine), services/
                        (ResolvingProvider, PolicyEngineProvider), adapters/ (JwtProvider, introspection, DPoP proofs,
                        api_keys, service_tokens, webhook_signatures, certificates, policy engines)
  plugins/auth/client/          present what goes out — domain/ (TokenSource), adapters/ (every source),
                        infrastructure/ (token endpoint, token cache), entrypoint/ (call_with_credentials)
  plugins/auth/grants/          roles — domain/ (catalog, CatalogBuilder, assignments, ChangeRules,
                        AssignmentAuthority, RolePermissions), services/ (administration,
                        GrantResolver, TenantCatalogs), adapters/ (stores), entrypoint/ (Grants)
  plugins/auth/accounts/        the service's own accounts — services/ (TokenIssuer, LoginAttempts,
                        OneTimeTokens, Totp, BasicProvider), adapters/ (PasswordHasher, SigningKeys,
                        refresh token stores)
  ```

  `common` builds on nothing; every other on `common`; `access_control` and `grants` also on
  `administration`, `server` on `accounts` (`tests/plugins/auth/test_doors.py`).
- HS256 and HMAC, scrypt, TOTP and the HTTP client (`UrllibHttp`) are the standard library;
  asymmetric JOSE (RS/PS/ES/EdDSA, JWKS, DPoP, mTLS, AES-GCM) is the `[jwt]` extra (PyJWT +
  cryptography), argon2 the `[argon2]` one. PyJWT only signs and verifies: claims are always
  checked by `plugins/auth/common/infrastructure/jws.py`. `import sincpro_framework.plugins.auth` never loads an extra.

**Inside a consumer service** (each bounded context is one `BoundedContext`, created in
`infrastructure/framework.py` before `services/` is imported; `auth.on(billing)` before any gateway):

```
billing/
  __init__.py                  # billing = config_billing_framework("billing"); then `from . import services`
  domain/permissions.py        # class BillingPermission(Permission)
  adapters/bank_api.py         # the API client; its TokenSource injected, never in a use case
  infrastructure/
    auth.py                    # auth = AccessControl[BillingPermission](providers=[JwtProvider.from_issuer(
                               #     KEYCLOAK, audience="billing-api", mapping=ClaimMapping.keycloak(client=…),
                               #     resolvers=[GrantResolver(catalog, KeyValueGrants(), revocations=…)])])
    dependencies.py            # DependencyContextType: auth: AccessControl[BillingPermission]  (typing only)
    framework.py               # BoundedContext(...); register_dependencies(...); auth.on(instance); auth.on(hooks)
  services/issue_invoice.py    # @billing.feature(Cmd) + @auth.requires(BillingPermission.ISSUE_INVOICE)
  entrypoints/                 # gateways — they authenticate by themselves
```

`auth.on(billing)` registers the `auth` dependency itself; `add_dependency("auth", ...)` again raises.

**One call:**

```
request ─► entrypoint ─► Credentials ─► AccessControl.authenticate ─► providers, in order
                                              │  first non-None wins, stamps Identity.provider
                                              │  none recognizes → Identity.anonymous()
                                              ▼
                         security.as_identity(identity) ─► billing(dto) ─► BusGuard (outermost interceptor)
                                              │  declaration of the handler: open / authenticated / requires
                                              │  requires → identity's provider.has_permission(...)
                                              ▼
                         other interceptors ─► execute() ─► self.auth.check(perm, resource)
                                              └► repository.save ─► HookGuard before the hook's moment
```

## Mistakes an agent makes

Silent ones first — the runtime says nothing.

- **Forgetting to restrict a use case that must be.** Undeclared is open — it runs for anybody,
  anonymous included, and nothing refuses the build. Read the gateway's log of what it publishes
  open (or `manifest()` / `auth.describe()`, where it says `open`) and assert it in a test;
  `@entrypoints.internal` for what must not be reached from outside.
- **Putting the identity in `billing.context({...})` or `self.context`.** Ignored — the guard reads only
  `security.as_identity`. Open `security.as_identity(...)` or let the entrypoint do it.
- **A provider answering `None` for a credential of its own kind that fails.** The caller becomes
  anonymous and every open use case runs. `None` means "not my kind"; a bad token of
  your kind raises `Unauthenticated`.
- **`@auth.requires` on a Hook without `auth.on(hooks)`** (or on a use case of a bus never given to
  `auth.on`). Never checked; only `auth.verify()` reports it.
- **Narrowing reads by hand on a guarded bus** — `self.auth.scope_of(...)` added to each `search`,
  an `EntityReads` subclass overriding `get`/`search`. The guard already applies a provider's
  `scope()` and every `record_rule` to every read of the call (`GetMany`, exports, previews,
  history, the project's own reads included); by hand only where the store sees no ORM (`text()`).
- **Deciding who may read a record inside `EntityEdits.change`.** A draft and a save pass through it;
  a `DISCARD` answers the record as it is stored and never does, so another client's record is read
  by asking to discard it. That is a `record_rule`'s: every gesture of a form is narrowed by it.
- **A record rule that reads the context** (`FromContext`, `use_context()["user_id"]`). The caller
  writes the context; the rule is a function of the verified identity:
  `lambda me: Condition(field="seller_id", value=me.subject)`.
- **Expecting a field rule to stop the code.** It judges what a caller reads and sends (answers,
  filters, orders, `apply_values` of a form or an import) — not `order.price = …` nor a `pluck`
  in a Feature. A project Query that takes a criteria from its caller passes it through
  `readable_criteria` (`sincpro_framework.ddd.reads.readable`) as the built-in reads do.
- **Handing work to a raw thread** (`threading.Thread`, `executor.submit(self.feature_bus.execute,
  …)`). The thread acts as anonymous. In an ApplicationService submit
  `in_context(self.feature_bus.execute)`; elsewhere run it under `contextvars.copy_context()`.
- **`WhenDenied.SKIP` on a use case a client calls directly.** The client gets `None`, not a 403.
  SKIP is for an optional nested step; the caller must handle `None`.
- **`security.as_system(...)` on a request path.** Every requirement is met. It is for crons, migrations and
  consumers, with a reason that is logged.
- **A handwritten FastAPI route calling `billing(dto)`.** No credentials reach the bus. Use the gateway,
  or wrap the app in `IdentityMiddleware(app, access=auth)`.
- **A `TrustedIssuer` that accepts any audience by accident, or a mapping that forgets Keycloak's
  `typ`.** `audience=None` lets in a token issued for any other service: write it only when that is
  what you want. Use `ClaimMapping.keycloak(...)`, which refuses ID and refresh tokens.
- **A browser application on the open defaults.** The framework closes no session on its own: two
  clients with one credential both go on. Where a script on the page could read the tokens, choose
  `TokenIssuer(when_reused=WhenReused.REVOKE_SESSION, revocations=...)` for that client
  (`when_reused_for`). Every option, open and closed:
  `docs/application_components/identity/choosing.md`, "What the project decides".
- **Resolvers on `AccessControl`.** They belong to a provider (`resolvers=` or `ResolvingProvider`): a
  service token or an API key arrives resolved, a global resolver grants twice.
- **Permissions frozen in a self-issued token.** `TokenIssuer` resolves them per call by default;
  a role taken away needs `Grants` (it bumps the version) to hold at once. With
  `embed_permissions=True` and refresh tokens, give the issuer `resolvers=`: a refresh resolves
  the permissions again (without them the issuer refuses to be built).
- **A provider of the project's that checks revocations, then resolves grants.** Two reads of the
  store per call. Open `cached_permission_versions()` around both, as `JwtProvider` does: the resolver's
  permission versions come from the revocation check's one read.
- **A wire of the project's answering a 401 from a JSON body with `security.challenges(buses)`.**
  The refusal is lost: an expired token or a step-up gets a bare `Bearer`. Pass
  `Unauthenticated.from_error_body(body)` as the refusal.
- **A `TokenSource` in a use case, or a token in the context.** The context travels to other
  services; a source belongs to the adapter that calls the API (`dependencies.py`).
- **An outbound misconfiguration raised as `Unauthenticated`.** The inbound caller would log in
  again in a loop; the framework raises `CredentialsRejected` / `EndpointUnavailable`.
- **A cache or a store keyed by a raw token.** Every store here keys by digest; do the same.
- **Refusals counted as failures.** An `AuthError` is a `ClientError`: left out of GlitchTip by
  default, but counted as its kind in the metrics unless the bus is told it is traffic:
  `billing.ignore_sentry_exceptions(AuthError)`.

## Permissions and a provider

```python
from sincpro_framework.plugins.auth import (
    AccessControl,
    AuthProvider,
    Credentials,
    Identity,
    Permission,
    WhenDenied,
)
from sincpro_framework.plugins.auth import Unauthenticated


class BillingPermission(Permission):
    ISSUE_INVOICE = "billing.invoice.issue"
    READ_CREDIT = "billing.credit.read"


class TenantKeys(AuthProvider):
    name = "tenant-keys"

    def __init__(self, keys: dict[str, str]) -> None:
        self.keys = keys

    def authenticate(self, credentials: Credentials) -> Identity | None:
        key = credentials.headers.get("x-api-key")      # header names are lower-case
        if key is None:
            return None                                  # not mine: the next provider is tried
        if key not in self.keys:
            raise Unauthenticated("unknown key")         # mine, and it fails
        return Identity.user(self.keys[key], tenant="bo", permissions={BillingPermission.ISSUE_INVOICE})


auth = AccessControl[BillingPermission](providers=[TenantKeys({"k-1": "user:1"})])
```

The member is for code (rename freely); the value is for the wire (tokens, the IdP) — changing it
is a breaking change. Provider contract, shipped adapters, `Credentials` fields and a JWT provider:
[references/providers.md](references/providers.md).

## Declaring what a use case requires

```python
@billing.feature(CommandIssueInvoice)
@auth.requires(BillingPermission.ISSUE_INVOICE)
class IssueInvoice(Feature):
    auth: AccessControl[BillingPermission]           # injected by auth.on(billing)

    def execute(self, dto: CommandIssueInvoice) -> ResponseIssueInvoice:
        if self.auth.allows(BillingPermission.READ_CREDIT):     # an optional step
            ...
        return ResponseIssueInvoice(by=self.auth.identity.subject)


@billing.feature(CommandCreditReport)
@auth.requires(BillingPermission.READ_CREDIT, when_denied=WhenDenied.SKIP)
class CreditReport(Feature): ...


auth.on(billing)                                     # before any gateway
```

- The decorators only mark classes, in any order around `@billing.feature`; the marks are read at
  first run, so a handler registered after `auth.on(...)` is guarded too.
- `@auth.requires(A, B)` and stacked `requires` are *and*; `auth.any_of(A, B)` is *or*;
  `auth.role(...)` is a group; `auth.rule(name, check)` is anything else, decided with the call
  and its context. A rule that must hold for every use case is `@auth.every_call`, not a
  `requires` repeated on each.
- `self.auth.check(permission, resource)` decides on the loaded resource (no interceptor can see
  it — the provider gets it); `self.auth.permitted(permission, resources)` answers a batch.
- A nested use case that declares something is checked again; one that declares nothing inherits
  the decision of the use case entered from outside. A `replaces=` handler or hook that declares
  nothing inherits the declaration of the one it replaces.

## Acting as someone

```python
from sincpro_framework.plugins.auth import security

with security.as_identity(auth.authenticate(credentials)):    # what an entrypoint does
    billing(CommandIssueInvoice(...))

with security.as_system("cron: close cash registers"):
    billing(CommandCreditReport(...))
```

Who acts follows the execution into every bus it calls and into `in_context()`; it does not
cross to another service by itself — `ServiceTokenProvider.credentials_for` does that.

On a guarded bus, the identity let in (unless anonymous) is the execution's `user_id` when
nothing said one. That is what `Entity.record()` stamps as `actor`, and what an `AuditedMixin` record stamps as
`created_by`. Don't write a `context_provider` that copies `security.identity.subject` into
`user_id`. Write one only when `user_id` is something else: a profile id, say. Yours wins.

A caller nobody verified owns nothing it names: on a guarded bus, the `user_id`, `tenant_id` and
`tenant_ids` an anonymous caller carried in `baggage` or `sincpro-context` are dropped, so a cache,
a draft or an idempotent write of an open use case is never handed to it under another's name.
An identity without a tenant acts where the call says — when the tenant must be the verified one,
put it on the identity in the provider or an `IdentityResolver`.

**Security to weigh — tell the user, never decide for them:** an identity whose token carries no
tenant (a Keycloak user with no tenant claim) acts in whatever tenant its call names. If the
service is multi-tenant, say so and offer `Tenancy(memberships=...)`, which judges it, or the
claims transformation that sets `Identity.tenant`.

The tenant is settled before anything is authorized, and the provider's resolvers run again for it:
a resolver of the project's that grants per tenant reads `acting_tenant(identity)`. Who chooses the
tenant, and how soon a token stops working, case by case:
`docs/application_components/identity/choosing.md`.

## Hooks

```python
@billing_hooks.on(Invoice)
@auth.requires(BillingPermission.ISSUE_INVOICE)
class OnlyIssuersWriteInvoices(Hook):
    def before_save(self, invoice: Invoice) -> None: ...

auth.on(billing_hooks)
```

The hook's declaration holds whichever use case writes the aggregate, decided before the hook's
moment. The gate holds on every copy or combination of the `Hooks`.

## Modes

| Situation | What happens |
|---|---|
| a use case/hook declares nothing | open — it runs for anybody |
| `enabled=False` | nothing is checked; `on(...)` logs a warning |
| `WhenDenied.SKIP` | a use case answers `None`, a hook's moment is left out — logged |
| `security.as_system(reason)` | every requirement is met; the reason is logged |

Entrypoints, refusal mapping per wire and testing helpers:
[references/entrypoints-and-testing.md](references/entrypoints-and-testing.md).

Not covered by any contract: Kerberos/NTLM/SPNEGO (the proxy does it), interactive login (the IdP),
revocation mid-stream.

## Related

- The bus, interceptors, error handlers, the context manager: `sincpro-framework`, `sincpro-framework-core`
- Entrypoints and declared exposure: `sincpro-framework-entrypoints`
- Refusals on metrics and GlitchTip: `sincpro-framework-observability`

**Testing on a `fresh()` bus.** `fresh()` reuses the same `AccessControl` — and its providers, which may
hold production's bus. A test swaps them, retaining production's declarations:
`auth.using(providers=[StaticProvider({...})]).on(test, replaces=auth)` — `AccessControl.of(test)` is
the new one, on every bus made of it too. **A provider whose backend does not answer** raises
`ServiceUnavailableError` (503 + `Retry-After`, never 401 nor 500); `AuthProviderContract` checks it
with `make_provider_whose_backend_is_down()`. A provider should depend on an adapter (with its own
cache), not run a use case on the bus it guards: that call re-enters the guard as anonymous.

**The data a caller may touch.** `auth.record_rule(Order, lambda me: Condition(field="seller_id",
value=me.subject), granted_by=P.SELL, name="own orders")` and `auth.record_rule(Order,
granted_by=P.SUPERVISE)` — a seller reads its own, a supervisor all; a rule with no `granted_by`
holds for everyone; none met reads none. A record out of reach answers as missing
(`AggregateNotFound`, or in the `missing` of a `GetMany`), a write outside or over it is `PermissionDenied`.
`auth.field_rule(Order, read=lambda o: {o.margin: P.READ_MARGIN}, write=lambda o: {o.price:
P.SET_PRICE})` — left out of every answer (history, drafts and `Resolve` too); in what the
caller sends, a filter on it dropped (`not_readable`), an order or a fold refused, a form sending
an unreadable field or changing an unwritable one `PermissionDenied`. The code's own reads and
the framework's conditions (a key, a rule) read every field. The system passes both. A use case
that reads beyond its caller: `record_rule(Member, cond, granted_by=P.PAYMENTS,
within=(CommandGenerateDues,))` — the rule exists only while that use case (Command or handler)
or one it calls runs; never `as_system` around the read for that. A Query
cached by `billing.cache.queries` is partitioned by the caller the rules were computed for (a digest of the
verified identity and its acting tenant): nothing to declare, no `vary_by="user_id"`.
`describe()` lists them; `verify()` names a rule over a missing field, a `*_when` hint over a
more restricted field and a hidden `DEFAULT_GET_ID` / `DEFAULT_ORDER` / `DEFAULT_DISPLAY`. Long form: `docs/application_components/identity/README.md` (record rules and field rules), the column half under it:
`docs/core/persistence/access.md`.

**A requirement the Command chooses, and asking without running.** `@auth.requires(auth.by_field("direction",
{Direction.INBOUND: P.RECEIVE, Direction.OUTBOUND: P.PAY}))` — never a check inside the Feature
for that. `auth.may_run(billing, Command, identity=None, dto=None)` / `auth.refusal_of(...)` /
`auth.requirements_of(Command, bounded_context=billing)` answer with the guard's own decision — what a catalog
(`tools/list`) filters with, so the catalog never lists what the run refuses. A provider words an
`any_of` refusal with `refusing_any(identity, permissions, reasons)`.
