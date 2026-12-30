"""`RefreshTokenGrant`: a client renewing its tokens with the refresh token it was given — its own
only (RFC 6749 §6); rotated, and one used again answered as the `TokenIssuer` says (`WhenReused`).

Context: served only when the `TokenIssuer` stores refresh tokens — a server over an issuer
without them neither answers `grant_type=refresh_token` nor publishes it.
"""

from collections.abc import Iterable, Mapping

from sincpro_framework.plugins.auth.accounts import IssuedTokens
from sincpro_framework.plugins.auth.common.domain.exceptions import (
    OAuthError,
    OAuthErrorCode,
    PermissionDenied,
    Unauthenticated,
)
from sincpro_framework.plugins.auth.server.domain.authorization_server.clients import (
    GrantType,
)
from sincpro_framework.plugins.auth.server.services.authorization_server.core import (
    AuthorizationServerCore,
    TokenGrantHandler,
)


class RefreshTokenGrant(AuthorizationServerCore):
    """The refresh token grant."""

    def refresh(
        self,
        refresh_token: str,
        client_id: str,
        client_secret: str | None = None,
        scopes: Iterable[str] | None = None,
        tenant: str | None = None,
    ) -> IssuedTokens:
        """A new pair for `refresh_token` — `invalid_grant` when it is unknown, expired, revoked,
        another client's, or used before and refused for it; `scopes`, a subset of the grant for the access token
        (RFC 6749 §6) — `invalid_scope` past it; `tenant`, another tenant of the session's
        subject to move it to — `invalid_grant` when the subject is no member of it,
        `invalid_request` when this server moves no session (its issuer has no memberships).
        """
        self.authenticate_client(client_id, client_secret, GrantType.REFRESH_TOKEN)
        if tenant is not None and self.token_issuer.memberships is None:
            raise OAuthError(
                OAuthErrorCode.INVALID_REQUEST,
                "this server moves no session to another tenant",
            )
        try:
            return self.token_issuer.refresh(
                refresh_token, client=client_id, scopes=scopes, tenant=tenant
            )
        except (Unauthenticated, PermissionDenied) as refused:
            raise OAuthError(OAuthErrorCode.INVALID_GRANT, refused.reason) from refused

    def _refresh_form(
        self, parameters: Mapping[str, str], client_id: str, client_secret: str | None
    ) -> IssuedTokens:
        """`refresh` from the token endpoint's form — `tenant` moves the session to another of
        its subject's tenants."""
        scope = parameters.get("scope")
        return self.refresh(
            self.require_parameter(parameters, "refresh_token"),
            client_id,
            client_secret,
            None if scope is None else scope.split(),
            parameters.get("tenant") or None,
        )

    def token_grants(self) -> dict[GrantType, TokenGrantHandler]:
        grants = super().token_grants()
        if self.token_issuer.refresh_tokens is not None:
            grants[GrantType.REFRESH_TOKEN] = self._refresh_form
        return grants
