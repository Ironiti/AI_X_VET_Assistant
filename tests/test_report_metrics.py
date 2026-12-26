"""One contract for Telegram, VK and X-Lab. Only a temporary SQLite file."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from src.database.report_metrics import load_report


class ReportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data.db"
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE users(telegram_id INTEGER PRIMARY KEY,role TEXT);
                INSERT INTO users VALUES (1,'client'),(2,'employee'),(3,'admin'),(4,'client');
                CREATE TABLE user_activity(user_id,activity_date,request_count);
                INSERT INTO user_activity VALUES
                    (4,'2026-11-16',2),(1,'2026-11-16',1),(1,'2026-11-17',1),
                    (2,'2026-12-09',1),(1,'2026-12-16',31),(3,'2026-12-16',1),
                    (1,'2026-12-17',2);
                CREATE TABLE request_metrics(id INTEGER PRIMARY KEY,user_id,timestamp,request_type,
                     query_text,response_time,success,has_answer,error_message);
                CREATE TABLE search_history(user_id,search_query,created_at,search_type,success);
                CREATE TABLE user_sessions(user_id,session_start,session_end);
                CREATE TABLE system_metrics(metric_date,cpu_usage,memory_usage,disk_usage,active_sessions,error_count);
                CREATE TABLE bot_feedback_prompts(user_id,bot_response_message_id,timestamp);
                CREATE TABLE bot_response_ratings(id INTEGER PRIMARY KEY,user_id,message_id,rating_type,timestamp);
                CREATE TABLE feature_usage_events(user_id,feature_key,button_text,timestamp);
                CREATE TABLE bot_interaction_events(user_id,event_text,event_type,created_at);
                INSERT INTO search_history VALUES
                     (1,'Deep link: AN8','2026-12-16 00:01:00','code',1),
                     (3,'Deep link: AN7','2026-12-16 00:01:00','code',1);
                INSERT INTO user_sessions VALUES
                     (1,'2026-12-16 00:00:00','2026-12-16 00:03:00'),
                     (1,'2026-12-16 00:00:00',NULL);
                INSERT INTO bot_feedback_prompts VALUES (1,7,'2026-12-16 00:01:00');
                INSERT INTO bot_response_ratings VALUES
                     (1,1,7,'negative','2026-12-16 00:02:00'),
                     (2,1,7,'positive','2026-12-16 00:03:00'),
                     (3,1,8,'declined','2026-12-16 00:03:00');
                INSERT INTO request_metrics VALUES
                    (1,1,'2026-11-17 00:00:00','general','query',3,1,1,NULL),
                    (2,1,'2026-12-16 00:00:00','name_search','name',6,1,1,NULL),
                    (3,1,'2026-12-16 00:00:01','general','question',10,1,0,NULL),
                    (4,1,'2026-12-16 00:00:02','general','q',71,0,0,'error'),
                    (5,1,'2026-12-16 00:00:03','general','q',NULL,1,0,'Off-topic question'),
                    (6,3,'2026-12-16 00:01:01','general','admin',1,1,1,NULL),
                    (7,1,'2026-12-16 00:01:01','name_search','Выбор из списка: AN3',1,1,1,NULL),
                    (8,1,'2026-12-16 10:00:00','general','at cutoff',1,1,1,NULL),
                    (9,1,'2026-11-16 23:59:59','general','before',1,1,1,NULL);
            """)
            for uid, text in [(1,"🔬 Преаналитика"),(3,"🔬 Преаналитика"),(1,"⚠️ Жалоба")]:
                db.execute("INSERT INTO feature_usage_events VALUES (?, 'question', ?, '2026-12-16 00:00:00')", (uid, text))
                db.execute("INSERT INTO bot_interaction_events VALUES (?, ?, 'menu_button', '2026-12-16 00:00:00')", (uid, text))
            db.commit()

    async def test_report_period_and_denominators(self):
        before = self.path.stat().st_mtime_ns
        report = await load_report(self.path, days=30, as_of=datetime(2026, 12, 16, 7, tzinfo=timezone.utc))
        self.assertEqual(self.path.stat().st_mtime_ns, before)
        self.assertEqual(report["start"], datetime(2026,11,17))
        self.assertEqual(len(report["daily"]), 30)
        last = report["daily"][-1]
        self.assertEqual(last["retention"], {1:(0,0),7:(0,1),30:(1,2)})
        self.assertEqual(last["dau"], 1)
        self.assertEqual(last["requests"], 4)
        self.assertEqual(last["actions"], 31)
        s = report["summary"]
        self.assertEqual(s["mau"], 2)
        self.assertAlmostEqual(s["dau"], 3/30)
        self.assertEqual((s["requests"],s["select"],s["links"],s["askers"]), (5,1,1,1))
        self.assertEqual((s["sessions"],s["session_minutes"],s["invalid_sessions"]), (1,3,1))
        self.assertEqual(s["timing"]["buckets"], [1,1,1,1])
        self.assertEqual(s["timing"]["missing"], 1)
        self.assertEqual(s["ratings"], dict(positive=1,negative=0,prompts=1,answered=1))
        self.assertEqual(sum(s["status"].values()), s["requests"])
        self.assertEqual(s["status"]["off"], 1)
        for group, field in [("daily_usage","total_clicks"), ("monthly_usage","total_clicks"), ("feature_usage","clicks")]:
            self.assertEqual(sum(row[field] for row in report[group]),1)

    async def test_report_uses_final_author_after_callback_recovery(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                ALTER TABLE users ADD COLUMN name TEXT;
                UPDATE users SET name = 'Анна' WHERE telegram_id = 1;
                UPDATE users SET name = 'Олег' WHERE telegram_id = 2;
                ALTER TABLE bot_interaction_events ADD COLUMN callback_data TEXT;
                ALTER TABLE bot_interaction_events ADD COLUMN response_time_ms INTEGER;
                INSERT INTO user_activity VALUES (2,'2026-12-16',1);
                INSERT INTO request_metrics VALUES
                    (10,404,'2026-12-16 08:15:00','general','пример',2,1,1,NULL);
                INSERT INTO bot_interaction_events VALUES
                    (2,NULL,'callback','2026-12-16 08:15:00','clarify_search:general',2100);
            """)
        report = await load_report(self.path, days=1, as_of=datetime(2026, 12, 16, 9))
        rows = {r["id"]: r for r in report["rows"]}
        self.assertNotIn(6, rows)
        self.assertTrue(rows[10]["restored"])
        self.assertEqual(rows[10]["user_name"], "Олег")
        self.assertEqual(rows[2]["user_name"], "Анна")
        self.assertEqual(rows[7]["user_name"], "Анна")
        self.assertEqual(report["summary"]["askers"], 2)

    async def test_empty_day_and_rolling_window(self):
        report = await load_report(self.path, days=1, as_of=datetime(2026,12,15,12))
        s = report["summary"]
        self.assertEqual((s["requests"], s["active"], s["mau"]), (0,0,3))
        self.assertIsNone(s["timing"]["avg"])
        self.assertEqual(s["timing"]["buckets"],[0]*4)
