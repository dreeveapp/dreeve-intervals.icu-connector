# intervals.icu-connector

Downloads your activities from [Intervals.icu](https://intervals.icu) and drops the original files (FIT, TCX, GPX) into the watch folder of [Dreeve](https://github.com/dreeveapp/dreeve).

## Why

The [Wahoo Cloud API does not return workouts created by third-party apps](https://cloud-api.wahooligan.com/) (see "Limitations"), so indoor sessions from apps such as Ride Cave never reach the [Wahoo connector](https://github.com/dreeveapp/dreeve-wahoo-connector). The Strava API requires a paid subscription since June 2026. Intervals.icu collects activities from many sources (Wahoo, Garmin, Ride Cave, Zwift, uploads, ...) and its free API serves the original files.

## How it works

- Every 30 minutes it lists your activities via `GET /api/v1/athlete/0/activities` and downloads new ones via `GET /api/v1/activity/{id}/file`.
- gz and zip files are unpacked. Files are written as `<date>_intervals_<id>.<ext>` via a temporary `.part` file plus rename, so Dreeve never reads a half-written file.
- Downloaded IDs are kept in `state.json`, because Dreeve deletes files from the watch folder after importing them.
- Skipped: activities Intervals.icu got from Strava (the API does not serve them), manual entries without a file, and the sources listed in `INTERVALS_SKIP_SOURCES`.
- Dreeve skips a file when an activity with the same start time and sport type already exists, so overlaps with earlier imports are harmless.

Only the Python standard library is used.

## Setup

1. In Intervals.icu go to Settings → Developer Settings and create an API key.
2. Add the service to the Dreeve `docker-compose.yml`:

```yaml
  dreeve-intervals-connector:
    image: ghcr.io/toastienergy/intervals.icu-connector:latest
    container_name: dreeve-intervals-connector
    restart: unless-stopped
    environment:
      INTERVALS_API_KEY: your-api-key
      INTERVALS_SYNC_SINCE: "2026-01-01"
    volumes:
      - ./watch:/data/watch
      - ./intervals:/data/state
```

Mount the same host folder that Dreeve mounts as `/var/www/watch`.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `INTERVALS_API_KEY` | | API key from Intervals.icu |
| `INTERVALS_API_KEY_FILE` | | Read the key from this file instead |
| `INTERVALS_ATHLETE_ID` | `0` | `0` means the owner of the key |
| `INTERVALS_SYNC_SINCE` | | First run only: fetch activities from this date (`YYYY-MM-DD`) |
| `INTERVALS_INITIAL_DAYS` | `30` | First run without `INTERVALS_SYNC_SINCE`: days to fetch |
| `INTERVALS_LOOKBACK_DAYS` | `7` | Later runs re-check this many days before the last successful sync |
| `INTERVALS_SYNC_INTERVAL_MINUTES` | `30` | Pause between runs |
| `INTERVALS_SKIP_SOURCES` | | Comma-separated sources to ignore, e.g. `GARMIN_CONNECT,ZWIFT` |
| `WATCH_DIR` | `/data/watch` | Target folder |
| `STATE_FILE` | `/data/state/state.json` | Downloaded IDs |
| `RUN_ONCE` | `false` | Run a single sync and exit |
| `LOG_LEVEL` | `INFO` | Python log level |

The image runs as root inside the container, which maps to your user under rootless Docker. With rootful Docker, set `user: "1000:1000"` (or your UID) so the files in the watch folder belong to you. It also works with `read_only: true` and `cap_drop: [ALL]`.

## Development

```sh
python -m unittest discover -s tests -v
```

## License

MIT
