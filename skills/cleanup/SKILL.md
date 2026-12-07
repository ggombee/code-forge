---
name: cleanup
description: 저장소 산출물의 삭제 후보를 확인하고 명시적으로 적용한다.
---

# /cleanup

기본 동작은 **dry-run**이다. 현재 프로젝트의 Git 루트를 확인하고 아래 실행기를 사용한다.
사용자의 파일 쓰기·삭제 승인 규칙이 있으면 `--apply` 전에 해당 규칙을 따른다.

## 사용법

```text
/cleanup                 → 삭제 후보와 제외 사유 확인
/cleanup --dry-run       → 동일한 읽기 전용 확인
/cleanup --apply         → 허용된 후보만 삭제
/cleanup --all           → 임시 계획·분석 파일도 후보에 포함 (dry-run)
/cleanup --all --apply   → 임시 파일을 포함해 허용된 후보만 삭제
```

## 실행

`$ARGUMENTS`에서는 `--dry-run`, `--apply`, `--all`만 받는다. 다른 옵션이나 임의 경로는 실행하지 않는다.
프로젝트 루트는 `git rev-parse --show-toplevel`로 확인한다.

```bash
# 기본: 삭제 없이 후보 확인
bash "${CLAUDE_PLUGIN_ROOT}/lib/cleanup.sh" --project-root "$(git rev-parse --show-toplevel)"

# 명시적으로 삭제를 요청한 경우
bash "${CLAUDE_PLUGIN_ROOT}/lib/cleanup.sh" --project-root "$(git rev-parse --show-toplevel)" --apply
```

`--all` 요청이면 위 실행기에 `--all`을 추가한다. `--dry-run`과 `--apply`는 함께 사용하지 않는다.
종료 코드와 JSON의 `candidates`, `deleted`, `preserved`를 확인하여 후보·실제 삭제·제외를 구분해 보고한다.
실행 오류를 숨기거나 후보 수를 실제 삭제 수로 보고하지 않는다.

## 허용 범위

다음 고정 경로 중 **Git에서 무시되는 미추적 일반 파일만** 후보가 된다.

| 대상 | 허용 경로 |
| --- | --- |
| 디자인 참조 이미지 | 프로젝트 루트 `.design-refs/` 바로 아래의 `.png`, `.jpg` |
| `--all` 추가 대상 | `.claude/temp/plan.md`, `.claude/temp/analysis.md` |

하위 프로젝트의 `.design-refs`는 재귀 탐색하지 않는다. `test-results`·`playwright-report`는 이름만으로 소유한 산출물임을 보장할 수 없어 자동 삭제 대상에서 제외한다.

심링크, 중첩 저장소·worktree, 저장소 밖 경로, Git 인덱스 또는 HEAD의 추적 파일은 보존한다.
디렉터리는 재귀 삭제하지 않는다. Git 루트·추적 여부를 확인할 수 없으면 오류로 종료한다.

`.claude/state/reflect.flag`와 품질 로그는 cleanup 대상이 아니다. REFLECT는 필요한 검사가 모두 통과했을 때 해제하거나, 사용자가 원인을 확인한 뒤 `ack: <이유>`로 명시적으로 확인한다.
`e2e/.auth`, `.policy`, `.claude/docs`, 소스 코드와 사용자 문서는 삭제하지 않는다.
