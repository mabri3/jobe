#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERVER="$(find "$ROOT/.local_embed/bin" -name llama-server -type f | head -n 1)"
MODEL="$ROOT/.local_embed/nomic-embed-text-v1.5.Q8_0.gguf"
PORT="${EMBED_PORT:-8081}"
HOST="127.0.0.1"
PID_FILE="$ROOT/.local_embed/embed_server.pid"
LOG_FILE="$ROOT/.local_embed/embed_server.log"
MODE="${1:-fg}"

if [[ "$MODE" == "--stop" ]]; then
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    kill "$(cat "$PID_FILE")" 2>/dev/null || true
    rm -f "$PID_FILE"
    echo "Stopped local embedding server."
  else
    rm -f "$PID_FILE"
    echo "No background embedding server running."
  fi
  exit 0
fi

if [[ "$MODE" == "--status" ]]; then
  if curl -sf "http://${HOST}:${PORT}/health" >/dev/null 2>&1; then
    echo "Embedding server UP on ${HOST}:${PORT}."
    exit 0
  fi
  echo "Embedding server DOWN on ${HOST}:${PORT}."
  exit 1
fi

if [[ -z "$SERVER" || ! -f "$MODEL" ]]; then
  echo "Missing llama-server or model in $ROOT/.local_embed/" >&2
  exit 1
fi

EXTRA_ARGS=()
if [[ -n "${EMBED_DEVICE:-}" ]]; then
  EXTRA_ARGS+=(--device "$EMBED_DEVICE")
fi

CMD=(
  "$SERVER"
  -m "$MODEL"
  --embeddings
  --pooling mean
  --host "$HOST"
  --port "$PORT"
  --ctx-size 2048
  --batch-size 2048
  --ubatch-size 2048
  ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}
  --log-disable
)

if [[ "$MODE" == "--bg" ]]; then
  if curl -sf "http://${HOST}:${PORT}/health" >/dev/null 2>&1; then
    echo "Embedding server already running on ${HOST}:${PORT}."
    exit 0
  fi
  nohup "${CMD[@]}" >"$LOG_FILE" 2>&1 </dev/null &
  echo $! >"$PID_FILE"
  for _ in $(seq 1 20); do
    if curl -sf "http://${HOST}:${PORT}/health" >/dev/null 2>&1; then
      echo "Embedding server running in background on ${HOST}:${PORT} (PID $(cat "$PID_FILE"))."
      exit 0
    fi
    sleep 0.5
  done
  echo "Embedding server failed to start; check $LOG_FILE" >&2
  exit 1
fi

echo "Starting local embedding server on ${HOST}:${PORT}..."
exec "${CMD[@]}"
