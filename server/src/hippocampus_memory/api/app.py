"""The application factory: one FastAPI application serving REST and MCP.

Both transports give access to the same service and share one authentication:
a bearer token checked by a middleware before any route or MCP tool runs.
Keeping them in one process means one configuration, one write path and one
commit history for the base.

Endpoints:

- ``GET /health`` — answers without a token.
- ``/v1/...`` — the REST API. Its documentation is served at ``/docs``.
- ``/mcp`` — the MCP server, over Streamable HTTP.
- ``/.well-known/...`` and ``/oauth/...`` — OAuth for hosted MCP clients, when the public
  address of the service is configured (see :mod:`hippocampus_memory.api.oauth`).

When a remote repository is configured, the base is pushed to it by a sync that
runs with the application: it starts with it, pushes after each write and
pushes what is still waiting when the application stops.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI

from .. import __version__
from ..composition import build_backup, build_service, restore_from_backup
from ..config import ConfigurationError, Settings
from ..rules.auth import Agent, CombinedTokenStore, Role
from ..service.meaning import NoteVectorWorker
from ..storage.oauth import OAuthStore, TokenHolder, token_mark
from .http import register_error_handlers, register_routes
from .identity import BearerTokenMiddleware, RequestIdentity
from .mcp import build_mcp
from .oauth import register_oauth_routes, resource_metadata_url

logger = logging.getLogger(__name__)

#: Path of the MCP endpoint.
MCP_PATH = "/mcp"

#: The agent on whose behalf every request runs when authentication is off.
OPEN_MODE_AGENT = Agent("local", Role.OWNER)

_DESCRIPTION = """\
Long-term memory and historical context for AI agents.

The base is a folder of Markdown notes. This service is the single door through
which agents read it and write to it, so that every write follows the same rules
and is recorded in git under the name of the agent that made it.

Start with `GET /v1/context`. Every endpoint except `/health` requires the header
`Authorization: Bearer <token>`. The same service is available over MCP at `/mcp`.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application for the base described in ``settings``.

    ``settings`` defaults to the process environment. Raises
    :class:`~hippocampus_memory.config.ConfigurationError` when the
    configuration cannot run, and :class:`~hippocampus_memory.domain.errors.StorageError`
    when the base folder does not exist or cannot be pushed to its remote.
    """
    settings = settings if settings is not None else Settings.from_env()
    settings.validate()
    declared = settings.load_agents()
    # An empty base folder with a backup remote is a base to bring back, not a
    # new one: a container whose disk was wiped, or a new machine.
    restore_from_backup(settings)
    service, index = build_service(settings, declared_agents=declared.agents() if declared else ())
    # A token is accepted when it belongs to an agent declared in the
    # configuration or to one created through the service.
    store = CombinedTokenStore(declared, service.agents) if declared else None
    oauth: OAuthStore | None = None
    if settings.public_url is not None and settings.oauth_enabled and declared and store:

        def active_agent(agent_id: str) -> TokenHolder | None:
            """Find an agent that may still act, among those declared and those created."""
            found, digest = declared.get(agent_id), declared.digest_of(agent_id)
            if found is not None and digest is not None:
                return TokenHolder(found, token_mark(digest))
            record = service.agents.get(agent_id)
            if record is None or not record.is_active:
                return None
            since = dt.datetime.fromisoformat(record.created_at).timestamp()
            return TokenHolder(record.agent, token_mark(bytes.fromhex(record.token_sha256)), since)

        oauth = OAuthStore(settings.oauth_store_path, active_agent)
        # An OAuth access token is accepted wherever a bearer token is, as the same agent.
        login = store
        store = CombinedTokenStore(declared, service.agents, oauth)
    identity = RequestIdentity(store, fallback=None if settings.require_auth else OPEN_MODE_AGENT)
    backup = build_backup(settings, service)
    # With an embedding service, the vectors of the notes follow every commit.
    meaning = NoteVectorWorker(service) if service.embedder is not None else None
    if meaning is not None:
        service.on_commit(meaning.request)
    mcp = build_mcp(service, identity, backup)
    mcp_app = mcp.http_app(path=MCP_PATH)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Start the MCP server and the backup with the application, and stop them with it."""
        try:
            async with mcp_app.lifespan(app):
                if backup is not None:
                    backup.start()
                if meaning is not None:
                    meaning.start()
                yield
        finally:
            if backup is not None:
                backup.stop()
            if meaning is not None:
                meaning.stop()
            service.close()
            index.close()

    app = FastAPI(
        title="Hippocampus Memory",
        version=__version__,
        description=_DESCRIPTION,
        lifespan=lifespan,
    )
    if settings.require_auth:
        if store is None:  # validate() refuses this configuration beforehand
            raise ConfigurationError("authentication is required but no agent is declared")
        if oauth is not None and settings.public_url is not None:
            app.add_middleware(
                BearerTokenMiddleware,
                store=store,
                public_prefixes=("/.well-known/", "/oauth/"),
                resource_metadata=resource_metadata_url(settings.public_url),
            )
        else:
            app.add_middleware(BearerTokenMiddleware, store=store)
    else:
        logger.warning(
            "Authentication is off: every request is treated as made by the owner."
            " Use this only on a local, single-user machine."
        )
    register_error_handlers(app)
    register_routes(app, service, identity, backup)
    if oauth is not None and settings.public_url is not None:
        register_oauth_routes(app, oauth, login, settings.public_url)
    # The MCP application is mounted at the root, after every REST route, with
    # its endpoint at MCP_PATH. That way the endpoint answers at that exact
    # address, without a redirect to a variant with a trailing slash, which not
    # every MCP client follows.
    app.mount("/", mcp_app)

    app.state.settings = settings
    app.state.service = service
    app.state.mcp = mcp
    app.state.backup = backup
    app.state.oauth_path = settings.oauth_store_path if oauth is not None else None
    return app


def app_from_env() -> FastAPI:
    """Build the application from the process environment.

    Meant to be used as a uvicorn factory, for example
    ``uvicorn hippocampus_memory.api.app:app_from_env --factory``.
    """
    return create_app()


__all__ = ["MCP_PATH", "app_from_env", "create_app"]
