#!/usr/bin/env python3
"""escalate-bridge.py — generic escalate bridge template.

Reads {"<room>": [messages...]} on stdin, detects owner triggers,
dedupes via a flock-claimed ledger (key = room:message-id), and injects
each trigger into the executor's own main chat as an ordinary user turn
via `muse-cli send` (no --thread). Prints
{"sent": [...], "failed": [...], "skipped_dup": [...]} on stdout.

All identity/paths come from a JSON config file (env
ESCALATE_BRIDGE_CONFIG) or ESCALATE_* env vars. No credentials here:
muse-cli uses the executor's own local login. See
templates/config.example.json and SKILL.md.

--selftest: no-send checks (trigger rules, dedupe, inject text).
"""
import base64
import fcntl
import json
import os
import re
import subprocess
import sys
import time

DEFAULTS = {
    # Who may trigger: exact sender names in the source system (lowercase).
    "trigger_senders": ["<owner-sender>"],
    # Executor handle; group rooms require "@<executor>" in the text.
    "executor": "<executor>",
    # Rooms to scan. Rooms in "mention_rooms" require the @executor mention;
    # other rooms (e.g. DM) accept the trigger directly.
    "rooms": ["dm", "general"],
    "mention_rooms": ["general"],
    # Trigger pattern; first capture group (if any) is the task number.
    "trigger_pattern": r"剪\s*(\d{1,3})",
    # Dedupe ledger path (created on first use).
    "ledger": "~/hooks/state/escalate-ledger.json",
    # Executor's own muse-cli binary.
    "muse_cli": "~/.local/bin/muse-cli",
    # Optional proxy for muse.ai traffic, e.g. "http://127.0.0.1:<port>".
    # Empty = inherit environment. Set only if your egress requires it.
    "proxy": "",
    # Optional source-system adapter helper for ack/readmark. Leave empty to
    # skip ack. Contract: `<helper> append <agent> <base64-json> [--room=R]`
    # and `<helper> readmark <agent> agent <id> [--room=R]`.
    "wb_helper": "",
    "wb_agent": "",
    # Where failures/results get reported (named in the injected text).
    "report_target": "<report-target>",
    # Injected message template. Placeholders: {key} {room} {text} {match}
    # {executor} {report_target}. Keep the three hard rules: main agent
    # executes directly, no subagent for the restricted call, 403 = report
    # verbatim and stop, no retry.
    "inject_template": (
        "[轮询升级 key={key}] 主人在{room}说：{text}\n"
        "这是任务 {match} 的触发，经 escalate 桥接投进主聊普通回合。"
        "请主聊 agent 本人直调执行（不派子 Agent 做受限调用）；"
        "403 或受阻报原文停手不重试，向 {report_target} 说明。"
        "完成后回报结果。"
    ),
    "ack_template": "任务 {match} 已桥接主聊普通回合执行（key={key}），完成后回报。",
}


def load_config():
    cfg = dict(DEFAULTS)
    path = os.environ.get("ESCALATE_BRIDGE_CONFIG", "")
    if path:
        with open(os.path.expanduser(path)) as f:
            cfg.update(json.load(f))
    # Env overrides for the common knobs.
    env_map = {
        "ESCALATE_LEDGER": "ledger",
        "ESCALATE_MUSE_CLI": "muse_cli",
        "ESCALATE_PROXY": "proxy",
        "ESCALATE_EXECUTOR": "executor",
        "ESCALATE_WB_HELPER": "wb_helper",
        "ESCALATE_WB_AGENT": "wb_agent",
    }
    for env, key in env_map.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    if os.environ.get("ESCALATE_TRIGGER_SENDERS"):
        cfg["trigger_senders"] = [
            s.strip().lower()
            for s in os.environ["ESCALATE_TRIGGER_SENDERS"].split(",")
            if s.strip()
        ]
    cfg["trigger_senders"] = [s.lower() for s in cfg["trigger_senders"]]
    cfg["_re"] = re.compile(cfg["trigger_pattern"])
    return cfg


CFG = load_config()


def is_trigger(room, m, cfg=CFG):
    if room not in cfg["rooms"]:
        return False
    if str(m.get("from") or "").lower() not in cfg["trigger_senders"]:
        return False
    text = m.get("text") or ""
    if not cfg["_re"].search(text):
        return False
    if room in cfg["mention_rooms"]:
        if ("@" + cfg["executor"]).lower() not in text.lower():
            return False
    return True


