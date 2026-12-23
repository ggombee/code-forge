#!/bin/bash
# Bellows — 에이전트/스킬 사용 로깅
# PostToolUse에서 실행. Agent, Skill 도구 호출을 usage.jsonl에 기록.
# v2: session_id + model + duration_ms + success 필드 추가 (forge-glow L3 연동)

TOOL_NAME="${CLAUDE_TOOL_NAME:-}"
TOOL_INPUT="${CLAUDE_TOOL_INPUT:-}"
TOOL_RESPONSE="${CLAUDE_TOOL_RESPONSE:-}"
SESSION_ID="${CLAUDE_SESSION_ID:-}"
PROJECT_DIR="${CLAUDE_CWD:-}"
MODEL="${CLAUDE_MODEL:-}"

# env 미설정 시 Claude Code hook stdin JSON 페이로드 fallback (additive 필드 무시)
if [[ -z "$TOOL_NAME" && ! -t 0 ]] && command -v python3 >/dev/null 2>&1; then
  HOOK_JSON=$(cat 2>/dev/null || true)
  if [[ -n "$HOOK_JSON" ]]; then
    IFS=$'\x1f' read -r _TN _TI _TR _SID _CWD _MOD < <(
      printf '%s' "$HOOK_JSON" | python3 -B -c '
import json, sys
try:
    d = json.load(sys.stdin)
    if not isinstance(d, dict):
        raise ValueError("not object")
except Exception:
    sys.exit(0)
def s(v):
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return str(v).replace("\x1f", " ").replace("\n", " ").replace("\r", " ")
print("\x1f".join([
    s(d.get("tool_name", "")),
    s(d.get("tool_input", "")),
    s(d.get("tool_response", "")),
    s(d.get("session_id", "")),
    s(d.get("cwd", "")),
    s(d.get("model", "")),
]))
' 2>/dev/null || true
    )
    TOOL_NAME="${_TN:-}"
    [[ -z "$TOOL_INPUT" ]] && TOOL_INPUT="${_TI:-}"
    [[ -z "$TOOL_RESPONSE" ]] && TOOL_RESPONSE="${_TR:-}"
    [[ -z "$SESSION_ID" ]] && SESSION_ID="${_SID:-}"
    [[ -z "$PROJECT_DIR" ]] && PROJECT_DIR="${_CWD:-}"
    [[ -z "$MODEL" ]] && MODEL="${_MOD:-}"
  fi
fi

# Agent 또는 Skill 호출만 기록
if [[ "$TOOL_NAME" != "Agent" && "$TOOL_NAME" != "Skill" ]]; then
  exit 0
fi

LOG_DIR="$HOME/.code-forge"
LOG_FILE="$LOG_DIR/usage.jsonl"
mkdir -p "$LOG_DIR"

TIMESTAMP=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
PROJECT_DIR="${PROJECT_DIR:-$(pwd)}"
PROJECT_NAME=$(basename "$PROJECT_DIR")
SESSION_ID="${SESSION_ID:-unknown}"
MODEL="${MODEL:-unknown}"
SAFE_SID=$(printf '%s' "$SESSION_ID" | tr -cd 'A-Za-z0-9._-')
SAFE_SID="${SAFE_SID:-unknown}"

# JSON 이스케이프 헬퍼 (backslash, quote, tab, CR/LF)
esc() {
  printf '%s' "$1" | tr -d '\r\n' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e $'s/\t/\\\\t/g'
}

# JSON 문자열 필드 추출 helper
extract_str() {
  local raw="$1" key="$2"
  if command -v python3 >/dev/null 2>&1; then
    printf '%s' "$raw" | python3 -B -c '
import json, sys
key = sys.argv[1]
try:
    d = json.load(sys.stdin)
    v = d.get(key, "") if isinstance(d, dict) else ""
    print("" if v is None else str(v), end="")
except Exception:
    print("", end="")
' "$key" 2>/dev/null
    return 0
  fi
  printf '%s' "$raw" | grep -o "\"${key}\"[[:space:]]*:[[:space:]]*\"[^\"]*\"" | head -1 \
    | sed "s/.*\"${key}\"[[:space:]]*:[[:space:]]*\"//" | sed 's/"$//'
}

