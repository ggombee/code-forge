#!/bin/bash
# session-init.sh — 세션 시작 훅 (SessionStart)
#   1) 플러그인 자동 업데이트 (dev 레포 git 설치본 한정 — 서브셸 격리)
#   2) 프로젝트 컨텍스트/notepad/progress/REFLECT 주입 (★항상 실행)
#
# 2026-06-12 수리 (FORGE_MASTERPLAN 3단계, must_fix 3):
#   마켓플레이스 설치본(캐시)엔 .git이 없는데 구버전은 .git 부재 시 3줄 만에 exit 0 —
#   아래 주입 블록 전체가 배포 환경에서 역사상 한 번도 발화하지 않았다 (이번 조사 최대 발견).
#   업데이트 로직의 어떤 실패/조기 종료도 주입을 막지 않도록 서브셸 함수로 격리.

set -euo pipefail

PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
PLUGIN_JSON="$PLUGIN_ROOT/.claude-plugin/plugin.json"
CACHE_FILE="$PLUGIN_ROOT/.plugin-cache-version"

# 현재 로컬 버전
LOCAL_VERSION=$(grep -o '"version": *"[^"]*"' "$PLUGIN_JSON" | head -1 | grep -o '[0-9][0-9.]*')

# SessionStart stdin 페이로드 (transcript_path 등 — tty면 수동 실행이므로 스킵)
HOOK_INPUT=""
if [ ! -t 0 ]; then
  HOOK_INPUT=$(cat 2>/dev/null || true)
fi

# 네트워크 호출 시간 제한 (2026-06-14): git fetch/pull이 느린/끊긴 remote에서
# 무한 대기하면 SessionStart 자체가 멈춰 주입이 지연된다. timeout/gtimeout 있으면 사용,
# 없으면(macOS 기본) background + watchdog kill로 이식성 확보. set -e 안전(모든 실패 || 흡수).
run_bounded() {
  local secs="$1"; shift
  local rc=0
  if command -v timeout >/dev/null 2>&1; then
    timeout "$secs" "$@" || rc=$?
    return "$rc"
  fi
  if command -v gtimeout >/dev/null 2>&1; then
    gtimeout "$secs" "$@" || rc=$?
    return "$rc"
  fi
  "$@" &
  local pid=$!
  ( sleep "$secs"; kill "$pid" 2>/dev/null ) &
  local wd=$!
  wait "$pid" 2>/dev/null || rc=$?
  kill "$wd" 2>/dev/null || true
  wait "$wd" 2>/dev/null || true
  return "$rc"
}

# ─────────────────────────────────────────────
# 1. 플러그인 자동 업데이트 — 서브셸 ( ) 격리:
#    exit는 서브셸만 끝내고, cd도 본 셸에 누출되지 않는다
# ─────────────────────────────────────────────
run_auto_update() (
  # git repo가 아니면 스킵 (마켓플레이스 캐시 설치본 — 업데이트는 plugin update가 담당)
  [ -d "$PLUGIN_ROOT/.git" ] || exit 0

  cd "$PLUGIN_ROOT"

  # remote 확인 (실패/타임아웃 시 무시 — 10초 상한)
  run_bounded 10 git fetch origin --quiet 2>/dev/null || exit 0

  LOCAL_HEAD=$(git rev-parse HEAD 2>/dev/null || echo "")
  REMOTE_HEAD=$(git rev-parse origin/main 2>/dev/null || echo "")
  { [ -z "$LOCAL_HEAD" ] || [ -z "$REMOTE_HEAD" ]; } && exit 0

  # 이미 최신이면 캐시 버전만 갱신
  if [ "$LOCAL_HEAD" = "$REMOTE_HEAD" ]; then
    echo "$LOCAL_VERSION" > "$CACHE_FILE"
    exit 0
  fi

  # 로컬 변경사항이 있으면 업데이트 스킵 (사용자가 수정 중일 수 있음)
  if ! git diff --quiet 2>/dev/null || ! git diff --cached --quiet 2>/dev/null; then
    exit 0
  fi

  # ff-only 실패 (conflict) → 강제 업데이트하지 않고 스킵 (15초 상한)
  run_bounded 15 git pull origin main --ff-only --quiet 2>/dev/null || exit 0

  NEW_VERSION=$(grep -o '"version": *"[^"]*"' "$PLUGIN_JSON" | head -1 | grep -o '[0-9][0-9.]*')
  PREV_VERSION="${LOCAL_VERSION}"
  if [ -f "$CACHE_FILE" ]; then
    PREV_VERSION=$(cat "$CACHE_FILE" 2>/dev/null || echo "$LOCAL_VERSION")
  fi

  if [ "$PREV_VERSION" != "$NEW_VERSION" ]; then
    echo "⚡ code-forge updated: v${PREV_VERSION} → v${NEW_VERSION}"
    CHANGES=$(git log --oneline "${LOCAL_HEAD}..HEAD" --no-decorate 2>/dev/null | head -5)
    if [ -n "$CHANGES" ]; then
      echo ""
      echo "Changes:"
      echo "$CHANGES"
    fi
  fi

  echo "$NEW_VERSION" > "$CACHE_FILE"
)
run_auto_update || true

