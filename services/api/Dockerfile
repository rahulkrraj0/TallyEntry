FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv/api

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
    && install -d /usr/share/keyrings \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --dearmor -o /usr/share/keyrings/postgresql.gpg \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/keyrings/postgresql.gpg] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/postgresql.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && apt-get purge -y --auto-remove curl gnupg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-engine.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Optional bank statement engine: docker build --build-arg WITH_BANK_ENGINE=true --build-context ... (see INTEGRATION.md).
# Text-PDF statements only; add OCR packages in requirements-engine.txt for scanned ones.
ARG WITH_BANK_ENGINE=false
RUN if [ "$WITH_BANK_ENGINE" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends poppler-utils && rm -rf /var/lib/apt/lists/* \
      && pip install --no-cache-dir -r requirements-engine.txt; \
    fi

COPY app ./app

# The in-memory connection registry is single-process only.
# Keep --workers 1 until connector routing moves to Redis (see README).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
