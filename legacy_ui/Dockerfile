# syntax=docker/dockerfile:1.7
# The zero-build fallback UI. Tiny: Jinja2 templates and an httpx client, nothing else.
FROM python:3.14-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

RUN pip install --no-cache-dir \
      "fastapi>=0.115" "uvicorn[standard]" "jinja2>=3.1" "httpx>=0.27" "python-multipart>=0.0.9" && \
    useradd --create-home --uid 10001 astra

WORKDIR /app
COPY --chown=astra:astra . ./legacy_ui
USER astra

EXPOSE 8080
CMD ["uvicorn", "legacy_ui.app:app", "--host", "0.0.0.0", "--port", "8080"]
