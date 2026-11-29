import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from app import create_app
from council import run_council
from providers import Completion, GeminiProvider, GroqProvider, OpenRouterProvider, ProviderError

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"


class FakeResponse:
    def __init__(self, payload, status=200, headers=None):
        self._payload = payload
        self.status_code = status
        self.headers = headers or {}
        self.text = json.dumps(payload, ensure_ascii=False)
        self.ok = 200 <= status < 300

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class StubProvider:
    def __init__(self, name, truncated=False):
        self.name = name
        self.label = name.title()
        self.ready = True
        self.truncated = truncated
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return Completion(f"{self.name} answer {len(self.prompts)}", truncated=self.truncated)


class OfflineTests(unittest.TestCase):
    def test_gemini_parses_text_and_keeps_key_out_of_json_headers(self):
        session = FakeSession([FakeResponse({"candidates": [{"content": {"parts": [{"text": "성공"}]}}]})])
        with patch.dict(os.environ, {"GEMINI_API_KEY": "secret", "ENABLE_GEMINI": "true"}, clear=False):
            provider = GeminiProvider(session)
            self.assertEqual(provider.generate("test"), "성공")
            _, kwargs = session.calls[0]
            self.assertNotIn("secret", json.dumps(kwargs["json"]))
            self.assertNotIn("secret", session.calls[0][0])

    def test_openai_compatible_providers_parse_text(self):
        payload = {"choices": [{"message": {"content": "성공"}}]}
        for cls, key in [(GroqProvider, "GROQ_API_KEY"), (OpenRouterProvider, "OPENROUTER_API_KEY")]:
            with self.subTest(cls=cls.__name__), patch.dict(os.environ, {key: "secret"}, clear=False):
                self.assertEqual(cls(FakeSession([FakeResponse(payload)])).generate("test"), "성공")

    def test_provider_error_exposes_details_not_authorization_header(self):
        session = FakeSession([FakeResponse({"error": {"message": "rate limited: do-not-leak", "type": "rate_limit"}}, 429, {"x-request-id": "req-1"})])
        with patch.dict(os.environ, {"GROQ_API_KEY": "do-not-leak"}, clear=False):
            with self.assertRaises(ProviderError) as caught:
                GroqProvider(session).generate("test")
        detail = caught.exception.to_dict()
        self.assertEqual(detail["status_code"], 429)
        self.assertNotIn("do-not-leak", json.dumps(detail))

    def test_council_is_exactly_four_calls(self):
        providers = {name: StubProvider(name) for name in ("gemini", "groq", "openrouter")}
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            result = run_council("질문", providers)
        self.assertTrue(result["ok"])
        self.assertEqual(result["calls_completed"], 4)
        self.assertEqual(sum(len(provider.prompts) for provider in providers.values()), 4)

    def test_status_never_returns_keys(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "hidden-key"}, clear=False):
            app = create_app({"TESTING": True})
            response = app.test_client().get("/api/status")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("hidden-key", response.get_data(as_text=True))


    def test_default_models_match_env_example(self):
        example = dict(
            line.split("=", 1) for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#") and "=" in line
        )
        for cls in (GeminiProvider, GroqProvider, OpenRouterProvider):
            with self.subTest(cls=cls.__name__), patch.dict(os.environ):
                os.environ.pop(cls.model_env, None)
                self.assertEqual(cls().config.model, example[cls.model_env])

    def test_openai_compatible_reports_truncation(self):
        payload = {"choices": [{"message": {"content": "부분 답변"}, "finish_reason": "length"}]}
        with patch.dict(os.environ, {"GROQ_API_KEY": "secret"}, clear=False):
            completion = GroqProvider(FakeSession([FakeResponse(payload)])).complete("test")
        self.assertEqual(completion, Completion("부분 답변", truncated=True))

    def test_gemini_reports_truncation(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "부분"}]}, "finishReason": "MAX_TOKENS"}]}
        with patch.dict(os.environ, {"GEMINI_API_KEY": "secret"}, clear=False):
            completion = GeminiProvider(FakeSession([FakeResponse(payload)])).complete("test")
        self.assertTrue(completion.truncated)

    def test_reasoning_budget_exhausted_is_explained(self):
        cases = [
            (GroqProvider, "GROQ_API_KEY", {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}),
            (GeminiProvider, "GEMINI_API_KEY", {"candidates": [{"finishReason": "MAX_TOKENS"}]}),
        ]
        for cls, key, payload in cases:
            with self.subTest(cls=cls.__name__), patch.dict(os.environ, {key: "secret"}, clear=False):
                with self.assertRaises(ProviderError) as caught:
                    cls(FakeSession([FakeResponse(payload)])).complete("test")
                self.assertEqual(caught.exception.error_type, "output_truncated")
                self.assertIn("MAX_OUTPUT_TOKENS", caught.exception.hint)

    def test_council_reports_truncated_steps(self):
        providers = {
            "gemini": StubProvider("gemini", truncated=True),
            "groq": StubProvider("groq"),
            "openrouter": StubProvider("openrouter"),
        }
        with patch.dict(os.environ, {"FINAL_PROVIDER": "groq"}, clear=False):
            result = run_council("질문", providers)
        self.assertEqual(result["truncated"], ["gemini"])
        synthesis_prompt = providers["groq"].prompts[-1]
        self.assertEqual(synthesis_prompt.count("잘렸을 수 있습니다"), 1)

    def test_synthesis_prompt_is_anonymized(self):
        providers = {name: StubProvider(name) for name in ("gemini", "groq", "openrouter")}
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            run_council("질문", providers)
        synthesis_prompt = providers["gemini"].prompts[-1]
        self.assertNotIn("provider=", synthesis_prompt)
        for label in ("A", "B", "C"):
            self.assertIn(f'<독립분석 id="{label}">', synthesis_prompt)
        for name in providers:
            self.assertIn(f"{name} answer 1", synthesis_prompt)

    def test_rejects_foreign_host_header(self):
        client = create_app({"TESTING": True}).test_client()
        self.assertEqual(client.get("/api/status").status_code, 200)
        self.assertEqual(client.get("/api/status", base_url="http://127.0.0.1:5000").status_code, 200)
        response = client.get("/api/status", base_url="http://rebind.attacker.example:5000")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error"]["error_type"], "forbidden_host")

    def test_rejects_cross_origin_post(self):
        client = create_app({"TESTING": True}).test_client()
        # Unknown provider -> 404 proves the request passed the origin check without any network call.
        self.assertEqual(client.post("/api/test/none", headers={"Origin": "http://localhost"}).status_code, 404)
        self.assertEqual(client.post("/api/test/none").status_code, 404)
        self.assertEqual(client.post("/api/test/none", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(client.post("/api/test/none", headers={"Origin": "null"}).status_code, 403)
        self.assertEqual(client.post("/api/test/none", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
