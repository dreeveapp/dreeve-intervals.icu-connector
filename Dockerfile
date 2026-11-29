FROM python:3.15.2-alpine@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd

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
