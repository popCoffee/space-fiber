# Space-fiber CEO: Claude Code (Fable 5.2) running as a long-lived agent with subagents. Build from the repo root:
#   docker build --platform linux/amd64 -f infra/ceo.Dockerfile -t spacefiber-ceo .
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates jq gnupg nodejs npm \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /usr/share/keyrings/gh.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/gh.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/gh.list \
 && apt-get update && apt-get install -y --no-install-recommends gh && rm -rf /var/lib/apt/lists/*
RUN npm install -g @anthropic-ai/claude-code && claude --version
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /bin/uv
RUN useradd -m -u 1000 ceo && mkdir -p /work && chown ceo /work
COPY scripts/ceo-loop.sh scripts/agent-job.sh /usr/local/bin/
USER ceo
ENV PYTHONUNBUFFERED=1 DISABLE_AUTOUPDATER=1 UV_CACHE_DIR=/work/.uv-cache UV_LINK_MODE=copy
CMD ["/usr/local/bin/ceo-loop.sh"]
