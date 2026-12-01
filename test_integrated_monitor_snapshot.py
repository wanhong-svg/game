import json
import tempfile
import time
import unittest
from pathlib import Path

import op7_fb_eb_pingbo_live_refresh as live
from op7_browser_session_bridge import BrowserSessionBridge


class IntegratedMonitorSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.out = Path(self.temp_dir.name)
        self.old_feeds = live.PINGBO_BROWSER_EVENT_FEEDS
        self.old_cache_file = live.PINGBO_CACHE_FILE
        self.old_captured_requests = live.CAPTURED_REQUESTS
        self.old_captured_origins = live.CAPTURED_ORIGINS
        live.PINGBO_BROWSER_EVENT_FEEDS = {
            "/sports-service/sv/mobile/odds-today": {
                "events": [{
                    "event_id": "pb-100",
                    "league": "NBA",
                    "home": "Home",
                    "away": "Away",
                }],
                "markets_by_event": {
                    "pb-100": {
                        "total-over": {
                            "market_type": "overUnder",
                            "side": "over",
                            "line": "210.5",
                            "decimal_odds": "1.91",
                        }
                    }
                },
                "last_response_at": "2026-12-02T00:00:00+00:00",
                "snapshot_captured_at": "2026-12-02T00:00:00+00:00",
                "http_status": 200,
            }
        }
        live.PINGBO_CACHE_FILE = None
        live.CAPTURED_REQUESTS = {}
        live.CAPTURED_ORIGINS = {}
        self.bridge = BrowserSessionBridge.__new__(BrowserSessionBridge)
        self.bridge.monitor_out_dir = self.out
        self.bridge.monitor_interval = 20
        self.bridge._monitor_last_refresh = 0.0
        self.bridge._monitor_last_fb_list = 0.0
        self.bridge._monitor_last_fb_odds = 0.0
        self.bridge._last_discovered_nba_events = [{
            "mid": "eb-200",
            "tn": "NBA",
            "mhn": "Home",
            "man": "Away",
        }]
        self.bridge._odds_responses = {}

    def tearDown(self):
        live.PINGBO_BROWSER_EVENT_FEEDS = self.old_feeds
        live.PINGBO_CACHE_FILE = self.old_cache_file
        live.CAPTURED_REQUESTS = self.old_captured_requests
        live.CAPTURED_ORIGINS = self.old_captured_origins
        self.temp_dir.cleanup()

    def test_persists_shared_session_eb_and_pingbo_snapshots(self):
        result = self.bridge.refresh_integrated_monitor(force=True)

        self.assertEqual(result["mode"], "shared_browser_session")
        self.assertEqual(result["eb_event_count"], 1)
        self.assertEqual(result["pingbo_event_count"], 1)
        self.assertEqual(result["pingbo_market_count"], 1)

        eb = json.loads((self.out / "EB_events_latest.json").read_text(encoding="utf-8"))
        pingbo = json.loads((self.out / "Pingbo_events_latest.json").read_text(encoding="utf-8"))
        status = json.loads((self.out / "Integrated_monitor_latest.json").read_text(encoding="utf-8"))

        self.assertEqual(eb["data"][0]["mid"], "eb-200")
        self.assertEqual(pingbo["data"]["events"][0]["event_id"], "pb-100")
        self.assertEqual(pingbo["data"]["markets"][0]["event_id"], "pb-100")
        self.assertEqual(status["data"]["mode"], "shared_browser_session")

    def test_respects_monitor_interval(self):
        self.bridge._monitor_last_refresh = time.monotonic()
        self.assertEqual(
            self.bridge.refresh_integrated_monitor(),
            {"status": "SKIPPED_INTERVAL"},
        )
        self.assertFalse((self.out / "Integrated_monitor_latest.json").exists())


if __name__ == "__main__":
    unittest.main()
