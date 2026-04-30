# API + portal estático na mesma origem (fetch /api/... funciona sem CORS extra).
FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml README.md ./
COPY app ./app
COPY sql ./sql
COPY scripts ./scripts

RUN pip install --no-cache-dir --upgrade pip setuptools wheel && \
    pip install --no-cache-dir .

# Render injeta PORT em runtime; desenvolvimento local pode usar 8000.
CMD ["/bin/sh", "-c", "python scripts/bootstrap_db.py && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
