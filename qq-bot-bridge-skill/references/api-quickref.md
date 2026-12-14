# 桥 REST / MCP 接口速查

基址 `http://127.0.0.1:$BRIDGE_PORT`（默认 8080）。除 `/health` 外都需请求头 `Authorization: Bearer <BRIDGE_API_TOKEN>`。时间字段为 ISO8601。

## 核心 REST 端点

| 用途 | 方法 路径 |
|---|---|
| 存活检查（公开） | `GET /health` → `{"ok":true}` |
| QQ 在线状态 | `GET /v1/status` → `connected` / `api_ready` / `last_error` / `queue_depth` |
| 能力与限额 | `GET /v1/capabilities` |
| 拉取新消息 | `GET /v1/messages?after=<seq>[&detail=lite]` |
| 会话列表 | `GET /v1/sessions` → 每项含 `scene` / `chat_id` / `last_seq` |
| 单会话消息 | `GET /v1/sessions/{scene}/{chat_id}/messages?after=<seq>&limit=10` |
| 双向历史 | `GET /v1/sessions/{scene}/{chat_id}/history` |
| 发消息 | `POST /v1/messages/send` |
| 查发送结果 | `GET /v1/sends/{idempotency_key}` → `stage` 为 `sent` 即成功 |
| 上传媒体 | `POST /v1/media`（multipart，字段 `file` / `media_kind`）→ 返回 `media_id` |
| 标记已处理 | `POST /v1/messages/{seq}/ack` |

## MCP 工具映射

桥同时暴露 Streamable HTTP 的 `/mcp`，工具名→REST 见官方 [API.md](https://github.com/Komorebi-zyd/qq_bot_bridge/blob/main/docs/API.md)：`qq_status`、`qq_list_sessions`、`qq_get_messages`、`qq_get_session_messages`、`qq_send_message`、`qq_upload_media`、`qq_get_send_result` 等 13 个。接入 Agent 时用：

```
类型：Streamable HTTP
URL：http(s)://<host>/mcp
请求头：Authorization: Bearer <BRIDGE_API_TOKEN>
```

## 发消息参数（POST /v1/messages/send）

```json
{
  "idempotency_key": "唯一业务key",
  "reply_to": 42,                    // 回复的消息 seq；409 expired 就去掉此字段重发
  "text": "文字内容",
  "media_url": "https://...",        // 可选：图片/语音/视频直链（与 media_id 二选一）
  "media_id": "...",                 // 可选：POST /v1/media 上传得到
  "media_kind": "image",             // image / voice / video / file
  "filename": "x.webp"
}
```

## 消息结构（lite，实用字段）

```json
{
  "seq": 9,
  "content": "你好",
  "sender": {"user_id": "...", "username": "Komorebi", "bot": false},
  "scene": "c2c",
  "chat_id": "...",
  "attachments": [{"kind":"image","url":"https://..."}],
  "asr_text": null,                  // 语音转文字，非 null 时直接用
  "can_reply": true,
  "replies_remaining": 4,
  "reply_deadline": "2026-11-19T16:00:00+08:00"
}
```

> 表情会被翻译成人话：`<faceType=1,...>` → `[表情:xxx]`（ext 里的 base64 解出文字）；`<@xxx>` → `[@昵称]`。

## 额度与时效（平台硬规则）

- 私聊：每条消息 60 分钟内最多回复 **4 次**；群聊：5 分钟内 **5 次**。
- `reply_to` 只在 `reply_deadline` 之前有效，超时返回 409；去掉 `reply_to` 可做主动发送（需在 `BRIDGE_PROACTIVE_SESSIONS` 白名单内，或对方近期有互动）。
- 一个业务动作固定一个 `idempotency_key`，超时用同 key 查结果，**绝不自动重发**（避免重复发）。
