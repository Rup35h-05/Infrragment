"""
filled_forms.py
---------------
The same bundles as real_files.py, with the IRS forms filled in as typed and
printed copies. Every person, employer, number and amount is made up: Social
Security numbers start 000 and employer numbers 00, which are never issued.

    python benchmark/filled_forms.py

Most fields have no label, so what goes in each is chosen from its size and
place. Amounts therefore don't add up and some boxes hold an odd value; this
tests page splitting, not whether a return makes sense.
"""
import io
import random

import real_files as rf
from pypdf import PdfReader
from reportlab.pdfgen import canvas

PEOPLE = [("Jordan A", "Example", "000-12-3456", "12 Birch Street", "Springfield", "IL", "62701"),
          ("Casey B", "Sample", "000-65-4321", "480 Harbor Road Apt 5", "Portland", "ME", "04101")]
EMPLOYERS = ["Northwind Supply Co", "Fabrikam Freight LLC", "Contoso Clinic"]
JOBS = ["Warehouse manager", "Nurse"]


def _amount(rng):
    return f"{rng.randint(80, 98000):,}"


def _value(rng, person, width, height, limit, top, wide_seen, money):
    first, last, ssn, street, city, state, zipcode = person
    if limit in (9, 11) and width > 90:
        return ssn
    if limit == 10:
        return "00-1234567"
    if limit and limit <= 5:
        return str(rng.randint(10 ** (limit - 1), 10 ** limit - 1))
    if money:
        return _amount(rng)
    if height > 30:
        return f"{rng.choice(EMPLOYERS)}\n900 Market Street\n{city}, {state} {zipcode}"
    if width > 250:
        return [f"{first} {last}", f"{street}, {city}, {state} {zipcode}", street][wide_seen % 3]
    if width > 120 and top:
        return [f"{first}", last, city, rng.choice(JOBS)][wide_seen % 4]
    if width < 30:
        return state if top else ""
    return _amount(rng)


def fill(page, piece):
    """Type a value over each field, then remove the fields, as printing does."""
    rng = random.Random(piece)
    person = PEOPLE[rng.randrange(2)]
    page_h = float(page.mediabox.height)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(float(page.mediabox.width), page_h))
    wide_seen = drawn = 0
    for ref in page.get("/Annots") or []:
        a = ref.get_object()
        if a.get("/Subtype") != "/Widget":
            continue
        kind = a.get("/FT") or (a["/Parent"].get_object().get("/FT") if "/Parent" in a else None)
        x0, y0, x1, y1 = (float(v) for v in a["/Rect"])
        w, h = x1 - x0, y1 - y0
        if kind == "/Btn":
            if rng.random() < 0.15:
                c.setFont("Helvetica-Bold", 8)
                c.drawString(x0 + 1, y0 + 1, "X")
            continue
        if kind != "/Tx" or w < 8 or h < 5:
            continue
        limit = a.get("/MaxLen") or (a["/Parent"].get_object().get("/MaxLen") if "/Parent" in a else None)
        text = _value(rng, person, w, h, limit, y0 > page_h * 0.7, wide_seen,
                      money=piece.startswith("W-2") and x0 > 330 and h < 30)
        wide_seen += w > 120
        if not text or (w < 120 and rng.random() < 0.35):
            continue  # nobody fills every box
        lines = text.split("\n")
        size = min(9, h * 0.75 if len(lines) == 1 else 9)
        while size > 4 and max(c.stringWidth(ln, "Courier", size) for ln in lines) > w - 2:
            size -= 0.5
        c.setFont("Courier", size)
        for i, ln in enumerate(lines):
            y = y0 + h * 0.25 if len(lines) == 1 else y1 - (i + 1) * (size + 2)
            c.drawString(x0 + 2, y, ln)
        drawn += 1
    c.save()
    if "/Annots" in page:
        del page["/Annots"]
    if drawn:
        page.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])


def run(name):
    return rf.run(name, fill)


def main():
    bundles = [b for b in rf.ALL_BUNDLES if b != "with long opinion"]
    results = rf.report(run, bundles)
    rf.save("real_results_filled.json", results)


if __name__ == "__main__":
    main()
