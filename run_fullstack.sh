#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ -f "$SCRIPT_DIR/.venv/bin/activate" ]; then
    source "$SCRIPT_DIR/.venv/bin/activate"
fi

# Ensure local Ollama is running when configured
if [ -x "$SCRIPT_DIR/bin/ensure_ollama.sh" ]; then
    "$SCRIPT_DIR/bin/ensure_ollama.sh" || true
fi

echo "=================================================="
echo " Starting Full Stack AI Job Shortlist Agent"
echo " Backend URL : http://127.0.0.1:8000"
echo " Frontend URL: http://localhost:5173 (Vite HMR)"
echo " Hot Reload  : ACTIVE (Watching app/ & frontend/)"
echo "=================================================="

# Function to kill child processes on exit
cleanup() {
    echo ""
    echo "Stopping all services..."
    kill $(jobs -p) 2>/dev/null || true
    exit 0
}
trap cleanup SIGINT SIGTERM EXIT

# 1. Start FastAPI backend in background
python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir "$SCRIPT_DIR/app" &
BACKEND_PID=$!

# 2. Start Vite dev server in frontend
npm --prefix "$SCRIPT_DIR/frontend" run dev &
FRONTEND_PID=$!

# Wait for both processes
wait $BACKEND_PID $FRONTEND_PID
