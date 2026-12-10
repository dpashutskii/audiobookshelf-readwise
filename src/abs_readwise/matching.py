"""Find an Audiobookshelf book in the Readwise library.

Order: a manual link, then ISBN, then ASIN, then title and author. Each step stops at one hit; more
than one hit stops the search and returns them as candidates, because guessing could put listening
on the wrong book."""

import re
import unicodedata

from .models import AbsSession, ReadwiseBook

_TRAILING_GROUP = re.compile(r"\s*[(\[][^()\[\]]*[)\]]\s*$")
_NON_ALNUM = re.compile(r"[\W_]+")  # Unicode-aware: Cyrillic, Greek, Japanese titles keep their letters
_ARTICLES = ("the ", "a ", "an ")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("&", " and ")
    return _NON_ALNUM.sub(" ", text).strip()


def normalise_title(title: str) -> str:
    # NFKC first, so full-width brackets and colons (（ ） ：) cut like ASCII ones
    text = unicodedata.normalize("NFKC", title).casefold().strip()
    while True:
        stripped = _TRAILING_GROUP.sub("", text)
        if stripped == text:
            break
        text = stripped
    text = _plain(text.split(":", 1)[0])
    for article in _ARTICLES:
        if text.startswith(article):
            return text[len(article):]
    return text


def surnames(author: str) -> set[str]:
    result = set()
    for group in author.split(";"):
        parts = [p.strip() for p in group.split(",") if p.strip()]
        if len(parts) == 2 and len(parts[1].split()) == 1:
            parts = [parts[0]]  # "Last, First"
        for part in parts:
            words = _plain(part).split()
            if words:
                result.add(words[-1])
    return result


def normalise_id(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"[\s-]", "", value).upper()
    return cleaned or None


def find_book(session: AbsSession, library: list[ReadwiseBook],
              links: dict[str, int]) -> tuple[int | None, str | None, list[ReadwiseBook]]:
    if session.item_id in links:
        linked = links[session.item_id]
        return (linked, "link", []) if any(b.id == linked for b in library) else (None, None, [])

    for field in ("isbn", "asin"):
        wanted = normalise_id(getattr(session, field))
        if wanted:
            hits = [b for b in library if normalise_id(getattr(b, field)) == wanted]
            if hits:
                return (hits[0].id, field, []) if len(hits) == 1 else (None, None, hits)

    title = normalise_title(session.title)
    if title:
        wanted_names = set().union(*(surnames(a) for a in session.authors)) if session.authors else set()
        hits = [
            b for b in library
            if normalise_title(b.title) == title and (not wanted_names or wanted_names & surnames(b.author))
        ]
        if hits:
            return (hits[0].id, "title", []) if len(hits) == 1 else (None, None, hits)
    return None, None, []
