"""Fixtures shared by the test suite.

Each test gets a fresh base in a temporary folder, inside its own git
repository, and a service whose clock is fixed. ``NOW`` is the fixed moment,
given in UTC; the base declares the timezone ``America/Cuiaba``, so entries are
expected to carry the local time ``14:05``.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from hippocampus_memory.api.app import create_app
from hippocampus_memory.composition import build_service
from hippocampus_memory.config import Settings
from hippocampus_memory.domain.timeutil import FixedClock
from hippocampus_memory.rules.auth import Agent, Role
from hippocampus_memory.service import BrainService

NOW = dt.datetime(2026, 12, 3, 18, 5, tzinfo=dt.UTC)

OWNER_TOKEN = "owner-token-0123456789abcdef"
COLLABORATOR_TOKEN = "collaborator-token-0123456789"

INDEX = """\
---
id: index
type: index
timezone: America/Cuiaba
curator: atlas
---
# Test base

A base used by the tests.
"""

AGENTS = [
    {"agent": "guilherme", "role": "owner", "token": OWNER_TOKEN},
    {"agent": "support-bot", "role": "collaborator", "token": COLLABORATOR_TOKEN},
]


@pytest.fixture
def anyio_backend() -> str:
    """Run the asynchronous tests on asyncio."""
    return "asyncio"


@pytest.fixture
def base_root(tmp_path: Path) -> Path:
    """An empty base inside a git repository."""
    root = tmp_path / "base"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "index.md").write_text(INDEX, encoding="utf-8")
    return root


@pytest.fixture
def settings(base_root: Path) -> Settings:
    """Settings that serve ``base_root`` with two agents and require git."""
    return Settings(
        base_path=base_root,
        agents_json=json.dumps(AGENTS),
        git_mode="on",
        log_level="warning",
    )


@pytest.fixture
def service(settings: Settings) -> Iterator[BrainService]:
    """A service on the test base, with a fixed clock."""
    declared = settings.load_agents()
    instance, index = build_service(settings, declared_agents=declared.agents() if declared else ())
    instance.clock = FixedClock(NOW)
    yield instance
    index.close()


@pytest.fixture
def owner() -> Agent:
    """The agent acting for the owner of the base."""
    return Agent("guilherme", Role.OWNER)


@pytest.fixture
def curator() -> Agent:
    """The agent that keeps the base accurate."""
    return Agent("atlas", Role.CURATOR)


@pytest.fixture
def collaborator() -> Agent:
    """An ordinary agent with the smallest role."""
    return Agent("support-bot", Role.COLLABORATOR)


@contextlib.asynccontextmanager
async def running_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start an ASGI application the way a server does.

    An in-memory HTTP client does not run the application's startup, and the
    MCP server only accepts requests after it. This sends the startup event,
    waits for the confirmation and sends the shutdown event at the end.
    """
    incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    outgoing: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    await incoming.put({"type": "lifespan.startup"})

    async def receive() -> dict[str, Any]:
        return await incoming.get()

    async def send(message: dict[str, Any]) -> None:
        await outgoing.put(message)

    task = asyncio.create_task(app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send))
    message = await asyncio.wait_for(outgoing.get(), 10)
    assert message["type"] == "lifespan.startup.complete", message
    try:
        yield
    finally:
        await incoming.put({"type": "lifespan.shutdown"})
        await asyncio.wait_for(task, 10)


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client bound to the application, with its startup already run."""
    app = create_app(settings)
    app.state.service.clock = FixedClock(NOW)
    async with running_lifespan(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            http.headers["Authorization"] = f"Bearer {OWNER_TOKEN}"
            yield http
