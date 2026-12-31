#!/usr/bin/env bash
# escalate-bridge-hook.sh — generic polling wrapper template.
#
# Polls the source rooms for new messages, feeds increments to
# escalate-bridge.py, stays silent on success, wakes only on send
# failure. Adapt the CONFIG block; the rest is reusable as-is.
#
# Assumes a hook runtime providing: $HATCH_HOOK_RUNTIME (sourced),
# hook_state_get / hook_state_set, silent / log / wake, and env
# HATCH_HOOK_DRY_RUN. On a different runtime, replace those five calls
# with your equivalents (state file + exit codes) — the bridge logic
# does not change.
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

# ---- CONFIG (replace every <placeholder>) -------------------------------
AGENT="<executor-handle>"                 # source-system agent name
HELPER="$HOME/hooks/scripts/<source-helper>.py"   # read/append/readmark adapter
BRIDGE="$HOME/<path>/escalate-bridge.py"
export ESCALATE_BRIDGE_CONFIG="$HOME/<path>/escalate-bridge-config.json"
TZ_NAME="Asia/Shanghai"                   # work-window timezone
WORK_START="0930"                         # HHMM, inclusive
WORK_END="2259"                           # HHMM, inclusive
WORK_DAYS_MAX=5                           # 1=Mon..7=Sun; 5 = weekdays only
# --------------------------------------------------------------------------

DRY="${HATCH_HOOK_DRY_RUN:-0}"
HM=$(TZ="$TZ_NAME" date +%H%M)
DOW=$(TZ="$TZ_NAME" date +%u)
if [ "$DOW" -gt "$WORK_DAYS_MAX" ] || [[ "$HM" < "$WORK_START" || "$HM" > "$WORK_END" ]]; then
  silent "outside work window, skip escalate bridge" '{}'
fi

STATE=$(hook_state_get)
DM_SINCE=$(printf '%s' "$STATE" | jq -r '.dm_since_id // 0')
GEN_SINCE=$(printf '%s' "$STATE" | jq -r '.general_since_id // 0')

# Adapter contract: `read <agent> [--room=general] --since-id=N` prints
# {"ok":true,"messages":[{"id":..,"from":..,"text":..}, ...]}.
DM_OUT=$(python3 "$HELPER" read "$AGENT" --since-id="$DM_SINCE" 2>/dev/null) || DM_OUT=""
GEN_OUT=$(python3 "$HELPER" read "$AGENT" --room=general --since-id="$GEN_SINCE" 2>/dev/null) || GEN_OUT=""
if [ -z "$DM_OUT" ] || [ -z "$GEN_OUT" ]; then
  log "escalate bridge read failed, skip round" '{}'
  silent "escalate bridge read failed, skip" '{}'
fi

PARSED=$(printf '%s\n%s\n' "$DM_OUT" "$GEN_OUT" | python3 -c "
import json,sys
lines=[l for l in sys.stdin.read().splitlines() if l.strip()]
try:
    dm=json.loads(lines[0]); gen=json.loads(lines[1])
except Exception:
    print('__FAIL__'); sys.exit(0)
if not dm.get('ok') or not gen.get('ok'):
    print('__FAIL__'); sys.exit(0)
def mx(ms,since): return max([since]+[int(m.get('id') or 0) for m in ms])
print(json.dumps({'dm':dm.get('messages') or [],'general':gen.get('messages') or [],
 'dm_max':mx(dm.get('messages') or [],$DM_SINCE),
 'gen_max':mx(gen.get('messages') or [],$GEN_SINCE)},ensure_ascii=False))")
if [ "$PARSED" = "__FAIL__" ]; then
  log "escalate bridge parse failed, skip round" '{}'
  silent "escalate bridge parse failed, skip" '{}'
fi
DM_MAX=$(printf '%s' "$PARSED" | jq -r '.dm_max')
GEN_MAX=$(printf '%s' "$PARSED" | jq -r '.gen_max')

# First run: baseline at current max ids — never bridge history.
if [ "$DM_SINCE" = "0" ] && [ "$GEN_SINCE" = "0" ]; then
  hook_state_set "$(jq -cn --argjson dm "$DM_MAX" --argjson gen "$GEN_MAX" '{dm_since_id:$dm,general_since_id:$gen}')"
  log "escalate bridge bootstrapped" "{\"dm_since_id\":$DM_MAX,\"general_since_id\":$GEN_MAX}"
  silent "escalate bridge bootstrapped" "{\"dm_since_id\":$DM_MAX,\"general_since_id\":$GEN_MAX}"
fi

# Dry run: report cursors, send nothing, persist nothing.
if [ "$DRY" = "1" ]; then
  log "escalate bridge dry run, no send" "{\"dm_since_id\":$DM_MAX,\"general_since_id\":$GEN_MAX}"
  silent "escalate bridge dry run" "{\"dm_since_id\":$DM_MAX,\"general_since_id\":$GEN_MAX}"
fi

RESULT=$(printf '%s' "$PARSED" | jq -c '{dm:.dm,general:.general}' | python3 "$BRIDGE") \
  || RESULT='{"sent":[],"failed":[{"key":"bridge","error":"bridge script failed"}],"skipped_dup":[]}'
hook_state_set "$(jq -cn --argjson dm "$DM_MAX" --argjson gen "$GEN_MAX" '{dm_since_id:$dm,general_since_id:$gen}')"

FAILED=$(printf '%s' "$RESULT" | jq -r '.failed | length')
SENT=$(printf '%s' "$RESULT" | jq -r '.sent | length')
if [ "$FAILED" != "0" ]; then
  log "escalate bridge send failed" "$RESULT"
  wake "escalate bridge send failed" "$RESULT"   # report key + error, no retry
fi
if [ "$SENT" != "0" ]; then
  log "escalate bridge sent to main chat" "$RESULT"
fi
silent "escalate bridge round done" "$RESULT"
