# syntax=docker/dockerfile:1
# OushodhSathi API (FastAPI) on port 8000. SQLite lives in /app/var unless DATABASE_URL points at Postgres.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    OUSHODH_DB=/app/var/oushodh.db \
    OLLAMA_DISABLED=1 \
    EMBEDDINGS_DISABLED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt
RUN useradd --create-home --uid 10001 app && mkdir -p /app/var && chown app:app /app/var
COPY --chown=app:app . .
USER app
EXPOSE 8000
VOLUME ["/app/var"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ['PORT'], timeout=4)" || exit 1
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
