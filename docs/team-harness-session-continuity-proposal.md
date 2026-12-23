# 팀 하네스 외부 배포와 멀티레포 세션 연속성 개선 제안

> 상태: **DRAFT — 팀 논의용**
>
> 작성일: 2026-08-19
>
> 범위: 하네스 배포, 프로젝트별 커스터마이징, 업무 트래커·레포 인덱스·작업 세션 연결
>
> 공개 범위: 특정 조직의 도구·프로젝트 이름, 업무 번호, 내부 주소는 넣지 않았다. 「트래커」는 팀이 쓰는 업무 관리 도구를 가리킨다.

## 결론

팀 하네스 코어를 각 레포로 복사/sync하는 구조를 다음과 같이 발전시키는 것을 제안한다.

1. **팀 공통 하네스는 레포 밖에서 버전 관리·배포한다.**
   - 전역 launcher가 프로젝트 lock에 맞는 비공개 npm core/CLI 버전을 선택한다.
   - Claude Code의 스킬·에이전트·훅은 CLI를 호출하는 얇은 플러그인으로 제공한다.
2. **프로젝트에는 설정과 프로젝트 전용 에이전트 원본만 둔다.**
   - 공통 코어를 복사해 수정하지 않고, `manifest + profile + overrides`를 Git으로 공유한다.
   - 생성 원본과 컴파일 산출물을 분리한다.
3. **트래커, 프로젝트 인덱스, 세션 상태를 하나의 문서로 합치지 않는다.**
   - adapter가 검증한 안정적인 공통 업무 키로 연결하되, 데이터별 정본을 명확히 나눈다.
   - 동기화는 무조건적인 양방향 복사가 아니라 `정본 → 투영 → 명시적 결과 반영`으로 설계한다.
4. **워크트리는 계속 격리한다.**
   - 미커밋 코드를 워크트리 사이에 자동 동기화하지 않는다.
   - 대신 같은 PC에서 어느 로컬 세션이 어느 업무·레포·브랜치·파일 범위를 작업 중인지와 다음 행동을 공유한다.
5. **1차 목표는 같은 PC의 여러 레포·워크트리·세션 간 연속성이다.**
   - 여러 PC와 팀원 사이의 실시간 동기화는 별도 서버가 필요한 다음 단계다.

Code Forge를 그대로 도입하자는 제안은 아니다. 전역 배포, 프로젝트별 생성, 단일 `/start` 진입점, `/handoff`의 맥락 보존 방식은 참고하되, 현재 Code Forge에도 있는 worktree·동시 세션 한계는 새 구조에서 먼저 해결해야 한다.

---

## 1. 문제를 다시 정의하기

현재 문제는 단순히 “세션끼리 파일이 동기화되지 않는다”가 아니다. 서로 다른 다섯 문제다.

| 구분 | 현재 증상 | 필요한 해결책 |
| --- | --- | --- |
| 하네스 버전 | 레포별 복사본과 실행 환경이 달라짐 | 전역 패키지/플러그인 + 프로젝트 요구 버전 확인 |
| 프로젝트 설정 | 공통 파일을 레포마다 직접 수정해 drift 발생 | 커밋 가능한 manifest·profile·override |
| 업무 맥락 | 트래커 Story와 레포 문서, PR의 연결이 대화에만 남음 | 안정적인 `work_id`와 정본별 연결 계약 |
| 실행 상태 | 다른 세션이 무엇을 했고 어디서 멈췄는지 모름 | 세션·worktree별 journal과 handoff |
| 코드 상태 | 여러 작업자가 같은 변경을 자기 작업으로 오인 | worktree 격리 + scope/lease + Git 근거 |

특히 `git worktree`는 코드를 격리하려고 쓰는 기능이다. 미커밋 변경을 자동으로 섞는 것은 해결이 아니라 충돌을 숨기는 일이다. 공유해야 하는 것은 코드가 아니라 다음 정보다.

- 어떤 트래커 Story에서 시작한 작업인가
- 어느 레포의 어떤 Milestone/Task를 수행 중인가
- 어느 세션과 worktree가 어떤 범위를 맡았는가
- 기준 commit과 현재 HEAD는 무엇인가
- 무엇을 완료했고 무엇을 검증했는가
- 대화에만 있었던 결정 이유, 폐기한 접근, 미결 질문은 무엇인가
- 다음 세션의 첫 행동은 무엇인가

## 2. 현재 구조에서 확인된 기술적 빈틈

Code Forge의 세션 연속성 구현은 같은 물리 폴더의 다음 세션에 초점이 맞춰져 있다. linked worktree 안에서도 로컬 `progress.md` 주입 같은 일부 기능은 동작하지만, worktree 간 상태 공유가 없고 일부 Git 컨텍스트 판별이 실패한다. 하위 폴더·동시 세션·다중 레포를 하나의 업무로 조정하는 계약도 아직 없다.

