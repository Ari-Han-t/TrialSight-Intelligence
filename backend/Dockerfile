FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/opt/models \
    APP_ENV=production

WORKDIR /app

# Dependencies first (cached layer). The pinned wheels (PyMuPDF, onnxruntime, psycopg[binary])
# ship manylinux builds, so no compiler is needed.
COPY requirements.txt .
RUN pip install --prefer-binary -r requirements.txt

# Bake the embedding model into the image so the first request does not download it.
# The cross-encoder reranker is only fetched at runtime when RERANK_ENABLED=true.
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
RUN python -c "from fastembed import TextEmbedding; list(TextEmbedding(model_name='${EMBEDDING_MODEL}').embed(['warm up']))"

COPY . .

# Non-root runtime user; the model cache must stay readable (and writable for the optional reranker).
# UID 1000 because Hugging Face Spaces runs containers as that user.
RUN useradd --system --no-create-home --uid 1000 appuser \
    && chown -R appuser:appuser /opt/models
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1

# Migrations use the direct (non-pooled) Neon host; run them before serving.
CMD ["sh", "-c", "alembic upgrade head && uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
