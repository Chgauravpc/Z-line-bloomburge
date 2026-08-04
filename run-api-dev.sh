#!/bin/sh
cd "$(dirname "$0")" || exit 1

if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi

exec .venv311/bin/uvicorn server.main:app --port 8000
