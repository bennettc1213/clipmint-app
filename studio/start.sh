#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d ".venv" ]; then
  uv venv .venv --python 3.12
  uv pip install --python .venv/bin/python -e .
fi
PORT="${CLIPMINT_PORT:-8787}"
echo "Starting ClipMint Studio at http://127.0.0.1:${PORT}"
exec .venv/bin/python -m uvicorn clipmint_studio.main:app --host 127.0.0.1 --port "$PORT"
