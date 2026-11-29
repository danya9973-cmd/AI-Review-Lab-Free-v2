# 변경사항 요약

## 안정성·품질·보안 개선

- Groq 기본 모델명 오타(`lopenai/gpt-oss-20b`)를 `openai/gpt-oss-20b`로 수정하고, 기본 모델이 `.env.example`과 일치하는지 테스트로 검사합니다.
- macOS 앱을 다시 빌드해도 기존 앱 설정(`~/Library/Application Support/AI Review Lab/.env`)을 덮어쓰지 않습니다. `OVERWRITE_APP_CONFIG=1`일 때만 백업 후 교체합니다.
- 공급자 응답이 출력 토큰 한도에 걸려 잘리면 감지해 화면과 종합 프롬프트에 표시합니다. 추론에 토큰을 모두 써서 본문이 비면 `output_truncated` 오류와 조치 힌트를 보여줍니다.
- 최종 종합에는 세 분석을 공급자 이름 없이 A/B/C로, 무작위 순서로 전달해 자기 답 편애를 줄였습니다.
- `Host` 헤더 검사로 DNS 리바인딩을, `Origin`/`Sec-Fetch-Site` 검사로 다른 사이트의 POST 요청을 차단합니다.

## macOS Personal App

- 현재 Flask UI를 독립 macOS 창으로 여는 `desktop.py`를 추가했습니다.
- 터미널 없이 실행 가능한 `AIReviewLab.app` 빌드 스크립트를 추가했습니다.
- 실제 API 키는 앱에 포함하지 않고 사용자 Application Support 폴더에 보관합니다.
- 앱은 충돌을 피하도록 사용 가능한 임의의 로컬 포트에만 바인딩됩니다.
- Gemini와 Groq 기본 모델을 현재 지원 모델로 갱신했습니다.

## Free API Edition

- Claude SDK 및 OpenAI SDK 의존성을 제거했습니다.
- 공급자를 Gemini + Groq + OpenRouter로 교체했습니다.
- 기본 모델을 `gemini-2.5-flash-lite`, `llama-3.1-8b-instant`, `openrouter/free`로 설정하고 모두 환경변수에서 바꿀 수 있게 했습니다.
- 흐름을 독립 분석 3회 + 최종 종합 1회, 총 4회로 단순화했습니다.
- 세 독립 분석은 동시에 실행해 대기 시간을 줄였습니다.
- 웹 UI에 설정 상태, 모델명, 예상 호출 수, 공급자별 실제 연결 테스트, 상세 오류를 추가했습니다.
- CLI 진단 도구에 오프라인 설정 검사와 명시적 `--live` 연결 검사를 추가했습니다.
- API 키를 서버에만 보관하고 응답/오류에 노출하지 않도록 했습니다.
- `127.0.0.1` 바인딩을 강제하고 외부 전송 경고와 보안 응답 헤더를 유지·강화했습니다.
- 실제 네트워크 없이 공급자 파싱, 오류, 키 비노출, 4회 흐름을 검증하는 테스트를 추가했습니다.
