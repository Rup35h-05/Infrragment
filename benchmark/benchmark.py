"""
benchmark.py
------------
Stress test for the splitter: builds made-up PDF packages with known answers,
runs the real pipeline on them, and reports where it fails.

    python benchmark/benchmark.py                    # everything (~2 min, mostly OCR)
    python benchmark/benchmark.py clean blank_backs  # only these scenarios (seconds)

Only a full run rewrites results.json.

Each scenario changes ONE thing relative to "clean", so a drop in score has a
clear cause. The scenarios were chosen to probe suspected weak spots, so the
overall average is NOT an estimate of accuracy on real-world files; read the
per-scenario rows. Everything is seeded, so results are repeatable.

Answer-key conventions:
  - A type missing from doc_signatures.DOC_TYPES counts as correctly typed if
    it is labelled "Unclassified" (the best the registry can do).
  - A blank page belongs to the document before it (blank back of a sheet).
  - If a document's first or last page is missing, the pages that are left
    still form one document.
"""
from __future__ import annotations

import collections
import io
import json
import logging
import os
import random
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from src.doc_signatures import DOC_TYPES
from src.page_classifier import HeuristicClassifier
from src.pipeline import run_pipeline

DATA = Path(__file__).resolve().parent / "data"
VARIANTS = 3

NAMES = ["Alex Rivera", "Sam Okafor", "Priya Nair", "Chris Lindqvist", "Morgan Tate"]
STREETS = ["12 Birch Street", "480 Harbor Road", "77 Mill Lane", "9 Orchard Court"]

# type -> (title lines, page-count choices, sentence pool)
KNOWN = {
    "Loan_Application": (
        ["UNIFORM RESIDENTIAL LOAN APPLICATION"], [3, 4, 5],
        ["Borrower name: {name}. Property address: {street}.",
         "Loan amount requested: ${n}. Term: 360 months, fixed rate.",
         "Occupancy: primary residence. Number of units: 1.",
         "Current employer: Northwind Supply. Years in this position: 6.",
         "Monthly housing expense: ${n}. Other liabilities: ${n}.",
         "Assets held in checking and savings: ${n}.",
         "Declarations: no outstanding judgments, no bankruptcy in seven years.",
         "Borrower acknowledges the information provided is true and correct."]),
    "Form_4506-T": (
        ["FORM 4506-T", "Request for Transcript of Tax Return"], [1],
        ["Name shown on return: {name}. Address: {street}.",
         "Transcript requested: return transcript. Years: 2020, 2021.",
         "Signature of taxpayer and date are required before processing.",
         "Mail the completed request to the address for your state."]),
    "Form_1040": (
        ["FORM 1040", "U.S. Individual Income Tax Return", "Tax Year: {year}"], [2],
        ["Taxpayer: {name}. Filing status: single.",
         "Wages, salaries, tips: ${n}. Taxable interest: ${n}.",
         "Adjusted gross income: ${n}. Standard deduction: ${n}.",
         "Taxable income: ${n}. Total tax: ${n}.",
         "Federal income tax withheld: ${n}. Refund: ${n}.",
         "Dependents claimed: none. Preparer: self."]),
    "W-2": (
        ["FORM W-2", "Wage and Tax Statement", "Tax Year: {year}"], [1],
        ["Employee: {name}, {street}.",
         "Employer: Northwind Supply. Wages, tips, other compensation: ${n}.",
         "Social security wages: ${n}. Medicare wages: ${n}.",
         "State wages: ${n}. State income tax: ${n}."]),
    "Pay_Stub": (
        ["EARNINGS STATEMENT", "Pay Period: {month}/01/{year}-{month}/15/{year}"], [1],
        ["Employee: {name}. Department: logistics.",
         "Regular hours: 80. Gross pay: ${n}. Net pay: ${n}.",
         "Deductions: medical ${n}, dental ${n}, retirement ${n}.",
         "Year to date gross: ${n}."]),
    "Bank_Statement": (
        ["ACCOUNT STATEMENT", "Statement Period: {month}/01/{year} - {month}/28/{year}"],
        [2, 3, 4],
        ["{month}/03  Payroll deposit  ${n}   Balance ${n}",
         "{month}/05  Grocery Mart purchase  ${n}   Balance ${n}",
         "{month}/09  Electric Co payment  ${n}   Balance ${n}",
         "{month}/14  ATM withdrawal  ${n}   Balance ${n}",
         "{month}/19  Transfer to savings  ${n}   Balance ${n}",
         "{month}/22  Card purchase fuel station  ${n}   Balance ${n}"]),
    "Borrower_Letter": (
        ["Dear Mr. White,"], [1],
        ["I am writing about the deposit of ${n} made in March.",
         "The money was a gift from my parents and will not be repaid.",
         "Please let me know if you need anything further.",
         "Sincerely, {name}, {street}."]),
}

