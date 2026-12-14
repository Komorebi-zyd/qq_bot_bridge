#!/bin/bash
# QQ Bot 云桥一键部署脚本（幂等，可重复运行）
# 用法：bash setup_bridge.sh
# 依赖：git、python3；自动处理 pip 镜像未同步与 SSL 证书问题

set -u

BRIDGE_DIR="${BRIDGE_DIR:-$HOME/qq_bot_bridge}"
BRIDGE_PORT="${BRIDGE_PORT:-8080}"
REPO="https://github.com/Komorebi-zyd/qq_bot_bridge.git"

echo "==> 配置：目录=$BRIDGE_DIR 端口=$BRIDGE_PORT"

# --- 1. 克隆仓库 ---
if [ ! -f "$BRIDGE_DIR/bridge/main.py" ]; then
  echo "==> 克隆仓库..."
  git clone --depth 1 "$REPO" "$BRIDGE_DIR" || { echo "克隆失败，检查网络或仓库地址"; exit 1; }
else
  echo "==> 仓库已存在，跳过克隆"
fi
cd "$BRIDGE_DIR"

# --- 2. 建 venv ---
if [ ! -x "$BRIDGE_DIR/.venv/bin/python" ]; then
  echo "==> 创建 venv..."
  python3 -m venv .venv || { echo "venv 创建失败，可能需要安装 python3-venv"; exit 1; }
fi
PY="$BRIDGE_DIR/.venv/bin/python"
PIP="$BRIDGE_DIR/.venv/bin/pip"

# --- 3. 安装依赖（含腾讯镜像回退逻辑）---
echo "==> 安装依赖..."
if ! "$PY" -c "import fastapi, mcp, qqbot_agent_sdk" 2>/dev/null; then
  # 先试默认源（可能是官方源）
  if ! "$PIP" install -q -r requirements.txt 2>/dev/null; then
    echo "==> 默认源失败，切换官方 PyPI 离线 wheels 方案（应对腾讯镜像未同步 qqbot-agent-sdk）..."
    WHEEL_DIR="${TMPDIR:-/tmp}/qq_bridge_wheels"
    mkdir -p "$WHEEL_DIR"
    # 用系统 python 的 pip 下载（它通常能访问官方源），脚本内部 pyenv pip 可能受限
    pip3 download -q -d "$WHEEL_DIR" -r requirements.txt 2>/dev/null \
      || python3 -m pip download -q -d "$WHEEL_DIR" -r requirements.txt
    "$PIP" install -q --no-index --find-links="$WHEEL_DIR" -r requirements.txt
  fi
fi
"$PY" -c "import fastapi, mcp, qqbot_agent_sdk" && echo "==> 依赖 OK"

# --- 4. 生成 Token 并写 TOKEN_FILE ---
TOKEN_FILE="${TOKEN_FILE:-$HOME/.qq_bridge_token}"
if [ ! -s "$TOKEN_FILE" ]; then
  echo "==> 生成 BRIDGE_API_TOKEN..."
  if command -v openssl >/dev/null; then
    TOKEN=$(openssl rand -hex 24)
  else
    TOKEN=$(cat /proc/sys/kernel/random/uuid | tr -d '-')
  fi
  echo "$TOKEN" > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
fi
echo "==> Token 已存于 $TOKEN_FILE （请妥善保管，勿泄露）"

# --- 5. 写 .env 模板（凭据留空，等待用户提供）---
if [ ! -f "$BRIDGE_DIR/.env" ]; then
  echo "==> 生成 .env 模板..."
  cat > "$BRIDGE_DIR/.env" <<EOF
QQBOT_APP_ID=
QQBOT_APP_SECRET=
BRIDGE_API_TOKEN=$(cat "$TOKEN_FILE")
BRIDGE_DATABASE_URL=
BRIDGE_ALLOWED_HOSTS=localhost:$BRIDGE_PORT,127.0.0.1:$BRIDGE_PORT
BRIDGE_ALLOWED_ORIGINS=http://localhost:$BRIDGE_PORT,http://127.0.0.1:$BRIDGE_PORT
SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
EOF
  echo "==> .env 已生成；请在步骤 2 填入 QQBOT_APP_ID / QQBOT_APP_SECRET"
else
  echo "==> .env 已存在，跳过"
fi

echo "==> 部署完成。下一步：向用户索要 AppID/Secret，然后 configure_credentials.sh + bridge_start.sh"
