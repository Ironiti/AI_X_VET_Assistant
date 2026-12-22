"""Offline name search: distinguish an unavailable selector from an empty catalogue."""
from __future__ import annotations

import ast
import asyncio
import hashlib
import html
import inspect
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

HANDLERS = Path(__file__).resolve().parents[1] / "bot" / "handlers"


def bind(ns, filename, *functions):
    # Importing the complete bot would initialize live storage and API clients.
    path = HANDLERS / filename
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    tree.body = [node for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in functions]
    exec(compile(tree, str(path), "exec"), ns)


def item(code, name):
    return SimpleNamespace(metadata={"test_code": code, "test_name": name, "department": "Биохимия"})


class NameSearchOutageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.test = item("AN17FRU", "Фруктозамин")
        self.profile = item("AN13ОБС", "Контрольный профиль")
        self.db = AsyncMock()
        self.select = AsyncMock()
        self.keyboard = Mock()
        self.message = SimpleNamespace(from_user=SimpleNamespace(id=42), text="фруктозамин",
                                       ctx_api=None, answer=AsyncMock())
        self.state = AsyncMock()
        self.state.get_data.return_value = {}

    async def search(self, candidates, selected):
        hits = [(doc, float(i)) for i, doc in enumerate(candidates)]
        self.select.return_value = selected
        processor = Mock()
        processor.search_test.return_value = hits
        ns = dict(
            asyncio=asyncio, hashlib=hashlib, html=html, datetime=datetime, time=time,
            user_processing_locks={42: asyncio.Lock()}, db=self.db, logger=Mock(),
            DataProcessor=lambda: processor, TEXT_SEARCH_TOP_K=80, ITEMS_PER_PAGE=5,
            apply_animal_filter=AsyncMock(return_value=(hits, set())), select_best_match=self.select,
            run_search_io=AsyncMock(return_value=hits), LOADING_GIF_ID=None, get_dialog_kb=Mock(),
            safe_cancel_animation=AsyncMock(), safe_delete_message=AsyncMock(),
            cleanup_old_search_results=AsyncMock(), feedback_system=AsyncMock(),
            create_paginated_keyboard=self.keyboard, create_test_link=lambda code: code,
            sanitize_test_code_for_display=str, QuestionStates=SimpleNamespace(waiting_for_search_type="ask"),
            TypingAnimator=Mock(return_value=AsyncMock()), get_loading_gif_id=AsyncMock(return_value=None),
            send_loading_message=AsyncMock(return_value=None), _get_session=lambda _: {}, _update_session=Mock(),
        )
        bind(ns, "utils.py", "is_profile_test")
        bind(ns, "questions.py", "_rerank_hits_by_query", "_handle_name_search_internal")
        handler = ns["_handle_name_search_internal"]
        vk = "peer_id" in inspect.signature(handler).parameters
        self.keyboard.return_value = "results" if vk else ("results", 1, len(selected))
        await handler(self.message, self.state, search_text=self.message.text, **({"peer_id": 42} if vk else {}))
        return "\n".join(call.args[0] for call in self.message.answer.await_args_list)

    def check_metrics(self, success, has_answer):
        self.db.log_request_metric.assert_awaited_once()
        metric = self.db.log_request_metric.await_args.kwargs
        self.assertEqual(metric["request_type"], "name_search")
        self.assertIs(metric["success"], success)
        self.assertIs(metric["has_answer"], has_answer)
        self.db.add_search_history.assert_awaited_once()
        history = self.db.add_search_history.await_args.kwargs
        self.assertIs(history["success"], has_answer)
        if not has_answer:
            self.assertFalse(history.get("found_test_code"))
            self.db.update_user_frequent_test.assert_not_awaited()
            self.keyboard.assert_not_called()

    async def test_unavailable_selection_is_not_a_successful_search(self):
        text = await self.search([self.test, self.profile], [])
        self.select.assert_awaited_once()
        self.check_metrics(False, False)
        self.assertRegex(text.lower(), "не удалось|позже|временно|повторите|недоступ")
        self.assertNotRegex(text, "AN13ОБС|AN17FRU|Найдено|не найдены")

    async def test_empty_catalogue_is_not_a_technical_failure(self):
        text = await self.search([], [])
        self.select.assert_not_awaited()
        self.check_metrics(True, False)
        self.assertIn("не найдены", text)

    async def test_profile_only_is_visible_on_first_page(self):
        text = await self.search([self.profile], [self.profile])
        self.assertEqual(self.keyboard.call_args.kwargs["current_view"], "profiles")
        self.assertIn("AN13ОБС", text)
        self.assertIn("Контрольный профиль", text)
        self.check_metrics(True, True)

    async def test_mixed_results_open_on_tests(self):
        docs = [self.test, self.profile]
        text = await self.search(docs, docs)
        self.assertEqual(self.keyboard.call_args.kwargs["current_view"], "tests")
        self.assertEqual(self.keyboard.call_args.kwargs["profiles_count"], 1)
        self.assertIn("AN17FRU", text)
        self.assertIn("Фруктозамин", text)
        self.assertNotIn("AN13ОБС", text)
        self.check_metrics(True, True)
