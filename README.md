# Infrragment

**[Try the live demo](https://infrragment.onrender.com/)** and click **Try a sample**; no sign-up needed.
It runs on a small free server, so it can take a while to wake up and the sample takes longer than on your own computer.
Please don't upload anything private: short text excerpts go to Google Gemini.

A working prototype that takes one large, undifferentiated multi-document PDF
and recovers the individual documents inside it — the exact start and end
page of every instance, including telling apart several documents of the
*same type* sitting back to back (e.g. three copies of the same form,
distinguished only by a date or reference number on each one) — then writes
each one out as its own PDF plus a machine-readable `manifest.json`. It also
extracts tables from bank statements and pay stubs, one CSV per table, joining
a table that runs across several pages.

**The sample, split and checked against its answer key** (all details are made up):

![Dashboard showing 8 of 8 sample documents split correctly, with a preview card for each](docs/sample-result.jpg)

**Each table is kept separate, can be downloaded as CSV, and is joined when it runs over several pages:**

![Table tab showing 21 transactions joined from a three-page bank statement](docs/tables.jpg)

## Where the approach comes from

The approach is adapted from the "Multi Page Document Classification using
Machine Learning and NLP" article (Qaisar Tanvir), which frames document
splitting as a page-level classification problem with three label types —
**First page**, **Last page**, and **Other (middle page)** of each document
class — followed by a post-processing pass that walks the predicted labels
and turns them into page ranges. This project re-implements that same
two-stage shape (classify → walk → range), but adapted to run with **zero
labeled training data**, since real labeled samples aren't something a
fresh prototype has access to on day one:

| Article's component | This project |
|---|---|
| OCR → text per page | `pdf_extract.py` (text layer first, OCR fallback only for image-only pages) |
| Doc2Vec text vectorizer | `vectorizer.py` — TF-IDF stand-in, same `fit`/`transform` shape so a real Doc2Vec model drops in later |
| Logistic Regression classifier over First/Last/Other | `page_classifier.py` — **two interchangeable classifiers**: a zero-data `HeuristicClassifier` (default) and a `TrainableClassifier` that is a direct re-implementation of the article's supervised pipeline for when labeled samples exist |
| Post-processing range-finding state machine | `boundary_detector.py` — generalized to also close out single-page document classes and back-to-back same-type instances |

## Why a heuristic default instead of training a model first

The article had 300+ labeled samples per document class to train Doc2Vec +
Logistic Regression. A fresh prototype doesn't have that, and won't have it
for a brand-new document set on day one either. So the default path
(`HeuristicClassifier`) needs no training data at all:

1. **Generic structural cue, checked first:** a `Page X of Y` footer is the
   single strongest, domain-independent signal for First/Other/Last role —
   most templated documents carry one. Numbering that runs across several
   documents (a stamp on the whole bundle) is detected and ignored.
2. **Per-type title signatures** (`doc_signatures.py`): a small, editable
   registry of regexes per document type — the zero-data equivalent of the
   article's "First Page Class". Add a new type by adding one entry.
3. **Running headers and printed page numbers** (`page_layout.py`): pages that
   share a header and count up (197, 198, 199) belong together.
4. **Unsupervised fallback:** for a document type with no known signature at
   all, a sharp drop in TF-IDF cosine similarity between consecutive pages is
   used as a generic "something changed here" boundary cue — the same idea
   the article used Doc2Vec embeddings for.

`TrainableClassifier` exists for the path where labeled samples do become
available — it is the article's pipeline (vectorize → Logistic Regression
over `DocType` / `DocType-last` / `Other` labels), included so the project
doesn't stop being useful once real training data shows up.

## Why this matters for efficiency at scale

The whole classify-and-split pass runs on TF-IDF + regex + a state machine —
no LLM calls, no GPU, no per-page embedding from a large hosted model. On the
synthetic demo package it runs in well under a second; the cost scales
roughly linearly with page count and stays cheap even at thousands of pages,
which matters once you're not just demoing on ten pages anymore.

