import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests

from app import create_app
from council import normalize_model, run_council, same_model_groups
from providers import (
    PROVIDER_CLASSES,
    Completion,
    GeminiProvider,
    GroqProvider,
    OpenRouterProvider,
    ProviderError,
    env_int,
    numeric_setting_warnings,
)

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"
KEY_ENVS = {provider_class.key_env: "" for provider_class in PROVIDER_CLASSES}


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
    """Returns queued responses in order; queued exceptions are raised instead."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class StubProvider:
    def __init__(self, name, truncated=False, model="", fail=False):
        self.name = name
        self.label = name.title()
        self.ready = True
        self.truncated = truncated
        self.model = model
        self.fail = fail
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        if self.fail:
            raise ProviderError(self.name, "stub failure", status_code=500)
        return Completion(f"{self.name} answer {len(self.prompts)}", truncated=self.truncated, model=self.model)


def stub_council(**overrides):
    providers = {name: StubProvider(name) for name in ("gemini", "groq", "openrouter")}
    for name, provider in overrides.items():
        providers[name] = provider
    return providers


def openai_payload(content="성공", finish_reason="stop", model=""):
    return {"model": model, "choices": [{"message": {"content": content}, "finish_reason": finish_reason}]}


class ProviderTests(unittest.TestCase):
    def test_gemini_parses_text_and_keeps_key_out_of_json_headers(self):
        session = FakeSession([FakeResponse({"modelVersion": "gemini-x", "candidates": [{"content": {"parts": [{"text": "성공"}]}}]})])
        with patch.dict(os.environ, {"GEMINI_API_KEY": "secret", "ENABLE_GEMINI": "true"}, clear=False):
            provider = GeminiProvider(session)
            completion = provider.complete("test")
            self.assertEqual(completion.text, "성공")
            self.assertEqual(completion.model, "gemini-x")
            _, kwargs = session.calls[0]
            self.assertNotIn("secret", json.dumps(kwargs["json"]))
            self.assertNotIn("secret", session.calls[0][0])

    def test_openai_compatible_providers_parse_text_and_actual_model(self):
        for cls, key in [(GroqProvider, "GROQ_API_KEY"), (OpenRouterProvider, "OPENROUTER_API_KEY")]:
            with self.subTest(cls=cls.__name__), patch.dict(os.environ, {key: "secret"}, clear=False):
                completion = cls(FakeSession([FakeResponse(openai_payload(model="vendor/real-model:free"))])).complete("test")
                self.assertEqual(completion.text, "성공")
                self.assertEqual(completion.model, "vendor/real-model:free")
                self.assertEqual(cls(FakeSession([FakeResponse(openai_payload())])).generate("test"), "성공")

    def test_actual_model_falls_back_to_configured_model(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "secret", "GROQ_MODEL": "configured"}, clear=False):
            completion = GroqProvider(FakeSession([FakeResponse(openai_payload())])).complete("test")
        self.assertEqual(completion.model, "configured")

    def test_provider_error_exposes_details_not_authorization_header(self):
        session = FakeSession([FakeResponse({"error": {"message": "rate limited: do-not-leak", "type": "rate_limit"}}, 429, {"x-request-id": "req-1"})])
        with patch.dict(os.environ, {"GROQ_API_KEY": "do-not-leak", "MAX_RETRIES": "0"}, clear=False):
            with self.assertRaises(ProviderError) as caught:
                GroqProvider(session).generate("test")
        detail = caught.exception.to_dict()
        self.assertEqual(detail["status_code"], 429)
        self.assertEqual(detail["request_id"], "req-1")
        self.assertNotIn("do-not-leak", json.dumps(detail))

    def test_default_models_match_env_example(self):
        example = dict(
            line.split("=", 1) for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#") and "=" in line
        )
        for cls in PROVIDER_CLASSES:
            with self.subTest(cls=cls.__name__), patch.dict(os.environ):
                os.environ.pop(cls.model_env, None)
                self.assertEqual(cls().config.model, example[cls.model_env])

    def test_openai_compatible_reports_truncation(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "secret"}, clear=False):
            completion = GroqProvider(FakeSession([FakeResponse(openai_payload("부분 답변", "length"))])).complete("test")
        self.assertEqual((completion.text, completion.truncated), ("부분 답변", True))

    def test_gemini_reports_truncation(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "부분"}]}, "finishReason": "MAX_TOKENS"}]}
        with patch.dict(os.environ, {"GEMINI_API_KEY": "secret"}, clear=False):
            completion = GeminiProvider(FakeSession([FakeResponse(payload)])).complete("test")
        self.assertTrue(completion.truncated)

    def test_reasoning_budget_exhausted_is_explained(self):
        cases = [
            (GroqProvider, "GROQ_API_KEY", openai_payload(None, "length")),
            (GeminiProvider, "GEMINI_API_KEY", {"candidates": [{"finishReason": "MAX_TOKENS"}]}),
        ]
        for cls, key, payload in cases:
            with self.subTest(cls=cls.__name__), patch.dict(os.environ, {key: "secret"}, clear=False):
                with self.assertRaises(ProviderError) as caught:
                    cls(FakeSession([FakeResponse(payload)])).complete("test")
                self.assertEqual(caught.exception.error_type, "output_truncated")
                self.assertIn("MAX_OUTPUT_TOKENS", caught.exception.hint)

    def test_gemini_http_error_is_detailed(self):
        payload = {"error": {"code": 404, "message": "model not found", "status": "NOT_FOUND"}}
        with patch.dict(os.environ, {"GEMINI_API_KEY": "secret"}, clear=False):
            with self.assertRaises(ProviderError) as caught:
                GeminiProvider(FakeSession([FakeResponse(payload, 404)])).complete("test")
        self.assertEqual((caught.exception.status_code, caught.exception.error_type), (404, "NOT_FOUND"))
        self.assertIn("모델명", caught.exception.hint)


class RetryTests(unittest.TestCase):
    def provider(self, responses, **env):
        sleeps = []
        with patch.dict(os.environ, {"GROQ_API_KEY": "secret", **env}, clear=False):
            provider = GroqProvider(FakeSession(responses), sleep=sleeps.append)
        return provider, sleeps

    def test_retries_rate_limit_using_retry_after(self):
        provider, sleeps = self.provider([FakeResponse({}, 429, {"retry-after": "3"}), FakeResponse(openai_payload())])
        self.assertEqual(provider.complete("q").text, "성공")
        self.assertEqual(sleeps, [3.0])

    def test_retries_5xx_with_backoff_then_reports_attempts(self):
        provider, sleeps = self.provider([FakeResponse({}, 503)] * 3, MAX_RETRIES="2")
        with self.assertRaises(ProviderError) as caught:
            provider.complete("q")
        self.assertEqual(sleeps, [1.0, 2.0])
        self.assertEqual(caught.exception.attempts, 3)
        self.assertIn("3회", caught.exception.hint)

    def test_does_not_retry_when_wait_is_too_long(self):
        provider, sleeps = self.provider([FakeResponse({}, 429, {"retry-after": "3600"})])
        with self.assertRaises(ProviderError):
            provider.complete("q")
        self.assertEqual(sleeps, [])

    def test_uses_gemini_retry_delay_from_body(self):
        body = {"error": {"code": 429, "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "7s"}]}}
        sleeps = []
        responses = [FakeResponse(body, 429), FakeResponse({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "secret"}, clear=False):
            provider = GeminiProvider(FakeSession(responses), sleep=sleeps.append)
        self.assertEqual(provider.complete("q").text, "ok")
        self.assertEqual(sleeps, [7.0])

    def test_retries_connection_error_but_not_read_timeout(self):
        provider, sleeps = self.provider([requests.ConnectionError("refused"), FakeResponse(openai_payload())])
        self.assertEqual(provider.complete("q").text, "성공")
        self.assertEqual(sleeps, [1.0])
        provider, sleeps = self.provider([requests.ReadTimeout("slow"), FakeResponse(openai_payload())])
        with self.assertRaises(ProviderError) as caught:
            provider.complete("q")
        self.assertEqual((caught.exception.error_type, sleeps), ("network_error", []))

    def test_retries_can_be_disabled_and_4xx_is_never_retried(self):
        provider, sleeps = self.provider([FakeResponse({}, 429, {"retry-after": "1"})], MAX_RETRIES="0")
        with self.assertRaises(ProviderError):
            provider.complete("q")
        provider, sleeps = self.provider([FakeResponse({}, 401)])
        with self.assertRaises(ProviderError):
            provider.complete("q")
        self.assertEqual(sleeps, [])


class SettingsTests(unittest.TestCase):
    def test_invalid_numbers_fall_back_to_defaults_with_warning(self):
        with patch.dict(os.environ, {"MAX_OUTPUT_TOKENS": "lots", "MAX_RETRIES": "-1", "REQUEST_TIMEOUT_SECONDS": "30.5"}, clear=False):
            self.assertEqual(env_int("MAX_OUTPUT_TOKENS"), 1800)
            self.assertEqual(env_int("MAX_RETRIES"), 2)
            self.assertEqual(GroqProvider().timeout, 30.5)
            warnings = " ".join(numeric_setting_warnings())
        self.assertIn("MAX_OUTPUT_TOKENS", warnings)
        self.assertIn("MAX_RETRIES", warnings)
        self.assertNotIn("REQUEST_TIMEOUT_SECONDS", warnings)


class CouncilTests(unittest.TestCase):
    def test_council_is_exactly_four_calls(self):
        providers = stub_council()
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            result = run_council("질문", providers)
        self.assertTrue(result["ok"])
        self.assertFalse(result["partial"])
        self.assertEqual(result["calls_completed"], 4)
        self.assertEqual(sum(len(provider.prompts) for provider in providers.values()), 4)
        self.assertEqual(list(result["analyses"]), ["gemini", "groq", "openrouter"])

    def test_invalid_final_provider_fails_before_any_call(self):
        providers = stub_council()
        with patch.dict(os.environ, {"FINAL_PROVIDER": "claude"}, clear=False):
            with self.assertRaises(ProviderError) as caught:
                run_council("질문", providers)
        self.assertEqual(caught.exception.error_type, "council_not_ready")
        self.assertIn("FINAL_PROVIDER", caught.exception.hint)
        self.assertEqual(sum(len(provider.prompts) for provider in providers.values()), 0)

    def test_unready_provider_fails_before_any_call(self):
        providers = stub_council()
        providers["groq"].ready = False
        with self.assertRaises(ProviderError) as caught:
            run_council("질문", providers)
        self.assertIn("Groq", caught.exception.hint)
        self.assertEqual(sum(len(provider.prompts) for provider in providers.values()), 0)

    def test_one_failed_analysis_still_synthesizes_from_the_rest(self):
        providers = stub_council(openrouter=StubProvider("openrouter", fail=True))
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            result = run_council("질문", providers)
        self.assertTrue(result["ok"])
        self.assertTrue(result["partial"])
        self.assertIn("openrouter", result["errors"])
        self.assertEqual(result["calls_completed"], 4)
        synthesis_prompt = providers["gemini"].prompts[-1]
        self.assertIn("2개의 독립 분석", synthesis_prompt)
        self.assertIn("1개는 공급자 오류로", synthesis_prompt)
        self.assertNotIn('id="C"', synthesis_prompt)

    def test_too_few_analyses_skip_synthesis(self):
        providers = stub_council(groq=StubProvider("groq", fail=True), openrouter=StubProvider("openrouter", fail=True))
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            result = run_council("질문", providers)
        self.assertFalse(result["ok"])
        self.assertEqual(len(providers["gemini"].prompts), 1)
        self.assertEqual(result["calls_completed"], 3)

    def test_council_reports_truncated_steps(self):
        providers = stub_council(gemini=StubProvider("gemini", truncated=True))
        with patch.dict(os.environ, {"FINAL_PROVIDER": "groq"}, clear=False):
            result = run_council("질문", providers)
        self.assertEqual(result["truncated"], ["gemini"])
        self.assertEqual(providers["groq"].prompts[-1].count("잘렸을 수 있습니다"), 1)

    def test_synthesis_prompt_is_anonymized(self):
        providers = stub_council()
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            run_council("질문", providers)
        synthesis_prompt = providers["gemini"].prompts[-1]
        self.assertNotIn("provider=", synthesis_prompt)
        for label in ("A", "B", "C"):
            self.assertIn(f'<독립분석 id="{label}">', synthesis_prompt)
        for name in providers:
            self.assertIn(f"{name} answer 1", synthesis_prompt)

    def test_progress_events_are_emitted(self):
        events = []
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            run_council("질문", stub_council(), on_event=events.append)
        analysis = [event for event in events if event["stage"] == "analysis"]
        self.assertEqual(len(analysis), 4)  # initial + one per provider
        self.assertEqual(analysis[-1]["done"], ["gemini", "groq", "openrouter"])
        self.assertEqual(events[-1], {"type": "stage", "stage": "synthesis", "provider": "gemini"})

    def test_same_underlying_model_is_flagged(self):
        self.assertEqual(normalize_model("openai/gpt-oss-20b:free"), "gpt-oss-20b")
        groups = same_model_groups({"gemini": "gemini-x", "groq": "openai/gpt-oss-20b", "openrouter": "openai/gpt-oss-20b:free"})
        self.assertEqual(groups, [{"model": "gpt-oss-20b", "providers": ["groq", "openrouter"]}])
        providers = stub_council(
            groq=StubProvider("groq", model="openai/gpt-oss-20b"),
            openrouter=StubProvider("openrouter", model="openai/gpt-oss-20b:free"),
        )
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            result = run_council("질문", providers)
        self.assertEqual(result["same_model"][0]["providers"], ["groq", "openrouter"])


class AppTests(unittest.TestCase):
    def client(self, providers=None):
        app = create_app({"TESTING": True})
        if providers is not None:
            app.extensions["providers"] = providers
        return app.test_client()

    def test_status_never_returns_keys(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "hidden-key"}, clear=False):
            response = self.client().get("/api/status")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("hidden-key", response.get_data(as_text=True))

    def test_status_explains_missing_setup(self):
        with patch.dict(os.environ, {**KEY_ENVS, "MAX_OUTPUT_TOKENS": "x"}, clear=False):
            data = self.client().get("/api/status").get_json()
        self.assertFalse(data["council_ready"])
        self.assertEqual(data["expected_calls"], 0)
        self.assertTrue(any("준비되지 않은 공급자" in problem for problem in data["problems"]))
        self.assertTrue(any("MAX_OUTPUT_TOKENS" in warning for warning in data["warnings"]))
        self.assertEqual(data["max_question_chars"], 12000)
        self.assertIn("config_path", data)

    def test_review_validates_question(self):
        client = self.client(stub_council())
        self.assertEqual(client.post("/api/review", json={"question": "  "}).status_code, 400)
        with patch.dict(os.environ, {"MAX_QUESTION_CHARS": "5"}, clear=False):
            response = client.post("/api/review", json={"question": "123456"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("5자", response.get_json()["error"]["message"])

    def test_review_returns_result(self):
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            response = self.client(stub_council()).post("/api/review", json={"question": "질문"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["final"])

    def test_review_stream_emits_progress_then_result(self):
        with patch.dict(os.environ, {"FINAL_PROVIDER": "gemini"}, clear=False):
            response = self.client(stub_council()).post("/api/review/stream", json={"question": "질문"})
            lines = [json.loads(line) for line in response.get_data(as_text=True).splitlines() if line]
        self.assertEqual(response.mimetype, "application/x-ndjson")
        self.assertEqual(lines[-1]["type"], "result")
        self.assertTrue(lines[-1]["data"]["ok"])
        self.assertIn("synthesis", [event.get("stage") for event in lines])

    def test_review_stream_reports_setup_error(self):
        with patch.dict(os.environ, {"FINAL_PROVIDER": "nope"}, clear=False):
            response = self.client(stub_council()).post("/api/review/stream", json={"question": "질문"})
            last = json.loads(response.get_data(as_text=True).splitlines()[-1])
        self.assertEqual((last["status"], last["data"]["error"]["error_type"]), (400, "council_not_ready"))

    def test_api_errors_are_json(self):
        client = self.client()
        response = client.get("/api/missing")
        self.assertEqual((response.status_code, response.is_json), (404, True))
        response = client.post("/api/review", data="x" * (300 * 1024), content_type="application/json")
        self.assertEqual((response.status_code, response.is_json), (413, True))

    def test_reload_config_picks_up_new_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            with patch.dict(os.environ, {**KEY_ENVS, "AI_REVIEW_LAB_CONFIG_FILE": str(path)}, clear=False):
                client = self.client()
                self.assertFalse(client.get("/api/status").get_json()["council_ready"])
                self.assertEqual(client.post("/api/config/reload").status_code, 404)
                path.write_text("GEMINI_API_KEY=a\nGROQ_API_KEY=b\nOPENROUTER_API_KEY=c\n", encoding="utf-8")
                data = client.post("/api/config/reload").get_json()
        self.assertTrue(data["council_ready"])
        self.assertNotIn('"a"', json.dumps(data))

    def test_rejects_foreign_host_header(self):
        client = self.client()
        self.assertEqual(client.get("/api/status").status_code, 200)
        self.assertEqual(client.get("/api/status", base_url="http://127.0.0.1:5050").status_code, 200)
        response = client.get("/api/status", base_url="http://rebind.attacker.example:5050")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error"]["error_type"], "forbidden_host")

    def test_rejects_cross_origin_post(self):
        client = self.client()
        # Unknown provider -> 404 proves the request passed the origin check without any network call.
        self.assertEqual(client.post("/api/test/none", headers={"Origin": "http://localhost"}).status_code, 404)
        self.assertEqual(client.post("/api/test/none").status_code, 404)
        self.assertEqual(client.post("/api/test/none", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(client.post("/api/test/none", headers={"Origin": "null"}).status_code, 403)
        self.assertEqual(client.post("/api/test/none", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        self.assertEqual(client.post("/api/config/open", headers={"Origin": "https://evil.example"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
