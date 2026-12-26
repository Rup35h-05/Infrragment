# Accuracy test results

Run on 26 December 2026 with the default (rule-based) classifier.
60 made-up PDF packages, 1,056 pages, 516 documents, 20 situations with 3 packages each.
Reproduce with `python benchmark/benchmark.py`; `results.json` has every output.

**These are made-up files, and the situations were picked to find weak spots.**
Read the rows, not an average: this does not predict accuracy on real files.
Pages are short and plainly laid out, so real documents may do worse.

"Fully right" means exact first page, exact last page and correct type. A type
the project has no rule for counts as correct if it is labelled "Unclassified".
"Silent errors" are wrong output files that were *not* flagged for review.
"Before" is the first run. Since then the splitting rules for the first five rows in bold
were fixed, uncertain splits on unnumbered pages are flagged, and repeated headers
and printed page numbers are used. The last two of those rows were added later.

| Situation | Fully right: before | now | Multi-page only, now | Silent errors: before | now |
|---|---|---|---|---|---|
| Clean files with "Page X of Y" | 27/27 | 27/27 | 14/14 | 0 | 0 |
| No page numbers, pages share wording | 27/27 | 27/27 | 14/14 | 0 | 0 |
| No page numbers, every page different | 13/27 | 13/27 | 0/14 | 14 | 0 |
| **Title repeated on every page** | 14/27 | 27/27 | 13/13 | 38 | 0 |
| Other numbering ("1/3", "- 1 -", "Page 1") | 26/27 | 27/27 | 14/14 | 1 | 0 |
| **Whole bundle numbered "Page 7 of 24"** | 0/27 | 27/27 | 15/15 | 3 (all) | 0 |
| Several bank statements in a row, no numbers | 20/27 | 20/27 | 14/21 | 5 | 0 |
| Unknown types | 24/24 | 24/24 | 14/14 | 0 | 0 |
| Unknown types, no page numbers | 23/24 | 23/24 | 10/11 | 0 | 0 |
| Unknown types, no numbers, every page different | 13/24 | 13/24 | 2/13 | 3 | 0 |
| Known types with reworded titles | 3/27 | 3/27 | 0/12 | 0 | 0 |
| **Documents that mention other forms** | 17/27 | 27/27 | 11/11 | 10 | 0 |
| **First or last page missing** | 11/27 | 19/27 | 3/8 | 8 | 0 |
| **Blank page after some documents** | 15/27 | 27/27 | 21/21 | 12 | 0 |
| **Journal articles with running headers** | 6/15 | 15/15 | 11/11 | 0 | 0 |
| **Fax header and running number on every page** | 24/24 | 24/24 | 12/12 | 0 | 0 |
| Text with scanning errors (2-10% of letters) | 23/27 | 24/27 | 11/14 | 1 | 0 |
| Clean image scans | 27/27 | 27/27 | 12/12 | 0 | 0 |
| Ordinary office scans (tilt, blur, grain) | 27/27 | 27/27 | 12/12 | 0 | 0 |
| Heavily speckled scans | 0/27 | 0/27 | 0/13 | 0 | 0 |

## Check on packages the fixes were not tuned on

The rules were fixed while looking at the packages above, so those rows flatter
them. This compares old and new rules on 40 new packages per situation, using
the page text directly (no PDF reading or OCR).

| Situation | Fully right: before | now | Silent errors: before | now |
|---|---|---|---|---|
| Title repeated on every page | 183/360 | 356/360 | 504 | 2 |
| Whole bundle numbered | 0/360 | 353/360 | 40 (all) | 0 |
| Documents that mention other forms | 216/360 | 360/360 | 144 | 0 |
| First or last page missing | 220/360 | 274/360 | 56 | 2 |
| Blank pages | 186/360 | 360/360 | 174 | 0 |
| Total of these five | 805/1800 | 1703/1800 | 918 | 4 |
| Journal articles with running headers | 80/200 | 182/200 | 0 | 0 |
| Fax header on every page | 311/320 | 311/320 | 1 | 1 |

They come from the same generator, so they show the rules are not fitted to
particular files, not that they work on real ones. No other text
situation got more than two documents worse. Across all 16, silent errors are now
6 in 5,440 documents. (Articles are an unknown type, so they are always flagged.)

