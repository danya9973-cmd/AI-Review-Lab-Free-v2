#!/bin/zsh
set -e
cd "$(dirname "$0")"

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi

# Reinstall only when requirements.txt changed since the last successful install.
if ! cmp -s requirements.txt .venv/requirements.installed; then
  .venv/bin/python -m pip install -r requirements.txt
  cp requirements.txt .venv/requirements.installed
fi

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo
  echo ".env 파일을 만들었습니다. API 키 3개를 입력한 뒤 이 파일을 다시 실행하세요."
  open -e .env
  exit 0
fi

# app.py opens the browser itself once the server is actually listening.
OPEN_BROWSER=1 exec .venv/bin/python app.py
