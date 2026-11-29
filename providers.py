"""Provider adapters for the free-API edition of AI Review Lab."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
import re
import time
from typing import Any, Callable

import requests


# Retrying these is safe: the request was rejected or failed before producing a billable answer.
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

# Numeric settings read from the environment: name -> (default, minimum).
NUMERIC_SETTINGS: dict[str, tuple[float, float]] = {
    "MAX_OUTPUT_TOKENS": (1800, 1),
    "REQUEST_TIMEOUT_SECONDS": (90, 1),
    "MAX_QUESTION_CHARS": (12000, 1),
    "MAX_RETRIES": (2, 0),
    "RETRY_MAX_WAIT_SECONDS": (20, 0),
}


def _safe_excerpt(value: Any, limit: int = 1200) -> str:
    """Return a bounded error excerpt without ever including request headers."""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    text = str(value or "")
    for provider_class in PROVIDER_CLASSES:
        secret = os.getenv(provider_class.key_env, "").strip()
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text[:limit] + ("…" if len(text) > limit else "")


def env_flag(name: str, default: bool = True) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _env_number(name: str, cast: Callable[[str], float]) -> float:
    default, minimum = NUMERIC_SETTINGS[name]
    raw = os.getenv(name, "").strip()
    try:
        value = cast(raw) if raw else default
    except ValueError:
        return default
    return value if value >= minimum else default


def env_int(name: str) -> int:
    """Read a numeric setting; invalid or out-of-range values fall back to the default."""
    return int(_env_number(name, int))


def env_float(name: str) -> float:
    return float(_env_number(name, float))


def numeric_setting_warnings() -> list[str]:
    warnings = []
    for name, (default, minimum) in NUMERIC_SETTINGS.items():
        raw = os.getenv(name, "").strip()
        if not raw:
            continue
        try:
            valid = float(raw) >= minimum and (name in {"REQUEST_TIMEOUT_SECONDS", "RETRY_MAX_WAIT_SECONDS"} or float(raw).is_integer())
        except ValueError:
            valid = False
        if not valid:
            warnings.append(f"{name}={raw!r} 값이 올바르지 않아 기본값 {default:g}을(를) 사용합니다.")
    return warnings


@dataclass
class ProviderError(Exception):
    provider: str
    message: str
    status_code: int | None = None
    error_type: str = "provider_error"
    hint: str = ""
    request_id: str = ""
    response_excerpt: str = ""
    attempts: int = 1

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Completion:
    """Generated text, whether it hit the output-token limit, and the model that actually answered."""

    text: str
    truncated: bool = False
    model: str = ""


@dataclass(frozen=True)
class ProviderConfig:
    key: str
    model: str
    enabled: bool


class BaseProvider:
    name = "base"
    label = "Base"
    key_env = ""
    model_env = ""
    default_model = ""
    enable_env = ""

    def __init__(self, session: requests.Session | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.session = session or requests.Session()
        self.config = ProviderConfig(
            key=os.getenv(self.key_env, "").strip(),
            model=os.getenv(self.model_env, self.default_model).strip() or self.default_model,
            enabled=env_flag(self.enable_env),
        )
        self.timeout = env_float("REQUEST_TIMEOUT_SECONDS")
        self.max_tokens = env_int("MAX_OUTPUT_TOKENS")
        self.max_retries = env_int("MAX_RETRIES")
        self.retry_max_wait = env_float("RETRY_MAX_WAIT_SECONDS")
        self._sleep = sleep

    @property
    def ready(self) -> bool:
        return self.config.enabled and bool(self.config.key)

    def public_status(self) -> dict[str, Any]:
        return {
            "id": self.name,
            "label": self.label,
            "enabled": self.config.enabled,
            "configured": bool(self.config.key),
            "ready": self.ready,
            "model": self.config.model,
            "key_env": self.key_env,
        }

    def _ensure_ready(self) -> None:
        if not self.config.enabled:
            raise ProviderError(self.name, "환경 설정에서 비활성화된 공급자입니다.", error_type="disabled")
        if not self.config.key:
            raise ProviderError(
                self.name,
                f"{self.key_env}가 설정되지 않았습니다.",
                error_type="missing_api_key",
                hint="설정 파일(.env)에 이 공급자의 API 키를 입력하세요.",
            )

    def _retry_delay(self, response: requests.Response, attempt: int) -> float | None:
        """Seconds to wait before retrying, or None when the provider asks for longer than we allow."""
        delay: float | None = None
        retry_after = response.headers.get("retry-after", response.headers.get("Retry-After", ""))
        try:
            delay = float(retry_after) if retry_after else None
        except ValueError:
            delay = None
        if delay is None:
            delay = _gemini_retry_delay(response)
        if delay is None:
            delay = float(2 ** attempt)
        return delay if delay <= self.retry_max_wait else None

    def _post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> tuple[requests.Response, int]:
        """POST with bounded retries for rate limits, transient 5xx and connection failures."""
        attempt = 0
        while True:
            try:
                response = self.session.post(url, headers=headers, json=payload, timeout=self.timeout)
            except requests.ConnectionError as exc:
                # Connection failures (incl. connect timeouts) never reached the model, so retry them.
                if attempt < self.max_retries:
                    self._sleep(float(2 ** attempt))
                    attempt += 1
                    continue
                raise self._network_error(exc, attempt + 1) from exc
            except requests.RequestException as exc:
                # Read timeouts are not retried: the call may already have consumed quota.
                raise self._network_error(exc, attempt + 1) from exc
            if response.status_code in RETRYABLE_STATUS and attempt < self.max_retries:
                delay = self._retry_delay(response, attempt)
                if delay is not None:
                    self._sleep(delay)
                    attempt += 1
                    continue
            return response, attempt + 1

    def _network_error(self, exc: Exception, attempts: int) -> ProviderError:
        return ProviderError(
            self.name,
            _safe_excerpt(str(exc), 600),
            error_type="network_error",
            hint="인터넷 연결과 방화벽을 확인하세요.",
            attempts=attempts,
        )

    def _raise_http_error(self, response: requests.Response, attempts: int = 1) -> None:
        try:
            body: Any = response.json()
        except ValueError:
            body = response.text
        message = "공급자가 요청을 거부했습니다."
        error_type = "http_error"
        if isinstance(body, dict):
            error = body.get("error", body)
            if isinstance(error, dict):
                message = str(error.get("message") or message)
                error_type = str(error.get("type") or error.get("status") or error_type)
            elif error:
                message = str(error)
        hint = {
            400: "모델명과 요청 크기를 확인하세요.",
            401: "API 키가 올바른지 확인하세요.",
            403: "API 키 권한 또는 프로젝트 제한을 확인하세요.",
            404: "모델명이 현재 계정에서 사용 가능한지 확인하세요.",
            429: "무료 한도 또는 속도 제한에 도달했습니다. 잠시 후 다시 시도하세요.",
        }.get(response.status_code, "공급자 상태와 네트워크 연결을 확인하세요.")
        if attempts > 1:
            hint += f" (자동 재시도 포함 총 {attempts}회 시도)"
        raise ProviderError(
            self.name,
            _safe_excerpt(message, 600),
            status_code=response.status_code,
            error_type=error_type,
            hint=hint,
            request_id=response.headers.get("x-request-id", response.headers.get("request-id", "")),
            response_excerpt=_safe_excerpt(body),
            attempts=attempts,
        )

    def _completion(self, text: str, finish_reason: str, truncated: bool, model: str) -> Completion:
        if not text:
            if truncated:
                raise ProviderError(
                    self.name,
                    "출력 토큰 한도에 도달해 답변 텍스트가 생성되지 않았습니다.",
                    error_type="output_truncated",
                    hint="추론형 모델은 추론 과정에도 출력 토큰을 사용합니다. .env의 MAX_OUTPUT_TOKENS를 늘려 보세요.",
                )
            raise ProviderError(
                self.name,
                "빈 응답을 받았습니다.",
                error_type="empty_response",
                hint=f"종료 사유: {finish_reason}" if finish_reason else "",
            )
        return Completion(text=text, truncated=truncated, model=model or self.config.model)

    def complete(self, prompt: str) -> Completion:
        raise NotImplementedError

    def generate(self, prompt: str) -> str:
        return self.complete(prompt).text


def _gemini_retry_delay(response: requests.Response) -> float | None:
    """Gemini puts the suggested wait in error.details[].retryDelay (e.g. "33s")."""
    try:
        details = response.json()["error"]["details"]
    except (ValueError, KeyError, TypeError):
        return None
    for detail in details if isinstance(details, list) else []:
        match = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(detail.get("retryDelay", ""))) if isinstance(detail, dict) else None
        if match:
            return float(match.group(1))
    return None


class GeminiProvider(BaseProvider):
    name = "gemini"
    label = "Google Gemini"
    key_env = "GEMINI_API_KEY"
    model_env = "GEMINI_MODEL"
    default_model = "gemini-3.5-flash-lite"
    enable_env = "ENABLE_GEMINI"

    def complete(self, prompt: str) -> Completion:
        self._ensure_ready()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.config.model}:generateContent"
        response, attempts = self._post(
            url,
            {"x-goog-api-key": self.config.key, "Content-Type": "application/json"},
            {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"maxOutputTokens": self.max_tokens, "temperature": 0.35},
            },
        )
        if not response.ok:
            self._raise_http_error(response, attempts)
        try:
            body = response.json()
            candidate = body["candidates"][0]
            # A candidate cut off by MAX_TOKENS (or blocked) may have no content/parts at all.
            parts = (candidate.get("content") or {}).get("parts") or []
            text = "\n".join(part.get("text", "") for part in parts).strip()
            finish_reason = str(candidate.get("finishReason") or "")
            model = str(body.get("modelVersion") or "")
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            raise ProviderError(self.name, "응답에서 텍스트를 찾지 못했습니다.", error_type="invalid_response", response_excerpt=_safe_excerpt(response.text)) from exc
        return self._completion(text, finish_reason, truncated=finish_reason == "MAX_TOKENS", model=model)


class OpenAICompatibleProvider(BaseProvider):
    api_url = ""

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.config.key}", "Content-Type": "application/json"}

    def complete(self, prompt: str) -> Completion:
        self._ensure_ready()
        response, attempts = self._post(
            self.api_url,
            self.headers(),
            {
                "model": self.config.model,
                "messages": [
                    {"role": "system", "content": "사실과 추론을 구분하는 신중한 전문 분석가로 답하세요."},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": self.max_tokens,
                "temperature": 0.35,
            },
        )
        if not response.ok:
            self._raise_http_error(response, attempts)
        try:
            body = response.json()
            choice = body["choices"][0]
            # Reasoning models can spend the whole budget on reasoning and return null content.
            text = (choice["message"].get("content") or "").strip()
            finish_reason = str(choice.get("finish_reason") or "")
            model = str(body.get("model") or "")
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            raise ProviderError(self.name, "응답에서 텍스트를 찾지 못했습니다.", error_type="invalid_response", response_excerpt=_safe_excerpt(response.text)) from exc
        return self._completion(text, finish_reason, truncated=finish_reason == "length", model=model)


class GroqProvider(OpenAICompatibleProvider):
    name = "groq"
    label = "Groq"
    key_env = "GROQ_API_KEY"
    model_env = "GROQ_MODEL"
    default_model = "openai/gpt-oss-20b"
    enable_env = "ENABLE_GROQ"
    api_url = "https://api.groq.com/openai/v1/chat/completions"


class OpenRouterProvider(OpenAICompatibleProvider):
    name = "openrouter"
    label = "OpenRouter Free"
    key_env = "OPENROUTER_API_KEY"
    model_env = "OPENROUTER_MODEL"
    default_model = "openrouter/free"
    enable_env = "ENABLE_OPENROUTER"
    api_url = "https://openrouter.ai/api/v1/chat/completions"

    def headers(self) -> dict[str, str]:
        headers = super().headers()
        site_url = os.getenv("OPENROUTER_SITE_URL", "").strip()
        app_name = os.getenv("OPENROUTER_APP_NAME", "AI Review Lab Free").strip()
        if site_url:
            headers["HTTP-Referer"] = site_url
        if app_name:
            headers["X-Title"] = app_name
        return headers


# Single source of truth for the provider set and its order (UI, council, diagnostics).
PROVIDER_CLASSES: tuple[type[BaseProvider], ...] = (GeminiProvider, GroqProvider, OpenRouterProvider)
PROVIDER_NAMES: tuple[str, ...] = tuple(provider_class.name for provider_class in PROVIDER_CLASSES)


def build_providers(session: requests.Session | None = None) -> dict[str, BaseProvider]:
    return {provider_class.name: provider_class(session) for provider_class in PROVIDER_CLASSES}
