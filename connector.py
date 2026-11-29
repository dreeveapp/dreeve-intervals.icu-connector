#!/usr/bin/env python3
"""Intervals.icu -> Dreeve watch folder.

Polls the Intervals.icu API (personal API key), downloads the original
activity files (FIT/TCX/GPX) and drops them into Dreeve's watch folder.
Only the Python standard library is used.
"""

import base64
import datetime as dt
import gzip
import io
import json
import logging
import os
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

VERSION = "1.0.0"

log = logging.getLogger("intervals-connector")

SUPPORTED_EXTENSIONS = ("fit", "tcx", "gpx")
NO_FILE_SOURCES = {"STRAVA", "MANUAL"}
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    f"Chrome/130.0 Safari/537.36 intervals.icu-connector/{VERSION}"
)


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


def env(name, default=None):
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def load_config():
    key = env("INTERVALS_API_KEY")
    key_file = env("INTERVALS_API_KEY_FILE")
    if not key and key_file:
        with open(key_file, encoding="utf-8") as fh:
            key = fh.read().strip()
    if not key:
        raise SystemExit("INTERVALS_API_KEY or INTERVALS_API_KEY_FILE must be set")

    since = env("INTERVALS_SYNC_SINCE")
    if since:
        dt.date.fromisoformat(since)

    skip_sources = {
        s.strip().upper()
        for s in (env("INTERVALS_SKIP_SOURCES", "") or "").split(",")
        if s.strip()
    }

    return {
        "api_base": env("INTERVALS_API_BASE", "https://intervals.icu").rstrip("/"),
        "athlete_id": env("INTERVALS_ATHLETE_ID", "0"),
        "api_key": key,
        "watch_dir": env("WATCH_DIR", "/data/watch"),
        "state_file": env("STATE_FILE", "/data/state/state.json"),
        "interval_minutes": float(env("INTERVALS_SYNC_INTERVAL_MINUTES", "30")),
        "lookback_days": int(env("INTERVALS_LOOKBACK_DAYS", "7")),
        "initial_days": int(env("INTERVALS_INITIAL_DAYS", "30")),
        "since": since,
        "skip_sources": skip_sources,
        "run_once": (env("RUN_ONCE", "false") or "false").lower() in ("1", "true", "yes"),
    }


class IntervalsClient:
    def __init__(self, api_base, api_key, timeout=60):
        self.api_base = api_base
        token = base64.b64encode(f"API_KEY:{api_key}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}", "User-Agent": USER_AGENT}
        self.timeout = timeout

    def _get(self, path, params=None, accept="application/json"):
        url = self.api_base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for attempt in range(3):
            req = urllib.request.Request(url, headers={**self.headers, "Accept": accept})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                body = e.read()[:300].decode("utf-8", "replace")
                e.close()
                if e.code == 429 and attempt < 2:
                    wait = int(e.headers.get("Retry-After") or 60)
                    log.warning("Rate limited by Intervals.icu, waiting %ss", wait)
                    time.sleep(min(wait, 900))
                    continue
                if e.code >= 500 and attempt < 2:
                    time.sleep(10 * (attempt + 1))
                    continue
                raise ApiError(e.code, body) from None
            except urllib.error.URLError as e:
                if attempt < 2:
                    time.sleep(10 * (attempt + 1))
                    continue
                raise ApiError(0, str(e.reason)) from None
        raise ApiError(0, "retries exhausted")

    def list_activities(self, athlete_id, oldest):
        fields = "id,start_date_local,type,source,name,file_type"
        raw = self._get(
            f"/api/v1/athlete/{urllib.parse.quote(str(athlete_id))}/activities",
            {"oldest": oldest, "fields": fields},
        )
        data = json.loads(raw or b"[]")
        if not isinstance(data, list):
            raise ApiError(0, f"unexpected response: {str(data)[:200]}")
        return data

    def download_original(self, activity_id):
        return self._get(
            f"/api/v1/activity/{urllib.parse.quote(str(activity_id))}/file",
            accept="*/*",
        )


def unpack(data, hint=None):
    """Return (bytes, extension) for a supported file, decompressing gz/zip."""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = [
                n for n in zf.namelist()
                if n.rsplit(".", 1)[-1].lower() in SUPPORTED_EXTENSIONS
                or n.lower().endswith((".fit.gz", ".tcx.gz", ".gpx.gz"))
            ]
            if not members:
                raise ValueError("zip without fit/tcx/gpx file")
            name = members[0]
            inner = zf.read(name)
        return unpack(inner, name.lower().removesuffix(".gz").rsplit(".", 1)[-1])

    if len(data) >= 12 and data[8:12] == b".FIT":
        return data, "fit"
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(b"<") or head.startswith(b"<?xml"):
        if b"<trainingcenterdatabase" in data[:4096].lower():
            return data, "tcx"
        if b"<gpx" in data[:4096].lower():
            return data, "gpx"
    if hint and hint.lower() in SUPPORTED_EXTENSIONS:
        return data, hint.lower()
    raise ValueError("unknown file format")


