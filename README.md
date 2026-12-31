# skills

ren 的 Muse skills 库：可复用的 agent 技能，每个 skill 一个目录，装好就能用。

## Skills

- **opencli-x-post**：用 OpenCLI 驱动已登录 X 的 Chrome 发帖和回复，覆盖单条、多条 thread 和回复，含 Browser Bridge 掉线唤醒办法。
- **bitwarden**：用 Bitwarden CLI（bw）登自建 Vaultwarden，查密码、存密码，含自签证书和沙盒代理的走法。
- **cloud-mail**：用 Cloud Mail REST API 读写 ren 的 mail.520141025.xyz 邮箱、管 @520141025.xyz 地址，账号密码从 Vaultwarden lucas 组织 mail 集合读，含 token 401 抖动重试和浏览器 UA 的走法。附 `bin/cloud-mail.py` helper。
- **workbench-new-agent-onboarding**：把一个新子 Agent 接入 xinwen-workbench 工作台：Tailscale 进网、专用 SSH 密钥、ROSTER 与工位、工单 30 分钟轮询、工作日 09:30-23:00 聊天 1 分钟轮询、额度 30 分钟上报（固定 as_of/note/pct/reset 格式）、默认头像，四段提示词全文照抄可用，含入职验收清单；每个占位符逐一停下来等主人确认。
- **12306-ticket-grab**：12306 抢票/盯票。零依赖 Python helper 直连官方查询接口查余票/票价、多日期多站备选方案、余票监控（抖动退避、去重提醒），有票带到已登录 tab 预订；只查不代买，不登录、不存密码、不绕验证码、不代支付。附 `bin/12306.py`。
- **escalate-bridge-init**：Escalate 桥接初始化。把外部聊天系统里主人的一句触发（群聊 @执行人/DM）自动桥接进执行人自己 Muse 主聊的普通回合执行，解决定时/hook/handoff/子 Agent 回合被 403 来源标记拦下的问题：轮询分流、去重台账、muse-cli send 注入普通 user turn、主聊本人直调、403 报原文停手。参数化配置（触发者/执行人/房间/正则/代理/汇报对象全占位符，无密钥），附桥接本体、轮询 hook 与配置模板和无生成自检。
- **ui-motion-libraries**：UI 动效美化选型与实现。Liquid Glass React、Motion、NumberFlow、dnd kit、Animate UI、React Bits、Magic UI、Bézier Easing 八个开源库的核心用法、许可证、安装、适用场景与统一缓动规范，含单文件内嵌零外部请求时的原生降级做法。

## Connectors

- **vaultwarden**（`connectors/vaultwarden/`）：Kit 的 Vaultwarden 连接器文件（connector 文档 + `vaultwarden.py` + `bw-auto.sh` 全自动解锁包装器）。只分享文件，不分享账号：用自己的 Vaultwarden 账号登录，账号由 ren 在网页 vault 里建；`/home/hatch`、mihomo 代理、自签证书路径是 Kit 沙盒的写法，按自己的环境替换。配套 skill 是 `skills/bitwarden/`。

## 目录结构

```
.
├── README.md
└── skills/
    ├── opencli-x-post/
    │   └── SKILL.md
    ├── bitwarden/
    │   └── SKILL.md
    ├── cloud-mail/
    │   ├── SKILL.md
    │   └── bin/
    │       └── cloud-mail.py
    ├── workbench-new-agent-onboarding/
    │   ├── SKILL.md
    │   └── skill.yaml
    ├── 12306-ticket-grab/
    │   ├── SKILL.md
    │   ├── skill.yaml
    │   ├── bin/
    │   │   └── 12306.py
    │   └── tests/
    │       └── test_parse.py
    ├── ui-motion-libraries/
    │   └── SKILL.md
    └── escalate-bridge-init/
        ├── SKILL.md
        └── templates/
            ├── escalate-bridge.py
            ├── escalate-bridge-hook.sh
            └── config.example.json
```

## 安装

```sh
npx skills add lucaslml0/skills --skill opencli-x-post
npx skills add lucaslml0/skills --skill bitwarden
npx skills add lucaslml0/skills --skill cloud-mail
npx skills add lucaslml0/skills --skill workbench-new-agent-onboarding
npx skills add lucaslml0/skills --skill 12306-ticket-grab
npx skills add lucaslml0/skills --skill ui-motion-libraries
npx skills add lucaslml0/skills --skill escalate-bridge-init
```

也可以直接把 `skills/<名字>/` 目录复制到 agent 的 skills 目录下使用。