UNKNOWN = {
    "Appraisal_Report": (
        ["RESIDENTIAL APPRAISAL REPORT"], [3, 4],
        ["Subject property: {street}. Appraised value: ${n}.",
         "Comparable sale one: ${n}, similar gross living area.",
         "Neighborhood: suburban, stable property values.",
         "Condition of improvements: average, no repairs needed.",
         "Appraiser certifies no interest in the subject property."]),
    "Title_Commitment": (
        ["COMMITMENT FOR TITLE INSURANCE"], [2, 3],
        ["Proposed insured: lender and its successors. Policy amount: ${n}.",
         "Schedule B exceptions: easements, covenants, restrictions of record.",
         "Vesting: fee simple in the name of {name}.",
         "Requirements: release of prior mortgage recorded in county records."]),
    "Hazard_Insurance": (
        ["HOMEOWNERS POLICY DECLARATIONS"], [1, 2],
        ["Named insured: {name}. Insured location: {street}.",
         "Dwelling coverage: ${n}. Annual premium: ${n}.",
         "Deductible: ${n} per occurrence. Wind and hail included.",
         "Mortgagee clause: lender, its successors and assigns."]),
    "Drivers_License": (
        ["IDENTIFICATION CARD COPY"], [1],
        ["Holder: {name}. Residence: {street}.",
         "Class C. Height 5-09. Eyes brown. Expires {month}/14/{year}."]),
}

# Same documents, titled the way another bank, payroll firm or person might.
REWORDED = {
    "Loan_Application": ["RESIDENTIAL MORTGAGE APPLICATION"],
    "Form_4506-T": ["4506-C", "IVES Request for Transcript of Tax Return"],
    "Form_1040": ["1040-SR", "U.S. Tax Return for Seniors", "Tax Year: {year}"],
    "W-2": ["W-2 {year}", "Wages and Taxes Summary"],
    "Pay_Stub": ["PAYROLL ADVICE", "Period ending {month}/15/{year}"],
    "Bank_Statement": ["CHECKING SUMMARY", "{month}/01/{year} through {month}/28/{year}"],
    "Borrower_Letter": ["To whom it may concern,"],
}

CROSS_REFS = {
    "Borrower_Letter": "I have attached my pay stub and my Form 1040 as you asked.",
    "Hazard_Insurance": "Send this page with your Uniform Residential Loan Application.",
    "Drivers_License": "Copy taken to verify the name on Form W-2.",
    "Pay_Stub": "Keep this record; your Wage and Tax Statement is mailed in January.",
    "Loan_Application": "Attach a recent earnings statement and account statement.",
    "Bank_Statement": "Interest earned is reported on Form 1040.",
}

SCENARIOS = {
    "clean": "Known types, 'Page X of Y' on multi-page documents",
    "no_footers": "Multi-page documents have no page numbers",
    "no_footers_fresh": "Same, and no page repeats wording from another page",
    "repeated_titles": "No page numbers; the title repeats on every page",
    "other_page_numbers": "Numbered as '1/3', 'Pg 1 of 3', '- 1 -' or 'Page 1'",
    "bundle_numbers": "Whole bundle stamped 'Page 7 of 24' instead",
    "same_type_run": "Several bank statements in a row, no page numbers",
    "unknown_types": "Half the documents are types it has no rule for",
    "unknown_no_footers": "Same, and nothing has page numbers",
    "unknown_fresh": "Same, and no page repeats wording from another page",
    "reworded_titles": "Known types with differently worded titles",
    "mentions_others": "Documents mention other forms by name",
    "missing_pages": "First or last page lost from multi-page documents",
    "blank_backs": "A blank page after some documents",
    "articles": "Journal articles: running headers, numbers that carry on, all wording new",
    "fax_header": "Every page of the bundle has the same fax header and a running number",
    "ocr_noise": "Text has scanning errors (2%, 5%, 10% of letters)",
    "image_scans": "Pages are pictures with no text layer (needs OCR)",
    "rough_scans": "Same, with ordinary office-scan tilt, blur and grain",
    "speckled_scans": "Same, with heavy speckle (still easy for a person to read)",
}

