"""Exercise provider routing without loading bot configuration or making requests."""
import os
import runpy
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


PROVIDER = Path(__file__).resolve().parents[1] / "models" / "ai_provider.py"


class ProviderTests(unittest.TestCase):
    def load(self, name, **settings):
        config = types.ModuleType("config")
        config.POLZA_AI_API_KEY = "polza-demo"
        config.OPENROUTER_API_KEY = "router-demo"
        env = patch.dict(os.environ, {"AI_PROVIDER": name, **settings}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        with patch.dict(sys.modules, {"config": config}):
            return runpy.run_path(str(PROVIDER))

    def test_aiai_chat_and_embedding(self):
        p = self.load("aiai", AIAI_API_KEY="demo", POLZA_CHAT_MODEL="other")
        self.assertEqual(p["api_settings"](), ("https://api.aiai.by/v1", "demo"))
        for model in ("google/gemini-2.5-flash-lite", "@preset/vet-ai-agent"):
            self.assertEqual(p["chat_model_name"](model), "gemini-3.1-flash-lite")
        self.assertEqual(p["chat_model_name"]("other"), "other")
        self.assertEqual(p["embedding_api_model_name"]("text-embedding-3-large"), "text-embedding-3-large")

    def test_missing_aiai_key_does_not_use_other_keys(self):
        p = self.load("aiai", TIMEWEB_AI_API_KEY="other")
        with self.assertRaisesRegex(RuntimeError, "AIAI_API_KEY"):
            p["api_settings"]()

    def test_polza_and_timeweb_remain_selectable(self):
        polza = self.load("polza", POLZA_CHAT_MODEL="google/gemini-3.1-flash-lite")
        self.assertEqual(polza["api_settings"]()[1], "polza-demo")
        self.assertEqual(polza["chat_model_name"]("@preset/vet-ai-agent"), "google/gemini-3.1-flash-lite")
        timeweb = self.load("timeweb", TIMEWEB_AI_API_KEY="tw-demo")
        self.assertEqual(timeweb["api_settings"](), ("https://api.timeweb.ai/v1", "tw-demo"))
        self.assertEqual(timeweb["embedding_api_model_name"]("text-embedding-3-large"), "openai/text-embedding-3-large")


if __name__ == "__main__":
    unittest.main()