def load_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
    except FileNotFoundError:
        state = {}
    state.setdefault("done", {})
    state.setdefault("last_sync", None)
    return state


def save_state(path, state):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def write_atomic(directory, filename, data):
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, f".{filename}.part")
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, os.path.join(directory, filename))


def oldest_date(cfg, state, today):
    if state.get("last_sync"):
        last = dt.date.fromisoformat(state["last_sync"][:10])
        return last - dt.timedelta(days=cfg["lookback_days"])
    if cfg["since"]:
        return dt.date.fromisoformat(cfg["since"])
    return today - dt.timedelta(days=cfg["initial_days"])


def sync_once(cfg, client, state):
    today = dt.date.today()
    oldest = oldest_date(cfg, state, today)

    activities = client.list_activities(cfg["athlete_id"], oldest.isoformat())
    log.info("Intervals.icu returned %d activities since %s", len(activities), oldest)

    stats = {"new": 0, "known": 0, "skipped": 0, "errors": 0}
    for act in sorted(activities, key=lambda a: a.get("start_date_local") or ""):
        act_id = str(act.get("id") or "")
        source = (act.get("source") or "").upper()
        if not act_id:
            continue
        if act_id in state["done"]:
            stats["known"] += 1
            continue
        if source in NO_FILE_SOURCES or "_note" in act:
            stats["skipped"] += 1
            log.debug("Skipping %s (source %s, no file via API)", act_id, source or "?")
            continue
        if source in cfg["skip_sources"]:
            stats["skipped"] += 1
            continue

        label = f"{act_id} {act.get('start_date_local', '')} {act.get('type', '')} [{source}]"
        try:
            raw = client.download_original(act_id)
            data, ext = unpack(raw, act.get("file_type"))
        except ApiError as e:
            if e.status in (403, 404):
                log.warning("No original file for %s (%s), not retrying", label, e)
                state["done"][act_id] = {"status": "no_file", "at": now_iso()}
                save_state(cfg["state_file"], state)
                stats["skipped"] += 1
            else:
                log.error("Download failed for %s: %s (retry next run)", label, e)
                stats["errors"] += 1
            continue
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            log.error("Unusable file for %s: %s (not retrying)", label, e)
            state["done"][act_id] = {"status": "bad_file", "at": now_iso(), "error": str(e)}
            save_state(cfg["state_file"], state)
            stats["errors"] += 1
            continue

        date_part = (act.get("start_date_local") or "unknown")[:10]
        filename = f"{date_part}_intervals_{act_id}.{ext}"
        write_atomic(cfg["watch_dir"], filename, data)
        state["done"][act_id] = {"status": "downloaded", "file": filename, "at": now_iso()}
        save_state(cfg["state_file"], state)
        stats["new"] += 1
        log.info("Downloaded %s -> %s (%d bytes)", label, filename, len(data))
        time.sleep(0.3)

    if stats["errors"] == 0:
        state["last_sync"] = now_iso()
        save_state(cfg["state_file"], state)
    log.info(
        "Sync done: %d new, %d already downloaded, %d skipped, %d errors",
        stats["new"], stats["known"], stats["skipped"], stats["errors"],
    )
    return stats


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def main():
    logging.basicConfig(
        level=(env("LOG_LEVEL", "INFO") or "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    cfg = load_config()
    client = IntervalsClient(cfg["api_base"], cfg["api_key"])
    log.info(
        "intervals.icu-connector %s: athlete %s, watch dir %s, every %s min",
        VERSION, cfg["athlete_id"], cfg["watch_dir"], cfg["interval_minutes"],
    )
    while True:
        state = load_state(cfg["state_file"])
        try:
            sync_once(cfg, client, state)
        except ApiError as e:
            if e.status in (401, 403):
                log.error("Intervals.icu rejected the API key (%s)", e)
            else:
                log.error("Sync failed: %s", e)
        except Exception:
            log.exception("Unexpected error during sync")
        if cfg["run_once"]:
            return
        time.sleep(cfg["interval_minutes"] * 60)


if __name__ == "__main__":
    main()
