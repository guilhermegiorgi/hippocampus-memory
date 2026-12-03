"""Hippocampus Memory: long-term memory and historical context for AI agents.

A base is a folder of Markdown notes organized by the kind of question each
note answers. The package gives any number of agents, of any role, read and
write access to one base through two transports that share the same operations:
REST and MCP.

The package is organized in layers, each depending only on the ones below it:

- :mod:`hippocampus_memory.domain` — the Markdown note format, the link syntax,
  the folder layout of a base and time handling.
- :mod:`hippocampus_memory.storage` — a base on disk, the git backend and the
  derived search index.
- :mod:`hippocampus_memory.rules` — the guide's rules expressed as code: secret
  detection, agent identity, roles, validation and linting.
- :mod:`hippocampus_memory.service` — the nine operations agents use.
- :mod:`hippocampus_memory.api` — the REST and MCP adapters, authentication and
  the application factory.

The service layer knows nothing about HTTP or MCP, so it can be embedded in
another program or used from a script without starting a server.
"""

from .domain.errors import (
    AuthenticationError,
    BadRequestError,
    HippocampusError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
    StorageError,
)

__version__ = "0.1.0"

__all__ = [
    "AuthenticationError",
    "BadRequestError",
    "HippocampusError",
    "InvalidContentError",
    "NotFoundError",
    "PermissionDeniedError",
    "StorageError",
    "__version__",
]
