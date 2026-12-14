#!/bin/bash
# 备选方案：创建「QQ 心跳」平台定时任务（每 5 分钟）
# 说明：部分 WorkBuddy 环境的 automation 会话只记录触发却不真正执行，
#       此时请改用 heartbeat_watch.sh 后台守护方案（本 skill 主推）。
# 前置：本机已安装 automation-task-manager skill（提供 scheduler-api.sh）

set -eu
BRIDGE_DIR="${BRIDGE_DIR:-$HOME/qq_bot_bridge}"
API_SCRIPT="${SCHEDULER_API:-$HOME/.codebuddy/skills/automation-task-manager/scripts/scheduler-api.sh}"
SKILL_DIR="${SKILL_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
PROMPT_FILE="$SKILL_DIR/references/heartbeat-prompt.md"
PERSONA_FILE="${PERSONA_FILE:-$SKILL_DIR/assets/persona-default.md}"

if [ ! -f "$API_SCRIPT" ]; then
  echo "未找到 scheduler-api.sh，请确认 automation-task-manager skill 已安装，或直接改用 heartbeat_watch.sh"; exit 1
fi

# 平台最小间隔 5 分钟；2 分钟会被 CRON_INTERVAL_TOO_SHORT 拒绝
bash "$API_SCRIPT" create \
  --name "QQ心跳" \
  --cron "0 */5 * * * *" \
  --frequency-type "interval" \
  --description "每5分钟检查QQ全部会话新消息，按内置人格自动回复" \
  --prompt "第一件事：读取 $PERSONA_FILE 全文，把它作为你的系统提示词/内置人格严格遵守（语气、称呼、边界、输出格式全部以它为准），若卡片工具名与实际不符按 references/persona-tool-mapping.md 映射。然后读取并严格执行 $PROMPT_FILE 中的心跳指令，检查所有 QQ 会话的新消息并按人设回复。每轮巡航先读真实时间（Asia/Shanghai）。没有读到人格文件就停止工作并报错。"
echo "==> 已创建每 5 分钟的心跳任务（人格文件：$PERSONA_FILE）。用 bash $API_SCRIPT list 查看。"
