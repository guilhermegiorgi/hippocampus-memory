"""Making the authenticated agent available to the code that handles a request.

Authentication happens once, in an ASGI middleware, before any route or MCP
tool runs. The middleware checks the bearer token, writes the agent into a
context variable and lets the request continue. The handlers then ask
:class:`RequestIdentity` for the agent, without touching headers or tokens
themselves.

A context variable set in an ASGI middleware is visible to everything that
runs while handling that request, including a mounted application and the
thread in which a synchronous handler runs.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import replace
from typing import Any

from fastmcp.server.dependencies import get_http_headers

from ..domain.errors import AuthenticationError
from ..domain.identity import new_token
from ..rules.auth import Agent, TokenStore
from ..rules.scope import normalize_scope
from ..rules.session import normalize_session

#: The application wrapped by the middleware, called as ``app(scope, receive, send)``.
_Authorizes = Callable[[dict[str, Any], Any, Any], Awaitable[None]]

_current_agent: ContextVar[Agent | None] = ContextVar("hippocampus_current_agent", default=None)

#: Header through which a connection declares the function its writes are made
#: under. One token often serves several sessions at once — one per pane, per
#: project or per role — and each can say which persona it is acting as without
#: repeating it in every call. Like the ``persona`` field itself, it is declared
#: by the caller and never checked: the token remains the identity.
PERSONA_HEADER = "X-Hippocampus-Persona"

_current_persona: ContextVar[str | None] = ContextVar("hippocampus_current_persona", default=None)

#: Header through which a connection says which project it is working on, so
#: that sessions that share a token do not read each other's tasks and
#: messages as their own. Like the persona, it is declared by the caller and
#: never checked: it routes, it does not authorize.
SCOPE_HEADER = "X-Hippocampus-Scope"

_current_scope: ContextVar[str | None] = ContextVar("hippocampus_current_scope", default=None)

#: Header through which a connection says which of its agent's sessions it is,
#: when two sessions of one agent work on the same project and the scope does
#: not tell them apart. Optional: a connection without it is served as before.
#: Declared and never checked, like the scope: it routes, it does not authorize.
SESSION_HEADER = "X-Hippocampus-Session"

_current_session: ContextVar[str | None] = ContextVar("hippocampus_current_session", default=None)

_WWW_AUTHENTICATE = 'Bearer realm="hippocampus"'


def current_agent() -> Agent | None:
    """Return the agent authenticated for the current request, if there is one."""
    return _current_agent.get()


@contextlib.contextmanager
def acting_as(agent: Agent) -> Iterator[None]:
    """Run the code inside the block as ``agent``.

    Used when the service is embedded in another program, which has its own way
    of identifying the caller, and in tests.
    """
    token = _current_agent.set(agent)
    try:
        yield
    finally:
        _current_agent.reset(token)


@contextlib.contextmanager
def declaring_scope(scope: str | None) -> Iterator[None]:
    """Run the code inside the block with ``scope`` declared for the connection."""
    token = _current_scope.set(normalize_scope(scope))
    try:
        yield
    finally:
        _current_scope.reset(token)


@contextlib.contextmanager
def declaring_session(session: str | None) -> Iterator[None]:
    """Run the code inside the block with ``session`` declared for the connection."""
    token = _current_session.set(normalize_session(session))
    try:
        yield
    finally:
        _current_session.reset(token)


@contextlib.contextmanager
def declaring_persona(persona: str | None) -> Iterator[None]:
    """Run the code inside the block with ``persona`` declared for the connection.

    The counterpart of :func:`acting_as` for the persona: used when the service
    is embedded in a program that knows which function the caller is acting
    under, and in tests.
    """
    token = _current_persona.set(persona)
    try:
        yield
    finally:
        _current_persona.reset(token)


__all__ = [
    "PERSONA_HEADER",
    "SCOPE_HEADER",
    "SESSION_HEADER",
    "BearerTokenMiddleware",
    "RequestIdentity",
    "acting_as",
    "declaring_persona",
    "declaring_scope",
    "declaring_session",
    "current_agent",
    "new_token",
]


class BearerTokenMiddleware:
    """Require a bearer token on every HTTP request, except for public paths.

    The middleware is written directly against ASGI instead of inheriting from
    a helper class, so that it passes streamed responses through untouched.
    Streaming is how the MCP transport delivers its events.
    """

    #: Paths that answer without a token.
    PUBLIC_PATHS = frozenset({"/", "/health", "/graph"})

    def __init__(
        self,
        app: _Authorizes,
        store: TokenStore,
        public_prefixes: tuple[str, ...] = (),
        resource_metadata: str | None = None,
    ) -> None:
        """``public_prefixes`` are paths that answer without a token as well, such as the
        OAuth endpoints. ``resource_metadata`` is the address of the protected resource
        metadata; when set, a ``401`` points to it, as the MCP authorization spec asks."""
        self.app = app
        self._store = store
        self._prefixes = public_prefixes
        challenge = _WWW_AUTHENTICATE
        if resource_metadata:
            challenge += f', resource_metadata="{resource_metadata}"'
        self._challenge = challenge.encode()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Authenticate the request and continue, or answer ``401``."""
        path = scope.get("path", "")
        if (
            scope["type"] != "http"
            or path in self.PUBLIC_PATHS
            or any(path.startswith(prefix) for prefix in self._prefixes)
        ):
            await self.app(scope, receive, send)
            return
        agent = self._authenticate(scope)
        if agent is None:
            await _reject(send, "Missing or invalid bearer token.", self._challenge)
            return
        state = scope.setdefault("state", {})
        state["agent"] = agent
        token = _current_agent.set(agent)
        raw = scope.get("headers", ())
        persona = _current_persona.set(_read_header(raw, PERSONA_HEADER))
        declared = _current_scope.set(normalize_scope(_read_header(raw, SCOPE_HEADER)))
        session = _current_session.set(normalize_session(_read_header(raw, SESSION_HEADER)))
        try:
            await self.app(scope, receive, send)
        finally:
            _current_session.reset(session)
            _current_scope.reset(declared)
            _current_persona.reset(persona)
            _current_agent.reset(token)

    def _authenticate(self, scope: dict[str, Any]) -> Agent | None:
        headers = {name.decode().lower(): value for name, value in scope.get("headers", [])}
        scheme, _, credential = headers.get("authorization", b"").decode().partition(" ")
        if scheme.lower() != "bearer" or not credential.strip():
            return None
        return self._store.authenticate(credential.strip())


