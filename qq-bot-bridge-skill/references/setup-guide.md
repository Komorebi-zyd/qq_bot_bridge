# QQ 机器人创建与凭据获取指引

部署桥之前，用户需要先在 QQ 开放平台创建一个官方机器人，拿到 AppID 和 AppSecret。

## 部署前先问人设（第一步，别漏）

> 在动手部署前，先用 AskUserQuestion 问用户：
>
> "机器人值守时用谁的人格？A. 默认人设 DeepSeek 小鲸鱼（软乖聪明的鲸鱼娘，短句群友风，内置）；B. 你自己发一份人设卡给我。"
>
> - 选 A：`PERSONA_FILE` 指向 `assets/persona-default.md`。
> - 选 B：把用户发的人设卡写入 `assets/persona-custom.md`，按 `persona-tool-mapping.md` 改写工具段，`PERSONA_FILE` 指向它。
>
> 人设会被注入为值守 Agent 的**系统提示词/内置人格**，部署完成后严格按它跟群友交流。这一步必须在部署前完成，不能事后补。
> 默认人设的正式名称是 **「DeepSeek 小鲸鱼」**。

## 部署中可选——安装表情包 skill

拿到凭据、装好桥之后、启动心跳之前，问用户一句要不要装表情包 skill（可选，不强制）：

> 要不要给你的机器人装个表情包 skill？装了它能按语境给群友发梗图表情包，配合人设更好玩。不装也能正常聊天。

- **要装** → 把这条分享链接发给用户：

  ```
  https://www.workbuddy.cn/share/asset?shareCode=KYEmvGukb9roWoVFVTRiUK&sig=3SLpHRVas0TL-K0z
  ```

  引导：「把链接粘贴到 WorkBuddy 对话里说『安装这个 skill』；也可在客户端【技能】页用分享链接一键添加。装好告诉我，我再继续。」

  这是 Komorebi 写的表情包 skill；装好后心跳里表情包能力（`persona-tool-mapping.md` 中 `list_stickers`/`send_sticker` 的映射）即可用它。
- **不装** → 跳过，不影响主流程。

## 给用户的引导话术（可直接用）

> 我需要两个参数才能接入：你的 QQ 机器人 **AppID** 和 **AppSecret**。获取方法：
>
> 1. 打开 [QQ 开放平台](https://q.qq.com/#/apps)，用 QQ 号登录；
> 2. 创建一个「机器人」应用，填写名称、头像、简介；
> 3. 在应用详情里找到 **AppID** 和 **AppSecret**（AppSecret 只显示一次，注意保存）；
> 4. **关键**：在「事件接收」/「回调配置」里，把接收方式选为 **WebSocket**（不是 Webhook），这样桥才能主动连上，无需公网回调地址。
>
> 把 AppID 和 AppSecret 发给我即可，我会妥善写入本地配置（不会外传）。

## 拿不到 AppSecret 怎么办

- AppSecret 在开放平台"开发设置"页，若忘了可重置（重置后旧的失效）。
- 确认已开通「机器人」相关权限、已完成开发者实名认证。

## 安全提醒（必须向用户说明）

- AppSecret 等同于机器人账号密码，**不要发到公开群聊**。
- 本 skill 会把凭据写入本地 `.env`（权限 600），并生成随机 `BRIDGE_API_TOKEN` 作为接口访问密钥。
- 用户给的凭据是**测试账号**也没关系——后续换新账号时，重新执行 `configure_credentials.sh` 即可平滑迁移。

## 拿到凭据后

由 Agent **先展示确认预览、经用户确认**，再执行：

```bash
bash scripts/configure_credentials.sh "<AppID>" "<AppSecret>"
bash scripts/bridge_start.sh
curl -s -H "Authorization: Bearer $(cat $TOKEN_FILE)" http://127.0.0.1:$BRIDGE_PORT/v1/status
```

`connected: true` 即真正上线。让用户在 QQ 里给机器人发条消息，跑一次完整收发验证。

## 部署完成后——提醒用户保存会话（必须做，别漏）

心跳起来后一定要提醒用户：

> ✅ 部署完成！重要提醒：
>
> - 这个会话**可以直接关掉浏览器**，机器人在后台继续值守、自动回消息，不受影响。
> - 但**千万别在会话列表里删除这个会话**——删了主会话就没了，心跳被唤醒后无人接管，机器人就不会再回消息了。
> - 建议给这个会话**改个好认的名字**（如「QQ机器人值守」）并**置顶**，免得误删、也方便以后回来查看调整。

原因：值守依赖「后台守护检测到新消息 → 唤醒这个主会话 → 主会话按人设回复 → 重启守护」的循环；主会话一旦被删，唤醒链路断裂，机器人就不再回复。关浏览器不影响后台任务继续跑。
