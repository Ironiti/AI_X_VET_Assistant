"""Synthetic catalogue only: no bot imports, API requests or real catalogue."""
import asyncio
import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, Mock


ROOT = Path(os.environ.get("AI_VET_TEST_ROOT", Path(__file__).resolve().parents[1]))
spec = importlib.util.spec_from_file_location("catalogue_routing", ROOT / "bot/handlers/catalogue_routing.py")
routing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(routing)


class CatalogueRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.index = routing.CatalogueNames()
        self.rows = [
            {"test_name": "Фруктозамин", "department": "Биохимическое исследование"},
            {"test_name": "Цитологическое исследование мочи", "department": "Цитологическое исследование"},
            {"test_name": "Жёлчные кислоты", "department": "Иммунологическое исследование"},
            {"test_name": "Альфа-1 и β-2", "department": "Белки плазмы"},
            {"test_name": "Профиль кошки", "department": "Биохимический профиль"},
            {"test_name": "/start"}, {"test_name": None}, None,
        ]
        self.store = Mock()
        self.store.get.side_effect = self.page

    def page(self, *, include, limit, offset):
        self.assertEqual(include, ["metadatas"])
        self.assertLessEqual(limit, 100)
        return {"metadatas": self.rows[offset:offset + limit]}

    async def test_model_before_catalogue_and_no_second_guess(self):
        classifier = Mock()
        classifier.classify_with_certainty = AsyncMock(return_value=("general", 0.99, {"method": "llm"}))
        result = await self.index.resolve("Фруктозамин", classifier, self.store)
        classifier.classify_with_certainty.assert_awaited_once_with("Фруктозамин")
        self.assertEqual(result, ("general", 0.99, {"method": "llm"}))
        self.store.get.assert_not_called()
        classifier.classify_locally.assert_not_called()

    async def test_timeout_and_code_boundaries(self):
        self.rows.append({"test_code": "AN270ОБС", "test_name": "Профиль"})
        classifier = Mock()
        classifier.classify_with_certainty = AsyncMock(return_value=("general", 0.4, {"error": "timeout"}))
        for query, kind in [("Фруктозамин", "name"), ("цитология", "name"),
                            ("AN270 обс", "code"), ("профиль для собак", "profile"),
                            ("AN38AC в какой пробирке отправлять?", "general")]:
            result = await self.index.resolve(query, classifier, self.store)
            self.assertEqual(result[0], kind, query)
            if kind == "code":
                self.assertEqual(result[2]["catalogue_code"], "AN270ОБС")
        classifier.classify_with_certainty.return_value = ("code", 1.0, {"method": "llm"})
        result = await self.index.resolve("AN38AC в какой пробирке отправлять?", classifier, self.store)
        self.assertEqual(result[0], "general")
        result = await self.index.resolve("AN38AC цена", classifier, self.store)
        self.assertLessEqual(result[1], 0.85)

    async def test_complete_names_only(self):
        for text in ["ФРУКТОЗАМИН", "  желчные  кислоты!", "Альфа-1 и β-2."]:
            self.assertEqual(await self.index.match(text, self.store), "catalogue_test_name")
        for text in ["цитология", "цитологическое исследование", "ИММУНОЛОГИЯ.", "Белки плазмы"]:
            self.assertEqual(await self.index.match(text, self.store), "catalogue_department_name")
        for text in ["как хранить фруктозамин?", "фруктозамин?", "фрукто", "спасибо", "я цитолог",
                     "анализ мочи", "AN123", "/start", "", "профиль кошки", "биохимический профиль"]:
            self.assertIsNone(await self.index.match(text, self.store), text)

    async def test_paged_index_built_once_and_rebuilt_on_store_replacement(self):
        self.rows += [{"test_name": f"Название {i}"} for i in range(225)]
        matches = await asyncio.gather(*(self.index.match("Название 224", self.store) for _ in range(5)))
        self.assertEqual(matches, ["catalogue_test_name"] * 5)
        page_size = self.store.get.call_args.kwargs["limit"]
        offsets = [call.kwargs["offset"] for call in self.store.get.call_args_list]
        self.assertEqual(offsets, list(range(0, len(self.rows) + 1, page_size)))
        new_store = Mock()
        new_store.get.return_value = {"metadatas": [{"test_name": "Новая запись"}]}
        self.assertIsNone(await self.index.match("Название 224", new_store))
        self.assertEqual(await self.index.match("Новая запись", new_store), "catalogue_test_name")
        new_store.get.assert_called_once()

    async def test_missing_or_failed_store_leaves_classifier_available(self):
        self.assertIsNone(await self.index.match("Лактат", None))
        self.store.get.side_effect = RuntimeError("private-data")
        with self.assertLogs("catalogue_routing", "WARNING") as logs:
            for _ in range(2):
                self.assertIsNone(await self.index.match("Лактат", self.store))
        self.store.get.assert_called_once()
        self.assertNotIn("private-data", str(logs.output))
        self.assertNotIn("Лактат", str(logs.output))
