---
name: cleanup
description: 에이전트 작업이 남긴 Git 워크트리·로컬 브랜치·핸드오프 문서·/tmp 임시 파일과 저장소 산출물(디자인 참조 이미지, 임시 계획 파일)을 점검하고 승인받은 것만 정리한다. "워크트리 정리", "브랜치 정리", "임시 파일 정리", "다 쓴 핸드오프 정리", "로컬 정리해줘" 요청, 작업·PR 병합 뒤, 핸드오프 문서의 모든 작업이 끝났을 때 사용한다. 빌드 캐시만 지우는 일, 원격 브랜치 삭제, 파일 한두 개 삭제에는 쓰지 않는다.
---

# /cleanup

하네스와 저장소 규칙은 작업마다 워크트리·브랜치·초안·스크립트를 새로 만든다. 이 스킬은 그 뒷정리를 한 곳에서 한다.

## 원칙 (두 모드 공통)

- 기본은 읽기 전용이다. 점검(`scan`, dry-run)은 아무것도 지우지 않는다.
- 지우기 전에 종류별 개수·용량·대표 경로를 보여 주고 승인을 받는다. 종류마다 따로 묻는다. 사용자의 파일 쓰기·삭제 승인 규칙이 있으면 그 규칙을 따른다.
- 잃는 것이 없는 것만 지운다. 미커밋 변경, 원격에 없는 커밋, 진행 중인 병합, 열린 PR, 실행 중인 프로세스, 최근 사용, 무엇인지 모르는 파일(캐시가 아닌 무시 파일, 로그·증거 등)이 하나라도 있으면 남긴다.
- 강제하지 않는 명령을 쓴다. 워크트리는 `git worktree remove`, 브랜치는 `git branch -d`, 파일은 휴지통으로 옮긴다. `-D`는 PR이 병합됐거나 같은 커밋이 원격에 있을 때만 쓴다.
- 원격 브랜치 삭제, `reset`·`clean`·`stash`·`checkout`은 하지 않는다.
- 실행 오류를 숨기거나 후보 수를 실제 삭제 수로 보고하지 않는다.

## 사용법

```text
/cleanup --workspace     → 워크트리·브랜치·핸드오프·tmp 점검 (아래 A)
/cleanup                 → 저장소 산출물 삭제 후보와 제외 사유 확인 (아래 B)
/cleanup --dry-run       → B와 동일한 읽기 전용 확인
/cleanup --apply         → B의 허용된 후보만 삭제
/cleanup --all           → B에 임시 계획·분석 파일도 포함 (dry-run)
/cleanup --all --apply   → 임시 파일을 포함해 B의 허용된 후보만 삭제
```

자연어로 워크트리·브랜치·핸드오프·임시 파일 정리를 요청하거나, 핸드오프 문서의 모든 작업이 끝나 `handoff`가 이 스킬을 부르면 A로 진행한다.

## A. 작업 공간 정리 (워크트리·브랜치·핸드오프·tmp)

스크립트는 이 스킬 폴더의 `scripts/workspace_cleanup.py`다. Claude Code 플러그인에서는 `${CLAUDE_PLUGIN_ROOT}/skills/cleanup/scripts/workspace_cleanup.py`다.

