FROM python:3.13-slim@sha256:7ce4b6dfe35e55397b7cda544f8a13f191b7ae28dc5aad71fe664dbc9bc2623f

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Collect immutable admin/API static assets at build time. A build-only key is
# sufficient because it never enters the final runtime environment.
RUN SECRET_KEY=build-only-not-a-runtime-secret DEBUG=True \
    python manage.py collectstatic --noinput \
    && addgroup --system app \
    && adduser --system --ingroup app app \
    && chown -R app:app /app

# Ollama is a separate service (see docker-compose.yml) — this image is the
# API tier only, so it can scale independently of the LLM host.
ENV DJANGO_SETTINGS_MODULE=backend.settings
EXPOSE 8000

USER app

# Migrations are a one-shot release job in docker-compose.yml, never run by
# every API replica. Exec form preserves SIGTERM for Gunicorn graceful drain.
CMD ["gunicorn", "backend.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "60", "--graceful-timeout", "30", "--access-logfile", "-"]
