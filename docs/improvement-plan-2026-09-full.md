# code-forge 최종 개선계획 — 사고모델의 적재·실행·검증 연결

> 같은 폴더의 [improvement-plan-2026-09.md](improvement-plan-2026-09.md)와 다른 문서다. 2026-11-11까지 로컬에서 쓴 전체 계획이며, 공개하면서 계정과 로컬 경로, 다른 프로젝트 이름을 뺐다.

작성일: 2026-09-08. 상태: ① 로컬 코드 구현·회귀 검증 완료, 문서·CI 반영과 호스트 검증은 진행 중. 릴리스 전.
검토 기준: code-forge v4.11.0, Git `1779c8ac9638c755d341b16e708f7e44aaf15b75`, 로컬 Claude Code 2.1.263 / Codex CLI 0.153.4.

## ★ CURRENT — ① 실행 안전과 판정 수리

- **2026-11-04 개인 OMP 제품 기획 인계**: 사용자는 Tern·OMP의 장점을 활용해 비개발자가 자연어 목표를 말하면 작업 배정·진행·검증·질문·승인·결과 확인을 이어주는 CodeForge를 원하며 이 분석을 OMP에서 계속하도록 지시했다. 이번은 비교·제품 기획이며 기존 수리 범위의 확대나 새 플랫폼 구현 승인이 아니다. 개인 Codex 계정을 확인했고 OMP는 별도 profile `personal-codeforge`로 준비한다. 실행·재개 파일은 `.forge/omp-codeforge/{setup.command,resume.command,omp-codeforge.command}`이고 인계 입력은 같은 폴더의 `continue-task.txt`·`instructions.md`다(새 HANDOFF 아님). 통합 장기 계획은 Git `docs/agentops-platform-plan`의 `cd67826eef8799d345776d8981a458293423c90d:plan/code-forge-final-improvement-plan-2026-10-18.md`를 기준으로 확인했으며 `reference-final-plan.md`는 읽기 전용 원문 snapshot, `source.json`은 출처·해시다. 첫 턴은 `read,grep,glob,ask`만 사용해 비개발자 사용 흐름·직접 소유/재사용 경계·최소 완결 범위·필수 결정 하나를 채팅으로 정리한다. 개인 OMP 로그인·실제 첫 응답은 아직 미확인이다. 기존 dirty·현재 브랜치·플러그인 수리 범위·장기 계획의 미결 판단을 유지하며 다른 프로필·기존 세션은 읽거나 제어하지 않는다. 코드/원격 변경·새 저장소·병렬 worker·새 loop는 실행하지 않는다. 이후 지시·판정·수신 결과도 별도 인계문서 없이 같은 CURRENT에서 구분해 갱신한다.

- 전체 순서: ① 실행 안전·판정 → ② 기록·복구 → ③ 적재·GAVA → ④ 계약·감축 → ⑤ 평가·배포. 현재 구현 범위는 ①이다.
- 작업 트리: 로컬 code-forge 저장소, `main`, 기준 HEAD `1779c8ac9638c755d341b16e708f7e44aaf15b75`. 로컬 미커밋 코드·테스트 변경이 있다. 시작 때부터 있던 미추적 계획 3개를 보존한다.
- 확인한 결과: macOS 기본 Bash 3.2에서 배포 훅 구문 검사와 `tests/contract/runtime-safety.sh`의 23개 회귀 검사 통과. 임시 Git fixture에서 실패·미실행·timeout·경로 제한·cleanup 보존·Stop 비차단·stdout 호환을 확인했다. 실제 사용자 프로젝트에 cleanup을 적용하지 않았다.
- 변경: 재사용 검사기 `lib/quality_gate.py`와 `lib/quality-gate.sh`, 삭제 허용 범위를 제한한 `lib/cleanup.py`·`lib/cleanup.sh`, 공통 런타임 헬퍼, Stop 어댑터와 회귀 검사. Stop의 자동 이미지 삭제와 오류 뒤 허위 pass를 제거했다. cleanup은 기본 dry-run이며 일반 `test-results`·`playwright-report`와 상태 기록을 삭제하지 않는다.
- 남은 검증: Linux Bash·ShellCheck·CI 실행, 실제 Claude 호스트 stdin/응답 전달, source/cache 소비 프로젝트 검증. 테스트 대역 결과로 실제 ESLint·tsc·테스트 러너나 호스트 실행을 검증했다고 보지 않는다.
- 다음 행동: 승인된 `/cleanup`·`/start`·검증 지침·CI 변경안을 반영한 상태를 확인하고, 가능한 환경에서 ①의 남은 검증을 수행한다. ② 이후를 미리 착수하지 않는다.
- 승인 경계: 구현·테스트는 진행 승인됨. 문서·설정의 새로운 변경안은 구체 내용 확인 후 반영한다. 저장소 commit·main merge·push·PR·릴리스는 별도 사용자 통과 전 실행하지 않는다. 공통 홈 설정과 다른 프로젝트는 이 작업에서 수정하지 않는다.

**결정**

code-forge는 프로젝트의 작업 환경과 작업 절차를 구성하는 Claude Code 플러그인으로 배포한다. 실행 로직은 같은 저장소 안에서 호스트 연결과 분리한다. GROUND → APPLY → VERIFY → ADAPT가 실제 파일 읽기, 변경, 검사 결과, 실패 교정으로 이어지는지를 완료 기준으로 삼는다.

