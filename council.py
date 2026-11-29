"""Council workflow: one independent analysis per provider plus one synthesis call."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import random
import string
from typing import Any, Callable

from providers import BaseProvider, ProviderError


ANALYSIS_PROMPT = """다음 질문을 다른 AI의 답을 보지 않고 독립적으로 분석하세요.

<사용자 질문>
{question}
</사용자 질문>

반드시 다음을 포함하세요:
1. 핵심 결론
2. 확인된 사실과 추론의 구분
3. 실행 가능한 해결 방법
4. 위험, 예외, 추가 확인사항
모르는 내용은 단정하지 말고 '확인 필요'라고 표시하세요."""

SYNTHESIS_PROMPT = """{count}개의 독립 분석을 검토해 사용자에게 줄 최종 답변을 작성하세요.
분석은 익명({labels})으로 무작위 순서로 제공됩니다. 어느 AI가 작성했는지 추측하지 말고 내용만으로 평가하세요.
다수결로 결론 내리지 말고, 근거의 강도와 실행 가능성을 비교하세요. 의견이 다르면 차이를 명시하고 불확실성은 '확인 필요'로 표시하세요.{missing_note}

<사용자 질문>
{question}
</사용자 질문>

{analyses}

형식:
[결론]
[근거와 의견 차이]
[권장 실행 순서]
[주의사항 및 확인 필요]"""

MISSING_NOTE = "\n원래 {total}개 분석을 요청했지만 {failed}개는 공급자 오류로 받지 못했습니다. 관점이 부족할 수 있음을 답변에 밝히세요."
TRUNCATED_NOTE = "\n(참고: 이 분석은 출력 한도에 도달해 끝부분이 잘렸을 수 있습니다.)"
MIN_ANALYSES_FOR_SYNTHESIS = 2

EventCallback = Callable[[dict[str, Any]], None]


def final_provider_name() -> str:
    return os.getenv("FINAL_PROVIDER", "gemini").strip().lower()


def council_problems(providers: dict[str, BaseProvider]) -> list[str]:
    """Reasons the council cannot run right now (empty list means ready). Checked before any call."""
    problems = []
    missing = [provider.label for provider in providers.values() if not provider.ready]
    if missing:
        problems.append("준비되지 않은 공급자: " + ", ".join(missing))
    final_name = final_provider_name()
    if final_name not in providers:
        problems.append(f"FINAL_PROVIDER={final_name!r}는 알 수 없는 공급자입니다. 가능한 값: {', '.join(providers)}")
    elif not providers[final_name].ready and not missing:
        problems.append(f"최종 종합 공급자 {providers[final_name].label}가 준비되지 않았습니다.")
    return problems


def expected_calls(providers: dict[str, BaseProvider]) -> int:
    """Calls a full run makes (excluding automatic retries); 0 when the council cannot run."""
    return 0 if council_problems(providers) else len(providers) + 1


def normalize_model(model: str) -> str:
    """Comparable model id: 'openai/gpt-oss-20b:free' and 'gpt-oss-20b' both become 'gpt-oss-20b'."""
    return model.strip().lower().split(":", 1)[0].rsplit("/", 1)[-1]


def same_model_groups(models: dict[str, str]) -> list[dict[str, Any]]:
    """Providers whose analyses actually came from the same underlying model."""
    groups: dict[str, list[str]] = {}
    for name, model in models.items():
        if model:
            groups.setdefault(normalize_model(model), []).append(name)
    return [{"model": model, "providers": names} for model, names in groups.items() if len(names) > 1]


def build_synthesis_prompt(question: str, analyses: dict[str, str], truncated: set[str], total: int) -> str:
    """Present analyses under shuffled anonymous labels so the synthesizer cannot favor its own."""
    order = random.sample(list(analyses), k=len(analyses))
    labels = string.ascii_uppercase[: len(order)]
    blocks = [
        f"<독립분석 id=\"{label}\">\n{analyses[name]}{TRUNCATED_NOTE if name in truncated else ''}\n</독립분석>"
        for label, name in zip(labels, order)
    ]
    failed = total - len(analyses)
    return SYNTHESIS_PROMPT.format(
        count=len(analyses),
        labels=", ".join(labels),
        missing_note=MISSING_NOTE.format(total=total, failed=failed) if failed else "",
        question=question,
        analyses="\n\n".join(blocks),
    )


def run_council(question: str, providers: dict[str, BaseProvider], on_event: EventCallback | None = None) -> dict[str, Any]:
    emit = on_event or (lambda event: None)
    problems = council_problems(providers)
    if problems:
        raise ProviderError(
            "council",
            "검토를 시작할 수 없습니다. 설정을 확인하세요.",
            error_type="council_not_ready",
            hint=" / ".join(problems),
        )
    final_name = final_provider_name()
    final_provider = providers[final_name]
    total = len(providers)

    results: dict[str, str] = {}
    models: dict[str, str] = {}
    errors: dict[str, dict[str, Any]] = {}
    truncated: set[str] = set()
    emit({"type": "stage", "stage": "analysis", "done": [], "failed": [], "total": total})
    with ThreadPoolExecutor(max_workers=total) as executor:
        futures = {
            executor.submit(provider.complete, ANALYSIS_PROMPT.format(question=question)): name
            for name, provider in providers.items()
        }
        for future in as_completed(futures):
            name = futures[future]
            try:
                completion = future.result()
                results[name] = completion.text
                models[name] = completion.model
                if completion.truncated:
                    truncated.add(name)
            except ProviderError as exc:
                errors[name] = exc.to_dict()
            except Exception as exc:  # Defensive boundary; no secrets are serialized.
                errors[name] = ProviderError(name, str(exc), error_type="unexpected_error").to_dict()
            emit({"type": "stage", "stage": "analysis", "done": sorted(results), "failed": sorted(errors), "total": total})

    # Keep a stable provider order in the response regardless of completion order.
    analyses = {name: results[name] for name in providers if name in results}
    ordered_models = {name: models[name] for name in providers if name in models}
    base: dict[str, Any] = {
        "analyses": analyses,
        "models": ordered_models,
        "same_model": same_model_groups(ordered_models),
        "errors": dict(errors),
        "truncated": sorted(truncated),
        "final_provider": final_name,
        "partial": bool(errors),
    }

    if len(analyses) < MIN_ANALYSES_FOR_SYNTHESIS:
        return {**base, "ok": False, "calls_completed": total}

    emit({"type": "stage", "stage": "synthesis", "provider": final_name})
    try:
        final = final_provider.complete(build_synthesis_prompt(question, analyses, truncated, total))
    except ProviderError as exc:
        base["errors"]["synthesis"] = exc.to_dict()
        return {**base, "ok": False, "calls_completed": total + 1}
    if final.truncated:
        base["truncated"] = sorted(truncated | {"synthesis"})
    base["models"]["synthesis"] = final.model
    return {**base, "ok": True, "final": final.text, "calls_completed": total + 1}
