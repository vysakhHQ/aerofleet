# syntax=docker/dockerfile:1

FROM python:3.13-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.lock.txt pyproject.toml ./
RUN pip install -r requirements.lock.txt

COPY app ./app
RUN pip install --no-deps .

FROM python:3.13-slim AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --system --gid 10001 aerofleet \
    && useradd --system --uid 10001 --gid aerofleet --create-home aerofleet

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=aerofleet:aerofleet alembic.ini ./
COPY --chown=aerofleet:aerofleet alembic ./alembic
COPY --chown=aerofleet:aerofleet app ./app
COPY --chown=aerofleet:aerofleet scripts ./scripts

USER aerofleet

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready', timeout=3).read()"

# Single worker matches the in-process TelemetryBroadcaster and offline detector.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
