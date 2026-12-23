#!/bin/bash
# permission-guard.sh — 읽기 전용/검증 단일 명령만 제한적으로 허용 (hooks.json 기본 비활성)
# PermissionRequest hook (opt-in)

INPUT=$(cat)
TOOL_NAME=$(printf '%s' "$INPUT" | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)
    v = d.get('tool_name', '')
    if isinstance(v, str):
        sys.stdout.write(v)
except Exception:
    pass
" 2>/dev/null)

COMMAND_SENTINEL=$(printf '%s' "$INPUT" | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)
    ti = d.get('tool_input')
    v = ti.get('command', '') if isinstance(ti, dict) else ''
    if isinstance(v, str):
        sys.stdout.write(v + 'X')
except Exception:
    pass
" 2>/dev/null)

if [[ "$COMMAND_SENTINEL" != *X ]]; then
  exit 0
fi
COMMAND="${COMMAND_SENTINEL%X}"

# 개행이나 셸 메타문자(;, &, |, <, >, `, $, (, ))가 하나라도 포함되면 절대 자동 허용하지 않고 기본 권한 확인으로 폴백
if [[ "$TOOL_NAME" == "Bash" && -n "$COMMAND" ]]; then
  META_PATTERN=$'[\n\r;&|<>`$()]'
  if [[ "$COMMAND" =~ $META_PATTERN ]]; then
    exit 0
  fi
  if [[ "$COMMAND" == *"--output"* ]]; then
    exit 0
  fi
  SAFE_PATTERN='^(pwd|ls( +[A-Za-z0-9._/@:+-]+)*|cat( +[A-Za-z0-9._/@:+-]+)+|echo( +[A-Za-z0-9._/@:,+-]+)*|git +(status|log|diff|show)( +[A-Za-z0-9._/@:,+~^-]+)*|git +branch( +(-a|-r|-v|-vv|--list|--show-current))*|git +remote( +(-v|--verbose))?|yarn +(lint|tsc|test|build)|npm +run +(lint|test|build))$'
  if [[ "$COMMAND" =~ $SAFE_PATTERN ]]; then
    echo '{"decision":"allow","reason":"읽기 전용 또는 검증 명령"}'
    exit 0
  fi
fi

exit 0
