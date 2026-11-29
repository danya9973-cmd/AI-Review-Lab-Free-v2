from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
import webbrowser

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from council import council_problems, expected_calls, final_provider_name, run_council
from providers import ProviderError, build_providers, env_flag, env_int, numeric_setting_warnings


BASE_DIR = Path(__file__).resolve().parent
LOCAL_HOSTNAMES = {"127.0.0.1", "localhost"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
SAME_SITE_FETCH = {"same-origin", "none"}
DEFAULT_PORT = 5050  # 5000 is taken by the macOS AirPlay Receiver.
CONNECTION_TEST_PROMPT = "연결 테스트입니다. '연결 성공'이라고만 답하세요."
HTTP_ERROR_MESSAGES = {
    404: "요청한 API를 찾을 수 없습니다.",
    405: "허용되지 않은 요청 방식입니다.",
    413: "요청이 너무 큽니다. 질문 길이를 줄이세요.",
}


def config_file() -> Path:
    """The .env file this process reads: the desktop app's private copy or the project's .env."""
    override = os.getenv("AI_REVIEW_LAB_CONFIG_FILE", "").strip()
    return Path(override) if override else BASE_DIR / ".env"


def _template_file() -> Path:
    # PyInstaller bundles data files under sys._MEIPASS.
    return Path(getattr(sys, "_MEIPASS", BASE_DIR)) / ".env.example"


def _forbidden(message: str, error_type: str):
    return jsonify(ok=False, error={"message": message, "error_type": error_type}), 403


def _open_in_editor(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-e", str(path)])
    elif os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)])


