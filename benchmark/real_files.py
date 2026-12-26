"""
real_files.py
-------------
Runs the splitter on bundles built from real, public government PDFs, so the
right answer is known. The PDFs aren't in the project; download these into
benchmark/real/ first:

    https://www.irs.gov/pub/irs-pdf/f1040.pdf      (also fw2, f4506t, p1544)
    https://files.consumerfinance.gov/f/201311_cfpb_kbyo_closing-disclosure.pdf
    https://www.supremecourt.gov/opinions/23pdf/22-451_7m58.pdf

    python benchmark/real_files.py          # the current forms
    python benchmark/real_files.py older    # forms from 2000 to 2024

"older" also needs these from https://www.irs.gov/pub/irs-prior/:
f1040--2000, --2012, --2018, --2021, --2024; fw2--2005, --2015, --2020, --2024;
f4506t--2012, --2015, --2019; f1040sr--2021 (which is Schedule R, not the 1040-SR).
"""
import io
import json
import logging
import os
import random
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from benchmark import _roughen, score  # also puts the project on sys.path
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from src.pipeline import run_pipeline

REAL = Path(__file__).resolve().parent / "real"

# name -> (file, type, first page, last page). fw2.pdf holds several copies of
# the form; an employee gets Copy B with notices on its back, or Copy C.
PIECES = {
    "1040": ("f1040.pdf", "Form_1040", 1, 2),
    "4506-T": ("f4506t.pdf", "Form_4506-T", 1, 2),
    "W-2 copy C": ("fw2.pdf", "W-2", 6, 6),
    "W-2 copy B + back": ("fw2.pdf", "W-2", 4, 5),
    "W-2 copy C + back": ("fw2.pdf", "W-2", 6, 7),
    "W-2 copy 2 + back": ("fw2.pdf", "W-2", 8, 9),
    "W-2 copy 1": ("fw2.pdf", "W-2", 3, 3),
    "W-2 copy D + back": ("fw2.pdf", "W-2", 10, 11),
    "closing disclosure": ("201311_cfpb_kbyo_closing-disclosure.pdf", "Closing_Disclosure", 1, 5),
    "IRS guide": ("p1544.pdf", "Publication", 1, 6),
    "court opinion": ("22-451_7m58.pdf", "Court_Opinion", 1, 114),
    "opinion summary": ("22-451_7m58.pdf", "Court_Opinion", 1, 8),
}
FORMS = ["W-2 copy C", "1040", "closing disclosure", "4506-T", "W-2 copy B + back", "IRS guide"]
REPEATS = ["1040", "1040", "4506-T", "4506-T", "W-2 copy C", "W-2 copy C", "opinion summary"]
# name -> (pieces, "Page X of Y" stamp?, scan settings or None)
BUNDLES = {
    "forms": (FORMS, False, None),
    "same form twice": (REPEATS, False, None),
    "with long opinion": (["4506-T", "court opinion", "1040"], False, None),
    "forms, stamped": (FORMS, True, None),
    "unused W-2 copies": (["W-2 copy 1", "W-2 copy C + back", "4506-T", "W-2 copy 2 + back",
                           "W-2 copy D + back", "1040"], False, None),
    "unused order": (["IRS guide", "4506-T", "1040", "W-2 copy D + back", "closing disclosure",
                      "W-2 copy 1", "1040", "opinion summary", "4506-T"], False, None),
    "unused order, scan": (["closing disclosure", "1040", "W-2 copy 2 + back", "4506-T", "1040",
                            "W-2 copy 1", "IRS guide"], False, (1.0, 0.6, 10)),
    "forms, clean scan": (FORMS, False, (0, 0, 0)),
    "forms, office scan": (FORMS, False, (1.0, 0.6, 10)),
}

