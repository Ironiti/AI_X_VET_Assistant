"""Exercise the actual general question prompt and response filter without network access."""
import ast
import asyncio
import inspect
from pathlib import Path
import re
import unittest


class GeneralPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        file = Path(__file__).resolve().parents[1] / "bot/handlers/questions.py"
        tree = ast.parse(file.read_text(encoding="utf-8-sig"))
        handler = next(n for n in tree.body if getattr(n, "name", "") in
                       ("handle_general_question", "_handle_general_question"))
        assignment = next(n for n in ast.walk(handler) if isinstance(n, ast.Assign)
                          and any(getattr(t, "id", "") == "system_prompt" for t in n.targets))
        cls.prompt = eval(compile(ast.Expression(assignment.value), str(file), "eval"),
                          {"context_info": "Карточка из каталога", "user_name": "Анна"})
        functions = [n for n in tree.body if getattr(n, "name", "") in
                     ("_is_unhelpful_answer", "_contains_specialist_recommendation")]
        cls.ns = {"re": re}
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(file), "exec"), cls.ns)

    def rejected(self, answer):
        value = self.ns["_is_unhelpful_answer"](answer, "Чем отличается профиль от теста?")
        return asyncio.run(value) if inspect.isawaitable(value) else value

    def test_comparison_policy(self):
        self.assertIn("Карточка из каталога", self.prompt)
        self.assertIn("объясни различия", self.prompt)
        self.assertIn("только из карточек", self.prompt)
        self.assertIn("не придумывай", self.prompt.lower())
        self.assertNotIn("весь ответ состоит только из", self.prompt)

    def test_keep_explanation_before_referral_but_not_empty_response(self):
        self.assertFalse(self.rejected(
            "Профиль объединяет несколько исследований. Для уточнения обратитесь к специалисту лаборатории."))
        self.assertTrue(self.rejected("Обратитесь к специалисту лаборатории."))
        for intro in ("Пожалуйста", "Извините", "Для уточнения"):
            self.assertTrue(self.rejected(f"{intro}, обратитесь к специалисту лаборатории."))
        self.assertTrue(self.rejected(""))
