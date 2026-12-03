"""OAuth 2.1 for the MCP endpoint, so that hosted MCP clients can connect.

A client such as Gemini cannot be given a bearer token by hand: it discovers how
to sign in, registers itself and sends the person to a consent page. This module
is the authorization server that answers it, next to the MCP server it protects.
It follows the MCP authorization specification (revision 2025-06-18):

- ``GET /.well-known/oauth-protected-resource`` (RFC 9728) names the server's
  authorization server. The path-inserted form ``.../oauth-protected-resource/mcp``
  answers the same way, for clients that build the address from the resource URL.
- ``GET /.well-known/oauth-authorization-server`` (RFC 8414) lists the endpoints.
- ``POST /oauth/register`` is dynamic client registration (RFC 7591).
- ``GET`` and ``POST /oauth/authorize`` is the consent page. The person proves who
  they are with the token of an agent; the client gets that agent, with its role,
  and never more.
- ``POST /oauth/token`` exchanges a code (with PKCE, S256 only) or a refresh token.
- ``POST /oauth/revoke`` ends a grant (RFC 7009).

The bearer token of every agent keeps working as before. An OAuth access token is
accepted on the same paths, by the same middleware, and acts as the agent that
approved it.
"""

from __future__ import annotations

import base64
import html
import json
import re
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ..domain.identity import Agent
from ..rules.auth import TokenStore
from ..storage.oauth import OAuthError, OAuthStore

#: The single scope: the access of the agent that approved.
SCOPE = "memory"

#: Where the MCP endpoint answers, appended to the public URL to name the resource.
MCP_PATH = "/mcp"

_LOOPBACK = {"localhost", "127.0.0.1", "[::1]", "::1"}
_AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")
_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")
_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")

#: Failed attempts to prove an agent that a client address may make in the window.
_MAX_FAILURES = 10
_FAILURE_WINDOW = 300.0

_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version",
}
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def resource_metadata_url(public_url: str) -> str:
    """Return the address of the protected resource metadata, for ``WWW-Authenticate``."""
    return f"{public_url}/.well-known/oauth-protected-resource"


def _json(content: dict[str, Any], status: int = 200, *, cors: bool = True) -> JSONResponse:
    headers = {**_NO_STORE, **(_CORS if cors else {})}
    return JSONResponse(content, status_code=status, headers=headers)


def _error(exc: OAuthError) -> JSONResponse:
    headers = {"WWW-Authenticate": 'Basic realm="hippocampus"'} if exc.status == 401 else {}
    response = _json({"error": exc.error, "error_description": exc.description}, exc.status)
    response.headers.update(headers)
    return response


def is_valid_redirect_uri(uri: str) -> bool:
    """Tell whether a redirect URI may be registered: https, or http on the loopback."""
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return False
    if not parts.scheme or not host or parts.fragment or parts.username or parts.password:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and host in {h.strip("[]") for h in _LOOPBACK}


def _matches_redirect(registered: tuple[str, ...], given: str) -> bool:
    """Exact match, except that a loopback client may choose its port at run time."""
    if given in registered:
        return True
    try:
        wanted = urlsplit(given)
    except ValueError:
        return False
    if wanted.scheme != "http" or (wanted.hostname or "") not in {h.strip("[]") for h in _LOOPBACK}:
        return False
    for known in registered:
        base = urlsplit(known)
        if (
            base.scheme == "http"
            and base.hostname == wanted.hostname
            and base.path == wanted.path
            and base.query == wanted.query
        ):
            return True
    return False


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    document = (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font:16px system-ui,sans-serif;max-width:30rem;margin:3rem auto;"
        "padding:0 1rem}"
        "input[type=password]{width:100%;padding:.6rem;margin:.4rem 0 1rem;box-sizing:border-box}"
        "button{padding:.6rem 1.2rem;margin-right:.5rem}code{word-break:break-all}"
        ".err{color:#b00020}</style>"
        f"{body}</html>"
    )
    headers = {
        **_NO_STORE,
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
        "form-action 'self' https: http://localhost:* http://127.0.0.1:*; frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer",
    }
    return HTMLResponse(document, status_code=status, headers=headers)


