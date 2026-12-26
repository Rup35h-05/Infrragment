"""
doc_signatures.py
------------------
A small, editable registry of document types. For each type we keep:
  - first_page_patterns: regexes that strongly indicate "this page opens
    a document of this type" (mirrors the article's "First Page Classes")
  - one_title_per_document: optional; True when every titled page is a new
    document (two W-2s for the same year are two W-2s, not one long one)
  - form_number: optional; small print that only the form's own front page
    carries, for scans whose title is smudged. No sentence test is applied.
  - title_near_top: optional; True to look for the title only in the top lines
  - mention_pattern: optional; any way a sentence may name this type, if wider
    than its titles
  - instance_key_pattern: a regex used to tell apart multiple instances of
    the *same* document type sitting back-to-back in the file (e.g. three
    years of Form 1040 -- the instance key is the tax year). This directly
    targets the "logical pagination" requirement in the InfrX brief: same
    type, different instance, must not be merged into one block.

This is intentionally a plain Python dict, not a trained model -- it's the
zero-labeled-data path. `page_classifier.TrainableClassifier` is the
alternative path for when real labeled samples (like the article's 300+
samples per class) are available.

A generic "Page X of Y" footer pattern is also defined here; it is the
single strongest, domain-independent signal for first/continuation/last
page roles and is checked before any type-specific signature.
"""
from __future__ import annotations

import re

PAGE_OF_PATTERN = re.compile(r"page\s+(\d+)\s+of\s+(\d+)", re.IGNORECASE)

DOC_TYPES: dict[str, dict] = {
    "Loan_Application": {
        "first_page_patterns": [
            re.compile(r"uniform\s+residential\s+loan\s+application", re.I),
            re.compile(r"loan\s+application\s+summary", re.I),
        ],
        "instance_key_pattern": None,
    },
    "Form_4506-T": {
        "one_title_per_document": True,
        "form_number": re.compile(r"\bOMB\s+No\.?\s*1545-1872\b", re.I),
        "first_page_patterns": [
            re.compile(r"form\s+4506-?t", re.I),
            re.compile(r"request\s+for\s+transcript\s+of\s+tax\s+return", re.I),
        ],
        "instance_key_pattern": None,
    },
    "Form_1040": {
        # Schedules share this number, so it must follow the return's own title.
        "form_number": re.compile(r"income\s+tax\s+return.{0,20}\bOMB\s+No\.?\s*1545-0074\b", re.I),
        "first_page_patterns": [
            # Not "(Form 1040)", which is how its schedules are headed.
            re.compile(r"(?<![(\[{])form\s+1040\b", re.I),
            # OCR sometimes drops the "U." onto another line or breaks up "Individual".
            re.compile(r"(?:u\.?s\.?|\bs\.)\s+ind\w*(?:\s+\w+)?\s+income\s+tax\s+return", re.I),
        ],
        "instance_key_pattern": re.compile(
            # "Tax Year: 2021", or the real form's "Jan. 1-Dec. 31, 2026"
            r"(?:tax\s+year[:\s]+|jan\w*\.?\s*1\W+dec\w*\.?\s*31,?\s*)(\d{4})", re.I),
    },
    "Form_1040_Schedule": {
        # Schedules are headed "SCHEDULE C (Form 1040)", often over two lines.
        "first_page_patterns": [re.compile(r"(?:^|\bschedule\s+\w{1,3}\b.{0,60}?)\W*[(\[{]form\s+1040\b", re.I)],
        "title_near_top": True,
        "instance_key_pattern": re.compile(r"\bschedule\s+([a-z0-9]{1,3})\b", re.I),
    },
    "W-2": {
        "one_title_per_document": True,
        # Forms W-2c and W-3 share these numbers; they would be called W-2s too.
        "form_number": re.compile(r"\bOMB\s+No\.?\s*1545-00(?:08|29)\b", re.I),
        "first_page_patterns": [
            # The year often sits inside the title, pushing "Statement" onto the
            # next line. The "Corrected" one is Form W-2c, usually only mentioned.
            re.compile(r"(?<!corrected )wage\s+and\s+tax(?:\s+statement\b|\W*$"
                       r"|\b.{0,24}department\s+of\s+the\s+treasury)", re.I),
            re.compile(r"\bform\s+w-?2\b(?:\s+wage\s+and\b)?", re.I),
        ],
        "mention_pattern": re.compile(r"\bw-?2c?\b", re.I),
        "instance_key_pattern": re.compile(r"tax\s+year[:\s]+(\d{4})", re.I),
    },
    "Pay_Stub": {
        "first_page_patterns": [
            re.compile(r"earnings\s+statement", re.I),
            re.compile(r"pay\s*stub", re.I),
        ],
        "instance_key_pattern": re.compile(r"pay\s+period[:\s]+([0-9/\-]+)", re.I),
    },
    "Bank_Statement": {
        "first_page_patterns": [
            re.compile(r"account\s+statement", re.I),
            re.compile(r"statement\s+period", re.I),
        ],
        "instance_key_pattern": re.compile(r"statement\s+period[:\s]+([a-z0-9 ,/\-]+)", re.I),
    },
    "Borrower_Letter": {
        "one_title_per_document": True,
        # Unstructured free text -- no reliable title signature. Falls
        # back to the embedding-similarity boundary detector instead.
        "first_page_patterns": [
            re.compile(r"dear\s+(mr|mrs|ms|borrower)", re.I),
        ],
        "instance_key_pattern": None,
    },
}