## Quickstart

```bash
pip install -r requirements.txt

# 1. Generate a synthetic test document package + answer key
#    (no real-world data is used or required anywhere in this project)
python cli.py demo --out sample_data

# 2. Split it
python cli.py split sample_data/synthetic_loan_package.pdf -o sample_output

# 3. Score the result against the answer key
python cli.py evaluate sample_output/manifest.json sample_data/ground_truth.json \
    --source-pdf sample_data/synthetic_loan_package.pdf

# Or all three in one go:
python cli.py full-demo --out sample_output
```

To run it on your own PDF:

```bash
python cli.py split /path/to/your_document_package.pdf -o output_dir
```

Output directory contains one PDF per detected document instance, a
`manifest.json` describing every instance (type, page range, confidence,
whether it's flagged for manual review and why), and a CSV for each table (`_table_1.csv`,
`_table_2.csv`, ...) in any document whose type is registered in
`table_extractor.TABULAR_DOC_TYPES`. A table that runs over a page break is joined
into one file; different tables stay apart.

## Web dashboard

A small Flask API + static dashboard sits on top of the same pipeline, for
demoing without the command line.

```bash
cp .env.example .env   # optional — only needed for the LLM enrichment step below
python app.py          # serves the API and dashboard on http://localhost:5050
```

**Try a sample** on the start page splits a ready-made 13-page loan package (8
documents, all details made up) and compares the result with an answer key.
`python benchmark/make_sample.py` rebuilds it; that needs the IRS forms in
`benchmark/real/`, which are not in the repository.

Thumbnails need `poppler` (`brew install poppler` / `apt install poppler-utils`).

By default the server only accepts connections from your own computer and
debug mode is off. Two optional `.env` settings change that:

| Setting | Effect |
|---|---|
| `INFRRAGMENT_DEBUG=1` | turn on Flask debug mode and auto-reload |
| `INFRRAGMENT_HOST=0.0.0.0` | accept connections from other machines |

Don't use both together: Flask's debugger lets anyone who can reach the
server run code on it. There is also no login, so only open it to a network
you trust.

| Endpoint | What it does |
|---|---|
| `GET  /api/health` | liveness check |
| `GET  /api/config` | upload limits and what happens to files |
| `POST /api/upload` | run the pipeline on an uploaded PDF, return the manifest |
| `GET  /api/output/<sid>/manifest.json` | fetch a previous run's manifest |
| `GET  /api/output/<sid>/preview/<filename>` | stream a split-out PDF inline |
| `GET  /api/output/<sid>/thumbnail/<filename>` | PNG thumbnail of a split document's first page |
| `GET  /api/output/<sid>/table/<filename>` | a document's extracted table, as JSON |
| `GET  /` | the dashboard UI |

If `GEMINI_API_KEY` is set in `.env` (or your shell), Google's Gemini gives each
document a readable title and a folder. This sends a short text excerpt of every
document to Google, and the page tells visitors so. Packages already seen are not
sent again until the server restarts. Without a key, or if the call fails, documents
are named after their type and everything else works the same.

Never put the key in `.env.example` or any other file that goes to GitHub.

## Putting it online

