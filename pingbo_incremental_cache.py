# -*- coding: utf-8 -*-
"""Source-scoped Pingbo snapshot/delta cache with line-id migration and persistence."""
import json
import os
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _decimal_odds(value):
    try:
        n = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if n == 0:
        return None
    if abs(n) > 1:
        return Decimal(1) + (n / 100 if n > 0 else Decimal(100) / abs(n))
    return n if n > 1 else None


def _event_id(event):
    value = event.get("event_id") or event.get("id") or event.get("eventId")
    return str(value) if value is not None else None


def _markets(event):
    raw = event.get("_raw_event") if isinstance(event.get("_raw_event"), dict) else event
    normal = raw.get("normal") if isinstance(raw.get("normal"), dict) else raw
    periods = normal.get("periods") if isinstance(normal, dict) else {}
    out = {}
    if not isinstance(periods, dict):
        return out
    for period, period_obj in periods.items():
        if not isinstance(period_obj, dict):
            continue
        for market_type, rows in period_obj.items():
            if isinstance(rows, dict):
                rows = [rows] if rows.get("lineId") is not None else list(rows.values())
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict) or row.get("lineId") is None:
                    continue
                line_id = str(row["lineId"])
                key = (str(market_type), str(period), line_id)
                over, under = row.get("overOdds"), row.get("underOdds")
                over_dec, under_dec = _decimal_odds(over), _decimal_odds(under)
                out[key] = {
                    "market_type": str(market_type), "period": str(period),
                    "line_id": line_id,
                    "old_line_id": str(row["oldLineId"]) if row.get("oldLineId") is not None else None,
                    "points": row.get("points"),
                    "over_odds": over, "under_odds": under,
                    "over_decimal": str(over_dec) if over_dec is not None else None,
                    "under_decimal": str(under_dec) if under_dec is not None else None,
                    "home_odds": row.get("homeOdds"), "away_odds": row.get("awayOdds"),
                    "home_price": row.get("homePrice"), "away_price": row.get("awayPrice"),
                    "home_spread": row.get("homeSpread"), "away_spread": row.get("awaySpread"),
                    "unavailable": row.get("unavailable", False),
                    "offline": row.get("offline", False),
                    "is_alt": row.get("isAlt", False), "raw": deepcopy(row),
                }
    return out


def _market_fingerprint(market):
    raw = market.get("raw") if isinstance(market.get("raw"), dict) else {}
    fields = (
        "points", "overOdds", "underOdds", "homeOdds", "awayOdds",
        "homePrice", "awayPrice", "homeSpread", "awaySpread",
        "unavailable", "offline",
    )
    return tuple((key, str(raw.get(key)) if key in raw else None) for key in fields)


def _merge_market(previous, incoming):
    """Merge partial update fields while retaining omitted odds from the prior line."""
    if not previous:
        return deepcopy(incoming)
    merged_raw = deepcopy(previous.get("raw") or {})
    merged_raw.update(deepcopy(incoming.get("raw") or {}))
    merged_raw["lineId"] = incoming.get("line_id")
    return _markets({"id": "cache-event", "periods": {
        incoming["period"]: {incoming["market_type"]: [merged_raw]}
    }}).get((incoming["market_type"], incoming["period"], incoming["line_id"]), incoming)


def _merge_event(previous, incoming):
    """Merge event metadata and period/market sections without erasing omitted sections."""
    if not previous:
        return deepcopy(incoming)
    merged = deepcopy(previous)
    merged.update({k: deepcopy(v) for k, v in incoming.items() if k not in ("_raw_event", "_raw_markets")})
    old_raw = previous.get("_raw_event") if isinstance(previous.get("_raw_event"), dict) else {}
    new_raw = incoming.get("_raw_event") if isinstance(incoming.get("_raw_event"), dict) else {}
    raw = deepcopy(old_raw)
    raw.update({k: deepcopy(v) for k, v in new_raw.items() if k != "periods"})
    old_periods = old_raw.get("periods") if isinstance(old_raw.get("periods"), dict) else {}
    new_periods = new_raw.get("periods") if isinstance(new_raw.get("periods"), dict) else {}
    periods = deepcopy(old_periods)
    for period, market_groups in new_periods.items():
        if isinstance(market_groups, dict):
            current = periods.get(period) if isinstance(periods.get(period), dict) else {}
            current = deepcopy(current)
            current.update(deepcopy(market_groups))
            periods[period] = current
        else:
            periods[period] = deepcopy(market_groups)
    if old_periods or new_periods:
        raw["periods"] = periods
    if new_raw:
        merged["_raw_event"] = raw
        merged["_raw_markets"] = raw.get("periods", {})
    return merged


