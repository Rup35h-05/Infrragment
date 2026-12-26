"""
app.py
------
Infrragment — Flask REST API.

Endpoints
---------
GET  /api/health
GET  /api/config                            → upload limits and what happens to files
POST /api/upload                           → run pipeline, return manifest
GET  /api/output/<sid>/manifest.json       → fetch manifest JSON
GET  /api/output/<sid>/preview/<filename>  → stream a split PDF (inline)
GET  /api/output/<sid>/thumbnail/<filename>→ PNG thumbnail of page-1
GET  /api/output/<sid>/table/<filename>    → table rows as JSON (from CSV)
GET  /                                     → serve dashboard/index.html
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from pypdf import PdfReader

from src.page_classifier import HeuristicClassifier
from src.pipeline import run_pipeline

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("infrragment")

app = Flask(__name__, static_folder="dashboard", static_url_path="")
CORS(app)

OUTPUT_ROOT = Path("output")
OUTPUT_ROOT.mkdir(exist_ok=True)

GEMINI_API_KEY: str | None = os.getenv("GEMINI_API_KEY")

# Limits for a public site (set in the Dockerfile). Unset or 0 = no limit, and
# files are kept, which is what you want on your own computer.
DELETE_AFTER_MINUTES = int(os.getenv("INFRRAGMENT_DELETE_AFTER_MINUTES") or 0)
MAX_MB = int(os.getenv("INFRRAGMENT_MAX_MB") or 0)
MAX_PAGES = int(os.getenv("INFRRAGMENT_MAX_PAGES") or 0)
if MAX_MB:
    app.config["MAX_CONTENT_LENGTH"] = MAX_MB * 1024 * 1024

# One PDF at a time, so that several uploads together can't run out of memory.
_processing = threading.Lock()
MAX_WAIT_SECONDS = 60


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

SESSION_ID = re.compile(r"[0-9a-f]{32}")


def _session_dir(sid: str) -> Path:
    return OUTPUT_ROOT / sid


def _manifest_path(sid: str) -> Path:
    return _session_dir(sid) / "manifest.json"


def _is_expired(session_dir: Path) -> bool:
    if not DELETE_AFTER_MINUTES:
        return False
    try:
        return time.time() - (session_dir / "source.pdf").stat().st_mtime > DELETE_AFTER_MINUTES * 60
    except FileNotFoundError:
        return True


def _delete_expired() -> None:
    for d in OUTPUT_ROOT.iterdir():
        # Only folders this app made for an upload.
        if d.is_dir() and SESSION_ID.fullmatch(d.name) and _is_expired(d):
            shutil.rmtree(d, ignore_errors=True)
            logger.info("Deleted an expired upload")


def _delete_expired_forever() -> None:
    while True:
        try:
            _delete_expired()
        except Exception:
            logger.exception("Could not delete expired uploads")
        time.sleep(60)


def _require_session(sid: str) -> Path:
    d = _session_dir(sid)
    if not SESSION_ID.fullmatch(sid) or not d.exists() or _is_expired(d):
        abort(404, description="This result was not found. It may have been deleted.")
    return d


def _require_document(sid: str, filename: str) -> Path:
    """A split PDF listed in this upload's manifest; nothing else can be fetched."""
    d = _require_session(sid)
    try:
        documents = json.loads(_manifest_path(sid).read_text())["documents"]
    except FileNotFoundError:
        abort(404, description="Manifest not found.")
    if filename not in {doc["file"] for doc in documents} or not (d / filename).exists():
        abort(404, description="PDF not found.")
    return d / filename


def _check_pdf(path: Path) -> None:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            abort(400, description="This PDF needs a password. Remove it and try again.")
        pages = len(reader.pages)
    except HTTPException:
        raise
    except Exception:
        abort(400, description="This file could not be read as a PDF.")
    if MAX_PAGES and pages > MAX_PAGES:
        abort(400, description=f"This PDF has {pages} pages. The limit here is {MAX_PAGES}.")


def _generate_thumbnail(pdf_path: Path, thumb_path: Path) -> bool:
    """Render page 1 of *pdf_path* to a PNG at *thumb_path*. Returns True on success."""
    try:
        from pdf2image import convert_from_path
        images = convert_from_path(str(pdf_path), size=1320, first_page=1, last_page=1)
        if images:
            images[0].save(str(thumb_path), "PNG")
            return True
    except Exception as exc:
        logger.warning("Thumbnail generation failed for %s: %s", pdf_path.name, exc)
    return False


# ---------------------------------------------------------------------------
# Routes — static dashboard
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return send_from_directory("dashboard", "index.html")


# ---------------------------------------------------------------------------
# Routes — API
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "service": "infrragment"})


@app.get("/api/config")
def config():
    """What the page tells visitors before they upload."""
    return jsonify({
        "ai_titles": bool(GEMINI_API_KEY),
        "delete_after_minutes": DELETE_AFTER_MINUTES,
        "max_mb": MAX_MB,
        "max_pages": MAX_PAGES,
    })


