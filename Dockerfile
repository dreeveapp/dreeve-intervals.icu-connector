FROM python:3.15.3-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b

LABEL org.opencontainers.image.title="intervals.icu-connector" \
      org.opencontainers.image.description="Downloads Intervals.icu activity files into the Dreeve watch folder" \
      org.opencontainers.image.source="https://github.com/dreeveapp/dreeve-intervals.icu-connector" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    WATCH_DIR=/data/watch \
    STATE_FILE=/data/state/state.json

COPY connector.py /app/connector.py

VOLUME ["/data/watch", "/data/state"]

ENTRYPOINT ["python", "/app/connector.py"]
