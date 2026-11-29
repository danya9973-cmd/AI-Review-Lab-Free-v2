# AI Review Lab — Free API Edition

Gemini, Groq, OpenRouter의 무료 API 경로만 사용하는 로컬 웹앱입니다. 세 공급자가 같은 질문을 **독립적으로 1회씩 분석**하고, 환경변수로 지정한 공급자가 **최종 종합 1회**를 수행합니다. 정상 기본 흐름은 총 4회 호출입니다.

> 무료 API도 사용량·속도·지역·계정별 제한이 있습니다. 무료 제공과 모델 가용성은 공급자 정책에 따라 바뀔 수 있습니다.

필요 환경: Python 3.10 이상(3.13에서 확인).

## 빠른 시작

macOS에서는 `start.command`, Windows에서는 `start-windows.bat`을 실행하면 가상환경 생성과 설치를 자동으로 진행하고, 서버가 준비되면 브라우저를 엽니다. 패키지 설치는 `requirements.txt`가 바뀌었을 때만 다시 실행됩니다. 첫 실행에서 만들어지는 `.env`에 API 키 3개를 넣고 다시 실행하세요. macOS가 실행을 막으면 파일을 우클릭한 뒤 **열기**를 선택하면 됩니다.

직접 설치하려면 아래 순서를 사용합니다.

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Windows PowerShell:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

`.env`에 `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`를 입력하고 실행합니다.

```bash
python app.py
```

브라우저에서 <http://127.0.0.1:5050>을 여세요. 외부 기기에서 접속되지 않도록 앱은 `127.0.0.1`에만 바인딩됩니다.

기본 포트는 5050입니다. macOS에서는 5000번을 AirPlay 수신기가 쓰기 때문입니다. 예전 `.env`에 `PORT=5000`이 남아 있으면 5050으로 바꾸세요.

키가 없거나 설정 값이 잘못되면 화면 상단에 무엇이 문제인지와 설정 파일 위치가 표시됩니다. **설정 파일 열기**로 편집하고 저장한 뒤 **설정 다시 불러오기**를 누르면 서버를 다시 시작하지 않아도 반영됩니다.

## 개인용 macOS 앱 만들기

데스크톱 앱용 의존성(`pywebview`, `pyinstaller`)은 `requirements-desktop.txt`, `requirements-build.txt`에 분리되어 있으며 빌드 스크립트가 자동으로 설치합니다. 웹 버전만 쓸 때는 설치되지 않습니다.

현재 `.env`에 세 API 키가 설정되고 연결 테스트가 통과한 상태에서 다음 파일을 실행합니다.

```bash
./build-macos-app.command
```

완성된 앱은 다음 위치에 생성됩니다.

```text
dist/AIReviewLab.app
```

Finder에서 앱을 더블클릭하면 터미널이나 별도 브라우저 없이 독립 창으로 실행됩니다. 처음 실행을 macOS가 막으면 앱을 우클릭하고 **열기**를 선택하세요.

API 키는 앱 패키지에 포함되지 않습니다. 처음 빌드할 때 빌드 스크립트가 현재 `.env`를 다음 개인 설정 위치로 복사하고 소유자만 읽을 수 있도록 권한을 제한합니다.

```text
~/Library/Application Support/AI Review Lab/.env
```

이 파일이 이미 있으면 다시 빌드해도 덮어쓰지 않습니다. 프로젝트 `.env`로 앱 설정을 교체하려면 `OVERWRITE_APP_CONFIG=1 ./build-macos-app.command`로 실행하세요. 기존 설정은 같은 폴더에 `.env.bak-날짜` 파일로 백업됩니다.

앱에서 사용할 키나 모델을 바꾸려면 앱 화면 하단의 **설정 파일** → **설정 파일 열기**로 이 파일을 편집하고 **설정 다시 불러오기**를 누르세요. `open-app-settings.command`로 열어 수정한 뒤 앱을 다시 시작해도 됩니다. `dist/`와 빌드 파일은 Git에서 제외됩니다.

