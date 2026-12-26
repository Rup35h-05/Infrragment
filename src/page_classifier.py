"""
page_classifier.py
-------------------
Implements the article's "Machine Learning Classes" idea: every page is
classified as one of

    FIRST   - opens a document (a "DocType" class)
    LAST    - closes a multi-page document (a "DocType-last" class)
    OTHER   - a middle page of whatever document is currently open
    BLANK   - an empty page; it stays with the document before it

Two interchangeable classifiers are provided:

  HeuristicClassifier
      No labeled data required. Combines the generic "Page X of Y" footer
      cue with the per-type title signatures in doc_signatures.py, and
      falls back to embedding-similarity change-point detection
      (consecutive_similarities) for document types with no fixed
      template (e.g. free-text borrower letters). This is the default --
      it is what makes the project runnable on day one, on an unfamiliar
      file, with no training set.

  TrainableClassifier
      A direct re-implementation of the article's training pipeline:
      DocEmbeddingVectorizer (TF-IDF stand-in for Doc2Vec) + multinomial
      LogisticRegression over (DocType, DocType-last, Other) labels,
      trained from a CSV of (page_text, ml_class) rows exactly like the
      article's "Page Text" / "ML Class" columns. Use this once you have
      real labeled samples; it will typically out-perform the heuristic
      path the same way the article reports (~93-94% accuracy) because it
      learns document-specific vocabulary instead of relying on a fixed
      regex list.

Both return the same output shape so the rest of the pipeline (boundary
detection) doesn't care which one produced it.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np
from sklearn.linear_model import LogisticRegression

from . import doc_signatures as sig
from .page_layout import PageLinks
from .vectorizer import DocEmbeddingVectorizer, consecutive_similarities

SIMILARITY_BOUNDARY_THRESHOLD = 0.12  # below this -> treat as a new document
MIN_MENTIONS_TO_JOIN = 2  # notices on the back of a form keep naming the form


@dataclass
class PagePrediction:
    page_number: int
    role: str  # "FIRST" | "OTHER" | "LAST" | "BLANK"
    doc_type: str
    confidence: float
    note: str = ""  # why a person should check this document, if they should


@dataclass
class _OpenDoc:
    """What the classifier knows about the document it is currently inside."""

    doc_type: str
    key: str | None = None  # e.g. tax year or statement period
    pages: int = 1
    number: int = 0  # last "Page X" seen, 0 if it has no page numbers
    total: int = 0
    label: int = 1  # last "Page N" printed without a total
    untitled_pages: bool = False
    finished: bool = False
    positions: list[int] = field(default_factory=list)  # 0-based, blanks left out


def _is_new_instance(
    doc: _OpenDoc, doc_type: str, key: str | None, label: int | None = None
) -> tuple[bool, str]:
    """Does a title on this page open a new document, or repeat the open one's?

    Returns (is_new, note); the note is set when the page alone can't settle it.
    """
    if doc_type != doc.doc_type or (key and doc.key and key != doc.key):
        return True, ""
    # Forms print their name on every page: "Form 4506-T (Rev. 4-2025) Page 2".
    if label and label > doc.label:
        return False, ""
    if label or doc.label > 1:  # back to page 1, or to an unlabelled first page
        return True, ""
    if sig.DOC_TYPES[doc_type].get("one_title_per_document") or (key and key != doc.key):
        return True, ""
    if doc.untitled_pages:
        # Titles repeat on every page or on none, so one coming back after
        # an untitled page is a new document, even with the same period.
        return True, "same title and period as the document before it" if key else ""
    if key or doc.key:
        return False, ""
    return False, "title repeats with nothing to tell the copies apart"


def _find_bundle_stamps(page_texts, titles, labels, sims) -> tuple[set[tuple[int, int]], dict[int, str]]:
    """Find "Page 7 of 24" numbering that counts the bundle, not a document.

    Pages in one numbering run share (total, number - position). If documents
    clearly start in the middle of a run, the run is a stamp on the bundle.
    Returns the stamped runs and any review notes by page index.
    """
    runs = defaultdict(list)
    for i, text in enumerate(page_texts):
        for cur, total in set(sig.page_numbers(text)):
            runs[(total, cur - i)].append(i)

    stamps, notes = set(), {}
    pages_with_text = sum(1 for t in page_texts if t.strip())
    for run, members in runs.items():
        whole_file = len(members) >= 3 and len(members) >= 0.8 * pages_with_text
        doc, starts = None, []
        for i in members:
            key = sig.extract_instance_key(titles[i], page_texts[i]) if titles[i] else None
            own_first_page = any(cur == 1 and (total, cur - i) != run
                                 for cur, total in sig.page_numbers(page_texts[i]))
            if doc is None:
                doc = _OpenDoc(titles[i] or "Unclassified", key)
            elif own_first_page or (
                titles[i] and _is_new_instance(doc, titles[i], key, labels[i])[0]
            ):
                starts.append(i)
                doc = _OpenDoc(titles[i] or "Unclassified", key)
            elif not titles[i]:
                doc.untitled_pages = True
            doc.label = labels[i] or doc.label
        if len(starts) >= 2 or (starts and whole_file):
            stamps.add(run)
            if len(starts) == 1:
                notes[starts[0]] = "page numbers continue from the document before it"
        elif starts:
            notes[starts[0]] = "another document's title appears partway through"
        elif whole_file and any(sims[i] < SIMILARITY_BOUNDARY_THRESHOLD for i in members[1:]):
            notes[members[0]] = "page numbers cover the whole file, which may hold several documents"
    return stamps, notes


def _page_labels(texts: list[str]) -> list[int | None]:
    """Each page's "Page N", or nothing if N just counts pages of the whole file."""
    labels = [sig.page_label(t) for t in texts]
    offsets = Counter(n - i for i, n in enumerate(labels) if n)
    pages_with_text = sum(1 for t in texts if t.strip())
    if offsets and pages_with_text >= 3 and offsets.most_common(1)[0][1] >= 0.8 * pages_with_text:
        return [None] * len(texts)
    return labels


