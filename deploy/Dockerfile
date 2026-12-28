# The API image. Build from the repository root: docker build -f deploy/Dockerfile -t pakka-api .
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/app/.models HOST=0.0.0.0 PORT=8000

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# The embedding model is part of the image, so the first question does not wait for a download.
COPY src/pakka/__init__.py src/pakka/settings.py src/pakka/
RUN PYTHONPATH=src python -c "from fastembed import TextEmbedding; from pakka.settings import Settings; \
TextEmbedding(Settings().embed_model)"
ENV HF_HUB_OFFLINE=1

COPY src src
COPY db db
COPY data data
COPY queries queries
COPY web web
RUN uv sync --frozen --no-dev && useradd --system pakka && chown -R pakka .models
USER pakka
EXPOSE 8000
CMD ["pakka-api"]
