#!/usr/bin/env bash
# tests/safety/run_safety_tests.sh — Lane A product safety regression suite (WSL/POSIX bash)
# Covers:
#   (a) hooks/hooks.json JSON validity & script syntax/existence
#   (b) hooks/quality-gate.sh no false-PASS on errors, missing tools, failing checks
#   (c) hooks/session-init.sh GC/cleanup path safety, symlink defense & archive preservation
#   (d) hooks/bellows-log.sh and bin/forge emit-event / route.json v1-additive handling
#   (e) concurrent append safety to quality.jsonl (incl. concurrent GC)
#
# Uses python3 -B throughout to avoid leaving __pycache__ artifacts.
# Normalizes CRLF into a temp plugin copy if the repo was checked out with core.autocrlf=true.

set -uo pipefail

exec </dev/null  # 훅이 stdin을 끝까지 읽으므로 부른 쪽의 입력에 매달리지 않게 한다.
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
# 상태 기록은 링크가 낀 경로를 거절한다. macOS의 임시 폴더는 링크라 실제 경로로 바꾼다.
TMP_ROOT="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$TMP_ROOT"' EXIT

PASS=0
FAIL=0

ok() {
  PASS=$((PASS + 1))
  printf 'PASS: %s\n' "$1"
}

fail() {
  FAIL=$((FAIL + 1))
  printf 'FAIL: %s\n' "$1"
  if [ $# -ge 2 ]; then
    printf '      %s\n' "$2"
  fi
}

assert_eq() {
  local desc="$1" actual="$2" expected="$3"
  if [ "$actual" = "$expected" ]; then
    ok "$desc"
  else
    fail "$desc" "expected=[$expected] actual=[$actual]"
  fi
}

assert_contains() {
  local desc="$1" haystack="$2" needle="$3"
  if grep -qF -- "$needle" <<< "$haystack"; then
    ok "$desc"
  else
    fail "$desc" "missing=[$needle] in=[$haystack]"
  fi
}

assert_not_contains() {
  local desc="$1" haystack="$2" needle="$3"
  if ! grep -qF -- "$needle" <<< "$haystack"; then
    ok "$desc"
  else
    fail "$desc" "unexpected=[$needle] in=[$haystack]"
  fi
}

init_git_repo() {
  local dir="$1"
  mkdir -p "$dir"
  git -C "$dir" init -q
  git -C "$dir" config user.email "safety-test@example.com"
  git -C "$dir" config user.name "safety-test"
}

# Build temp plugin root (normalizes CRLF if present so suite runs cleanly on Windows checkouts)
PLUGIN_DIR="$TMP_ROOT/plugin"
mkdir -p "$PLUGIN_DIR/hooks" "$PLUGIN_DIR/lib" "$PLUGIN_DIR/bin" "$PLUGIN_DIR/.claude-plugin"
for f in "$REPO_ROOT"/hooks/*.sh "$REPO_ROOT"/hooks/*.py "$REPO_ROOT"/lib/*.sh "$REPO_ROOT"/lib/*.py "$REPO_ROOT"/bin/forge; do
  rel="${f#"$REPO_ROOT"/}"
  tr -d '\r' < "$f" > "$PLUGIN_DIR/$rel"
  chmod +x "$PLUGIN_DIR/$rel"
done
tr -d '\r' < "$REPO_ROOT/hooks/hooks.json" > "$PLUGIN_DIR/hooks/hooks.json"
tr -d '\r' < "$REPO_ROOT/.claude-plugin/plugin.json" > "$PLUGIN_DIR/.claude-plugin/plugin.json"

json_field() {
  local file="$1" expr="$2"
  python3 -B -c '
import json, sys
path, expr = sys.argv[1], sys.argv[2]
with open(path, "r", encoding="utf-8") as f:
    d = json.load(f)
cur = d
for part in expr.split("."):
    if part == "":
        continue
    if isinstance(cur, dict) and part in cur:
        cur = cur[part]
    else:
        print("__MISSING__")
        sys.exit(0)
if isinstance(cur, bool):
    print("true" if cur else "false")
elif cur is None:
    print("null")
else:
    print(cur)
' "$file" "$expr"
}

check_jsonl_all_valid() {
  local file="$1"
  python3 -B -c '
import json, sys
count = 0
with open(sys.argv[1], "r", encoding="utf-8") as f:
    for idx, line in enumerate(f, 1):
        line = line.rstrip("\r\n")
        if not line:
            continue
        json.loads(line)
        count += 1
print(count)
' "$file"
}

echo "=== (a) hooks/hooks.json & script integrity ==="
if python3 -B -m json.tool "$REPO_ROOT/hooks/hooks.json" >/dev/null 2>&1; then
  ok "(a1) hooks/hooks.json parses cleanly with python3 -B -m json.tool"
else
  fail "(a1) hooks/hooks.json JSON parse failed"
fi

MISSING_HOOKS=$(python3 -B -c '
import json, os, re, sys
root = sys.argv[1]
with open(os.path.join(root, "hooks", "hooks.json"), "r", encoding="utf-8") as f:
    data = json.load(f)
missing = []
for ev, entries in data.get("hooks", {}).items():
    for entry in entries:
        for h in entry.get("hooks", []):
            cmd = h.get("command", "")
            for m in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\s'\''\"]+)", cmd):
                if not os.path.isfile(os.path.join(root, m)):
                    missing.append(f"{ev}:{m}")
print("\n".join(missing))
' "$REPO_ROOT")
assert_eq "(a2) all hook commands reference existing files" "$MISSING_HOOKS" ""

SYNTAX_FAIL=""
for f in "$PLUGIN_DIR"/hooks/*.sh "$PLUGIN_DIR/bin/forge"; do
  if ! bash -n "$f" 2>/dev/null; then
    SYNTAX_FAIL="${SYNTAX_FAIL}$(basename "$f") "
  fi
done
assert_eq "(a3) all hook scripts and bin/forge pass bash -n" "$SYNTAX_FAIL" ""

echo ""
echo "=== (b) quality-gate.sh false-PASS prevention ==="

# (b1) eslint exit 2 (config error) must NOT emit eslint:pass, must preserve reflect.flag, route=warn
P_B1="$TMP_ROOT/b1"
init_git_repo "$P_B1"
mkdir -p "$P_B1/node_modules/.bin" "$P_B1/.claude/state"
printf '#!/bin/bash\necho "config error" >&2\nexit 2\n' > "$P_B1/node_modules/.bin/eslint"
chmod +x "$P_B1/node_modules/.bin/eslint"
echo "export default [];" > "$P_B1/eslint.config.js"
echo "const a = 1;" > "$P_B1/a.ts"
git -C "$P_B1" add . && git -C "$P_B1" commit -q -m init
echo "const a = 2;" > "$P_B1/a.ts"
echo "timestamp: 2026-01-01T00:00:00Z" > "$P_B1/.claude/state/reflect.flag"
(cd "$P_B1" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="b1" HOME="$TMP_ROOT/h_b1" bash "$PLUGIN_DIR/hooks/quality-gate.sh") 2>/dev/null
B1_LOG=$(cat "$P_B1/.claude/state/quality.jsonl" 2>/dev/null || true)
assert_not_contains "(b1a) eslint exit 2 does not emit eslint pass" "$B1_LOG" '"type":"eslint","status":"pass"'
assert_contains "(b1b) eslint exit 2 emits eslint warn" "$B1_LOG" '"type":"eslint","status":"warn"'
assert_eq "(b1c) eslint exit 2 preserves reflect.flag" "$([ -f "$P_B1/.claude/state/reflect.flag" ] && echo yes || echo no)" "yes"
assert_eq "(b1d) eslint exit 2 route last_gate.status is warn" "$(json_field "$P_B1/.claude/state/route.json" "last_gate.status")" "warn"

# (b2) eslint exit 1 (lint error) must fail & create reflect.flag & route=fail
P_B2="$TMP_ROOT/b2"
init_git_repo "$P_B2"
mkdir -p "$P_B2/node_modules/.bin" "$P_B2/.claude/state"
printf '#!/bin/bash\necho "lint error" >&2\nexit 1\n' > "$P_B2/node_modules/.bin/eslint"
chmod +x "$P_B2/node_modules/.bin/eslint"
echo "export default [];" > "$P_B2/eslint.config.js"
echo "const a = 1;" > "$P_B2/a.ts"
git -C "$P_B2" add . && git -C "$P_B2" commit -q -m init
echo "const a = 2;" > "$P_B2/a.ts"
(cd "$P_B2" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="b2" HOME="$TMP_ROOT/h_b2" bash "$PLUGIN_DIR/hooks/quality-gate.sh") 2>/dev/null
B2_LOG=$(cat "$P_B2/.claude/state/quality.jsonl" 2>/dev/null || true)
assert_contains "(b2a) eslint exit 1 emits eslint fail" "$B2_LOG" '"type":"eslint","status":"fail"'
assert_eq "(b2b) eslint exit 1 creates reflect.flag" "$([ -f "$P_B2/.claude/state/reflect.flag" ] && echo yes || echo no)" "yes"
assert_eq "(b2c) eslint exit 1 route last_gate.status is fail" "$(json_field "$P_B2/.claude/state/route.json" "last_gate.status")" "fail"

# (b3) missing eslint and tsc must NOT clear reflect.flag or emit route=pass
P_B3="$TMP_ROOT/b3"
init_git_repo "$P_B3"
mkdir -p "$P_B3/.claude/state"
echo "const a = 1;" > "$P_B3/a.ts"
git -C "$P_B3" add . && git -C "$P_B3" commit -q -m init
echo "const a = 2;" > "$P_B3/a.ts"
echo "timestamp: 2026-01-01T00:00:00Z" > "$P_B3/.claude/state/reflect.flag"
(cd "$P_B3" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="b3" HOME="$TMP_ROOT/h_b3" bash "$PLUGIN_DIR/hooks/quality-gate.sh") 2>/dev/null
B3_LOG=$(cat "$P_B3/.claude/state/quality.jsonl" 2>/dev/null || true)
assert_not_contains "(b3a) missing tools does not emit reflect pass" "$B3_LOG" '"type":"reflect","status":"pass"'
assert_eq "(b3b) missing tools preserves reflect.flag" "$([ -f "$P_B3/.claude/state/reflect.flag" ] && echo yes || echo no)" "yes"
assert_eq "(b3c) missing tools route last_gate.status is skipped" "$(json_field "$P_B3/.claude/state/route.json" "last_gate.status")" "skipped"

# (b4) tsc failing (>20 lines output) must emit tsc:fail & create reflect.flag
P_B4="$TMP_ROOT/b4"
init_git_repo "$P_B4"
mkdir -p "$P_B4/node_modules/.bin" "$P_B4/.claude/state"
printf '#!/bin/bash\nfor i in $(seq 1 30); do echo "error TS$i"; done\nexit 2\n' > "$P_B4/node_modules/.bin/tsc"
chmod +x "$P_B4/node_modules/.bin/tsc"
echo '{}' > "$P_B4/tsconfig.json"
echo "const a = 1;" > "$P_B4/a.ts"
git -C "$P_B4" add . && git -C "$P_B4" commit -q -m init
echo "const a = 2;" > "$P_B4/a.ts"
(cd "$P_B4" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="b4" HOME="$TMP_ROOT/h_b4" bash "$PLUGIN_DIR/hooks/quality-gate.sh") 2>/dev/null
B4_LOG=$(cat "$P_B4/.claude/state/quality.jsonl" 2>/dev/null || true)
assert_contains "(b4a) tsc exit 2 emits tsc fail" "$B4_LOG" '"type":"tsc","status":"fail"'
assert_not_contains "(b4b) tsc exit 2 does not emit tsc pass" "$B4_LOG" '"type":"tsc","status":"pass"'
assert_eq "(b4c) tsc exit 2 creates reflect.flag" "$([ -f "$P_B4/.claude/state/reflect.flag" ] && echo yes || echo no)" "yes"
assert_eq "(b4d) tsc exit 2 route last_gate.status is fail" "$(json_field "$P_B4/.claude/state/route.json" "last_gate.status")" "fail"

# (b5) a failing test selected by .policy must NOT emit test-trigger:pass
P_B5="$TMP_ROOT/b5"
init_git_repo "$P_B5"
mkdir -p "$P_B5/.policy" "$P_B5/scripts" "$P_B5/src" "$P_B5/node_modules/.bin" "$P_B5/.claude/state"
echo 'print("TEST_FILES=src/a.test.ts")' > "$P_B5/scripts/policy-check.py"
printf '#!/bin/bash\necho "FAIL" >&2\nexit 1\n' > "$P_B5/node_modules/.bin/jest"
chmod +x "$P_B5/node_modules/.bin/jest"
echo "test('a', () => {});" > "$P_B5/src/a.test.ts"
echo "export const a = 1;" > "$P_B5/src/a.ts"
git -C "$P_B5" add . && git -C "$P_B5" commit -q -m init
echo "export const a = 2;" > "$P_B5/src/a.ts"
(cd "$P_B5" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="b5" HOME="$TMP_ROOT/h_b5" bash "$PLUGIN_DIR/hooks/quality-gate.sh") 2>/dev/null
B5_LOG=$(cat "$P_B5/.claude/state/quality.jsonl" 2>/dev/null || true)
assert_contains "(b5a) .policy test failure emits test-trigger fail" "$B5_LOG" '"type":"test-trigger","status":"fail"'
assert_not_contains "(b5b) .policy test failure does not emit test-trigger pass" "$B5_LOG" '"type":"test-trigger","status":"pass"'
assert_eq "(b5c) .policy test failure creates reflect.flag" "$([ -f "$P_B5/.claude/state/reflect.flag" ] && echo yes || echo no)" "yes"
assert_eq "(b5d) .policy test failure route is fail" "$(json_field "$P_B5/.claude/state/route.json" "last_gate.status")" "fail"

# (b6) healthy eslint + tsc pass clears reflect.flag & sets route=pass
# types.* files need no test of their own, so eslint and tsc are the whole check.
P_B6="$TMP_ROOT/b6"
init_git_repo "$P_B6"
mkdir -p "$P_B6/node_modules/.bin" "$P_B6/.claude/state"
printf '#!/bin/bash\nexit 0\n' > "$P_B6/node_modules/.bin/eslint"
printf '#!/bin/bash\nexit 0\n' > "$P_B6/node_modules/.bin/tsc"
chmod +x "$P_B6/node_modules/.bin/eslint" "$P_B6/node_modules/.bin/tsc"
echo "export default [];" > "$P_B6/eslint.config.js"
echo '{}' > "$P_B6/tsconfig.json"
echo "const a = 1;" > "$P_B6/types.ts"
git -C "$P_B6" add . && git -C "$P_B6" commit -q -m init
echo "const a = 2;" > "$P_B6/types.ts"
echo "timestamp: 2026-01-01T00:00:00Z" > "$P_B6/.claude/state/reflect.flag"
(cd "$P_B6" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID='b6"quoted\tab' HOME="$TMP_ROOT/h_b6" bash "$PLUGIN_DIR/hooks/quality-gate.sh") 2>/dev/null
B6_LOG=$(cat "$P_B6/.claude/state/quality.jsonl" 2>/dev/null || true)
assert_contains "(b6a) healthy run emits eslint pass" "$B6_LOG" '"type":"eslint","status":"pass"'
assert_contains "(b6b) healthy run emits tsc pass" "$B6_LOG" '"type":"tsc","status":"pass"'
assert_eq "(b6c) healthy run clears reflect.flag" "$([ -f "$P_B6/.claude/state/reflect.flag" ] && echo yes || echo no)" "no"
assert_eq "(b6d) healthy run route last_gate.status is pass" "$(json_field "$P_B6/.claude/state/route.json" "last_gate.status")" "pass"
B6_VALID=$(check_jsonl_all_valid "$P_B6/.claude/state/quality.jsonl" 2>/dev/null || echo "INVALID")
assert_eq "(b6e) quoted/backslash SESSION_ID produces valid JSONL" "$([ "$B6_VALID" = "3" ] && echo ok || echo "$B6_VALID")" "ok"

# (b7) partial error: eslint exit 2 + tsc exit 0 must preserve reflect.flag & route=warn
P_B7="$TMP_ROOT/b7"
init_git_repo "$P_B7"
mkdir -p "$P_B7/node_modules/.bin" "$P_B7/.claude/state"
printf '#!/bin/bash\nexit 2\n' > "$P_B7/node_modules/.bin/eslint"
printf '#!/bin/bash\nexit 0\n' > "$P_B7/node_modules/.bin/tsc"
chmod +x "$P_B7/node_modules/.bin/eslint" "$P_B7/node_modules/.bin/tsc"
echo "export default [];" > "$P_B7/eslint.config.js"
echo '{}' > "$P_B7/tsconfig.json"
echo "const a = 1;" > "$P_B7/a.ts"
git -C "$P_B7" add . && git -C "$P_B7" commit -q -m init
echo "const a = 2;" > "$P_B7/a.ts"
echo "timestamp: 2026-01-01T00:00:00Z" > "$P_B7/.claude/state/reflect.flag"
(cd "$P_B7" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="b7" HOME="$TMP_ROOT/h_b7" bash "$PLUGIN_DIR/hooks/quality-gate.sh") 2>/dev/null
assert_eq "(b7a) eslint exit 2 + tsc exit 0 preserves reflect.flag" "$([ -f "$P_B7/.claude/state/reflect.flag" ] && echo yes || echo no)" "yes"
assert_eq "(b7b) eslint exit 2 + tsc exit 0 route is warn" "$(json_field "$P_B7/.claude/state/route.json" "last_gate.status")" "warn"

echo ""
echo "=== (c) session-init.sh GC path safety & archive preservation ==="

# (c1) GC archives >7d and missing-ts rows, keeps recent rows, preserves existing archive, ignores files outside state dir
P_C1="$TMP_ROOT/c1"
mkdir -p "$P_C1/.claude/state/whetstone"
echo "status: accepted" > "$P_C1/.claude/state/whetstone/2026-01-01-old.md"
printf '## T-1\nphase: APPLY\n' > "$P_C1/.claude/state/progress.md"
echo "OUTSIDE_SENTINEL" > "$P_C1/outside.jsonl"
# GNU date(-d)와 BSD date(-v)의 차이를 피한다.
days_ago() {
  python3 -B -c '
import datetime, sys
then = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=int(sys.argv[1]))
print(then.strftime("%Y-%m-%dT%H:%M:%SZ"))
' "$1"
}
RECENT_TS="$(days_ago 1)"
OLD_TS="$(days_ago 10)"
printf '{"ts":"2020-01-01T00:00:00Z","sid":"pre","type":"eslint","status":"pass","detail":"existing-arch"}\n' > "$P_C1/.claude/state/quality.archive.jsonl"
{
  printf '{"ts":"%s","sid":"old","type":"eslint","status":"fail","detail":"old-row"}\n' "$OLD_TS"
  printf '{"sid":"nots","type":"tsc","status":"warn","detail":"no-ts-row"}\n'
  printf '{"ts":"%s","sid":"new","type":"eslint","status":"pass","detail":"recent-row"}\n' "$RECENT_TS"
} > "$P_C1/.claude/state/quality.jsonl"
(cd "$P_C1" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_CWD="$P_C1" HOME="$TMP_ROOT/h_c1" bash "$PLUGIN_DIR/hooks/session-init.sh" </dev/null) >/dev/null 2>"$TMP_ROOT/c1.err"
C1_RC=$?
assert_eq "(c1a) session-init exits 0 with non-draft whetstone dir and 0-warning progress.md" "$C1_RC" "0"
assert_not_contains "(c1b) session-init has no integer expression error on 0 pending questions" "$(cat "$TMP_ROOT/c1.err")" "integer expression expected"
C1_ACTIVE="$(cat "$P_C1/.claude/state/quality.jsonl")"
C1_ARCH="$(cat "$P_C1/.claude/state/quality.archive.jsonl")"
assert_contains "(c1c) active keeps recent row" "$C1_ACTIVE" "recent-row"
assert_not_contains "(c1d) active no longer has old row" "$C1_ACTIVE" "old-row"
assert_contains "(c1e) archive preserves pre-existing row" "$C1_ARCH" "existing-arch"
assert_contains "(c1f) archive contains old row" "$C1_ARCH" "old-row"
assert_contains "(c1g) archive preserves missing-ts row" "$C1_ARCH" "no-ts-row"
assert_eq "(c1h) file outside state dir untouched" "$(cat "$P_C1/outside.jsonl")" "OUTSIDE_SENTINEL"

# (c2) symlinked quality.archive.jsonl pointing outside state dir must NOT be followed
P_C2="$TMP_ROOT/c2"
mkdir -p "$P_C2/.claude/state"
echo "SYMLINK_OUTSIDE" > "$TMP_ROOT/c2_outside_arch.jsonl"
ln -s "$TMP_ROOT/c2_outside_arch.jsonl" "$P_C2/.claude/state/quality.archive.jsonl"
printf '{"ts":"%s","sid":"old","type":"eslint","status":"pass","detail":"old"}\n' "$OLD_TS" > "$P_C2/.claude/state/quality.jsonl"
(cd "$P_C2" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_CWD="$P_C2" HOME="$TMP_ROOT/h_c2" bash "$PLUGIN_DIR/hooks/session-init.sh" </dev/null) >/dev/null 2>&1
assert_eq "(c2a) symlinked quality.archive.jsonl target untouched" "$(cat "$TMP_ROOT/c2_outside_arch.jsonl")" "SYMLINK_OUTSIDE"
assert_contains "(c2b) active quality.jsonl preserved when archive is symlink" "$(cat "$P_C2/.claude/state/quality.jsonl")" '"detail":"old"'

# (c3) symlinked quality.jsonl pointing outside state dir must NOT be followed
P_C3="$TMP_ROOT/c3"
mkdir -p "$P_C3/.claude/state"
printf '{"ts":"%s","sid":"ext","type":"eslint","status":"pass","detail":"ext"}\n' "$OLD_TS" > "$TMP_ROOT/c3_outside_active.jsonl"
ln -s "$TMP_ROOT/c3_outside_active.jsonl" "$P_C3/.claude/state/quality.jsonl"
(cd "$P_C3" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_CWD="$P_C3" HOME="$TMP_ROOT/h_c3" bash "$PLUGIN_DIR/hooks/session-init.sh" </dev/null) >/dev/null 2>&1
assert_eq "(c3) symlinked quality.jsonl target untouched" "$(cat "$TMP_ROOT/c3_outside_active.jsonl")" "{\"ts\":\"$OLD_TS\",\"sid\":\"ext\",\"type\":\"eslint\",\"status\":\"pass\",\"detail\":\"ext\"}"

echo ""
echo "=== (d) bellows-log.sh & bin/forge emit-event / route.json v1-additive ==="

P_D="$TMP_ROOT/d"
mkdir -p "$P_D/.claude/state"
printf '# decisions\nno headings here\n' > "$P_D/.claude/state/decisions.md"
printf '{"ts":"%s","sid":"d","type":"eslint","status":"pass","detail":"ok"}\n' "$RECENT_TS" > "$P_D/.claude/state/quality.jsonl"

# (d1) emit-event creates route.json with schema_version=1 and additive fields
printf '{"model":"sonnet","effort_level":"high","custom_additive":"keep-me","nested":{"a":1}}\n' \
  | (cd "$P_D" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" HOME="$TMP_ROOT/h_d" bash "$PLUGIN_DIR/bin/forge" emit-event)
D1_RC=$?
assert_eq "(d1a) bin/forge emit-event exits 0" "$D1_RC" "0"
assert_eq "(d1b) route.json schema_version is 1" "$(json_field "$P_D/.claude/state/route.json" "schema_version")" "1"
assert_eq "(d1c) route.json keeps additive field" "$(json_field "$P_D/.claude/state/route.json" "custom_additive")" "keep-me"

# (d2) emit-event deep-merges partial update without clobbering existing/additive fields
printf '{"last_gate":{"status":"pass","blocks":""},"nested":{"b":2},"producer":"quality-gate"}\n' \
  | (cd "$P_D" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" HOME="$TMP_ROOT/h_d" bash "$PLUGIN_DIR/bin/forge" emit-event)
assert_eq "(d2a) merge keeps schema_version 1" "$(json_field "$P_D/.claude/state/route.json" "schema_version")" "1"
assert_eq "(d2b) merge preserves effort_level" "$(json_field "$P_D/.claude/state/route.json" "effort_level")" "high"
assert_eq "(d2c) merge preserves additive field" "$(json_field "$P_D/.claude/state/route.json" "custom_additive")" "keep-me"
assert_eq "(d2d) merge preserves nested.a" "$(json_field "$P_D/.claude/state/route.json" "nested.a")" "1"
assert_eq "(d2e) merge adds nested.b" "$(json_field "$P_D/.claude/state/route.json" "nested.b")" "2"
assert_eq "(d2f) merge updates producer" "$(json_field "$P_D/.claude/state/route.json" "producer")" "quality-gate"

# (d3) emit-event rejects invalid/non-object JSON without corrupting route.json
BEFORE_BAD="$(cat "$P_D/.claude/state/route.json")"
printf '[1,2,3]\n' | (cd "$P_D" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" HOME="$TMP_ROOT/h_d" bash "$PLUGIN_DIR/bin/forge" emit-event) >/dev/null 2>&1
D3_RC=$?
assert_eq "(d3a) emit-event rejects JSON array" "$([ "$D3_RC" -ne 0 ] && echo rejected || echo accepted)" "rejected"
assert_eq "(d3b) route.json unchanged after invalid emit" "$(cat "$P_D/.claude/state/route.json")" "$BEFORE_BAD"

# (d4) emit-event rejects schema_version bump (!= "1") and leaves route.json at "1"
printf '{"schema_version":"2","model":"opus"}\n' \
  | (cd "$P_D" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" HOME="$TMP_ROOT/h_d" bash "$PLUGIN_DIR/bin/forge" emit-event) >/dev/null 2>&1
D4_RC=$?
assert_eq "(d4a) emit-event rejects schema_version=2" "$([ "$D4_RC" -ne 0 ] && echo rejected || echo accepted)" "rejected"
assert_eq "(d4b) route.json remains schema_version=1" "$(json_field "$P_D/.claude/state/route.json" "schema_version")" "1"

# (d5) bin/forge status --json valid with 0-heading decisions.md & includes route with schema_version=1
(cd "$P_D" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" HOME="$TMP_ROOT/h_d" bash "$PLUGIN_DIR/bin/forge" status --json) > "$TMP_ROOT/d_status.json"
if python3 -B -m json.tool "$TMP_ROOT/d_status.json" >/dev/null 2>&1; then
  ok "(d5a) bin/forge status --json is valid JSON"
else
  fail "(d5a) bin/forge status --json is invalid JSON" "$(cat "$TMP_ROOT/d_status.json")"
fi
assert_eq "(d5b) status --json schema_version is 1" "$(json_field "$TMP_ROOT/d_status.json" "schema_version")" "1"
assert_eq "(d5c) status --json decisions_count is 0" "$(json_field "$TMP_ROOT/d_status.json" "state.decisions_count")" "0"
assert_eq "(d5d) status --json exposes route.custom_additive" "$(json_field "$TMP_ROOT/d_status.json" "route.custom_additive")" "keep-me"

# (d6) concurrent bin/forge emit-event writers preserve all distinct keys & schema_version=1
P_D6="$TMP_ROOT/d6"
mkdir -p "$P_D6/.claude/state"
for i in $(seq 1 10); do
  (printf '{"k%s":%s}\n' "$i" "$i" | (cd "$P_D6" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" HOME="$TMP_ROOT/h_d6" bash "$PLUGIN_DIR/bin/forge" emit-event)) &
done
wait
D6_OK=$(python3 -B -c '
import json, sys
with open(sys.argv[1], "r", encoding="utf-8") as f:
    d = json.load(f)
assert d.get("schema_version") == "1", d
missing = [f"k{i}" for i in range(1, 11) if d.get(f"k{i}") != i]
print("ok" if not missing else ",".join(missing))
' "$P_D6/.claude/state/route.json" 2>/dev/null || echo "err")
assert_eq "(d6) 10 concurrent emit-event writes preserve all keys & schema_version=1" "$D6_OK" "ok"

# (d7) bin/forge doctor handles non-gate-only quality.jsonl without error
P_D7="$TMP_ROOT/d7"
mkdir -p "$P_D7/.claude/state"
printf '{"ts":"%s","sid":"w","type":"whetstone","status":"pass","detail":"x"}\n' "$RECENT_TS" > "$P_D7/.claude/state/quality.jsonl"
(cd "$P_D7" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" HOME="$TMP_ROOT/h_d7" bash "$PLUGIN_DIR/bin/forge" doctor) >/dev/null 2>"$TMP_ROOT/d7.err"
assert_eq "(d7a) bin/forge doctor exits 0 on non-gate quality.jsonl" "$?" "0"
assert_eq "(d7b) bin/forge doctor emits no stderr error" "$(cat "$TMP_ROOT/d7.err")" ""

# (d8) bellows-log.sh detects local source for ${PROJECT_NAME}-* agents
H_D8="$TMP_ROOT/h_d8"
(HOME="$H_D8" CLAUDE_CWD="/tmp/myproj" CLAUDE_TOOL_NAME="Agent" \
  CLAUDE_TOOL_INPUT='{"subagent_type":"myproj-coder","description":"fix \"quoted\"\ttab"}' \
  CLAUDE_TOOL_RESPONSE='{"ok":true}' CLAUDE_SESSION_ID="../../escape-test" \
  bash "$PLUGIN_DIR/hooks/bellows-log.sh")
D8_LINE="$(cat "$H_D8/.code-forge/usage.jsonl")"
assert_contains "(d8a) bellows-log marks project-prefixed agent as local" "$D8_LINE" '"source":"local"'
assert_eq "(d8b) bellows-log produces valid JSONL with quotes/tab" "$(check_jsonl_all_valid "$H_D8/.code-forge/usage.jsonl")" "1"
assert_eq "(d8c) bellows-log sanitizes session_id marker path" "$(find "$TMP_ROOT" -maxdepth 2 -name '.session-start-*' | wc -l | tr -d ' ')" "0"

# (d9) bellows-log.sh handles stdin JSON payload with unknown additive fields
H_D9="$TMP_ROOT/h_d9"
printf '{"tool_name":"Skill","tool_input":{"skill":"start","extra_additive":123},"tool_response":{"is_error":false},"session_id":"s9","cwd":"/tmp/demo","schema_version":"1","unknown_top":"xyz"}\n' \
  | (HOME="$H_D9" bash "$PLUGIN_DIR/hooks/bellows-log.sh")
assert_eq "(d9a) bellows-log stdin JSON writes 1 valid row" "$(check_jsonl_all_valid "$H_D9/.code-forge/usage.jsonl")" "1"
assert_contains "(d9b) bellows-log stdin JSON captures skill name" "$(cat "$H_D9/.code-forge/usage.jsonl")" '"name":"start"'
assert_not_contains "(d9c) bellows-log never bumps schema_version" "$(cat "$H_D9/.code-forge/usage.jsonl")" '"schema_version":"2"'

# (d10) bellows-log.sh ignores SessionStart stdin payload
H_D10="$TMP_ROOT/h_d10"
printf '{"hook_event_name":"SessionStart","session_id":"s10"}\n' | (HOME="$H_D10" bash "$PLUGIN_DIR/hooks/bellows-log.sh")
assert_eq "(d10) bellows-log ignores SessionStart payload" "$([ -f "$H_D10/.code-forge/usage.jsonl" ] && echo wrote || echo clean)" "clean"

# (d11) auto-flow-trigger.sh C0 wrapup_hint works on Linux/GNU end-to-end
P_D11="$TMP_ROOT/d11"
mkdir -p "$P_D11/.claude/state" "$TMP_ROOT/bin_d11"
H_D11_TS="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf '{"wrapup_hint":{"ts":"%s"}}\n' "$H_D11_TS" > "$P_D11/.claude/state/route.json"
cat > "$TMP_ROOT/bin_d11/jq" <<'JQWRAP'
#!/bin/bash
exec python3 -B -c '
import json, sys
args = sys.argv[1:]
expr = [a for a in args if a not in ("-r", "-e", "-c")][0]
files = [a for a in args if a not in ("-r", "-e", "-c")][1:]
if files:
    with open(files[0], "r", encoding="utf-8") as f:
        d = json.load(f)
else:
    d = json.load(sys.stdin)
if expr == ".prompt // empty":
    print(d.get("prompt") or "")
elif expr == ".session_id // empty":
    print(d.get("session_id") or "")
elif expr == ".wrapup_hint.ts // empty":
    wh = d.get("wrapup_hint") or {}
    print(wh.get("ts") or "")
' "$@"
JQWRAP
chmod +x "$TMP_ROOT/bin_d11/jq"
D11_OUT="$(cd "$P_D11" && PATH="$TMP_ROOT/bin_d11:$PATH" HOME="$TMP_ROOT/h_d11" bash "$PLUGIN_DIR/hooks/auto-flow-trigger.sh" <<< '{"prompt":"hello world test","session_id":"s11"}')"
assert_contains "(d11) auto-flow-trigger C0 delivers wrapup_hint on Linux" "$D11_OUT" "progress 정리 또는 /handoff"

echo ""
echo "=== (e) concurrent append safety to quality.jsonl ==="

# (e1) 12 concurrent quality-gate.sh writers
P_E1="$TMP_ROOT/e1"
init_git_repo "$P_E1"
mkdir -p "$P_E1/node_modules/.bin" "$P_E1/.claude/state"
printf '#!/bin/bash\nexit 0\n' > "$P_E1/node_modules/.bin/eslint"
printf '#!/bin/bash\nexit 0\n' > "$P_E1/node_modules/.bin/tsc"
chmod +x "$P_E1/node_modules/.bin/eslint" "$P_E1/node_modules/.bin/tsc"
echo "export default [];" > "$P_E1/eslint.config.js"
echo '{}' > "$P_E1/tsconfig.json"
echo "const a = 1;" > "$P_E1/types.ts"
git -C "$P_E1" add . && git -C "$P_E1" commit -q -m init
echo "const a = 2;" > "$P_E1/types.ts"

for i in $(seq 1 12); do
  (cd "$P_E1" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="conc-$i" HOME="$TMP_ROOT/h_e1_$i" bash "$PLUGIN_DIR/hooks/quality-gate.sh" 2>/dev/null) &
done
wait
E1_COUNT="$(check_jsonl_all_valid "$P_E1/.claude/state/quality.jsonl" 2>/dev/null || echo "INVALID")"
assert_eq "(e1) 12 concurrent quality-gate runs produce 24 valid JSONL lines" "$E1_COUNT" "24"

# (e2) concurrent quality-gate.sh appends + session-init.sh GC
P_E2="$TMP_ROOT/e2"
init_git_repo "$P_E2"
mkdir -p "$P_E2/node_modules/.bin" "$P_E2/.claude/state"
printf '#!/bin/bash\nexit 0\n' > "$P_E2/node_modules/.bin/eslint"
chmod +x "$P_E2/node_modules/.bin/eslint"
echo "export default [];" > "$P_E2/eslint.config.js"
echo "const a = 1;" > "$P_E2/types.js"
git -C "$P_E2" add . && git -C "$P_E2" commit -q -m init
echo "const a = 2;" > "$P_E2/types.js"
{
  for i in $(seq 1 5); do
    printf '{"ts":"%s","sid":"old-%s","type":"eslint","status":"pass","detail":"old-%s"}\n' "$OLD_TS" "$i" "$i"
  done
  printf '{"ts":"%s","sid":"keep-me","type":"eslint","status":"pass","detail":"keep-recent"}\n' "$RECENT_TS"
} > "$P_E2/.claude/state/quality.jsonl"

for i in $(seq 1 8); do
  (cd "$P_E2" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_SESSION_ID="mix-$i" HOME="$TMP_ROOT/h_e2_$i" bash "$PLUGIN_DIR/hooks/quality-gate.sh" 2>/dev/null) &
done
for i in $(seq 1 4); do
  (cd "$P_E2" && CLAUDE_PLUGIN_ROOT="$PLUGIN_DIR" CLAUDE_CWD="$P_E2" HOME="$TMP_ROOT/h_e2g_$i" bash "$PLUGIN_DIR/hooks/session-init.sh" </dev/null >/dev/null 2>&1) &
done
wait

E2_TOTAL=$(python3 -B -c '
import json, os, sys
state_dir = sys.argv[1]
total = 0
details = set()
for name in ("quality.jsonl", "quality.archive.jsonl"):
    p = os.path.join(state_dir, name)
    if not os.path.exists(p):
        continue
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if not line:
                continue
            obj = json.loads(line)
            total += 1
            if "sid" in obj:
                details.add(obj["sid"])
missing = []
for i in range(1, 6):
    if f"old-{i}" not in details:
        missing.append(f"old-{i}")
if "keep-me" not in details:
    missing.append("keep-me")
for i in range(1, 9):
    if f"mix-{i}" not in details:
        missing.append(f"mix-{i}")
print(str(total) + ":" + chr(44).join(missing))
' "$P_E2/.claude/state" 2>/dev/null || echo "ERR:INVALID")
assert_eq "(e2) concurrent writers + GC keep all 14 rows valid across active+archive" "$E2_TOTAL" "14:"

echo ""
echo "=== Summary: PASS=$PASS FAIL=$FAIL ==="
[ "$FAIL" -eq 0 ]