FRESH = {"no_footers_fresh", "unknown_fresh"}
NO_FOOTERS = FRESH | {"no_footers", "fax_header", "repeated_titles", "bundle_numbers",
                      "same_type_run", "unknown_no_footers"}
# scenario -> (max tilt in degrees, blur radius, speckle strength)
SCANS = {"image_scans": None, "rough_scans": (1.5, 0.6, 10), "speckled_scans": (2, 0.8, 22)}

OCR_SWAPS = {"o": "0", "O": "0", "l": "1", "I": "l", "S": "5", "e": "c",
             "m": "rn", "a": "o", "t": "f", "B": "8", "n": "h"}


def _fill(rng, text, ctx):
    while "${n}" in text:
        text = text.replace("${n}", f"${rng.randint(120, 98000):,}", 1)
    return text.format(**ctx)


def _make_doc(rng, doc_type, scenario):
    title, lengths, pool = {**KNOWN, **UNKNOWN}[doc_type]
    if scenario == "reworded_titles":
        title = REWORDED[doc_type]
    ctx = {"name": rng.choice(NAMES), "street": rng.choice(STREETS),
           "year": rng.choice([2019, 2020, 2021, 2022]), "month": f"{rng.randint(1, 12):02d}"}
    count = rng.choice(lengths)
    title = [_fill(rng, t, ctx) for t in title]
    pages = []
    deck = rng.sample(pool, len(pool))
    for i in range(count):
        head = title if i == 0 or scenario == "repeated_titles" else []
        if scenario in FRESH:  # deal each sentence once across the document
            picked = deck[i::count]
        else:
            picked = rng.sample(pool, min(len(pool), rng.randint(3, 5)))
        body = [_fill(rng, s, ctx) for s in picked]
        pages.append({"head": list(head), "body": body, "foot": ""})
    if scenario == "mentions_others" and doc_type in CROSS_REFS:
        pages[-1]["body"].append(CROSS_REFS[doc_type])
    if count > 1:
        style = rng.choice(["{i}/{n}", "Pg {i} of {n}", "- {i} -", "Page {i}"])
        for i, p in enumerate(pages, 1):
            if scenario == "other_page_numbers":
                p["foot"] = style.format(i=i, n=count)
            elif scenario not in NO_FOOTERS:
                p["foot"] = f"Page {i} of {count}"
    return pages


def _pick_types(rng, scenario):
    if scenario == "same_type_run":
        return ["W-2", *["Bank_Statement"] * 4, "Borrower_Letter", *["Bank_Statement"] * 3]
    known = list(KNOWN)
    rng.shuffle(known)
    if scenario in {"unknown_types", "unknown_no_footers", "unknown_fresh", "fax_header"}:
        types = known[:4] + list(UNKNOWN)
    elif scenario == "mentions_others":
        types = known + ["Hazard_Insurance", "Drivers_License"]
    else:
        types = known + rng.sample(["Form_1040", "Pay_Stub", "Bank_Statement"], 2)
    rng.shuffle(types)
    return types


def _new_words(rng, count):
    """Made-up words, so that no two pages have any wording in common."""
    return ["".join(rng.choice("bcdfglmnprstv") + rng.choice("aeiou") for _ in range(rng.randint(2, 4)))
            for _ in range(count)]