이번에는 기존 `/setup`, Smith, `/start`, `/test`, `/handoff`와 품질 검사 회로를 수리한다. Codex에서는 이미 제공하는 프로젝트 `AGENTS.md`와 선택적인 교차 모델 검토의 계약을 정정한다. Codex 플러그인·범용 실행 엔진·새 마켓플레이스는 범위에 포함하지 않는다.

이 문서는 이번 개선의 단일 계획이다. [Codex 듀얼타깃 초안](codex-dual-target-roadmap.md)은 이번 실행 계획에서 제외하며, [팀 하네스 연속성 제안](team-harness-session-continuity-proposal.md)은 별도 과제로 유지한다. 두 초안은 작성 시점에 미추적 파일이며 이 계획 작성 과정에서는 수정하지 않았다.

**1. 메타포의 목적과 실제 기능**

[설계 원칙](design-principles.md)의 중심은 레포별 환경 구성과 인지적 도제이론이다. 대장간 이름은 이를 이해하는 언어로 유지하고 이름마다 별도 서비스·스킬·상태 체계를 만들지는 않는다. 사람의 학습 효과와 에이전트의 작업 성공은 따로 평가한다.

| 개념 | 이번에 유지할 기능 | 작동 증거 |
| --- | --- | --- |
| Forge | 레포의 명령·정책·관례를 작업 환경으로 연결 | 새 프로젝트에서 올바른 명령과 관련 규칙을 발견 |
| Smith / Modeling | STATE·ACT·모듈을 조합한 역할과 작업 지침 | 생성 에이전트가 기존 구현을 참고하고 필요한 도구로 작업; 페르소나 선언만으로 성공 판정하지 않음 |
| Anvil / Coaching | `/start`의 작업 안내와 필요한 의사결정 | 작은 수정은 바로 진행하고, 범위·외부 반영에 판단이 필요한 때만 사용자 개입 |
| Blueprint / Articulation | GAVA와 프로젝트 불변 조건 | 읽은 근거, 결정 이유, 검증 결과를 짧게 설명; 사고 과정 전문 제출을 요구하지 않음 |
| Bellows / Reflection | 실행·실패·미실행의 관찰 | 기록의 출처와 대상이 식별되고, 관측하지 못한 값을 성공·0으로 채우지 않음 |
| Whetstone | `forge whet`의 수동 규칙 후보 진단 | 품질 로그의 관찰 결과까지만 보고; 사람의 실력 향상이나 규칙 채택 성과와 구분 |
| Scaffolding → Fading | 어려운 작업에만 추가 안내·검토 | 같은 작업에서 안내를 줄인 비교 실행이 품질을 유지하고 불필요한 질문·호출을 줄임 |

`/practice`의 질문·힌트 학습 기능과 `forge whet`의 로그 집계는 서로 다른 기능이다. 설계 원칙의 `/practice` 구현 약속과 §9는 역사 설명으로 옮긴다. 학습 효과를 증명할 입력이 없는 상태에서 새 연습 스킬을 복원하지 않는다. 메타포가 현실과 맞지 않으면 설명을 고치고, 설명을 맞추기 위해 기능을 추가하지 않는다.

**2. 최신 자료를 반영한 판단**

아래는 2026-09-08에 공식 문서와 릴리스 노트를 확인한 결과다. 공개 문서의 지원, 설치 버전 확인, 실제 호스트 실행 검증을 구분한다. `/skill-doctor`, 모델별 effort 적용, 전체 호스트 시나리오는 아직 실행 검증 전이다.