## 기본 모델

- Gemini: `gemini-3.5-flash-lite`
- Groq: `openai/gpt-oss-20b`
- OpenRouter: `openrouter/free`

모델명은 모두 `.env`에서 바꿀 수 있습니다. Groq 기본값은 공식 지원 모델 목록에 있는 빠른 프로덕션 모델을 선택했습니다. OpenRouter의 `openrouter/free`는 요청 조건에 맞는 무료 모델로 라우팅합니다. 공급자 정책이 바뀌면 각 공식 모델 목록을 확인하고 환경변수만 수정하세요.

실제로 답한 모델은 결과 카드마다 표시됩니다. `openrouter/free`는 요청마다 다른 모델로 라우팅되며, 다른 공급자와 같은 모델(예: `gpt-oss-20b`)로 갈 수도 있습니다. 두 공급자가 같은 모델로 답하면 "관점이 겹칠 수 있다"는 안내가 나오므로, 그때는 `OPENROUTER_MODEL`을 특정 무료 모델로 지정하세요.

## 진단

키를 외부로 보내지 않고 설정만 확인:

```bash
python diagnostics.py
```

세 공급자에 각각 짧은 실제 요청 1회씩 보내 연결 확인:

```bash
python diagnostics.py --live
```

한 공급자만 확인하거나 JSON 파일로 저장할 수 있습니다.

```bash
python diagnostics.py --live --provider groq --output diagnostics-groq.json
```

웹 화면의 각 공급자 카드에도 개별 **연결 테스트** 버튼이 있습니다. 오류가 나면 HTTP 상태, 공급자 오류 유형, 요청 ID, 안전하게 잘라낸 응답 일부와 조치 힌트를 표시합니다. API 키와 Authorization 헤더는 오류 응답에 포함하지 않습니다.

## 오프라인 테스트

실제 API를 호출하지 않는 테스트입니다.

```bash
python -m unittest discover -s tests -v
```

공급자 응답 파싱, 상세 오류 처리, 키 비노출, 정확히 4회 호출되는 기본 흐름, 호출 전 설정 검증, 일부 실패 시 종합, 자동 재시도, 기본 모델명과 `.env.example` 일치, 응답 잘림 감지, 종합 익명화, 진행 스트리밍, 설정 다시 불러오기, Host/Origin 차단을 검사합니다. 테스트는 개발자의 실제 `.env`를 읽지 않습니다. GitHub Actions가 push와 PR마다 같은 테스트를 실행합니다.

## 사용 흐름과 결과

- **진행 표시**: 검토 중에는 공급자별 분석 완료·실패와 최종 종합 단계가 실시간으로 표시됩니다.
- **일부 실패 허용**: 세 분석 중 하나가 실패해도 남은 두 분석으로 종합하고, 몇 개가 빠졌는지 화면과 종합 프롬프트에 밝힙니다. 두 개 이상 실패하면 종합하지 않습니다.
- **자동 재시도**: 429, 5xx, 연결 실패는 최대 `MAX_RETRIES`회(기본 2회) 다시 시도합니다. 공급자가 `RETRY_MAX_WAIT_SECONDS`(기본 20초)보다 오래 기다리라고 하면(예: 일일 한도 소진) 재시도하지 않습니다. 응답 대기 시간 초과는 이미 한도를 썼을 수 있어 재시도하지 않습니다. 재시도 호출은 "4회"에 포함되지 않습니다.
- **마크다운 표시**: 답변의 제목·목록·표·코드를 서식 있게 보여줍니다. 렌더러는 DOM 노드만 생성하므로 응답에 HTML·스크립트가 섞여도 실행되지 않습니다.
- **복사와 저장**: 최종 종합을 **복사**하거나, 질문·종합·세 분석·모델을 담은 **Markdown 저장** 파일을 내려받을 수 있습니다. 앱 자체는 결과를 저장하지 않습니다.
- **단축키**: 질문 입력창에서 ⌘/Ctrl + Enter로 실행합니다.

