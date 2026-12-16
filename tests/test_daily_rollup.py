import sqlite3
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.database.models import Database
from src.database.report_metrics import load_report


class DailyRollupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database.__new__(Database)
        self.db.db_path = str(Path(tmp.name) / "rollup.db")
        await self.db.create_tables()
        self.con = sqlite3.connect(self.db.db_path)
        self.addCleanup(self.con.close)
        self.con.executescript("""
            INSERT INTO users (telegram_id, role)
            VALUES (1,'user'), (2,'user'), (3,'user'), (9,'admin');
            INSERT INTO user_activity (user_id, activity_date, request_count) VALUES
                (1,'2026-12-16',10), (3,'2026-12-16',8), (9,'2026-12-16',40),
                (1,'2026-12-15',1), (2,'2026-12-15',8),
                (1,'2026-12-09',1), (2,'2026-12-09',1), (2,'2026-11-16',1);
            INSERT INTO request_metrics
                (user_id, timestamp, request_type, query_text, success, has_answer, response_time, error_message)
            VALUES
                (1,'2026-12-16 10:00:00','general','Вопрос',1,1,4,NULL),
                (1,'2026-12-16 10:01:00','name_search','Нет данных',1,0,NULL,NULL),
                (1,'2026-12-16 10:02:00','general','Другая тема',1,0,2,'Off-topic question'),
                (1,'2026-12-16 10:03:00','code_search','Не распознан',0,0,3,'Ошибка'),
                (1,'2026-12-16 10:04:00','code_search','А12',1,1,5,NULL),
                (1,'2026-12-16 10:05:00','code_search','А15',1,1,1,NULL),
                (1,'2026-12-16 10:06:00','name_search','Выбор из списка: А1',1,1,99,NULL),
                (9,'2026-12-16 10:07:00','general','Администратор',1,1,45,NULL),
                (404,'2026-12-16 10:08:00','general','Неизвестный',1,1,50,NULL),
                (1,'2026-12-16 12:00:00','general','После отсечки',1,1,12,NULL),
                (1,'2026-12-15 19:00:00','general','Вчера',1,1,13,NULL);
            INSERT INTO search_history (user_id, search_query, search_type, success, created_at)
            VALUES (1,'А12','code',0,'2026-12-16 10:04:00'), (1,'А15','code',1,'2026-12-16 10:05:00');
            INSERT INTO bot_metrics (id, metric_date, total_requests, created_at)
            VALUES (11,'2026-12-15',103,'before'), (12,'2026-12-16',99,'initial');
            INSERT INTO quality_metrics (id, metric_date, total_queries, avg_user_satisfaction, created_at)
            VALUES (13,'2026-12-15',103,0.5,'before'), (14,'2026-12-16',99,0.75,'initial');
        """)

        async def at_noon(path, days):
            return await load_report(path, days=days, as_of=datetime(2026, 12, 16, 12))

        clock = patch("src.database.models.load_report", side_effect=at_noon)
        self.report = clock.start()
        self.addCleanup(clock.stop)

    async def test_updates_only_today_preserving_other_columns_and_row_ids(self):
        for _ in range(2):
            await self.db.update_daily_metrics()
            await self.db.update_quality_metrics()
        self.assertEqual(self.report.await_count, 4)
        self.report.assert_awaited_with(self.db.db_path, days=1)
        self.assertEqual(self.con.execute("""
            SELECT id, total_requests, successful_requests, failed_requests, avg_response_time,
                   min_response_time, max_response_time, unique_users, created_at
            FROM bot_metrics ORDER BY metric_date
        """).fetchall(), [(11, 103, 0, 0, 0, 0, 0, 0, "before"), (12, 6, 5, 1, 3, 1, 5, 1, "initial")])
        self.assertEqual(self.con.execute("""
            SELECT id, total_queries, correct_answers, incorrect_answers, no_answer,
                   code_search_count, name_search_count, general_question_count,
                   avg_user_satisfaction, created_at
            FROM quality_metrics ORDER BY metric_date
        """).fetchall(), [
            (13, 103, 0, 0, 0, 0, 0, 0, 0.5, "before"),
            (14, 6, 2, 1, 1, 3, 1, 2, 0.75, "initial"),
        ])

    async def test_daily_counts_and_exact_day_retention(self):
        expected = [
            {"activity_date": "2026-12-16", "dau": 2, "total_requests": 6, "avg_requests_per_user": 3},
            {"activity_date": "2026-12-15", "dau": 2, "total_requests": 1, "avg_requests_per_user": 0.5},
            {"activity_date": "2026-12-14", "dau": 0, "total_requests": 0, "avg_requests_per_user": 0},
        ]
        self.assertEqual(await self.db.get_dau_metrics(days=3), expected)
        self.assertEqual(await self.db.get_dau_metrics_optimized(days=3), expected)
        self.assertEqual(await self.db.get_valid_requests_by_day(days=3), {
            "2026-12-14": 0, "2026-12-15": 1, "2026-12-16": 6,
        })
        self.assertEqual(await self.db.get_retention_metrics(), {
            "today_users": 2,
            "retention_1d": 50, "returned_1d": 1, "base_1d": 2,
            "retention_7d": 50, "returned_7d": 1, "base_7d": 2,
            "retention_30d": 0, "returned_30d": 0, "base_30d": 1,
        })

    async def test_empty_day_is_not_a_database_error(self):
        self.con.executescript("""
            DELETE FROM request_metrics;
            DELETE FROM user_activity;
            DELETE FROM bot_metrics;
            DELETE FROM quality_metrics;
        """)
        await self.db.update_daily_metrics()
        await self.db.update_quality_metrics()
        self.assertEqual(self.con.execute(
            "SELECT metric_date, total_requests, avg_response_time FROM bot_metrics"
        ).fetchall(), [("2026-12-16", 0, None)])
        self.assertEqual(self.con.execute(
            "SELECT metric_date, total_queries, no_answer FROM quality_metrics"
        ).fetchall(), [("2026-12-16", 0, 0)])
        self.assertEqual((await self.db.get_retention_metrics())["retention_7d"], 0)

    async def test_database_errors_propagate_without_erasing_rollups(self):
        self.con.execute("DROP TABLE request_metrics")
        for read in (self.db.update_daily_metrics, self.db.update_quality_metrics,
                     self.db.get_dau_metrics, self.db.get_dau_metrics_optimized,
                     self.db.get_valid_requests_by_day, self.db.get_retention_metrics):
            with self.subTest(method=read.__name__), self.assertRaises(sqlite3.OperationalError):
                await read()
        self.assertEqual(self.con.execute("SELECT total_requests FROM bot_metrics WHERE id=12").fetchone(), (99,))
        self.assertEqual(self.con.execute("SELECT total_queries FROM quality_metrics WHERE id=14").fetchone(), (99,))
