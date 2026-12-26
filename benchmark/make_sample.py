"""
make_sample.py
--------------
Builds the sample behind the "Try a sample" button:

    dashboard/sample/sample_loan_package.pdf   13 pages, 8 documents
    dashboard/sample/answers.json              where each one starts and ends

The person, employer, bank and amounts are made up (Social Security number
000-..., employer number 00-..., neither ever issued). The tax forms are real
blank IRS forms from benchmark/real/ with the details typed in.
"""
import io
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "dashboard" / "sample"

SSN = "000-12-3456"
ADDRESS = "12 Birch Street, Springfield, IL 62701"
EMPLOYER = "Northwind Supply Co\n900 Market Street\nSpringfield, IL 62701"

# Box number on the page (in the order the form lists them) -> what to type.
F4506T = {0: "Jordan A Example", 1: SSN, 4: f"Jordan A Example, {ADDRESS}", 7: "1040", 8: "X",
          13: "X", 14: "555-0142", 16: "12", 17: "31", 18: "2024"}
F1040_P1 = {3: "Jordan A", 4: "Example", 5: SSN, 9: "12 Birch Street", 11: "Springfield", 12: "IL",
            13: "62701", 19: "X", 28: "X", 57: "68,400", 66: "68,400", 68: "212", 81: "68,612",
            83: "68,612", 84: "14,600", 86: "14,600", 87: "54,012"}
F1040_P2 = {4: "6,939", 6: "6,939", 10: "6,939", 12: "6,939", 13: "7,320", 16: "7,320", 24: "7,320",
            25: "381", 27: "381", 36: "X", 40: "Warehouse manager", 44: "555-0142"}
W2 = {0: SSN, 1: "00-1234567", 2: EMPLOYER, 4: "Jordan A", 5: "Example",
      7: "12 Birch Street\nSpringfield, IL 62701", 8: "68,400.00", 9: "7,320.00", 10: "68,400.00",
      11: "4,240.80", 12: "68,400.00", 13: "991.80", 31: "IL", 32: "00-1234567", 35: "68,400.00",
      37: "3,385.80"}


def _typed(filename, page_index, values):
    """One form page with `values` typed into its numbered boxes."""
    page = PdfWriter().add_page(PdfReader(HERE / "real" / filename).pages[page_index])
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFillColorRGB(0.05, 0.1, 0.45)
    for n, ref in enumerate(page.get("/Annots") or []):
        if n not in values:
            continue
        x0, y0, _, y1 = (float(v) for v in ref.get_object()["/Rect"])
        lines = values[n].split("\n")
        c.setFont("Courier-Bold" if lines == ["X"] else "Courier", 9)
        for i, line in enumerate(lines):
            c.drawString(x0 + 2, y0 + 3 if len(lines) == 1 else y1 - 11 * (i + 1), line)
    c.showPage()
    c.save()
    if "/Annots" in page:
        del page["/Annots"]
    page.merge_page(PdfReader(buf).pages[0])
    return page


_S = getSampleStyleSheet()


def _table(rows, widths, total=False):
    t = Table(rows, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#b8c0cc")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6eaf1")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (1 if total else 2, 1), (-1, -1), "RIGHT"),
    ]))
    return t


def _facts(rows):
    t = Table(rows, colWidths=[170, 330])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#d5dae2")),
    ]))
    return t


def _pages(story, numbered=0):
    """Lay out a made-up document; `numbered` prints "Page 1 of N" at the foot."""
    def foot(c, doc):
        if numbered:
            c.setFont("Helvetica", 8)
            c.drawRightString(letter[0] - 54, 36, f"Page {doc.page} of {numbered}")
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=letter, leftMargin=54, rightMargin=54).build(story, onFirstPage=foot, onLaterPages=foot)
    return list(PdfReader(buf).pages)


