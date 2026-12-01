# syntax=docker/dockerfile:1
FROM node:22-slim AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
# Writes /app/src/rag_engine/api/ui_static (vite.config.ts outDir).
RUN npm run build

FROM python:3.12-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir uv==0.12.23
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
RUN uv sync --frozen --no-dev --extra all --no-install-project
COPY src ./src
COPY --from=web /app/src/rag_engine/api/ui_static ./src/rag_engine/api/ui_static
RUN uv sync --frozen --no-dev --extra all --no-editable

FROM python:3.12-slim
# Mount points must exist and belong to the runtime user: Docker initializes a new named volume
# from the image directory, so a missing /models would be created root-owned and unwritable.
RUN useradd --create-home --uid 10001 rag && mkdir -p /data /models && chown rag:rag /data /models
COPY --from=build --chown=rag:rag /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    RAG_ENGINE_DATA_DIR=/data \
    RAG_ENGINE_API__HOST=0.0.0.0 \
    HF_HUB_DISABLE_TELEMETRY=1
USER rag
WORKDIR /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3).status == 200 else 1)"
ENTRYPOINT ["rag-engine"]
CMD ["serve"]
