"""Deadline fallback protects existing answers and never guesses a test."""
import importlib.util
from pathlib import Path
import sys
import unittest


module_path = Path(__file__).resolve().parents[1] / 'bot/handlers/answer_deadlines.py'
spec = importlib.util.spec_from_file_location('_test_deadline_resolver', module_path)
deadlines = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = deadlines
spec.loader.exec_module(deadlines)


class TestAnswerDeadlines(unittest.TestCase):
    def setUp(self):
        self.catalogue = deadlines.Deadlines({
            code: deadlines.Card(code, title, term, state)
            for code, title, term, state in (
                ('AN116', 'Общий анализ мочи (с микроскопией осадка)', '1 сутки', ''),
                ('AN30TG', 'Триглицериды', '1 сутки', ''),
                ('AN31CHOL', 'Холестерин', '1 сутки', ''),
                ('AN239RAB', 'Определение титра антител к бешенству (сертификат)', '21 сутки', ''),
                ('AN239RABCT', 'Определение титра антител к бешенству CITO (сертификат)', '7 суток', ''),
                ('AN102PTH', 'Паратиреоидный гормон (ПТГ)', '2 суток', 'suspended'),
            )
        })

    def test_explicit_code_can_fix_missing_turnaround(self):
        answer = self.catalogue.answer('Сколько времени выполняют общий анализ мочи AN116?',
                                       'Не удалось найти срок AN116.')
        self.assertIn('AN116 — 1 сутки.', answer)
        self.assertIsNone(self.catalogue.answer('Срок выполнения общего анализа крови AN116?', ''))
        self.assertIsNone(self.catalogue.answer('Сколько делают анализ AN99999ZZZ?', ''))

    def test_retrieved_evidence_required_for_typo(self):
        query = 'ак долго выполняется анализ на холестирин?'
        old = 'Тест AN31CHOL. Подготовка: натощак 12 часов.'
        self.assertIsNone(self.catalogue.answer(query, old))
        self.assertIsNone(self.catalogue.answer(query, old + ' Тест AN30TG.', ('AN30TG', 'AN31CHOL')))
        self.assertIn('AN31CHOL — 1 сутки.', self.catalogue.answer(query, old, ('AN31CHOL',)))

    def test_standard_and_urgent_versions(self):
        text = self.catalogue.answer('Какой срок выполнения обычного титра антител к бешенству?')
        self.assertIn('AN239RAB — 21 сутки.', text)
        self.assertNotIn('AN239RABCT', text)
        text = self.catalogue.answer('срок выполнения антиел бешенство цито', 'Тест AN239RABCT.', ('AN239RABCT',))
        self.assertIn('AN239RABCT (CITO) — 7 суток.', text)
        self.assertNotIn('21 сутки', text)
        self.assertIsNone(self.catalogue.answer('Срок выполнения антиел бешенство?', 'Тест AN239RAB.', ('AN239RAB',)))

    def test_preserve_existing_answer_and_stoplist(self):
        query = 'Срок выполнения AN116?'
        self.assertIsNone(self.catalogue.answer(query, 'AN116 — 1 сутки. Подготовка не требуется.'))
        query = 'Какой срок выполнения AN102PTH?'
        answer = self.catalogue.answer(query, 'Уточните срок исследования.')
        self.assertIn('стоп-листе', answer)
        self.assertNotIn('2 суток', answer)
        self.assertIsNone(self.catalogue.answer(query, 'Исследование временно приостановлено.'))

    def test_non_deadline_requests_are_ignored(self):
        for query in ('AN116', 'цитология', 'Какой срок хранения образца AN116?',
                      'Когда будет готов мой анализ AN116?', 'Срок выполнения AN116 и AN30TG?',
                      'Срок готовности анализа на антитела?', 'Как собирать мочу на общий анализ?'):
            self.assertIsNone(self.catalogue.answer(query, 'Тест AN116.', ('AN116',)), query)


if __name__ == '__main__':
    unittest.main()
