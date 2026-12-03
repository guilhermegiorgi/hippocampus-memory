"""The adapters that expose the service: REST over FastAPI and tools over MCP."""

from .app import create_app
from .http import API_PREFIX
from .identity import BearerTokenMiddleware, RequestIdentity, new_token
from .mcp import build_mcp

__all__ = [
    "API_PREFIX",
    "BearerTokenMiddleware",
    "RequestIdentity",
    "build_mcp",
    "create_app",
    "new_token",
]
