"""Exercise the actual callback and fallback handlers without starting a bot."""
import ast
import asyncio
import logging
import os
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock


ROOT = Path(os.environ.get("AI_VET_TEST_ROOT", Path(__file__).resolve().parents[1]))


def extract(filename, names, **namespace):
    path = ROOT / "bot/handlers" / filename
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    chosen = [node for node in tree.body if getattr(node, "name", None) in names]
    assert len(chosen) == len(names)
    for node in chosen:
        node.decorator_list = []
    future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
    namespace.update(logger=logging.getLogger("routing-test"), asyncio=asyncio, re=re)
    if filename == "questions.py":
        import importlib.util
        spec = importlib.util.spec_from_file_location("catalogue_routing", path.with_name("catalogue_routing.py"))
        routing = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(routing)
        namespace["catalogue_names"] = routing.catalogue_names
    exec(compile(ast.fix_missing_locations(ast.Module(body=[future] + chosen, type_ignores=[])),
                 str(path), "exec"), namespace)
    return namespace


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_free_text_goes_to_model_as_original_message(self):
        ns = extract("ultimate_classifier.py", {"UltimateQuestionClassifier"},
                     SystemMessage=SimpleNamespace, HumanMessage=SimpleNamespace)
        for query, answer in [("Фруктозамин", "name"), ("цитология", "name"),
                              ("AN38AC в какой пробирке отправлять?", "general"),
                              ("подберите панель для собаки", "profile")]:
            with self.subTest(query=query):
                reply = SimpleNamespace(generations=[[SimpleNamespace(
                    text=f"TYPE: {answer}\nCONFIDENCE: 1")]])
                model = SimpleNamespace(agenerate=AsyncMock(return_value=reply))
                classifier = ns["UltimateQuestionClassifier"](model)
                kind, confidence, info = await classifier.classify_with_certainty(query)
                self.assertEqual((kind, confidence, info["method"]), (answer, 1, "llm"))
                model.agenerate.assert_awaited_once()
                system, user = model.agenerate.await_args.args[0][0]
                self.assertNotIn(query, system.content)
                self.assertEqual(user.content, query)

    async def test_model_failures_are_distinguishable_without_sensitive_values(self):
        ns = extract("ultimate_classifier.py", {"UltimateQuestionClassifier"}, SystemMessage=SimpleNamespace, HumanMessage=SimpleNamespace)
        for error, expected in [(asyncio.TimeoutError(), "timeout"),
                                (RuntimeError("secret-token"), "provider_error"), (None, "invalid_response")]:
            with self.subTest(expected=expected), self.assertLogs("routing-test", "WARNING") as logs:
                reply = SimpleNamespace(generations=[[SimpleNamespace(text="secret-answer")]])
                model = SimpleNamespace(agenerate=AsyncMock(side_effect=error, return_value=reply))
                classifier = ns["UltimateQuestionClassifier"](model)
                kind, confidence, info = await classifier.classify_with_certainty("secret-query")
                self.assertEqual((kind, confidence), ("general", 0.4))
                self.assertEqual(info["error"], expected)
                self.assertIn(expected, str(logs.output))
                self.assertNotIn("secret", str((logs.output, info)))

    async def test_callbacks_keep_chat_and_use_clicker_for_search_and_metrics(self):
        search, clarify, recover = AsyncMock(), AsyncMock(), AsyncMock()
        ns = extract("questions.py", {"create_mock_message", "handle_clarify_search_callback",
                                      "handle_confirm_search_callback", "handle_recover_search"},
                     QuestionStates=SimpleNamespace(waiting_for_name="name", clarifying_search="clarify"),
                     safe_callback_answer=AsyncMock(), safe_edit_reply_markup=AsyncMock(),
                     get_dialog_kb=Mock(), handle_name_search_with_text=search,
                     _clarify_with_llm=clarify, handle_universal_search=recover)
        query = "Триглицериды"
        state = SimpleNamespace(get_data=AsyncMock(return_value={
            "query_classification": {"original_query": query, "type": "name"},
            "pending_search_query": query,
        }), update_data=AsyncMock(), set_state=AsyncMock())
        bot_user, clicker = SimpleNamespace(id=900), SimpleNamespace(id=123)
        message = SimpleNamespace(from_user=bot_user, chat=SimpleNamespace(id=42), bot=Mock(),
                                  answer=AsyncMock(), edit_reply_markup=AsyncMock(), delete=AsyncMock())
        for data, handler, target in [
            ("clarify_search:name", "handle_clarify_search_callback", search),
            ("confirm_search:yes", "handle_confirm_search_callback", search),
            ("confirm_search:no", "handle_confirm_search_callback", clarify),
            ("recover_search:execute", "handle_recover_search", recover),
        ]:
            with self.subTest(data=data):
                target.reset_mock()
                callback = SimpleNamespace(data=data, from_user=clicker, message=message, answer=AsyncMock())
                await ns[handler](callback, state)
                target.assert_awaited_once()
                wrapped = target.await_args.args[0]
                self.assertIs(wrapped.from_user, clicker)
                self.assertIs(wrapped.chat, message.chat)
                self.assertIs(wrapped.bot, message.bot)
                self.assertEqual(wrapped.text, query)
                self.assertIs(message.from_user, bot_user)
        # mini app launches still pass a user message without a callback.
        direct = SimpleNamespace(from_user=clicker, chat=message.chat)
        self.assertIs(ns["create_mock_message"](direct, query).from_user, clicker)