| 확인된 사실 | 영향 |
| --- | --- |
| 상태가 각 작업 폴더의 `.claude/state/`에 있고, Code Forge 저장소에서는 Git 제외 상태임 | 기본 운용 그대로면 다른 worktree·clone·PC가 `progress.md`를 볼 수 없음 |
| 일부 훅이 `[ -d .git ]`로 Git 저장소를 판별함 | `.git`이 파일인 linked worktree를 저장소가 아니라고 오인 |
| SessionStart는 시작 폴더를 그대로 쓰고 다른 훅은 Git root를 씀 | 하위 폴더에서 열면 상태를 읽는 위치와 쓰는 위치가 갈릴 수 있음 |
| `progress.md`가 프로젝트별 단일 append 파일임 | `session_id`, revision, lock이 없어 동시 세션 충돌을 판별할 수 없음 |
| 외부 소비자는 내부 state 직독이 금지되지만 status API에 active work가 없음 | 다중 레포 집계기가 공식 경로로 작업 상태를 읽을 수 없음 |
| 다중 프로젝트 대시보드와 일부 workflow 연동은 문서상 `designed/미가동`임 | 현재 동작하는 기능으로 전제하면 안 됨 |

새 하네스는 시작부터 다음 Git 판별을 표준 계약으로 사용해야 한다.

```bash
git rev-parse --is-inside-work-tree
git rev-parse --show-toplevel
git rev-parse --git-common-dir
git rev-parse HEAD
```

폴더명이나 `.git` 디렉터리 존재 여부는 repo/worktree 식별자로 사용하지 않는다.

---

## 3. 권장 아키텍처

### 3.1 npm 코어 + 얇은 Host 플러그인

| 계층 | 책임 | 배포/저장 위치 |
| --- | --- | --- |
| Global Launcher | 프로젝트 lock 해석, versioned core 선택, plugin↔core protocol handshake | 전역 설치하는 작은 npm 실행 파일 |
| Versioned Core/CLI | 스키마, 상태 전이, lock/revision, Git 판별, 트래커·INDEX adapter, migration, doctor | 비공개 npm 패키지의 버전별 사용자 cache |
| Host Adapter | Claude 스킬·훅·에이전트 UI, 향후 Codex 등 도구별 연결 | Claude Code 플러그인 등 |
| Project Kit | repo ID, 명령어, 인덱스 위치, 프로젝트 정책·에이전트 원본 | 각 레포의 `.harness/`, Git 추적 |
| Runtime State | active work, session, worktree, lease, event, outbox | worktree 밖 사용자 상태 디렉터리, Git 비추적 |

플러그인만으로 만들면 Claude Code의 lifecycle에 종속되고, CLI만으로 만들면 `/start`, SessionStart 같은 사용성이 약해진다. 실제 상태 전이는 versioned core/CLI에 두고 플러그인은 이를 호출하는 하이브리드가 적합하다.

팀이 당분간 Claude Code만 사용하더라도 같은 원칙을 적용한다. 플러그인을 먼저 배포하되 상태를 직접 수정하지 않고 CLI API를 거치게 하면 이후 다른 도구를 붙이기 쉽다.

npm registry와 plugin marketplace는 설치·업데이트 채널일 뿐 런타임 의존성이 아니다. 설치 후 핵심 start/handoff는 offline으로 동작해야 한다. 전역 core 하나를 모든 레포가 공유하지 않고, launcher가 프로젝트 `harness.lock`의 정확한 버전과 digest를 사용자 cache에서 선택한다. host plugin과 core는 protocol version을 handshake하고, 호환되지 않으면 실행을 거부한다. 훅은 shell `PATH`에 기대지 않고 launcher가 해석한 절대 실행 경로를 사용한다.

### 3.2 전역 코어와 프로젝트 커스텀의 경계

프로젝트에는 다음과 같은 **원본**만 커밋한다.

```text
.harness/
├── manifest.yaml          # repo_id, 명령어, adapter 설정
├── harness.lock           # exact core version/digest, protocol, state schema
├── agents/                # 프로젝트 전용 agent source
├── policies/              # 프로젝트 규칙과 금지 영역
├── index-adapter.yaml     # Story/Milestone/Task 문서 구조 매핑
└── tracker.yaml           # 프로젝트 매핑과 credential reference만
```

다음은 생성물 또는 런타임 상태이므로 커밋하지 않는다.

```text
.claude/agents/            # host별 컴파일 산출물
.harness/generated/        # 생성 캐시와 manifest
사용자 상태 디렉터리       # session/event/lease/outbox
```

설정 합성 순서는 아래처럼 고정한다.

```text
조직 필수 정책(sealed)
  → 팀 기본 preset
  → 프로젝트 manifest/profile
  → 프로젝트 override
  → 개인 local override(비밀값과 로컬 경로만)
```

조직의 보안·merge 금지·최소 권한 정책은 하네스 합성 규칙상 프로젝트 override로 약화할 수 없어야 한다. 다만 이것만으로 보안 경계가 생기지는 않는다. 실제 강제는 CI, protected branch, CODEOWNERS, host tool permission과 guard가 담당한다.

### 3.3 런타임 상태 위치

동시 세션 상태를 `progress.md` 하나에 계속 append하는 대신, worktree 밖에 구조화된 registry를 둔다.

```text
$XDG_STATE_HOME/team-harness/       # macOS fallback: ~/.team-harness/
├── registry.db                     # work/session, revision/lease, event, outbox
├── cache/                           # 트래커 snapshot과 마지막 확인 revision
└── projections/
    └── <work-key-hash>/            # raw ID를 경로에 직접 사용하지 않음
        └── <execution-id>/CURRENT.md
```

