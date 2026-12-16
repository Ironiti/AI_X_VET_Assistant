"""Read-only request details for the metrics report (local, naive bot times)."""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from math import isfinite
from sqlite3 import Connection


_SECOND = timedelta(seconds=1)
_HISTORY_WINDOW = timedelta(minutes=1)
_MESSAGE_WINDOW = timedelta(minutes=15)
_CALLBACK_KINDS = {
    "clarify_search:code": "code_search",
    "clarify_search:name": "name_search",
    "clarify_search:profile": "name_search",
    "clarify_search:general": "general",
}


def _day_bounds(start, end):
    # Keep date indexes usable for both SQLite's space and ISO's T separator.
    return start.date().isoformat(), (end.date() + timedelta(days=1)).isoformat()


def _time(value):
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is None else None


def _flag(value):
    return {"true": 1, "false": 0, "0": 0, "1": 1}.get(str(value).strip().lower())


def _positive(value):
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        return None
    return seconds if isfinite(seconds) and seconds > 0 else None


def _norm(text):
    return " ".join((text or "").casefold().split())


def _one_to_one(pairs):
    """Reject ambiguous matches in both directions, including duplicate events."""
    by_request = defaultdict(list)
    uses = Counter()
    for request_id, event_id in pairs:
        by_request[request_id].append(event_id)
        uses[event_id] += 1
    return {
        request_id: ids[0] for request_id, ids in by_request.items()
        if len(ids) == 1 and uses[ids[0]] == 1
    }


def _code_results(con, requests, start, end):
    # A true has_answer can also mean "here are some similar tests".
    codes = [r for r in requests if r["kind"] == "code_search"]
    if not codes or not con.execute("PRAGMA table_info(search_history)").fetchone():
        return {}

    histories = defaultdict(list)
    results = {}
    for idx, row in enumerate(con.execute("""
        SELECT user_id, search_query, created_at, success
        FROM search_history
        WHERE search_type = 'code' AND created_at >= ? AND created_at < ?
    """, _day_bounds(start - _HISTORY_WINDOW, end + _SECOND))):
        when = _time(row["created_at"])
        key = (row["user_id"], _norm((row["search_query"] or "")[:500]))
        if when and key[1]:
            histories[key].append((when, idx))
            results[idx] = {0: "similar", 1: "found"}.get(_flag(row["success"]), "unknown")
    for items in histories.values():
        items.sort()

    pairs = []
    for r in codes:
        # Both history and metric used the original (sometimes bot) ID.
        items = histories.get((r["user_id"], _norm(r["query"])), [])
        when = r["timestamp"]
        # Exact results are saved before sending the response, misses just
        # after logging the metric. Allow one second for timestamp precision.
        span = min((r["seconds"] or 0) + 1, _HISTORY_WINDOW.total_seconds())
        left = bisect_left(items, (when - timedelta(seconds=span),))
        right = bisect_left(items, (when + _SECOND,))
        for at, idx in items[left:right]:
            if results[idx] == "similar" and at <= when - _SECOND:
                continue
            pairs.append((r["id"], idx))
    return {rid: results[idx] for rid, idx in _one_to_one(pairs).items()}