# Words that show a line is a sentence *about* a form, not the form's title.
_PROSE = re.compile(
    r"\b(i|my|me|we|our|you|your|their|his|her|is|are|was|were|be|has|have|had|will|"
    r"please|send|see|keep|attach|attached|enclosed|copy|copies|recent|reported|as|that|this)\b",
    re.I,
)
_LEADS_INTO_MENTION = re.compile(r"\b(the|a|an|of|on|to|for|from|in|with|and|or)\W*$", re.I)
_REFERENCE_LINE = re.compile(r"\s*(re|subject|cc|encl\w*|attach\w*)\s*[:.]", re.I)
_WORDS_JUDGED_AFTER_TITLE = 5
_TOP_LINES = 4
_MAX_WORDS_BEFORE_TITLE = 5  # room for a company name, e.g. "Bank of America"


def _is_title_line(line: str, match: re.Match, opens_with_greeting: bool) -> bool:
    before, after = line[: match.start()], line[match.end():]
    if opens_with_greeting:  # "Dear Mr. ..." is followed by a sentence by nature
        return not before.strip()
    if _REFERENCE_LINE.match(line) or _LEADS_INTO_MENTION.search(before):
        return False
    # Real forms run small print on after the title ("... Tax Return 2026 OMB
    # No. 1545-0074 Do not write in this space."), so judge the words near it.
    near = " ".join(after.split()[:_WORDS_JUDGED_AFTER_TITLE])
    if len(before.split()) > _MAX_WORDS_BEFORE_TITLE or _PROSE.search(before + " " + near):
        return False
    if after.strip() and _LEADS_INTO_MENTION.search(after):  # "... Tax Statement, with the SSA to"
        return False
    if line.rstrip().endswith((".", ";")):
        # Allow a stray scanned mark before it; reject "Form 1040." and "Form 1040 as ..."
        return len(before.strip()) <= 2 and bool(re.match(r"\s+[^a-z\s.,;]\S*\s+\S", after))
    return True


def match_doc_type(text: str) -> str | None:
    """Return the type whose title appears first on the page, else None.

    A form's name only counts when its line reads like a title, so a letter
    saying "I have attached my Form 1040" is not mistaken for a tax return.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        for doc_type, cfg in DOC_TYPES.items():
            if cfg.get("title_near_top") and i >= _TOP_LINES:
                continue
            if "form_number" in cfg and cfg["form_number"].search(line):
                return doc_type
            for pattern in cfg["first_page_patterns"]:
                m = pattern.search(line)
                if m and _is_title_line(line, m, doc_type == "Borrower_Letter"):
                    return doc_type
    return None


def mentions(doc_type: str, text: str) -> int:
    """How often the page names this document type, in a title or a sentence."""
    cfg = DOC_TYPES.get(doc_type, {})
    patterns = [cfg["mention_pattern"]] if "mention_pattern" in cfg else cfg.get("first_page_patterns", [])
    return sum(len(p.findall(text)) for p in patterns)


def page_label(text: str) -> int | None:
    """N from a "Page N" (no total) that starts or ends a line at the top or
    bottom, or has a line to itself (OCR can read a corner of the page last)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for line in lines[:3] + lines[-2:]:
        m = re.match(r"page\s+(\d{1,3})(?!\d|\s+of\b)", line, re.I) or re.search(
            r"(?<!see )(?<!on )(?<!to )\bpage\s+(\d{1,3})$", line, re.I)
        if m:
            return int(m[1])
    alone = [m for ln in lines if (m := re.fullmatch(r"page\s+(\d{1,3})", ln, re.I))]
    if len(alone) == 1:
        return int(alone[0][1])
    # "Form 4506-T (Rev. 9-2015)" or "Form 1040 (2021)" as the very first line
    # heads an inner page, even if its "Page 2" was lost in scanning.
    if lines and re.match(r"form\s+[\w-]+\s*\((?:rev\b|\d{4}\))", lines[0], re.I):
        return 2
    return None


def page_numbers(text: str) -> list[tuple[int, int]]:
    """Every believable (X, Y) from "Page X of Y" on the page, in reading order."""
    found = []
    for m in PAGE_OF_PATTERN.finditer(text):
        cur, total = int(m.group(1)), int(m.group(2))
        if 1 <= cur <= total and not re.search(r"\b(see|on|to|from|in)\s+$", text[: m.start()], re.I):
            found.append((cur, total))
    return found


def extract_instance_key(doc_type: str, text: str) -> str | None:
    cfg = DOC_TYPES.get(doc_type, {})
    pattern = cfg.get("instance_key_pattern")
    if not pattern:
        return None
    m = pattern.search(text)
    return m.group(1).strip() if m else None
