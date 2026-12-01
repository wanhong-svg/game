import unittest
from op7_fb_eb_venue_mapper import event_summary, timestamp_ms, identify_venue, flatten_pingbo_markets, extract_pingbo_events


class MapperIntegrityTests(unittest.TestCase):
    def test_fb_team_names_fall_back_to_event_name(self):
        row = event_summary({
            "id": "fb-1",
            "nm": "Home Club vs Away Club",
            "lg": {"na": "NBA"},
            "bt": 1790000000000,
            "mc": {"pe": 3001},
        }, "FB")
        self.assertEqual(row["home"], "Home Club")
        self.assertEqual(row["away"], "Away Club")

    def test_explicit_fb_team_names_take_precedence(self):
        row = event_summary({
            "id": "fb-2",
            "nm": "Fallback Home vs Fallback Away",
            "home": "Explicit Home",
            "away": "Explicit Away",
            "lg": {"na": "NBA"},
        }, "FB")
        self.assertEqual(row["home"], "Explicit Home")
        self.assertEqual(row["away"], "Explicit Away")

    def test_eb_current_and_legacy_api_hosts_are_recognized(self):
        self.assertEqual(identify_venue("https://api.dbsportxxx278gwf4.com/yewu11/v1/m/matchesPagePB"), "EB")
        self.assertEqual(identify_venue("https://api.r4bud5u7.com/yewu11/v1/m/matchesPagePB"), "EB")
        self.assertEqual(identify_venue("https://api.dbsportxxx278gwf4.com/yewu13/v1/betOrder/client/bet"), "EB")

    def test_common_ob_match_list_is_classified_as_eb(self):
        self.assertEqual(identify_venue("https://api.live336.com/api/match/sport/listbytype?gameType=OB"), "EB")

    def test_pingbo_current_and_legacy_hosts_are_recognized(self):
        self.assertEqual(identify_venue("https://www.pin135.com/sports-service/sv/compact/events"), "PINGBO")
        self.assertEqual(identify_venue("https://www.part567.com/sports-service/sv/compact/events"), "PINGBO")

    def test_pingbo_market_inherits_event_observation_timestamp(self):
        event = {"event_id": "p1", "observed_at_utc": "2026-11-24T12:00:00+00:00", "_raw_markets": {"0": [[0, 1, "-2.5", 1.91, 1.95, 1, 1, "sel"]]}}
        rows = flatten_pingbo_markets(event)
        self.assertTrue(rows)
        self.assertTrue(all(r["observed_at_utc"] == event["observed_at_utc"] for r in rows))

    def test_pingbo_nonempty_update_delta_uses_known_event_metadata(self):
        payload = {"data": {"leagues": [], "refreshAll": False, "update": [
            {"sportId": 4, "id": 487, "seqNo": 0, "events": [
                {"id": 123, "time": 1795824600000, "periods": {"0": {
                    "overUnder": [{"oldLineId": 100, "lineId": 200, "points": "213.5",
                                   "offline": False, "unavailable": False}]
                }}}
            ]}
        ]}}
        known = {"123": {"home": "Boston Celtics", "away": "New York Knicks",
                         "league": "NBA", "league_code": "nba"}}
        rows = extract_pingbo_events(payload, include_updates=True, known_events=known)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["event_id"], "123")
        self.assertEqual(rows[0]["home"], "Boston Celtics")
        self.assertEqual(rows[0]["_raw_event"]["periods"]["0"]["overUnder"][0]["lineId"], 200)

    def test_pingbo_unknown_sparse_update_is_not_guessed_as_nba(self):
        payload = {"data": {"leagues": [], "refreshAll": False, "update": [
            {"sportId": 4, "id": 999, "events": [{"id": 456, "live": True}]}
        ]}}
        self.assertEqual(extract_pingbo_events(payload, include_updates=True), [])

    def test_pingbo_update_array_is_ignored_for_full_snapshot_mode(self):
        payload = {"data": {"leagues": [], "refreshAll": True, "update": [
            {"sportId": 4, "id": 487, "events": [{"id": 123}]}
        ]}}
        known = {"123": {"home": "Boston Celtics", "away": "New York Knicks", "league": "NBA"}}
        self.assertEqual(extract_pingbo_events(payload, include_updates=False, known_events=known), [])

    def test_timestamp_seconds_and_milliseconds_are_normalized(self):
        self.assertEqual(timestamp_ms(1790000000), 1790000000000)
        self.assertEqual(timestamp_ms(1790000000000), 1790000000000)
        self.assertIsNone(timestamp_ms(None))


if __name__ == "__main__":
    unittest.main()
