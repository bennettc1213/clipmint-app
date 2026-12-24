#!/bin/bash
# Double-click to run Clipmint locally on macOS. Companion serves ../web and downloads
# pasted links on http://localhost:8080; falls back to plain static serving.
cd "$(dirname "$0")/.." || exit 1
PORT=8080
( sleep 1; open "http://localhost:$PORT/index.html" ) &
if command -v python3 >/dev/null 2>&1; then exec python3 scripts/linkserve.py --port $PORT --no-open
elif command -v npx >/dev/null 2>&1; then (cd web || exit 1; exec npx --yes http-server -p $PORT -a 127.0.0.1 -c-1)
else echo "Install Python 3 (python.org) or Node.js (nodejs.org), or use the Clipmint web link instead."; read -r; fi
