FROM python:3.12-slim
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

# Camelot is an optional second table reader and too heavy for a small server.
COPY requirements.txt .
RUN grep -v camelot requirements.txt > hosted.txt && pip install --no-cache-dir -r hosted.txt gunicorn

COPY . .
RUN useradd app && mkdir -p output && chown app output
USER app

# Rules for a public site; see "Putting it online" in the README.
ENV INFRRAGMENT_DELETE_AFTER_MINUTES=30 INFRRAGMENT_MAX_MB=20 INFRRAGMENT_MAX_PAGES=100 \
    INFRRAGMENT_GEMINI_DAILY_LIMIT=100 OMP_THREAD_LIMIT=1

# One worker: the daily Gemini count and the one-PDF-at-a-time rule live in its memory.
CMD exec gunicorn --bind "0.0.0.0:${PORT:-5050}" --workers 1 --threads 16 --timeout 300 app:app
