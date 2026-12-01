import json
import tempfile
import unittest
from pathlib import Path

from pingbo_incremental_cache import PingboFeedCache
from op7_fb_eb_venue_mapper import extract_pingbo_events


def event(eid, line=213.5, over="-105", under="-109", offline=False, unavailable=False):
    return {"event_id": str(eid), "_raw_event": {"id": eid, "periods": {
        "0": {"overUnder": [{"lineId": 100, "points": str(line), "overOdds": over,
            "underOdds": under, "offline": offline, "unavailable": unavailable}]}}}}


class PingboIncrementalCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = PingboFeedCache()
        self.cache.apply("/today", True, 1, [event(1), event(2)], response_at="t1")

    def test_empty_delta_preserves_cache_and_odds_time(self):
        r = self.cache.apply("/today", False, 2, [], response_at="t2")
        self.assertEqual(r["action"], "preserve_empty_delta")
        self.assertEqual(len(r["events"]), 2)
        self.assertEqual(r["events"]["1"]["markets"][("overUnder", "0", "100")]["odds_updated_at"], "t1")
        self.assertEqual(r["last_response_at"], "t2")

    def test_incremental_only_changes_one_event_market(self):
        self.cache.apply("/today", False, 2, [event(1, over="-110")], response_at="t2")
        self.assertEqual(self.cache.sources["/today"]["events"]["2"]["markets"][("overUnder", "0", "100")]["odds_updated_at"], "t1")
        self.assertEqual(self.cache.sources["/today"]["events"]["1"]["markets"][("overUnder", "0", "100")]["odds_updated_at"], "t2")

    def test_full_snapshot_replaces_only_source(self):
        self.cache.apply("/live", True, 1, [event(9)], response_at="x1")
        self.cache.apply("/today", True, 3, [event(1)], response_at="t3")
        self.assertEqual(set(self.cache.sources["/today"]["events"]), {"1"})
        self.assertEqual(set(self.cache.sources["/live"]["events"]), {"9"})

    def test_status_is_preserved(self):
        self.cache.apply("/today", False, 2, [event(1, offline=True, unavailable=True)], response_at="t2")
        m = self.cache.sources["/today"]["events"]["1"]["markets"][("overUnder", "0", "100")]
        self.assertTrue(m["offline"])
        self.assertTrue(m["unavailable"])

    def test_version_only_does_not_mark_odds_updated(self):
        self.cache.apply("/today", False, 99, [event(1)], response_at="t2")
        m = self.cache.sources["/today"]["events"]["1"]["markets"][("overUnder", "0", "100")]
        self.assertEqual(m["odds_updated_at"], "t1")

    def test_old_line_id_migrates_existing_market_without_duplicate(self):
        previous = event(1)
        update = {"event_id": "1", "_raw_event": {"id": 1, "periods": {
            "0": {"overUnder": [{"oldLineId": 100, "lineId": 200, "points": "213.5",
                "overOdds": "-105", "underOdds": "-109", "offline": False, "unavailable": False}]}}}}
        self.cache.apply("/today", False, 2, [update], response_at="t2")
        markets = self.cache.sources["/today"]["events"]["1"]["markets"]
        self.assertNotIn(("overUnder", "0", "100"), markets)
        self.assertIn(("overUnder", "0", "200"), markets)
        self.assertEqual(len(markets), 1)

    def test_delta_adds_new_market_without_old_line_id(self):
        update = {"event_id": "1", "_raw_event": {"id": 1, "periods": {
            "0": {"overUnder": [{"lineId": 101, "points": "214.5",
                "overOdds": "-110", "underOdds": "-105",
                "offline": False, "unavailable": False}]}}}}
        self.cache.apply("/today", False, 2, [update], response_at="t2")
        markets = self.cache.sources["/today"]["events"]["1"]["markets"]
        self.assertIn(("overUnder", "0", "100"), markets)
        self.assertIn(("overUnder", "0", "101"), markets)
        self.assertEqual(len(markets), 2)

    def test_partial_update_preserves_omitted_odds_and_timestamp(self):
        update = {"event_id": "1", "_raw_event": {"id": 1, "periods": {
            "0": {"overUnder": [{"oldLineId": 100, "lineId": 200, "points": "213.5",
                "offline": False, "unavailable": False}]}}}}
        self.cache.apply("/today", False, 2, [update], response_at="t2")
        market = self.cache.sources["/today"]["events"]["1"]["markets"][("overUnder", "0", "200")]
        self.assertEqual(market["over_odds"], "-105")
        self.assertEqual(market["under_odds"], "-109")
        self.assertEqual(market["odds_updated_at"], "t1")

    def test_delta_without_periods_updates_event_but_preserves_markets(self):
        update = {"event_id": "1", "live": True, "_raw_event": {"id": 1, "live": True}}
        self.cache.apply("/today", False, 2, [update], response_at="t2")
        item = self.cache.sources["/today"]["events"]["1"]
        self.assertTrue(item["event"]["live"])
        self.assertIn(("overUnder", "0", "100"), item["markets"])

    def test_real_nonempty_delta_migrates_40_markets_and_preserves_omitted_periods(self):
        fixture_path = Path(__file__).with_name("pingbo_update_real_sample.json")
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        source = fixture["source_path"]
        cache = PingboFeedCache()

        snapshot_events = extract_pingbo_events(fixture["snapshot"])
        self.assertEqual(len(snapshot_events), 1)
        cache.apply(source, True, fixture["snapshot"]["version"], snapshot_events,
                    response_at="snapshot-time")
        initial_keys = set(cache.sources[source]["events"]["1639854975"]["markets"])

        known = cache.known_event_metadata(source)
        delta_events = extract_pingbo_events(
            fixture["delta"], include_updates=True, known_events=known)
        self.assertEqual(len(delta_events), 1)
        delta_event = delta_events[0]
        delta_rows = [
            row
            for period in delta_event["_raw_event"]["periods"].values()
            for market_type in ("handicap", "overUnder")
            for row in period.get(market_type, [])
        ]
        self.assertEqual(len(delta_rows), 40)
        self.assertTrue(all(row.get("oldLineId") is not None for row in delta_rows))

        result = cache.apply(source, False, fixture["delta"]["version"], delta_events,
                             response_at="delta-time", update_count=1)
        self.assertEqual(result["action"], "merge_incremental_events")
        item = result["events"]["1639854975"]
        markets = item["markets"]
        unmatched_old_ids = 0
        for row in delta_rows:
            market_type = "overUnder" if "points" in row else "handicap"
            period = next(
                period_key for period_key, period_data in delta_event["_raw_event"]["periods"].items()
                if row in period_data.get(market_type, [])
            )
            old_key = (market_type, period, str(row["oldLineId"]))
            if old_key not in initial_keys:
                unmatched_old_ids += 1
            self.assertNotIn(old_key, markets)
            self.assertIn((market_type, period, str(row["lineId"])), markets)
        self.assertEqual(unmatched_old_ids, 0)
        self.assertEqual(len(markets), len(initial_keys))

        # Periods absent from the delta remain in the merged event/cache.
        self.assertIn(("overUnder", "3", str(
            snapshot_events[0]["_raw_event"]["periods"]["3"]["overUnder"][0]["lineId"]
        )), markets)
        self.assertEqual(item["event"]["home"], "New York Knicks")
        self.assertEqual(item["event"]["away"], "Miami Heat")

    def test_cache_round_trip_persists_source_and_tuple_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            self.cache.save_file(path)
            restored = PingboFeedCache()
            self.assertTrue(restored.load_file(path))
            self.assertEqual(restored.sources["/today"]["events"]["1"]["markets"][("overUnder", "0", "100")]["odds_updated_at"], "t1")
            self.assertEqual(restored.sources["/today"]["version"], 1)


if __name__ == "__main__":
    unittest.main()