def _restore(con, requests, start, end):
    # VK logs menu events without callback data, X has no such table.
    columns = {row["name"] for row in con.execute("PRAGMA table_info(bot_interaction_events)")}
    if not {"callback_data", "response_time_ms", "event_text"} <= columns:
        return {}

    active = None
    if con.execute("PRAGMA table_info(user_activity)").fetchone():
        active = {tuple(row) for row in con.execute("""
            SELECT user_id, activity_date FROM user_activity
            WHERE activity_date >= ? AND activity_date < ?
        """, _day_bounds(start - _SECOND, end))}

    messages = defaultdict(list)
    callbacks = defaultdict(list)
    owners = {}
    events = con.execute("""
        SELECT e.user_id, e.created_at, e.event_type, e.event_text,
               e.callback_data, e.response_time_ms
        FROM bot_interaction_events e JOIN users u ON u.telegram_id = e.user_id
        WHERE e.created_at >= ? AND e.created_at < ?
          AND e.event_type IN ('callback', 'user_message')
          AND lower(trim(u.role)) <> 'admin'
    """, _day_bounds(start - _MESSAGE_WINDOW - _SECOND, end + _SECOND))
    for idx, event in enumerate(events):
        when = _time(event["created_at"])
        if not when:
            continue
        uid = event["user_id"]
        if event["event_type"] == "user_message":
            text = _norm(event["event_text"])
            if text:
                messages[uid, text].append(when)
        elif start <= when < end + _SECOND:
            data = event["callback_data"]
            if data in _CALLBACK_KINDS or data == "confirm_search:yes":
                owners[idx] = uid
                callbacks[when.replace(microsecond=0)].append(
                    (idx, when, _CALLBACK_KINDS.get(data), _positive(event["response_time_ms"]))
                )
    for times in messages.values():
        times.sort()

    pairs = []
    eligible = set()
    for r in requests:
        if r["kind"] == "select":
            continue
        when = r["timestamp"]
        second = when.replace(microsecond=0)
        # Interaction middleware logs callbacks after the handler has finished.
        for idx, at, kind, ms in callbacks.get(second, []) + callbacks.get(second + _SECOND, []):
            uid = owners[idx]
            if not when <= at < when + _SECOND:
                continue
            if r["registered"] and r["user_id"] != uid:
                continue
            times = messages.get((uid, _norm(r["query"])), [])
            pos = bisect_left(times, when - _MESSAGE_WINDOW)
            same_text = pos < len(times) and times[pos] <= when
            # The callback timer also covers keyboard edits and notifications.
            same_duration = ms and r["seconds"] and 0 <= ms / 1000 - r["seconds"] < 4
            # The handler may switch to general after a name selection.
            # Only accept a mismatch if both independent signals agree.
            if kind and kind != r["kind"] and not (same_text and same_duration):
                continue
            if same_text or same_duration:
                pairs.append((r["id"], idx))
                # Only filter by activity after testing uniqueness. Otherwise
                # a midnight boundary could hide a second plausible request.
                if active is None or (uid, when.date().isoformat()) in active:
                    eligible.add(r["id"])
    return {
        rid: owners[idx] for rid, idx in _one_to_one(pairs).items()
        if rid in eligible
    }


def _status(r, code_results):
    if r["success"] == 0:
        return "error"
    if r["success"] != 1:
        return "unknown"
    if r["error_message"] == "Off-topic question":
        return "off"
    if r["has_answer"] == 0:
        return "empty"
    if r["has_answer"] != 1:
        return "unknown"
    if r["kind"] == "select":
        return "selected"
    if r["kind"] == "code_search":
        return code_results.get(r["id"], "unknown")
    return "found"


def read_requests(con: Connection, start: datetime, end: datetime) -> tuple[list[dict], int]:
    """Return non-admin rows in [start, end), newest first, and unresolved count.

    The caller owns the connection (sqlite3.Row) and any snapshot transaction.
    Neighbouring metrics participate in matching but not in report totals.
    """
    if start >= end:
        return [], 0
    metrics = con.execute("""
        SELECT m.id, m.user_id, m.timestamp, m.request_type AS kind,
               coalesce(m.query_text, '') AS query, m.response_time AS seconds,
               m.success, m.has_answer, m.error_message, u.telegram_id IS NOT NULL AS registered
        FROM request_metrics m LEFT JOIN users u ON u.telegram_id = m.user_id
        WHERE m.timestamp >= ? AND m.timestamp < ?
          AND m.request_type IN ('code_search', 'name_search', 'general')
          AND (u.telegram_id IS NULL OR lower(trim(u.role)) <> 'admin')
    """, _day_bounds(start - _HISTORY_WINDOW, end + _HISTORY_WINDOW))
    requests = []
    for metric in metrics:
        when = _time(metric["timestamp"])
        if not when or not start - _HISTORY_WINDOW <= when < end + _HISTORY_WINDOW:
            continue
        row = dict(metric)
        row["timestamp"] = when
        row["has_answer"] = _flag(row["has_answer"])
        row["success"] = _flag(row["success"])
        row["seconds"] = _positive(row["seconds"])
        if row["kind"] in ("name_search", "code_search") and row["query"].startswith("Выбор из списка:"):
            row["kind"] = "select"
        requests.append(row)

    code_results = _code_results(con, requests, start, end)
    recovered = {}
    if any(not r["registered"] and start <= r["timestamp"] < end for r in requests):
        recovered = _restore(con, requests, start, end)

    rows = []
    unresolved = 0
    for r in requests:
        if not start <= r["timestamp"] < end:
            continue
        restored = not r["registered"]
        if restored and r["id"] not in recovered:
            unresolved += 1
            continue
        rows.append({
            "id": r["id"],
            "user_id": recovered[r["id"]] if restored else r["user_id"],
            "timestamp": r["timestamp"].isoformat(sep=" "),
            "kind": r["kind"],
            "query": r["query"],
            "seconds": r["seconds"],
            "status": _status(r, code_results),
            "restored": restored,
        })
    rows.sort(key=lambda row: (row["timestamp"], row["id"]), reverse=True)
    return rows, unresolved
