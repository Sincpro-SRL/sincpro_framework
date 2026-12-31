# Entrypoints and testing

## Entrypoints authenticate by themselves

A guarded bus needs nothing more on its entrypoints: each builds `Credentials` from what arrived,
the bus's `AccessControl` authenticates them (`security.authenticated_as(billing, credentials)`), and the use
case runs as that identity. A transport that verified the caller itself — FastMCP's
`token_verifier` — acts as that identity with `security.as_authenticated(identity, credentials)`.
Either way what arrived stays readable for the call (`security.credentials`: a tenant named by its
subdomain). A bus nobody guards is left alone: nothing is authenticated, the identity is what the
host opened.

| Entrypoint | Credentials from | A refusal is |
|---|---|---|
| REST (`RestGateway`) | the ASGI scope of the request | 401 (with `WWW-Authenticate`) / 403 problem responses |
| JSON-RPC (`RpcGateway`) | headers, cookies, query, method, target | `-32001` / `-32003` with `data.kind`, `data.reason`, `data.requirement` |
| gRPC (`GrpcGateway`) | metadata, the mTLS client certificate | `UNAUTHENTICATED` / `PERMISSION_DENIED`, `sp-auth-refusal` and `www-authenticate` in trailing metadata |
| MCP (`Entrypoint`, `McpGateway`) | the HTTP request of the tool call | a tool error; with `auth=`, FastMCP's own bearer check and 401 first |
| A project's own ASGI app | `IdentityMiddleware(app, access=auth)` | 401 with `WWW-Authenticate`, 403 with the reason |
| A context hosted for another service | the caller's `ServiceTokenProvider` token | the refusal raised on the caller |

- **Open by default:** a published use case that declares nothing is open — anybody may call it;
  `@auth.authenticated` / `@auth.requires` restrict it, `@entrypoints.internal` excludes it from every
  wire. A gateway never refuses to build over access; it logs each use case it publishes open, and
  the manifest and OpenAPI say `open`.
- **Order:** `auth.on(billing)` before any gateway — a gateway reads the bus's `AccessControl` when
  it is built, so one built earlier sees an unguarded bus. On a bus already executed, `auth.on`
  guards from the next execution; until then nothing is checked.
- **A call to another service** carries who it acts for: the caller's provider issues a short JWT
  (`credentials_for`) in its own header; the host verifies it with the same keys. Only subject,
  kind, tenant and permissions travel — never claims. The system identity does not cross services,
  and the request context is never read for identity.
- The transports and the middleware are standard library; `grpc`, `fastmcp` and `starlette` are
  read only by the entrypoints that already need them.

## Testing

| Need | How |
|---|---|
| to be someone, no provider, no bus | `with security.as_identity(Identity.user("user:1", permissions={...})):` |
| only some permissions, one line | `with granting(BillingPermission.ISSUE_INVOICE):` (`sincpro_framework.test_environment.unit`) |
| an entrypoint with fake tokens | `StaticProvider({"token-a": identity_a})` |
| no access control at all | `AccessControl(enabled=False)`, or no `auth.on(billing)` |
| what the provider was asked | `RecordingProvider(real_or_none)` → `.asked` |
| a provider of mine to behave | inherit `AuthProviderContract` |
| what a use case requires | `auth.requirements_of(CommandIssueInvoice)` |
| a declaration that never runs | `assert auth.verify() == []` — builds no bus |
| the whole map | `auth.describe()` → `AccessDescription` (`use_cases`: declaration or `open`) |

Test through the bus with an identity open — never by calling `execute` directly, which skips the
guard.
