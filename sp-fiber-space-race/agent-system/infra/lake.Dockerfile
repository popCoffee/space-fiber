# Space-fiber Data Lake (collector + pay-per-query API). Build from the repo root:
#   docker build --platform linux/amd64 -f infra/lake.Dockerfile -t spacefiber-lake .
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY ground/__init__.py ground/config.py ground/client.py ground/
COPY lake/ lake/
COPY agents/ agents/
ENV LAKE_DATA_DIR=/work LAKE_PORT=8090 PYTHONUNBUFFERED=1
EXPOSE 8090
CMD ["/app/.venv/bin/python", "-m", "lake"]
