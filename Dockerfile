# syntax=docker/dockerfile:1
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.5.19 /uv /uvx /usr/local/bin/

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:${PATH}"

COPY pyproject.toml uv.lock ./
COPY packages ./packages

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && uv sync --frozen --no-dev --package dispatcher \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin snapshot \
    && chown -R snapshot:snapshot /app

ARG CODE_SHA=local
ENV CODE_SHA=${CODE_SHA}

USER snapshot

CMD ["python", "-m", "dispatcher.snapshot_task"]
