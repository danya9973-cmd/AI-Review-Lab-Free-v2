#!/bin/zsh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "이 빌드는 macOS에서만 실행할 수 있습니다."
  exit 1
fi

if [[ ! -f .env ]]; then
  echo ".env 파일이 없습니다. .env.example을 복사하고 API 키를 설정하세요."
  exit 1
fi

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi

CONFIG_DIR="$HOME/Library/Application Support/AI Review Lab"
CONFIG_FILE="$CONFIG_DIR/.env"
if [[ "${SKIP_CONFIG_COPY:-0}" != "1" ]]; then
  mkdir -p "$CONFIG_DIR"
  if [[ ! -f "$CONFIG_FILE" ]]; then
    install -m 600 .env "$CONFIG_FILE"
  elif [[ "${OVERWRITE_APP_CONFIG:-0}" == "1" ]]; then
    BACKUP_FILE="$CONFIG_FILE.bak-$(date +%Y%m%d-%H%M%S)"
    install -m 600 "$CONFIG_FILE" "$BACKUP_FILE"
    install -m 600 .env "$CONFIG_FILE"
    echo "앱 설정을 프로젝트 .env로 덮어썼습니다. 이전 설정 백업: $BACKUP_FILE"
  else
    echo "기존 앱 설정을 유지합니다: $CONFIG_FILE"
    echo "프로젝트 .env로 덮어쓰려면 OVERWRITE_APP_CONFIG=1 ./build-macos-app.command 로 실행하세요."
  fi
fi

export PYINSTALLER_CONFIG_DIR="$PROJECT_DIR/.pyinstaller"

.venv/bin/python -m pip install -r requirements-build.txt
# Run PyInstaller as a module: the .venv/bin/pyinstaller wrapper breaks if the project folder moves.
.venv/bin/python -m PyInstaller \
  --noconfirm \
  --clean \
  --windowed \
  --name "AIReviewLab" \
  --osx-bundle-identifier "com.digeum.aireviewlab" \
  --add-data "templates:templates" \
  --add-data "static:static" \
  --add-data ".env.example:." \
  desktop.py

echo
echo "빌드 완료: $PROJECT_DIR/dist/AIReviewLab.app"
echo "API 설정: $CONFIG_FILE"
open -R "$PROJECT_DIR/dist/AIReviewLab.app" || true
