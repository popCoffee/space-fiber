# Template image for a Python tool in this repo. Build context is the repo root.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY ground/ ground/
COPY your_package/ your_package/
RUN useradd -u 1000 -m app && chown -R app /app
USER app
ENV PYTHONUNBUFFERED=1
CMD ["/app/.venv/bin/python", "-m", "your_package"]
