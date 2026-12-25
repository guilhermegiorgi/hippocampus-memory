"""The title of a workstream: the plain name of an area or project.

The base's convention (``workstream-title-convention``, decided by the owner on
2026-12-08) says the title of a workstream is the plain name of the area or the
project, short, without a date and in Portuguese. A cut in time, a sub-project
or a subject goes in a child workstream titled ``Área: assunto``. Names of
products and brands and established acronyms are exceptions.

The check is a warning, never a rejection: a title that breaks it is still
written, and the lint and the answer of the write say what to fix.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from .validation import Issue

#: Issue code of the rule, the same in the lint and in the answer of a write.
CODE = "workstream-title"

#: The note that holds the convention, named in every message.
CONVENTION = "workstream-title-convention"

#: Longest title, in characters.
MAX_LENGTH = 60

#: Most words inside a pair of parentheses.
MAX_PAREN_WORDS = 3

#: English words that give away a title written as an English phrase or task.
ENGLISH_WORDS = frozenset(
    {
        "the", "for", "of", "and", "with", "to", "in", "on", "a", "an",
        "class", "classes", "build", "keep", "launch", "formerly",
    }
)  # fmt: skip

#: Acronyms a title may carry as they are. A base adds the names of its own
#: products and brands in the ``title_exceptions`` field of its index.
DEFAULT_EXCEPTIONS = ("RAG", "MVP", "IA", "Pix")

#: Field of the index where a base lists more exceptions.
EXCEPTIONS_FIELD = "title_exceptions"

_ISO_DATE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b")
_DAY_MONTH = re.compile(r"\b\d{1,2}/\d{1,2}\b")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_PARENS = re.compile(r"\(([^()]*)\)")
#: A word: letters and digits, with inner hyphens or apostrophes ("agente-acme").
_WORD = re.compile(r"[^\W_]+(?:[-'’][^\W_]+)*")


def exceptions_from(index_frontmatter: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Return the default exceptions plus those the index lists in ``title_exceptions``."""
    extra = (index_frontmatter or {}).get(EXCEPTIONS_FIELD)
    if isinstance(extra, str):
        extra = [extra]
    added = (
        [str(item).strip() for item in extra if str(item).strip()]
        if isinstance(extra, (list, tuple))
        else []
    )
    return (*DEFAULT_EXCEPTIONS, *added)


def _fold(text: str) -> str:
    """Lowercase ``text`` without accents, so that comparisons ignore both."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def _without_exceptions(title: str, exceptions: Iterable[str]) -> str:
    """Remove from ``title`` every exception it carries, longest first."""
    folded = _fold(title)
    for name in sorted({_fold(item) for item in exceptions if item}, key=len, reverse=True):
        folded = re.sub(rf"(?<![^\W_]){re.escape(name)}(?![^\W_])", " ", folded)
    return folded


def title_problems(title: str, exceptions: Iterable[str] = DEFAULT_EXCEPTIONS) -> list[str]:
    """Return what is wrong with ``title`` as the title of a workstream, in plain words."""
    title = (title or "").strip()
    problems: list[str] = []
    if _ISO_DATE.search(title) or _DAY_MONTH.search(title) or _YEAR.search(title):
        problems.append("it carries a date or a year")
    if len(title) > MAX_LENGTH:
        problems.append(f"it has {len(title)} characters, above {MAX_LENGTH}")
    for inside in _PARENS.findall(title):
        count = len(_WORD.findall(inside))
        if count > MAX_PAREN_WORDS:
            problems.append(f"it has parentheses with {count} words, above {MAX_PAREN_WORDS}")
            break
    words = [
        word for word in _WORD.findall(_without_exceptions(title, exceptions))
        if not word.isdigit()
    ]  # fmt: skip
    english = [word for word in words if word in ENGLISH_WORDS]
    if words and len(english) * 2 > len(words):
        problems.append(f"most of its words are English ({', '.join(english)})")
    return problems


def title_issues(
    title: str, path: str = "", exceptions: Iterable[str] = DEFAULT_EXCEPTIONS
) -> list[Issue]:
    """Return one ``workstream-title`` issue when ``title`` breaks the convention."""
    problems = title_problems(title, exceptions)
    if not problems:
        return []
    return [
        Issue(
            CODE,
            f"the workstream title {title!r} breaks the convention: {'; '.join(problems)}."
            " A workstream takes the plain name of the area or project, short, without a"
            " date and in Portuguese; a cut or subject goes in a child titled"
            f' "Área: assunto". See [[{CONVENTION}]]',
            None,
            path,
            "warning",
        )
    ]


__all__ = [
    "CODE",
    "CONVENTION",
    "DEFAULT_EXCEPTIONS",
    "ENGLISH_WORDS",
    "EXCEPTIONS_FIELD",
    "MAX_LENGTH",
    "MAX_PAREN_WORDS",
    "exceptions_from",
    "title_issues",
    "title_problems",
]