# Cover notes the IRS adds in front (1040 for 2018, 4506-T for 2015) are left out.
OLDER_PIECES = {
    "1040 2000": ("f1040--2000.pdf", "Form_1040", 1, 2),
    "1040 2012": ("f1040--2012.pdf", "Form_1040", 1, 2),
    "1040 2018": ("f1040--2018.pdf", "Form_1040", 2, 3),
    "1040 2021": ("f1040--2021.pdf", "Form_1040", 1, 2),
    "1040 2024": ("f1040--2024.pdf", "Form_1040", 1, 2),
    "Schedule R 2021": ("f1040sr--2021.pdf", "Form_1040_Schedule", 1, 2),
    "4506-T 2012": ("f4506t--2012.pdf", "Form_4506-T", 1, 2),
    "4506-T 2015": ("f4506t--2015.pdf", "Form_4506-T", 3, 4),
    "4506-T 2019": ("f4506t--2019.pdf", "Form_4506-T", 1, 2),
    "W-2 2005": ("fw2--2005.pdf", "W-2", 5, 5),
    "W-2 2015": ("fw2--2015.pdf", "W-2", 5, 5),
    "W-2 2020": ("fw2--2020.pdf", "W-2", 6, 6),
    "W-2 2024": ("fw2--2024.pdf", "W-2", 6, 6),
    "W-2 2015 + back": ("fw2--2015.pdf", "W-2", 3, 4),
    "W-2 2020 + back": ("fw2--2020.pdf", "W-2", 4, 5),
    "W-2 2024 + back": ("fw2--2024.pdf", "W-2", 4, 5),
}
OLDER_PIECES |= {  # W-2 copies not looked at while the rules were written
    f"W-2 {year} copy {copy}": (f"fw2--{year}.pdf", "W-2", first, last)
    for year, copy, first, last in ((2005, "1", 2, 2), (2005, "2", 7, 7), (2015, "1", 2, 2), (2015, "2", 7, 7),
                                    (2020, "1", 3, 3), (2020, "2", 8, 8), (2024, "1", 3, 3), (2024, "2", 8, 8),
                                    (2015, "D + back", 9, 10), (2020, "C + back", 6, 7),
                                    (2024, "D + back", 10, 11))
}
LENDER = ["1040 2021", "W-2 2020", "1040 2024", "W-2 2024", "4506-T 2019"]
RETURNS = ["1040 2018", "1040 2021", "1040 2024", "4506-T 2015"]
W2S = ["W-2 2015", "W-2 2020", "W-2 2024", "4506-T 2019"]
BACKS = ["W-2 2015 + back", "W-2 2020 + back", "W-2 2024 + back", "1040 2021"]
OLDEST = ["1040 2000", "W-2 2005", "1040 2012", "4506-T 2012"]
OLDER_BUNDLES = {
    f"{name}{suffix}": (pieces, False, scan)
    for suffix, scan in (("", None), (", office scan", (1.0, 0.6, 10)))
    for name, pieces in (("lender file", LENDER), ("returns in a row", RETURNS), ("W-2s in a row", W2S),
                         ("W-2s with backs", BACKS), ("oldest forms", OLDEST))
}
OLDER_BUNDLES |= {
    f"unused copies{suffix}": (pieces, False, scan)
    for suffix, scan, pieces in (
        ("", None, ["W-2 2015 copy 1", "W-2 2005 copy 1", "1040 2018", "W-2 2024 copy 1", "W-2 2015 copy D + back",
                    "W-2 2020 copy C + back", "4506-T 2012", "W-2 2024 copy D + back", "1040 2012"]),
        (", office scan", (1.0, 0.6, 10), ["W-2 2015 copy 2", "1040 2021", "W-2 2020 copy 2", "W-2 2005 copy 2",
                    "4506-T 2019", "1040 2024", "W-2 2024 copy 2", "W-2 2015 copy D + back", "4506-T 2015"]),
    )
}
# A schedule could fairly be its own document or part of the return, so this one
# is shown but not counted.
OLDER_BUNDLES["not counted: return with a schedule"] = (["1040 2021", "Schedule R 2021", "W-2 2020"], False, None)
PIECES.update(OLDER_PIECES)
ALL_BUNDLES = {**BUNDLES, **OLDER_BUNDLES}


