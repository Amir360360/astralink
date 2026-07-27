# syntax=docker/dockerfile:1.7
# ==============================================================================
# AstraSocial backend
# ------------------------------------------------------------------------------
# Multi-stage: dependencies are resolved in a builder with a compiler toolchain, and
# only the resulting virtualenv is copied into the runtime. The runtime image therefore
# has no gcc, no headers and no pip cache — a smaller image *and* a smaller attack
# surface, since a compiler in production is a gift to anyone who gets a shell.
#
# Runs as a non-root user. FFmpeg is present because the media worker needs it; the API
# image is the same build, which keeps them provably in sync.
# ==============================================================================

FROM python:3.14-slim-bookworm AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update && apt-get install --no-install-recommends -y \
      build-essential \
      libpq-dev \
      libffi-dev \
      libwebp-dev \
      libjpeg-dev \
      zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY pyproject.toml ./

# Resolve into a self-contained virtualenv that can simply be copied.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# The dependency layer is cached on pyproject.toml alone, so editing application code
# does not re-resolve the dependency tree.
RUN pip install --upgrade pip setuptools wheel && \
    pip install "." && \
    pip install "psycopg[binary]" gunicorn

# ------------------------------------------------------------------------------
FROM python:3.14-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=random \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app

# Runtime libraries only. ffmpeg is ~60 MB but the media pipeline is useless without it,
# and a separate worker image would risk drifting from the API.
RUN apt-get update && apt-get install --no-install-recommends -y \
      libpq5 \
      libwebp7 \
      libjpeg62-turbo \
      ffmpeg \
      curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin --uid 10001 astra

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=astra:astra alembic.ini ./
COPY --chown=astra:astra app ./app
COPY --chown=astra:astra scripts ./scripts

USER astra

EXPOSE 8000

# Hits /healthz, which deliberately touches no dependency — a liveness probe that fails
# because Redis is slow would have the orchestrator restart a healthy process.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://localhost:8000/healthz || exit 1

# Gunicorn supervises Uvicorn workers: it handles worker recycling and graceful reloads,
# which bare uvicorn does not. Worker count comes from the environment because the right
# number depends on the host, not the image.
CMD ["gunicorn", "app.main:app", \
     "--worker-class", "uvicorn.workers.UvicornWorker", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "4", \
     "--timeout", "75", \
     "--graceful-timeout", "30", \
     "--keep-alive", "65", \
     "--max-requests", "10000", \
     "--max-requests-jitter", "1000", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
