# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip && \
    pip install .

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TMPDIR=/tmp \
    PATH="/opt/venv/bin:$PATH" \
    API_HOST=0.0.0.0 \
    API_PORT=8000 \
    CONFIG_FILE=/app/config.yaml \
    FIXTURES_DIR=/app/fixtures \
    DATABASE_URL=sqlite:////app/data/monitor_live.db \
    DAILY_STATS_OUTPUT_DIR=/app/output/daily_stats

WORKDIR /app

RUN groupadd --gid 10001 plk && \
    useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin plk && \
    mkdir -p /app/data /app/output && \
    chown -R 10001:10001 /app/data /app/output

COPY --from=builder /opt/venv /opt/venv
COPY config.yaml ./config.yaml
COPY fixtures ./fixtures
COPY src ./src

RUN chown -R 10001:10001 /app/config.yaml /app/fixtures /app/src

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"]

CMD ["uvicorn", "plk_monitor.main:create_asgi_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-server-header"]
