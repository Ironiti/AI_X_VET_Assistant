"""One read-only snapshot for admin screens, Excel and scheduled e-mail."""
import asyncio
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .request_rows import read_requests
from .feature_usage import FEATURE_USAGE_COLUMNS

MOSCOW = timezone(timedelta(hours=3))
ONE_DAY = timedelta(days=1)
LAGS = (1, 7, 30)
STATUSES = ("found", "empty", "off", "error", "similar", "unknown")
COUNT_FIELDS = ("actions", "requests", "general", "name_search", "code_search", "select",
                "links", "restored", "sessions", "session_minutes", "invalid_sessions")


def _days(first, last):
    return [(first + i * ONE_DAY).isoformat() for i in range((last - first).days + 1)]


def _dates(cutoff, days):
    if not isinstance(days, int) or days < 1:
        raise ValueError("days must be a positive number of calendar dates")
    if cutoff.tzinfo is not None:
        cutoff = cutoff.astimezone(MOSCOW).replace(tzinfo=None)
    first = cutoff.replace(hour=0, minute=0, second=0, microsecond=0) - (days - 1) * ONE_DAY
    return first, cutoff


def _activity(con, dates):
    # user_activity stores interactions, not searches. Read a full lookback
    # even for a one-day export; missing dates have empty cohorts.
    first = datetime.fromisoformat(dates[0]).date()
    history = _days(first - 30 * ONE_DAY, datetime.fromisoformat(dates[-1]).date())
    users = {day: set() for day in history}
    actions = Counter()
    for day, uid, count in con.execute("""
            SELECT a.activity_date, a.user_id, a.request_count FROM user_activity a
            JOIN users u ON a.user_id = u.telegram_id
            WHERE COALESCE(u.role,'') != 'admin' AND a.activity_date BETWEEN ? AND ?
        """, (history[0], history[-1])):
        users[day].add(uid)
        actions[day] += count or 0
    daily = {}
    for i, day in enumerate(dates, 30):
        today = users[day]
        cohorts = {lag: users[history[i - lag]] for lag in LAGS}
        row = dict.fromkeys(COUNT_FIELDS, 0)
        row.update(date=day, actions=actions[day], dau=len(today),
                   mau=len(set().union(*(users[d] for d in history[i - 29:i + 1]))),
                   retention={lag: (len(today & base), len(base)) for lag, base in cohorts.items()})
        daily[day] = row
    return daily, len(set().union(*(users[day] for day in dates)))


def _sessions(con, bounds, daily):
    for start, finish in con.execute("""
            SELECT s.session_start, s.session_end FROM user_sessions s
            JOIN users u ON u.telegram_id = s.user_id
            WHERE COALESCE(u.role,'') != 'admin' AND s.session_start >= ? AND s.session_start < ?
        """, bounds):
        day = daily[start[:10]]
        if not finish or finish < start or finish >= bounds[1]:
            day["invalid_sessions"] += 1
            continue
        duration = datetime.fromisoformat(finish) - datetime.fromisoformat(start)
        day["sessions"] += 1
        day["session_minutes"] += duration.total_seconds() / 60


def _links(con, bounds, daily):
    for day, count in con.execute("""
            SELECT substr(h.created_at,1,10), COUNT(*) FROM search_history h
            JOIN users u ON u.telegram_id = h.user_id
            WHERE COALESCE(u.role,'') != 'admin' AND h.created_at >= ? AND h.created_at < ?
              AND h.search_query LIKE 'Deep link: %' GROUP BY 1
        """, bounds):
        daily[day]["links"] = count


def _ratings(con, bounds):
    # A user can react to an older answer or change their mind. Count each
    # rated message once. "Do not ask again" isn't a negative vote.
    ratings = {}
    for uid, mid, vote, stamp in con.execute("""
            SELECT r.user_id, r.message_id, r.rating_type, r.timestamp
            FROM bot_response_ratings r JOIN users u ON u.telegram_id = r.user_id
            WHERE COALESCE(u.role,'') != 'admin' AND r.timestamp >= ? AND r.timestamp < ?
              AND r.rating_type IN ('positive','negative')
            ORDER BY r.timestamp, r.id
        """, bounds):
        ratings[uid, mid] = vote, stamp
    counts = Counter(vote for vote, _ in ratings.values())
    prompts = answered = 0
    for uid, mid, stamp in con.execute("""
            SELECT p.user_id, p.bot_response_message_id, p.timestamp
            FROM bot_feedback_prompts p JOIN users u ON u.telegram_id = p.user_id
            WHERE COALESCE(u.role,'') != 'admin' AND p.timestamp >= ? AND p.timestamp < ?
        """, bounds):
        prompts += 1
        rating = ratings.get((uid, mid))
        if rating and rating[1] >= stamp:
            answered += 1
    return dict(positive=counts["positive"], negative=counts["negative"],
                prompts=prompts, answered=answered)


