FROM python:3.15.2-alpine@sha256:5958ff510401d845cd39ae2c4a56503425026b4a9b344d86df5454918adbee79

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
