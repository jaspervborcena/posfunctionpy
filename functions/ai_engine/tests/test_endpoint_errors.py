import json
import unittest

from ai_engine.endpoint import _error_response
from ai_engine.exceptions.ai_exceptions import ConfigurationError, LLMProviderError


class EndpointErrorTests(unittest.TestCase):
    def test_configuration_error_identifies_the_invalid_setting(self):
        response = _error_response(
            ConfigurationError(
                "AI_LLM_BASE_URL must be configured.",
                code="llm_base_url_missing",
            ),
            "https://app.example",
        )
        payload = json.loads(response.get_data(as_text=True))

        self.assertEqual(response.status_code, 503)
        self.assertEqual(payload["errorCode"], "llm_base_url_missing")
        self.assertEqual(payload["error"], "AI_LLM_BASE_URL must be configured.")
        self.assertEqual(
            response.headers["Access-Control-Allow-Origin"],
            "https://app.example",
        )

    def test_provider_error_returns_safe_code_and_http_status(self):
        response = _error_response(
            LLMProviderError(
                "The LLM provider rejected AI_LLM_MODEL.",
                code="llm_model_rejected",
                provider_status=404,
            ),
            None,
        )
        payload = json.loads(response.get_data(as_text=True))

        self.assertEqual(response.status_code, 502)
        self.assertEqual(payload["errorCode"], "llm_model_rejected")
        self.assertEqual(payload["providerStatus"], 404)
        self.assertEqual(payload["error"], "The LLM provider rejected AI_LLM_MODEL.")


if __name__ == "__main__":
    unittest.main()
