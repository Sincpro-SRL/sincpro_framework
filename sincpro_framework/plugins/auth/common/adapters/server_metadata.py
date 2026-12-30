"""What an authorization server publishes about itself — its keys, its token, introspection,
revocation and device endpoints — read once from its discovery document and cached.

    discovery = OidcDiscovery()
    discovery.fetch("https://auth.sincpro.com.bo/realms/sincpro").jwks_uri
        ->  "https://auth.sincpro.com.bo/realms/sincpro/protocol/openid-connect/certs"

Context: one component both halves share — `JwtProvider.from_issuer` finds the keys here,
`ClientCredentials(issuer=…)` the token endpoint. Every component built without `http=` nor
`discovery=` asks the process's own (`resolve_discovery`), so an issuer is discovered once per
process, not once per component.
OpenID Connect Discovery is tried first, RFC 8414 next. A document that names another issuer is
refused (RFC 8414 §3.3: a server answering for another) — unless the provider is known to name
itself another way, as Entra's `common` endpoint or one reached by an internal address do:
`OidcDiscovery(verify_issuer=False)`. The document is cached
an hour and, while the server is down, the last good one is served for a day (`FailSafe`) — an
identity provider restarting never refuses every token.
"""

import threading
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field

from sincpro_framework.data_layer.caching import CachePolicy, FailSafe, TimeToLive
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec
from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.exceptions import ServiceUnavailableError
from sincpro_framework.plugins.auth.common.adapters.urllib_http import UrllibHttp
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.http import (
    HttpClient,
    HttpRequest,
    redact_url,
)
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject
from sincpro_framework.sincpro_logger import logger


class ServerMetadata(ImmutableDataTransferObject):
    """An authorization server's metadata — the fields auth reads, and the whole document."""

    issuer: str
    jwks_uri: str | None = None
    token_endpoint: str | None = None
    introspection_endpoint: str | None = None
    revocation_endpoint: str | None = None
    device_authorization_endpoint: str | None = None
    userinfo_endpoint: str | None = None
    authorization_endpoint: str | None = None
    document: dict[str, Any] = Field(default_factory=dict)
    """Everything the server published, for what auth does not read itself."""

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> "ServerMetadata":
        """The metadata out of a discovery document — the fields it names, and the document."""
        named = {name: document.get(name) for name in cls.model_fields if name != "document"}
        return cls(
            **{name: value for name, value in named.items() if isinstance(value, str)},
            document=document,
        )

    def endpoint(self, name: str) -> str:
        """The endpoint `name` (`token_endpoint`, `jwks_uri`…) — `ProgrammingError` when the
        server publishes none: what it was asked for, it does not do.

            metadata.endpoint("device_authorization_endpoint")
                ->  raises ProgrammingError("https://… publishes no device_authorization_endpoint")
        """
        found = getattr(self, name, None) or self.document.get(name)
        if not isinstance(found, str) or not found:
            raise exceptions.ProgrammingError(f"{self.issuer} publishes no {name}")
        return found


def discovery_urls(issuer: str) -> list[str]:
    """Where `issuer`'s metadata may be, in the order asked: OpenID Connect Discovery, then
    RFC 8414 — whose well-known part goes between the host and the issuer's path.

        discovery_urls("https://h/realms/a")
            ->  ["https://h/realms/a/.well-known/openid-configuration",
                 "https://h/.well-known/oauth-authorization-server/realms/a"]
    """
    parts = urlsplit(issuer)
    path = parts.path.rstrip("/")
    oidc = f"{issuer.rstrip('/')}/.well-known/openid-configuration"
    oauth = urlunsplit(
        (parts.scheme, parts.netloc, f"/.well-known/oauth-authorization-server{path}", "", "")
    )
    return [oidc, oauth]


