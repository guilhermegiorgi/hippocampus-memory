"""The Markdown note format, the link syntax, the folder layout and time handling.

This layer holds what a base *is*, independently of how it is stored, searched
or served. Modules here only read files; they never write them.
"""

from .errors import (
    AuthenticationError,
    BadRequestError,
    ConflictError,
    HippocampusError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
    StorageError,
)
from .identity import ROLE_RANK, Agent, Role, is_valid_agent_id, parse_role
from .layout import CASE_STATUSES, WORKSTREAM_STATUSES, Layout, TypeSpec, is_valid_id
from .links import extract_links
from .notes import Note, load_note, render_note, split_frontmatter
from .timeutil import Clock, FixedClock

__all__ = [
    "Agent",
    "AuthenticationError",
    "BadRequestError",
    "CASE_STATUSES",
    "ConflictError",
    "Clock",
    "FixedClock",
    "HippocampusError",
    "InvalidContentError",
    "Layout",
    "Note",
    "ROLE_RANK",
    "Role",
    "NotFoundError",
    "PermissionDeniedError",
    "StorageError",
    "TypeSpec",
    "WORKSTREAM_STATUSES",
    "extract_links",
    "is_valid_agent_id",
    "is_valid_id",
    "load_note",
    "parse_role",
    "render_note",
    "split_frontmatter",
]
