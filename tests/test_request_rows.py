import sqlite3
import unittest
from datetime import datetime, timedelta

from src.database.request_rows import read_requests


START = datetime(2026, 12, 1)
END = START + timedelta(days=1)


class RequestRowsTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        self.con.executescript("""
            CREATE TABLE users (telegram_id INTEGER PRIMARY KEY, role TEXT);
            INSERT INTO users VALUES (1, 'user'), (2, 'employee'), (3, 'guest'), (9, 'admin');
            CREATE TABLE request_metrics (
                id INTEGER PRIMARY KEY, user_id INTEGER, request_type TEXT, query_text TEXT,
                response_time REAL, success INTEGER, has_answer INTEGER, error_message TEXT,
                timestamp TEXT
            );
            CREATE TABLE search_history (
                id INTEGER PRIMARY KEY, user_id INTEGER, search_query TEXT,
                search_type TEXT, success INTEGER, created_at TEXT
            );
            CREATE TABLE user_activity (user_id INTEGER, activity_date TEXT);
            INSERT INTO user_activity VALUES (1, '2026-12-01'), (2, '2026-12-01');
        """)

    def telegram(self):
        self.con.execute("""
            CREATE TABLE bot_interaction_events (
                id INTEGER PRIMARY KEY, user_id INTEGER, event_type TEXT, event_text TEXT,
                callback_data TEXT, response_time_ms REAL, created_at TEXT
            )
        """)

    def metric(self, uid=1, kind="general", query="Запрос", at=START,
               seconds=2.0, success=1, answer=1, error=None):
        return self.con.execute(
            "INSERT INTO request_metrics VALUES (NULL,?,?,?,?,?,?,?,?)",
            (uid, kind, query, seconds, success, answer, error, str(at)),
        ).lastrowid

    def event(self, uid=1, callback="clarify_search:general", at=START, ms=None, text=None):
        self.con.execute(
            "INSERT INTO bot_interaction_events VALUES (NULL,?,?,?,?,?,?)",
            (uid, "callback" if callback else "user_message", text, callback, ms, str(at)),
        )

    def history(self, query, success, at=START, uid=1, kind="code"):
        self.con.execute(
            "INSERT INTO search_history VALUES (NULL,?,?,?,?,?)",
            (uid, query, kind, success, str(at)),
        )

    def read(self, start=START, end=END):
        self.con.execute("PRAGMA query_only=ON")
        return read_requests(self.con, start, end)

    def test_range_order_roles_and_result_fields(self):
        self.metric(at=START - timedelta(microseconds=1))
        first = self.metric()
        second = self.metric(uid=2)
        last = self.metric(uid=3, at=(END - timedelta(microseconds=1)).isoformat())
        self.metric(at=END)
        self.metric(uid=9)
        self.metric(uid=404)
        self.metric(kind="menu")
        rows, unresolved = self.read()
        self.assertEqual(unresolved, 1)
        self.assertEqual([r["id"] for r in rows], [last, second, first])
        self.assertEqual(rows[-1], {
            "id": first, "user_id": 1, "timestamp": str(START), "kind": "general",
            "query": "Запрос", "seconds": 2.0, "status": "found", "restored": False,
        })
        self.assertEqual(self.read(START, START), ([], 0))
        self.assertEqual(self.read(), (rows, unresolved))

    def test_outcomes_and_invalid_durations(self):
        self.metric(success=0, answer=0, error="Ошибка", seconds=-1)
        self.metric(answer=0, error="Off-topic question", seconds=0)
        self.metric(kind="name_search", answer=0, seconds=None)
        self.metric(kind="code_search", query="Выбор из списка: А1")
        self.metric(kind="name_search", query="Выбор из списка: А2")
        self.metric(success=None, seconds="bad")
        self.metric(answer=None)
        rows, _ = self.read()
        rows.reverse()
        self.assertEqual([r["status"] for r in rows], [
            "error", "off", "empty", "selected", "selected", "unknown", "unknown",
        ])
        self.assertEqual([r["kind"] for r in rows[3:5]], ["select", "select"])
        for i in (0, 1, 2, 5):
            self.assertIsNone(rows[i]["seconds"])

    def test_code_result_needs_matching_history(self):
        for query in ("А1", "А2", "А3", "А4", "А5", "А6"):
            self.metric(kind="code_search", query=query)
        self.metric(kind="code_search", query="А7", answer=0)
        self.history("  а1  ", 1, START - timedelta(seconds=1.5))
        self.history("а2", 0, START + timedelta(milliseconds=10))
        self.history("А3", 1, uid=2)
        self.history("А4", 1, kind="text")
        self.history("А5", 1, START - timedelta(minutes=5))
        self.history("А6", 0)
        self.history("А6", 1)
        self.history("А7", 0)
        rows, _ = self.read()
        self.assertEqual([r["status"] for r in reversed(rows)], [
            "found", "similar", "unknown", "unknown", "unknown", "unknown", "empty",
        ])

    def test_history_cannot_be_reused(self):
        self.metric(kind="code_search")
        self.metric(kind="code_search")
        self.history("Запрос", 1)
        rows, _ = self.read()
        self.assertEqual([r["status"] for r in rows], ["unknown", "unknown"])

    def test_vk_incomplete_interaction_log_and_missing_history(self):
        self.con.execute("""
            CREATE TABLE bot_interaction_events (
                id INTEGER PRIMARY KEY, user_id INTEGER, event_type TEXT,
                event_source TEXT, event_text TEXT, created_at TEXT
            )
        """)
        self.con.execute("DROP TABLE search_history")
        self.metric(uid=404)
        self.metric(kind="code_search")
        rows, unresolved = self.read()
        self.assertEqual(unresolved, 1)
        self.assertEqual([r["status"] for r in rows], ["unknown"])

    def test_recover_by_phrase_or_duration_across_date_boundaries(self):
        self.telegram()
        self.metric(uid=404, kind="name_search", query="  анализ  КРОВИ ")
        self.event(callback=None, text="Анализ крови", at=START - timedelta(minutes=1))
        self.event(callback="clarify_search:profile")
        at = END - timedelta(milliseconds=10)
        self.metric(uid=404, kind="code_search", query="AN2", at=at)
        self.event(2, "confirm_search:yes", END, ms=2380)
        self.history("AN2", 0, END, uid=404)
        rows, unresolved = self.read()
        self.assertEqual(unresolved, 0)
        self.assertEqual([(r["user_id"], r["status"], r["restored"]) for r in rows], [
            (2, "similar", True), (1, "found", True),
        ])
        self.assertEqual(self.con.execute(
            "SELECT count(*) FROM request_metrics WHERE user_id = 404"
        ).fetchone()[0], 2)

    def test_do_not_guess_by_time_type_old_messages_or_admin(self):
        self.telegram()
        self.metric(uid=404)
        self.event()
        self.event(callback=None, text="Запрос", at=START - timedelta(minutes=16))
        self.event(callback="confirm_search:no", ms=2000)
        self.event(callback="clarify_search:code", ms=2000)
        self.event(callback="clarify_search:general", ms=14000)
        self.event(uid=9, ms=2000)
        self.event(uid=404, ms=2000)
        self.event(at=START + timedelta(seconds=1), ms=2000)
        self.assertEqual(self.read(), ([], 1))

    def test_duplicate_callbacks_are_ambiguous_even_for_one_user(self):
        self.telegram()
        self.metric(uid=404)
        self.event(ms=2150)
        self.event(ms=2150)
        self.assertEqual(self.read(), ([], 1))

    def test_one_callback_cannot_restore_multiple_metrics_even_across_boundary(self):
        self.telegram()
        self.metric(uid=404)
        self.metric(uid=405, at=START - timedelta(milliseconds=20))
        self.event(ms=2150)
        self.assertEqual(self.read(), ([], 1))
        self.assertEqual(self.read(START - timedelta(seconds=1)), ([], 2))

    def test_callback_for_registered_metric_is_not_reused(self):
        self.telegram()
        self.metric()
        self.metric(uid=404)
        self.event(ms=2150)
        rows, unresolved = self.read()
        self.assertEqual(unresolved, 1)
        self.assertEqual([r["user_id"] for r in rows], [1])
