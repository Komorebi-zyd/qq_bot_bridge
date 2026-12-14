#!/bin/bash
# 写入 QQ 机器人凭据（在用户确认后调用）
# 用法：bash configure_credentials.sh "<AppID>" "<AppSecret>"
# 注意：本脚本由 Agent 在向用户展示确认预览并获得同意后调用

set -eu
APP_ID="${1:-}"
APP_SECRET="${2:-}"
if [ -z "$APP_ID" ] || [ -z "$APP_SECRET" ]; then
  echo "用法：bash configure_credentials.sh \"<AppID>\" \"<AppSecret>\""; exit 1
fi

BRIDGE_DIR="${BRIDGE_DIR:-$HOME/qq_bot_bridge}"
ENV_FILE="$BRIDGE_DIR/.env"

# 只替换凭据两行，保留其他配置
if grep -q '^QQBOT_APP_ID=' "$ENV_FILE"; then
  sed -i "s|^QQBOT_APP_ID=.*|QQBOT_APP_ID=$APP_ID|" "$ENV_FILE"
  sed -i "s|^QQBOT_APP_SECRET=.*|QQBOT_APP_SECRET=$APP_SECRET|" "$ENV_FILE"
else
  printf 'QQBOT_APP_ID=%s\nQQBOT_APP_SECRET=%s\n' "$APP_ID" "$APP_SECRET" >> "$ENV_FILE"
fi
chmod 600 "$ENV_FILE"
echo "==> 凭据已写入 $ENV_FILE （AppID=$APP_ID）"
echo "==> 请调用 bridge_start.sh 重启服务并验证 /v1/status 的 connected=true"
