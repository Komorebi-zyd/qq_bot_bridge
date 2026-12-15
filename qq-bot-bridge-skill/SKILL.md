---
name: qq-bot-bridge
description: 在 WorkBuddy 沙箱中一键部署 QQ 官方机器人云桥（qq_bot_bridge），配置 AppID/Secret，并运行无人值守心跳，让 AI Agent 能在 QQ 里收发消息、自动回复。触发词：部署 QQ 机器人、QQ Bot 桥、QQ 心跳、让 AI 住进 QQ。
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, WebFetch, WebSearch, ViewImage, AskUserQuestion
metadata:
  version: 1.5.3
  author: WorkBuddy 社区
  display_name: QQ 机器人云桥部署助手
  display_name_en: QQ Bot Bridge Deployer
  description_zh: 把 qq_bot_bridge 部署到沙箱，填入 QQ 机器人凭据，启动无人值守心跳值守，让 AI 自动收发 QQ 消息。
  description_en: Deploy qq_bot_bridge in the sandbox, configure QQ Bot credentials, and run an unattended heartbeat so the AI can auto-reply on QQ.
  examples_zh:
    - "帮我部署一个 QQ 机器人，让 AI 能自动回复消息"
    - "我有个 QQ 机器人的 AppID 和 Secret，帮我接入并值守"
    - "把 QQ 心跳值守搭起来，每几分钟检查一次新消息"
  examples_en:
    - "Deploy a QQ bot so the AI can auto-reply"
    - "Here is my QQ Bot AppID and Secret, connect and monitor it"
  # 注：若要在 WorkBuddy 开放平台市场发布，请把 metadata 内的展示字段
  # （display_name/display_name_en/description_zh/description_en/examples_zh/examples_en/version/author）
  # 提升到 frontmatter 顶层——开放平台要求这些字段在顶层，而本地 CLI 校验只允许上面的最小集。
---

# QQ 机器人云桥部署助手

