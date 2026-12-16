"""Exercise the existing handlers with no bot, real users or network."""
import importlib.util
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


def _load(db, report):
    aiogram = MagicMock()
    aiogram.Router.return_value.message.return_value = lambda func: func
    stubs = {
        "aiogram": aiogram,
        "aiogram.types": MagicMock(),
        "aiogram.fsm.context": MagicMock(),
        "aiogram.fsm.state": SimpleNamespace(State=object, StatesGroup=object),
        "bot.keyboards": MagicMock(),
        "src.database.db_init": SimpleNamespace(db=db),
        "src.database.report_metrics": SimpleNamespace(load_report=report),
    }
    path = Path(__file__).resolve().parents[1] / "bot" / "handlers" / "metrics_handler.py"
    spec = importlib.util.spec_from_file_location("metrics_test", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    module.get_metrics_main_kb = lambda: None
    return module


class AdminMetricsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = SimpleNamespace(db_path="synthetic", get_user=AsyncMock(return_value={"role": "admin"}))
        self.load = AsyncMock(return_value={
            "start": datetime(2026, 11, 17), "end": datetime(2026, 12, 16, 10), "days": 30,
            "daily": [{"requests": 5, "dau": 0, "retention": {1: (0, 0), 7: (0, 2), 30: (1, 4)}}],
            "summary": {
                "actions": 91, "requests": 8, "general": 5, "code_search": 2, "name_search": 1,
                "select": 17, "links": 2, "active": 4, "askers": 3, "dau": 0.4, "mau": 4,
                "restored": 1, "unresolved": 0, "sessions": 0, "invalid_sessions": 0, "session_minutes": 0,
                "status": dict(found=3, off=2, empty=1, error=1, similar=1, unknown=0),
                "timing": dict(avg=None, min=None, max=None, measured=0, missing=8),
                "ratings": dict(positive=0, negative=0, prompts=1, answered=0),
            },
            "system": [], "feature_usage": [
                dict(feature="<Меню>", clicks=9, unique_users=2, share_percentage=100.0)
            ],
        })
        self.handler = _load(self.db, self.load)
        self.message = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock())

    async def test_one_snapshot_per_screen(self):
        for name, days in (("client", 30), ("technical", 7), ("quality", 7), ("comprehensive", 30)):
            with self.subTest(name=name):
                self.load.reset_mock()
                await getattr(self.handler, f"show_{name}_metrics")(self.message, None)
                self.load.assert_awaited_once_with("synthetic", days=days)
                self.assertEqual(self.message.answer.await_args.kwargs["parse_mode"], "HTML")
        text = self.message.answer.await_args.args[0]
        self.assertLess(len(text), 4096)
        for label in ("Действия: <b>91", "Запросы: <b>8", "Средний DAU: <b>0.4",
                      "MAU за 30 дней: <b>4", "D1: <b>н/д", "D7: <b>0.0%", "D30: <b>25.0%",
                      "50.0%", "Вне специализации: <b>2", "Нет данных: <b>1", "Ошибки: <b>1",
                      "Среднее время ответа: <b>н/д", "&lt;Меню&gt;: <b>9"):
            self.assertIn(label, text)

    async def test_stale_menu_does_not_grant_access(self):
        self.db.get_user.return_value = {"role": "client"}
        for name in ("client", "technical", "quality", "comprehensive"):
            await getattr(self.handler, f"show_{name}_metrics")(self.message, None)
        self.load.assert_not_awaited()
        self.assertIn("нет доступа", self.message.answer.await_args.args[0])