# 소스 판별
SOURCE="plugin"
AGENT_TYPE=""
if [[ "$TOOL_NAME" == "Agent" ]]; then
  AGENT_TYPE=$(extract_str "$TOOL_INPUT" "subagent_type")
  if [[ "$AGENT_TYPE" == "${PROJECT_NAME}-"* ]]; then
    SOURCE="local"
  fi
fi

# duration 근사 (이전 Bellows 호출과의 간격)
SESSION_MARKER="$LOG_DIR/.session-start-${SAFE_SID}"
DURATION_MS=0
if [[ -f "$SESSION_MARKER" ]]; then
  LAST=$(cat "$SESSION_MARKER" 2>/dev/null || echo "")
  if [[ "$LAST" =~ ^[0-9]+$ ]]; then
    NOW_SEC=$(date +%s)
    DURATION_MS=$(( (NOW_SEC - LAST) * 1000 ))
  fi
fi
date +%s > "$SESSION_MARKER"

# success 판단 (TOOL_RESPONSE에 "error"가 없으면 true로 가정)
SUCCESS="true"
if [[ -n "$TOOL_RESPONSE" ]] && printf '%s' "$TOOL_RESPONSE" | grep -qiE '"(is_?error|error)"[[:space:]]*:[[:space:]]*true'; then
  SUCCESS="false"
fi

if [[ "$TOOL_NAME" == "Agent" ]]; then
  AGENT_DESC=$(extract_str "$TOOL_INPUT" "description")
  ENTRY="{\"ts\":\"$TIMESTAMP\",\"sid\":\"$(esc "$SESSION_ID")\",\"type\":\"agent\",\"name\":\"$(esc "${AGENT_TYPE:-general-purpose}")\",\"desc\":\"$(esc "${AGENT_DESC:-}")\",\"model\":\"$(esc "$MODEL")\",\"duration_ms\":$DURATION_MS,\"success\":$SUCCESS,\"source\":\"$SOURCE\",\"project\":\"$(esc "$PROJECT_NAME")\"}"
elif [[ "$TOOL_NAME" == "Skill" ]]; then
  SKILL_NAME=$(extract_str "$TOOL_INPUT" "skill")
  ENTRY="{\"ts\":\"$TIMESTAMP\",\"sid\":\"$(esc "$SESSION_ID")\",\"type\":\"skill\",\"name\":\"$(esc "${SKILL_NAME:-unknown}")\",\"model\":\"$(esc "$MODEL")\",\"duration_ms\":$DURATION_MS,\"success\":$SUCCESS,\"source\":\"$SOURCE\",\"project\":\"$(esc "$PROJECT_NAME")\"}"
fi

append_and_gc() {
  local cutoff tmp_file
  printf '%s\n' "$ENTRY" >> "$LOG_FILE"
  # usage.jsonl 30일 GC (성능상 매 호출 아닌 확률적 — 100회 중 1회; POSIX awk, ts 없는 줄 보존)
  if [ $(( RANDOM % 100 )) -eq 0 ] && [ ! -L "$LOG_FILE" ]; then
    cutoff=$(date -u -v-30d +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || date -u -d '30 days ago' +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || true)
    if [ -n "$cutoff" ]; then
      tmp_file=$(mktemp "$LOG_DIR/.usage.jsonl.tmp.XXXXXX" 2>/dev/null || echo "")
      if [ -n "$tmp_file" ]; then
        if awk -v c="$cutoff" '{
          if (match($0, /"ts":"[^"]*"/)) {
            ts = substr($0, RSTART + 6, RLENGTH - 7)
            if (ts >= c) print
          } else {
            print
          }
        }' "$LOG_FILE" > "$tmp_file" 2>/dev/null; then
          mv "$tmp_file" "$LOG_FILE"
        else
          rm -f "$tmp_file"
        fi
      fi
    fi
  fi
}

if command -v flock >/dev/null 2>&1; then
  (
    flock -x 9
    append_and_gc
  ) 9>"$LOG_DIR/.usage.jsonl.lock" 2>/dev/null || printf '%s\n' "$ENTRY" >> "$LOG_FILE"
else
  append_and_gc
fi

exit 0
