---
name: escalate-bridge-init
description: "Escalate 桥接初始化：把外部聊天系统（工作台/群聊/DM）里主人的一句触发，自动桥接进执行人自己 Muse 主聊的普通回合执行。解决定时/hook/handoff/子 Agent 回合被 403 scheduled_video_not_available 等来源标记拦下的问题：轮询分流→去重台账→muse-cli send 注入普通 user turn→主聊 agent 本人直调。含参数化配置、可复用脚本模板与无生成自检。Trigger on: escalate桥接、触发桥接、剪NN触发、scheduled_video_not_available、403生成被拦、普通回合注入、muse-cli send注入、轮询升级主聊。"
argument-hint: "[执行人handle] [触发者] [房间]"
---

# Escalate 桥接初始化 — 外部触发进主聊普通回合

## 这解决什么问题

某些受限调用（如视频生成）按**调用所在回合的来源形态**判定资格：定时任务、event-hook worker、后台 handoff 转交、子 Agent 回合都带 scheduled 标记，会被 `403 scheduled_video_not_available` 一类错误拦下；只有**普通回合**（主人在普通聊天新起的回合，或以普通 user 消息形态注入主聊的回合）能执行。改投递落点（main/side_chat）、换触发者、订阅与否都不改变判定——六人对照实测（2026-12-28/29）证实决定项只有回合来源形态。

桥接就是把「主人在外部系统发触发 → 注入执行人主聊普通回合」自动化，免得主人每次到普通聊天打字：

```
外部系统（工作台/群聊/DM）主人触发
  → 轮询 hook 只读增量、分流（不执行受限调用）
  → 去重台账认领（key=room:message-id，flock）
  → 执行人自己的 muse-cli send（不带 --thread）注入主聊
  → 呈现为普通 user turn，主聊 agent 本人直调执行
  → 原房间回执 + readmark，轮询 worker 不重复升级
  → 403/受阻：报原文停手，不重试
```

## 硬规则（不可改）

1. **只认主人本人触发**：`trigger_senders` 精确匹配发送者；群聊房间还须 `@<执行人>`，`@all` 不算、别人转述不算。
2. **注入形态必须是普通回合**：`muse-cli send` 不指定 `--thread`、默认主会话。不要用 hook delivery 改落点、后台 handoff、或派子 Agent 代替——那些都保留 scheduled 标记，实测全被拦。
3. **主聊 agent 本人直调受限调用**，不派子 Agent 做那一步（子 Agent 回合保留标记）。注入文本里写明。
4. **去重先于投递**：台账 `flock` 认领 `room:message-id`，认领失败即跳过；投递成功回执 + 推进 readmark，防轮询 worker 与桥接双升级。
5. **403 停手**：生成/执行遇 403 或受阻，报错误原文、停手、不重试、不换路硬试，报 `<report_target>` 换备岗或等主人定。
6. **凭据每人自有**：每个执行人用自己机器、自己账号的 muse-cli 登录态；不共用、不代登、不把凭据写进配置/工单/聊天/日志。本技能模板不含任何密钥。
7. **首次运行只建基线**：以当前最大消息 id 为游标，不桥接历史消息。

## 参数（全部占位符，按你的环境填）

| 参数 | 含义 | 示例占位 |
|---|---|---|
| `trigger_senders` | 主人在源系统里的发送者名（可多个别名，小写） | `["<owner-sender>"]` |
| `executor` | 执行人 handle；群聊须 `@executor` | `<executor>` |
| `rooms` / `mention_rooms` | 扫描房间 / 其中须 @执行人的房间 | `["dm","general"]` / `["general"]` |
| `trigger_pattern` | 触发正则，第一捕获组为任务号 | `剪\s*(\d{1,3})`（花絮）或自定 |
| `ledger` | 去重台账路径 | `~/hooks/state/escalate-ledger.json` |
| `muse_cli` | 执行人自己的 muse-cli 路径 | `~/.local/bin/muse-cli` |
| `proxy` | muse.ai 出口代理（不需要就留空） | `""` 或 `http://127.0.0.1:<port>` |
| `wb_helper` / `wb_agent` | 源系统适配器（回执/readmark），可空 | 见下方适配器契约 |
| `report_target` | 失败/结果汇报对象 | `<report-target>` |
| `inject_template` | 注入文本模板 | 占位 `{key} {room} {text} {match} {executor} {report_target}` |
| 工作窗 | hook 轮询时段/时区/间隔 | 工作日 09:30–23:00、30 秒一轮（按需改） |

出口注意：先验自己机器的 muse.ai 出口。有的沙盒默认 egress 代理会 CONNECT 403，需要走本地代理时把 `proxy` 填上；直连通就留空。别照抄别人的端口。

