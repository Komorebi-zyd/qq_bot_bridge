#!/bin/bash
# 无人值守心跳守护（后台运行）
# 行为：轮询检查所有会话的新消息；发现非机器人新消息 → 打印 JSON 并以 exit 10 退出，唤醒主会话处理。
# 主会话处理完（回复+更新 state）后需重新后台启动本脚本，形成值守循环。
# 退出码：10=发现新消息（正常唤醒）；0=窗口内无新消息（15 分钟窗口结束）

BRIDGE_DIR="${BRIDGE_DIR:-$HOME/qq_bot_bridge}"
BRIDGE_PORT="${BRIDGE_PORT:-8080}"
TOKEN_FILE="${TOKEN_FILE:-$HOME/.qq_bridge_token}"
STATE_FILE="${STATE_FILE:-$BRIDGE_DIR/router_state.json}"
SKILL_DIR="${SKILL_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"          # skill 根目录（脚本在 scripts/ 下）
PERSONA_FILE="${PERSONA_FILE:-$SKILL_DIR/assets/persona-default.md}" # 内置人格文件，唤醒主会话时提示加载
API="http://127.0.0.1:$BRIDGE_PORT"
TOKEN="$(cat "$TOKEN_FILE")"
ROUNDS="${HEARTBEAT_ROUNDS:-20}"      # 每轮 sleep 秒数由下方 SLEEP 决定
SLEEP="${HEARTBEAT_SLEEP:-45}"        # 检查间隔（秒）

# 自愈：桥服务不在线则拉起
curl -s --max-time 3 "$API/health" | grep -q '"ok":true' || bash "$BRIDGE_DIR/scripts/bridge_start.sh" >/dev/null 2>&1

# 从状态文件取最大已知 seq（兼容两种结构：sessions{} 或扁平字段）
MAX=$(python3 - "$STATE_FILE" <<'PY'
import json, sys
try:
    s = json.load(open(sys.argv[1]))
except Exception:
    print(0); raise SystemExit
seqs = []
def collect(d):
    if not isinstance(d, dict):
        return
    # 结构一：扁平字段，每个 value 是 {"last_seq":N}
    for k, v in d.items():
        if isinstance(v, dict) and 'last_seq' in v:
            seqs.append(int(v['last_seq'] or 0))
    # 结构二：嵌套 sessions{"chat_id":{"last_seq":N}}
    if isinstance(d.get('sessions'), dict):
        for v in d['sessions'].values():
            if isinstance(v, dict) and 'last_seq' in v:
                seqs.append(int(v['last_seq'] or 0))
collect(s)
print(max(seqs) if seqs else 0)
PY
)

for i in $(seq 1 "$ROUNDS"); do
  RESP=$(curl -s --max-time 8 -H "Authorization: Bearer $TOKEN" "$API/v1/messages?after=$MAX")
  NEW=$(echo "$RESP" | python3 -c "
import json,sys
try: d=json.load(sys.stdin)
except Exception: d={'items':[]}
items=[m for m in d.get('items',[]) if not m.get('sender',{}).get('bot')]
print(json.dumps(items,ensure_ascii=False) if items else '')")
  if [ -n "$NEW" ]; then
    echo "⚠️ 先读 $PERSONA_FILE 全文作为内置人格并严格遵守，再按人设回复下列消息（工具名不符见 references/persona-tool-mapping.md）："
    echo "NEW_MESSAGES: $NEW"
    exit 10
  fi
  sleep "$SLEEP"
done
echo "NO_NEW_MSG in window"
exit 0