class PingboFeedCache:
    """Independent cache per API path; full snapshots replace, deltas merge by event and market."""
    SCHEMA_VERSION = 1

    def __init__(self):
        self.sources = {}

    def known_event_metadata(self, source):
        result = {}
        for event_id, item in self.sources.get(source, {}).get("events", {}).items():
            event = item.get("event", {}) if isinstance(item, dict) else {}
            result[str(event_id)] = {
                key: deepcopy(event.get(key))
                for key in ("home", "away", "home_zh", "away_zh", "league", "league_code", "sport", "start_time_ms")
                if event.get(key) is not None
            }
        return result

    def _merge_event_markets(self, event_id, existing, event, response_at, changed, kind):
        markets = dict(existing or {})
        for key, incoming in _markets(event).items():
            old_id = incoming.get("old_line_id")
            old_key = (key[0], key[1], old_id) if old_id is not None else None
            previous = markets.get(key) or (markets.get(old_key) if old_key else None)
            merged = _merge_market(previous, incoming)
            if old_key and old_key != key:
                markets.pop(old_key, None)
            odds_changed = previous is None or _market_fingerprint(previous) != _market_fingerprint(merged)
            merged["odds_updated_at"] = response_at if odds_changed else previous.get("odds_updated_at")
            merged["last_seen_at"] = response_at
            if odds_changed:
                changed.append({"event_id": event_id, "market_key": key, "kind": kind})
            markets[key] = merged
        return markets

    def apply(self, source, refresh_all, version, events, http_status=200, response_at=None, update_count=0):
        response_at = response_at or utc_now()
        state = self.sources.setdefault(source, {
            "events": {}, "version": None, "snapshot_at": None,
            "last_response_at": None, "http_status": None,
        })
        incoming = {}
        for event in events or []:
            if isinstance(event, dict):
                event_id = _event_id(event)
                if event_id:
                    incoming[event_id] = event
        changed = []
        if refresh_all is True:
            new_events = {}
            for event_id, event in incoming.items():
                old = state["events"].get(event_id, {})
                markets = self._merge_event_markets(
                    event_id, old.get("markets", {}), event, response_at, changed,
                    "snapshot_market_changed",
                )
                new_events[event_id] = {
                    "event": _merge_event(old.get("event", {}), event),
                    "markets": markets, "last_event_update_at": response_at,
                }
            state["events"] = new_events
            state["snapshot_at"] = response_at
            action = "replace_full_snapshot"
        elif refresh_all is False:
            for event_id, event in incoming.items():
                old = state["events"].get(event_id, {"event": {}, "markets": {}})
                markets = self._merge_event_markets(
                    event_id, old.get("markets", {}), event, response_at, changed,
                    "incremental_market_changed",
                )
                state["events"][event_id] = {
                    "event": _merge_event(old.get("event", {}), event),
                    "markets": markets, "last_event_update_at": response_at,
                }
            action = "merge_incremental_events" if incoming else (
                "preserve_empty_delta" if state["events"] else "no_snapshot_yet"
            )
        else:
            action = "preserve_unknown_response"
        state["last_response_at"] = response_at
        state["http_status"] = http_status
        if version is not None:
            state["version"] = version
        return {
            "action": action, "events": state["events"], "changed_markets": changed,
            "version": state["version"], "update_count": update_count,
            "snapshot_at": state["snapshot_at"], "last_response_at": state["last_response_at"],
        }

    def to_dict(self):
        sources = {}
        for source, state in self.sources.items():
            encoded_events = {}
            for event_id, item in state.get("events", {}).items():
                encoded_events[event_id] = {
                    "event": item.get("event", {}),
                    "last_event_update_at": item.get("last_event_update_at"),
                    "markets": [
                        {"key": list(key), "value": value}
                        for key, value in item.get("markets", {}).items()
                    ],
                }
            sources[source] = {
                "events": encoded_events, "version": state.get("version"),
                "snapshot_at": state.get("snapshot_at"),
                "last_response_at": state.get("last_response_at"),
                "http_status": state.get("http_status"),
            }
        return {"schema_version": self.SCHEMA_VERSION, "sources": sources}

    def load_dict(self, payload):
        if not isinstance(payload, dict) or payload.get("schema_version") != self.SCHEMA_VERSION:
            raise ValueError("Unsupported Pingbo cache schema")
        loaded = {}
        for source, state in (payload.get("sources") or {}).items():
            events = {}
            for event_id, item in (state.get("events") or {}).items():
                markets = {}
                for entry in item.get("markets", []):
                    key = entry.get("key")
                    if isinstance(key, list) and len(key) == 3:
                        markets[tuple(str(x) for x in key)] = entry.get("value", {})
                events[str(event_id)] = {
                    "event": item.get("event", {}),
                    "markets": markets,
                    "last_event_update_at": item.get("last_event_update_at"),
                }
            loaded[source] = {
                "events": events, "version": state.get("version"),
                "snapshot_at": state.get("snapshot_at"),
                "last_response_at": state.get("last_response_at"),
                "http_status": state.get("http_status"),
            }
        self.sources = loaded

    def load_file(self, path):
        path = Path(path)
        if not path.exists():
            return False
        self.load_dict(json.loads(path.read_text(encoding="utf-8")))
        return True

    def save_file(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
