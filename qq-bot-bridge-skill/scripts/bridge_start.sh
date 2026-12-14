#!/bin/bash
# 幂等启动桥服务（已运行则跳过）。同时被心跳守护调用做自愈。
BRIDGE_DIR="${BRIDGE_DIR:-$HOME/qq_bot_bridge}"
BRIDGE_PORT="${BRIDGE_PORT:-8080}"
TOKEN_FILE="${TOKEN_FILE:-$HOME/.qq_bridge_token}"
LOG="${BRIDGE_LOG:-/tmp/qq_bridge.log}"

if curl -s --max-time 3 "http://127.0.0.1:$BRIDGE_PORT/health" | grep -q '"ok":true'; then
  echo "bridge already running"
  exit 0
fi

cd "$BRIDGE_DIR"
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
set -a; source .env; set +a
export BRIDGE_API_TOKEN="$(cat "$TOKEN_FILE")"

nohup "$BRIDGE_DIR/.venv/bin/uvicorn" bridge.main:app --host 0.0.0.0 --port "$BRIDGE_PORT" --workers 1 >> "$LOG" 2>&1 &
sleep 8
echo "==> 启动结果："
curl -s --max-time 5 "http://127.0.0.1:$BRIDGE_PORT/health"