def build(name, path, prepare=None):
    """Write the bundle; `prepare(page, piece)` may change each page first."""
    pieces, stamp, scan = ALL_BUNDLES[name]
    writer, truth, names = PdfWriter(), [], []
    for piece in pieces:
        file, doc_type, first, last = PIECES[piece]
        start = len(writer.pages) + 1
        for page in PdfReader(REAL / file).pages[first - 1:last]:
            page = writer.add_page(page)
            if prepare:
                prepare(page, f"{piece} #{len(names) + 1}")
        truth.append({"doc_type": doc_type, "start_page": start, "end_page": len(writer.pages)})
        names.append(piece)
    if stamp:
        total = len(writer.pages)
        for i, page in enumerate(writer.pages, 1):
            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(float(page.mediabox.width), float(page.mediabox.height)))
            c.setFont("Helvetica", 8)
            c.drawCentredString(float(page.mediabox.width) / 2, 8, f"Page {i} of {total}")
            c.save()
            page.merge_page(PdfReader(buf).pages[0])
    writer.write(str(path))
    if scan:
        from pdf2image import convert_from_path
        rng = random.Random(name)
        c = canvas.Canvas(str(path) + ".tmp", pagesize=letter)
        for img in convert_from_path(str(path), dpi=200, grayscale=True):
            c.drawImage(ImageReader(_roughen(img, rng, *scan) if any(scan) else img), 0, 0, *letter)
            c.showPage()
        c.save()
        os.replace(str(path) + ".tmp", path)
    return truth, names


def run(name, prepare=None):
    logging.disable(logging.WARNING)
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "bundle.pdf"
        truth, names = build(name, pdf, prepare)
        manifest = run_pipeline(str(pdf), str(Path(tmp) / "out"), extract_tables=False)
        assert manifest["total_pages"] == truth[-1]["end_page"]
    return name, truth, names, manifest


def report(runner, bundles):
    """Run every bundle in parallel, print what happened, return the scores."""
    results = {}
    with ProcessPoolExecutor(max_workers=min(6, max(1, (os.cpu_count() or 2) - 2))) as pool:
        for name, truth, names, manifest in pool.map(runner, bundles):
            s = score(manifest, truth)
            wrong = [o for o in s["outputs"] if not o["right"]]
            print(f"\n{name}: {s['fully_right']}/{s['docs']} fully right, {s['found']} pieces, "
                  f"{sum(not o['flagged'] for o in wrong)} wrong and not flagged")
            for label, d in zip(names, truth):
                got = [x for x in manifest["documents"]
                       if x["start_page"] <= d["end_page"] and x["end_page"] >= d["start_page"]]
                same = len(got) == 1 and (got[0]["start_page"], got[0]["end_page"]) == (d["start_page"], d["end_page"])
                shown = ", ".join(f"{x['doc_type']} {x['start_page']}-{x['end_page']} {x['avg_confidence']:.0%}"
                                  for x in got[:6]) + (f" ... {len(got)} pieces" if len(got) > 6 else "")
                print(f"  {'ok  ' if same else 'MISS'} {label:20} {d['start_page']:>3}-{d['end_page']:<3} got: {shown}")
            results[name] = s
    return results


def save(filename, results):
    (Path(__file__).resolve().parent / filename).write_text(json.dumps(results, indent=1))


def main():
    older = sys.argv[1:] == ["older"]
    bundles = OLDER_BUNDLES if older else BUNDLES
    os.environ["OMP_THREAD_LIMIT"] = "1"
    save("real_results_older.json" if older else "real_results.json", report(run, bundles))


if __name__ == "__main__":
    main()
