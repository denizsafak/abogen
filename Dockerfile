# Multi-stage build for Abogen (React SPA + FastAPI single-core server)

FROM node:22-slim AS frontend-build

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04

ENV PYTHONDONTWRITEBYTECODE=1 \
  PYTHONUNBUFFERED=1 \
  VIRTUAL_ENV=/opt/venv \
  PATH=/opt/venv/bin:$PATH

RUN apt-get update \
  && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3 \
    python3-venv \
    python3-pip \
    ffmpeg \
    libsndfile1 \
    libgl1 \
    libglib2.0-0 \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv "$VIRTUAL_ENV"

WORKDIR /app

COPY pyproject.toml README.md ./
RUN pip install uv

# Copy package sources and built frontend assets before installing the
# project so the wheel contains abogen/ (including VERSION, static assets
# and bundled audio.cpp model specs).
COPY abogen ./abogen
COPY --from=frontend-build /build/abogen/adapters/http/static /app/abogen/adapters/http/static

RUN uv pip install --system . \
    https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl \
  && uv pip install --system "mutagen>=1.47.0"

ENV ABOGEN_HOST=0.0.0.0 \
  ABOGEN_PORT=8808

EXPOSE 8808

VOLUME ["/data"]

ENV ABOGEN_UPLOAD_ROOT=/data/uploads \
  ABOGEN_OUTPUT_DIR=/data/outputs \
  ABOGEN_TEMP_DIR=/data/cache

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

RUN useradd -m -u 1000 abogen \
    && mkdir -p /data/uploads /data/outputs /data/cache /data/voice-cache \
    && chown -R abogen:abogen /data /app

USER abogen

ENTRYPOINT ["/entrypoint.sh"]
# The container binds 0.0.0.0 (ABOGEN_HOST above), so the server refuses
# to start without a sign-in token. --random-auth-token generates one
# once and persists it in the settings dir (/config volume); open the
# sign-in URL printed in `docker compose logs` once per browser. Set
# ABOGEN_AUTH_TOKEN to supply your own token instead (it takes
# precedence), or override the command with --no-auth only on trusted
# networks.
CMD ["abogen-server", "--random-auth-token"]
