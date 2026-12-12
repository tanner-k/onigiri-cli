"""The fixed GitHub OAuth configuration for the single-owner service."""
from typing import TYPE_CHECKING

from .settings import ConfigurationError, Settings

if TYPE_CHECKING:
    from fastmcp.server.auth.providers.github import GitHubProvider

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"


def create_provider(settings: Settings) -> "GitHubProvider":
    import fastmcp
    from fastmcp.server.auth.providers.github import GitHubProvider
    from mcp.server.auth.provider import TokenError
    from starlette.responses import PlainTextResponse

    class SafeGitHubProvider(GitHubProvider):
        # Pinned FastMCP's callback errors otherwise include upstream exception text.
        async def _handle_idp_callback(self, request):
            if request.query_params.get("error"):
                return PlainTextResponse("GitHub sign-in failed. Reconnect and try again.", status_code=400)
            response = await super()._handle_idp_callback(request)
            if response.status_code >= 400:
                return PlainTextResponse("GitHub sign-in failed. Reconnect and try again.", status_code=response.status_code)
            return response

        async def exchange_authorization_code(self, client, authorization_code):
            # Refuse other GitHub accounts before a token is issued or stored.
            code = await self._code_store.get(key=authorization_code.code)
            if code is not None:
                identity = await self._token_validator.verify_token(code.idp_tokens.get("access_token", ""))
                if identity is None or identity.subject != settings.owner_id:
                    await self._code_store.delete(key=authorization_code.code)
                    raise TokenError("invalid_grant", "This server accepts only its owner.")
            return await super().exchange_authorization_code(client, authorization_code)

    if fastmcp.settings.home != settings.auth_home:
        raise ConfigurationError("FASTMCP_HOME must be configured before FastMCP is imported.")
    return SafeGitHubProvider(
        client_id=settings.client_id,
        client_secret=settings.client_secret,
        base_url=f"https://{settings.public_host}",
        jwt_signing_key=settings.jwt_signing_key,
        required_scopes=["read:user"],
        allowed_client_redirect_uris=[CLAUDE_CALLBACK],
        require_authorization_consent=True,
        enable_cimd=True,
        cache_ttl_seconds=None,
        client_registration_ttl_seconds=604800,
    )