def register_oauth_routes(
    app: FastAPI,
    store: OAuthStore,
    login: TokenStore,
    public_url: str,
) -> None:
    """Add the OAuth endpoints to ``app``.

    ``login`` is the store the consent page checks the typed token against: the
    agents of the configuration and those created through the service, and never
    an OAuth token, so that a grant cannot be used to mint another.
    """
    resource = public_url + MCP_PATH
    allowed_resources = {public_url, public_url + "/", resource}
    failures: dict[str, deque[float]] = defaultdict(deque)

    def too_many_failures(request: Request) -> bool:
        who = request.client.host if request.client else "unknown"
        recent = failures[who]
        cutoff = time.monotonic() - _FAILURE_WINDOW
        while recent and recent[0] < cutoff:
            recent.popleft()
        return len(recent) >= _MAX_FAILURES

    def note_failure(request: Request) -> None:
        who = request.client.host if request.client else "unknown"
        failures[who].append(time.monotonic())

    def preflight() -> Response:
        return Response(status_code=204, headers=_CORS)

    # -- Discovery ---------------------------------------------------------

    def protected_resource() -> JSONResponse:
        return _json(
            {
                "resource": resource,
                "authorization_servers": [public_url],
                "bearer_methods_supported": ["header"],
                "scopes_supported": [SCOPE],
                "resource_name": "Hippocampus Memory",
            }
        )

    def server_metadata() -> JSONResponse:
        return _json(
            {
                "issuer": public_url,
                "authorization_endpoint": f"{public_url}/oauth/authorize",
                "token_endpoint": f"{public_url}/oauth/token",
                "registration_endpoint": f"{public_url}/oauth/register",
                "revocation_endpoint": f"{public_url}/oauth/revoke",
                "scopes_supported": [SCOPE],
                "response_types_supported": ["code"],
                "response_modes_supported": ["query"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_methods_supported": list(_AUTH_METHODS),
                "revocation_endpoint_auth_methods_supported": list(_AUTH_METHODS),
                "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": True,
                "service_documentation": f"{public_url}/docs",
            }
        )

    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        app.add_api_route(path, protected_resource, methods=["GET"], include_in_schema=False)
    for path in (
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server/mcp",
        "/.well-known/openid-configuration",
    ):
        app.add_api_route(path, server_metadata, methods=["GET"], include_in_schema=False)
    for path in ("/.well-known/{rest:path}", "/oauth/register", "/oauth/token", "/oauth/revoke"):
        app.add_api_route(path, preflight, methods=["OPTIONS"], include_in_schema=False)

    # -- Registration ------------------------------------------------------

    @app.post("/oauth/register", tags=["oauth"], summary="Register an OAuth client (RFC 7591).")
    async def register(request: Request) -> JSONResponse:
        """Register a client. The answer carries its ``client_id``, and a
        ``client_secret`` unless the client asks for ``token_endpoint_auth_method: none``."""
        try:
            data = json.loads((await request.body()) or b"null")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return _json(
                {"error": "invalid_client_metadata", "error_description": "send a JSON object"},
                400,
            )
        uris = data.get("redirect_uris")
        if (
            not isinstance(uris, list)
            or not 1 <= len(uris) <= 10
            or not all(isinstance(uri, str) and is_valid_redirect_uri(uri) for uri in uris)
        ):
            return _json(
                {
                    "error": "invalid_redirect_uri",
                    "error_description": "redirect_uris must hold 1 to 10 https addresses,"
                    " or http addresses on localhost",
                },
                400,
            )
        method = data.get("token_endpoint_auth_method", "none")
        if method not in _AUTH_METHODS:
            return _json(
                {
                    "error": "invalid_client_metadata",
                    "error_description": "token_endpoint_auth_method must be one of "
                    + ", ".join(_AUTH_METHODS),
                },
                400,
            )
        grants = data.get("grant_types", ["authorization_code"])
        if not isinstance(grants, list) or not set(grants) <= {
            "authorization_code",
            "refresh_token",
        }:
            return _json(
                {
                    "error": "invalid_client_metadata",
                    "error_description": "grant_types may hold authorization_code and"
                    " refresh_token only",
                },
                400,
            )
        name = data.get("client_name")
        name = " ".join(name.split())[:80] if isinstance(name, str) and name.strip() else ""
        try:
            client, secret = store.register_client(name or "MCP client", list(uris), method)
        except OAuthError as exc:
            return _error(exc)
        answer: dict[str, Any] = {
            "client_id": client.client_id,
            "client_id_issued_at": int(client.created_at),
            "client_name": client.name,
            "redirect_uris": list(client.redirect_uris),
            "token_endpoint_auth_method": method,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": SCOPE,
        }
        if secret is not None:
            answer["client_secret"] = secret
            answer["client_secret_expires_at"] = 0
        return _json(answer, 201)

    # -- Consent -----------------------------------------------------------

    def read_request(args: dict[str, str]) -> tuple[Any, str, str, str, str]:
        """Validate an authorization request. Raises ``OAuthError`` for what must not be
        answered by a redirect: an unknown client or a redirect address not registered."""
        client = store.get_client(args.get("client_id", ""))
        if client is None:
            raise OAuthError("invalid_request", "unknown client_id")
        uri = args.get("redirect_uri") or (
            client.redirect_uris[0] if len(client.redirect_uris) == 1 else ""
        )
        if not uri or not _matches_redirect(client.redirect_uris, uri):
            raise OAuthError("invalid_request", "redirect_uri is not registered for this client")
        return (
            client,
            uri,
            args.get("state", ""),
            args.get("code_challenge", ""),
            args.get("resource", resource),
        )

    def back(uri: str, state: str, **extra: str) -> RedirectResponse:
        query = {**extra, "iss": public_url}
        if state:
            query["state"] = state
        joiner = "&" if urlsplit(uri).query else "?"
        return RedirectResponse(uri + joiner + urlencode(query), status_code=303, headers=_NO_STORE)

    def check_request(args: dict[str, str]) -> tuple[Any, str, str, str, str] | RedirectResponse:
        client, uri, state, challenge, wanted = read_request(args)
        if args.get("response_type") != "code":
            return back(uri, state, error="unsupported_response_type")
        if args.get("code_challenge_method") != "S256" or not _CHALLENGE_RE.match(challenge):
            return back(
                uri,
                state,
                error="invalid_request",
                error_description="PKCE with code_challenge_method=S256 is required",
            )
        if wanted not in allowed_resources:
            return back(uri, state, error="invalid_target", error_description="unknown resource")
        return client, uri, state, challenge, resource

    def consent_page(args: dict[str, str], client_name: str, uri: str, error: str = "") -> Response:
        hidden = "".join(
            f"<input type=hidden name={html.escape(key)} value='{html.escape(value, quote=True)}'>"
            for key, value in args.items()
            if key != "token"
        )
        host = urlsplit(uri).netloc
        notice = f"<p class=err>{html.escape(error)}</p>" if error else ""
        return _page(
            "Connect to Hippocampus Memory",
            "<h1>Connect to Hippocampus Memory</h1>"
            f"<p><b>{html.escape(client_name)}</b> asks to read and write this memory"
            f" as one of your agents. It will return to <code>{html.escape(host)}</code>.</p>"
            "<p>Continue only if you started this connection just now. Enter the token of the"
            " agent it should act as. It gets that agent's role and nothing more.</p>"
            f"{notice}<form method=post action='{public_url}/oauth/authorize'>{hidden}"
            "<label>Agent token<input type=password name=token autocomplete=off autofocus>"
            "</label><button type=submit name=decision value=approve>Approve</button>"
            "<button type=submit name=decision value=deny>Deny</button></form>",
            400 if error and "unknown" in error else 200,
        )

    @app.get("/oauth/authorize", tags=["oauth"], include_in_schema=False)
    async def authorize_page(request: Request) -> Response:
        args = {key: values[0] for key, values in parse_qs(str(request.url.query)).items()}
        try:
            checked = check_request(args)
        except OAuthError as exc:
            return _page(
                "Cannot connect",
                f"<h1>Cannot connect</h1><p>{html.escape(exc.description)}</p>",
                400,
            )
        if isinstance(checked, RedirectResponse):
            return checked
        client, uri, *_ = checked
        return consent_page(args, client.name, uri)

    @app.post("/oauth/authorize", tags=["oauth"], include_in_schema=False)
    async def authorize_submit(request: Request) -> Response:
        raw = (await request.body()).decode("utf-8", "replace")
        args = {key: values[0] for key, values in parse_qs(raw).items()}
        try:
            checked = check_request(args)
        except OAuthError as exc:
            return _page(
                "Cannot connect",
                f"<h1>Cannot connect</h1><p>{html.escape(exc.description)}</p>",
                400,
            )
        if isinstance(checked, RedirectResponse):
            return checked
        client, uri, state, challenge, bound = checked
        if args.get("decision") == "deny":
            return back(uri, state, error="access_denied")
        if too_many_failures(request):
            return consent_page(
                args, client.name, uri, "Too many wrong tokens. Wait a few minutes."
            )
        agent: Agent | None = login.authenticate(args.get("token", "").strip())
        if agent is None:
            note_failure(request)
            return consent_page(args, client.name, uri, "That token is not accepted.")
        code = store.issue_code(client, agent, uri, challenge, bound)
        return back(uri, state, code=code)

    # -- Tokens ------------------------------------------------------------

    def client_credentials(request: Request, form: dict[str, str]) -> tuple[str, str | None]:
        header = request.headers.get("authorization", "")
        scheme, _, value = header.partition(" ")
        if scheme.lower() == "basic" and value:
            try:
                user, _, password = base64.b64decode(value).decode().partition(":")
            except ValueError:
                raise OAuthError("invalid_client", "bad Basic credentials", 401) from None
            return unquote(user), unquote(password)
        return form.get("client_id", ""), form.get("client_secret")

    async def read_form(request: Request) -> dict[str, str]:
        raw = (await request.body()).decode("utf-8", "replace")
        return {key: values[0] for key, values in parse_qs(raw).items()}

    @app.post("/oauth/token", tags=["oauth"], summary="Exchange a code or a refresh token.")
    async def token(request: Request) -> JSONResponse:
        form = await read_form(request)
        try:
            client_id, secret = client_credentials(request, form)
            client = store.authenticate_client(client_id, secret)
            grant_type = form.get("grant_type")
            if grant_type == "authorization_code":
                verifier = form.get("code_verifier", "")
                if not _VERIFIER_RE.match(verifier):
                    raise OAuthError("invalid_request", "code_verifier is missing or malformed")
                wanted = form.get("resource")
                if wanted is not None and wanted not in allowed_resources:
                    raise OAuthError("invalid_target", "unknown resource")
                tokens = store.exchange_code(
                    client,
                    form.get("code", ""),
                    form.get("redirect_uri", ""),
                    verifier,
                    resource if wanted is not None else None,
                )
            elif grant_type == "refresh_token":
                tokens = store.refresh(client, form.get("refresh_token", ""))
            else:
                raise OAuthError(
                    "unsupported_grant_type", "use authorization_code or refresh_token"
                )
        except OAuthError as exc:
            return _error(exc)
        return _json(
            {
                "access_token": tokens.access_token,
                "token_type": "Bearer",
                "expires_in": tokens.expires_in,
                "refresh_token": tokens.refresh_token,
                "scope": SCOPE,
            }
        )

    @app.post("/oauth/revoke", tags=["oauth"], summary="Revoke a token (RFC 7009).")
    async def revoke(request: Request) -> JSONResponse:
        form = await read_form(request)
        try:
            client_id, secret = client_credentials(request, form)
            client = store.authenticate_client(client_id, secret)
        except OAuthError as exc:
            return _error(exc)
        store.revoke(client, form.get("token", ""))
        return _json({})


__all__ = [
    "MCP_PATH",
    "SCOPE",
    "is_valid_redirect_uri",
    "register_oauth_routes",
    "resource_metadata_url",
]
