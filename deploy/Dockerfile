# The Green Buffet, as one image: the API and the built front end together.
# Two stages, so the finished image carries no Node and no build tools.

FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
# The image serves the screens and the API together, so the API is alongside them.
ENV VITE_API_BASE_URL=/api/v1
RUN npm run build

FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

# pg_dump for the backup button. It must be at least the server's version
# (Render runs PostgreSQL 18; Debian's own client is older and refuses), so it
# comes from the PostgreSQL project's apt repository.
ARG PG_MAJOR=18
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-${PG_MAJOR} \
    && apt-get purge -y gnupg && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/ ./backend/
COPY --from=frontend /build/dist ./frontend/dist

# The server runs as this user; the entrypoint starts as root only to make
# the uploads folder on Render's disk writable, then switches to it.
RUN useradd --create-home --shell /usr/sbin/nologin greenbuffet \
    && mkdir -p backend/uploads backups \
    && chown -R greenbuffet:greenbuffet /srv
COPY deploy/entrypoint.sh /usr/local/bin/gb-entrypoint
ENV MALLOC_ARENA_MAX=2

WORKDIR /srv/backend
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD curl -fsS http://localhost:${PORT:-8000}/api/v1/health || exit 1

ENTRYPOINT ["gb-entrypoint"]
# Render sets PORT. One worker fits 512 MB (load test, 3 Dec 2026). Render's
# edge is the only thing that connects, so its forwarded headers are trusted.
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips '*' --timeout-graceful-shutdown 20"]