def create_app(test_config: dict | None = None) -> Flask:
    test_config = test_config or {}
    if not test_config.get("TESTING"):
        # Tests must not pick up the developer's real keys.
        load_dotenv(config_file())
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=256 * 1024, JSON_AS_ASCII=False)
    app.config.update(test_config)
    app.extensions["providers"] = build_providers()

    def providers() -> dict:
        return app.extensions["providers"]

    @app.before_request
    def enforce_local_origin():
        # Binding to 127.0.0.1 alone does not stop DNS rebinding (attacker domain -> 127.0.0.1),
        # so the Host header must also name the loopback interface.
        if urlsplit(f"//{request.host}").hostname not in LOCAL_HOSTNAMES:
            return _forbidden("허용되지 않은 Host 헤더입니다. 127.0.0.1 또는 localhost로 접속하세요.", "forbidden_host")
        if request.method in SAFE_METHODS:
            return None
        # Block cross-site POSTs (e.g. a web page silently burning free-tier quota).
        # Browsers always send Origin/Sec-Fetch-Site on POST; non-browser clients may omit them.
        origin = request.headers.get("Origin")
        if origin is not None and origin != request.host_url.rstrip("/"):
            return _forbidden("다른 출처에서 보낸 요청은 허용되지 않습니다.", "forbidden_origin")
        if request.headers.get("Sec-Fetch-Site", "same-origin") not in SAME_SITE_FETCH:
            return _forbidden("다른 사이트에서 보낸 요청은 허용되지 않습니다.", "forbidden_origin")
        return None

    @app.after_request
    def security_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'"
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException):
        if not request.path.startswith("/api/"):
            return exc
        message = HTTP_ERROR_MESSAGES.get(exc.code or 500, exc.description or "요청을 처리하지 못했습니다.")
        return jsonify(ok=False, error={"message": message, "error_type": "http_error", "status_code": exc.code}), exc.code or 500

    @app.errorhandler(Exception)
    def unexpected_error(exc: Exception):
        app.logger.exception("Unhandled error")
        if not request.path.startswith("/api/"):
            return "Internal Server Error", 500
        return jsonify(ok=False, error={"message": "서버 내부 오류가 발생했습니다.", "error_type": "internal_error", "hint": type(exc).__name__}), 500

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/status")
    def status():
        current = providers()
        problems = council_problems(current)
        path = config_file()
        return jsonify(
            providers=[provider.public_status() for provider in current.values()],
            expected_calls=expected_calls(current),
            council_ready=not problems,
            problems=problems,
            warnings=numeric_setting_warnings(),
            final_provider=final_provider_name(),
            max_question_chars=env_int("MAX_QUESTION_CHARS"),
            workflow=f"독립 분석 {len(current)}회 + 최종 종합 1회",
            config_path=str(path),
            config_exists=path.exists(),
            local_only=True,
        )

    @app.post("/api/test/<provider_name>")
    def test_provider(provider_name: str):
        provider = providers().get(provider_name)
        if not provider:
            return jsonify(ok=False, error={"message": "알 수 없는 공급자입니다."}), 404
        started = time.monotonic()
        try:
            completion = provider.complete(CONNECTION_TEST_PROMPT)
        except ProviderError as exc:
            return jsonify(ok=False, provider=provider_name, error=exc.to_dict()), 502
        return jsonify(
            ok=True,
            provider=provider_name,
            model=provider.config.model,
            actual_model=completion.model,
            latency_ms=round((time.monotonic() - started) * 1000),
            preview=completion.text[:120],
        )

    def validated_question() -> tuple[str | None, Any]:
        data = request.get_json(silent=True) or {}
        question = str(data.get("question", "")).strip()
        max_chars = env_int("MAX_QUESTION_CHARS")
        if not question:
            return None, (jsonify(ok=False, error={"message": "질문을 입력하세요."}), 400)
        if len(question) > max_chars:
            return None, (jsonify(ok=False, error={"message": f"질문은 {max_chars:,}자 이하로 입력하세요."}), 400)
        return question, None

    @app.post("/api/review")
    def review():
        question, error = validated_question()
        if error:
            return error
        try:
            result = run_council(question, providers())
            return jsonify(result), 200 if result["ok"] else 502
        except ProviderError as exc:
            return jsonify(ok=False, error=exc.to_dict()), 400

    @app.post("/api/review/stream")
    def review_stream():
        """Same as /api/review, but streams progress as newline-delimited JSON events."""
        question, error = validated_question()
        if error:
            return error
        current = providers()
        events: queue.Queue = queue.Queue()

        def worker() -> None:
            try:
                result = run_council(question, current, on_event=events.put)
                events.put({"type": "result", "status": 200 if result["ok"] else 502, "data": result})
            except ProviderError as exc:
                events.put({"type": "result", "status": 400, "data": {"ok": False, "error": exc.to_dict()}})
            except Exception as exc:  # Never leave the client waiting forever.
                app.logger.exception("Council run failed")
                events.put({"type": "result", "status": 500, "data": {"ok": False, "error": {"message": "서버 내부 오류가 발생했습니다.", "hint": type(exc).__name__}}})

        threading.Thread(target=worker, name="council-run", daemon=True).start()

        def stream():
            while True:
                event = events.get()
                yield json.dumps(event, ensure_ascii=False) + "\n"
                if event["type"] == "result":
                    return

        return Response(stream(), mimetype="application/x-ndjson")

    @app.post("/api/config/open")
    def open_config():
        path = config_file()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            template = _template_file()
            if template.exists():
                shutil.copyfile(template, path)
            else:
                path.touch()
            path.chmod(0o600)
        try:
            _open_in_editor(path)
        except OSError as exc:
            return jsonify(ok=False, error={"message": f"설정 파일을 열지 못했습니다: {exc}", "hint": str(path)}), 500
        return jsonify(ok=True, path=str(path))

    @app.post("/api/config/reload")
    def reload_config():
        path = config_file()
        if not path.exists():
            return jsonify(ok=False, error={"message": "설정 파일이 없습니다.", "hint": str(path)}), 404
        load_dotenv(path, override=True)
        app.extensions["providers"] = build_providers()
        return status()

    return app


def _open_browser_when_ready(url: str, host: str, port: int, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.25)


def main() -> None:
    app = create_app()
    host = os.getenv("HOST", "127.0.0.1").strip()
    if host not in LOCAL_HOSTNAMES:
        raise RuntimeError("보안을 위해 HOST는 127.0.0.1 또는 localhost만 허용됩니다.")
    try:
        port = int(os.getenv("PORT", str(DEFAULT_PORT)))
    except ValueError:
        port = DEFAULT_PORT
    debug = env_flag("DEBUG", False)
    # With the debug reloader, only the child process (WERKZEUG_RUN_MAIN) should open the browser.
    if env_flag("OPEN_BROWSER", False) and (not debug or os.getenv("WERKZEUG_RUN_MAIN") == "true"):
        threading.Thread(target=_open_browser_when_ready, args=(f"http://{host}:{port}", host, port), daemon=True).start()
    app.run(host=host, port=port, debug=debug)


if __name__ == "__main__":
    main()
