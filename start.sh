#!/bin/sh
# One-command start: builds the UI if needed and serves everything on http://localhost:8000
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT/backend"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
[ -f models/face_recognition_sface_2021dec.onnx ] || sh download_models.sh
cd "$ROOT/frontend"
[ -d node_modules ] || npm install
[ -d dist ] || npm run build
cd "$ROOT/backend"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8000}"
