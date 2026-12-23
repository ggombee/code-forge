---
name: start
description: 새 결함 수정과 기능 구현을 MD 파일 또는 텍스트로 받아 경로별 준비, 구현, 실제 호출자 검증을 거쳐 커밋·PR까지 진행한다. push·PR 제한은 로컬 규칙이 있으면 따른다. "이거 만들어줘", "기능 구현해줘", "이 버그 고쳐줘", "작업 시작하자", "이 티켓 진행해줘" 등 코드 작업 착수 발화에 사용. 이미 준비된 명세의 검증이나 "테스트 돌려줘"는 test가 맡는다.
category: workflow
---

# /start — 작업 시작부터 완료까지

> **참조:** 구현 시 `rules/build-guide.md`, 완료 후 검증 시 `rules/review-guide.md`

새 결함 수정과 기능 구현을 MD 파일 또는 자유 텍스트로 받아 경로별 준비 → 구현 → 실제 호출자 검증 → 커밋 → PR까지 진행한다. push·PR을 제한하는 로컬 규칙(사용자·저장소 지침)이 있으면 그 규칙을 따른다. 이미 준비된 명세의 검증과 테스트 실행 요청은 `/test`가 맡는다.

**루프 위임 (최우선 분기)**:
- `--plan-only`가 아닌 상태에서 `forge-loop`가 설치돼 있고(`command -v forge-loop`) 현재 작업 폴더에 활성 루프 작업이 있거나(`forge-loop-hint status`) 명세로 끝까지 검증할 결함·기능 요청이면, **이 문서의 나머지 레거시 본문(Phase 1–7)이나 휴면 `flow` CLI 절을 중복 수행하지 않고 즉시 `loop` 스킬로 위임하여 종료한다**.
- `--auto`가 포함된 경우에도 비블로킹 제약(자동 확인·승인 불가 항목 중단 원칙)을 그대로 유지한 채 `loop`로 위임한다.
- **`forge-loop` 미설치 환경이거나 `--plan-only` 요청인 경우에만** 아래 레거시 흐름을 그대로 따른다.

**[즉시 실행]** 위 루프 위임 대상이 아닐 때만 아래 흐름을 바로 실행하세요.

**작업 내용**: $ARGUMENTS

**`--plan-only`**: Phase 1–3의 준비만 수행한다. 스킬이 저장소와 route·progress를 쓰지 않고 외부 도구를 호출하지 않는다. 이미 제공된 자료만 읽고 계획을 반환한다. 이 제한은 위의 루프 위임과 아래의 디자인 도구, flow 호출, 위임 및 상태 기록보다 우선한다.

**`--auto` 모드** (슬랙봇/Channels/Remote Control 호환, 비블로킹):
- `$ARGUMENTS`에 `--auto`가 포함되면 아래 동작:
  - Figma MCP 실패 시: 안내 없이 스킵
  - 디자인 확인 단계: MCP 실패면 스킵
  - 구현 시작 확인(체크포인트 A): LOW/MEDIUM 복잡도 → 자동 Yes / HIGH → 계획만 출력 후 중단. 별도 승인이 필요한 변경과 로컬 규칙이 승인을 요구하는 커밋·게시는 자동 승인하지 않는다.
  - AskUserQuestion 사용 최소화

**참조 규칙**:

- `@${CLAUDE_PLUGIN_ROOT}/instructions/multi-agent/coordination-guide.md` (병렬 실행)
- `@${CLAUDE_PLUGIN_ROOT}/instructions/multi-agent/agent-roster.md` (에이전트 선택)
- `@${CLAUDE_PLUGIN_ROOT}/rules/thinking-model.md` (GROUND→APPLY→VERIFY)

---

## 옵션

| 옵션 | 설명 | 예시 |
|------|------|------|
| (없음) | 준비 → 구현 → 검증 → 커밋 → PR. 로컬 규칙이 있으면 따른다 | `/start feature.md` |
| `--auto` | 비블로킹 모드 (슬랙봇/Channels 호환) | `/start TICKET-123 --auto` |
| `--plan-only` | 분석+계획만 출력하고 멈춤 | `/start feature.md --plan-only` |
| `--no-design` | 디자인 분석 스킵 | `/start "API 엔드포인트 추가" --no-design` |
| `--skip-test` | 테스트 스킵 | `/start style-fix.md --skip-test` |
| `--draft` | Draft PR로 생성 | `/start feature.md --draft` |
| `--no-pr` | 커밋만, PR 생성 안 함 | `/start hotfix.md --no-pr` |