@app.post("/api/upload")
def upload():
    """Accept a single PDF, run the pipeline, return the manifest."""
    if "file" not in request.files:
        abort(400, description="No file field in request.")
    f = request.files["file"]
    if not f.filename or not f.filename.lower().endswith(".pdf"):
        abort(400, description="Only PDF files are accepted.")

    sid = uuid.uuid4().hex
    session_dir = _session_dir(sid)
    session_dir.mkdir(parents=True, exist_ok=True)

    # Save the uploaded PDF
    upload_path = session_dir / "source.pdf"
    f.save(str(upload_path))

    # Override original filename in the manifest for a clean display name
    original_name = f.filename

    waited = False
    try:
        _check_pdf(upload_path)
        waited = _processing.acquire(timeout=MAX_WAIT_SECONDS)
        if not waited:
            abort(503, description="The site is busy with another PDF. Please try again in a minute.")
        classifier = HeuristicClassifier()
        manifest = run_pipeline(
            pdf_path=str(upload_path),
            output_dir=str(session_dir),
            classifier=classifier,
            extract_tables=True,
            gemini_api_key=GEMINI_API_KEY,
        )
        # Patch the source filename to show the real uploaded name
        manifest["source_pdf"] = original_name
        manifest["session_id"] = sid

        # Re-write manifest with patched source name
        with open(session_dir / "manifest.json", "w") as mf:
            json.dump(manifest, mf, indent=2)

        # Pre-generate thumbnails for all split docs (best-effort, non-blocking)
        for entry in manifest.get("documents", []):
            pdf_file = session_dir / entry["file"]
            thumb_file = session_dir / (entry["file"].replace(".pdf", "_thumb.png"))
            if pdf_file.exists() and not thumb_file.exists():
                _generate_thumbnail(pdf_file, thumb_file)

        return jsonify(manifest)

    except HTTPException:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise
    except Exception:
        logger.exception("Pipeline failed for session %s", sid)
        shutil.rmtree(session_dir, ignore_errors=True)
        abort(500, description="Something went wrong while processing this PDF.")
    finally:
        if waited:
            _processing.release()


@app.get("/api/output/<sid>/manifest.json")
def get_manifest(sid: str):
    _require_session(sid)
    mp = _manifest_path(sid)
    if not mp.exists():
        abort(404, description="Manifest not found.")
    with open(mp) as mf:
        return jsonify(json.load(mf))


@app.get("/api/output/<sid>/preview/<path:filename>")
def preview_pdf(sid: str, filename: str):
    """Stream a split PDF for inline browser preview."""
    fp = _require_document(sid, filename)
    return send_file(
        str(fp.resolve()),
        mimetype="application/pdf",
        as_attachment=False,
        download_name=filename,
    )


@app.get("/api/output/<sid>/thumbnail/<path:filename>")
def thumbnail(sid: str, filename: str):
    """Return a PNG thumbnail for a split PDF. Generates on-demand if missing."""
    pdf_path = _require_document(sid, filename)
    thumb_path = pdf_path.with_name(filename.replace(".pdf", "_thumb.png"))

    if not thumb_path.exists():
        _generate_thumbnail(pdf_path, thumb_path)

    if not thumb_path.exists():
        abort(404, description="Thumbnail could not be generated.")

    return send_file(str(thumb_path.resolve()), mimetype="image/png")


@app.get("/api/output/<sid>/table/<path:filename>")
def get_table(sid: str, filename: str):
    """One extracted table: rows as JSON, or the CSV itself with ?download=1."""
    d = _require_session(sid)
    # Only files the manifest lists as tables, so nothing else can be fetched here.
    with open(_manifest_path(sid)) as mf:
        listed = {t["file"] for doc in json.load(mf)["documents"] for t in doc.get("tables", [])}
    csv_path = d / filename
    if filename not in listed or not csv_path.exists():
        abort(404, description="Table not found.")

    if request.args.get("download"):
        return send_file(str(csv_path.resolve()), mimetype="text/csv", as_attachment=True, download_name=filename)
    with open(csv_path, newline="") as cf:
        return jsonify({"rows": list(csv.reader(cf))})


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------

@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(500)
@app.errorhandler(503)
def handle_error(e):
    return jsonify({"error": str(e.description)}), e.code


@app.errorhandler(413)
def too_large(e):
    return jsonify({"error": f"This PDF is too large. The limit here is {MAX_MB} MB."}), 413


if DELETE_AFTER_MINUTES:
    threading.Thread(target=_delete_expired_forever, daemon=True).start()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # Safe by default: local connections only, debugger off (see README).
    app.run(
        debug=os.getenv("INFRRAGMENT_DEBUG") == "1",
        port=5050,
        host=os.getenv("INFRRAGMENT_HOST") or "127.0.0.1",
    )
