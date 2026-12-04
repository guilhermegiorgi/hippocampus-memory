"""Errors raised on purpose by the service.

The core raises these exceptions and knows nothing about HTTP or MCP. Each
adapter turns them into its own error format: REST uses a status code and a JSON
body, MCP raises a tool error, and the command line prints a message.

Every error carries a stable, machine-readable ``code`` so that an agent can
react to the kind of problem instead of parsing the message.
"""

from __future__ import annotations

from typing import Any


class HippocampusError(Exception):
    """Base class for every deliberate error raised by the service."""

    code = "error"

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        #: Optional structured data that helps the caller fix the problem,
        #: such as the list of validation issues that caused a rejection.
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        """Return the error as the JSON body used by the REST adapter."""
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            error["details"] = self.details
        return {"error": error}


class AuthenticationError(HippocampusError):
    """The request carries no token, or a token that is not configured."""

    code = "unauthenticated"


class PermissionDeniedError(HippocampusError):
    """The agent is known, but its role does not allow the operation."""

    code = "permission_denied"


class NotFoundError(HippocampusError):
    """No note has the requested id."""

    code = "not_found"


class ConflictError(HippocampusError):
    """The request conflicts with the current state of the service.

    For example, an agent with the requested id already exists.
    """

    code = "conflict"


class BadRequestError(HippocampusError):
    """An argument is missing or malformed, for example an invalid date."""

    code = "bad_request"


class InvalidContentError(HippocampusError):
    """A write was rejected because it breaks a rule of the guide.

    ``details`` holds the list of issues found, each with a ``code``, a
    ``message`` and, when it applies, the ``line`` it refers to.
    """

    code = "invalid_content"


class StorageError(HippocampusError):
    """The base could not be read or written, or git failed."""

    code = "storage_error"


class EmbeddingError(HippocampusError):
    """The text could not be turned into vectors.

    Either no key is configured, or the service that produces the vectors
    refused the call, failed or answered something unusable. The message never
    repeats the key.
    """

    code = "embedding_error"
