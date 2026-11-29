"""Native macOS window entry point for AI Review Lab."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import threading

from dotenv import load_dotenv


APP_NAME = "AI Review Lab"
CONFIG_DIR = Path.home() / "Library" / "Application Support" / APP_NAME
CONFIG_FILE = CONFIG_DIR / ".env"


def _repository_env() -> Path | None:
    """The project .env next to a freshly built app (repo/dist/AIReviewLab.app/Contents/MacOS/...)."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent / ".env"
    parents = Path(sys.executable).resolve().parents
    # Only meaningful while the app still sits in the repository's dist/ folder; once moved
    # (e.g. to /Applications or a shallow path) there is no repository to fall back to.
    if len(parents) > 4 and parents[3].name == "dist":
        return parents[4] / ".env"
    return None


def load_desktop_environment() -> None:
    """Load secrets from the user's private Application Support directory."""
    if CONFIG_FILE.exists():
        load_dotenv(CONFIG_FILE, override=True)
    else:
        # The build/test sandbox may deny this location. A normal desktop launch
        # prepares it via build-macos-app.command before the app starts.
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            pass

        # A freshly built personal app can run directly from this repository's
        # dist folder before it is moved to Applications.
        repository_env = _repository_env()
        if repository_env and repository_env.exists():
            load_dotenv(repository_env, override=True)
    # The web UI's "open settings" / "reload settings" buttons act on this file.
    os.environ["AI_REVIEW_LAB_CONFIG_FILE"] = str(CONFIG_FILE)
    os.environ["HOST"] = "127.0.0.1"
    os.environ["PORT"] = "0"
    os.environ["DEBUG"] = "false"


def main() -> None:
    load_desktop_environment()

    from werkzeug.serving import make_server

    # Import after loading the private environment so provider clients receive keys.
    from app import create_app

    flask_app = create_app()
    server = make_server("127.0.0.1", 0, flask_app, threaded=True)
    port = server.socket.getsockname()[1]
    ready_file_value = os.getenv("AI_REVIEW_LAB_READY_FILE", "").strip()
    ready_file = Path(ready_file_value) if ready_file_value else None
    if ready_file:
        ready_file.write_text(str(port), encoding="utf-8")
    server_thread = threading.Thread(target=server.serve_forever, name="ai-review-lab-server", daemon=True)
    server_thread.start()

    try:
        if os.getenv("AI_REVIEW_LAB_HEADLESS", "0") == "1":
            threading.Event().wait()
        else:
            import webview

            # Needed for the "Markdown 저장" button.
            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.create_window(
                APP_NAME,
                f"http://127.0.0.1:{port}",
                width=1180,
                height=820,
                min_size=(760, 640),
                background_color="#f4f1ea",
                text_select=True,
            )
            webview.start(debug=False)
    finally:
        server.shutdown()
        server.server_close()
        if ready_file:
            ready_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
