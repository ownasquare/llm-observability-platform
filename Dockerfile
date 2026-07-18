# syntax=docker/dockerfile:1.7
FROM ghcr.io/astral-sh/uv:0.8.17 AS uv

FROM python:3.12.10-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    HOME=/tmp \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

RUN groupadd --gid 10001 traceledger \
    && useradd --uid 10001 --gid traceledger --no-create-home --shell /usr/sbin/nologin traceledger \
    && mkdir -p /app \
    && chown traceledger:traceledger /app

COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app

COPY --chown=traceledger:traceledger pyproject.toml uv.lock README.md alembic.ini ./
COPY --chown=traceledger:traceledger .streamlit ./.streamlit
COPY --chown=traceledger:traceledger alembic ./alembic
COPY --chown=traceledger:traceledger scripts ./scripts
COPY --chown=traceledger:traceledger src ./src
RUN --mount=type=cache,id=traceledger-uv,target=/tmp/.cache/uv,sharing=locked \
    uv sync --frozen --no-dev --no-editable

USER traceledger
EXPOSE 8011 8511

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8011/health/ready', timeout=3).read()"]

CMD ["python", "scripts/start_api.py"]
