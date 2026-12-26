import json
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from ai_engine.exceptions.ai_exceptions import LLMProviderError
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
        response_format = request_payload["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertTrue(response_format["json_schema"]["strict"])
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


if __name__ == "__main__":
    unittest.main()
