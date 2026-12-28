import os
import unittest
from unittest.mock import patch

from ai_engine.config.settings import get_settings
from ai_engine.exceptions.ai_exceptions import ConfigurationError


class AIReportingSettingsTests(unittest.TestCase):
    def test_secret_values_override_environment_values(self):
        with patch.dict(
            os.environ,
            {
                "AI_REPORTING_ENABLED": "false",
                "AI_LLM_BASE_URL": "https://env.example/v1",
                "AI_LLM_PROVIDER": "ignored-environment-provider",
                "AI_LLM_MODEL": "environment-model",
            },
        ):
            settings = get_settings(
                enabled_secret="true",
                provider_secret="openai_compatible",
                provider_base_url_secret="https://api.openai.com/v1",
                model_secret="gpt-6-luna",
            )

        self.assertTrue(settings.enabled)
        self.assertEqual(settings.provider, "openai_compatible")
        self.assertEqual(settings.provider_base_url, "https://api.openai.com/v1")
        self.assertEqual(settings.model, "gpt-6-luna")

    def test_provider_environment_value_remains_a_fallback(self):
        with patch.dict(os.environ, {"AI_LLM_PROVIDER": "openai_compatible"}):
            settings = get_settings()

        self.assertEqual(settings.provider, "openai_compatible")

    def test_invalid_enable_secret_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            get_settings(enabled_secret="sometimes")


if __name__ == "__main__":
    unittest.main()
