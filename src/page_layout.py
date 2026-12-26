"""
page_layout.py
--------------
Two clues that a page continues the one before it, for documents with no
known title and no "Page X of Y" (articles, reports, contracts):

  - a running header: the same line(s) at the top of page after page
  - printed page numbers that count up: 197, 198, 199 ...

Neither is proof alone. A letterhead tops many separate letters, and a fax
machine numbers a whole bundle. `PageLinks` weighs them together.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

HEADER_LINES = 3
MIN_HEADER_LETTERS = 8
WHOLE_FILE_SHARE = 0.8

_BARE_NUMBER = re.compile(r"\W*(?:page|pg\.?|p\.)?\s*(\d{1,4})\W*", re.I)
_NUMBER_BESIDE_HEADER = re.compile(r"(\d{1,4})\s+\D.{5,}|.{5,}\D\s(\d{1,4})")


def header_lines(text: str) -> list[str]:
    """The top lines, without digits or punctuation so page numbers don't matter."""
    lines = (" ".join(re.findall(r"[^\W\d_]+", ln.casefold())) for ln in text.splitlines())
    lines = [ln for ln in lines if ln][:HEADER_LINES]
    return lines if lines and len(lines[0]) >= MIN_HEADER_LETTERS else []


def printed_numbers(text: str) -> set[int]:
    """Numbers at the very top or bottom of the page that could be its page number."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    found = set()
    for ln in lines[:2] + lines[-2:]:
        if m := _BARE_NUMBER.fullmatch(ln):
            found.add(int(m[1]))
    for ln in lines[:1]:
        if m := _NUMBER_BESIDE_HEADER.fullmatch(ln):
            found.add(int(m[1] or m[2]))
    return found


class PageLinks:
    """How pages of one file relate. Page arguments are 0-based positions."""

    def __init__(self, texts: list[str], solid: list[int], title_starts: set[int]):
        """`solid` lists the non-blank pages; `title_starts` those opening a known type."""
        self._headers = {i: header_lines(texts[i]) for i in solid}
        self._numbers = {i: printed_numbers(texts[i]) for i in solid}
        self._before = dict(zip(solid[1:], solid))
        self._after = dict(zip(solid, solid[1:]))

        counted = [i for i in solid[1:] if self.counts_up(i)]
        self._numbers_span_file = len(solid) >= 3 and len(counted) + 1 >= WHOLE_FILE_SHARE * len(solid)
        # Known documents starting mid-count mean a stamp on the whole bundle.
        self._numbers_are_stamp = sum(i in title_starts for i in counted) >= 2
        self._headers_are_stamp = sum(
            self.shared_header(i, self._before[i]) > 0 for i in title_starts if i in self._before
        ) >= 2

    def shared_header(self, a: int, b: int) -> int:
        """How many lines, from the top, two pages have in common."""
        same = 0
        for x, y in zip(self._headers[a], self._headers[b]):
            if x != y and SequenceMatcher(None, x, y).ratio() < 0.85:
                break
            same += 1
        return same

    def counts_up(self, i: int) -> bool:
        prev = self._before[i]
        steps = {1, i - prev}  # a blank page between may or may not be counted
        return any(n - step in self._numbers[prev] for n in self._numbers[i] for step in steps)

    def continues(self, i: int, doc_pages: list[int]) -> tuple[str, str]:
        """Does page i continue the document made of `doc_pages`?

        Returns ("yes" | "maybe" | "changed" | "", note). "changed" means the
        header kept its first line but not the rest, as when one article in a
        journal gives way to the next.
        """
        prev = doc_pages[-1]
        shared = 0 if self._headers_are_stamp else self.shared_header(i, prev)
        recent = doc_pages[-3:]
        usual = [self.shared_header(a, b) for a, b in zip(recent, recent[1:])]
        if shared and usual and shared < min(usual):
            return "changed", f"page header changes at page {i + 1}"

        counts_up = not self._numbers_are_stamp and self.counts_up(i)
        if not shared and not self._headers_are_stamp:
            # Books put different headers on left and right pages.
            if len(doc_pages) > 1:
                facing = self.shared_header(i, doc_pages[-2])
            else:
                nxt = self._after.get(i)
                facing = self.shared_header(prev, nxt) if nxt and self.counts_up(nxt) else 0
            if counts_up and facing:
                return "yes", ""
        if shared and counts_up:
            return "yes", ""
        if shared and not (self._numbers[i] and self._numbers[prev]):
            return "maybe", "joined only because the page header repeats"
        position = i - doc_pages[0] + 1
        if counts_up and position in self._numbers[i] and not self._numbers_span_file:
            return "yes", ""  # numbered 1, 2, 3 from its own first page
        return "", ""