## How the fixed cases work now

1. **Bundle page numbers.** If other documents' titles appear in the middle of
   a "Page X of Y" run, the numbering is treated as a stamp on the bundle and ignored.
2. **Repeated titles.** The same title with the same tax year or period continues
   the document; a different one starts a new document. A W-2, 4506-T or letter
   starts a new one unless the page is labelled "Page 2" or later.
3. **Missing pages.** "Page 2 of 4" only joins a document whose numbering it
   continues. Otherwise it stands alone, flagged. Its type is usually unknown
   because the title page is gone, which is why this row cannot reach 27/27.
4. **Mentions.** A form's name counts only when its line reads like a title.
5. **Blank pages** stay with the document before them. The page image is checked,
   so a page that has ink but could not be read is flagged, not called blank.

6. **Loose pages.** When only a change of wording says a document ended, that
   document is flagged ("page 12 may belong to it"). The split itself is unchanged.
   The cost, on the new packages, was 78 more correct documents flagged (973 to 1,051).

7. **Repeated headers and printed page numbers.** A page with no title and no
   "Page X of Y" joins the document before it if both share a header and the
   printed numbers count up. A header alone also joins, with a doubt. If the header
   keeps its first line but not the rest (next article, same journal), a new
   document starts. Known titles always win, so a fax header does not merge forms.

Each flagged document now lists `review_reasons` in the manifest.

## What still fails

- **Continuation pages with new wording, no title and no page number** start a
  new document, because the fallback only compares word overlap with the previous
  page. Both halves are flagged, but a person has to join them.
- An unnumbered page that does share wording with the document before it is
  joined to it, unflagged, even if it is really a separate document.