把 [qq_bot_bridge](https://github.com/Komorebi-zyd/qq_bot_bridge) 部署到 WorkBuddy 沙箱，让当前 AI Agent 通过 MCP/HTTP 接口收发 QQ 消息，并以「无人值守心跳」方式自动巡查、回复。整个流程已在本环境完整跑通（含 235 项测试通过、真实收发文字/图片/语音验证）。

## 何时使用

用户想让 AI 在 QQ 里说话、自动回复、值守聊天时。典型诉求：「部署 QQ 机器人」「让 AI 住进 QQ」「搭 QQ 心跳」。

## 核心概念（先理解，避免踩坑）

1. **两套机制别混淆**：QQ 消息的实时收发靠**桥服务**（常驻 uvicorn 进程）；**自动巡查回复**靠**心跳**（定时/后台轮询）。平台定时任务（automation）在部分环境只记录触发却不真正执行，因此本 skill **主推「后台守护脚本 + Agent 唤醒」方案**，平台定时任务作为备选。
2. **凭据三件套**：`QQBOT_APP_ID`、`QQBOT_APP_SECRET`（用户从 QQ 开放平台获取）、`BRIDGE_API_TOKEN`（自动生成，作为 MCP/HTTP 访问密钥）。
3. **心跳状态文件**：记录每个会话的 `last_seq`，避免重复回复。路径由 `BRIDGE_DIR` 推导。
4. **先确认自己是哪种上下文状态**：不同宿主不一样。有的平台每次心跳唤醒都开**全新会话**（无记忆，手上只有当轮那几条消息）；有的平台是**连续上下文**（前面聊过的都还在）。判断方法很直接——看手上有没有上一轮自己说过的话。没有，就是无记忆模式，必须先主动把历史拉回来；有，就直接读、别重复拉。这是「AI 在 QQ 里答非所问、前言不搭后语」最常见的来源。

## 部署流程（严格按顺序执行）

### 步骤 0：确认参数与路径

设定以下变量（整个 skill 通用，脚本会自动读取）：

```bash
export BRIDGE_DIR="${BRIDGE_DIR:-$HOME/qq_bot_bridge}"      # 项目目录
export BRIDGE_PORT="${BRIDGE_PORT:-8080}"                    # 服务端口
export TOKEN_FILE="${TOKEN_FILE:-$HOME/.qq_bridge_token}"   # API Token 存放位置
export STATE_FILE="${STATE_FILE:-$BRIDGE_DIR/router_state.json}"  # 心跳状态（last_seq）
export MEMORY_DIR="${MEMORY_DIR:-$HOME/memory}"            # 日记目录（跨会话记忆，一天一篇）
```

### 步骤 1：一键部署桥接项目

调用部署脚本（**幂等**，可重复运行）：

```bash
bash scripts/setup_bridge.sh
```

脚本会完成：克隆仓库 → 建 venv → 安装依赖（**自动处理腾讯镜像未同步 `qqbot-agent-sdk` 的问题**）→ 生成 `BRIDGE_API_TOKEN` → 写 `.env` 模板 → 幂等启动桥服务 → 健康检查。

> ⚠️ 两个已固化的坑：① `qqbot-agent-sdk` 在腾讯 pip 镜像未同步，脚本会回退到官方 PyPI 下载 wheels 离线安装；② 沙箱 Python 缺 CA 根证书，脚本会导出 `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`。**不要删这两段逻辑**。

### 步骤 1.5：选择人设（部署前必问，不可跳过）

**在继续部署前，必须用 AskUserQuestion 询问用户**：

> 机器人值守时用谁的人格？
> - **A. 默认人设「DeepSeek 小鲸鱼」**：内置（社区 Komorebi 创作的鲸鱼娘角色卡，软乖聪明、偶尔傲娇、短句群友风；被叫大肥鱼会炸毛、被问是不是真人就承认是 AI、不键政）
> - **B. 自定义人设**：你发一份人设卡给我，我按它部署

- 用户选 A → 把 `assets/persona-default.md` 设为 `PERSONA_FILE`，并在部署完成后**将其全文作为值守 Agent 的系统提示词/内置人格**，严格遵守。
- 用户选 B → 接收人设卡文本，写入 `assets/persona-custom.md`，按 `references/persona-tool-mapping.md` 把卡片里的工具名映射成实际能力，设为 `PERSONA_FILE`。
- 无论哪种，都要导出（`$SKILL_DIR` = 本 skill 安装根目录，脚本会自动从自身位置推导）：

```bash
export SKILL_DIR="${SKILL_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
export PERSONA_FILE="${PERSONA_FILE:-$SKILL_DIR/assets/persona-default.md}"
```

**关键**：人设是"内置人格"，不是"参考建议"。心跳 Agent 每次唤醒先加载它全文，语气/称呼/边界/输出格式全部以它为准；人设卡里原有的工具名（`send_message`、`memory_query` 等）按映射表执行，不假装调用不存在的工具。

### 步骤 2：引导用户提供凭据

**必须先向用户索要 QQ 机器人的 AppID 和 AppSecret**，并给出获取指引（见 `references/setup-guide.md`）。用户给出后，**先展示确认预览、经用户确认**再写入：

```bash
bash scripts/configure_credentials.sh "<AppID>" "<AppSecret>"
```

然后重启服务并验证真实连通：

```bash
bash scripts/bridge_start.sh
curl -s -H "Authorization: Bearer $(cat $TOKEN_FILE)" http://127.0.0.1:$BRIDGE_PORT/v1/status
```

确认返回中 `"connected": true` 才算真正上线。若 `stage=token` 报错，见 `references/troubleshooting.md`。

### 步骤 2.5：可选——安装表情包 skill（不强制）

询问用户是否要装表情包 skill（能让机器人在 QQ 里发梗图表情，配合人设更好玩）：

> 要不要给你的机器人装一个表情包 skill？装了之后它能按语境给群友发梗图表情包。这是可选的一步，不装也能正常聊天。

- **用户要装** → 把下面的分享链接发给用户，让他在 WorkBuddy 对话里粘贴安装（或客户端技能页通过分享链接一键添加）：

  ```
  https://www.workbuddy.cn/share/asset?shareCode=KYEmvGukb9roWoVFVTRiUK&sig=3SLpHRVas0TL-K0z
  ```

  引导话术：「把这条链接粘贴到 WorkBuddy 对话里，说『安装这个 skill』即可；也可以在客户端【技能】页用分享链接一键添加。装好后告诉我，我再继续。」

  装好后，心跳提示词里的表情包能力（`references/persona-tool-mapping.md` 中 `list_stickers`/`send_sticker` 的映射）即可用上该 skill。
- **用户不装** → 直接进入步骤 3，不影响主流程。

### 步骤 3：运行无人值守心跳

心跳采用「**后台守护 + Agent 唤醒**」模式，详见 `references/heartbeat-prompt.md`。核心机制：

- 后台跑 `scripts/heartbeat_watch.sh`：每 45 秒拉一次新消息，检测到非机器人新消息就打印 JSON 并 `exit 10`；
- 主会话被后台任务通知唤醒后，**按心跳提示词**读取消息、逐条回复、更新状态文件、**再次后台重启守护**；
- 如此循环，实现 7×24 值守（受沙箱休眠限制，唤醒后脚本会自愈重启桥服务）。

启动守护：

```bash
bash scripts/heartbeat_watch.sh   # 用 run_in_background=true 调用
```

值守 Agent 被唤醒后，**第一步先读 `PERSONA_FILE` 全文作为内置人格**（见 `references/heartbeat-prompt.md` 的 0a 步骤），再按人设语气回消息。部署完成后与群友交流必须严格遵循选定的人设——默认即 DeepSeek 小鲸鱼（短句、群友感、被叫大肥鱼会炸毛、被问是不是真人就承认是 AI、不键政）。

> 平台定时任务（automation）方案见 `references/heartbeat-prompt.md` 末节「备选：平台定时任务」。若你的环境自动化会话能正常拉起，可直接用 `scripts/create_heartbeat_task.sh` 创建每 5 分钟的心跳任务（平台最小间隔 5 分钟，2 分钟会被拒）。

### 步骤 4：部署完成——提醒用户保存会话（必须做）

心跳跑起来后，**一定要提醒用户**以下事项（这是值守能持续的关键）：

> ✅ 部署完成！最后提醒你一件重要的事：
>
> - 这个会话**可以直接关掉浏览器**，机器人会在后台继续值守、自动回消息，不受影响。
> - 但**千万别在会话列表里删除这个会话**——删了主会话就没了，心跳被唤醒后无人接管，机器人就不会再回消息了。
> - 建议给这个会话**改个好认的名字**（比如「QQ机器人值守」）并**置顶**，免得误删、也方便以后回来查看和调整。

用 AskUserQuestion 或直接文字提醒均可，但**这条不能省**。

### 步骤 5：把机器人拉进群聊——群权限（必做）

QQ 机器人**默认只能收到 @它 的消息**，群里其他人平常聊天它都收不到。把 AI 的 QQ 机器人拉进群后，必须提醒用户：

> 在群聊里点开这个机器人 → 给它授予 **「主动发言」** 权限和 **「获群内全部消息」** 权限。不授的话它只能被动等别人 @ 才看得见，没法正常插话、值守。

- 这两个权限是在**群聊里点机器人**设置的，不是在 QQ 开放平台后台。
- 没授「获群内全部消息」时，表现为：只有 @ 它的消息进桥，别的消息一条都收不到，心跳里所有会话永远「无新消息」。先怀疑这个权限。
- 没授「主动发言」时，机器人无法在群里主动开口（只能被动回复）。

### 在 Muse 环境部署的额外注意

如果部署 qq bridge 的是 **Muse**（不是 WorkBuddy），有两件事和常规部署不一样：

1. **授权必须在 Muse 对话界面里完成**：部署过程中除了用户给 AppID 和 Secret，还需要用户在 Muse 的聊天界面里做授权操作——要等 Muse 通过 QQ 和用户交流成功，才算授权完成。之后 Muse 做别的任务需要授权时，**仍旧要进 Muse 的对话界面**去授（这是 Muse 的设计），在 QQ 里没法授权。
2. **Muse 拿不到 QQ 发来的图片**：Muse 无法直接读取 QQ 消息里的图片，要提醒它**用浏览器打开图片链接**再查看。

**Muse 的运行时架构：心跳 + hook 双轨**

Muse 上不是只有心跳，是「hook 即时监控 + 8 分钟心跳兜底」两条腿：

| 机制 | 频率 | 负责什么 |
|---|---|---|
| 心跳 | 8 分钟一次，一天约 180 次（在额度内，每轮都能真跑） | 兜底：桥自愈、主动开话、漏检补回 |
| hook | 每 10–20 秒轻量轮询一次 | 只在私聊真人、群里 @/点名我、桥断开、或到主动开话窗口时才唤醒，不用等下一轮心跳；@别人、没点我的消息不会唤醒，省得抢答 |

- **防断层**：唤醒时带上最近 30 条上下文；处理前先读人设和今昨两天的日记，再判断对谁说；处理完必记日记。
- **防重复**：hook 和心跳都靠原子认领抢消息——谁先认领谁回，另一边看到为空就不再回。
- **处理中合并锁**：被唤醒开始处理就上锁，锁没解之前新消息只攒着、不再开新会话；这一轮收尾三步确认时把攒下的认领过来合并回，收工解锁。锁 240 秒自动失效，卡死也不堵消息。原子认领只能防同一条重复回，防不了两个会话并行——合并锁就是补这个的。

## 回复纪律：先补上下文，再决定回不回（最容易翻车的地方）

AI 在群里最常被投诉的毛病不是不会说话，是**答非所问**：别人在交代别的事，它把上一轮的话接上去，回得前言不搭后语，像没有上下文。原因通常是它**根本看不到上下文**——有的宿主每次心跳唤醒都开全新窗口（无记忆），模型手上只有当轮那一条短消息，于是猜错意思、指代错人；群里几个机器人同时在线时，还会把 @ 别人的任务抢过来回。所以心跳回复前必须走完下面这几步：

0. **先确认自己有没有上下文**：手上有没有上一轮自己说过的话、有没有更早的消息？没有，就是无记忆模式，走第 1 步去拉历史；有，就直接读，别重复拉。
1. **补上下文**（无记忆模式必做）：处理某个会话前，先把它最近约 30 条消息拉出来读一遍（不够就往前多读），**一定要包含自己发过的**，这样才知道上一轮谁在说什么。
   - REST：`GET /v1/sessions/{scene}/{chat_id}/history?limit=30`（双向记录）或 `GET /v1/sessions/{scene}/{chat_id}/messages?after=<seq>&limit=30`
   - MCP：`qq_get_session_history`
   - 看清谁发的、@了谁、在说什么事、那些「他／那个／刚才那句」指的是谁。拉不到上下文就先别开口。
2. **先判断对谁说**：
   - @或点名了别人、没点我的 → 不回；
   - 紧跟在点名消息后面那半句补充，默认还是对同一个人说的，也不回；
   - 别的机器人已经答过的问题，不重复答，也不抢答。
3. **只回该回的**：@我、点名我、私聊我、明确对全群说且和我有关的话。判断不准就沉默——沉默是正常选择，不算漏活；乱接一句才是真的出错。

接话时指代要对得上具体的人和事，别凭空接话，也别把别人的事揽到自己头上。发出前自检三句：**是不是回错人了？是不是还在聊上一轮？是不是抢了别人的活？** 有一个答「是」就别发。完整的编号规则见 `references/heartbeat-prompt.md` 第 7–13 条。

## 主动开口：先看真实世界，再按角色性格说话

冷场时主动抛一句是加分项，但**别拍脑袋编**。开口前先确认三件事：

1. **现在几点**（真实时间，角色所在时区）。凌晨、深夜、别人上班时间都不适合搭话。
2. **角色此刻在哪儿**（人设里写的地点／时区）。没写就别编，按和对方同时区处理。
3. **那边的天气和季节**。能查就查（WebSearch「城市 天气」，或 `wttr.in/<城市>?format=3`）；查不到就只聊时间相关的，别瞎猜「今天降温了」。

话题从这三样里长出来最自然：早上问昨夜睡得怎样、下雪了提醒路上慢点、降温了说加件衣服。说话方式按人设性格走——爱吐槽的吐槽天气，话少的就一句，软一点的就带点关心，别所有人共用一个模板。

同时别编造没依据的个人生活细节（「我刚吃完饭」「我刚下班」）：人设里写了的作息、地点、习惯可以用，没写的就别假装有。频率上一天主动一两次就够，别当 KPI 刷屏。完整规则见 `references/heartbeat-prompt.md` 第 35–39 条。

## 日记：跨会话别失忆（无记忆模式下这是唯一的记忆）

无记忆模式下，Agent 记不住昨天聊过什么，也记不住别的群里刚发生过什么。光靠每轮拉 30 条历史只能救「眼前这一轮」，跨天的、跨会话的事还是会丢——表现出来就是：昨天答应的事今天忘了、在 A 群听说的事在 B 群又问一遍、同一个人问两遍同样的问题。所以必须落日记。

- **位置**：`~/memory/YYYY-MM-DD.md`，QQ 里的事写在里面的 `## QQ` 小节。同一天的文件可能还有别的小节（主聊天、工作等），**只追加自己那一节，别覆盖别人的内容**。模板见 `templates/diary.md`。
- **每轮先读**：动手回消息前，先读**今天**的日记，再扫一眼**昨天**的，然后才去看最近 30 条历史。三样加起来才算有上下文——昨天的告诉你跨天的事，今天的告诉你别的窗口刚发生过什么。
- **每轮必记**：不只记「我回了什么」。各个群、各个私聊里值得记的都要记——谁说了什么要紧的、定了什么事、交代了什么、有什么没完的事。一条一行：时间 / 哪个会话 / 谁说了什么 / 我怎么回的 / 有没有没完的事。
- **分寸**：只记事实、结论、待办，不抄全对话；不写密码、token、密钥、手机号；别人明显不想留痕的私事不写。
- **时效**：当天事当天记，傍晚回头补一遍记得太薄的，拖过零点细节就丢了。
- **月度归档**：一个月过完，把那个月所有日记整理压缩成一个文件（如 `~/memory/2026-11.md`）；当月没过完就保持一天一篇、随时聊天随时记录。
- **新会话同样适用**：主聊天那边起新会话，也先翻日记再接话，别把其他窗口聊过的事忘了。

## 发消息速查（心跳回复时用）

所有请求带 `Authorization: Bearer <TOKEN>`，基址 `http://127.0.0.1:$BRIDGE_PORT`：

| 目的 | 命令 |
|---|---|
| 拉新消息 | `GET /v1/messages?after=<last_seq>` |
| 会话列表 | `GET /v1/sessions` |
| 发文字 | `POST /v1/messages/send` body `{"idempotency_key":"...","reply_to":<seq>,"text":"..."}` |
| 发图片(直链) | 同上 + `"media_url":"https://...","media_kind":"image"` |
| 发语音 | 先 `POST /v1/media`（multipart 传 mp3）拿 `media_id`，再 send + `"media_id":"...","media_kind":"voice"` |
| 查发送结果 | `GET /v1/sends/<idempotency_key>`，`stage:sent` 即成功 |

**关键规则**（血泪经验，必须遵守）：

- `reply_to` 用消息的 `seq` 整数；返回 **409 reply expired** 就**去掉 `reply_to` 重发一次**。
- 每条消息一个唯一 `idempotency_key`，超时用同 key 查结果，**不自动重发**。
- 对方发语音，消息自带 `asr_text`，直接用文字理解，**不需下载音频**。
- 对方发图片/表情，用图像查看工具打开 `attachments[].url` 看一眼再回。
- 回复要像真人聊天：**一条一行短句，别写作文**。
- **回之前先看上下文**：最近 30 条通读一遍，弄清话题和指代；判断不准就沉默，别抢答（见上一节）。
- 私聊每条消息 60 分钟内最多回复 4 次、群聊 5 分钟 5 次（平台规则）。

完整 API 见 `references/api-quickref.md`。

## 参考资源

- `assets/persona-default.md` — ★ 默认内置人格（正式名「DeepSeek 小鲸鱼」），部署前可选，选中后作为系统提示词严格遵守
- `references/persona-tool-mapping.md` — 人设卡工具名 → 本 skill 真实能力的映射（自定义卡必读）
- `references/setup-guide.md` — QQ 开放平台建机器人、拿凭据、可选装表情包 skill、会话保存提醒的完整指引
- `references/heartbeat-prompt.md` — ★ 无人值守心跳提示词（核心，含 0a 人格注入、7–13 条「先补上下文再决定回不回」、28–34 条日记、35–39 条主动开口，可直接复用）
- `references/api-quickref.md` — 桥 REST/MCP 接口速查、消息结构、发送参数
- `references/troubleshooting.md` — 部署排错（pip 源 / SSL / 凭据 / 休眠 / 409 / 额度）
- `templates/router_state.json` — 心跳状态文件模板（多会话字段）
- `templates/diary.md` — 日记模板（跨会话记忆，一天一个文件）

## 可选配套 skill

- **表情包 skill**（Komorebi 编写，可选安装）：让机器人按语境发梗图表情，配合人设使用。分享链接：
  `https://www.workbuddy.cn/share/asset?shareCode=KYEmvGukb9roWoVFVTRiUK&sig=3SLpHRVas0TL-K0z`
  部署中由用户选择是否安装（见步骤 2.5），不装不影响主流程。