def _title_starts(titles, texts, labels) -> set[int]:
    """Pages where a known type's title opens a document, judged by titles alone."""
    starts, doc = set(), None
    for i, title in enumerate(titles):
        if title:
            key = sig.extract_instance_key(title, texts[i])
            if doc is None or _is_new_instance(doc, title, key, labels[i])[0]:
                starts.add(i)
                doc = _OpenDoc(title, key)
            doc.label = labels[i] or doc.label
        elif doc:
            doc.untitled_pages = True
    return starts


def _similarities(page_texts: list[str]) -> np.ndarray:
    vectors = DocEmbeddingVectorizer().fit(page_texts).transform(page_texts)
    return consecutive_similarities(vectors)


class HeuristicClassifier:
    """Zero-training-data classifier (see module docstring)."""

    def classify(
        self, page_texts: list[str], blank_pages: frozenset[int] = frozenset()
    ) -> list[PagePrediction]:
        """`blank_pages` holds 1-based numbers of pages known to be empty."""
        if not page_texts:
            return []
        titles = [sig.match_doc_type(t) for t in page_texts]
        stamps, notes = _find_bundle_stamps(
            page_texts, titles, _page_labels(page_texts), _similarities(page_texts))

        # Forget bundle stamps: they say nothing about the documents inside,
        # and shared footer words would make unrelated pages look alike.
        numbers, texts = [], []
        for i, text in enumerate(page_texts):
            own = [(c, t) for c, t in sig.page_numbers(text) if (t, c - i) not in stamps]
            numbers.append(own[-1] if own else None)
            texts.append(sig.PAGE_OF_PATTERN.sub(
                lambda m: "" if (int(m[2]), int(m[1]) - i) in stamps else m[0], text))

        blank = {i for i in range(len(texts)) if i + 1 in blank_pages and not numbers[i]}
        solid = [i for i in range(len(texts)) if i not in blank]
        # Compare each page with the last one that had anything on it.
        sims = dict(zip(solid, _similarities([texts[i] for i in solid]))) if solid else {}

        labels = _page_labels(texts)
        title_starts = _title_starts(titles, texts, labels)
        links = PageLinks(texts, solid, title_starts)

        preds: list[PagePrediction] = []
        doc: _OpenDoc | None = None
        last: PagePrediction | None = None  # latest page of the open document

        def add(i: int, role: str, doc_type: str, confidence: float, note: str = "") -> None:
            nonlocal last
            last = PagePrediction(i + 1, role, doc_type, confidence, note or notes.get(i, ""))
            preds.append(last)
            doc.positions.append(i)

        def start(i: int, doc_type: str, confidence: float, note: str = "", number=None) -> None:
            nonlocal doc
            if doc and doc.total and not doc.finished:
                last.note = last.note or f"ends at page {doc.number} of {doc.total}"
            cur, total = number or (0, 0)
            doc = _OpenDoc(doc_type, sig.extract_instance_key(doc_type, texts[i]),
                           number=cur, total=total, finished=bool(total) and cur == total)
            add(i, "FIRST", doc_type, confidence, note)

        for i, text in enumerate(texts):
            if i in blank:
                preds.append(PagePrediction(i + 1, "BLANK", "Blank", 1.0))
                continue
            title, number = titles[i], numbers[i]
            alike = sims[i] >= SIMILARITY_BOUNDARY_THRESHOLD

            if number:
                cur, total = number
                if cur == 1:
                    start(i, title or "Unclassified", 0.9, number=number)
                    continue
                follows = bool(doc) and doc.total == total and cur > doc.number
                # An unnumbered cover page may come before "Page 2 of 4".
                after_cover = (bool(doc) and not doc.total and cur == doc.pages + 1 and alike
                               and not sig.DOC_TYPES.get(doc.doc_type, {}).get("one_title_per_document"))
                if not (follows or after_cover):
                    start(i, title or "Unclassified", 0.4,
                          f"starts at page {cur} of {total}", number)
                    continue
                note = ""
                if after_cover:
                    note = "first page has no page number"
                elif cur > doc.number + 1:
                    note = f"jumps from page {doc.number} to page {cur} of {total}"
                doc.number, doc.total, doc.finished = cur, total, cur == total
                doc.pages += 1
                add(i, "LAST" if cur == total else "OTHER", doc.doc_type,
                    0.9 if cur == total else 0.7, note)
                continue

            if title:
                key = sig.extract_instance_key(title, text)
                label = labels[i]
                is_new, note = _is_new_instance(doc, title, key, label) if doc else (True, "")
                if is_new and doc and not doc.finished and links.continues(i, doc.positions)[0] == "yes":
                    # The title wins, but the layout says otherwise.
                    note = "header and page numbers continue from the document before it"
                    last.note = last.note or f"page {i + 1} may belong to it"
                if is_new or doc.finished:
                    if label and label > 1:
                        note = note or f"starts at page {label}"
                    start(i, title, 0.75, note)
                    doc.label = label or 1
                else:
                    if label and label > i - doc.positions[0] + 1:
                        note = note or f"jumps from page {doc.pages} to page {label}"
                    doc.label = label or doc.label
                    doc.pages += 1
                    doc.number += 1 if doc.total else 0
                    add(i, "OTHER", title, 0.75, note)
                continue

            # No page number or title (free text, or a continuation page).
            # Pages still owed to "Page 1 of 3" belong to it; otherwise look for
            # a running header and page numbers that count up, and failing that
            # fall back to the unsupervised similarity-drop signal.
            owed = bool(doc) and bool(doc.total) and not doc.finished
            verdict, why = "", ""
            if doc and not doc.finished and not owed:
                verdict, why = links.continues(i, doc.positions)
                if not verdict and not alike and sig.mentions(doc.doc_type, text) >= MIN_MENTIONS_TO_JOIN:
                    verdict, why = "maybe", "joined only because it keeps naming this form"
            if verdict == "yes":
                doc.pages += 1
                doc.untitled_pages = True
                add(i, "OTHER", doc.doc_type, 0.8)
            elif verdict == "maybe" and not alike:
                doc.pages += 1
                doc.untitled_pages = True
                add(i, "OTHER", doc.doc_type, 0.5, why)
            elif verdict == "changed":
                last.note = last.note or why
                start(i, "Unclassified", 0.4, why)
            elif doc and not doc.finished and (alike or owed):
                doc.pages += 1
                doc.untitled_pages = True
                if owed:
                    doc.number += 1
                    doc.finished = doc.number >= doc.total
                add(i, "OTHER", doc.doc_type, 0.5,
                    "" if alike else "a page in the middle has no page number")
            else:
                # Only a change of wording says the open document ended here,
                # so have a person check that this page isn't its next one.
                if doc and not doc.finished:
                    last.note = last.note or f"page {i + 1} may belong to it"
                start(i, "Unclassified", 0.4)

        return preds