def _read_header(raw: Any, header: str) -> str | None:
    """Return the value of ``header`` in raw ASGI headers, or ``None``."""
    wanted = header.lower().encode()
    for name, value in raw:
        if name.lower() == wanted:
            return _header_text(value).strip() or None
    return None


def _header_text(value: bytes) -> str:
    """Return a header as text, whichever way the client wrote its accents.

    A path may hold any letter. Some clients send it as UTF-8 and others, which
    follow the letter of HTTP, as Latin-1.
    """
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return value.decode("latin-1")


def _header_of_request(header: str) -> str | None:
    """Return ``header`` of the current MCP request, or ``None``."""
    try:
        value = get_http_headers(include_all=True).get(header.lower()) or ""
    except Exception:
        # Outside an MCP request there are no headers to read.
        return None
    with contextlib.suppress(UnicodeEncodeError):
        # They come read as Latin-1, whatever the client sent.
        value = _header_text(value.encode("latin-1"))
    return value.strip() or None


async def _reject(send: Any, message: str, challenge: bytes) -> None:
    """Send a ``401`` response that tells the client a bearer token is expected."""
    body = f'{{"error": {{"code": "unauthenticated", "message": "{message}"}}}}'.encode()
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", challenge),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class RequestIdentity:
    """The agent on whose behalf an operation runs.

    The agent normally comes from the middleware. When the MCP server is used
    in memory, without an HTTP request, there is no middleware; the agent is
    then looked up from the request headers if the MCP server has a request,
    and otherwise taken from the fallback. A fallback exists only when
    authentication is deliberately off, in which case every caller is the
    owner.
    """

    def __init__(self, store: TokenStore | None, fallback: Agent | None = None) -> None:
        self._store = store
        self._fallback = fallback

    def current(self) -> Agent:
        """Return the agent for the current request, or raise :class:`AuthenticationError`.

        It carries what the connection declared about itself, which is what the
        service signs a write with. The token alone says who the agent is.
        """
        agent = _current_agent.get()
        if agent is None and self._store is not None:
            agent = self._from_headers()
        if agent is None:
            agent = self._fallback
        if agent is None:
            raise AuthenticationError(
                "this operation needs an authenticated agent:"
                " send the request with a valid bearer token"
            )
        return replace(
            agent,
            scope=self.scope() or agent.scope,
            persona=self.persona() or agent.persona,
            session=self.session() or agent.session,
        )

    def persona(self) -> str | None:
        """Return the persona the connection declared, or ``None``.

        It is a default for what the caller did not say, never a check: the
        agent declares it, and the token stays the identity.
        """
        declared = _current_persona.get()
        if declared is not None:
            return declared
        return _header_of_request(PERSONA_HEADER)

    def scope(self) -> str | None:
        """Return the project the connection declared, or ``None``.

        It decides what the session is shown first, never what it may do.
        """
        declared = _current_scope.get()
        if declared is not None:
            return declared
        return normalize_scope(_header_of_request(SCOPE_HEADER))

    def session(self) -> str | None:
        """Return the session the connection declared, or ``None``.

        Like the scope, it decides what the connection is shown first, never
        what it may do.
        """
        declared = _current_session.get()
        if declared is not None:
            return declared
        return normalize_session(_header_of_request(SESSION_HEADER))

    def persona_for(self, given: str | None) -> str | None:
        """Return the persona of a call: what it asked for, or the connection's.

        An explicit value always wins, including an empty one, which says
        "no persona" where the header would otherwise supply one.
        """
        return self.persona() if given is None else given

    def fields_with_persona(self, fields: Mapping[str, Any] | None) -> dict[str, Any] | None:
        """Return ``fields`` with the connection's persona, when it names none."""
        declared = self.persona()
        if declared is None or (fields is not None and "persona" in fields):
            return dict(fields) if fields is not None else None
        return {**(fields or {}), "persona": declared}

    def _from_headers(self) -> Agent | None:
        """Authenticate the agent from the headers of the current MCP request."""
        try:
            headers = get_http_headers(include_all=True)
        except Exception:
            # Outside an MCP request there are no headers to read.
            return None
        scheme, _, credential = headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not credential.strip():
            return None
        return self._store.authenticate(credential.strip()) if self._store else None