---

## Flow CLI 자동 호출 계약 (2026-05-19 redesign G5)

`/start`는 각 Phase에서 [flow-toolkit](https://github.com/ggombee/flow-toolkit)의 `flow` CLI를 자동 호출하여 5-family 통합을 완성한다. `command -v flow` 실패 시 graceful skip (해당 Phase 본 작업은 정상 진행, flow 호출만 스킵).

| Phase | flow 명령 | 효과 |
|---|---|---|
| 1 (티켓 ID 감지) | `flow workflow start <ticket> --json` | `~/.flow/projects/{repo}/workflows/{id}/state.json` 생성. Codex/Cursor 이어받기 기반 |
| 1-2 (BE URL 감지) | `flow spec capture <URL> --redact --json` | `.policy/api-specs/{endpoint}.md` 생성. type 정의 전 응답 우선 |
| 3 (정책 매트릭스) | `flow tc select <ticket> --json` 또는 `flow policy diff <ticket>` | 영향 TC + 변경 컴포넌트 자동 식별 |
| 5 (검증) | `flow run report` + `flow tc verify --stale` + `flow policy lint` | 사이클 결과 + 메타데이터 stale 검증 |
| 7 (회고) | ~~`flow retro`~~ → `forge whet --draft` | 3회+ 반복 패턴 감지 → 규칙 초안 (2026-06-12 교체 — flow 휴면 의존 제거, §7-1) |

자연어 입력에 티켓 ID 패턴(`[A-Z]+-\d+`) 매칭 시 `hooks/auto-flow-trigger.sh` (UserPromptSubmit hook)가 모델 자율 의존 없이 `flow workflow start` / `flow tc select` 강제 호출.

계약: [`docs/contracts/INTEGRATION.md` §4](../../docs/contracts/INTEGRATION.md), [auto-trigger.md](../../../flow-toolkit/packages/flow-rules/docs/auto-trigger.md).

---

## Phase 1: 입력 분석

### 1-1. 입력 판별

| 패턴 | 판별 | 처리 |
|------|------|------|
| `.md` 확장자 | MD 파일 | 파일 읽기 + front-matter 파싱 |
| `.pen` 확장자 | Pencil 파일 | Pencil MCP로 열기 |
| `figma.com/design/` URL | Figma 링크 | URL에서 fileKey/nodeId 추출 |
| 그 외 | 자유 텍스트 | 그대로 요구사항으로 사용 |

### 1-2. MD 파일 구조 (권장)

```markdown
---
title: 로그인 페이지
figma: https://figma.com/design/{fileKey}?node-id={nodeId}
pencil: design/login.pen
---

## 요구사항
- 이메일/비밀번호 로그인
- 소셜 로그인 (Google, GitHub)

## 수용 조건
- [ ] 이메일 유효성 검사
- [ ] 에러 메시지 표시
```

추출 정보: `title`, `figma`, `pencil`, 요구사항, 수용 조건

### 1-3. 경로별 작업 준비

변경 후보와 직접 호출자의 경로별 지침, 기존 구현, 린트·타입·테스트 설정을 읽고 staged·unstaged·미추적 상태에서 기존 작업과의 충돌을 확인한다. 검증과 권한에 영향이 없는 사소한 모호함은 기존 관례를 따른다.

---

## Phase 2: 디자인 분석

> `--no-design` 옵션이거나 디자인 링크가 없으면 **이 Phase 전체를 스킵**.

### 2-1. 디자인 도구 감지 및 분석

**Pencil (.pen 파일 또는 Pencil URL):**

```
mcp__pencil__get_editor_state()      → 현재 상태
mcp__pencil__open_document(path)     → 파일 열기
mcp__pencil__batch_get(patterns)     → 노드 구조 탐색
mcp__pencil__snapshot_layout()       → 레이아웃 확인
mcp__pencil__get_screenshot()        → 시각적 확인
```

Pencil MCP 미연결 시:
→ "Pencil에서 PNG/PDF로 내보내기 후 이미지 경로를 알려주세요" 안내
→ 이미지 제공 시 vision 에이전트로 분석

**Figma (URL):**

```
URL 파싱: https://figma.com/design/{fileKey}/?node-id={nodeId}
  → nodeId 하이픈(-)을 콜론(:)으로 변환

MCP 호출 순서:
  1. get_metadata   → 구조/스타일/컴포넌트
  2. get_screenshot → 시각적 확인 (MEDIUM 이상)
  3. get_design_context → 코드 변환 시 (HIGH)
```

Figma MCP 미연결 시 → REST API fallback:

```bash
if [ -z "$FIGMA_TOKEN" ]; then
  echo "Figma 분석을 위해 다음 중 하나가 필요합니다:"
  echo "  1. Figma MCP 설정 (.mcp.json)"
  echo "  2. FIGMA_TOKEN 환경변수"
  echo "  3. Figma에서 PNG 내보내기 후 경로 제공"
  exit 0
fi
curl -s -H "X-Figma-Token: $FIGMA_TOKEN" \
  "https://api.figma.com/v1/images/${FILE_KEY}?ids=${NODE_ID}&format=png&scale=2"
curl -s -H "X-Figma-Token: $FIGMA_TOKEN" \
  "https://api.figma.com/v1/files/${FILE_KEY}/nodes?ids=${NODE_ID}&depth=5"
```

**이미지 파일 (PNG/JPG/PDF):**

```typescript
Task(subagent_type = 'vision', model = 'sonnet',
  prompt = '이 디자인 이미지를 분석: 레이아웃, 컴포넌트, 색상, 간격, 상태별 스타일');
```

### 2-2. 복잡도별 분석 깊이

| 복잡도 | 디자인 분석 범위 | MCP 호출 |
|--------|-----------------|----------|
| LOW (1파일, 스타일 변경) | 스크린샷만 확인 | get_screenshot |
| MEDIUM (2-5파일) | 구조 + 스크린샷 | get_metadata → get_screenshot |
| HIGH (5+파일, 새 화면) | 전체 분석 | get_metadata → get_screenshot → get_design_context |

### 2-3. 디자인 분석 체크리스트

- [ ] 전체 레이아웃 (flex/grid, gap, padding)
- [ ] 주요 컴포넌트 목록
- [ ] 색상 팔레트 (semantic color / hex)
- [ ] 타이포그래피 (size, weight, line-height)
- [ ] 상태별 스타일 (기본/hover/active/disabled/selected)
- [ ] 반응형 동작 (있는 경우)

---

## Phase 3: 코드 분석 + 계획

### 3-1. 코드 탐색과 위임

로컬 도구로 충분하면 모델을 추가하지 않는다. 위임이 필요하면 파일 수가 아니라 불확실성·공유 계약·위험으로 판단한다. 정형 탐색에는 빠른 모델, 설계·원인 분석에는 추론형 모델, 독립 검토에는 쟁점에 맞는 역할을 고른다.

### 3-2. 디자인 vs 코드 비교 (디자인 분석이 있을 때)

| 항목 | 디자인 | 코드 | 일치 |
|------|--------|------|:----:|
| {항목} | {값} | {값} | O/X |

**불일치 = 반드시 작업 내용에 포함**

### 3-3. 복잡도 판단

| 복잡도 | 기준 | 전략 |
|--------|------|------|
| **LOW** | 기존 패턴과 기대 동작이 명확함 | 직접 계획·구현 |
| **MEDIUM** | 패턴이나 호출자 영향에 확인할 점이 있음 | 계약과 검사 범위를 확인한 뒤 구현 |
| **HIGH** | 새 공유 계약, 높은 불확실성 또는 되돌리기 어려운 변경 | 구현 전 설계와 위험 검토 |

### 3-3b. 라우팅 권고 + 기록 (2026-06-12, 마스터플랜 4단계)

복잡도 판단 직후 1회, [`references/routing-policy.md`](../../references/routing-policy.md) §5 표로 effort 권고를 정한다. 아래 명령은 `--plan-only`가 아닐 때만 실행한다.

| complexity | effort 권고 | codex reasoning_effort |
|---|---|---|
| LOW | low | low |
| MEDIUM | medium (패턴 불명확 시 high) | medium |
| HIGH | high (새 아키텍처면 xhigh) | high |

```bash
# deep-merge라 quality-gate의 last_gate 등 다른 producer 필드를 지우지 않음 (event-schema.md §1)
echo '{"complexity":"{LOW|MEDIUM|HIGH}","effort_level":"{권고값}","producer":"/start"}' \
  | "${CLAUDE_PLUGIN_ROOT}/bin/forge" emit-event 2>/dev/null || true
```

- **권고 전용** — 메인 세션 effort는 시스템이 못 바꾼다 (/effort는 사용자 전용). 서브에이전트 티어 핀과 codex `reasoning_effort`만 실제 레버.
- 권고는 §3-4 계획 출력의 '라우팅(권고)' 행으로 사용자에게 표시 — 적용 여부는 사용자 선택.

### 3-4. 작업 계획 출력

```markdown
## 작업: {제목}

### 디자인
{Figma/Pencil URL 또는 "없음"}

### 분석 결과
- {레이아웃, 컴포넌트, 패턴}

### 작업 내용
1. {할 일 1}
2. {할 일 2}

### 기대 동작과 범위
- {기대 동작과 보존할 동작}
- {변경할 경로와 제외 범위}

### 라우팅 (권고)
- 복잡도 {LOW|MEDIUM|HIGH} → effort {권고값} (적용은 사용자 선택 — /effort)

### 검증 방법
- {가장 좁은 검사 명령과 미실행 조건}
```

> 현재 세션에서 이어가기 어려운 계획이면 체크포인트 A에서 `/handoff`를 제안한다.

### 3-5. 활성 체크포인트

`--plan-only`에서는 기록하지 않는다. 사용자 지정 활성 체크포인트가 있으면 그 파일의 `## ★ CURRENT`를 읽고 갱신하며 별도 progress를 만들지 않는다. 지정된 체크포인트 없이 여러 세션에 걸쳐 진행하는 작업만 `.claude/state/progress.md`를 사용한다.

재개 시에는 현재 worktree·브랜치·HEAD를 기록과 대조한다. 다르거나 확인되지 않으면 이전 기록은 참고로만 사용한다. 일치해도 이전 검사를 이번 작업의 통과 결과로 재사용하지 않는다.

기존 기록을 보존하고 `CURRENT`만 교체한다. 작업 제목·Git 기준·미커밋 변경 여부·단계·다음 행동·검사 근거·미검증·미결 결정은 [상태 계약 §5](../../docs/contracts/state-schema.md#5-progressmd-작업-체크포인트)의 형식으로 적는다. 중단·인계 시 현재 단계와 다음 행동을 갱신한다.

---

## 진행 방식: 자동 + 확인 질문

**사용자가 각 스킬을 수동으로 호출할 필요 없다.** Claude가 각 Phase를 자동으로 진행하되, 주요 전환점에서 확인 질문을 한다. 사용자가 "Y" 또는 자연어로 동의하면 다음 Phase로 넘어간다.

```
Phase 1-3 → 자동 실행 (분석은 확인 불필요)
  ↓
"계획이 맞나요? 구현을 시작할까요?" ← 체크포인트 A
  ↓ Y
Phase 4 → 자동 실행 (구현)
  ↓
Phase 5 → 자동 실행 (검증+테스트)
  ↓
검증 결과와 회고 보고
  ↓ 필수 검사 통과
Phase 6 → 커밋 → PR (로컬 규칙이 승인을 요구하면 체크포인트 B에서 확인)
```

> `--plan-only`면 계획을 반환하고 체크포인트 A 전에 종료한다.
> `--no-pr`이면 커밋까지만 진행한다. 푸시·PR은 실행하지 않는다.

이미 정한 범위 안의 로컬 테스트·시나리오 실행은 무엇을 돌리는지 한 줄로 알리고 바로 진행한다. 패키지 설치, 외부 호출, 대량 생성, 합의한 기준과 다른 시나리오일 때만 묻는다.

---

## Phase 4: 구현

체크포인트 A에서 사용자 동의 후 진행.

계획에 따라 코드를 구현한다.

공유 계약을 먼저 확정하고, 소유 파일이 겹치지 않는 일만 별도 worktree에서 병렬로 진행한다. 주 담당자가 통합하며, 권고 effort를 실제 적용값으로 보고하지 않는다.

- GROUND에서 관찰한 기존 패턴을 따른다
- 기존 코드와 일관된 스타일 유지
- 디자인 분석 결과와 일치하도록 구현

---

## Phase 5: 검증 + 테스트

구현 완료 후 **자동으로** 검증을 시작한다. 사용자 확인 불필요.

### 5-0. flow CLI 자동 호출 (redesign G5, 2026-05-19)

빌드/린트/타입 검증 전후로 flow-toolkit의 사이클 보고 + 메타데이터 검증을 명시 호출 (위 §"Flow CLI 자동 호출 계약" 참조):

```bash
# flow CLI 설치 시에만 실행. 미설치 환경 graceful skip.
if command -v flow >/dev/null 2>&1; then
  flow run report --cycle "$CYCLE" 2>/dev/null || true       # 사이클 결과 → .policy/runs/{cycle}/report.md
  flow tc verify --stale --json 2>/dev/null || true         # affects.components 메타데이터 stale 확인
  flow policy lint --json 2>/dev/null || true               # .policy/*.json schema 검증
fi
```

→ `.policy/` 디렉토리 없는 프로젝트는 flow가 알아서 스킵. 작업 정보 손실 없음.

### 5-1. 기대 동작과 기존 검사

기대 동작을 바꾸면 그 동작을 단언하는 기존 검사와 직접 호출자 검사를 함께 갱신한다. 파일 이름으로 회귀 위험을 판단하지 않는다. `--skip-test`로 생략한 검사는 검증 보고에 명시한다.

### 5-2. 최종 변경 범위

모든 수정과 자동 포맷이 끝난 후 staged·unstaged diff와 미추적 파일을 착수 상태와 대조한다. 기존 사용자 변경과 이번 작업 범위를 구분한다.

### 5-3. 가장 좁은 프로젝트 검사

최종 상태에서 변경 동작과 직접 호출자를 덮는 가장 좁은 프로젝트 검사를 실행한다. 아래 게이트를 실행할 때는 먼저 그 결과를 읽고, 동일 범위의 검사 명령은 중복 실행하지 않는다. 출력을 줄이기 전에 원래 종료 코드를 확인한다.

### 5-4. 변경 범위 품질 게이트

수동 실행 결과를 현재 작업에서 직접 읽는다.

```bash
bash "${CLAUDE_PLUGIN_ROOT}/lib/quality-gate.sh" --project-root "$(git rev-parse --show-toplevel)"
```

stdout은 `status`, `exit_code`, `changed_files`, `events`를 포함하는 JSON이다. 종료 코드 `0`은 검사한 범위의 통과, `1`은 검사 실패, `2`는 설정 오류·도구 없음·시간 초과·부분 검사, `3`은 적용할 검사 없음이다. `events`의 이유와 제외 파일을 읽고 `2`·`3`을 전체 통과로 합산하지 않는다. 변경 범위 검사만으로 전체 빌드·테스트가 통과했다고 보고하지 않는다.

`1`은 현재 실행에서 원인을 수정하고 재검증한다. `2`·`3`은 필요한 프로젝트 검사를 별도로 수행하거나 미검증 범위와 해결 조건을 보고한다. Stop 래퍼의 종료 코드 0은 검증 결과가 아니다.

### 5-5. 품질 게이트

> 이 게이트를 통과해야만 커밋으로 진행한다.

- 구현이 요구사항과 정확히 맞는가?
- 잠재 버그/보안 이슈는 없는가?
- 회귀나 사이드 이펙트는 없는가?
- 재사용 가능한 기존 코드를 활용했는가?
- 불필요 코드가 정리됐는가?
- **"지금 배포 가능한가?"** — 근거로 답할 수 있는가?

**필수 검사의 실패·미실행·부분 검사는 통과가 아니다.**

### 5-6. 검증 실패 시

실패의 원인을 교정하면 최종 변경 범위를 확인하고 실패한 검사와 교정이 영향을 준 호출 경로를 재검증한다. 환경 제약은 반복 실행하지 말고 이유와 미검증 범위를 보고한다. 같은 원인으로 세 번 실패하면 상황을 보고하고 사용자 판단을 요청한다.

### 5-7. 회고

게시 여부와 무관하게 검증을 마무리할 때 놓친 호출자·조건·검사와 불필요했던 질문·위임·재실행을 확인한다. 관측된 문제가 있을 때만 한 줄씩 남기고, 관측하지 못한 비용을 0으로 적지 않는다.

---

## 체크포인트 B: 로컬 규칙 확인

검증 결과와 회고를 먼저 보고한다. 필수 검사가 실패했거나 미실행·부분 검사이면 커밋하지 않는다. 커밋·push·PR은 제품 기본 흐름이다. 사용자·저장소 지침에 커밋·push·PR 승인 규칙이 있으면 그 규칙을 따르고, 승인이 거절되거나 보류되면 현재 결과에서 종료한다.

---

## Phase 6: 커밋 + PR

### 6-1. 커밋

```bash
# git add . 금지! 수정한 파일만 명시적으로 add
git add {변경 파일 1} {변경 파일 2}
```

**커밋 메시지:**

```
{type}: {변경 내용 요약}

- {세부 변경 1}
- {세부 변경 2}
```

- type: `feat` / `fix` / `refactor` / `style` / `test` / `docs` / `chore`
- 최근 커밋 메시지 스타일(`git log --oneline -5`)과 일관되게

### 6-2. PR 생성

> `--no-pr` 옵션이면 스킵.

```bash
git push -u origin $(git branch --show-current)

gh pr create \
  --title "{type}: {제목}" \
  --body "$(cat <<'EOF'
## Summary
- {변경 내용}

## Test plan
- [ ] lint/build 통과
- [ ] {테스트 결과}
EOF
)"
```

> `--draft` 옵션이면 `--draft` 플래그 추가.
> `gh` CLI 없으면: push 후 PR URL 수동 안내.

---

## Phase 7: 완료 보고

```markdown
## 작업 완료: {제목}

### 검증 결과
- {실행한 검사와 확인한 동작, 실패·미실행·부분 검사 및 사유}

### 커밋
- {해시}: {메시지}

### PR
- {PR URL}
```

### 7-1. Whetstone 회고 스캔 (2026-06-12 마스터플랜 5단계 — 구 flow retro 교체)

작업 사이클 종료 시 quality.jsonl 반복 패턴을 규칙 초안으로. flow CLI 없이 돌고(휴면 의존 제거), **채택은 사람이**:

```bash
"${CLAUDE_PLUGIN_ROOT}/bin/forge" whet --draft 2>/dev/null || true
```

→ quality.jsonl 없으면 graceful skip. 신규 초안이 생기면 완료 보고에 "규칙 초안 N건 대기 (/forge-status로 확인)" 1줄 포함.

> 구 `flow retro` 호출(redesign G5)은 flow CLI 미설치로 영구 no-op이었음 — 마스터플랜 §3 "flow CLI 켜기" 보류 결정에 따라 Whetstone이 회고 골격을 대신한다.

### 7-2. 활성 체크포인트 마무리

작업이 끝났으면 이미 사용하던 `CURRENT`의 `phase`를 `DONE`으로 갱신한다. 남은 미검증이나 별도 승인이 필요한 행동은 그대로 남긴다. 게시 여부와 무관하게 적용하며, 체크포인트가 없는 작업에 기록을 새로 만들거나 기존 기록을 자동 이동·삭제하지 않는다.

---

## 전체 플로우 요약

```
/start feature-login.md

Phase 1-3: 경로별 준비 → 기대 동작·범위·검사 계획
  → --plan-only면 여기서 종료

  ── 체크포인트 A: 구현 착수 ──

Phase 4: 구현 → 필요한 경우 독립 작업 통합
Phase 5: 최종 변경·실제 호출자 검증 → 필요한 교정·재검증 → 회고

  ── 체크포인트 B: 필수 검사 통과 확인, 로컬 규칙이 있으면 따름 ──

Phase 6-7: 커밋 → PR → 결과 보고
```

---

## 관련 스킬 (독립 사용 가능)

| 스킬 | 용도 | 단독 사용 시 |
|------|------|-------------|
| `/test` | 준비된 명세의 검증과 테스트 실행 (유닛/E2E 자동 라우팅) | 구현 없이 검증·테스트만 할 때 |
| `/e2e` | 화면 단위 E2E 자동화 (Forge Loop) | 페이지 단위 자동 테스트 |
| `/handoff` | 기존 활성 체크포인트와 다음 행동 전달 | 현재 세션에서 이어가기 어려울 때 |
| `/figma-to-code` | Figma 전용 변환 | Emotion 기반 코드 생성 |

> 구 `/done` `/quality`는 v4.0 폐지 — 대체 매핑은 `docs/CATALOG.md`.
