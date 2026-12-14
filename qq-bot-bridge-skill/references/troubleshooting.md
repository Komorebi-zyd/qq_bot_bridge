# 部署与值守排错指南

按现象分类，都是实测踩过的坑。

## 1. 依赖安装失败：`No matching distribution found for qqbot-agent-sdk`

**原因**：腾讯内网 pip 镜像 (`mirrors.tencent.com`) 未同步 `qqbot-agent-sdk==1.2.2`，但 PyPI 官方源有。

**解决**：`setup_bridge.sh` 已内置回退——先用系统 `pip3 download` 从官方源下载全部 wheels 到本地，再让 venv 的 pip `--no-index --find-links` 离线安装。手动等价命令：

```bash
pip3 download -d /tmp/wheels -r requirements.txt
.venv/bin/pip install --no-index --find-links=/tmp/wheels -r requirements.txt
```

## 2. `stage=token` / `Failed to get QQ Bot access token` / `CERTIFICATE_VERIFY_FAILED`

**原因**：沙箱里 pyenv 编译的 Python 找不到 CA 根证书，导致 SDK 走 HTTPS 全部失败。**注意**：用 curl 直接调官方 token 接口能成功（curl 用系统 CA），所以这个报错和凭据有效性无关。

**排查**：`curl -X POST https://bots.qq.com/app/getAppAccessToken -d '{"appId":"...","clientSecret":"..."}'` 能返回 access_token 就说明凭据没问题。

**解决**：启动服务时导出 `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`（`bridge_start.sh` 已内置）。

## 3. 服务起了但 `connected:false`，日志 `bridge failure stage=gateway`

凭据对了但连不上网关：确认开放平台里事件接收方式选的是 **WebSocket**；检查 AppID/AppSecret 是否填对（尤其别带空格）。

## 4. 平台定时任务"触发了但没干活"

现象：`lastRunAt` 在更新，但桥日志零请求、状态文件不变、无 automation 会话记录。

**原因**：某些 WorkBuddy 环境的 automation 只记录触发时间，不真正拉起自动化会话。

**解决**：改用 `heartbeat_watch.sh` 后台守护 + Agent 唤醒方案（本 skill 主推）。这不是配置错误，是环境能力问题，可向平台反馈。

## 5. 定时任务间隔被拒：`CRON_INTERVAL_TOO_SHORT (minimum 5m0s)`

平台最小间隔是 **5 分钟**（文档说 1 分钟已过时）。2 分钟会被拒。用 `0 */5 * * * *`。

## 6. 发消息返回 409 reply expired

`reply_to` 对应的消息过了时效窗口（私聊 60 分钟 / 群 5 分钟）。**解决**：去掉 `reply_to` 字段重发一次（走主动发送）。

## 7. 发图/语音失败

- 用 `media_url` 直链时，域名必须是公网 HTTPS；QQ 服务器要能抓到（返回 `850026` 表示 QQ 下载失败 → 桥会自动回退分片上传）。
- `850019` 表示格式不支持；`850031` 表示超限。
- 更稳的做法：`POST /v1/media` 上传本地文件拿 `media_id`（不依赖外部图床），有效期 24 小时。
- 语音合成：本环境 `api.fish.audio` 的 TLS 被阻断，改用 `edge-tts`（微软，免费）本地合成 mp3 再上传。

## 8. 沙箱休眠导致值守中断

沙箱空闲会自动休眠，休眠后 uvicorn 进程和后台守护都会停。**这不是 bug**：休眠是平台设计，无法保活。

**应对**：
- `bridge_start.sh` 和 `heartbeat_watch.sh` 都带桥服务自愈（检测到 `/health` 不通就拉起）；
- 下次会话唤醒（用户发消息或定时任务触发）时会自动恢复值守；
- 想 7×24 在线，走「发布为在线应用」托管桥服务，而不是依赖沙箱常驻。

## 9. 语音合成（edge-tts）输出目录报错

`UnboundLocalError: audio_file` 通常是因为 `--write-media` 的目录不存在。先 `mkdir -p` 再合成。

## 10. 状态文件 seq 没更新导致重复回复

每次处理完消息，**必须**把各会话 `last_seq` 写回状态文件，否则下次会从旧 seq 重读、重复回复。`heartbeat_watch.sh` 用状态文件里的最大 seq 作为 `after` 参数。