1. **범위 정하기.** 저장소, 핸드오프를 찾을 폴더, `/tmp` 포함 여부를 정한다. 활성 체크포인트(CURRENT)와 저장소 안내에 적힌 현재 작업 워크트리·브랜치는 `--keep`/`--keep-branch`로 넘긴다.
2. **점검.**

   ```bash
   python3 <skill-root>/scripts/workspace_cleanup.py scan \
     --repo <저장소> [--repo <저장소> ...] \
     [--handoff-root <폴더>] [--tmp] \
     [--keep <보존 경로>] [--keep-branch <브랜치>] \
     [--gh] [--fetch] [--sizes] [--days 3]
   ```

   - `--gh`: PR 상태(OPEN·MERGED·CLOSED)를 함께 본다. 스쿼시 병합된 브랜치를 찾으려면 필요하다.
   - `--fetch`: 원격 기준을 최신으로 맞춘다. 네트워크가 없으면 빼고, 결과가 마지막 fetch 기준임을 알린다.
   - `--sizes`: 삭제 후보 용량을 잰다. 워크트리가 많으면 오래 걸린다.
   - 결과는 `~/.cache/workspace-cleanup/plan.json`에 저장되고 종류·분류별 개수가 출력된다. 분류는 `safe`(잃는 것 없음)·`review`(이유 확인 필요)·`keep`(남김)이다. 핸드오프 문서는 항상 `review`다. 완료 여부는 사람이 정한다.
3. **보고.** 종류(워크트리·브랜치·핸드오프·tmp)별로 `safe`/`review`/`keep` 개수와 용량, 대표 경로 몇 개, `review`의 주요 이유를 표로 보여 준다. 계획 파일 전체를 붙여 넣지 않는다.
4. **승인.** 종류별로 "safe 전체 정리 / 항목 골라서 / 그대로 둠"을 묻는다. `review` 항목은 사용자가 id를 고를 때만 포함한다.
5. **정리.** 승인 범위만 실행한다. `apply`는 실행 직전에 항목마다 상태를 다시 확인하고, 그 사이 바뀐 것(변경 생김·사용 시작·새 커밋)은 건너뛴다.

   ```bash
   python3 <skill-root>/scripts/workspace_cleanup.py apply --all-safe --kind worktree
   python3 <skill-root>/scripts/workspace_cleanup.py apply --ids 12,15,40
   ```

6. **결과 보고.** 정리·건너뜀·실패 개수와 건너뛴 이유, 휴지통 위치(`~/.Trash/workspace-cleanup-<시각>/`), 확보한 용량(`df -h` 전후)을 알린다. 핸드오프 체크포인트가 지운 경로를 가리키면 그 사실을 알리고 체크포인트 갱신은 따로 승인받는다.

## B. 저장소 산출물

`$ARGUMENTS`에서는 `--dry-run`, `--apply`, `--all`만 받는다. 다른 옵션이나 임의 경로는 실행하지 않는다. 프로젝트 루트는 `git rev-parse --show-toplevel`로 확인한다.

```bash
# 기본: 삭제 없이 후보 확인
bash "${CLAUDE_PLUGIN_ROOT}/lib/cleanup.sh" --project-root "$(git rev-parse --show-toplevel)"

# 명시적으로 삭제를 요청한 경우
bash "${CLAUDE_PLUGIN_ROOT}/lib/cleanup.sh" --project-root "$(git rev-parse --show-toplevel)" --apply
```

`--all` 요청이면 위 실행기에 `--all`을 추가한다. `--dry-run`과 `--apply`는 함께 사용하지 않는다.
종료 코드와 JSON의 `candidates`, `deleted`, `preserved`를 확인하여 후보·실제 삭제·제외를 구분해 보고한다.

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

## 다시 쌓이지 않게

정리를 마친 뒤 아래 중 해당하는 것을 한 줄씩 제안한다. 규칙 파일 수정은 사용자 승인 뒤에만 한다.

- 승인 전 초안은 한 곳(세션 전용 폴더나 하네스의 임시 영역)에만 두고, 게시·반영이 끝나면 같은 턴에 지운다.
- 검증용 워크트리(`*-verify-*`, `compare-*`, 날짜 접미사)는 검증이 끝나면 바로 `git worktree remove` 한다.
- PR이 병합되면 그 워크트리와 로컬 브랜치를 같이 지운다.
- 실행용 셸 스크립트를 `/tmp`에 남기지 않는다. 한 번 쓰는 명령은 바로 실행하고, 반복 쓰는 것은 저장소 `scripts/`에 둔다.
