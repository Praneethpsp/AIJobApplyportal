#!/usr/bin/env bash
# Start local Ollama daemon when configured (LLM_PROVIDER=ollama or fallback enabled)
# and not already reachable at OLLAMA_BASE_URL. Safe to call repeatedly; never fails startup.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="$PROJECT_ROOT/.env"

read_env_val() {
    local key="$1"
    local val="${!key-}"
    if [ -z "$val" ] && [ -f "$ENV_FILE" ]; then
        val="$(grep -E "^[[:space:]]*${key}=" "$ENV_FILE" | tail -n 1 | cut -d'=' -f2- || true)"
    fi
    # Strip inline comments, surrounding quotes, and whitespace (matches app/llm.py)
    val="${val%%#*}"
    val="$(printf '%s' "$val" | sed -E "s/^[[:space:]]+//; s/[[:space:]]+$//; s/^[\"'](.*)[\"']$/\1/")"
    printf '%s' "$val"
}

PROVIDER="$(read_env_val LLM_PROVIDER | tr '[:upper:]' '[:lower:]')"
FALLBACK="$(read_env_val OLLAMA_FALLBACK_ENABLED | tr '[:upper:]' '[:lower:]')"
BASE_URL="$(read_env_val OLLAMA_BASE_URL)"
BASE_URL="${BASE_URL:-http://localhost:11434}"
BASE_URL="${BASE_URL%/}"

# Decide whether local Ollama is needed
case "$PROVIDER" in
    ollama|local|local_ollama|ollama_local|qwen|local_only)
        ;;
    gemini_free|gemini|google|gemini-helium|helium)
        if [ "$FALLBACK" = "false" ] || [ "$FALLBACK" = "0" ] || [ "$FALLBACK" = "no" ] || [ "$FALLBACK" = "off" ]; then
            exit 0
        fi
        ;;
    ""|disabled|none|off)
        exit 0
        ;;
    *)
        exit 0
        ;;
esac

# Only auto-start when pointing at a local Ollama instance
case "$BASE_URL" in
    http://localhost:*|http://127.0.0.1:*|https://localhost:*|https://127.0.0.1:*)
        ;;
    *)
        exit 0
        ;;
esac

if curl -sf -m 2 "${BASE_URL}/api/tags" >/dev/null 2>&1; then
    echo "🧠 Ollama already running at ${BASE_URL}"
    exit 0
fi

if ! command -v ollama >/dev/null 2>&1; then
    echo "⚠️  Ollama CLI not found; LLM features will fall back or stay disabled."
    exit 0
fi

mkdir -p "$PROJECT_ROOT/data"
LOG_FILE="$PROJECT_ROOT/data/ollama.log"
echo "🧠 Starting local Ollama (${BASE_URL})..."
(nohup ollama serve >>"$LOG_FILE" 2>&1 </dev/null &)

for _ in $(seq 1 10); do
    if curl -sf -m 1 "${BASE_URL}/api/tags" >/dev/null 2>&1; then
        echo "✓ Ollama is up and running at ${BASE_URL}"
        exit 0
    fi
    sleep 0.5
done

echo "⚠️  Ollama started in background (still initializing). Logs: ${LOG_FILE}"
exit 0