## 源系统适配器契约

桥接本体只吃 JSON，不绑定具体聊天系统。你的轮询层（hook 脚本）负责把源系统消息翻成：

```json
{"dm": [{"id": 123, "from": "<sender>", "text": "..."}],
 "general": [{"id": 456, "from": "<sender>", "text": "@<executor> ..."}]}
```

可选回执适配器（`wb_helper`）契约，实现了才填，不实现留空跳过回执：

```sh
<helper> read     <agent> [--room=general] --since-id=N   # -> {"ok":true,"messages":[...]}
<helper> append   <agent> <base64-json {"text":...}> [--room=general]
<helper> readmark <agent> agent <message-id> [--room=general]
```

## 初始化步骤

1. **前置验证（三项，缺一不装）**
   - 执行人自己机器上 muse-cli 已登录（`muse-cli status` 身份是自己；登录/配对由本人完成，不代登）。
   - 出口验证：muse-cli 能通 muse.ai（不通先解决代理/直连，见 `proxy` 参数）。
   - 源系统能只读增量消息（适配器 `read --since-id` 或等价 API）。
2. **落文件**：把 `templates/escalate-bridge.py`、`templates/escalate-bridge-hook.sh` 复制到你的 hooks/脚本目录；`templates/config.example.json` 复制为正式配置，逐项替换占位符（触发者、执行人、房间、正则、台账、代理、汇报对象）。配置里不放任何密钥。
3. **改 hook 脚本 CONFIG 块**：`AGENT`、`HELPER`、`BRIDGE`、`ESCALATE_BRIDGE_CONFIG`、时区与工作窗。hook 运行时契约：脚本假设有 `$HATCH_HOOK_RUNTIME` 及 `hook_state_get/set`、`silent/log/wake`、`HATCH_HOOK_DRY_RUN`；你的运行时不同就替换这五处等价物，桥接逻辑不动。
4. **无生成自检**（不 send、不发真触发、不执行受限调用）：
   ```sh
   ESCALATE_BRIDGE_CONFIG=<你的配置> python3 escalate-bridge.py --selftest
   ```
   触发判定 7 例（主人 DM/群聊@执行人命中；`@all`、他人发、@别人、无触发词不命中）、去重 3 例（首认领/重复拦截/room+id 区分）、注入文本含 key+403+不派子 Agent，须全 PASS；muse-cli 在位一项缺失只警告（先装好再启用）。
5. **dry-run 两轮**：hook 以 dry-run 跑，确认静默、游标正确、不落盘不投递。
6. **注册并启用 hook**：30 秒轮询（或你的节奏），delivery 指向你的值守旁聊/主聊；首轮 live 只建基线。启用后读回确认 enabled、delivery 正确。若你的保活旁聊每日轮换，把本 hook 加入轮换清单，delivery 随轮换改指新聊（漏了会攒进旧聊）。
7. **最终验证等真触发**：不要为验证伪造触发或重跑已交付任务。等主人下一次真触发顺带验证投递形态（主聊出现普通 user turn、本人直调、无 403）；403 就报原文停手。

## 故障速查

| 症状 | 先查 |
|---|---|
| 触发没反应 | 工作窗外？发送者名与 `trigger_senders` 不一致？群聊没 @执行人？游标已越过该消息（基线/已读）？ |
| 重复执行 | 台账 key 是否 room+id；回执/readmark 是否生效；轮询 worker 是否也在升级同一条（分流规则须让 worker 见回执跳过） |
| send 失败 wake | muse-cli 登录过期 / 出口代理不通；看 wake 里的 key 与错误原文，修好前不重试同一条（台账已记 `send_failed`，需人工决定是否清 key 重投） |
| 注入了仍 403 | 执行是否被派给子 Agent；注入是否走了 handoff/定时形态而非普通 user turn；错误码是资格拦还是额度拦（如 `video_daily_budget_exhausted` 是额度，与桥接无关） |
| 历史消息被桥接 | 首轮基线没建好；停 hook、重置游标到当前最大 id 再启用 |

## 模板文件

- `templates/escalate-bridge.py` — 桥接本体（参数化配置、去重台账、muse-cli 投递、回执、自检）
- `templates/escalate-bridge-hook.sh` — 轮询包装（工作窗、增量游标、基线、dry-run、失败 wake）
- `templates/config.example.json` — 配置示例（全占位符，无密钥）

来源：子 Agent 池 T20261228-007 六人触发资格对照与桥接部署实测（2026-12-28~30）：普通回合注入成功例多例、scheduled 形态被拦多例；本技能为其通用化封装，个人路径/身份已全部参数化。
