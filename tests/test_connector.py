import base64
import gzip
import io
import json
import logging
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import connector  # noqa: E402

KEY = "test-key"
FIT = bytes([14, 0x20, 0x5C, 0x08, 0x10, 0, 0, 0]) + b".FIT" + b"\x00\x00" + b"\x01" * 50
TCX = b'<?xml version="1.0"?>\n<TrainingCenterDatabase xmlns="x"></TrainingCenterDatabase>'
GPX = b'<?xml version="1.0"?>\n<gpx version="1.1"></gpx>'


def zipped(name, data):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, data)
    return buf.getvalue()


FILES = {"i1": FIT, "i2": gzip.compress(FIT), "i3": zipped("ride.fit", FIT), "i4": TCX}
ACTIVITIES = [
    {"id": "i1", "start_date_local": "2026-11-20T18:00:00", "type": "VirtualRide", "source": "OAUTH_CLIENT"},
    {"id": "i2", "start_date_local": "2026-11-21T18:00:00", "type": "Ride", "source": "WAHOO"},
    {"id": "i3", "start_date_local": "2026-11-22T18:00:00", "type": "VirtualRide", "source": "UPLOAD"},
    {"id": "i4", "start_date_local": "2026-11-23T18:00:00", "type": "Run", "source": "UPLOAD"},
    {"id": "i5", "start_date_local": "2026-11-24T18:00:00", "type": "Ride", "source": "UPLOAD"},
    {"id": "123456", "source": "STRAVA", "_note": "STRAVA activities are not available via the API"},
    {"id": "i6", "start_date_local": "2026-11-25T10:00:00", "type": "Ride", "source": "MANUAL"},
]


class FakeIntervals(BaseHTTPRequestHandler):
    calls = []
    rate_limited = set()

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        type(self).calls.append(self.path)
        expected = "Basic " + base64.b64encode(f"API_KEY:{KEY}".encode()).decode()
        if self.headers.get("Authorization") != expected:
            return self._send(401, b'{"status":401,"error":"Unauthorized"}')
        if "/activities?" in self.path:
            return self._send(200, json.dumps(ACTIVITIES).encode())
        activity_id = self.path.split("/activity/")[1].split("/")[0]
        if activity_id == "i3" and "i3" not in type(self).rate_limited:
            type(self).rate_limited.add("i3")
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.end_headers()
            return None
        if activity_id in FILES:
            return self._send(200, FILES[activity_id])
        return self._send(404, b'{"error":"not found"}')

    def _send(self, status, body):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)


class UnpackTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(connector.unpack(FIT), (FIT, "fit"))
        self.assertEqual(connector.unpack(gzip.compress(FIT)), (FIT, "fit"))
        self.assertEqual(connector.unpack(zipped("a.fit", FIT)), (FIT, "fit"))
        self.assertEqual(connector.unpack(zipped("a.tcx.gz", gzip.compress(TCX))), (TCX, "tcx"))
        self.assertEqual(connector.unpack(TCX), (TCX, "tcx"))
        self.assertEqual(connector.unpack(GPX), (GPX, "gpx"))

    def test_unknown(self):
        with self.assertRaises(ValueError):
            connector.unpack(b"not an activity file")
        with self.assertRaises(ValueError):
            connector.unpack(zipped("notes.txt", b"x"))


class SyncTest(unittest.TestCase):
    def setUp(self):
        FakeIntervals.calls = []
        FakeIntervals.rate_limited = set()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeIntervals)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {
            "INTERVALS_API_BASE": f"http://127.0.0.1:{self.server.server_port}",
            "INTERVALS_API_KEY": KEY,
            "INTERVALS_SYNC_SINCE": "2026-11-01",
            "WATCH_DIR": os.path.join(self.tmp.name, "watch"),
            "STATE_FILE": os.path.join(self.tmp.name, "state", "state.json"),
        }
        self.sleep = mock.patch.object(connector.time, "sleep")
        self.sleep.start()
        logging.disable(logging.CRITICAL)

    def tearDown(self):
        logging.disable(logging.NOTSET)
        self.sleep.stop()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def run_sync(self, **extra):
        with mock.patch.dict(os.environ, {**self.env, **extra}, clear=False):
            cfg = connector.load_config()
        client = connector.IntervalsClient(cfg["api_base"], cfg["api_key"])
        state = connector.load_state(cfg["state_file"])
        return connector.sync_once(cfg, client, state), cfg

    def test_full_sync_and_rerun(self):
        stats, cfg = self.run_sync()
        self.assertEqual(stats, {"new": 4, "known": 0, "skipped": 3, "errors": 0})
        files = sorted(os.listdir(cfg["watch_dir"]))
        self.assertEqual(files, [
            "2026-11-20_intervals_i1.fit",
            "2026-11-21_intervals_i2.fit",
            "2026-11-22_intervals_i3.fit",
            "2026-11-23_intervals_i4.tcx",
        ])
        for name in files:
            with open(os.path.join(cfg["watch_dir"], name), "rb") as fh:
                self.assertEqual(fh.read(), TCX if name.endswith(".tcx") else FIT)
        self.assertIn("oldest=2026-11-01", FakeIntervals.calls[0])
        self.assertFalse(any("/activity/123456" in c or "/activity/i6" in c for c in FakeIntervals.calls))

        state = connector.load_state(cfg["state_file"])
        self.assertEqual(state["done"]["i5"]["status"], "no_file")
        self.assertIsNotNone(state["last_sync"])

        for name in files:
            os.remove(os.path.join(cfg["watch_dir"], name))
        stats, _ = self.run_sync()
        self.assertEqual(stats["new"], 0)
        self.assertEqual(os.listdir(cfg["watch_dir"]), [])

    def test_skip_sources(self):
        stats, cfg = self.run_sync(INTERVALS_SKIP_SOURCES="wahoo, upload")
        self.assertEqual(stats["new"], 1)
        self.assertEqual(os.listdir(cfg["watch_dir"]), ["2026-11-20_intervals_i1.fit"])

    def test_wrong_key(self):
        with self.assertRaises(connector.ApiError) as ctx:
            self.run_sync(INTERVALS_API_KEY="wrong")
        self.assertEqual(ctx.exception.status, 401)

    def test_key_file(self):
        path = os.path.join(self.tmp.name, "key")
        with open(path, "w") as fh:
            fh.write(KEY + "\n")
        with mock.patch.dict(os.environ, {**self.env, "INTERVALS_API_KEY": "", "INTERVALS_API_KEY_FILE": path}):
            self.assertEqual(connector.load_config()["api_key"], KEY)


if __name__ == "__main__":
    unittest.main()