## 결과 품질 장치

- **종합 익명화**: 최종 종합 단계에는 세 분석이 공급자 이름 없이 A/B/C로, 매번 무작위 순서로 전달됩니다. 종합 담당 모델이 자기 분석을 알아보고 편애하는 것을 줄이기 위한 장치입니다.
- **응답 잘림 표시**: 공급자가 출력 토큰 한도(`MAX_OUTPUT_TOKENS`)에 도달해 답변이 잘리면 해당 카드에 경고가 표시되고, 종합 프롬프트에도 그 사실이 전달됩니다. 추론형 모델(예: `gpt-oss-20b`, Gemini 3.x)은 추론에도 토큰을 쓰므로 잘림이나 `output_truncated` 오류가 자주 보이면 `MAX_OUTPUT_TOKENS`를 늘리세요.

## 보안과 개인정보

- API 키는 `.env`에만 두며 브라우저 HTML/JavaScript나 `/api/status` 응답에 포함되지 않습니다.
- `.env`는 `.gitignore`에 포함됩니다.
- 서버는 `127.0.0.1`에만 바인딩하고, `Host` 헤더가 `127.0.0.1` 또는 `localhost`가 아닌 요청은 거부합니다(DNS 리바인딩 방어).
- 다른 출처(`Origin`/`Sec-Fetch-Site`)에서 보낸 POST 요청은 거부하므로, 다른 웹사이트가 몰래 연결 테스트나 검토를 실행해 무료 한도를 소진시킬 수 없습니다.
- 질문과 세 분석 결과는 최종 종합 공급자를 포함한 외부 AI 서버로 전송됩니다. 개인정보·회사 기밀·비밀번호·토큰을 입력하지 마세요.
- 이 앱은 결과를 데이터베이스나 브라우저 저장소에 저장하지 않으며 응답에 `no-store`를 설정합니다.
- 공개 서버로 배포하려면 인증, CSRF 방어, 요청 제한, 비밀 관리, 로그 삭제 정책을 별도로 설계해야 합니다.

## 문제 해결

- `401`: 키가 잘못되었거나 만료되었습니다.
- `403`: 프로젝트 또는 모델 권한을 확인하세요.
- `404`: `.env`의 모델명이 현재 공급자에서 유효한지 확인하세요.
- `429`: 무료 한도/속도 제한입니다. 짧은 대기는 자동 재시도하며, 그래도 실패하면 기다린 뒤 다시 시도하세요.
- `5xx` 또는 네트워크 오류: 공급자 상태, 인터넷 연결, 방화벽을 확인하세요.

- 숫자 설정(`MAX_OUTPUT_TOKENS` 등)에 잘못된 값을 넣으면 기본값으로 동작하고 화면에 경고가 표시됩니다.
- `FINAL_PROVIDER`가 잘못되었거나 준비되지 않은 공급자를 가리키면 호출을 하기 전에 실행 버튼이 비활성화되고 이유가 표시됩니다.
- `Address already in use`: 다른 프로그램이 포트를 쓰고 있습니다. `.env`의 `PORT`를 바꾸세요.

한 공급자를 잠시 숨기려면 `ENABLE_GEMINI=false`처럼 설정할 수 있습니다. 다만 기본 Council 실행은 세 공급자가 모두 준비된 경우에만 활성화되며, 그때 예상 호출 수는 4회입니다.

## 공식 참고자료 (2026-09-20 확인)

- Gemini 모델: https://ai.google.dev/gemini-api/docs/models
- Gemini 사용 한도: https://ai.google.dev/gemini-api/docs/rate-limits
- Groq 지원 모델: https://console.groq.com/docs/models
- Groq 무료 티어 안내: https://console.groq.com/docs/billing-faqs
- OpenRouter Free Router: https://openrouter.ai/openrouter/free

## 라이선스

개인 및 내부 업무용으로 자유롭게 수정해 사용할 수 있습니다. 각 모델과 API의 별도 이용약관은 해당 공급자 정책을 따릅니다.