def loan_application():
    h, p, gap = _S["Heading2"], _S["BodyText"], Spacer(1, 12)
    return _pages([
        Paragraph("Uniform Residential Loan Application", _S["Title"]),
        Paragraph("Section 1: Borrower Information", h),
        _facts([["Name", "Jordan A Example"], ["Social security number", SSN], ["Current address", ADDRESS],
                ["Phone", "555-0142"], ["Marital status", "Unmarried"], ["Housing", "Rent, $1,150 per month"]]),
        gap, Paragraph("Section 2: Employment and Income", h),
        _facts([["Employer", "Northwind Supply Co"], ["Position", "Warehouse manager"],
                ["Time in this job", "6 years 2 months"], ["Base income", "$5,700.00 per month"]]),
        gap, Paragraph("Section 3: Assets", h),
        _facts([["Checking account", "Lakeside Community Bank, ending 0042"], ["Gift toward down payment", "$20,000.00"]]),
        PageBreak(),
        Paragraph("Section 4: Loan and Property Information", h),
        _facts([["Property address", "48 Harbor Road, Springfield, IL 62704"], ["Purchase price", "$240,000.00"],
                ["Loan amount", "$204,000.00"], ["Loan purpose", "Purchase"], ["Occupancy", "Primary residence"]]),
        gap, Paragraph("Section 5: Declarations", h),
        _facts([["Outstanding judgments", "No"], ["Bankruptcy in past 7 years", "No"], ["Borrowed down payment", "No"]]),
        gap, Paragraph("Section 6: Acknowledgments", h),
        Paragraph("The borrower states that the information provided in this application is true and complete "
                  "as of the date below, and agrees that the lender may verify it with the employer and bank.", p),
        gap, Paragraph("Borrower: Jordan A Example &nbsp;&nbsp;&nbsp; Date: 02/10/2025", p),
    ], numbered=2)


def pay_stub(period, pay_date, n):
    items = [("Federal income tax", 305.00), ("Social security", 176.70), ("Medicare", 41.33), ("Illinois income tax", 141.08)]
    gross, taken = 2850.00, sum(v for _, v in items)
    money = lambda v: f"{v:,.2f}"  # noqa: E731
    return _pages([
        Paragraph("Earnings Statement", _S["Title"]),
        _facts([["Employer", "Northwind Supply Co, 900 Market Street, Springfield, IL"], ["Employee", "Jordan A Example"],
                ["Pay Period: " + period, ""], ["Pay date", pay_date]]),
        Spacer(1, 18),
        _table([["Description", "This period", "Year to date"], ["Regular salary", money(gross), money(gross * n)]]
               + [[name, "-" + money(v), "-" + money(v * n)] for name, v in items]
               + [["Net pay", money(gross - taken), money((gross - taken) * n)]], [240, 120, 120], total=True),
        Spacer(1, 18), Paragraph("Net pay was deposited to the checking account ending 0042.", _S["BodyText"]),
    ])


def bank_statement():
    entries = [
        ("01/02", "Rent, Birch Street Apartments", -1150.00), ("01/03", "Corner Grocery", -84.21),
        ("01/04", "City Transit monthly pass", -65.00), ("01/06", "Springfield Water", -38.75),
        ("01/07", "Main Street Pharmacy", -17.40), ("01/09", "Prairie Electric", -112.40),
        ("01/10", "Corner Grocery", -71.88), ("01/12", "Cinema tickets", -26.00),
        ("01/15", "Direct deposit, Northwind Supply Co", 2185.89), ("01/16", "Transfer to savings", -400.00),
        ("01/17", "Corner Grocery", -92.15), ("01/18", "Phone service", -45.00),
        ("01/20", "Hardware store", -58.32), ("01/21", "Cash withdrawal", -100.00),
        ("01/22", "Car insurance", -96.50), ("01/24", "Corner Grocery", -79.04),
        ("01/25", "Internet service", -55.00), ("01/27", "Coffee shop", -12.60),
        ("01/28", "Dentist", -85.00), ("01/30", "Interest paid", 1.12),
        ("01/31", "Direct deposit, Northwind Supply Co", 2185.89),
    ]
    balance, rows = 3412.60, []
    for day, what, amount in entries:
        balance += amount
        rows.append([day, what, f"{amount:,.2f}", f"{balance:,.2f}"])
    paid_in = sum(a for _, _, a in entries if a > 0)
    paid_out = sum(a for _, _, a in entries if a < 0)
    head, widths = ["Date", "Description", "Amount", "Balance"], [60, 250, 85, 85]
    note = Paragraph("Transactions, continued", _S["Heading3"])
    return _pages([
        Paragraph("Lakeside Community Bank", _S["Heading3"]),
        Paragraph("Account Statement", _S["Title"]),
        Paragraph("Statement Period: January 2025", _S["BodyText"]),
        _facts([["Account holder", "Jordan A Example"], ["Account", "Checking, ending 0042"],
                ]),
        Spacer(1, 16),
        _table([["Opening balance", "Deposits", "Withdrawals", "Closing balance"],
                ["3,412.60", f"{paid_in:,.2f}", f"{paid_out:,.2f}", f"{balance:,.2f}"]], [120] * 4),
        Spacer(1, 16), _table([head] + rows[:7], widths), PageBreak(),
        note, _table([head] + rows[7:14], widths), PageBreak(),
        note, _table([head] + rows[14:], widths), Spacer(1, 16),
        Paragraph("Questions about a transaction? Call the bank within 60 days of the closing date.", _S["BodyText"]),
    ], numbered=3)


