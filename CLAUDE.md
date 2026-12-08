# code-forge

프로젝트 스택에 맞는 에이전트, 스킬, 규칙을 자동으로 제공하는 Claude Code 플러그인.
별도 세팅 단계는 없다. 첫 작업의 환경 점검에서 검사 명령을 저장소에서 찾고, 정할 수 없는 것만 묻는다.
(에이전트/스킬 개수는 디스크가 진실 — `ls agents/*.md | wc -l`, `ls skills/*/SKILL.md | wc -l`)

## 설치

```bash
claude plugin marketplace add https://github.com/ggombee/forge-market.git
claude plugin install code-forge
```

로컬: `claude --plugin-dir /path/to/code-forge` → 상세: README.md

## 역할

1. 사고모델(GROUND→APPLY→VERIFY→ADAPT)과 검증 훅으로 작업 품질 유지
2. 스택 모듈(`modules/`)은 관련 작업에서 필요할 때만 참조. 앱별 약속은 그 앱 폴더의 `AGENTS.md`에 직접 적는다
3. Smith (Claude Code 전용): 프로젝트 전용 에이전트 빌드 (STATE+ACT 컴파일, 필요할 때 직접 호출)

## 핵심 워크플로우

```
/start feature.md   → 새 결함·기능: 준비 → 구현 → 검증 → 커밋 → PR (로컬 규칙이 있으면 따름; 완료 검증/버그 옵션 제시는 규칙·훅에 흡수 — docs/CATALOG.md)
/handoff            → 결정·단계 종료 때 체크포인트 기록, 요청 시 새 세션 열어 인계 (못 열면 프롬프트 복사)
/test               → 준비된 명세의 검증과 테스트 실행 (유닛/E2E/세팅 자동 라우팅)
```

## 자동 적재 규칙 (매 세션/파일별 — 실제 frontmatter가 진실)

| 규칙 | 적재 시점 |
|------|---|
| `rules/thinking-model.md` | **alwaysApply** — GROUND→APPLY→VERIFY→ADAPT |
| `rules/candidate-profile.md` | path-scoped 소스 코드 확장자 — 코드 작업 때만 (프로필 참조 + 소통 보장선 + 커밋 컨벤션) |
| `rules/coding-standards.md` | path-scoped `*.{ts,tsx,js,jsx}` |
| `rules/review-guide.md` | 자동 주입 없음 — 리뷰 에이전트 @-include 전용 (이중 적재 해소) |
| `rules/build-guide.md` | path-scoped `*.{tsx,jsx}` |

## 카탈로그 (단일 소스 — 여기 표를 복제하지 말 것)

| 찾는 것 | 위치 |
|---------|------|
| 에이전트 전체 (4단계 권한) · 스킬 전체 · 훅 · quality-gate · State Layer · 멀티에이전트 · 대장간 체계 | [`docs/REFERENCE.md`](docs/REFERENCE.md) |
| 폐지 스킬(/done /bug-fix /refactor /quality /setup → 대체 매핑) · 모듈 | [`docs/CATALOG.md`](docs/CATALOG.md) |
| 상태/이벤트/통합 계약 | `docs/contracts/` (state-schema · event-schema · INTEGRATION) |
| 외부 도구의 상태 접근 | `bin/forge status --json` (파일 직독 금지) |

## 수정 규칙

이 저장소를 수정할 때의 규칙·금지 작업은 [`AGENTS.md`](AGENTS.md) 참조.