class TrainableClassifier:
    """Supervised TF-IDF + Logistic Regression classifier (article re-implementation).

    Train with `fit(page_texts, ml_classes)` where `ml_classes` are labels
    like "Form_1040", "Form_1040-last", "Other" -- exactly the
    DocumentIdentifierID / "-last" / "Other" scheme from the article.
    """

    def __init__(self):
        self.vectorizer = DocEmbeddingVectorizer()
        self.clf = LogisticRegression(max_iter=1000)
        self._fitted = False

    def fit(self, page_texts: list[str], ml_classes: list[str]) -> "TrainableClassifier":
        X = self.vectorizer.fit_transform(page_texts)
        self.clf.fit(X, ml_classes)
        self._fitted = True
        return self

    def classify(
        self, page_texts: list[str], blank_pages: frozenset[int] = frozenset()
    ) -> list[PagePrediction]:
        if not self._fitted:
            raise RuntimeError("Call fit() before classify(), or load a saved model.")
        X = self.vectorizer.transform(page_texts)
        probs = self.clf.predict_proba(X)
        classes = self.clf.classes_
        preds = []
        for i, row in enumerate(probs):
            if i + 1 in blank_pages:
                preds.append(PagePrediction(i + 1, "BLANK", "Blank", 1.0))
                continue
            best_idx = int(np.argmax(row))
            label = classes[best_idx]
            confidence = float(row[best_idx])
            if label == "Other":
                role, doc_type = "OTHER", "Other"
            elif label.endswith("-last"):
                role, doc_type = "LAST", label[: -len("-last")]
            else:
                role, doc_type = "FIRST", label
            preds.append(PagePrediction(i + 1, role, doc_type, confidence))
        return preds

    def save(self, path: str) -> None:
        import joblib

        joblib.dump({"vectorizer": self.vectorizer, "clf": self.clf}, path)

    @classmethod
    def load(cls, path: str) -> "TrainableClassifier":
        import joblib

        obj = cls()
        data = joblib.load(path)
        obj.vectorizer = data["vectorizer"]
        obj.clf = data["clf"]
        obj._fitted = True
        return obj
