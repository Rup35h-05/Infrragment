"""Rule checks on plain page text: python -m unittest discover tests"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.boundary_detector import detect_boundaries
from src.doc_signatures import match_doc_type
from src.page_classifier import HeuristicClassifier

from src import pipeline
from src.table_extractor import Table, _join

LOAN = "UNIFORM RESIDENTIAL LOAN APPLICATION\nBorrower Jane Doe loan amount 310,000"
LOAN_MORE = "Borrower Jane Doe loan amount and housing expense declarations"
W2 = "FORM W-2\nWage and Tax Statement\nTax Year: 2021\nEmployee Jane Doe wages 84,200"
TAX = "FORM 1040\nTax Year: {}\nFiling status single wages 84,200"
TAX_MORE = "Total tax 11,420 refund 640 wages filing status"
BANK = "ACCOUNT STATEMENT\nStatement Period: {}\nPayroll deposit balance"
BANK_MORE = "Grocery purchase payroll deposit balance"


def split(*pages, blank=()):
    docs = detect_boundaries(HeuristicClassifier().classify(list(pages), frozenset(blank)))
    return [(d.doc_type, d.start_page, d.end_page) for d in docs], docs


def stamp(pages, total=None):
    return [f"{p}\nPage {i} of {total or len(pages)}" for i, p in enumerate(pages, 1)]


class GeminiTitles(unittest.TestCase):
    def setUp(self):
        pipeline._answers.clear()
        pipeline._calls.update(day="", count=0)

    def name(self, snippet="text", **ask):
        entry = {"doc_type": "Pay_Stub", "start_page": 1, "end_page": 1, "text_snippet": snippet}
        with mock.patch.object(pipeline, "_ask_gemini", **ask) as call:
            pipeline.gemini_enrich_manifest([entry], "test")
        return entry["friendly_name"], entry["folder_category"], call.call_count

    def test_answer_is_used_and_reused(self):
        good = {0: {"friendly_name": "January pay", "folder_category": "Income"}}
        self.assertEqual(self.name(return_value=good), ("January pay", "Income", 1))
        self.assertEqual(self.name(return_value=good), ("January pay", "Income", 0))

    def test_failure_or_odd_answer_uses_type_name(self):
        self.assertEqual(self.name(side_effect=TimeoutError), ("Pay Stub", "Uncategorized", 1))
        self.assertEqual(self.name(return_value={0: {"friendly_name": None}}), ("Pay Stub", "Uncategorized", 1))

    def test_daily_limit(self):
        with mock.patch.dict(os.environ, INFRRAGMENT_GEMINI_DAILY_LIMIT="2"):
            calls = [self.name(str(i), return_value={})[2] for i in range(4)]
        self.assertEqual(calls, [1, 1, 0, 0])


class Tables(unittest.TestCase):
    HEAD = ["Date", "Amount"]
    COLS = [50.0, 200.0]

    def joined(self, *tables):
        return [(t.start_page, t.end_page, len(t.rows), bool(t.note)) for t in _join(list(tables))]

    def test_repeated_headings_join(self):
        self.assertEqual(self.joined(
            Table([self.HEAD, ["01/02", "5"]], 1, 1, self.COLS), Table([self.HEAD, ["01/03", "6"]], 2, 2, self.COLS),
            Table([self.HEAD, ["01/04", "7"]], 3, 3, self.COLS)), [(1, 3, 4, False)])

    def test_missing_headings_join_with_a_note(self):
        self.assertEqual(self.joined(
            Table([self.HEAD, ["01/02", "5"]], 1, 1, self.COLS), Table([["01/03", "6"]], 2, 2, [51.0, 199.0])),
            [(1, 2, 3, True)])

    def test_different_tables_stay_apart(self):
        first = lambda: Table([self.HEAD, ["01/02", "5"]], 1, 1, self.COLS)  # noqa: E731
        for other in (Table([["Fee", "Total"], ["Wire", "9"]], 2, 2, self.COLS),        # new headings
                      Table([["01/03", "6", "x"]], 2, 2, [50.0, 200.0, 300.0]),         # more columns
                      Table([["01/03", "6"]], 2, 2, [50.0, 320.0]),                     # columns elsewhere
                      Table([["01/03", "6"]], 3, 3, self.COLS),                         # a page in between
                      Table([self.HEAD, ["01/03", "6"]], 1, 1, self.COLS)):             # same page
            self.assertEqual(len(self.joined(first(), other)), 2)


class Titles(unittest.TestCase):
    def test_real_titles(self):
        for line, want in {
            "Form 1040 (2021) Page 2": "Form_1040",
            "Form W-2 Wage and Tax Statement 2021 Department of the Treasury": "W-2",
            "Bank of America Account Statement": "Bank_Statement",
            "Northwind Supply Co. Earnings Statement": "Pay_Stub",
            "Dear Mr. White, I am writing about my Form 1040.": "Borrower_Letter",
        }.items():
            self.assertEqual(match_doc_type(line), want, line)

    def test_mentions(self):
        for line in ("I have attached my Form 1040 as you asked.", "Attachments: Form 1040, W-2",
                     "Re: Form 1040", "a copy of\nForm 1040.", "reported on Form 1040"):
            self.assertIsNone(match_doc_type(line), line)


class BundleStamps(unittest.TestCase):
    def test_stamp_ignored(self):
        got, _ = split(*stamp([LOAN, LOAN_MORE, W2, TAX.format(2020), TAX_MORE]))
        self.assertEqual(got, [("Loan_Application", 1, 2), ("W-2", 3, 3), ("Form_1040", 4, 5)])

    def test_stamp_beside_own_numbers(self):
        own = stamp([LOAN, "zebra quartz"]) + stamp([TAX.format(2020), "violin marble"])
        got, _ = split(*stamp(own))
        self.assertEqual(got, [("Loan_Application", 1, 2), ("Form_1040", 3, 4)])

    def test_one_long_document_stays_whole(self):
        got, docs = split(*stamp([LOAN] + [LOAN_MORE] * 5))
        self.assertEqual(got, [("Loan_Application", 1, 6)])
        self.assertEqual(docs[0].notes, [])

    def test_one_attachment_title_does_not_split_but_is_flagged(self):
        got, docs = split(*stamp([LOAN, LOAN_MORE, W2, LOAN_MORE]), *[TAX.format(y) for y in range(2015, 2021)])
        self.assertEqual(got[0], ("Loan_Application", 1, 4))
        self.assertTrue(docs[0].notes)


class RepeatedTitles(unittest.TestCase):
    def test_same_period_is_one_document(self):
        jan, feb = BANK.format("January 2022"), BANK.format("February 2022")
        self.assertEqual(split(jan, jan, feb, feb)[0], [("Bank_Statement", 1, 2), ("Bank_Statement", 3, 4)])

    def test_two_w2s_same_year_stay_apart(self):
        self.assertEqual(split(W2, W2)[0], [("W-2", 1, 1), ("W-2", 2, 2)])

    def test_title_after_untitled_page_is_new(self):
        jan = BANK.format("January 2022")
        self.assertEqual(split(jan, BANK_MORE, jan, BANK_MORE)[0],
                         [("Bank_Statement", 1, 2), ("Bank_Statement", 3, 4)])


class MissingPages(unittest.TestCase):
    def test_missing_first_page_is_separate_and_flagged(self):
        got, docs = split(*stamp([TAX.format(2020), TAX_MORE]), W2, "Schedule B easements\nPage 2 of 3",
                          "Vesting fee simple\nPage 3 of 3")
        self.assertEqual(got, [("Form_1040", 1, 2), ("W-2", 3, 3), ("Unclassified", 4, 5)])
        self.assertTrue(docs[2].notes)

    def test_missing_last_page_is_flagged(self):
        got, docs = split(BANK.format("May") + "\nPage 1 of 3", BANK_MORE + "\nPage 2 of 3", W2)
        self.assertEqual(got, [("Bank_Statement", 1, 2), ("W-2", 3, 3)])
        self.assertEqual(docs[0].notes, ["ends at page 2 of 3"])

    def test_missing_middle_page_is_flagged(self):
        got, docs = split(LOAN + "\nPage 1 of 3", LOAN_MORE + "\nPage 3 of 3")
        self.assertEqual(got, [("Loan_Application", 1, 2)])
        self.assertTrue(docs[0].notes)

    def test_unnumbered_cover_page_stays_attached(self):
        got, _ = split(LOAN, LOAN_MORE + "\nPage 2 of 3", LOAN_MORE + "\nPage 3 of 3")
        self.assertEqual(got, [("Loan_Application", 1, 3)])


class RealForms(unittest.TestCase):
    """Lines copied from the IRS's own PDFs."""

    T1 = "4506-T Request for Transcript of Tax Return\nForm Do not sign this form unless complete"
    T2 = "Form 4506-T (Rev. 4-2025) Page 2\nSection references are to the Internal Revenue Code"
    F1 = "U.S. Individual Income Tax Return\nFor the year Jan. 1\u2013Dec. 31, 2026, or other tax year"
    F2 = "Form 1040 (2026) Page 2\nTax and 11b Amount from line 11a"

    def test_titles_with_small_print(self):
        self.assertEqual(match_doc_type("& U.S. Individual Income Tax Return 2 026 OMB No. 1545-0074 "
                                        "| IRS Use Only\u2014Do not write or staple in this space."), "Form_1040")
        self.assertEqual(match_doc_type("S. Individual Income Tax Return"), "Form_1040")
        self.assertEqual(match_doc_type("2 U.S. Individual Income Tax Return 026 OMB No. 1545-0074 | IRS "
                                        "Use Only\u2014Do not write or staple in this space."), "Form_1040")
        self.assertEqual(match_doc_type("e U.S. Individual Income Tax Return \u00a9) 6 OMB No. 1545-0074 | IRS "
                                        "Use Only\u2014Do not write or staple in this space."), "Form_1040")
        self.assertIsNone(match_doc_type("Virginia Individual Income Tax Return"))
        self.assertIsNone(match_doc_type("W-2c, Corrected Wage and Tax Statement, with the SSA to"))

    def test_w2_titles_as_printed(self):
        for line in ("W-2 Wage and Tax 2015 Department of the Treasury\u2014Internal Revenue Service",
                     "Form W-2 Wage and", "Wage and Tax",
                     "W: Wage and Tax oO 0 1 5 Department of the Treasury \u2014Internal Revenue Service"):
            self.assertEqual(match_doc_type(line), "W-2", line)
        for line in ("Notice to Employee W-2c, Corrected Wage and Tax Statement, with the Social",
                     "employer to file Form W-2c, Corrected Wage and Tax", "Form W-2 and"):
            self.assertIsNone(match_doc_type(line), line)

    def test_smudged_scans(self):
        self.assertEqual(match_doc_type("U.S. In ual Income Tax Return OMB No. 1545-0074 | IRS Use Only"), "Form_1040")
        self.assertEqual(match_doc_type("OMB No. 1545-0008 2 required to file a tax return, a negligence penalty"), "W-2")
        self.assertIsNone(match_doc_type("SCHEDULE A OMB No. 1545-0074"))
        got, docs = split(self.T1, "Form 4506-T (Rev. 9-2015)\nSection references are to", self.T1)
        self.assertEqual(got, [("Form_4506-T", 1, 2), ("Form_4506-T", 3, 3)])

    def test_schedules_are_not_returns(self):
        one = "SCHEDULE C Profit or Loss From Business\n(Form 1040) (Sole Proprietorship)"
        two = "Schedule C (Form 1040) 2021 Page 2\nPart III Cost of Goods Sold"
        rent = "SCHEDULE E (Form 1040) Supplemental Income and Loss"
        got, _ = split(self.F1, self.F2, one, two, rent)
        self.assertEqual(got, [("Form_1040", 1, 2), ("Form_1040_Schedule", 3, 4), ("Form_1040_Schedule", 5, 5)])
        self.assertIsNone(match_doc_type("Schedule B exceptions: easements, covenants of record"))

    def test_page_label_on_its_own_line_far_down(self):
        body = "\n".join(f"zebra{x} quartz" for x in "abcdefghij")
        got, _ = split(self.T1, f"Form 4506-T (Rev. 3-2019)\n{body}\nPage 2\n{body}")
        self.assertEqual(got, [("Form_4506-T", 1, 2)])

    def test_page_two_label_continues_and_page_one_starts_again(self):
        got, docs = split(self.T1, self.T2, self.T1, self.T2, self.F1, self.F2, self.F1, self.F2)
        self.assertEqual([g[1:] for g in got], [(1, 2), (3, 4), (5, 6), (7, 8)])
        self.assertFalse(any(d.notes for d in docs))

    def test_page_two_without_page_one_is_flagged(self):
        got, docs = split(W2, self.T2)
        self.assertEqual(got, [("W-2", 1, 1), ("Form_4506-T", 2, 2)])
        self.assertEqual(docs[1].notes, ["starts at page 2"])

    def test_notices_on_the_back_stay_with_the_form(self):
        back = "\n".join(f"zebra{x}" for x in "abcdefghijklmnopqrstuvwxyz")
        got, docs = split(W2, f"{back}\nlegislation about Form W-2, such as\nattach a copy of Form W-2 to")
        self.assertEqual(got, [("W-2", 1, 2)])
        self.assertTrue(docs[0].notes)

    def test_labels_counting_the_whole_file_are_ignored(self):
        got, _ = split(*[f"{W2}\nPage {i}" for i in range(1, 5)])
        self.assertEqual(len(got), 4)


