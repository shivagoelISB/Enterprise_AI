# ============================================================
# Enterprise AI Platform
# Base: Python 3.11-slim  |  On-premise, no external calls
# ============================================================
ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim AS base

# --- Build-time config ---
ARG APP_ENV=production
ENV APP_ENV=${APP_ENV} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# --- OS dependencies ---
# Both dev and prod include tesseract for OCR on embedded PDF images.
# Prod additionally includes build-essential, ffmpeg, libgl for
# full multimodal processing (video, audio, advanced image).
RUN if [ "$APP_ENV" = "development" ]; then \
      apt-get update && apt-get install -y --no-install-recommends \
        libpq-dev \
        tesseract-ocr \
        tesseract-ocr-ara \
        curl \
        ca-certificates \
        gnupg \
      && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
      && apt-get install -y --no-install-recommends nodejs \
      && npm install -g promptfoo@0.121.5 \
      && apt-get clean && rm -rf /var/lib/apt/lists/*; \
    else \
      apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        libgl1 \
        libglib2.0-0 \
        tesseract-ocr \
        tesseract-ocr-ara \
        ffmpeg \
        curl \
        ca-certificates \
        gnupg \
      && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
      && apt-get install -y --no-install-recommends nodejs \
      && npm install -g promptfoo@0.121.5 \
      && apt-get clean && rm -rf /var/lib/apt/lists/*; \
    fi

# --- Non-root user for security ---
RUN groupadd --gid 1001 appgroup && \
    useradd --uid 1001 --gid appgroup --no-create-home --shell /bin/bash appuser

# ============================================================
# Stage: dependencies
# ============================================================
FROM base AS deps

WORKDIR /build

# Copy requirements first to leverage layer caching
COPY requirements.txt requirements.dev.txt ./

# Install into a virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Install from internal PyPI mirror if configured, else default index
# Dev uses requirements.dev.txt (no torch/speechbrain/opencv — saves ~6 GB)
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN if [ "$APP_ENV" = "development" ]; then \
      pip install --timeout=300 --retries=10 --index-url ${PIP_INDEX_URL} -r requirements.dev.txt; \
    else \
      pip install --timeout=300 --retries=10 --index-url ${PIP_INDEX_URL} -r requirements.txt; \
    fi

# ============================================================
# Stage: final runtime image
# ============================================================
FROM base AS runtime

WORKDIR /app

# Copy virtual environment from deps stage
COPY --from=deps /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy application source
COPY src/ ./src/
COPY tests/ ./tests/
COPY evals/ ./evals/

# Pre-download embedding model at build time so it's available without internet at runtime
ENV HF_HOME=/cache/huggingface \
    TRANSFORMERS_CACHE=/cache/huggingface \
    HF_HUB_DISABLE_XET=1
RUN mkdir -p /cache/huggingface && \
    chown -R appuser:appgroup /cache && \
    chown -R appuser:appgroup /app

USER appuser

# Pre-download embedding model at build time (production only).
# In development, sentence-transformers is not installed (requirements.dev.txt),
# and embeddings are handled by the pipeline scripts run on the host.
RUN if [ "$APP_ENV" != "development" ]; then \
      python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('paraphrase-multilingual-MiniLM-L12-v2')"; \
    fi

# Health check — calls the internal /health endpoint
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

EXPOSE 8000

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]
