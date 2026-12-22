"""Run the real selector with synthetic catalogue entries and a fake provider."""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

HANDLERS = Path(__file__).resolve().parents[1] / "bot/handlers"


def hit(code, name, distance):
    fields = dict(test_code=code, test_name=name, code_letters="", encoded="",
                  department="Отдел", biomaterial_type="")
    return SimpleNamespace(metadata=fields), distance


class NameSelectorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.model, self.log = AsyncMock(), Mock()
        self.ns = dict(
            llm=self.model, logger=self.log, re=re,
            SystemMessage=lambda content: ("system", content),
            HumanMessage=lambda content: ("user", content),
            expand_query_with_abbreviations=lambda q: q,
            extract_and_remove_department_from_query=lambda q: (q.lower(), ""),
        )
        for filename, names in [
            ("score_test.py", {"get_priority_tests_for_query", "select_best_match", "original_select_best_match"}),
            ("questions.py", {"_rerank_hits_by_query"}),
        ]:
            path = HANDLERS / filename
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            tree.body = [node for node in tree.body if getattr(node, "name", "") in names]
            exec(compile(tree, str(path), "exec"), self.ns)
        self.hits = [hit("AN13ОБС", "Профиль", 0.9), hit("AN17FRU", "Фруктозамин", 0.1)]

    async def choose(self, query, hits, reply):
        self.model.agenerate.return_value = SimpleNamespace(generations=[[SimpleNamespace(text=reply)]])
        hits = self.ns["_rerank_hits_by_query"](hits, query)
        docs = await self.ns["select_best_match"](query, hits)
        return [d.metadata["test_code"] for d in docs]

    async def test_roles_and_exact_name_before_profiles(self):
        codes = await self.choose("ФРУКТОЗАМИН", self.hits, "2, 2")
        self.assertEqual(codes, ["AN17FRU", "AN13ОБС"])
        system, user = self.model.agenerate.await_args.args[0][0]
        self.assertEqual((system[0], user[0]), ("system", "user"))
        self.assertIn("ФРУКТОЗАМИН", user[1])
        self.assertNotIn("ФРУКТОЗАМИН", system[1])
        self.assertLess(system[1].index("an17fru"), system[1].index("an13обс"))

    async def test_cytology_has_priority_over_unrelated_distant_hit(self):
        hits = [hit("AN373КМ", "Лейшмания", 0.99), hit("AN501", "Цитологическое исследование", 0.2),
                hit("AN505ГИЭ", "Цитологическое исследование", 0.3)]
        self.assertEqual(await self.choose("Цитология", hits, "2,1"), ["AN501", "AN505ГИЭ"])

    async def test_provider_failure_never_picks_first_item(self):
        self.model.agenerate.side_effect = RuntimeError("sensitive exception body")
        self.assertEqual(await self.choose("Цитология", self.hits, ""), [])
        self.model.agenerate.assert_awaited_once()
        self.assertNotIn("sensitive exception body", str(self.log.warning.call_args))

    async def test_incomplete_or_invalid_choices_are_not_valid_results(self):
        for text in ["", "нет", "0", "33", "2, 5", "1, нет", "-1"]:
            with self.subTest(reply=text):
                self.assertEqual(await self.choose("Название", self.hits, text), [])

    async def test_filtered_indices_and_empty_candidates(self):
        self.assertEqual(await self.choose("Название", [], ""), [])
        self.model.agenerate.assert_not_awaited()
        self.ns["extract_and_remove_department_from_query"] = lambda q: (q, "Отдел")
        self.hits[1][0].metadata["department"] = "Другой отдел"
        self.assertEqual(await self.choose("Название", self.hits, "2"), [])
        self.assertIn("1-1", self.model.agenerate.await_args.args[0][0][0][1])