# ─────────────────────────────────────────────
# 프로젝트 에이전트 재컴파일 알림
# ─────────────────────────────────────────────

WORK_DIR_CHECK="${CLAUDE_CWD:-$(pwd)}"
LOCAL_MD="$WORK_DIR_CHECK/.claude/code-forge.local.md"

if [ -f "$LOCAL_MD" ]; then
  PROJECT_CF_VERSION=$(grep -o 'version: *[0-9][0-9.]*' "$LOCAL_MD" | head -1 | grep -o '[0-9][0-9.]*' 2>/dev/null || echo "")
  CURRENT_CF_VERSION=$(grep -o '"version": *"[^"]*"' "$PLUGIN_JSON" | head -1 | grep -o '[0-9][0-9.]*')

  if [ -n "$PROJECT_CF_VERSION" ] && [ "$PROJECT_CF_VERSION" != "$CURRENT_CF_VERSION" ]; then
    echo ""
    echo "--- code-forge updated: v${PROJECT_CF_VERSION} → v${CURRENT_CF_VERSION} ---"
    echo ""
    echo "프로젝트 AGENTS.md·CLAUDE.md의 code-forge 관련 안내가 새 버전과 맞는지 확인하세요."
    echo "이 알림은 예전 /setup이 남긴 .claude/code-forge.local.md 기준입니다. 확인 후 그 파일을 지우면 다시 뜨지 않습니다."

    # Smith 프로젝트 에이전트가 있으면 재컴파일도 안내
    if [ -d "$WORK_DIR_CHECK/.agents/agents" ]; then
      echo "프로젝트 에이전트도 재컴파일이 필요합니다: /code-forge:smith-build --project"
    fi

    echo "---"
  fi
fi

