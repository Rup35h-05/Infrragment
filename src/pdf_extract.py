"""
pdf_extract.py
--------------
Step 1-2 of the pipeline (mirrors the article's "Package -> OCR -> Text" stage):
turn a multi-page PDF into one text blob per page.

Most pages in a born-digital PDF already have a selectable text layer, so we
use it directly (fast, free, no model needed). When a page has no text layer
(a scanned image, the case the original article is built around) we fall
back to Tesseract OCR for that page only -- this keeps the common case cheap
and only pays the OCR cost where it's actually required, which matters at
2,000-page scale.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pdfplumber
from PIL import ImageFilter

from .doc_signatures import PAGE_OF_PATTERN

logger = logging.getLogger(__name__)

# A page with fewer than this many alphanumeric characters is treated as
# "no usable text layer" and routed to OCR.
MIN_TEXT_CHARS = 20

# A page counts as blank only if less than this share of it is darker than the
# paper. One short line of text covers about 0.0012, so even a lone signature
# that OCR couldn't read is NOT blank. A "Page X of Y" stamp covers about 0.0008.
MAX_BLANK_INK = 0.0002
MAX_STAMPED_BLANK_INK = 0.0012

# About twice a letter page at 200 dpi.
MAX_PAGE_PIXELS = 8_000_000


@dataclass
class PageText:
    page_number: int  # 1-indexed
    text: str
    source: str  # "text_layer" or "ocr"
    is_blank: bool = False


def _resolution(page, wanted: int) -> int:
    """`wanted` dpi, or less for a huge page, so that one page can't use up all memory."""
    square_inches = float(page.width) * float(page.height) / 72**2
    return max(1, min(wanted, int((MAX_PAGE_PIXELS / square_inches) ** 0.5)))


def _ocr_page(page) -> str:
    """OCR a single pdfplumber page. Returns '' if OCR is unavailable."""
    try:
        import pytesseract

        image = page.to_image(resolution=_resolution(page, 200)).original
        return pytesseract.image_to_string(image)
    except Exception as exc:  # pragma: no cover - environment dependent
        logger.warning("OCR fallback failed on page %s: %s", page.page_number, exc)
        return ""


def _looks_blank(page, max_ink: float) -> bool:
    """True if the rendered page has next to nothing on it."""
    try:
        image = page.to_image(resolution=_resolution(page, 72)).original.convert("L")
        # Blur away scanner grain; pen and print strokes survive it.
        image = np.asarray(image.filter(ImageFilter.GaussianBlur(1.5)), dtype=float)
    except Exception as exc:  # pragma: no cover - environment dependent
        logger.warning("Could not render page %s: %s", page.page_number, exc)
        return False
    return float((image < np.median(image) - 18).mean()) < max_ink


def extract_pages(pdf_path: str, use_ocr_fallback: bool = True) -> list[PageText]:
    """Extract per-page text from a PDF.

    Parameters
    ----------
    pdf_path: path to the input PDF (a whole "loan package").
    use_ocr_fallback: if True, pages with no usable text layer are OCR'd.

    Returns
    -------
    A list of PageText, one per page, in page order.
    """
    pages: list[PageText] = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            source = "text_layer"
            usable_chars = sum(c.isalnum() for c in text)
            if usable_chars < MIN_TEXT_CHARS and use_ocr_fallback:
                ocr_text = _ocr_page(page)
                if len(ocr_text.strip()) > len(text.strip()):
                    text, source = ocr_text, "ocr"
            # Ignore a page stamp: a blank sheet is still blank with one on it.
            words, stamped = PAGE_OF_PATTERN.subn("", text)
            is_blank = sum(c.isalnum() for c in words) < 3 and _looks_blank(
                page, MAX_STAMPED_BLANK_INK if stamped else MAX_BLANK_INK)
            pages.append(PageText(page_number=i, text=text, source=source, is_blank=is_blank))
            page.close()  # frees what pdfplumber keeps about the page
    return pages
