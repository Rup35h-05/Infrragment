"""
table_extractor.py
--------------------
Extracts structured tables from a page range of a PDF.

Strategy (two-pass):
  1. pdfplumber  — fast, text-layer aware; works great on born-digital PDFs.
  2. camelot-py  — lattice mode (ghostscript-backed); used as a fallback ONLY
     when pdfplumber finds no tables in a given range. camelot excels at
     image-rendered tables with visible grid lines.

Each table is returned on its own. Only a table that carries on over a page
break is joined up again (see `_continues`).

This means we never pay the camelot overhead when pdfplumber already succeeds,
which keeps the common case cheap.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import pdfplumber

logger = logging.getLogger(__name__)

TABULAR_DOC_TYPES = {"Bank_Statement", "Pay_Stub"}


# How far (in points) a column may shift between pages and still be the same one.
COLUMN_TOLERANCE = 4.0


@dataclass
class Table:
    rows: list[list[str]]
    start_page: int
    end_page: int
    columns: list[float]  # x position of each column's left edge
    note: str | None = None  # why two pages were joined, when that was a guess


# ---------------------------------------------------------------------------
# Joining tables across pages
# ---------------------------------------------------------------------------

def _clean(rows) -> list[list[str]]:
    rows = [["" if c is None else str(c).strip() for c in row] for row in rows]
    return [row for row in rows if any(row)]


def _looks_like_headings(row: list[str]) -> bool:
    return not any(ch.isdigit() for cell in row for ch in cell)


def _same_columns(a: list[float], b: list[float]) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= COLUMN_TOLERANCE for x, y in zip(a, b))


def _continues(previous: Table, table: Table) -> bool:
    """Is `table`, the first on its page, the rest of the last table of the page before?"""
    if table.start_page != previous.end_page + 1:
        return False
    if table.rows[0] == previous.rows[0]:
        return True
    return _same_columns(previous.columns, table.columns) and not _looks_like_headings(table.rows[0])


def _join(tables: list[Table]) -> list[Table]:
    """Join tables that run over a page break; keep all others apart. Expects page order."""
    joined: list[Table] = []
    last_page = None
    for table in tables:
        first_on_page = table.start_page != last_page
        last_page = table.start_page
        if joined and first_on_page and _continues(joined[-1], table):
            previous = joined[-1]
            if table.rows[0] == previous.rows[0]:
                previous.rows.extend(table.rows[1:])
            else:
                previous.rows.extend(table.rows)
                previous.note = "Joined across pages because the columns line up; the headings were not repeated."
            previous.end_page = table.end_page
        else:
            joined.append(table)
    return joined


# ---------------------------------------------------------------------------
# pdfplumber pass
# ---------------------------------------------------------------------------

def _extract_via_pdfplumber(pdf_path: str, start_page: int, end_page: int) -> list[Table]:
    found: list[Table] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_no in range(start_page, end_page + 1):
            tables = pdf.pages[page_no - 1].find_tables()
            for t in sorted(tables, key=lambda t: (t.bbox[1], t.bbox[0])):
                rows = _clean(t.extract())
                if rows:
                    columns = sorted({round(cell[0], 1) for cell in t.cells})
                    found.append(Table(rows, page_no, page_no, columns))
    return found


# ---------------------------------------------------------------------------
# camelot fallback pass
# ---------------------------------------------------------------------------

def _extract_via_camelot(pdf_path: str, start_page: int, end_page: int) -> list[Table]:
    """
    Fallback: use camelot-py when pdfplumber finds nothing.
    Returns [] if camelot is not installed or finds no tables.
    """
    try:
        import camelot  # type: ignore
    except ImportError:
        logger.debug("camelot-py not installed; skipping camelot fallback.")
        return []

    page_range = f"{start_page}-{end_page}"
    try:
        # Try lattice first (grid lines), then stream (whitespace-based)
        for flavor in ("lattice", "stream"):
            found = []
            for t in camelot.read_pdf(pdf_path, pages=page_range, flavor=flavor):
                rows = _clean(t.df.values.tolist())
                if rows:
                    found.append(Table(rows, int(t.page), int(t.page), [float(c[0]) for c in t.cols]))
            if found:
                return sorted(found, key=lambda t: t.start_page)
    except Exception as exc:
        logger.warning("camelot extraction failed for pages %s: %s", page_range, exc)
    return []


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_tables_for_range(pdf_path: str, start_page: int, end_page: int) -> list[Table]:
    """
    Return every table in the given 1-indexed page range, in page order.

    Tries pdfplumber first; falls back to camelot only if pdfplumber finds nothing.
    """
    found = _extract_via_pdfplumber(pdf_path, start_page, end_page)
    if not found:
        found = _extract_via_camelot(pdf_path, start_page, end_page)
    return _join(found)