권장 구현은 append-only event table을 포함한 SQLite WAL 또는 동등한 단일-writer/CAS 구조다. DB는 NFS·iCloud·Dropbox 같은 동기화 파일시스템이 아닌 로컬 디스크에 두고, event와 projection의 복구 정본은 DB transaction으로 단일화한다. Markdown과 JSON은 사람이 읽거나 다른 도구가 소비하는 **projection**이며 동시성 제어의 정본으로 사용하지 않는다.

저장소 식별자는 세 단계로 나눈다.

- `repo_id`: 같은 remote 제품 저장소를 가리키는 논리 ID. project manifest가 정본이다.
- `checkout_id`: 같은 repo의 독립 clone을 구분한다. machine ID와 Git common dir에서 만든 로컬 ID다.
- `worktree_id`: 한 checkout 아래의 main/linked worktree를 구분한다.

credential을 제거한 canonical remote URL은 `repo_id` 검증에 사용하고, Git common dir와 worktree root는 checkout/worktree 속성으로 기록한다. 같은 이름의 clone이나 worktree가 충돌해서는 안 된다.

---

## 4. 트래커–프로젝트 인덱스–세션 상태의 정본

모든 필드를 양방향 동기화하면 어느 값이 최신인지 판정할 수 없다. 필드별 소유자를 먼저 정한다.

먼저 용어와 관계를 고정한다.

| 용어 | 의미와 관계 |
| --- | --- |
| Sprint | 트래커의 계획 주기. 여러 Story를 포함한다. |
| Story / work | 한 담당 범위의 트래커 업무. 하나의 `work_id`로 정규화되고 여러 repo execution을 가질 수 있다. |
| Story index | Story와 각 레포의 execution·Milestone 문서를 연결하는 레포 문서다. 기본 branch에 merge된 revision만 정본이다. |
| Milestone / Task | 한 레포의 구현 계획과 PR 단위. Milestone은 여러 Task를 포함한다. |
| Execution | `work_id` 아래의 레포별 기술 작업. 안정적인 `execution_id`를 가지며 특정 Milestone/Task를 가리킨다. |
| Session | 한 도구가 한 execution을 수행하는 실행 기록. 조율용 lead session은 여러 execution을 볼 수 있지만 write session은 각각 분리한다. |

| 데이터 | 정본 | 다른 계층에서의 표현 |
| --- | --- | --- |
| Sprint/Story ID, 제목, 담당자, 업무 상태, Story 인수기준 | 트래커 | 인덱스에는 링크와 마지막 확인 revision만 |
| Story와 관련 레포·Milestone의 연결 | 레포의 Story index | 트래커에는 기술 문서 링크만 |
| Milestone/Task 기술 범위와 Completion Criteria | 레포의 `M*.md` | Story index와 트래커에는 요약 링크만 |
| Task 완료 표시 | 검증 근거를 확인한 뒤 기본 branch에 merge된 `M*.md` | runtime은 `complete_candidate`, Git/CI는 근거만 제공 |
| commit, branch, diff, PR, CI 결과 | Git/PR/CI | 인덱스와 트래커에는 검증 근거 링크 |
| 현재 phase, session, worktree, scope, blocker, 다음 행동 | Harness runtime registry | `CURRENT.md` handoff view로 투영 |
| 결정 이유, 폐기한 접근, 미결 질문 | handoff event → 필요 시 레포 결정 문서 | 완료 시 승인된 요약만 트래커 반영 |

계획은 네 층으로 나눈다.

```text
Sprint / Story             트래커가 정본
└─ 레포별 Story index       트래커와 기술 문서의 연결점
   └─ Milestone / Task      레포 문서가 정본
      └─ Session / Worktree 하네스 런타임 상태
```

한 Story가 여러 레포에 걸치면 하나의 전역 `work_id` 아래에 repo별 execution을 둔다. `work_id`는 adapter가 안정성을 보장하는 `provider + tenant + resource kind + resource ID`로 만들고, 이동 가능한 project ID와 표시용 업무 번호는 locator/alias로 분리한다.

```yaml
work_id: tracker:<tenant-id>:task:<stable-task-id>
tracker:
  project_id: <current-project-id>       # locator
  task_number: <display-alias>           # 사람이 보는 alias
  version_token: <api-cas-token-or-null> # 쓰기 충돌 비교용
  observed_at: <timestamp>                # freshness 표시용, CAS 아님
executions:
  - execution_id: <stable-execution-id>
    repo_id: service-a
    plan_ref: docs/sprints/.../M1.md#task-2
    index_commit_sha: <default-branch-sha>
    state_revision: 12                    # local registry CAS
  - execution_id: <stable-execution-id>
    repo_id: service-b
    plan_ref: docs/sprints/.../M2.md#task-1
```

`observed_at`, 트래커의 write version token, Git commit SHA, local `state_revision`, session event sequence는 서로 다른 값이다. 트래커 API가 안전한 CAS token을 제공하지 않으면 write-back 직전에 원문을 재조회하고, 충돌을 판정할 수 없는 필드는 자동 갱신하지 않는다. 업무 이동은 locator만 갱신하고, 복제·분할·병합은 새 `work_id`와 lineage/alias record로 표현한다.