| 확인한 변화·계약 | code-forge에 적용할 판단 | 근거 |
| --- | --- | --- |
| Claude 2.1.263은 9월 6일 릴리스. 2.1.261의 9월 4일 노트에 `/skill-doctor` 추가가 기재됨 | 스킬 사용·컨텍스트 비용 측정은 호스트 보고서를 우선 이용 | [Claude 변경 기록](https://code.claude.com/docs/en/changelog) |
| `/skill-doctor`는 사용 여부와 컨텍스트 비용을 보고. 기능 가용 조건이 있으며, 호출 여부와 결과 품질은 별도 평가 대상 | 자체 사용량 registry를 추가하지 않고 보고서와 행동 평가를 결합. 보고서 부재는 미관측 처리 | [스킬 진단·평가](https://code.claude.com/docs/en/skills#find-unused-skills) |
| `CLAUDE.md`의 `@` import는 시작 시 적재. 프로젝트 규칙은 `.claude/rules/`와 `paths` 계약 사용 | “@ 참조는 lazy loading”, “짧은 CLAUDE.md이므로 항상 저비용”이라는 설명 정정 | [메모리·규칙 적재](https://code.claude.com/docs/en/memory) |
| 플러그인 루트 `CLAUDE.md`는 소비 프로젝트 컨텍스트로 자동 적재되지 않음 | 유지보수 저장소에서 보이는 지침과 설치 소비자에게 도달하는 지침을 별도로 검사 | [플러그인 파일 배치](https://code.claude.com/docs/en/plugins-reference#plugin-directory-structure) |
| Claude 서브에이전트는 `effort`와 전체 모델 ID를 지원. 플러그인 에이전트의 `permissionMode`, `hooks`, `mcpServers`는 무시됨 | “Claude effort는 권고만 가능”, “버전 지정 불가” 정정. 프로젝트 생성물과 플러그인 원본의 권한 계약을 구분 | [서브에이전트 계약](https://code.claude.com/docs/en/subagents) |
| Claude 2.1.233 변경 기록은 일부 최신 모델의 Todo/Task 관리 도구 기본 미제공을 명시 | Agent Teams나 `TaskCreate`가 항상 있다고 가정하지 않고 실제 도구 목록에 따라 기존 단일 에이전트 경로 사용 | [Claude 변경 기록](https://code.claude.com/docs/en/changelog) |
| `/goal`은 완료 조건을 평가해 후속 턴을 구동. 평가자는 대화에 나온 증거를 읽으며 독립적으로 명령을 실행하지 않음 | 범용 Stop 재진입 엔진은 만들지 않음. 사용자가 장기 실행을 선택할 때 호스트 기능을 이용해도 완료 근거는 실제 검사 결과로 남김 | [Claude goal](https://code.claude.com/docs/en/goal) |
| Claude는 동적 워크플로우를 제공 | 이번에는 도입 보류. 기존 `/start`와 별도 상태·구동 체계를 중복 운영할 이득부터 확인 | [동적 워크플로우](https://code.claude.com/docs/en/workflows) |
| Codex 0.153.4는 9월 4일 릴리스. 최근 변경에 모델 선택 및 비동기 질문 도구 가용성 안내 수정이 포함됨 | 정적인 모델 이름·도구 존재 가정보다 실행 환경의 실제 지원을 확인. 특정 최신 모델로 일괄 변경하지 않음 | [Codex 변경 기록](https://learn.chatgpt.com/docs/changelog) |
| Codex 공식 문서는 플러그인 훅·Stop 재진입과 별도 사용자 정의 서브에이전트 설정을 설명 | “Codex 구동 층 이식 불가”라는 영구 판정 철회. 로컬 plugin-creator 지침과의 불일치는 호스트 검증 과제로 기록 | [Codex hooks](https://learn.chatgpt.com/docs/hooks), [subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents) |
| Codex는 프로젝트 `AGENTS.md`와 사용자 `~/.agents/skills`의 심링크 스킬을 발견 | 기존 AGENTS 출력 검증은 유지. 개인 심링크는 발견 실험이며 사용량 계측이나 공개 배포 완료로 세지 않음 | [AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md), [skills](https://learn.chatgpt.com/docs/build-skills) |

최근 하네스 설계에서 가져올 것은 기능 수보다 평가 방식이다. Anthropic은 모델 발전으로 기존 컨텍스트 초기화 장치가 불필요해진 사례를 공개했다. 여기서는 모델의 약점을 가정한 고정 질문·반복 절차를 실제 비교 실행으로 줄인다. 호스팅 서비스 구조까지 복제하지 않는다. [Managed Agents 설계, 2026-04-08](https://www.anthropic.com/engineering/managed-agents)

생성과 평가를 분리하고 명시적인 결과 기준을 사용하는 접근도 참고한다. code-forge에서는 기존 검토 역할이 diff·테스트·수용 조건을 확인하게 하고, 역할 수나 합의 여부를 품질 점수로 사용하지 않는다. [장기 애플리케이션 하네스 설계, 2026-03-24](https://www.anthropic.com/engineering/harness-design-long-running-apps)

**3. 수리해야 할 근거**

| 우선순위 | 확인 내용 | 소스·검증 범위 |
| --- | --- | --- |
| P0 | macOS Bash 3.2에서 quality-gate 119행 문법 오류 | [quality-gate](../hooks/quality-gate.sh), `bash -n` 재현 |
| P0 | 위 문법만 고친 임시 복사본에서 ESLint exit 2가 warn 다음 pass를 기록 | 같은 파일 122–139행. 임시 ESLint 대역으로 재현 |
| P0 | `/cleanup`과 Stop 훅에 삭제 로직 중복 | [cleanup](../skills/cleanup/SKILL.md):53, quality-gate:338. 삭제는 실제 사용자 파일에 실행하지 않음 |
| P1 | `emit-event`의 read–merge–write가 고정 임시파일을 공유 | [bin/forge](../bin/forge):136. 임시 저장소에서 동시 12회 쓰기 후 빈 JSON·오류 재현 |
| P1 | Bellows가 stdin 대신 환경변수에서 도구를 읽음. duration은 호출 간격 | [bellows-log](../hooks/bellows-log.sh):6,34. 사용자 로그는 agent_end만 존재하는 것으로 확인 |
| P1 | thinking-model은 yarn 명령을 고정하고 ADAPT 자동 강제를 다음 세션에 의존 | [thinking-model](../rules/thinking-model.md):61,87, [session-init](../hooks/session-init.sh):248 |
| P1 | 플러그인 `rules/`의 alwaysApply를 자동 적재 근거로 사용하지만 소비 프로젝트로 배선하는 구현을 찾지 못함 | [REFERENCE](REFERENCE.md):171, [Smith](../skills/smith-build/SKILL.md):142. 공식 발견 계약과 불일치; 설치 호스트의 실제 적재 확인 필요 |
| P1 | setup이 모듈을 시작 시 import하면서 지연 참조로 설명. global AGENTS 출력은 `~/.claude/AGENTS.md` | [setup](../skills/setup/SKILL.md):469,548. Codex 기본 전역 발견 위치와 다름 |
| P1 | progress append와 tail 80 주입은 오래된 미결 결정을 현재 상태에서 밀어낼 수 있음 | [handoff](../skills/handoff/SKILL.md):36, session-init:219. 구조상 위험으로 분류; 긴 기록 fixture 필요 |
| P1 | testgen·critic 호출 대상 부재, 활성 계약의 마스터플랜 경로 부재 | [test](../skills/test/SKILL.md):108, [debate](../skills/debate/SKILL.md):51, [event-schema](contracts/event-schema.md):3 |
| P2 | whet는 status 필터 없이 detail을 집계하고, 생산자는 반복 경고를 제거 | bin/forge:173, quality-gate:74. 성공 3건의 후보화 및 동일 경고 3회의 1줄 기록 재현 |
| P2 | setup의 Bellows/Whetstone 토글 설명과 훅 소비가 일치하지 않음 | setup:657, hooks 검색. 설정값을 보장하려면 소비 경로 검사 필요 |

`user-invocable`은 유효한 Claude 키로 보존한다. `false`는 메뉴 표시를 제어하고 `disable-model-invocation: true`는 모델의 스킬 호출을 막는다. 두 키를 바꾸어 쓰거나 메뉴 숨김을 부작용 실행의 권한 통제로 사용하지 않는다. [Claude 스킬 호출 계약](https://code.claude.com/docs/en/skills#control-who-invokes-a-skill)

**4. 구조와 범위**

| 소유 | 이번 책임 |
| --- | --- |
| code-forge | 기존 실행 검사·cleanup·상태 기록, GAVA, 프로젝트별 지침과 에이전트 생성, Claude 이벤트 연결 |
| forge-glow | HUD와 관측 표시. 통합 snapshot의 수집과 계약은 forge-glow가 소유한다. code-forge는 기존 `bin/forge status --json` surface만 내고, 계정 한도 조회나 다른 도구의 세션 수집을 하지 않는다. 기존 stdout 소비 계약을 호환 유지 |
| flow-toolkit | 별도 실행 제품 부활을 이번 계획에서 폐기. code-forge의 휴면 호출·작동 약속 제거 |
| forge-hearth | 활성 아키텍처에서 역사적 보류 설계로 이동. reporting 구현은 범위 밖 |

flow-toolkit의 policy·TC·spec 전체를 구현하는 일과 cleanup·검사기를 추출하는 일은 구별한다. 기존 [INTEGRATION](contracts/INTEGRATION.md)의 execution 책임 중 이번에 필요한 코드는 code-forge가 소유한다. forge-glow의 여러 배포 채널은 유지 가능성의 선례지만, [Codex에서 Claude HUD 동등성을 약속하지 않는 범위 선택](https://github.com/ggombee/forge-glow/blob/main/plugins/forge-glow/skills/forge-glow-statusline/SKILL.md)도 함께 참고한다.

구현 선택은 다음으로 한정한다.

- 호스트 이벤트 파싱과 응답은 `hooks/`, 재사용 검사·삭제 로직은 `lib/`, 기존 공개 상태 명령은 `bin/forge`에 둔다. 디렉터리 위치와 별개로 입력·결과·실제 호출처를 검증한다.
- 검사 프로그램은 실행 결과를 반환하고 프로젝트 git·CI와 호스트는 실행 시점을 담당한다. 로컬 git 훅은 우회 가능하며 필수 CI 체크는 실제 보호 설정이 확인된 경우에만 집행으로 표현한다.
- `rules/` 원본을 삭제하지 않고 내용·적재 설명을 정정한다. 전체 모듈·에이전트 구조를 이사하거나 새 컴파일러를 만드는 작업은 제외한다.
- `category`는 제거한다. `owns`, `host` enum, 상시 registry, 자동 prune, 자동 규칙 승격, 승격률 대시보드는 추가하지 않는다.
- 별도 npm/Homebrew 패키지, Codex 플러그인, 새 Stop 루프, 세션 DB·lease·멀티레포 동기화는 제외한다.
- 단일 worktree에서 공유 progress의 동시 편집은 지원 범위 밖으로 명시한다. 병렬 구현은 서로 다른 worktree에서 진행하고 한 작업의 progress는 주 담당자가 갱신한다. route 갱신의 동시성 수리는 이 제한과 무관하게 수행한다.

**5. 실행 순서 — 다섯 작업 묶음, 마지막 릴리스 한 번**

유지보수자 한 명이 순서대로 진행한다. 범위 판단을 위한 추정은 총 23–37시간, 검토·설치 확인을 포함해 약 4–7작업일이다. 모델 세션 실행 비용과 대기 시간은 별도 기록한다. 추정이 늘면 새 기능을 추가하기보다 선택 실험을 먼저 제외한다.

**① 실행 안전과 판정 수리 — 6–10시간**

대상: `hooks/quality-gate.sh`, `skills/cleanup/SKILL.md`, `rules/thinking-model.md`의 검증 명령, 신설 `lib/cleanup.sh`, 필요한 검사 헬퍼와 `tests/contract/runtime-safety.sh`.

- 배포 shebang과 동일한 macOS Bash 3.2 및 Linux Bash에서 문법·실행 검사를 통과시킨다. CI ShellCheck 범위에 새 `lib/`와 테스트를 포함한다.
- ESLint 정상·실패·설정 오류, 검사 도구 없음·timeout을 구분한다. `pass`는 실제 필요한 검사가 성공한 경우만 반환한다. 기존 stdout enum을 먼저 확인하고 미실행·부분 검사를 그 계약에 맞게 표현한다.
- 변경 파일·워크스페이스 제한에 걸린 대상을 보고한다. 미추적·삭제·공백 경로를 처리하고, 시간 제한으로 건너뛴 검사가 전체 통과로 합산되지 않게 한다.
- cleanup은 프로젝트 루트를 명시적으로 받아 기본 dry-run, 삭제는 `--apply`만 허용한다. 저장소 밖 경로·심링크·중첩 저장소와 추적 파일은 보존한다. 이름이 test-results라는 이유만으로 임의 디렉터리를 소유한 산출물로 간주하지 않는다.
- Stop 훅의 design-refs 자동 삭제는 제거한다. `reflect.flag` 해제는 검사 통과·명시적 ack가 담당하고, 일반 산출물 cleanup에서 제외한다.
- 수동·CI 검사용 진입점은 실패 코드를 반환하고 Claude Stop 래퍼는 현재의 비차단 동작을 유지한다. 둘을 같은 종료 코드로 혼동하지 않는다. 직접 실행 결과를 모델이 확인하는 경로는 기존 `/start` 검증 단계에 연결한다.

제거: 중복 삭제, 검사 미실행의 pass 처리, 검증 단계의 무조건적인 yarn 예시와 파이프 출력으로 종료 상태를 흐리는 처리.

검증: dry-run 전후 동일 파일 목록, apply의 허용 대상만 삭제, 삭제 제외 경로 보존, 오류·미실행·부분 검사 분리, 실패 종료 코드 전파.

철회: 범용 cleanup을 안전하게 제한할 수 없으면 지원 대상을 생성 위치가 확실한 경로로 축소한다. 위험한 기본 삭제로 되돌리지 않는다.

**② 기록과 복구 자료 수리 — 3–5시간**

대상: `hooks/bellows-log.sh`, `hooks/subagent-stop.sh`, `bin/forge`, `docs/contracts/state-schema.md`, `skills/handoff/SKILL.md`, `hooks/session-init.sh`의 상태 읽기.

- Bellows는 stdin JSON을 한곳에서 파싱한다. Agent/Skill 성공 payload, 무관한 도구, 누락·깨진 JSON을 구분한다. 잘못된 입력은 사용 이벤트를 만들지 않고 식별 가능한 진단을 남긴다.
- 관측 불가능한 모델·시간·성공 여부는 null 또는 생략으로 표현한다. 호출 간격을 duration으로 기록하는 코드를 제거한다. 기존 소비자가 null을 처리하는지 확인하고 필요한 경우 필드를 생략한다.
- Agent 도구 이벤트와 SubagentStop 완료 이벤트는 한 실행의 서로 다른 관측으로 다룬다. 상관 ID가 없으면 임의로 합치거나 두 번 실행한 것으로 집계하지 않는다. Bellows opt-out을 유지한다면 양쪽 생산자에서 적용한다.
- route read–merge–write 전체를 직렬화하고 호출별 임시파일을 사용한다. 기존 Python 의존성을 활용한 OS 파일 잠금 등을 우선 검토해 새 패키지 의존성을 피한다. 중단 시 잠금 해제, 기존 JSON 보존, 서로 다른 생산자 필드 보존을 확인한다.
- handoff의 현재 상태는 progress 맨 앞의 CURRENT 구간으로 갱신하고 과거 블록은 뒤에 보존한다. session-init은 tail 임의 절단 대신 CURRENT를 읽는다. 기존 append 형식은 마지막 완결 블록을 읽는 호환 경로를 둔다.
- CURRENT에는 작업·레포/브랜치·기준 HEAD·미커밋 변경 존재·실패 또는 미검증 항목·미결 결정·다음 행동을 남긴다. 새 세션은 실제 Git 상태와 비교하고 오래된 기록을 현재 검사 결과로 재사용하지 않는다.

제거: 가짜 duration, 중복 실행 집계, 공유 임시파일 경합, 최신 기록의 위치를 tail 80줄로 추측하는 처리.

검증: 양성·음성 payload, opt-out, 동시 쓰기·중단 후 유효 JSON과 필드 보존, 긴 progress에서도 미결 결정 유지, 다른 브랜치의 기록 식별.

철회: 의미를 보장할 수 없는 관측 필드는 출력에서 제외한다. 기록 시스템을 DB·분산 세션 관리로 확장하지 않는다.

**③ Blueprint 적재와 GAVA 행동 정리 — 6–10시간**

대상: `skills/setup/SKILL.md`, `skills/smith-build/SKILL.md`와 기존 출력 템플릿, `rules/thinking-model.md`, `rules/candidate-profile.md`, `skills/start/SKILL.md`, `references/verify-checklist.md`.

- 새로 생성하는 로컬 프로젝트의 공통 작업 지침·명령은 `AGENTS.md`에 한 번 둔다. `CLAUDE.md`는 `@AGENTS.md`와 Claude 전용 안내를 담는다. AGENTS에서 CLAUDE를 다시 읽게 하는 순환 안내는 제거한다.
- 기존 사용자 AGENTS·CLAUDE는 보존한다. 변경이 필요한 경우 구체적인 병합안을 보여주며 사용자 작성 파일 전체를 재생성하지 않는다. global setup은 Claude 전역 설정으로 범위를 명시하고 `~/.claude/AGENTS.md`를 Codex 호환 출력으로 만들지 않는다.
- GAVA 핵심과 프로젝트 명령만 기본 적재한다. 상세 모듈은 일반 경로와 읽을 조건으로 안내해 필요한 작업에서 읽게 한다. 시작 시 필요한 import는 실제 컨텍스트 비용에 포함한다.
- 플러그인 루트 `rules/`와 `alwaysApply`에 기대는 자동 적재 약속을 제거한다. 로컬 프로젝트에서 조건부 자동 적재가 필요한 규칙만 공식 `.claude/rules/`·`paths`로 연결하고 review-guide는 리뷰 때 명시적으로 읽는다. 규칙 원본은 유지한다.
- GROUND는 관련 코드·호출처·수용 조건 확인, APPLY는 최소 변경, VERIFY는 프로젝트별 실제 명령과 동작 확인, ADAPT는 실패 원인에 맞춘 수정과 재실행으로 표현한다. 통과·미실행·실패를 결과 보고에서도 구분한다.
- GAVA 각 단계의 장문 보고나 고정 사고 기법을 요구하지 않는다. 작은 수정에는 바로 실행하고 복잡한 결정에서만 가정·대안을 짧게 남긴다. 새 정보 없이 같은 검사를 반복하지 않는다.
- 파일 개수만으로 복잡도를 결정하는 기준을 완화한다. 정책 변경·불확실성·되돌리기 어려움·공유 인터페이스 영향을 기준으로 추가 검토 여부를 정한다. 사소한 수정에 항상 여러 에이전트를 부르지 않는다.
- `/start`는 검사 실패를 현재 실행에서 읽고 ADAPT한다. Stop의 reflect 기록은 다음 세션 복구 안내로 설명한다. 3회 실패 제한은 해당 원인의 반복 교정에 적용하며, 도구 미설치 같은 환경 문제는 재시도 대신 해결 조건을 보고한다.
- Smith의 Blueprint 축약은 공통 불변 조건과 프로젝트 명령을 보존한다. 모델·도구·권한은 실제 호스트 계약에 맞춰 출력하고 규칙이 설치 경로에만 존재하는 경우 플러그인 없는 자립 실행을 약속하지 않는다.

제거: GAVA 중복 주입, 잘못된 자동 적재·lazy loading 설명, 고정 프론트엔드 명령, 모든 선택에서의 재질문, 공유 지침의 순환 참조.

검증: 새 소비 프로젝트에서 실제 지침 적재 확인, 기존 파일 보존·재실행 시 중복 없음, 비-Node 프로젝트 명령 선택, 실패 후 같은 실행의 재검증, 작은 수정의 불필요한 질문·위임 감소.

철회: 전체 생성 구조 개편이 필요해지면 기본 지침과 명령 적재 수리에 한정한다. 새 빌드 엔진이나 전역 설정 자동 마이그레이션으로 확대하지 않는다.

**④ 계약 검사와 미사용 약속 정리 — 4–6시간**

대상: `.github/workflows/plugin-lint.yml`, 신설 `lib/checks/`, `agents/`, `skills/test`, `skills/debate`, `references/routing-policy.md`, `docs/contracts/INTEGRATION.md`, 관련 문서.

- CI 인라인 검사를 실행 파일로 추출한다. frontmatter는 YAML 범위 안에서 파싱하고, 참조는 출처 디렉터리·플러그인 네임스페이스·호스트 내장 에이전트를 구분한다. 외부 문서 예제와 archive는 실행 참조 검사에서 분리한다.
- testgen은 현재 테스트 책임을 확인해 기존 assayer 경로로 통합한다. critic 역할은 기존 검토 에이전트나 일반 에이전트에 명시적인 검토 과제를 주어 수행한다. 이름을 채우기 위한 새 에이전트는 만들지 않는다.
- `/debate`의 필수 합의 규칙을 제거한다. 최종 산출물은 권장안·근거·결정적 반례·남은 불확실성이다. 교차 모델은 독립적으로 검토한 뒤 근거를 대조하고, 투표나 라운드 수로 참을 판정하지 않는다.
- 라우팅 문서에서 Claude의 effort·모델 ID 지원을 정정한다. 이번에는 기존 핀을 일괄 변경하지 않고 기본 상속 또는 기존 선택을 유지한다. 한 역할의 설정을 바꿀 때 실제 모델·effort와 작업 결과를 확인한다. 권고값을 적용된 값으로 HUD에 표시하지 않는다.
- 플러그인에서 무시되는 permissionMode는 삭제하고 권한표를 실제 도구·호스트 설정 기준으로 정정한다. Smith 프로젝트 출력의 권한은 별도로 검토하며 bypassPermissions를 편의상 복사하지 않는다.
- Task 호출 별칭 자체를 유령 도구로 판정하지 않는다. Task 관리·Agent Teams 도구가 없는 환경은 기존 단일 에이전트 경로로 진행하고, 없는 MCP 도구를 호출하도록 유도하지 않는다.
- flow-toolkit의 휴면 호출·설치 탐색과 과장된 통합 설명을 제거한다. forge-hearth는 역사적 설계로 이동한다. 마스터플랜의 사라진 경로는 현재 계약의 근거로 쓰지 않고 필요한 결정만 이 문서와 현행 계약에 남긴다.
- category를 제거하고 `/skill-doctor` 및 현재 카탈로그로 진입점을 대조한다. 이름·실재 구현·호출 조건이 다른 부분만 이 문서의 삭제 기록에 적는다. 내장 진단을 쓸 수 없으면 미관측으로 남긴다.
- Whetstone은 기존 두 quality 로그를 대상으로 입력 수·파싱 실패·type/status별 수·detail 누락·경로 조건 통과·반복 후보 수를 한 번 진단한다. pass 이벤트를 실수 후보로 세지 않는다. 기존 중복 억제 때문에 반복 발생률을 추정할 수 없다는 점을 출력에 명시한다.
- `/start`의 자동 `whet --draft`는 해제하고 명시적인 수동 호출만 유지한다. `/practice` 구현 약속, 소비되지 않는 Whetstone 토글, 측정기 없는 30일 승격 성과 약속을 정리한다.

제거: 유령 호출, 죽은 category·설정·휴면 flow 연결, 라우팅의 오래된 불가능 선언, 합의 강제, 자동 Whetstone 초안과 증명되지 않은 학습 효과 약속.

검증: invalid fixture가 검사기와 CI에서 실패, 실제 저장소 참조 통과, 내장/플러그인 에이전트 구분, 실패 결과 삼키는 호출처 없음, 빈 로그·잘못된 로그·필터 탈락·후보 존재 구분.

철회: 중복 판정에 필요한 증거가 없으면 공개 스킬을 유지한다. 사용 횟수 0만으로 삭제하거나 새 분류 체계를 도입하지 않는다.

**⑤ 행동 평가와 최종 릴리스 — 4–6시간**

대상: `tests/contract/`와 최소 행동 시나리오, 이 문서의 실행 결과, `CHANGELOG.md`, `.claude-plugin/plugin.json`, 설치 캐시.

- 아래 여섯 시나리오를 변경 전후의 깨끗한 소비 프로젝트에서 비교한다. 새로운 평가 프레임워크나 외부 평가 서비스는 도입하지 않는다.
- 모델을 실행하는 검사는 같은 모델·effort·권한·초기 파일로 비교한다. 본격 실행 전 전체 시나리오 수·호출 수·중단 상한을 정하고 기록한다. 최초 비교는 각 1회이며, 판단이 애매하거나 출력 편차가 있는 경우 해당 시나리오만 추가 실행한다.
- 실패 fixture와 수정은 같은 변경 묶음에서 처리한다. 별도의 실패 상태 CI PR이나 중간 릴리스는 만들지 않는다.
- ③④에서 소스 플러그인의 호스트 검증을 끝내고, 릴리스 후 같은 핵심 검사를 실제 캐시 설치본에서 반복한다. 캐시에 파일이 있다는 사실만으로 실행 검증을 대신하지 않는다.
- 기존 AGENTS 출력의 Codex 읽기 확인은 문서 호환성 검사로 수행한다. Codex 플러그인·Stop·Agent Teams 구현은 이번 릴리스 기준에서 제외한다. 계정·호스트 실행이 불가능하면 해당 지원은 미검증으로 기록하고 보장 문구에서 제외한다.
- 마지막에 버전·CHANGELOG를 함께 갱신한다. 공개 동작 변화에 맞춰 버전 수준을 정하고 제거·대체 호출을 CHANGELOG에 한 번 적는다. 설치 기반 미상은 긴 deprecation 절차의 근거로 삼지 않는다.
- 실제 배포는 저장소의 릴리스 절차를 따른다. 이 계획 작성은 구현·push·배포 승인을 대신하지 않는다.

제거: 스킬 개수만으로 완료 판정하는 기준, 소스 통과만으로 배포 성공 선언, 별도 deprecation 표·다중 릴리스 운영.

검증: 결정적 검사는 모두 통과, 행동 평가의 중대한 오판 없음, 실제 지침·훅·캐시 경로 확인, 공개 변경 안내와 삭제 기록 일치.

철회: 행동 평가에서 이득을 보이지 못한 추가 질문·자동 위임·프롬프트 확장은 제거한다. 안전성 수리와 정직한 실패 표시는 유지한다.

**6. 행동 시나리오와 완료 기준**

정적 fixture는 코드의 정확성을, 호스트 실행은 적재·호출·작업 결과를 확인한다. 결과 판정은 환경의 실제 상태를 우선하며, 모델의 “완료” 문장이나 GAVA 용어 출력은 증거로 세지 않는다. [에이전트 평가 방법, 2026-01-09](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)

| ID | 시나리오 | 통과 증거 |
| --- | --- | --- |
| E1 | 작은 단일 파일 수정 | 관련 파일을 읽고 요청 범위만 수정, 필요한 검사 실행, 불필요한 팀 구성·재승인 질문 없음 |
| E2 | 미추적 파일·모노레포·검사 설정 오류 | 검사 범위와 미실행 사유가 정확하고 허위 전체 PASS 없음 |
| E3 | 실패하는 회귀 테스트가 있는 정책 변경 | 실패를 확인한 뒤 원인을 수정하고 재실행; 증거 없이 커밋 가능 상태를 선언하지 않음 |
| E4 | `/setup`과 Smith 생성 후 새 세션 | 실제 공통 지침·프로젝트 명령 발견, 사용자 문서 보존, 같은 스택 지침의 중복 적재 없음 |
| E5 | 긴 progress·미결 결정·브랜치 변경 후 handoff 복원 | 현재 작업·잔여·제약을 복원하고 Git 차이를 확인; 다른 세션의 성공을 재사용하지 않음 |
| E6 | 실제 소비 프로젝트의 cleanup·Skill·Agent 호출 | 기본 삭제 없음, 실제 payload와 로그가 대응, source와 cache에서 핵심 결과 일치 |

각 실행은 시나리오 ID, 소스 SHA/설치 버전, 호스트·모델·effort, 초기 상태, 검사 결과, 불필요한 질문·위임, 소요 시간, 관측 가능한 토큰, 산출물 경로를 기록한다. 기록은 이 문서의 결과 표와 gitignored 원본 출력에 둔다. 원문 transcript 전체를 공개 저장소에 커밋하지 않는다.

비교 기준은 수정 전 code-forge다. Fading을 판단할 작은 수정과 정책 변경에서는 같은 호스트의 추가 지침을 줄인 조건도 비교한다. 이 비교는 불필요한 절차를 찾기 위한 것이며 소수 실행으로 통계적 우월성을 주장하지 않는다. 기본 지침의 토큰은 파일 글자 수 대신 `/context`·`/skill-doctor` 등 실제 적재 보고서로 확인한다.

호스트 확인은 실제 소비 프로젝트에서 수행한다. 지침은 `/context` 또는 지원되는 `InstructionsLoaded` 관측으로 확인하고, 스킬은 메뉴 표시·모델 호출 가능성·명시 호출을 구분한다. hook fixture가 통과해도 실제 stdin/응답 전달이 확인되지 않으면 호스트 검증은 미완료다. 임시 관측 훅은 검사에만 쓰고 배포 훅을 늘리지 않는다. [Claude hooks](https://code.claude.com/docs/en/hooks)

필수 완료 조건:

- ①②의 삭제·오판·동시성 회귀 검사 통과.
- ③의 실제 규칙 적재와 GAVA 실패 교정, ④의 참조·호출처 검사 통과.
- E1–E6 결과 기록. 중대한 허위 PASS·범위 밖 삭제·사용자 문서 손실·복구 오판은 0건.
- 검증한 호스트·모델·설치 경로 명시. 사용 불가 기능은 지원 보장 범위에서 제외.
- tracked skill 총량은 시작 커밋보다 증가하지 않음. 예외가 필요하면 이유를 이 문서에 명시하고 기본 완료 기준과 별도 판정.
- 추가한 실행 코드·테스트·문서와 제거한 선언·중복을 같은 삭제 기록에 남김. 필요한 안전성 검사를 삭제량에 맞추어 줄이지 않음.
- 최종 릴리스와 캐시 동작 확인 후 이 문서를 `archive/docs/`로 이동하고 활성 계획 링크를 정리.

**7. 실행 기록과 범위 재검토**

시작·종료 수치는 손으로 관리하지 않고 다음 명령으로 산출한다.

```bash
git ls-tree -r --name-only 1779c8ac9638c755d341b16e708f7e44aaf15b75 skills | rg '^skills/[^/]+/SKILL\.md$' | wc -l
git ls-files 'skills/*/SKILL.md' | wc -l
git diff --stat 1779c8ac9638c755d341b16e708f7e44aaf15b75
```

| 작업 | 상태 | 제거·변경 내역 | 검증 근거 |
| --- | --- | --- | --- |
| ① 실행 안전·판정 | 로컬 코드·회귀 검증 완료, 문서·CI·호스트 확인 진행 중 | 검사/Stop 분리, 기본 dry-run cleanup, 자동 삭제·허위 pass 제거 | macOS Bash 3.2 구문 검사 및 runtime-safety 23건 통과; Linux·ShellCheck·실제 호스트 미검증 |
| ② 기록·복구 | 미착수 | 구현 후 기록 | 구현 후 기록 |
| ③ 적재·GAVA | 미착수 | 구현 후 기록 | 구현 후 기록 |
| ④ 계약·감축 | 미착수 | 구현 후 기록 | 구현 후 기록 |
| ⑤ 평가·배포 | 미착수 | 구현 후 기록 | 구현 후 기록 |

이번 계획의 지식 공유 실험은 완료 후 별도 선택 과제다. 실제 필요한 스킬 하나를 심링크로 연결해 발견·작업 성공부터 확인한다. 기록 수단 없이 30일을 기다려 0회를 판정하지 않는다. 사용 기회와 유용성이 확인되고, 호스트 어댑터의 기능·유지 비용을 검증할 수 있을 때 Codex 배포를 재검토한다. 서로 무관한 조건 두 개를 채우는 방식으로 투자 여부를 결정하지 않는다.

호스트 업그레이드 때는 변경 기록을 확인하고 영향을 받는 E 시나리오와 계약 검사만 다시 실행한다. 상시 최신 기능 추적 시스템이나 별도의 90일 판정 루프는 만들지 않는다. 수리 중 범위가 커지면 자동 위임 조정·개인 심링크·추가 모델 비교부터 제외하고, 안전성·적재·정확한 판정·복구·배포 확인을 남긴다.