The `Dockerfile` runs the app with gunicorn and installs `poppler` and `tesseract`.
On [Render](https://render.com), choose **New > Blueprint**, pick this repository,
and enter your Gemini key when asked. It is stored with Render, not in the code.

The Dockerfile also sets these rules for a public site. They are off when you run the
app on your own computer:

| Setting | In the Dockerfile | Effect |
|---|---|---|
| `INFRRAGMENT_DELETE_AFTER_MINUTES` | 30 | delete each upload and its results after this long |
| `INFRRAGMENT_MAX_MB` | 20 | largest PDF accepted |
| `INFRRAGMENT_MAX_PAGES` | 100 | most pages accepted |
| `INFRRAGMENT_GEMINI_DAILY_LIMIT` | 100 | Gemini calls per day; after that, type names are used |

The daily count is kept in memory, so it starts again if the server restarts. Set a
quota or budget on the key itself as well. PDFs are processed one at a time. In a local
test the app peaked at about 415 MB of memory with these limits.


## How boundary detection actually works

`page_classifier.py` labels every page `FIRST` / `OTHER` / `LAST` plus a
document type guess. `boundary_detector.py` then walks that list and tracks
one "currently open document." The key rules (see the module docstring for
the full reasoning):

- A `FIRST` page always closes whatever was previously open and starts a new
  document — this is what correctly splits several back-to-back same-type
  instances into separate ranges instead of merging them into one block.
- A `LAST` page closes the open document if the type matches; a type
  mismatch or an orphan `LAST` with nothing open is still resolved into a
  range, but flagged (`closing_reason`) so a human reviewer can see exactly
  where the page-level model was unsure, instead of it being silently
  merged away.
- Anything still open at the end of the file is closed at the last page —
  this is what correctly handles single-page document classes, which (per
  the article) never get a dedicated "last page" class in the first place.

## Project structure

```
cli.py                  entry point (demo / split / evaluate / full-demo)
app.py                  Flask REST API + dashboard server
requirements.txt
Dockerfile, render.yaml  for putting it online
dashboard/              static web dashboard (served by app.py)
src/
  pdf_extract.py         per-page text extraction + OCR fallback
  text_clean.py          lowercase / strip noise / stopwords (article's "Data cleaning" step)
  vectorizer.py           TF-IDF page vectorizer (Doc2Vec stand-in) + similarity helper
  doc_signatures.py       editable registry of document-type regex signatures
  page_classifier.py      HeuristicClassifier (default) + TrainableClassifier
  page_layout.py          running-header and printed-page-number clues
  boundary_detector.py    FIRST/OTHER/LAST -> page-range state machine
  pdf_splitter.py         writes per-document PDFs + manifest.json
  table_extractor.py      multi-page table stitching (secondary feature)
  pipeline.py             orchestrates the full split, optional LLM enrichment
  synth_data.py           synthetic test PDF + ground truth generator
  evaluate.py             scores a manifest against ground truth
tests/                  quick checks of the splitting rules
benchmark/              accuracy test and its results
sample_data/, sample_output/   generated by `python cli.py full-demo`
```

## Accuracy test

`python benchmark/benchmark.py` builds 60 made-up packages covering 20 situations
and scores the splitter on each. It is perfect on clean files and ordinary scans,
and weakest on documents with no page numbers whose pages share little wording. See
[benchmark/RESULTS.md](benchmark/RESULTS.md). It needs `poppler` and `tesseract`.

`benchmark/real_files.py` and `benchmark/filled_forms.py` do the same with real
government forms, blank and filled in.

`python -m unittest discover tests` checks the splitting rules in under a second.

## Honest limitations / what's next

- **OCR fallback is wired in but untuned** for real scan noise (skew,
  low-contrast, multi-column layouts) — it works (verified against a
  synthetic image-only page in testing), but a production version would want
  deskew/denoise preprocessing before OCR, or a dedicated OCR engine.
- **`doc_signatures.py` only knows the document types listed in it.** That's
  by design (it's the zero-training-data path), but it means recall on an
  unfamiliar document type depends entirely on the similarity-fallback path,
  which is weaker than a trained classifier — exactly why `TrainableClassifier`
  exists as the upgrade path once labeled samples are available.
- **Table extraction needs full grid lines.** Tables without them, scanned
  tables, and tables in types other than bank statements and pay stubs are
  missed. Tables are joined across pages by matching headings or, if those are
  not repeated, by matching column positions.
- **Mismatched/orphan boundary cases are surfaced, not resolved.** The
  `needs_review` flag in the manifest is the intended hook for a
  human-in-the-loop step, matching the confidence-threshold philosophy the
  article uses: let the model handle the confident majority, route the rest
  to a reviewer.