def _menu_events(con, bounds):
    if not con.execute("PRAGMA table_info(feature_usage_events)").fetchone():
        return ()
    return con.execute("""
        SELECT substr(e.timestamp,1,10), e.user_id, e.feature_key, e.button_text
        FROM feature_usage_events e JOIN users u ON u.telegram_id=e.user_id
        WHERE COALESCE(u.role,'') != 'admin' AND e.timestamp >= ? AND e.timestamp < ?
    """, bounds)


def _menu(con, bounds, dates):
    counts, unique = Counter(), defaultdict(set)
    keys = [key for key, _ in FEATURE_USAGE_COLUMNS]

    def empty(period):
        return dict.fromkeys(keys, 0) | {"date": period, "total_clicks": 0}

    daily = {day: empty(day) for day in dates}
    monthly = {day[:7]: empty(day[:7]) for day in dates}
    for day, uid, key, button in _menu_events(con, bounds):
        if key not in keys or button in ("💡 Предложение", "⚠️ Жалоба"):
            continue
        counts[key] += 1
        unique[key].add(uid)
        for group in (daily[day], monthly[day[:7]]):
            group[key] += 1
            group["total_clicks"] += 1
    total = sum(counts.values())
    usage = [dict(key=key, feature=title, clicks=counts[key], unique_users=len(unique[key]),
                  share_percentage=100 * counts[key] / total if total else 0)
             for key, title in FEATURE_USAGE_COLUMNS]
    return dict(feature_usage=usage, daily_usage=list(daily.values()), monthly_usage=list(monthly.values()))


def _requests(daily, rows):
    authors = defaultdict(set)
    statuses = dict.fromkeys(STATUSES, 0)
    times = []
    buckets = [0, 0, 0, 0]
    for request in rows:
        day = request["timestamp"][:10]
        item = daily[day]
        item[request["kind"]] += 1
        if request["kind"] == "select":
            continue
        item["requests"] += 1
        item["restored"] += int(request["restored"])
        authors[day].add(request["user_id"])
        statuses[request["status"]] += 1
        seconds = request["seconds"]
        if seconds is not None and math.isfinite(seconds) and seconds > 0:
            times.append(seconds)
            buckets[(seconds > 3) + (seconds > 6) + (seconds > 10)] += 1
    for day, item in daily.items():
        item["askers"] = len(authors[day])
    return dict(askers=len(set().union(*authors.values())), status=statuses,
                timing=dict(measured=len(times), missing=sum(statuses.values()) - len(times),
                            avg=math.fsum(times) / len(times) if times else None,
                            min=min(times, default=None), max=max(times, default=None), buckets=buckets))


def _attach_author_names(con, rows):
    """Resolve the final author, including recovered callbacks, in this snapshot."""
    if not rows or "name" not in {r[1] for r in con.execute("PRAGMA table_info(users)")}:
        return
    authors = list({row["user_id"] for row in rows})
    names = {}
    for offset in range(0, len(authors), 500):
        batch = authors[offset:offset + 500]
        placeholders = ",".join("?" for _ in batch)
        names.update(con.execute(
            f"SELECT telegram_id, name FROM users WHERE telegram_id IN ({placeholders})",
            batch,
        ))
    for row in rows:
        row["user_name"] = names.get(row["user_id"])


def build_report(con, days, as_of):
    """Use one SQLite read transaction. No schema setup or repairs on a live DB."""
    start, end = _dates(as_of, days)
    bounds = start.isoformat(" "), end.isoformat(" ")
    dates = _days(start.date(), end.date())
    daily, active = _activity(con, dates)
    rows, unresolved = read_requests(con, start, end)
    _attach_author_names(con, rows)
    _sessions(con, bounds, daily)
    _links(con, bounds, daily)
    summary = _requests(daily, rows)
    summary.update({key: sum(item[key] for item in daily.values()) for key in COUNT_FIELDS})
    summary.update(dau=sum(item["dau"] for item in daily.values()) / days,
                   mau=daily[dates[-1]]["mau"], active=active,
                   unresolved=unresolved, ratings=_ratings(con, bounds))
    system = [dict(row) for row in con.execute("""
            SELECT metric_date, cpu_usage, memory_usage, disk_usage, active_sessions, error_count
            FROM system_metrics WHERE metric_date BETWEEN ? AND ? ORDER BY metric_date DESC
        """, (dates[0], dates[-1]))]
    return dict(start=start, end=end, days=days, daily=list(daily.values()), summary=summary,
                rows=rows, system=system, **_menu(con, bounds, dates))


def _read(path, days, as_of):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")
        return build_report(con, days, as_of or datetime.now(MOSCOW))


async def load_report(path, days=30, *, as_of=None):
    """Read off the bot's event loop. Naive timestamps match Moscow local storage."""
    return await asyncio.to_thread(_read, path, days, as_of)
