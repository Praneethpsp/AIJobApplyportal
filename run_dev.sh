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

# Clean up any orphaned listening processes on ports 8000 or 5173
lsof -iTCP:8000 -sTCP:LISTEN -t | xargs kill -9 2>/dev/null || true
lsof -iTCP:5173 -sTCP:LISTEN -t | xargs kill -9 2>/dev/null || true

# Function to kill child processes on exit
cleanup() {
    echo ""
    echo "Shutting down AI Job Agent..."
    kill $(jobs -p) 2>/dev/null || true
    exit 0
}
trap cleanup SIGINT SIGTERM EXIT

# 1. Start FastAPI backend with reload in background
echo "🚀 Starting FastAPI Backend on http://127.0.0.1:8000 (reload enabled)..."
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir "$SCRIPT_DIR/app" &
BACKEND_PID=$!

# 2. Start Vite dev server in background
echo "⚡ Starting React + Vite Dev Server on http://localhost:5173 (HMR enabled)..."
npm --prefix "$SCRIPT_DIR/frontend" run dev &
FRONTEND_PID=$!

echo "=================================================="
echo " AI Job Agent is ready!"
echo " React UI (Vite Dev HMR): http://localhost:5173"
echo " Backend API & Fallback : http://127.0.0.1:8000"
echo " Press Ctrl+C to stop both services."
echo "=================================================="

wait $BACKEND_PID $FRONTEND_PID
