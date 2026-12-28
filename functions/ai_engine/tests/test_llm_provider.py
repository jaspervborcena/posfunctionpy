import json
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import requests

from ai_engine.exceptions.ai_exceptions import ConfigurationError, LLMProviderError
from ai_engine.llm.provider import OpenAICompatibleProvider


class LLMProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = OpenAICompatibleProvider(
            "https://llm.example/v1",
            "test-model",
            "test-key",
            5,
        )

    def test_sends_question_with_structured_plan_schema(self):
        response = MagicMock()
        response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "status": "clarification",
                                "clarification": "Which metric should be used?",
                                "title": "Clarification",
                                "entity": None,
                                "metrics": [],
                                "dimensions": [],
                                "filters": [],
                                "date_range": None,
                                "sort": [],
                                "limit": 10,
                            }
                        )
                    }
                }
            ]
        }
        with patch(
            "ai_engine.llm.provider.requests.post",
            return_value=response,
        ) as post:
            result = self.provider.create_plan("Show a report", date(2026, 2, 12))

        self.assertEqual(result["status"], "clarification")
        request_payload = post.call_args.kwargs["json"]
        self.assertEqual(request_payload["messages"][1]["content"], "Show a report")
        self.assertNotIn("temperature", request_payload)
        response_format = request_payload["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertTrue(response_format["json_schema"]["strict"])
        plan_schema = response_format["json_schema"]["schema"]["properties"]
        self.assertIn("status", plan_schema["dimensions"]["items"]["enum"])
        self.assertIn(
            "all_status_order_count",
            plan_schema["metrics"]["items"]["enum"],
        )
        self.assertEqual(
            post.call_args.kwargs["headers"]["Authorization"],
            "Bearer test-key",
        )

    def test_rejects_malformed_provider_content(self):
        response = MagicMock()
        response.json.return_value = {
            "choices": [{"message": {"content": "not json"}}]
        }
        with (
            patch("ai_engine.llm.provider.requests.post", return_value=response),
            self.assertRaises(LLMProviderError),
        ):
            self.provider.create_plan("Show a report", date(2026, 2, 12))

    def test_identifies_model_rejection_without_exposing_provider_body(self):
        response = MagicMock()
        response.status_code = 404
        response.json.return_value = {
            "error": {
                "code": "model_not_found",
                "param": "model",
                "message": "The model test-model does not exist.",
            }
        }
        response.raise_for_status.side_effect = requests.HTTPError(response=response)

        with (
            patch("ai_engine.llm.provider.requests.post", return_value=response),
            self.assertRaises(LLMProviderError) as raised,
        ):
            self.provider.create_plan("Show a report", date(2026, 2, 12))

        self.assertEqual(raised.exception.code, "llm_model_rejected")
        self.assertEqual(raised.exception.provider_status, 404)
        self.assertEqual(
            raised.exception.provider_error_type,
            None,
        )
        self.assertEqual(
            raised.exception.provider_error_code,
            "model_not_found",
        )
        self.assertEqual(
            raised.exception.provider_error_param,
            "model",
        )
        self.assertNotIn("test-model does not exist", str(raised.exception))
        self.assertNotIn("test-key", str(raised.exception))

    def test_identifies_missing_provider_endpoint(self):
        response = MagicMock()
        response.status_code = 404
        response.json.return_value = {"error": {"message": "Not Found"}}
        response.raise_for_status.side_effect = requests.HTTPError(response=response)

        with (
            patch("ai_engine.llm.provider.requests.post", return_value=response),
            self.assertRaises(LLMProviderError) as raised,
        ):
            self.provider.create_plan("Show a report", date(2026, 2, 12))

        self.assertEqual(raised.exception.code, "llm_endpoint_not_found")
        self.assertEqual(raised.exception.provider_status, 404)
        self.assertIn("AI_LLM_BASE_URL", str(raised.exception))

    def test_identifies_rejected_api_key(self):
        response = MagicMock()
        response.status_code = 401
        response.json.return_value = {
            "error": {
                "code": "invalid_api_key",
                "message": "Sensitive provider response",
            }
        }
        response.raise_for_status.side_effect = requests.HTTPError(response=response)

        with (
            patch("ai_engine.llm.provider.requests.post", return_value=response),
            self.assertRaises(LLMProviderError) as raised,
        ):
            self.provider.create_plan("Show a report", date(2026, 2, 12))

        self.assertEqual(raised.exception.code, "llm_api_key_rejected")
        self.assertEqual(raised.exception.provider_status, 401)
        self.assertNotIn("Sensitive provider response", str(raised.exception))

    def test_identifies_invalid_base_url_without_exposing_request_details(self):
        with (
            patch(
                "ai_engine.llm.provider.requests.post",
                side_effect=requests.exceptions.InvalidURL("private URL details"),
            ),
            self.assertRaises(LLMProviderError) as raised,
        ):
            self.provider.create_plan("Show a report", date(2026, 2, 12))

        self.assertEqual(raised.exception.code, "llm_base_url_invalid")
        self.assertIn("AI_LLM_BASE_URL", str(raised.exception))
        self.assertNotIn("private URL details", str(raised.exception))

    def test_rejects_an_insecure_base_url(self):
        with self.assertRaises(ConfigurationError) as raised:
            OpenAICompatibleProvider(
                "http://llm.example/v1",
                "test-model",
                "test-key",
                5,
            )

        self.assertEqual(raised.exception.code, "llm_base_url_invalid")
        self.assertIn("AI_LLM_BASE_URL", str(raised.exception))

    def test_rejects_a_missing_model(self):
        with self.assertRaises(ConfigurationError) as raised:
            OpenAICompatibleProvider(
                "https://llm.example/v1",
                "",
                "test-key",
                5,
            )

        self.assertEqual(raised.exception.code, "llm_model_missing")
        self.assertIn("AI_LLM_MODEL", str(raised.exception))

    def test_identifies_unsupported_structured_output(self):
        response = MagicMock()
        response.status_code = 400
        response.json.return_value = {
            "error": {
                "code": "unsupported_parameter",
                "param": "response_format",
                "message": "Sensitive provider response",
            }
        }
        response.raise_for_status.side_effect = requests.HTTPError(response=response)

        with (
            patch("ai_engine.llm.provider.requests.post", return_value=response),
            self.assertRaises(LLMProviderError) as raised,
        ):
            self.provider.create_plan("Show a report", date(2026, 2, 12))

        self.assertEqual(
            raised.exception.code,
            "llm_structured_output_unsupported",
        )
        self.assertEqual(raised.exception.provider_status, 400)
        self.assertEqual(
            raised.exception.provider_error_type,
            None,
        )
        self.assertEqual(
            raised.exception.provider_error_param,
            "response_format",
        )
        self.assertEqual(
            raised.exception.provider_error_code,
            "unsupported_parameter",
        )
        self.assertNotIn("Sensitive provider response", str(raised.exception))

    def test_redacts_api_key_from_provider_error_diagnostics(self):
        response = MagicMock()
        response.status_code = 400
        response.json.return_value = {
            "error": {
                "type": "invalid_request_error",
                "message": "Invalid request for key test-key.",
                "param": "response_format",
                "code": "bad_request",
            }
        }
        response.raise_for_status.side_effect = requests.HTTPError(response=response)

        with (
            patch("ai_engine.llm.provider.requests.post", return_value=response),
            self.assertRaises(LLMProviderError) as raised,
        ):
            self.provider.create_plan("Show a report", date(2026, 2, 12))

        self.assertEqual(
            raised.exception.provider_error_type,
            "invalid_request_error",
        )
        self.assertEqual(
            raised.exception.provider_error_message,
            "Invalid request for key [REDACTED].",
        )
        self.assertNotIn("test-key", raised.exception.provider_error_message or "")
        self.assertNotIn("Sensitive provider response", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