def gift_letter():
    p, gap = _S["BodyText"], Spacer(1, 12)
    return _pages([
        Paragraph("February 8, 2025", p), gap, Paragraph("Dear Ms. Carter,", p), gap,
        Paragraph("I am writing to explain the $20,000 that will go toward the down payment on 48 Harbor Road. "
                  "The money is a gift from my parents, Robin and Lee Example. It is not a loan, and they do not "
                  "expect it to be repaid.", p), gap,
        Paragraph("They will send it directly to the title company before closing. Please call me at 555-0142 if "
                  "you need anything else from them.", p), gap,
        Paragraph("Sincerely,", p), gap, Paragraph("Jordan A Example", p),
    ])


def _sample_marks(count):
    """`count` pages with a pale diagonal SAMPLE. It is a picture, so it adds no text."""
    im = Image.new("RGBA", (900, 900), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.text((450, 450), "SAMPLE", font=ImageFont.load_default(200), anchor="mm", fill=(190, 40, 40, 34))
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    picture = ImageReader(im.rotate(45))
    for _ in range(count):
        c.drawImage(picture, 56, 146, 500, 500, mask="auto")
        c.showPage()
    c.save()
    return PdfReader(buf)


def main():
    documents = [
        ("Loan application", "Loan_Application", loan_application()),
        ("Form 4506-T, tax transcript request", "Form_4506-T", [_typed("f4506t.pdf", 0, F4506T), _typed("f4506t.pdf", 1, {})]),
        ("Form 1040, 2024 tax return", "Form_1040", [_typed("f1040--2024.pdf", 0, F1040_P1), _typed("f1040--2024.pdf", 1, F1040_P2)]),
        ("Form W-2, 2024 wages", "W-2", [_typed("fw2--2024.pdf", 5, W2)]),
        ("Pay stub, January 1-15", "Pay_Stub", pay_stub("01/01/2025-01/15/2025", "01/15/2025", 1)),
        ("Pay stub, January 16-31", "Pay_Stub", pay_stub("01/16/2025-01/31/2025", "01/31/2025", 2)),
        ("Bank statement, January 2025", "Bank_Statement", bank_statement()),
        ("Letter about the down payment gift", "Borrower_Letter", gift_letter()),
    ]
    writer, answers = PdfWriter(), []
    for name, doc_type, pages in documents:
        start = len(writer.pages) + 1
        for page in pages:
            writer.add_page(page)
        answers.append({"name": name, "type": doc_type, "start_page": start, "end_page": len(writer.pages)})
    marks = _sample_marks(len(writer.pages))
    for page, mark in zip(writer.pages, marks.pages):
        page.merge_page(mark)
    writer.add_metadata({"/Title": "Sample loan package (all details made up)"})
    # No compress_content_streams() here: pypdf then loses the mark on most pages.
    writer.compress_identical_objects()
    OUT.mkdir(exist_ok=True)
    writer.write(OUT / "sample_loan_package.pdf")
    (OUT / "answers.json").write_text(json.dumps(answers, indent=2) + "\n")
    print(f"{len(answers)} documents, {len(writer.pages)} pages")


if __name__ == "__main__":
    main()