# ─────────────────────────────────────────────
# 설치된 스킬의 미커밋 변경 알림 (판이 갈라지지 않게)
# ─────────────────────────────────────────────
# 플러그인 설치본이 Git 작업 폴더(로컬 클론)이거나 ~/.claude/skills 항목이 Git 작업 폴더를
# 가리킬 때만 본다. 마켓플레이스 캐시처럼 Git이 아니면 조용히 넘어간다.
list_dirty_skills() {
  local seen=" " dir out
  for dir in "$PLUGIN_ROOT/skills" "$HOME"/.claude/skills/*; do
    [ -d "$dir" ] || continue
    dir=$(cd "$dir" 2>/dev/null && pwd -P) || continue
    case "$seen" in *" $dir "*) continue ;; esac
    seen="$seen$dir "
    git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1 || continue
    out=$(git -C "$dir" status --porcelain -- . 2>/dev/null) || continue
    if [ -n "$out" ]; then
      printf -- '- %s\n' "$dir"
      printf '%s\n' "$out" | head -5
    fi
  done
}
DIRTY_SKILLS=$(list_dirty_skills || true)
if [ -n "$DIRTY_SKILLS" ]; then
  echo ""
  echo "--- 설치된 스킬에 미커밋 변경이 있습니다. 열린 세션마다 동작이 달라질 수 있습니다 ---"
  echo "$DIRTY_SKILLS"
  echo "---"
fi

# ─────────────────────────────────────────────
# 프로젝트 컨텍스트 주입 (Claude additionalContext)
# ─────────────────────────────────────────────
# 디폴트: full — git changed files + stack 정보까지 (현행 유지)
# brief 모드 (opt-in): FORGE_INIT_BRIEF=1 시 project + branch + uncommitted count만
# (2026-05-17 redesign G2: opt-in brief 추가, 정보 자체는 보존)

# 작업 디렉토리 (플러그인이 아닌 사용자 프로젝트 기준)
WORK_DIR="${CLAUDE_CWD:-$(pwd)}"
FORGE_BRIEF="${FORGE_INIT_BRIEF:-0}"
PROJECT_ROOT=$(git -C "$WORK_DIR" rev-parse --show-toplevel 2>/dev/null || true)

echo ""
echo "=== Project Context ==="

# Git 프로젝트 정보
if [ -n "$PROJECT_ROOT" ]; then
  PROJECT_NAME=$(basename "$PROJECT_ROOT")
  BRANCH=$(git -C "$PROJECT_ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "unknown")
  UNCOMMITTED_COUNT=$(git -C "$PROJECT_ROOT" status --porcelain 2>/dev/null | wc -l | tr -d ' ')

  echo "Project: $PROJECT_NAME"
  echo "Branch: $BRANCH"
  echo "Uncommitted files: $UNCOMMITTED_COUNT"

  if [ "$UNCOMMITTED_COUNT" -gt 0 ] && [ "$FORGE_BRIEF" != "1" ]; then
    echo "Changed files (max 10):"
    git -C "$PROJECT_ROOT" status --porcelain 2>/dev/null | sed -n '1,10p' | while IFS= read -r line; do
      echo "  $line"
    done
    if [ "$UNCOMMITTED_COUNT" -gt 10 ]; then
      echo "  ... and $((UNCOMMITTED_COUNT - 10)) more"
    fi
  fi
else
  echo "Project: $(basename "$WORK_DIR") (not a git repo)"
fi

# profile.json 스택 정보 (brief 모드에서 스킵 — `/start` 진입 시 lazy load)
if [ "$FORGE_BRIEF" != "1" ]; then
  PROFILE_JSON="$WORK_DIR/.claude/profile.json"
  if [ ! -f "$PROFILE_JSON" ]; then
    # .agents/ 하위도 탐색
    PROFILE_JSON="$WORK_DIR/.agents/profile.json"
  fi

  if [ -f "$PROFILE_JSON" ]; then
    echo ""
    echo "Stack (from profile.json):"
    # framework, styling, state 필드 파싱 (외부 도구 없이 grep 사용)
    FRAMEWORK=$(grep -o '"framework": *"[^"]*"' "$PROFILE_JSON" | grep -o '"[^"]*"$' | tr -d '"' 2>/dev/null || echo "")
    STYLING=$(grep -o '"styling": *"[^"]*"' "$PROFILE_JSON" | grep -o '"[^"]*"$' | tr -d '"' 2>/dev/null || echo "")
    STATE=$(grep -o '"state": *"[^"]*"' "$PROFILE_JSON" | grep -o '"[^"]*"$' | tr -d '"' 2>/dev/null || echo "")
    TESTING=$(grep -o '"testing": *"[^"]*"' "$PROFILE_JSON" | grep -o '"[^"]*"$' | tr -d '"' 2>/dev/null || echo "")

    [ -n "$FRAMEWORK" ] && echo "  framework: $FRAMEWORK"
    [ -n "$STYLING" ]   && echo "  styling: $STYLING"
    [ -n "$STATE" ]     && echo "  state: $STATE"
    [ -n "$TESTING" ]   && echo "  testing: $TESTING"
  fi
fi

echo "======================="

# ─────────────────────────────────────────────
# notepad.md 주입 (세션 간 작업 메모, 옵션)
# 계약: docs/contracts/state-schema.md §3
# ─────────────────────────────────────────────

NOTEPAD_FILE="$WORK_DIR/.claude/state/notepad.md"
if [ -f "$NOTEPAD_FILE" ]; then
  NOTEPAD_SIZE=$(wc -l < "$NOTEPAD_FILE" 2>/dev/null || echo 0)
  if [ "$NOTEPAD_SIZE" -gt 0 ] && [ "$NOTEPAD_SIZE" -le 100 ]; then
    echo ""
    echo "=== Session Notepad (.claude/state/notepad.md) ==="
    cat "$NOTEPAD_FILE"
    echo "=== /Notepad ==="
  elif [ "$NOTEPAD_SIZE" -gt 100 ]; then
    echo ""
    echo "[code-forge] notepad.md ${NOTEPAD_SIZE}줄 초과 — 앞 100줄만 주입"
    echo "=== Session Notepad (truncated) ==="
    head -100 "$NOTEPAD_FILE"
    echo "=== /Notepad ==="
  fi
fi

# ─────────────────────────────────────────────
# Automatic resume reads only the worktree's default checkpoint.
# An explicit handoff path is read by the receiving agent, not discovered here.
# Contract: docs/contracts/state-schema.md §5.
# ─────────────────────────────────────────────

PROGRESS_FILE="$PROJECT_ROOT/.claude/state/progress.md"
if [ -n "$PROJECT_ROOT" ] && [ -f "$PROGRESS_FILE" ] \
  && [ ! -L "$PROJECT_ROOT/.claude" ] && [ ! -L "$PROJECT_ROOT/.claude/state" ] && [ ! -L "$PROGRESS_FILE" ]; then
  PROGRESS=$(awk '
    function save() {
      if (phase && next_step) previous = block
    }
    /^##[[:space:]]/ {
      if (current) exit
      save()
      current = ($0 ~ /^## ★ CURRENT([[:space:]]|$)/)
      block = ""
      phase = next_step = 0
    }
    block != "" || /^##[[:space:]]/ { block = block $0 "\n" }
    /^\*\*phase\*\*:[[:space:]]*[^[:space:]]/ { phase = 1 }
    /^\*\*next\*\*:[[:space:]]*[^[:space:]]/ { next_step = 1 }
    END {
      if (current) printf "%s", block
      else {
        save()
        printf "%s", previous
      }
    }
  ' "$PROGRESS_FILE" || true)
  if [ -n "$PROGRESS" ]; then
    echo ""
    if [[ "${PROGRESS%%$'\n'*}" =~ ^"## ★ CURRENT"([[:space:]]|$) ]]; then
      RECORDED_WORKTREE=$(printf '%s\n' "$PROGRESS" | sed -n 's/^\*\*worktree\*\*: //p')
      RECORDED_BRANCH=$(printf '%s\n' "$PROGRESS" | sed -n 's/^\*\*branch\*\*: //p')
      RECORDED_HEAD=$(printf '%s\n' "$PROGRESS" | sed -n 's/^\*\*head\*\*: //p')
      RECORDED_PHASE=$(printf '%s\n' "$PROGRESS" | sed -n 's/^\*\*phase\*\*: //p')
      RECORDED_NEXT=$(printf '%s\n' "$PROGRESS" | sed -n 's/^\*\*next\*\*: //p')
      CURRENT_HEAD=$(git -C "$PROJECT_ROOT" rev-parse --verify HEAD 2>/dev/null || true)
      if [ -z "$CURRENT_HEAD" ] || [ "$RECORDED_WORKTREE" != "$PROJECT_ROOT" ] \
        || [ "$RECORDED_BRANCH" != "$BRANCH" ] || [ "$RECORDED_HEAD" != "$CURRENT_HEAD" ]; then
        echo "=== Previous Progress (reference only: worktree, branch, or HEAD differs or is unknown) ==="
      elif [ "$RECORDED_PHASE" = "DONE" ]; then
        echo "=== Completed Progress (reference only) ==="
      elif [ -z "$RECORDED_PHASE" ] || [ -z "$RECORDED_NEXT" ]; then
        echo "=== Previous Progress (reference only: missing phase or next step) ==="
      else
        echo "=== Active Progress (.claude/state/progress.md) ==="
      fi
    else
      echo "=== Previous Progress (reference only: legacy checkpoint without verified Git identity) ==="
    fi
    printf '%s\n' "$PROGRESS"
    echo "=== /Progress ==="
    echo "[code-forge] 이전 검사 기록은 참고용입니다. 현재 변경 범위의 검사를 확인하세요."
  fi
elif [ -n "$PROJECT_ROOT" ]; then
  echo ""
  echo '[code-forge] 기본 progress 없음 — 지정된 체크포인트가 있다면 해당 경로에서 CURRENT를 확인하세요.'
fi

# ─────────────────────────────────────────────
# REFLECT flag 감지 (quality-gate.sh 실패 연동)
# 계약: docs/contracts/state-schema.md §1
# ─────────────────────────────────────────────

FLAG_FILE="$WORK_DIR/.claude/state/reflect.flag"

# 구버전 경로 migration (.claude/temp/reflect-required.flag → .claude/state/reflect.flag)
LEGACY_FLAG="$WORK_DIR/.claude/temp/reflect-required.flag"
if [ -f "$LEGACY_FLAG" ] && [ ! -f "$FLAG_FILE" ]; then
  mkdir -p "$WORK_DIR/.claude/state" 2>/dev/null
  mv "$LEGACY_FLAG" "$FLAG_FILE" 2>/dev/null
fi

if [ -f "$FLAG_FILE" ]; then
  # 사용자 ack 확인 — 있으면 주입 스킵
  if grep -q "^ack:" "$FLAG_FILE" 2>/dev/null; then
    ACK_REASON=$(grep "^ack:" "$FLAG_FILE" | head -1 | sed 's/^ack: *//')
    echo ""
    echo "[code-forge] REFLECT flag ack됨: $ACK_REASON"
  elif FLAG_MTIME=$(stat -f %m "$FLAG_FILE" 2>/dev/null || stat -c %Y "$FLAG_FILE" 2>/dev/null || echo 0) \
    && [ "$FLAG_MTIME" -gt 0 ] && [ $(( $(date +%s) - FLAG_MTIME )) -gt 259200 ]; then
    # 72시간 넘게 방치된 flag — 33줄 전체 대신 1줄 축약 (자동 삭제는 하지 않음)
    FLAG_AGE_DAYS=$(( ( $(date +%s) - FLAG_MTIME ) / 86400 ))
    echo ""
    echo "[code-forge] ⚠️ REFLECT flag ${FLAG_AGE_DAYS}일째 방치 — 품질 검증 실패가 미해소 상태. 재검증(파일 수정 후 턴 종료) 또는 'ack: <이유>' / rm $FLAG_FILE 로 정리 권장"
  else
    FLAG_SUMMARY=$(head -15 "$FLAG_FILE" 2>/dev/null || echo "[flag read error]")
    cat <<REFLECT_EOF

================================================
[REFLECT REQUIRED] 이전 턴 품질 검증 실패
thinking-model.md ADAPT 단계를 우선 실행:
  1. 실패한 파일 Read → 증상 파악
  2. 근인 분석 → 교정안 수립
  3. 수정 → quality-gate 재실행
  4. 통과 시 flag 자동 삭제

우회: rm $FLAG_FILE
또는 본문에 'ack: <이유>' 추가

--- flag 요약 ---
$FLAG_SUMMARY
================================================
REFLECT_EOF
  fi
fi

# Whetstone 초안 대기 보고 (1줄 — state-schema §7, 마스터플랜 5단계. 채택은 사람이)
WHET_DIR="$WORK_DIR/.claude/state/whetstone"
if [ -d "$WHET_DIR" ]; then
  WHET_DRAFTS=$(grep -l '^status: draft' "$WHET_DIR"/*.md 2>/dev/null | wc -l | tr -d ' ' || true)
  WHET_DRAFTS="${WHET_DRAFTS:-0}"
  if [ "$WHET_DRAFTS" -gt 0 ]; then
    echo ""
    echo "[code-forge] Whetstone 규칙 초안 ${WHET_DRAFTS}건 대기 — /forge-status로 검토 (status를 accepted/rejected로)"
  fi
fi

# 잠금 파일을 쥔 채 명령을 돌린다. flock 명령이 없으면(macOS 기본) python3로 같은 잠금을 잡는다.
# 잠금을 못 잡으면 건너뛴다 — 정리는 다음 세션 시작 때 다시 한다.
with_state_lock() {
  local lock_file="$1"; shift
  [ -L "$lock_file" ] && return 0
  (
    if command -v flock >/dev/null 2>&1; then
      flock -x 9
    else
      python3 -B -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)'
    fi && "$@"
  ) 2>/dev/null 9>>"$lock_file" || true
}

# quality.jsonl GC (7일 경과 엔트리 → archive 이동, 10MB 초과 시 앞쪽 절반 archive)
# 계약: docs/contracts/state-schema.md §2
# 2026-06-12 수리 2건:
#   - 3-인자 match()는 gawk 전용 — macOS BSD awk에서 매번 에러로 GC가 영구 무동작이었음 → POSIX match+substr
#   - 삭제 → quality.archive.jsonl append로 변경: 반복 패턴 히스토리는 Whetstone(마스터플랜 5단계)의
#     입력 데이터라 유실 금지 (정보보존 원칙). 활성 파일만 가볍게 유지
# symlink 방어 + flock 직렬화 + mktemp: state dir 밖 쓰기 및 동시 append 유실 방지.
STATE_DIR_GC="$WORK_DIR/.claude/state"
JSONL_FILE="$STATE_DIR_GC/quality.jsonl"
ARCHIVE_FILE="$STATE_DIR_GC/quality.archive.jsonl"
run_quality_gc() {
  local tmp_file size total half cutoff
  if [ -L "$STATE_DIR_GC" ] || [ -L "$JSONL_FILE" ] || [ -L "$ARCHIVE_FILE" ]; then
    return 0
  fi
  [ -f "$JSONL_FILE" ] || return 0
  size=$(wc -c < "$JSONL_FILE" 2>/dev/null | tr -d ' ' || echo 0)
  # 10MB = 10485760
  if [ "${size:-0}" -gt 10485760 ]; then
    total=$(wc -l < "$JSONL_FILE" | tr -d ' ')
    half=$((total / 2))
    tmp_file=$(mktemp "$STATE_DIR_GC/.quality.jsonl.tmp.XXXXXX" 2>/dev/null || echo "")
    if [ -n "$tmp_file" ]; then
      if head -n "$((total - half))" "$JSONL_FILE" >> "$ARCHIVE_FILE" 2>/dev/null \
        && tail -n "$half" "$JSONL_FILE" > "$tmp_file" 2>/dev/null; then
        mv "$tmp_file" "$JSONL_FILE"
      else
        rm -f "$tmp_file"
      fi
    fi
  fi
  # 7일 경과 → archive (best-effort, 포맷 가정. ts 없는 줄도 archive로 — 유실 0)
  cutoff=$(date -u -v-7d +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || date -u -d '7 days ago' +"%Y-%m-%dT%H:%M:%SZ" 2>/dev/null || true)
  if [ -n "$cutoff" ]; then
    tmp_file=$(mktemp "$STATE_DIR_GC/.quality.jsonl.tmp.XXXXXX" 2>/dev/null || echo "")
    if [ -n "$tmp_file" ]; then
      if awk -v cutoff="$cutoff" -v arch="$ARCHIVE_FILE" '{
        if (match($0, /"ts":"[^"]*"/)) {
          ts = substr($0, RSTART + 6, RLENGTH - 7)
          if (ts >= cutoff) { print } else { print >> arch }
        } else { print >> arch }
      }' "$JSONL_FILE" > "$tmp_file" 2>/dev/null; then
        mv "$tmp_file" "$JSONL_FILE"
      else
        rm -f "$tmp_file"
      fi
    fi
  fi
  return 0
}
if [ -d "$STATE_DIR_GC" ] && [ ! -L "$STATE_DIR_GC" ] && [ -f "$JSONL_FILE" ]; then
  with_state_lock "$STATE_DIR_GC/.quality.jsonl.lock" run_quality_gc
fi

# progress-archive.md 무한 누적 방지 (F3, 2026-06-14 — HISTORY:868)
# 기존 progress-archive.md는 참고용 히스토리이며 자동 주입하지 않는다.
# 10MB 초과 시 앞쪽 절반을 .old.md로 회전 — 삭제 아님, "완전 히스토리 보존" 의도 유지.
PA_FILE="$STATE_DIR_GC/progress-archive.md"
PA_OLD="$STATE_DIR_GC/progress-archive.old.md"
run_pa_gc() {
  local pa_size pa_total pa_half pa_tmp
  if [ -L "$STATE_DIR_GC" ] || [ -L "$PA_FILE" ] || [ -L "$PA_OLD" ]; then
    return 0
  fi
  [ -f "$PA_FILE" ] || return 0
  pa_size=$(wc -c < "$PA_FILE" 2>/dev/null | tr -d ' ' || echo 0)
  if [ "${pa_size:-0}" -gt 10485760 ]; then
    pa_total=$(wc -l < "$PA_FILE" | tr -d ' ')
    pa_half=$((pa_total / 2))
    pa_tmp=$(mktemp "$STATE_DIR_GC/.progress-archive.tmp.XXXXXX" 2>/dev/null || echo "")
    if [ -n "$pa_tmp" ]; then
      if head -n "$((pa_total - pa_half))" "$PA_FILE" >> "$PA_OLD" 2>/dev/null \
        && tail -n "$pa_half" "$PA_FILE" > "$pa_tmp" 2>/dev/null; then
        mv "$pa_tmp" "$PA_FILE"
      else
        rm -f "$pa_tmp"
      fi
    fi
  fi
  return 0
}
if [ -d "$STATE_DIR_GC" ] && [ ! -L "$STATE_DIR_GC" ] && [ -f "$PA_FILE" ]; then
  with_state_lock "$STATE_DIR_GC/.progress-archive.lock" run_pa_gc
fi

# ─────────────────────────────────────────────
# model_version → route.json (HUD 버전 표시의 producer — 마스터플랜 4단계 전제 배선)
# 실측(2026-06-12): SessionStart/Stop stdin 페이로드에 model 필드 없음(공식 문서) →
# transcript에서 마지막 assistant 메시지의 .message.model 추출 (resume/clear/compact 시 존재,
# 신규 세션은 transcript가 비어 있으므로 graceful skip — 다음 세션부터 채워짐)
# ─────────────────────────────────────────────
FORGE_BIN="$PLUGIN_ROOT/bin/forge"
if [ -n "$HOOK_INPUT" ] && [ -x "$FORGE_BIN" ] && command -v jq >/dev/null 2>&1; then
  TRANSCRIPT=$(echo "$HOOK_INPUT" | jq -r '.transcript_path // empty' 2>/dev/null || echo "")
  if [ -n "$TRANSCRIPT" ] && [ -f "$TRANSCRIPT" ]; then
    MODEL_VER=$(tail -50 "$TRANSCRIPT" 2>/dev/null \
      | jq -r 'select(.message.model? // empty != "") | .message.model' 2>/dev/null \
      | tail -1 || echo "")
    if [ -n "$MODEL_VER" ]; then
      jq -n -c --arg mv "$MODEL_VER" '{"model_version":$mv,"producer":"session-init"}' \
        | "$FORGE_BIN" emit-event >/dev/null 2>&1 || true
    fi
  fi
fi
