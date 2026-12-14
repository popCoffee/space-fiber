FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "httpx>=0.27" "websockets>=13"
COPY ground/ ground/
COPY astro/ astro/
COPY gnc/ gnc/
COPY daemon/ daemon/
COPY data/catalog.json data/catalog.json
ENV PYTHONUNBUFFERED=1 SP_DB=/data/ground.db STATUS_PORT=8080 DAEMON_LIVE=0
VOLUME /data
EXPOSE 8080
CMD ["python", "-m", "ground.supervisor"]