class LoosePages(unittest.TestCase):
    def test_document_before_an_uncertain_split_is_flagged(self):
        got, docs = split(LOAN, "zebra quartz violin")
        self.assertEqual(got, [("Loan_Application", 1, 1), ("Unclassified", 2, 2)])
        self.assertEqual(docs[0].notes, ["page 2 may belong to it"])

    def test_certain_endings_are_not_flagged(self):
        _, docs = split(*stamp([TAX.format(2020), TAX_MORE]), "zebra quartz violin")
        self.assertEqual(docs[0].notes, [])
        _, docs = split(LOAN, W2)
        self.assertEqual(docs[0].notes, [])


def article(header, first, words):
    return [f"{header}\n{w}\n{n}" for n, w in enumerate(words, first)]


class HeadersAndPrintedNumbers(unittest.TestCase):
    WORDS = ["zebra quartz violin", "marble falcon thicket", "copper lantern orchid", "saddle prism walnut"]

    def test_article_stays_whole(self):
        got, _ = split("Library cover sheet", *article("JOURNAL OF LAW VOL. 56\nDirty Luxuries", 197, self.WORDS))
        self.assertEqual(got, [("Unclassified", 1, 1), ("Unclassified", 2, 5)])

    def test_next_article_in_same_journal_is_separate(self):
        got, _ = split(*article("JOURNAL OF LAW VOL. 56\nDirty Luxuries", 197, self.WORDS[:2]),
                       *article("JOURNAL OF LAW VOL. 56\nMaritime Treaties", 199, self.WORDS[2:]))
        self.assertEqual(got, [("Unclassified", 1, 2), ("Unclassified", 3, 4)])

    def test_left_and_right_page_headers(self):
        left, right = "JOURNAL OF LAW", "Dirty Luxuries Considered"
        pages = [f"{10 + i} {left if i % 2 else right}\n{w}" for i, w in enumerate(self.WORDS)]
        self.assertEqual(split(*pages)[0], [("Unclassified", 1, 4)])

    def test_plain_numbers_from_one(self):
        got, _ = split(LOAN + "\n- 1 -", "zebra quartz\n- 2 -", "marble falcon\n- 3 -", W2, TAX.format(2020), W2)
        self.assertEqual(got[0], ("Loan_Application", 1, 3))

    def test_fax_header_does_not_merge_known_documents(self):
        docs = [LOAN, W2, TAX.format(2020), "zebra quartz violin", BANK.format("May")]
        got, _ = split(*[f"FAX FROM NORTHWIND SUPPLY P. {i}\n{d}" for i, d in enumerate(docs, 1)])
        self.assertEqual([g[1:] for g in got], [(i, i) for i in range(1, 6)])

    def test_letterhead_alone_joins_with_a_doubt(self):
        # Enough different wording that only the letterhead links the pages.
        one, two = ("\n".join(f"{w}{x}" for x in "abcdefghijklmnopqrstuvwxyz") for w in ("zebra", "marble"))
        got, docs = split(f"NORTHWIND SUPPLY COMPANY\n{one}", f"NORTHWIND SUPPLY COMPANY\n{two}")
        self.assertEqual(len(got), 1)
        self.assertEqual(docs[0].notes, ["joined only because the page header repeats"])


class BlankPages(unittest.TestCase):
    def test_blank_joins_document_before_it(self):
        got, _ = split(W2, "", *stamp([TAX.format(2020), TAX_MORE]), "", LOAN, "", LOAN_MORE, blank=[2, 5, 7])
        self.assertEqual(got, [("W-2", 1, 2), ("Form_1040", 3, 5), ("Loan_Application", 6, 8)])

    def test_unreadable_page_is_not_treated_as_blank(self):
        self.assertEqual(split(W2, "")[0], [("W-2", 1, 1), ("Unclassified", 2, 2)])

    def test_leading_and_only_blanks_are_kept(self):
        self.assertEqual(split("", W2, blank=[1])[0], [("Unclassified", 1, 1), ("W-2", 2, 2)])
        self.assertEqual(split("", "", blank=[1, 2])[0], [("Unclassified", 1, 2)])


if __name__ == "__main__":
    unittest.main()
