"""The rules of the guide expressed as code.

- :mod:`hippocampus_memory.rules.secrets` — credentials never enter a base.
- :mod:`hippocampus_memory.rules.auth` — agents, roles and permissions.
- :mod:`hippocampus_memory.rules.validation` — what makes a write acceptable.
- :mod:`hippocampus_memory.rules.lint` — checking a whole base.
- :mod:`hippocampus_memory.rules.digest` — the short rules agents receive.
"""

from .auth import Agent, CombinedTokenStore, Permissions, Role, StaticTokenStore, TokenStore
from .digest import RULES_DIGEST
from .lint import lint_base
from .secrets import SecretFinding, find_secrets
from .validation import Issue, validate_note, validate_text

__all__ = [
    "Agent",
    "CombinedTokenStore",
    "Permissions",
    "RULES_DIGEST",
    "Role",
    "SecretFinding",
    "StaticTokenStore",
    "TokenStore",
    "Issue",
    "find_secrets",
    "lint_base",
    "validate_note",
    "validate_text",
]
