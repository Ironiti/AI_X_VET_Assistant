"""Exercise production search handlers without importing the bot or opening user data."""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

HANDLERS = Path(__file__).resolve().parents[1] / "bot" / "handlers"
ABBREVIATED = "смыв кишки на посев"
SHORT = "смыв отделяемого прямой кишки на посев"
LONG = SHORT + " с подтитровкой к антибиотикам"


class ExactNoMatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("catalogue_routing", HANDLERS / "catalogue_routing.py")
        routing = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(routing)
        self.names = routing.catalogue_names
        self.db = AsyncMock()
        self.db.user_exists.return_value = True
        self.state = AsyncMock()
        self.msg = SimpleNamespace(from_user=SimpleNamespace(id=42), chat=SimpleNamespace(id=42),
                                   from_id=42, peer_id=42, answer=AsyncMock())
        self.ns = dict(asyncio=asyncio, logger=logging.getLogger(__name__), db=self.db,
                       catalogue_names=self.names, _update_session=Mock(),
                       QuestionStates=SimpleNamespace(waiting_for_search_type="search"),
                       _answer_personal_results_request=AsyncMock(return_value=False),
                       is_personal_results_request=lambda _: False,
                       choose_action=AsyncMock(side_effect=AssertionError("unexpected AI call")), llm=None)
        tree = ast.parse((HANDLERS / "questions.py").read_text(encoding="utf-8-sig"))
        names = {"handle_universal_search", "handle_dialog_message", "handle_name_search",
                 "handle_code_search", "_route_dialog_action", "_answer_no_match"}
        tree.body = [f for f in tree.body if isinstance(f, ast.AsyncFunctionDef) and f.name in names]
        for f in tree.body:
            f.decorator_list.clear()
        exec(compile(tree, "questions.py", "exec"), self.ns)

    async def test_only_a_single_empty_reply_on_every_entry(self):
        for entry in ("handle_universal_search", "handle_dialog_message", "handle_name_search", "handle_code_search"):
            if entry not in self.ns:
                continue
            for query in (ABBREVIATED, SHORT, LONG, SHORT.upper() + "?", LONG.replace(" ", "   \n") + ".",
                          ABBREVIATED + " /", SHORT + "/", LONG + "/", LONG.upper() + " / ?"):
                with self.subTest(entry=entry, query=query):
                    self.msg.text = query
                    self.msg.answer.reset_mock()
                    self.db.reset_mock()
                    self.state.reset_mock()
                    await self.ns[entry](self.msg, self.state)
                    self.msg.answer.assert_awaited_once_with("Ничего не найдено")
                    self.ns["choose_action"].assert_not_awaited()
                    reset = self.state.set if "handle_name_search" not in self.ns else self.state.set_state
                    reset.assert_awaited_once_with("search")
                    self.db.add_request_stat.assert_awaited_once_with(
                        user_id=42, request_type="question", request_text=query)
                    self.db.add_search_history.assert_awaited_once_with(
                        user_id=42, search_query=query, search_type="text", success=False)
                    self.db.log_request_metric.assert_awaited_once()
                    metric = self.db.log_request_metric.await_args.kwargs
                    self.assertEqual((metric["request_type"], metric["success"], metric["has_answer"],
                                      metric["error_message"]), ("name_search", True, False, None))

    def test_not_a_substring_or_keyword_ban(self):
        for text in ("посев", "AN474-М", "AN474-А", "смыв отделяемого прямой кишки",
                     SHORT.replace("прямой кишки", "раны"), SHORT + " у собаки",
                     ABBREVIATED + "/AN5", LONG + "/другое", "Как отправить " + ABBREVIATED + "?",
                     "Как отправить " + SHORT + "?", LONG + " и другие исследования"):
            with self.subTest(text=text):
                self.assertFalse(self.names.is_excluded(text))