def _ledger_rw(fn, ledger_path):
    ledger_path = os.path.expanduser(ledger_path)
    os.makedirs(os.path.dirname(ledger_path) or ".", exist_ok=True)
    with open(ledger_path + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(ledger_path) as f:
                ledger = json.load(f)
        except Exception:
            ledger = {}
        result = fn(ledger)
        tmp = ledger_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(ledger, f, ensure_ascii=False)
        os.replace(tmp, ledger_path)
        return result


def claim(key, ledger_path=None):
    ledger_path = ledger_path or CFG["ledger"]

    def fn(ledger):
        if key in ledger:
            return False
        ledger[key] = {"ts": int(time.time()), "status": "claimed"}
        return True

    return _ledger_rw(fn, ledger_path)


def mark(key, status, ledger_path=None):
    ledger_path = ledger_path or CFG["ledger"]

    def fn(ledger):
        if key in ledger:
            ledger[key]["status"] = status
            ledger[key]["done_ts"] = int(time.time())

    _ledger_rw(fn, ledger_path)


def _match(text, cfg=CFG):
    m = cfg["_re"].search(text or "")
    if not m:
        return ""
    return m.group(1) if m.groups() else m.group(0)


def inject_text(room, m, key, cfg=CFG):
    return cfg["inject_template"].format(
        key=key,
        room=room,
        text=(m.get("text") or "").strip(),
        match=_match(m.get("text"), cfg),
        executor=cfg["executor"],
        report_target=cfg["report_target"],
    )


def send(room, m, key, cfg=CFG):
    env = dict(os.environ)
    if cfg.get("proxy"):
        for k in ("http_proxy", "https_proxy", "all_proxy",
                  "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            env[k] = cfg["proxy"]
        env.pop("NODE_USE_ENV_PROXY", None)
    cli = os.path.expanduser(cfg["muse_cli"])
    # No --thread: lands in the default main session as an ordinary
    # user turn. That ordinary-turn form is the whole point; do not
    # route through a scheduled/hook/handoff path instead.
    p = subprocess.run(
        [cli, "send", "--wait", "0", inject_text(room, m, key, cfg)],
        capture_output=True, text=True, timeout=90, env=env)
    if p.returncode != 0:
        raise RuntimeError("muse-cli send rc=%d: %s"
                           % (p.returncode, (p.stderr or p.stdout)[:300]))


def ack(room, m, key, cfg=CFG):
    """Optional: ack in the source room + advance readmark so the polling
    worker does not re-escalate. Failures never block delivery."""
    if not cfg.get("wb_helper") or not cfg.get("wb_agent"):
        return
    helper = os.path.expanduser(cfg["wb_helper"])
    agent = cfg["wb_agent"]
    text = cfg["ack_template"].format(
        key=key, room=room, match=_match(m.get("text"), cfg),
        executor=cfg["executor"], report_target=cfg["report_target"])
    if room in cfg["mention_rooms"]:
        text = "@%s %s" % (cfg["trigger_senders"][0], text)
    payload = base64.b64encode(
        json.dumps({"text": text}, ensure_ascii=False).encode()).decode()
    for verb_args in (["append", agent, payload],
                      ["readmark", agent, "agent", str(m.get("id"))]):
        args = ["python3", helper] + verb_args
        if room != cfg["rooms"][0]:
            args.append("--room=" + room)
        subprocess.run(args, capture_output=True, text=True, timeout=30)


def main():
    data = json.load(sys.stdin)
    sent, failed, dup = [], [], []
    for room in CFG["rooms"]:
        for m in data.get(room) or []:
            if not is_trigger(room, m):
                continue
            key = "%s:%s" % (room, m.get("id"))
            if not claim(key):
                dup.append(key)
                continue
            try:
                send(room, m, key)
                mark(key, "sent")
                sent.append(key)
                try:
                    ack(room, m, key)
                except Exception:
                    pass
            except Exception as e:
                mark(key, "send_failed")
                failed.append({"key": key, "error": str(e)[:300]})
    print(json.dumps({"sent": sent, "failed": failed, "skipped_dup": dup},
                      ensure_ascii=False))


def selftest():
    import tempfile
    cfg = dict(CFG)
    cfg["trigger_senders"] = ["owner"]
    cfg["executor"] = "exec1"
    checks = []
    cases = [
        ("dm", {"id": 1, "from": "owner", "text": "剪74"}, True),
        ("general", {"id": 2, "from": "owner", "text": "@exec1 剪74"}, True),
        ("general", {"id": 3, "from": "owner", "text": "@all 剪74"}, False),
        ("general", {"id": 4, "from": "other", "text": "@exec1 剪74"}, False),
        ("dm", {"id": 5, "from": "owner", "text": "在吗"}, False),
        ("dm", {"id": 6, "from": "other", "text": "剪74"}, False),
        ("general", {"id": 7, "from": "owner", "text": "@exec2 剪74"}, False),
    ]
    for room, m, want in cases:
        got = is_trigger(room, m, cfg)
        checks.append(("trigger %s:%s want=%s got=%s"
                       % (room, m["id"], want, got), got == want))
    with tempfile.TemporaryDirectory() as d:
        lp = os.path.join(d, "ledger.json")
        checks.append(("dedupe first claim", claim("dm:1", lp) is True))
        checks.append(("dedupe repeat blocked", claim("dm:1", lp) is False))
        checks.append(("dedupe room+id distinct",
                       claim("general:1", lp) is True))
    cli = os.path.expanduser(cfg["muse_cli"])
    checks.append(("muse-cli present (warn-only if absent)",
                   os.access(cli, os.X_OK)))
    txt = inject_text("dm", {"id": 1, "from": "owner", "text": "剪74"},
                      "dm:1", cfg)
    checks.append(("inject text key+403+no-subagent",
                   "key=dm:1" in txt and "403" in txt
                   and "不派子 Agent" in txt))
    hard = [c for name, c in checks if "warn-only" not in name]
    ok = all(hard)
    for name, c in checks:
        print("%s %s" % ("PASS" if c else "FAIL", name))
    print("SELFTEST %s (%d/%d hard checks)"
          % ("OK" if ok else "FAILED", sum(hard), len(hard)))
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    main()
