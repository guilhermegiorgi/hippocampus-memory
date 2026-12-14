"""How the words of a text are compared: folded, and reduced to their stem.

``decisão``, ``decisões`` and ``decisao`` are one word to a reader, and should be
one word to a search. Folding drops accents and case; the stem drops the common
endings of Portuguese, with a few of English, so that plural and singular, and
the forms of a verb, meet. It is a light stemmer on purpose: it only has to
make the forms of one word meet, and a stem that cut too much would make
different words meet instead, so a stem is never shorter than
:data:`MIN_STEM` letters.
"""

from __future__ import annotations

import re
import unicodedata

#: Shortest stem kept. A word whose stem would be shorter is compared whole.
MIN_STEM = 4

#: Endings removed to find a stem, tried longest first, on folded words.
_ENDINGS = tuple(
    sorted(
        (
            "amentos imentos amento imento mente acoes icoes acao icao coes cao"
            " oes aes ao ais eis ores ados adas idos idas ado ada ido ida"
            " ando endo indo aram eram iram ava avam ou iu eu am em"
            " ar er ir as es os is a e o s ing ed"
        ).split(),
        key=len,
        reverse=True,
    )
)

WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
def fold(text: str) -> str:
    """Return ``text`` in lower case and without accents."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def stem(word: str) -> str:
    """Return the stem of one word, folded: the part its forms share."""
    folded = fold(word)
    for ending in _ENDINGS:
        if folded.endswith(ending) and len(folded) - len(ending) >= MIN_STEM:
            return folded[: -len(ending)]
    return folded


def stems_of(text: str) -> list[str]:
    """Return the stems of the words of ``text``, without repeats, in order."""
    seen: dict[str, None] = {}
    for word in WORD_RE.findall(text):
        seen.setdefault(stem(word), None)
    return list(seen)
