"""Detection of credentials in text about to be written to a base.

The guide forbids credentials in a base: a note says where a credential is
kept, never its value. This module is that rule as code. It looks for the shape
of well-known tokens and for a value assigned to a word such as ``password``
or ``api_key``.

Detection is a heuristic. It aims to catch real credentials while letting prose
such as ``the password is in the vault`` through. A finding never carries the
text found: callers receive the name of the pattern and the line number only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..domain.identity import TOKEN_PREFIX

#: Patterns for tokens with a recognizable shape.
_SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    (
        "github-token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    ),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("api-key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("hippocampus-token", re.compile(rf"\b{re.escape(TOKEN_PREFIX)}[A-Za-z0-9_-]{{20,}}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    (
        "bearer-header",
        re.compile(r"\bAuthorization[\"']?\s*[:=]\s*[\"']?Bearer\s+\S{16,}", re.IGNORECASE),
    ),
    (
        "url-password",
        re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@\"']+:[^\s/@\"']{3,}@[^\s\"']+"),
    ),
)

#: A value assigned to the name of a credential, as in ``password: abc123``.
#:
#: The words for a password carry a bracketed letter on purpose. A scanner of
#: secrets looks for one of those words followed by a value, and would take
#: this very pattern for a password written in the code.
_ASSIGNMENT = re.compile(
    r"(?i)\b(pass[w]ord|pass[w]d|p[w]d|secret|token|api[_-]?key|access[_-]?key"
    r"|client[_-]?secret|private[_-]?key)\b[\"']?\s*[:=]\s*"
    r"(\"[^\"]+\"|'[^']+'|[^\s,;)\]]{6,})"
)

#: Values that stand for a credential instead of being one.
_PLACEHOLDER = re.compile(
    r"^(<.*>|\$\{.*\}|\{\{.*\}\}|\*+|x+|\.+|…|redacted|omitted)$", re.IGNORECASE
)


@dataclass(frozen=True)
class SecretFinding:
    """A place in the text that looks like it holds a credential.

    ``pattern`` names the kind of credential and ``line`` is the 1-based line.
    The text found is deliberately not kept.
    """

    pattern: str
    line: int


def looks_like_credential(value: str) -> bool:
    """Tell whether an assigned value has the makeup of a credential.

    A credential normally mixes characters of different kinds: it has a digit,
    or letters together with symbols. A plain word such as ``stored`` does not
    qualify, which is what keeps ordinary prose from being flagged.
    """
    value = value.strip().strip("\"'")
    if not value or _PLACEHOLDER.match(value) or value.startswith(("[[", "{{")):
        return False
    has_digit = bool(re.search(r"\d", value))
    has_letters_and_symbols = bool(re.search(r"[A-Za-z]", value) and re.search(r"[^\w\s]", value))
    return has_digit or has_letters_and_symbols


def find_secrets(text: str) -> list[SecretFinding]:
    """Return every place in ``text`` that looks like a credential.

    The same pattern is reported once per line. Empty lines are never scanned.
    """
    findings: dict[tuple[int, str], SecretFinding] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        for name, pattern in _SHAPES:
            if pattern.search(line):
                findings.setdefault((number, name), SecretFinding(name, number))
        for match in _ASSIGNMENT.finditer(line):
            if looks_like_credential(match.group(2)):
                name = f"{match.group(1).lower()}-assignment"
                findings.setdefault((number, name), SecretFinding(name, number))
    return sorted(findings.values(), key=lambda finding: (finding.line, finding.pattern))