class OidcDiscovery:
    """Issuers' metadata, fetched through `http` and cached."""

    def __init__(
        self,
        http: HttpClient | None = None,
        cache: Cache | None = None,
        ttl: timedelta = timedelta(hours=1),
        serve_stale_for: timedelta = timedelta(hours=24),
        timeout: timedelta = timedelta(seconds=10),
        verify_issuer: bool = True,
    ) -> None:
        """`http` is `UrllibHttp` unless given; `cache` holds the documents in this process
        unless one on a shared store is given; `ttl` is how long a document is believed and
        `serve_stale_for` how long past it the last good one stands in while the server is down;
        `verify_issuer=False` takes the document of a provider that names itself another way.
        """
        self.http: HttpClient = http or UrllibHttp()
        self.cache: Cache = cache or Cache(namespace="auth-discovery")
        self.timeout = timeout
        self.verify_issuer = verify_issuer
        self._policy: CachePolicy[ServerMetadata] = CachePolicy(
            freshness=TimeToLive(ttl=ttl),
            failure=FailSafe(serve_for=serve_stale_for, errors=ServiceUnavailableError),
        )
        self._codec = JsonCodec(ServerMetadata)

    def _fetch(self, issuer: str) -> ServerMetadata:
        """`issuer`'s metadata as its server answers it now.

        1. Each discovery URL in turn; a 404 tries the next.
        2. Another failure, or a body that is not a JSON object: `EndpointUnavailable`.
        3. A document whose `issuer` is not exactly `issuer`, with `verify_issuer`: logged as an
           error and refused with `EndpointUnavailable` — never used.
        Final: the metadata; `EndpointUnavailable` when no URL published any.
        """
        for url in discovery_urls(issuer):
            answer = self.http.send(
                HttpRequest(
                    url=url, headers={"accept": "application/json"}, timeout=self.timeout
                )
            )
            if answer.status == 404:
                continue
            if not answer.ok:
                raise exceptions.EndpointUnavailable(
                    redact_url(url),
                    f"answered {answer.status}",
                    answer.status,
                    answer.retry_after(),
                )
            document = answer.json_object()
            if not document:
                raise exceptions.EndpointUnavailable(
                    redact_url(url), "answered no JSON object"
                )
            if self.verify_issuer and document.get("issuer") != issuer:
                logger.error(
                    "a discovery document names another issuer — refused",
                    url=redact_url(url),
                    expected=issuer,
                    named=str(document.get("issuer")),
                )
                raise exceptions.EndpointUnavailable(
                    redact_url(url),
                    f"names issuer {document.get('issuer')!r}, not {issuer!r} "
                    "(OidcDiscovery(verify_issuer=False) takes it)",
                )
            return ServerMetadata.from_document(document)
        raise exceptions.EndpointUnavailable(issuer, "publishes no discovery document")

    def fetch(self, issuer: str) -> ServerMetadata:
        """`issuer`'s metadata — cached; fetched on the first call, never at construction.

        discovery.fetch("https://auth.sincpro.com.bo/realms/sincpro").token_endpoint
            ->  "https://auth.sincpro.com.bo/realms/sincpro/protocol/openid-connect/token"
        """
        return self.cache.get_or_compute(
            ("oidc-discovery", issuer),
            lambda: self._fetch(issuer),
            self._policy,
            self._codec,
        )

    def invalidate(self, issuer: str) -> None:
        """Drop `issuer`'s cached document — the next call fetches it again."""
        self.cache.invalidate(("oidc-discovery", issuer), self._codec)


_PROCESS_DISCOVERY: list[OidcDiscovery] = []
_PROCESS_DISCOVERY_LOCK = threading.Lock()


def resolve_discovery(
    http: HttpClient | None, discovery: OidcDiscovery | None
) -> OidcDiscovery:
    """The discovery a component asks: `discovery` when given; one through `http` when only that
    was — a test's `ScriptedHttp`, a project's own client; else the process's, made on first use
    and shared by every component built on the defaults.

        resolve_discovery(None, None) is resolve_discovery(None, None)          ->  True
        resolve_discovery(ScriptedHttp(...), None).http                     ->  that ScriptedHttp
    """
    if discovery is not None:
        return discovery
    if http is not None:
        return OidcDiscovery(http=http)
    with _PROCESS_DISCOVERY_LOCK:
        if not _PROCESS_DISCOVERY:
            _PROCESS_DISCOVERY.append(OidcDiscovery())
        return _PROCESS_DISCOVERY[0]


def resolve_endpoint(
    endpoint: str | None, issuer: str | None, discovery: OidcDiscovery, name: str
) -> str | Callable[[], str]:
    """The endpoint given; else a function discovering `name` from `issuer` on its first call —
    never at construction; `ProgrammingError` with neither.

        resolve_endpoint(None, KEYCLOAK, discovery, "token_endpoint")()
            ->  "https://auth.sincpro.com.bo/realms/sincpro/protocol/openid-connect/token"
    """
    if endpoint is not None:
        return endpoint
    if issuer is None:
        raise exceptions.ProgrammingError(f"no {name} given, and no issuer= to discover it")
    return lambda: discovery.fetch(issuer).endpoint(name)
