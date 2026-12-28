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
                provider_error_type="invalid_request_error",
                provider_error_param="model",
                provider_error_code="model_not_found",
                provider_error_message="The requested model is unavailable.",
            ),
            None,
        )
        payload = json.loads(response.get_data(as_text=True))

        self.assertEqual(response.status_code, 502)
        self.assertEqual(payload["errorCode"], "llm_model_rejected")
        self.assertEqual(payload["providerStatus"], 404)
        self.assertEqual(payload["error"], "The LLM provider rejected AI_LLM_MODEL.")

    def test_logs_provider_error_details_without_exposing_them_to_client(self):
        error = LLMProviderError(
            "The LLM provider rejected the request.",
            code="llm_provider_bad_request",
            provider_status=400,
            provider_error_type="invalid_request_error",
            provider_error_param="response_format",
            provider_error_code="bad_request",
            provider_error_message="Schema property is not supported.",
        )

        with self.assertLogs("ai_engine.endpoint", level="WARNING") as logs:
            response = _error_response(error, None)

        payload = json.loads(response.get_data(as_text=True))
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("provider_error_message", payload)
        self.assertIn('"message": "Schema property is not supported."', logs.output[0])
        self.assertIn('"type": "invalid_request_error"', logs.output[0])
        self.assertIn('"param": "response_format"', logs.output[0])
        self.assertIn('"code": "bad_request"', logs.output[0])
        self.assertIn('"status": 400', logs.output[0])


if __name__ == "__main__":
    unittest.main()
