# Pip Voice Gateway. Build context: apps/gateway.
FROM python:3.12.16-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /usr/local/bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libgomp1 \
    && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

RUN useradd --uid 10001 --create-home pvg \
    && mkdir -p /data /models \
    && chown pvg:pvg /data /models
USER pvg

ARG GIT_COMMIT=unknown
ENV PATH=/app/.venv/bin:$PATH \
    PVG_GIT_COMMIT=$GIT_COMMIT \
    PVG_DB_PATH=/data/telemetry.sqlite \
    PVG_MODELS_DIR=/models \
    HF_HOME=/models/hf

CMD ["python", "-m", "pip_gateway.setup_models"]
