# Codex 듀얼타깃 로드맵

> code-forge를 Codex CLI에서도 쓰기 위한 단계 계획. 무엇을 옮기고 무엇을 포기하는지 먼저 정한다.
> [codex-coexistence.md](./codex-coexistence.md)와 다른 주제다. 그 문서는 Claude에서 Codex를 **부르는** 이야기이고, 이 문서는 code-forge가 Codex **안에서 도는** 이야기다.

## 상태

초안. 합의·구현 전. 조사 기준일 2026-09-07, code-forge 4.11.0 / Codex CLI 기준.

---

## 1. 제약 — Codex 플러그인이 실을 수 있는 것

근거: `~/.codex/skills/.system/plugin-creator/references/plugin-json-spec.md`

| 매니페스트 키 | 지원 | 비고 |
|---|---|---|
| `skills` | O | 스킬 디렉토리 경로 |
| `mcpServers` | O | 파일 경로 또는 객체 |
| `apps` / `interface` | O | 표시 메타데이터 |
| `commands` | X | 키 자체가 없다 |
| `agents` | X | 키 자체가 없다 |
| `hooks` | X | 스펙 예시엔 있으나 **검증이 거부한다** (plugin-creator SKILL.md:195) |

훅은 플러그인으로 배포할 수 없고 `~/.codex/hooks.json`에 따로 설치해야 한다.

## 2. 현재 구성 대비 판정

| 층 | 규모 | 판정 |
|---|---|---|
| 스킬 | 23개 | 조건부 이식 — 3절 등급 참조 |
| 에이전트 정의 | 14개 `.md` | **포기.** 매니페스트에 키가 없다 |
| 훅 | 스크립트 15개 / 이벤트 10종 | 플러그인 경로 불가. 별도 설치 + 이벤트 대응 조사 필요 |
| MCP | `.mcp.json` | 그대로 이식 |
| `bin/forge`, `tools/` | 셸·lua | 그대로 (플러그인 밖) |

## 3. 스킬 이식 등급

판정 기준은 `CLAUDE_PLUGIN_ROOT` · `.claude/` 경로 · 서브에이전트 참조의 유무다.

| 등급 | 스킬 | 상태 |
|---|---|---|
| **A** — 마커 0 | crawler, research, setup-e2e, setup-test, startup-validator, stats | 1단계 대상 |
| **B** — 마커 1~2 | codex, setup, setup-agent-teams, voice | 조건부, 4단계 |
| **C** — 마커 3+ 또는 서브에이전트 의존 | cleanup, debate, e2e, figma-to-code, forge-status, generate-test, handoff, setup-channels, smith-build, smith-create-agent, start, test | 재설계 필요. 이번 범위 밖 |

> **마커가 없다고 의미상 이식 가능한 것은 아니다.** `voice`는 macOS 단축키, `stats`는 forge-glow 데이터에 기댄다. 1단계에서 A등급 6개에 대해 스킬별 판단을 한 번 거친다.

## 4. 단계

### 1단계 — 스킬 층 최소본 (1~2일)

forge-glow의 듀얼타깃 구조를 복제한다.

```
code-forge/
  .claude-plugin/plugin.json          기존 유지, 손대지 않음
  hooks/                              기존 유지, 손대지 않음
  .agents/plugins/marketplace.json    신규 — Codex 마켓플레이스
  plugins/code-forge/
    .codex-plugin/plugin.json         신규 — Codex 매니페스트
    skills/                           A등급 6개
```

작업 항목:

1. A등급 6개에 `agents/openai.yaml` 추가 (`interface.display_name` · `short_description` · `default_prompt`)
2. 6개 각각 Claude 전제 문장 점검 — 슬래시 커맨드 표기, 훅 의존 서술, 서브에이전트 위임 문장
3. `.codex-plugin/plugin.json` · `.agents/plugins/marketplace.json` 작성
4. Codex에서 설치·호출 확인

완료 조건: Codex CLI에서 6개 스킬이 발견되고 호출된다.

### 2단계 — 훅 이벤트 조사 (반나절)

code-forge가 쓰는 10종 중 Codex에서 실물로 확인된 것은 `PreToolUse`, `UserPromptSubmit` 둘뿐이다. 나머지 8종은 **미확인**이며 추정하지 않는다.

| 이벤트 | Codex 대응 |
|---|---|
| PreToolUse / UserPromptSubmit | 확인됨 |
| SessionStart · Stop · SubagentStop · PostToolUse · PreCompact · PostCompact · Notification · PermissionRequest | 미확인 |

산출물: 이벤트 대응표. 이것 없이 훅 이식 공수를 추정하지 않는다.

### 3단계 — 조사 결과에 따른 분기

- 대응물이 있으면 → 해당 훅만 `~/.codex/hooks.json` 병합 설치 경로로 이식하고 `install.sh`를 확장한다
- 없으면 → 훅 기반 자동화는 **Claude 전용으로 확정**하고 문서에 명시한다

### 4단계 — B등급 흡수 (조건부)

3단계 결과와 1단계 사용 경험을 보고 판단한다. 미리 계획하지 않는다.

## 5. 포기 목록

되돌아와 재론하지 않기 위해 명시한다.

- **에이전트 정의 14개** — Codex 매니페스트에 키가 없다. 필요하면 스킬로 흡수하되 이번 범위 밖이다
- **슬래시 커맨드 네임스페이스** — Codex는 `commands` 키가 없다. 스킬 호출로만 진입한다
- **C등급 스킬 12개** — 서브에이전트·상태파일 의존 재설계는 별건이다

## 6. 하지 않을 것

- 기존 Claude 경로는 건드리지 않는다. `.claude-plugin/plugin.json`과 `hooks/`는 그대로 둔다
- 진행 중인 세션에 영향을 주지 않는다 (code-forge 플러그인은 현재 비활성)
- 전역 `context-handoff` 스킬과 code-forge `handoff`의 통합은 이 로드맵 범위 밖이다

## 7. 열린 질문

- **스킬 배포 방식**: `plugins/code-forge/skills/`를 심볼릭 링크로 둘지 복사할지. 링크는 정본이 하나로 유지되지만 배포 tarball에서 깨질 수 있다
- **버전**: Claude 쪽 4.11.0과 Codex 쪽 버전을 같이 올릴지 분리할지
- **`stats`의 forge-glow 의존**: forge-glow는 이미 Codex 플러그인이므로 경로가 있을 수 있다. 1단계에서 확인한다

## 근거

- Codex 플러그인 스펙: `~/.codex/skills/.system/plugin-creator/references/plugin-json-spec.md`
- 훅 거부 근거: 같은 스킬의 `SKILL.md:195`
- 듀얼타깃 선례: `forge-glow` — `.agents/plugins/marketplace.json`, `plugins/forge-glow/.codex-plugin/plugin.json`
- 스킬 등급 실측: `CLAUDE_PLUGIN_ROOT` 25개 파일, `.claude/` 19개 파일 (2026-09-07)