def _build_articles(rng, variant):
    """Two articles from one journal issue, a report, and two known forms."""
    parts, number = [], rng.randint(40, 700)
    journal = "MIDLAND JOURNAL OF MARITIME LAW VOL. 56 (2024)"
    works = [(journal, True), (journal, True), ("Harbor Authority Annual Report", False)]
    for top, carries_on in works:
        title = " ".join(_new_words(rng, 3)).title()
        pages, start = [], number if carries_on else 1
        for i in range(rng.randint(4, 12)):
            n = start + i
            body = [" ".join(_new_words(rng, 9)) for _ in range(12)]
            if variant % 3 == 2:  # different headers on left and right pages
                head = [f"{n} {top}" if n % 2 else f"{title} {n}"]
                pages.append({"head": [], "body": head + body, "foot": ""})
            else:
                pages.append({"head": [], "body": [top, title, *body], "foot": str(n)})
        if carries_on:
            number += len(pages)
        parts.append(("Article", pages))
    forms = [(t, _make_doc(rng, t, "clean")) for t in rng.sample(["W-2", "Form_1040", "Pay_Stub"], 2)]
    return [forms[0], *parts[:2], forms[1], parts[2]]


def build(scenario, variant):
    """Return (pages, answer key) for one package."""
    rng = random.Random(f"{scenario}-{variant}")
    if scenario == "articles":
        pages, truth = [], []
        for doc_type, doc in _build_articles(rng, variant):
            truth.append({"doc_type": doc_type, "start_page": len(pages) + 1,
                          "end_page": len(pages) + len(doc)})
            pages.extend(doc)
        return pages, truth
    pages, truth = [], []
    for doc_type in _pick_types(rng, scenario):
        doc = _make_doc(rng, doc_type, scenario)
        if scenario == "missing_pages" and len(doc) > 1:
            doc.pop(rng.choice([0, -1]))
        if scenario == "blank_backs" and rng.random() < 0.5:
            doc.append({"head": [], "body": [], "foot": ""})
        truth.append({"doc_type": doc_type, "start_page": len(pages) + 1,
                      "end_page": len(pages) + len(doc)})
        pages.extend(doc)
    if scenario == "bundle_numbers":
        for i, p in enumerate(pages, 1):
            p["foot"] = f"Page {i} of {len(pages)}"
    if scenario == "fax_header":
        for i, p in enumerate(pages, 1):
            p["body"] = p["head"] + p["body"]
            p["head"] = [f"FAX FROM NORTHWIND SUPPLY  P. {i}"]
    if scenario == "ocr_noise":
        rate = [0.02, 0.05, 0.10][variant]

        def noisy(s):
            return "".join(OCR_SWAPS.get(c, c) if rng.random() < rate else c for c in s)
        for p in pages:
            p["head"], p["body"] = [noisy(s) for s in p["head"]], [noisy(s) for s in p["body"]]
            p["foot"] = noisy(p["foot"])
    return pages, truth


def _roughen(img, rng, tilt, blur, speckle):
    """Tilt, blur and speckle a page image like a poor office scan."""
    import numpy as np
    from PIL import Image, ImageFilter
    img = img.rotate(rng.uniform(-tilt, tilt), fillcolor=255).filter(ImageFilter.GaussianBlur(blur))
    noise = np.random.default_rng(rng.randrange(2**32)).normal(0, speckle, (img.height, img.width))
    return Image.fromarray(np.clip(np.asarray(img) * 0.85 + 30 + noise, 0, 255).astype("uint8"))


def write_pdf(pages, path, scenario):
    as_images = scenario in SCANS
    rng = random.Random(path.stem)

    def draw(c, p):
        y = 720
        for size, lines in ((16, p["head"]), (11, p["body"])):
            c.setFont("Helvetica", size)
            for line in lines:
                c.drawString(72, y, line)
                y -= size + 10
        c.setFont("Helvetica", 9)
        c.drawCentredString(306, 40, p["foot"])

    target = io.BytesIO() if as_images else str(path)
    c = canvas.Canvas(target, pagesize=letter, invariant=1)
    for p in pages:
        draw(c, p)
        c.showPage()
    c.save()
    if as_images:
        from pdf2image import convert_from_bytes
        c = canvas.Canvas(str(path), pagesize=letter, invariant=1)
        for img in convert_from_bytes(target.getvalue(), dpi=150, grayscale=True):
            if SCANS[scenario]:
                img = _roughen(img, rng, *SCANS[scenario])
            c.drawImage(ImageReader(img), 0, 0, *letter)
            c.showPage()
        c.save()