- Two documents of the same type and period in a row, each with only titled
  pages, are joined (two people's Form 1040 for one year, for example).
- If one document lost its last page and the next lost its first, and the numbers
  happen to line up, they are joined.
- When left and right pages have different headers and the next article carries on
  the numbering, the split can land a page late. All 9 misplaced splits seen on new
  packages were like this.
- Reworded titles are not recognised, and heavy speckle makes OCR return nothing.
  Both are always flagged.

## Is the confidence score meaningful?

Better than before, but still not a probability. A document with a specific doubt
(a page may be missing, or belong to its neighbour) now never scores above 50%.
Across this test set:

| Confidence shown | Actually right: before | now |
|---|---|---|
| 85-100% | 43/55 (78%) | 45/53 (85%) |
| 70-84% | 202/299 (68%) | 242/249 (97%) |
| 60-69% | 21/22 (95%) | 23/23 (100%) |
| under 60% | 44/188 (23%) | 111/271 (41%) |

The 8 wrong ones at 85-100% have correct pages but are labelled "Unclassified":
the score there reflects the page numbers, not the type.

The review flag (in the manifest; the dashboard shows confidence instead) caught all 175 wrong outputs (before: 159 of 254, missing 95).
That will not hold on real files: a few still slipped through on the new packages.
Of the 301 outputs it flagged, 126 were actually fine (before: 55 of 214).
Some of those are right to flag, such as a document whose last page is missing.

## Real files tried

**A law review article** (27 pages with a cover sheet) was cut into 20 pieces before
headers and printed numbers were used, and is now split correctly in two.

**Bundles of public government PDFs.** `python benchmark/real_files.py` builds nine
bundles from real IRS, CFPB and Supreme Court PDFs (download links are in the
script). The same six files are reused, so these are not 56 independent tests.
"Before" is before the form rules below were fixed.

| Bundle | Fully right: before | now | Not flagged: before | now |
|---|---|---|---|---|
| Six documents, digital | 4/6 | 6/6 | 4 | 0 |
| Same, "Page X of Y" stamped on the whole bundle | 4/6 | 6/6 | 4 | 0 |
| Same, clean scan | 3/6 | 6/6 | 5 | 0 |
| Same, office scan | 4/6 | 6/6 | 4 | 0 |
| Same form twice in a row | 3/7 | 7/7 | 4 | 0 |
| 114-page court opinion between two forms | 1/3 | 2/3 | 2 | 0 |
| *Added after the fixes:* other copies of the W-2 | 2/6 | 5/6 | 5 | 0 |
| *Added after the fixes:* new order | 6/9 | 9/9 | 5 | 0 |
| *Added after the fixes:* new order, office scan | 3/7 | 6/7 | 4 | 0 |
| **Total** | **30/56** | **53/56** | **37** | **0** |

What was fixed:

1. **"Form 4506-T ... Page 2"** continues the form; a title with no "Page 2", or with
   "Page 1", after that starts the next copy. This also separates two 1040s in a row.
2. **Small print around titles.** A sentence that runs on ("... Tax Statement, with
   the SSA to") is no longer a title, and a title followed by small print still is.
3. **Notices on the back of a form** join it, with a doubt, if they name it twice.
4. **Scanned 1040s.** Common misreads of the title line are allowed for. The first
   page was recognised in 80 of 80 simulated office scans, 40 of them made
   after the rule was final.
5. W-2s and 4506-Ts are no longer assumed to be one page, so an unknown page after
   one lowers its confidence. On the made-up packages this put 132 more correct
   documents at 50% (1,386 to 1,518 of 5,440).

What still fails, all flagged:

- The court opinion comes out in five pieces, cut mostly where a new justice's
  opinion starts again at page 1. Left alone on purpose.
- The back of W-2 Copy C never names the W-2, so it is separated.
- The last page of the IRS guide was separated in one office scan.

**Older versions of the forms.** `python benchmark/real_files.py older` builds twelve
bundles from 12 IRS forms dated 2000 to 2024. "First try" is before any rule was
changed because of them; "now" is after fixing what they showed.

| | Fully right: first try | now | Not flagged: first try | now |
|---|---|---|---|---|
| Five digital bundles | 17/21 | 21/21 | 2 | 0 |
| Same, office scan | 13/21 | 21/21 | 5 | 0 |
| W-2 copies and page orders not used while fixing | 11/18 | 18/18 | 4 | 0 |

The last row scored 17/18 before one more scan problem it exposed was fixed. The rules
have now been adjusted to all of these forms, so a perfect score here is expected and
says little about forms that have not been tried.

What was fixed:

1. **W-2 titles** are recognised when split over two lines, including two scanned W-2s
   that the previous round of fixes had broken.
2. **"Corrected Wage and Tax Statement"** in the notices on a W-2's back is not a title.
3. **Smudged titles.** The form number in the small print ("OMB No. 1545-0008") also
   identifies a form. Forms W-2c and W-3 share the W-2's number, so they would be
   labelled W-2.
4. **A lost "Page 2".** A page whose first line is "Form 4506-T (Rev. 9-2015)" is
   treated as page 2 of that form.
5. **Schedules** headed "(Form 1040)" are their own type, Form_1040_Schedule. Only
   Schedule R has been tried on a real form.

On 128 new simulated scans of 16 form pages, 127 were read correctly.

**Filled-in forms.** `python benchmark/filled_forms.py` (about 3 minutes) runs the same
bundles, without the court opinion, with the IRS forms typed in using made-up details.
No rules were changed.

| | Fully right: blank | filled in | Not flagged: filled in |
|---|---|---|---|
| Digital | 63/64 | 62/64 | 0 |
| Scanned | 48/49 | 47/49 | 0 |

Two documents broke because of the filling, both flagged:

1. **The back of a 2020 W-2 (Copy C)** was separated. It never names the W-2 and had only
   just passed the wording check (0.138 against a cutoff of 0.12); typing dropped it to 0.107.
2. **A scanned 2024 Form 1040** was cut in two. OCR broke its title into "U.S. Indi" and
   "dual Income Tax Return", on separate lines.

On 128 filled scans, 123 pages were read correctly, against 126 for blank forms with the
same tilts. The difference is all in the front page of the 1040: 36/40 filled, 39/40
blank. The first line below the title ("For the year Jan. 1-Dec. 31") often survives
and is not used yet.

A PDF filled in on screen and saved, not printed, splits like a blank one: the typed text
shows in the split files, but the app does not read it.

Not covered: handwriting, signatures, stamps, and the 2005 W-2 (it has no fields to fill).

## Not covered

Other real documents, handwriting, rotated or shuffled pages, two documents on one
page, table extraction, and the trainable classifier.
