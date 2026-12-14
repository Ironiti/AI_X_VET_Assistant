"""Regression checks for exact catalog reads. No bot credentials or API required."""
import unittest
from unittest.mock import Mock

from src.data_vectorization import DataProcessor


class ExactCatalogLookupTests(unittest.TestCase):
    def setUp(self):
        self.processor = DataProcessor()
        self.processor._expand_query = lambda text: text
        self.store = self.processor.vector_store = Mock()
        self.rows = {
            "documents": ["full preanalytics", "second"],
            "metadatas": [{"test_code": "AN38AC", "extra": "keep"}, {"test_code": "AN5"}],
        }

    def test_exact_card_uses_filtered_read_and_keeps_all_fields(self):
        self.store.get.return_value = {k: v[:1] for k, v in self.rows.items()}
        result = self.processor.search_test(filter_dict={"test_code": "an38ac"})
        self.store.get.assert_called_once_with(where={"test_code": "AN38AC"})
        self.store.similarity_search_with_score.assert_not_called()
        [(doc, score)] = result
        self.assertEqual((doc.page_content, doc.metadata, score),
                         ("full preanalytics", self.rows["metadatas"][0], 1.0))

    def test_legacy_mixed_case_code_still_found_on_miss(self):
        self.rows["metadatas"][0]["test_code"] = "An38Ac"
        self.store.get.side_effect = [{"documents": [], "metadatas": []}, self.rows]
        [(doc, _)] = self.processor.search_test(filter_dict={"test_code": "AN38AC"})
        self.assertEqual(doc.metadata["test_code"], "An38Ac")

    def test_missing_code_never_substitutes_another_card(self):
        self.store.get.side_effect = [{"documents": [], "metadatas": []}, self.rows]
        self.assertEqual(self.processor.search_test(filter_dict={"test_code": "AN404404"}), [])

    def test_other_filters_and_semantic_search_are_unchanged(self):
        self.store.get.return_value = self.rows
        result = self.processor.search_test(filter_dict={"test_code": "an38ac", "extra": "KEEP"})
        self.assertEqual(len(result), 1)
        self.store.get.assert_called_once_with()
        self.store.reset_mock()
        self.store.similarity_search_with_score.return_value = []
        result = self.processor.search_test(query="Цитология", top_k=60)
        self.store.get.assert_not_called()
        self.store.similarity_search_with_score.assert_called_once_with("цитология", k=60)
        self.assertIs(result, self.store.similarity_search_with_score.return_value)