def score(manifest, truth):
    pred = {(d["start_page"], d["end_page"]): d for d in manifest["documents"]}
    want = {(d["start_page"], d["end_page"]): d["doc_type"] for d in truth}

    def type_ok(span):
        expected = want[span] if want[span] in DOC_TYPES else "Unclassified"
        return pred[span]["doc_type"] == expected

    matched = set(pred) & set(want)
    right = {s for s in matched if type_ok(s)}
    starts_p, starts_t = {s for s, _ in pred}, {s for s, _ in want}
    return {
        "docs": len(want), "found": len(pred), "boundaries_ok": len(matched),
        "fully_right": len(right),
        "missed_starts": len(starts_t - starts_p), "false_starts": len(starts_p - starts_t),
        "outputs": [{"confidence": d["avg_confidence"], "flagged": d["needs_review"],
                     "right": s in right, "type": d["doc_type"], "pages": list(s)}
                    for s, d in sorted(pred.items())],
    }


def run_one(job):
    scenario, v = job
    logging.disable(logging.WARNING)
    pages, truth = build(scenario, v)
    pdf = DATA / f"{scenario}_{v + 1}.pdf"
    write_pdf(pages, pdf, scenario)
    pdf.with_suffix(".json").write_text(json.dumps(truth, indent=2))
    with tempfile.TemporaryDirectory() as out:
        manifest = run_pipeline(str(pdf), out, HeuristicClassifier(), extract_tables=False)
    assert manifest["total_pages"] == truth[-1]["end_page"], pdf
    if scenario == "image_scans":
        assert manifest["ocr_pages_used"], "image pages were not read: is tesseract installed?"
    return {"file": pdf.name, "pages": len(pages), **score(manifest, truth)}


def main():
    names = sys.argv[1:] or list(SCENARIOS)
    if unknown := set(names) - set(SCENARIOS):
        sys.exit(f"Unknown scenario {sorted(unknown)}. Choose from: {', '.join(SCENARIOS)}")
    DATA.mkdir(exist_ok=True)
    jobs = [(s, v) for s in names for v in range(VARIANTS)]
    os.environ["OMP_THREAD_LIMIT"] = "1"  # one OCR thread per worker process
    with ProcessPoolExecutor(max_workers=min(6, max(1, (os.cpu_count() or 2) - 2))) as pool:
        done = list(pool.map(run_one, jobs))
    results = {s: done[i * VARIANTS:(i + 1) * VARIANTS] for i, s in enumerate(names)}

    def total(runs, key):
        return sum(r[key] for r in runs)

    print(f"{'scenario':20}{'docs':>5}{'bounds ok':>11}{'fully right':>13}"
          f"{'missed':>8}{'false':>7}{'wrong+unflagged':>17}   per file (fully right)")
    for name, runs in results.items():
        outs = [o for r in runs for o in r["outputs"]]
        wrong = [o for o in outs if not o["right"]]
        silent = sum(not o["flagged"] for o in wrong)
        docs = total(runs, "docs")
        print(f"{name:20}{docs:5}{total(runs, 'boundaries_ok') / docs:11.0%}"
              f"{total(runs, 'fully_right') / docs:13.0%}{total(runs, 'missed_starts'):8}"
              f"{total(runs, 'false_starts'):7}{f'{silent}/{len(wrong)}':>17}   "
              + " ".join(f"{r['fully_right']}/{r['docs']}" for r in runs))

    readable = [o for runs in results.values() for r in runs for o in r["outputs"]]
    print("\nIs confidence meaningful? (all scenarios run)")
    buckets = collections.defaultdict(list)
    for o in readable:
        c = o["confidence"]
        buckets["85-100%" if c >= .85 else "70-84%" if c >= .7 else
                "60-69%" if c >= .6 else "under 60%"].append(o["right"])
    for b in ("85-100%", "70-84%", "60-69%", "under 60%"):
        if buckets[b]:
            print(f"  says {b:10} actually right {sum(buckets[b])}/{len(buckets[b])}"
                  f" = {sum(buckets[b]) / len(buckets[b]):.0%}")
    flagged = [o for o in readable if o["flagged"]]
    wrong = [o for o in readable if not o["right"]]
    print(f"  wrong outputs caught by the review flag: "
          f"{sum(o['flagged'] for o in wrong)}/{len(wrong)}")
    print(f"  flagged outputs that were actually fine: "
          f"{sum(o['right'] for o in flagged)}/{len(flagged)}")

    if len(names) == len(SCENARIOS):
        out = Path(__file__).resolve().parent / "results.json"
        out.write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
