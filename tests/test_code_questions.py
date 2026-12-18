"""Offline checks for whole-message codes, mixed requests and manual code mode."""
import ast
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call


HANDLERS = Path(__file__).resolve().parents[1] / "bot" / "handlers"


def module(name):
    spec = importlib.util.spec_from_file_location(name, HANDLERS / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


routing = module("catalogue_routing")


class CodeQuestionTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_requests_override_incorrect_model_and_timeout(self):
        names = routing.CatalogueNames()
        for kind, score in (("code", 1.0), ("name", 0.99), ("profile", 1.0), ("general", 0.2)):
            classifier = Mock(classify_with_certainty=AsyncMock(return_value=(kind, score, {"method": "llm"})))
            for text in ("AN38AC в какой пробирке отправлять ?", "срок выполнения АН 7315MT",
                         "Как хранить an116", "AN510C-K нужна ли подготовка", "AN5 объём крови",
                         "Куда отправлять AN38AC", "Какой контейнер для профиля AN270ОБС?"):
                actual, confidence, _ = await names.resolve(text, classifier, None)
                self.assertEqual(actual, "general", (kind, text))
                self.assertGreater(confidence, 0.85, text)

    async def test_real_split_code_and_catalogue_names(self):
        store = Mock()
        store.get.return_value = {"metadatas": [{"test_code": "AN270ОБС", "test_name": "Фруктозамин",
                                                  "department": "Цитологическое исследование"}]}
        names = routing.CatalogueNames()
        ai = Mock(classify_with_certainty=AsyncMock(return_value=("general", 0.2, {"error": "timeout"})))
        self.assertEqual((await names.resolve("AN270 обс", ai, store))[2]["catalogue_code"], "AN270ОБС")
        for text, expected in (("цитология", "name"), ("фруктозамин", "name"), ("профиль кошки", "profile")):
            self.assertEqual((await names.resolve(text, ai, store))[0], expected)
        for text in ("AN38AC", "ан 116", "AN510C-K", "AN270ОБС", "116"):
            self.assertTrue(names.pure_code(text))
        self.assertFalse(names.pure_code("AN38AC в какой пробирке отправлять ?"))

    def test_exact_context_and_no_order_ids(self):
        processor = Mock()
        docs = [SimpleNamespace(metadata={"test_code": code}) for code in ("AN38AC", "AN116")]
        processor.search_test.side_effect = [[(doc, 1.0)] for doc in docs]
        text = "Сравни ан 38AC и AN116, AN116. Объём 3 мл. ИНЗ 12345678"
        self.assertEqual(routing.question_documents(processor, text, 60), docs)
        self.assertEqual(processor.search_test.call_args_list,
                         [call(filter_dict={"test_code": code}, top_k=1) for code in ("AN38AC", "AN116")])
        processor.search_test.side_effect = None
        processor.search_test.return_value = [(docs[0], 0.59), (docs[1], 0.1)]
        self.assertEqual(routing.question_documents(processor, "AN7777 сроки?", 60), [])
        self.assertEqual(routing.question_documents(processor, "Кровь 3 мл", 60), docs[:1])
        processor.search_test.assert_called_with(query="Кровь 3 мл", top_k=60)

    async def test_manual_code_mode_does_not_normalise_prose(self):
        path = HANDLERS / "questions.py"
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        functions = {n.name: n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)}
        vk = "_handle_general_question" in functions
        handler = "_handle_code_search_internal" if vk else "handle_code_search_with_text"
        parse_code = getattr(routing, "extract_catalogue_code_query", None) or module("query_routing").extract_catalogue_code_query
        answer = AsyncMock()
        ns = {"extract_catalogue_code_query": parse_code, "_answer_personal_results_request": AsyncMock(return_value=False),
              "_handle_general_question": answer, "handle_general_question": answer}
        source = ast.get_source_segment(path.read_text(encoding="utf-8-sig"), functions[handler])
        exec("from __future__ import annotations\n" + source, ns)
        text = "AN38AC в какой пробирке отправлять ?"
        await ns[handler](None, None, 123, text, text) if vk else await ns[handler](None, None, text)
        answer.assert_awaited_once()
        self.assertIn(text, answer.await_args.args)
        for command in ("Покажи тест AN38AC", "ан 38AC", "AN38AC"):
            self.assertEqual(parse_code(command), "AN38AC")
