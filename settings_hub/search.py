"""Search over pages and their rows. No GTK.

Case-insensitive, treats the Russian "yo" as "ye", and also tries the query as if it had been
typed in the wrong keyboard layout (QWERTY <-> the Russian JCUKEN), so "cjy"
finds the same as the Russian word for "sleep" typed with the Russian layout.

When nothing matches that way, a second, loose pass looks again (_loose_score):
"how to", "turn on" and the like are dropped, word endings do not count, and the
words may be spread over a row and its page ("wifi password"). It never changes what
an exact query finds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import registry, strings

_EN_TO_RU = str.maketrans(
    strings.LAYOUT_EN + strings.LAYOUT_EN_SHIFTED, strings.LAYOUT_RU + strings.LAYOUT_RU_SHIFTED
)
_RU_TO_EN = str.maketrans(strings.LAYOUT_RU, strings.LAYOUT_EN)


def normalize(text: str) -> str:
    return " ".join(text.casefold().replace(strings.YO, strings.YE).split())


def to_russian_layout(text: str) -> str:
    """What the keys would have typed with the Russian layout on."""
    return text.casefold().translate(_EN_TO_RU)


def to_english_layout(text: str) -> str:
    """What the keys would have typed with the US layout on."""
    return text.casefold().translate(_RU_TO_EN)


@dataclass(frozen=True)
class Result:
    page_id: str
    row_id: str | None
    score: int
    title: str
    row_title: str | None = None


@dataclass(frozen=True)
class _Entry:
    page_id: str
    row_id: str | None
    title: str  # normalised label of the page or row
    keywords: tuple[str, ...]  # normalised
    order: int
    about: tuple[str, ...] = ()  # words of the line under a page's title, normalised


STEM_MIN = 4  # a longer word is not cut shorter than this; one this long loses a letter
LOOSE_MIN_WORD = 3
ABOUT_MIN_WORD = 4  # "how", "what", "and" in a page's description match nothing


def _build_index() -> list[_Entry]:
    entries = []
    for order, page in enumerate(registry.PAGES):
        # The line under the page's title counts too ("cursor" finds Appearance),
        # its real words only, and below a row's own label (see _score).
        words = re.findall(r"[\w-]+", strings.PAGE_ABOUT.get(page.id, ""))
        about = tuple(normalize(w) for w in words if len(w) >= ABOUT_MIN_WORD)
        entries.append(_Entry(
            page.id, None, normalize(registry.title(page.id)),
            tuple(normalize(k) for k in registry.keywords(page.id)), order, about,
        ))
        for row_id, (label, words) in registry.rows(page.id).items():
            entries.append(_Entry(
                page.id, row_id, normalize(label),
                tuple(normalize(k) for k in words), order,
            ))
    return entries


def _score(entry: _Entry, query: str) -> int:
    """0 means no match. Every query word must match somewhere in the entry."""
    words = query.split()
    if not words:
        return 0
    title_words = entry.title.split()
    keyword_words = [w for k in entry.keywords for w in k.split()]
    haystack = " ".join((entry.title, *entry.keywords))
    total = 0
    page = entry.row_id is None
    for word in words:
        if any(w.startswith(word) for w in title_words):
            # A row's label usually starts with the very word the person typed
            # (a long row label that starts with the typed word); its page must still come first.
            total += 80 if page else 70
        elif any(w.startswith(word) for w in keyword_words):
            total += 60
        elif len(word) >= ABOUT_MIN_WORD - 1 and any(w.startswith(word) for w in entry.about):
            total += 30  # with the page bonus still below a row that starts with the word
        elif word in haystack:
            total += 40
        else:
            return 0
    score = total // len(words)
    if entry.title.startswith(query):
        score += 20
    if page:
        score += 25  # a page outranks one of its rows
    else:
        score -= 10
    return score


def _stem(word: str) -> str:
    if len(word) == STEM_MIN and word[-1] in strings.SEARCH_ENDINGS:
        return word[:-1]
    while len(word) > STEM_MIN and word[-1] in strings.SEARCH_ENDINGS:
        word = word[:-1]
    return word


def _loose_words(query: str) -> list[str]:
    """The query's telling words, without their endings."""
    words = (w.strip(".-") for w in re.findall(r"[\w.-]+", query))
    return [_stem(w) for w in words
            if len(w) >= LOOSE_MIN_WORD and w not in strings.SEARCH_FILLER]


def _loose_score(entry: _Entry, page: _Entry, stems: list[str]) -> int:
    """0 means no match. A row may borrow words from its page, but needs one of its own."""
    def points(e: _Entry, stem: str) -> int:
        if any(w.startswith(stem) for w in e.title.split()):
            return 30
        if any(w.startswith(stem) for k in e.keywords for w in k.split()):
            return 25
        return 15 if any(w.startswith(stem) for w in e.about) else 0

    own = [points(entry, s) for s in stems]
    if not any(own):
        return 0
    total = 0
    for stem, mine in zip(stems, own, strict=True):
        got = mine or (points(page, stem) // 2 if entry is not page else 0)
        if not got:
            return 0
        total += got
    return max(1, total // len(stems) + (5 if entry is page else 0))


class Index:
    def __init__(self) -> None:
        self._entries = _build_index()
        self._pages = {e.page_id: e for e in self._entries if e.row_id is None}

    def search(self, text: str, limit: int = 20) -> list[Result]:
        raw = text.strip()
        if not raw:
            return []
        variants = [(normalize(raw), 0)]
        for converted in (to_russian_layout(raw), to_english_layout(raw)):
            norm = normalize(converted)
            if norm and norm not in (v for v, _ in variants):
                variants.append((norm, 1))  # small penalty: the layout was a guess
        best = self._best(variants, _score)
        if not best:
            loose = [(words, penalty) for query, penalty in variants
                     if (words := _loose_words(query))]
            best = self._best(loose, lambda entry, words: _loose_score(
                entry, self._pages[entry.page_id], words))
        ranked = sorted(best.values(), key=lambda se: (-se[0], se[1].order, se[1].row_id or ""))
        results = []
        for score, entry in ranked[:limit]:
            row_title = registry.rows(entry.page_id)[entry.row_id][0] if entry.row_id else None
            results.append(Result(
                entry.page_id, entry.row_id, score, registry.title(entry.page_id), row_title,
            ))
        return results

    def _best(self, variants, score_of) -> dict[tuple[str, str | None], tuple[int, _Entry]]:
        best: dict[tuple[str, str | None], tuple[int, _Entry]] = {}
        for query, penalty in variants:
            for entry in self._entries:
                score = score_of(entry, query)
                if score <= 0:
                    continue
                score -= penalty
                key = (entry.page_id, entry.row_id)
                if key not in best or best[key][0] < score:
                    best[key] = (score, entry)
        return best


_default: Index | None = None


def search(text: str, limit: int = 20) -> list[Result]:
    global _default
    if _default is None:
        _default = Index()
    return _default.search(text, limit)