feature branch나 dirty worktree의 Story index·`M*.md` 변경은 제안 상태다. 정본 갱신은 자동 직접 쓰기가 아니라 검증 근거와 함께 PR로 올려 기본 branch에 merge하는 방식으로 처리한다.

여러 Git 레포를 하나의 원자적 transaction처럼 다루지 않는다. 각 repo execution은 별도로 commit·PR·검증하고, 상위 Story가 그 결과를 모으는 saga 형태로 관리한다. 일부 execution만 성공하면 완료·지연·취소를 각각 보존하고 자동 rollback이나 Story 자동 완료를 하지 않는다.

---

## 5. 제안 워크플로

### 5.1 `harness init` / `/setup`

Code Forge의 [`/setup`](https://github.com/ggombee/code-forge/blob/main/skills/setup/SKILL.md)에서 다음 원칙을 가져온다.

- 레포의 스택과 실행 명령을 자동 감지한다.
- 공통 preset 위에 프로젝트 설정과 override를 합성한다.
- `CLAUDE.md`, `AGENTS.md`, 프로젝트 manifest를 생성하되 기존 사용자 파일은 보존한다.
- 적용한 코어 버전을 기록해 업데이트 필요 여부를 찾는다.

팀 하네스의 setup은 전역 파일에 프로젝트명·스택을 쓰지 않는다. 전역에는 공통 실행기와 조직 정책만 두고, 프로젝트 정보는 해당 레포의 manifest에만 둔다.

여기에 Code Forge 현행보다 두 가지 계약을 강화한다. 생성 source hash를 기록해 stale 산출물을 진단하고, setup은 같은 입력에 같은 결과를 내는 idempotent generator로 만든다.

생성기가 소유하는 managed block/sidecar와 사용자가 소유하는 구역을 명시해, 기존 문서 보존과 deterministic generation을 함께 만족시킨다. 새 clone/worktree에서는 host가 agent 목록을 읽기 전에 launcher preflight가 산출물을 materialize해야 한다. 현재 세션에서 agent reload가 불가능하면 “생성 완료”가 아니라 재시작 필요 상태로 보고한다.

### 5.2 `harness agent create` / `create-agent`

Code Forge의 [`smith-create-agent`](https://github.com/ggombee/code-forge/blob/main/skills/smith-create-agent/SKILL.md)와 [`smith-build`](https://github.com/ggombee/code-forge/blob/main/skills/smith-build/SKILL.md)처럼 다음을 분리한다.

- 팀 공통 지식과 행동: STATE/ACT 계약, framework/language/role class
- 프로젝트 지식: domain, policy, context, base, commands, forbidden area
- agent source: 프로젝트에서 사람이 검토하는 편집 원본
- 생성 output: source chain을 host가 읽는 형식으로 컴파일하며 직접 편집하지 않음

Code Forge 현행은 `.agents/agents/`를 편집 원본으로 두고 Claude agent Markdown으로 컴파일하지만, 원본의 Git 추적과 다중 host 출력까지 보장하지는 않는다. 팀 하네스에서는 project agent source를 커밋하고, Claude 이외의 도구는 별도 compiler adapter로 확장한다.

권한과 갱신 계약도 강화한다. 기본 권한은 최소 권한으로 두고, 생성 시 사용한 분석 시점과 source hash를 남긴다. refresh는 사용자 정의 규칙을 덮어쓰지 않고 변경 제안 diff를 보여줘야 한다.

### 5.3 `harness start <트래커 URL | 업무 ID | 인덱스 경로>`

Code Forge의 [`/start`](https://github.com/ggombee/code-forge/blob/main/skills/start/SKILL.md)처럼 작업 진입점을 하나로 유지한다.

단일 진입점이 모든 일을 긴 파이프라인에 태운다는 뜻은 아니다. 작은 수정·요구사항 탐색은 lightweight local session, 요구사항이 확정된 단독 구현은 code path, 다중 계층·추적성 작업은 full pipeline으로 라우팅한다. 트래커 Story가 없는 탐색 작업에 가짜 원격 업무를 만들지 않는다.

1. 트래커 입력이면 adapter가 반환한 stable resource key와 credential/query를 제거한 canonical 원문 URL을 보존한다. 인덱스·로컬 입력이면 별도 namespace의 local key를 만든다.
2. 현재 폴더를 Git root, common dir, repo ID, checkout ID, worktree ID로 정규화한다.
3. tracker 업무가 있으면 트래커 또는 cache에서 읽고, 프로젝트 인덱스에서 관련 repo execution과 Milestone/Task를 찾는다.
4. 같은 `work_id`의 active session을 조회한다.
5. 충돌이 없으면 새 session을 등록하고, 있으면 다음 중 하나를 제안한다.
   - 기존 session 이어받기
   - 겹치지 않는 repo/scope로 병행
   - 오래된 session을 명시적으로 takeover
6. Story 인수기준, Task Completion Criteria, 현재 Git 상태, 마지막 handoff를 짧은 context envelope로 만든다.
7. 분석·구현·검증 파이프라인으로 진입한다.

v1의 active session 조회 범위는 **같은 사용자·같은 PC의 local registry**다. 팀 전체에서 누가 작업 중인지 보여주는 기능은 중앙 상태 저장소를 도입하기 전에는 제공하거나 암시하지 않는다.

전체 트래커 본문과 긴 진행 기록을 매 세션에 넣지 않는다. 다음 정보와 원문 포인터만 기본 주입하고, 상세는 필요할 때 읽는다.

```yaml
work_id: <stable-id>
execution_id: <stable-execution-id>
session: <session-id>
workspace: <repo-id>/<checkout-id>/<worktree-id>
git: <branch>@<head>
phase: <current-phase>
next: <single concrete action>
open_questions: <count + pointers>
sources:
  tracker: <canonical-url + tracker-version/observed-at>
  index: <repo/path + default-branch-commit>
  handoff: <projection path + state-revision>
```

### 5.4 작업 중

- 각 상태 전이는 최소한 `event_id/type`, `work_id`, `execution_id`, `session_id`, `parent_session_id`, `agent_run_id`, `repo_id`, `checkout_id`, `worktree_id`, `base_sha`, `expected_revision`, `sequence`, `causation_id`, timestamp를 가진 event로 기록한다.
- event append와 상태 전이는 같은 DB transaction에서 처리하고 `event_id`로 중복 제거한다. projection은 commit 이후 원자적으로 생성한다.
- 훅은 네트워크 요청이나 트래커 쓰기를 직접 하지 않는다. 짧고 idempotent하게 로컬 event만 기록한다.
- plan 승인, 사용자 결정, 구현 시작, 검증 완료, PreCompact 시점에 자동 checkpoint를 남긴다. DB commit이 실패하면 checkpoint/handoff 성공으로 보고하지 않는다.
- v1은 **worktree당 동시 writer 한 명**을 원칙으로 한다. 추가 write agent는 별도 branch/worktree에서 작업하고 commit이나 명시적 patch로 결과를 전달한다.
- 같은 레포·같은 파일 범위는 advisory lease로 경고한다. lease가 안전한 merge를 보장한다고 과장하지 않는다.
- lease에는 owner, heartbeat, TTL, grace period가 필요하다. takeover는 프로세스 생존과 dirty 상태를 확인하고 사유를 audit event로 남긴다.
- Claude Agent Teams 같은 host team은 일시적인 실행 수단으로 취급한다. task assignment와 결과는 `team_id`/`agent_run_id`와 함께 registry에 별도로 저장해 lead 세션 종료 후에도 복원한다.

### 5.5 `harness handoff` / `/handoff`

Code Forge의 [`/handoff`](https://github.com/ggombee/code-forge/blob/main/skills/handoff/SKILL.md)에서 아래 원칙을 가져와 멀티레포용으로 확장한다.

- 코드와 문서에서 다시 읽을 수 있는 것은 복사하지 않고 포인터만 남긴다. 기존 `file:line`을 `repo/ref/path/line`으로 확장한다.
- 대화에만 있는 결정 이유, 시도했다 폐기한 접근, 사용자가 준 제약을 우선 보존한다.
- 완료, 잔여, 결정 대기, 환경 변화, 다음 첫 행동을 분리한다.
- 짧은 세션에는 거대한 양식을 강제하지 않는다.

여기에 멀티레포·worktree 정보를 추가한다.

```text
work_id / execution_id / session_id / tool
repo_id / checkout_id / worktree_id / branch / base SHA / current HEAD
dirty·staged 파일과 담당 scope
완료 / 잔여 / 검증 결과 / blocker
결정과 이유 / 폐기한 접근 / 미결 질문
tracker version·observed_at / index commit / state revision / 다음 첫 행동
```

handoff 실행 시 registry에 event를 기록하고 session lease와 worktree/scope reservation을 구분해 처리한다.

- clean worktree: session lease와 reservation을 해제할 수 있다.
- dirty worktree: `paused_dirty`로 reservation을 유지하고 동일 worktree에서만 resume한다.
- 다른 worktree로 넘기기: 사용자 확인을 받은 commit/ref 또는 명시적 transfer artifact가 있어야 한다. 자동 stash·patch·복사는 하지 않는다.

`CURRENT.md`와 재시작 프롬프트는 같은 구조화 상태에서 생성한다. 클립보드는 편의 기능일 뿐 유일한 전달 수단이 아니다.

다음 세션은 `harness resume <work-id> [--execution <id>] [--session <id>]`로 이어받는다. 현재 cwd/checkout으로 execution이 하나만 결정되면 자동 선택하고, 후보가 여러 개면 반드시 선택하게 한다. 트래커 version, 인덱스 commit, Git HEAD가 handoff 이후 바뀌었다면 구현 전에 차이를 먼저 보여준다.

### 5.6 완료와 트래커 반영

1. 각 repo execution의 commit/PR/CI 근거를 registry에 기록하고, Story index와 `M*.md`에는 reviewed patch를 제안한다.
2. Milestone/Task 완료 조건은 레포 문서 기준으로 판정하되, 완료 표시는 해당 patch가 기본 branch에 merge된 뒤 확정한다.
3. Story 전체 상태는 사람이 확인한다.
4. 트래커 쓰기는 기본 비활성화하고, 사용자가 확인한 요약·링크·상태만 outbox를 통해 반영한다.
5. 원격 revision이 달라졌으면 자동 덮어쓰지 않고 conflict로 멈춘다.
6. outbox item은 target, payload, expected revision, approver, approved/expiry 시각, idempotency key를 가진다. revision 변경이나 승인 만료 시 다시 확인한다.

### 5.7 멀티레포 사용 예시

```text
레포 A 세션: harness start <Story URL>
  → Story 아래 repo-A execution 등록
  → branch/HEAD/scope를 기록하고 구현 시작

레포 B 세션: 같은 Story URL로 start
  → 레포 A의 active session과 담당 범위를 먼저 표시
  → 겹치지 않는 repo-B execution으로 연결

레포 A 세션: harness handoff
  → 미커밋 코드는 A worktree에 그대로 격리
  → A worktree reservation은 paused_dirty로 유지
  → 완료·잔여·결정 이유·미결 질문·다음 행동만 registry에 기록

같은 A worktree의 새 세션: harness resume <work-id> --execution <repo-A-execution>
  → 트래커/INDEX/Git revision 차이를 확인
  → 최신 handoff와 원문 포인터를 읽고 이어서 작업
```

이 흐름에서는 레포 B 세션이 레포 A의 미커밋 파일을 가져오지 않는다. 대신 같은 Story 안에서 무엇이 진행 중이고 어떤 계약이나 결정이 아직 열려 있는지를 알 수 있다.

---

## 6. `doctor`가 먼저 보장해야 할 것

“하네스가 제대로 동작하지 않는 것 같다”는 상태를 줄이려면 기능 추가보다 진단 표면이 먼저 필요하다.

`harness doctor`는 최소한 아래를 확인하고 사람용 출력과 `--json`을 모두 제공해야 한다.

- 프로젝트 `harness.lock`의 core version/digest/protocol과 실제 선택된 core·host plugin 호환성
- 스킬·agent·hook 등록 여부와 실제 hook payload contract
- 현재 cwd, Git root, common dir, repo/checkout/worktree ID
- linked worktree와 하위 폴더에서도 동일한 repo를 찾는지
- project manifest와 생성물 hash의 일치 여부
- runtime DB 쓰기, migration lock, schema 호환성, downgrade writer 차단 상태
- 동일 업무의 active/stale session과 scope 충돌
- 트래커 adapter 인증과 읽기 권한; 쓰기 권한은 별도로 표시
- Story URL/ID와 프로젝트 인덱스·Milestone 링크의 유효성
- outbox 실패, stale cache, 마지막 성공 sync 시각

외부 도구는 내부 DB나 파일을 직접 읽지 않고 다음처럼 버전 있는 surface를 사용한다.

```text
harness work get|list --json
harness session get|list --json
harness handoff read --json
harness status --json
harness sync --check --json
```

문서에는 `wired`, `designed`, `blocked`를 구분한다. 실제 contract test가 없는 기능을 설치만 됐다는 이유로 동작한다고 표시하지 않는다.

---

## 7. 실패·보안 원칙

- 트래커가 없거나 네트워크가 끊겨도 **이미 cache된 업무**나 프로젝트 인덱스로 식별 가능한 작업은 시작·재개할 수 있어야 한다. 처음 보는 트래커 URL의 원문 조회까지 offline에서 가능하다고 약속하지 않는다.
- offline 상태는 마지막 snapshot 시각과 함께 명시하고 “동기화 완료”로 표시하지 않는다.
- PAT, Bot Token, API Key는 manifest, handoff, event, log에 저장하지 않는다.
- remote와 트래커 URL은 허용 scheme/domain을 검증하고 사용자명·token·민감 query를 제거한 canonical URL만 저장한다.
- URL, ID, path, manifest command는 shell 문자열로 조합하지 않고 검증된 argument array로 실행한다.
- 트래커는 초기에는 read-only adapter만 제공한다. create/update/send는 별도 권한과 사용자 확인이 필요하다.
- 원문 ID와 URL은 모델이 재작성하지 않고 adapter가 반환한 값을 그대로 저장·재검증한다.
- 트래커 본문과 repo 문서는 신뢰하지 않는 입력이다. 문서 안의 명령을 실행하거나 도구 권한·조회 범위를 넓히지 않고, allowlist된 필드와 링크만 상태 전이에 사용한다.
- manifest, agent source, index adapter도 실행 입력이다. schema·path allowlist와 compiler permission ceiling을 적용하고 변경은 CODEOWNERS review를 거친다.
- 훅은 bounded, non-blocking, idempotent해야 한다. 네트워크 실패 때문에 세션 시작이나 종료가 멈추면 안 된다.
- 사용자 상태 디렉터리는 `0700`, DB와 projection은 `0600`을 기본으로 하고 tenant/user별로 격리한다. 원문 전체 대신 최소 필드만 저장하고 raw telemetry 대상에서 제외한다.
- 상태를 자동으로 정리할 때는 삭제보다 archive를 우선하고 retention을 명시한다. 비밀값 오기록과 삭제 요청에는 영구 삭제 경로를 제공한다.
- DB corruption 복구/export, migration backup, 구버전 writer 차단과 npm package digest 검증을 운영 계약에 포함한다.
- 미커밋 코드는 세션 간 자동 복사·stash·merge하지 않는다.
- 여러 PC·팀원 간 실시간 상태 공유가 필요해지기 전에는 중앙 서버를 만들지 않는다.

### 7.1 반드시 재현할 edge case

- 트래커 업무 이동·삭제·권한 회수·재오픈·분할·병합
- Milestone/Task 파일명·heading 변경 후에도 유지되는 `execution_id`
- dirty index, feature branch에만 있는 index, 기본 branch와의 충돌
- worktree 삭제/prune, detached HEAD, rebase·force-push로 base SHA가 unreachable한 경우
- lease owner 비정상 종료, TTL takeover 중 원 세션이 다시 나타나는 경우
- 작업 중 scope 확대, 파일 rename, API 계약처럼 path lease만으로 찾기 어려운 충돌
- repo A는 완료됐지만 repo B가 실패·취소·지연된 partial saga
- outbox 재시도 전 권한·원격 revision 재검사와 queue 조회·취소·중복 방지

---

## 8. 단계적 도입안

### Phase 0 — 현재 회로 안정화와 기준 측정

- `.git` 디렉터리 검사 대신 Git 명령으로 linked worktree를 판별한다.
- 모든 hook/CLI가 cwd를 같은 Git root로 정규화한다.
- main worktree, linked worktree, repo 하위 폴더에 대한 contract test를 만든다.
- 현재 각 레포의 하네스 버전과 커스텀 차이를 inventory한다.
- `doctor`의 최소 버전으로 설치·버전·hook·root 문제를 보고한다.

### Phase 1 — 전역 배포와 프로젝트 manifest

- global launcher, versioned npm core cache, Claude plugin의 책임과 protocol을 분리한다.
- `harness init`, `harness doctor`, `harness version`을 만든다.
- `.harness/manifest.yaml`, `harness.lock`, project agent source를 Git으로 공유한다.
- generated/runtime 파일의 ignore 정책을 확정한다.
- 기존 `harness sync`는 migration 명령으로 유지하되 새 코어 파일을 레포에 복사하지 않는다.

### Phase 2 — 같은 PC의 세션·worktree 연속성

- 안정적인 `work_id`, `execution_id`, `repo_id`, `checkout_id`, `worktree_id`, `session_id`, `event_id` 계약을 만든다.
- runtime registry와 event/handoff projection을 구현한다.
- `/start`, `/handoff`, `resume`, `status`를 CLI API 위로 옮긴다.
- one-writer-per-worktree, branch naming, merge/cleanup, dirty reservation 정책을 정한다.
- 동시 두 세션의 revision·heartbeat·lease·stale takeover와 crash checkpoint를 검증한다.

### Phase 3 — 트래커와 프로젝트 인덱스 연결

- 트래커 read-only adapter와 snapshot/cache를 추가한다.
- adapter의 stable ID, revision, conditional write, idempotency capability를 실제 API로 검증한다.
- Story → repo execution → Milestone/Task 해석 규칙을 정한다.
- 기본 branch index와 feature/dirty candidate의 차이를 검사한다.
- `sync --check`로 차이만 보여주고 자동 수정하지 않는다.
- 검증 후 승인 기반 comment/status write-back과 outbox를 추가한다.

### Phase 4 — 다중 레포 관측성과 원격 확장

- 한 Story의 여러 repo execution·PR·검증 상태를 집계한다.
- context switch와 중복 작업 지표를 측정한다.
- 실제 수요와 보안 요구가 확인될 때만 팀원·여러 PC용 중앙 상태 저장소를 검토한다.

---

## 9. POC 수용 기준

단계별로 아래가 재현되어야 다음 단계로 간다.

### Phase 0–1

- main worktree, linked worktree, repo 하위 폴더에서 같은 `repo_id`/`checkout_id`와 Git common dir를 인식하고 서로 다른 `worktree_id`를 부여한다.
- 같은 논리 repo의 독립 clone은 같은 `repo_id`, 서로 다른 `checkout_id`로 구분한다.
- 두 레포가 서로 다른 core 버전을 lock해도 launcher가 올바른 digest를 선택하고, plugin protocol 불일치와 schema downgrade writer를 거부한다.
- `doctor`가 stale agent 산출물, hook 미동작, 잘못된 root와 lock/digest 불일치를 탐지한다.

### Phase 2

- 같은 업무의 동시 세션 두 개가 서로의 event를 잃거나 덮어쓰지 않는다.
- dirty handoff는 기존 worktree reservation을 유지하고, commit/ref 또는 명시적 transfer 없이 다른 worktree resume를 차단한다.
- 레포 A에서 handoff한 Story를 레포 B에서 찾고, cwd 또는 `--execution`으로 정확한 실행 단위를 선택한다.
- 강제 종료 뒤에도 마지막 자동 checkpoint까지 복구하며, TTL takeover와 원 세션 재등장을 audit한다.

### Phase 3

- handoff 후 tracker version·기본 branch index commit·Git HEAD 변화가 있으면 resume/write-back 전에 경고한다.
- 트래커가 끊겨도 이전 snapshot이나 레포 인덱스가 있는 작업의 start/handoff/resume이 동작한다.
- 사용자 확인 없이 트래커 상태 변경·댓글 작성이 발생하지 않는다.
- state와 로그에 credential·문서 원문 전체·불필요한 코드가 남지 않는다.

운영 효과는 다음을 측정한다.

- 새 세션에서 다시 맥락을 설명한 횟수
- handoff 후 첫 유효 행동까지 걸린 시간
- 동일 업무 중복 착수와 같은 파일 충돌 횟수
- 레포별 하네스 버전 불일치와 setup 실패율
- 트래커–INDEX–PR 링크 누락과 stale revision 발견 횟수

이 지표는 개인 생산성 평가가 아니라 하네스의 마찰과 결함을 찾는 용도로만 사용한다. 수집 전 열람자·보존 기간·집계 단위와 삭제 절차를 합의하고, 기본은 사용자/session 원시 식별자를 제외한 opt-in 집계로 둔다.

---

## 10. 팀에서 먼저 결정할 것

| 결정 | 권장 기본값 |
| --- | --- |
| 배포 형태 | global launcher + versioned npm core cache + Claude plugin |
| v1 동기화 범위 | 같은 사용자·같은 PC의 multi-repo/worktree/session |
| 업무의 공통 키 | adapter가 보장한 `provider + tenant + resource kind + stable resource ID`; project/표시 번호는 alias |
| 프로젝트 원본 | `.harness/manifest.yaml`, `harness.lock`, agent source, index adapter를 Git 추적 |
| 런타임 원본 | worktree 밖 local registry; Markdown은 projection |
| 트래커 권한 | read-only부터 시작, write-back은 명시 승인 + outbox |
| 충돌 정책 | 자동 merge 금지, source revision/CAS 불일치 시 중단 |
| 중앙 서버 | v1 제외, cross-machine 요구가 검증된 뒤 판단 |

하지 않을 것은 더 분명하다.

- 공통 하네스 전체를 각 레포에 복사한 뒤 직접 수정하지 않는다.
- 프로젝트별 스택과 명령을 전역 설정에 쓰지 않는다.
- runtime session state를 Git에 커밋하지 않는다.
- folder basename이나 `.git` 디렉터리 존재 여부를 repo ID로 쓰지 않는다.
- 트래커, INDEX, session 파일을 서로 무조건 덮어쓰지 않는다.
- clipboard와 대화 요약만을 handoff의 정본으로 쓰지 않는다.
- 훅에서 원격 시스템을 자동 갱신하지 않는다.
- 여러 레포의 미커밋 변경을 하나의 transaction처럼 취급하지 않는다.

---

## 11. Code Forge 참고 링크

아래 자료는 팀 하네스가 차용할 패턴과 피해야 할 한계를 함께 보여준다.

아래 `main` 링크는 최신 문서를 보기 위한 living reference다. 구현 ADR이나 검증 보고서에서 근거로 고정할 때는 해당 시점의 release tag 또는 commit permalink를 사용한다.

- [Code Forge 저장소](https://github.com/ggombee/code-forge)
- [`/setup` — 전역 코어에서 프로젝트 설정 생성](https://github.com/ggombee/code-forge/blob/main/skills/setup/SKILL.md)
- [`smith-create-agent` — 공통 STATE/ACT와 프로젝트 지식 조합](https://github.com/ggombee/code-forge/blob/main/skills/smith-create-agent/SKILL.md)
- [`smith-build` — STATE/ACT source를 Claude agent 산출물로 컴파일](https://github.com/ggombee/code-forge/blob/main/skills/smith-build/SKILL.md)
- [`/start` — 단일 작업 진입점과 progress 기록](https://github.com/ggombee/code-forge/blob/main/skills/start/SKILL.md)
- [`/handoff` — 대화 전용 맥락 보존과 재시작 프롬프트](https://github.com/ggombee/code-forge/blob/main/skills/handoff/SKILL.md)
- [`session-init.sh` — 새 세션의 progress 자동 주입](https://github.com/ggombee/code-forge/blob/main/hooks/session-init.sh)
- [`pre-compact.sh` — 압축 전 Git 상태 스냅샷](https://github.com/ggombee/code-forge/blob/main/hooks/pre-compact.sh)
- [State Schema — progress와 외부 surface 계약](https://github.com/ggombee/code-forge/blob/main/docs/contracts/state-schema.md)
- [Integration — wired와 designed 구분, Harness 발전 방향](https://github.com/ggombee/code-forge/blob/main/docs/contracts/INTEGRATION.md)
- [Design Principles — 독립성, graceful degradation, 단일 진입점](https://github.com/ggombee/code-forge/blob/main/docs/design-principles.md)
- [Harness Reference — agent·skill·hook·state 카탈로그](https://github.com/ggombee/code-forge/blob/main/docs/REFERENCE.md)
- [Multi-Agent Coordination Guide](https://github.com/ggombee/code-forge/blob/main/instructions/multi-agent/coordination-guide.md)

---

## 한 문장 요약

> 하네스를 레포마다 복사하는 방식에서 벗어나 전역 launcher가 프로젝트에 고정된 팀 코어를 선택하고 플러그인은 얇은 UX만 제공하자. 프로젝트에는 설정과 에이전트 원본만 두고, 트래커 업무 키로 레포 인덱스와 세션 handoff를 연결하자. 코드는 worktree로 계속 격리하고 맥락과 진행 상태만 안전하게 공유하자.
