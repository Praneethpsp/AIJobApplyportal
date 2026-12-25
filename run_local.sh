#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -x "$SCRIPT_DIR/bin/ensure_ollama.sh" ]; then
    "$SCRIPT_DIR/bin/ensure_ollama.sh" || true
fi
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
