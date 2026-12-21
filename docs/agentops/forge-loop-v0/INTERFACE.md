# forge-loop v0 — 모듈 인터페이스 (만드는 사람용)

이 문서는 여러 작업자가 동시에 만들 때 서로 맞춰야 하는 것만 적는다. 여기 적힌 파일 위치, 함수 이름, JSON 모양, 종료 코드는 바꾸지 않는다. 바꿔야 하면 통합 담당에게 알린다.

## 공통 규칙

- Python 3.9 이상, 표준 라이브러리만. 네트워크 호출 없음. 주어진 경로 밖에 쓰지 않는다.
- 테스트는 `unittest`. `python3 -m unittest discover -s tests -p 'test_*.py'`로 전부 돈다.
- 모든 검사기는 통과 사례와 **위반 사례** 양쪽을 테스트한다. 위반 사례가 실제로 거부되는지를 확인하지 않는 테스트는 인정하지 않는다.
- 사용자에게 보이는 메시지는 한국어. 식별자·JSON 키·오류 코드는 영어.
- 범용 도구다. 특정 회사·제품·사람·추적 도구의 이름, 내부 주소, 업무 번호를 코드·문서·예시 어디에도 쓰지 않는다. 예시는 지어낸 것(할 일 목록, 주문 등)만 쓴다.
- 파일은 UTF-8. 타입 힌트를 단다. 주석은 「왜」가 필요한 곳에만.

## 폴더

```
bin/forge-loop                  # python3 실행 파일. lib를 sys.path에 넣고 forge_loop.cli.main() 호출
lib/forge_loop/__init__.py      # __version__ = "0.1.0"
lib/forge_loop/spec.py          # 작업 명세 읽기·검사
lib/forge_loop/ledger.py        # 기록(JSONL) 쓰기·읽기
lib/forge_loop/profile.py       # 프로필(JSON) 읽기와 기본값
lib/forge_loop/gate.py          # 실행 전 검사(덮음, 금지 패턴)
lib/forge_loop/selection.py     # 기존 테스트 선택(관련만 / 전체)
lib/forge_loop/grade.py         # 등급 제안
lib/forge_loop/recheck.py       # 통과 재확인(기댓값을 틀려 실패하는지)
lib/forge_loop/views.py         # 체크포인트·검토 묶음·요약 만들기
lib/forge_loop/stats.py         # 기록에서 지표 뽑기
lib/forge_loop/cli.py           # 명령줄
tests/test_<모듈>.py, tests/fixtures/<모듈>/...
skills/<이름>/SKILL.md, skills/<이름>/references/*.md
examples/                        # 예시 프로필, 예시 명세, 연습용 프로젝트
```

## 1. 작업 명세 파일 (Markdown)

기계가 읽는 부분의 규칙. 제목은 한국어가 기본이고 괄호 안의 영어도 받는다.

```markdown
# W-20260101-delete-count
- 목표: 항목을 삭제하면 목록과 건수가 바로 갱신된다
- 요청 원본: https://example.test/issue/12 (2026-01-01 확인)
- 입력: 결함
- 등급: 1
- 등급 근거: 동작이 바뀌지만 새 흐름 없음
- 차선: 목표
- 엔진: goal
- 명세 버전: v1
- 승인: 홍길동 2026-01-01

## 인수 조건
| ID | 원문 | 확인할 것 | 근거 | 판정 |
|---|---|---|---|---|
| AC-1 | "삭제하면 목록에서 사라진다" | 삭제 뒤 목록에 그 항목이 없다 | docs/spec.md#L10 | 기계 |

## 테스트 케이스
| ID | 덮는 AC | 내용 | 유형 | 종류 | 실행 | 언제 | 줄 | 분야 |
|---|---|---|---|---|---|---|---|---|
| TC-1 | AC-1 | 항목 1개 삭제 → 목록 길이 0 | 변경 뒤 갱신 | 단위 | node --test | 구현, PR | 새로 만듦 | ui |

## 질문
| ID | 막는가 | 질문 | 답 | 답한 사람·날짜 |
|---|---|---|---|---|

## 제약
- 기존 테스트의 단언을 바꾸지 않는다

## 확인하지 못한 것
- 없음

## 단계와 인계 지점
- (큰 작업만)
```

머리말 키와 영어 이름: 목표(goal), 요청 원본(source), 입력(input), 등급(grade), 등급 근거(grade_reason), 차선(lane), 엔진(engine), 명세 버전(version), 승인(approval).
절 제목과 영어 이름: 인수 조건(AC, Acceptance), 테스트 케이스(TC, Test cases), 질문(Questions), 제약(Constraints), 확인하지 못한 것(Unverified), 단계와 인계 지점(Phases).
값의 표준형:
- 판정: `기계`→`machine`, `사람`→`human`
- 종류: `단위`→`unit`, `통합`→`integration`, `E2E`→`e2e`, `화면 측정`→`screen`, `전수 확인`→`sweep`, `사람 확인`→`human`, `계약 대조`→`contract`, `마이그레이션`→`migration`, `정적 검증`→`static`. 모르는 값은 소문자로 그대로 두고 경고.
- 언제: `구현`→`impl`, `PR`→`pr`, `배포 뒤`→`post-deploy`, `주기`→`periodic`. 쉼표로 여러 개.
- 줄: `새로 만듦`→`new`, `기대값 고침`→`expect-changed`, `그대로 돌림`→`keep`. 비어 있으면 `new`.
- 덮는 AC: 쉼표로 여러 개. 표의 칸 안 `|`는 `\|`로 적는다.
- 승인: `대기` 또는 빈칸이면 승인 안 됨.

### `spec.py`

```python
def parse_spec(text: str) -> dict        # 아래 모양. 예외를 던지지 않고 errors에 담는다
def load_spec(path: str) -> dict         # 파일을 읽어 parse_spec. dict["path"] 추가
def lint_spec(spec: dict) -> dict        # {"status": "ready|blocked|draft|invalid", "errors": [...], "warnings": [...]}
```

`parse_spec` 결과:

```json
{
  "work_id": "W-20260101-delete-count",
  "meta": {"goal": "...", "source": "...", "input": "...", "grade": 1, "grade_reason": "...",
           "lane": "...", "engine": "...", "version": "v1", "approved_by": "홍길동", "approved_at": "2026-01-01"},
  "acs": [{"id": "AC-1", "original": "...", "check": "...", "basis": "...", "judge": "machine"}],
  "tcs": [{"id": "TC-1", "covers": ["AC-1"], "text": "...", "type": "...", "kind": "unit",
           "run": "node --test", "when": ["impl", "pr"], "row": "new", "domain": "ui"}],
  "questions": [{"id": "Q1", "blocking": true, "text": "...", "answer": "", "answered_by": ""}],
  "constraints": ["..."], "unverified": ["..."], "phases": ["..."],
  "errors": [], "warnings": []
}
```

오류·경고 항목의 모양: `{"code": "S003", "message": "한국어 설명", "where": "AC-2"}`.

`lint_spec` 규칙:

| 코드 | 조건 | 수준 |
|---|---|---|
| S000 | 형식을 읽을 수 없다(표에 ID 칸·구분선이 없다, 닫히지 않은 코드 블록, 머리말 키 중복, 판정·줄 칸의 모르는 값) | 오류 |
| S001 | 작업 번호(H1)가 없다 | 오류 |
| S002 | AC·TC·질문 ID가 겹친다 | 오류 |
| S003 | 판정이 `machine`인 AC를 덮는 TC가 없다 | 오류 |
| S004 | TC가 없는 AC를 덮는다고 적었다 | 오류 |
| S005 | 막는 질문에 답이 없다 | 상태 `blocked` |
| S006 | 명세 버전이 없다 | 오류 |
| S007 | 승인이 없다 | 상태 `draft` |
| S008 | 등급이 없거나 0·1·2가 아니다 | 오류 |
| S009 | TC에 종류나 언제가 없다(종류가 `human`이면 언제는 없어도 된다) | 오류 |
| S010 | 판정이 `machine`인데 근거가 비었거나 `없음`이다 | 오류 |
| S011 | `expect-changed` 줄이 있는데 승인이 없다 | 상태 `draft` |
| S012 | 등급 2인데 사용자 시나리오나 「실패를 알 수 있는가」 AC가 없다 | 경고 |
| S013 | 모르는 종류·언제 값 | 경고 |
| S014 | AC가 하나도 없다 | 오류 |
| S015 | 필수 글 칸(목표, AC의 확인할 것, TC의 내용)이 비었다 | 오류 |
| S016 | 종류가 `human`·`sweep`이 아닌 TC의 실행 칸이 비었거나 `준비 안 됨`이다 | 경고 |
| S017 | 승인의 봉인값이 지금 내용과 다르다. 또는 봉인이 필수인데 없다 | 상태 `draft` |

상태 결정 순서: 오류가 있으면 `invalid` → 막는 질문 미답이면 `blocked` → 승인 없으면 `draft` → 아니면 `ready`.

- S005·S007·S011·S017은 `warnings`에 싣는다. `errors`에 넣으면 「오류가 있으면 `invalid`」와 충돌한다. 준비 여부는 `status`로만 판단한다.
- S012는 글자로 판정한다. 시나리오: `## 사용자 시나리오 (Scenarios)` 절이 있거나 요청 원본·AC·TC에 「시나리오」가 있다. 실패 AC: AC 원문·확인할 것에 「실패·오류·에러」가 있다. `parse_spec` 결과에 `scenarios` 목록이 더 있다.
- 승인은 이름이 있어야 한다(날짜만 있으면 미승인). 「막는가」는 분명한 부정(`아니오` `no` `false` 등)만 막지 않는 것으로 읽고, 빈칸과 모르는 값은 막는 것으로 읽는다.

## 2. 프로필 (`profile.py`)

프로젝트마다 다른 것을 담는 JSON 파일. 없는 키는 기본값으로 채운다. 파일이 아예 없어도 기본값만으로 돈다.

```python
DEFAULT_PROFILE: dict
def load_profile(path: str | None) -> dict   # None이거나 파일이 없으면 기본값. 깊은 병합
```

```json
{
  "version": "v0",
  "data_dir": ".forge-loop",
  "criteria": {"source": null, "id_pattern": null},
  "runners": {"unit": null, "integration": null, "e2e": null, "screen": null, "sweep": null},
  "markers": {"tc_regex": "(?:tc|covers)\\s*[:=]\\s*((?:[A-Za-z0-9_.#-]*TC-[A-Za-z0-9_.-]+)(?:\\s*,\\s*[A-Za-z0-9_.#-]*TC-[A-Za-z0-9_.-]+)*)"},
  "forbidden": [
    {"id": "focused-test", "pattern": "\\b(?:test|it|describe)\\.only\\(", "message": "일부 테스트만 도는 표식이 남아 있다"},
    {"id": "skipped-test", "pattern": "\\b(?:test|it|describe)\\.(?:skip|fixme)\\(", "message": "건너뛰는 테스트가 있다"},
    {"id": "fixed-wait", "pattern": "waitForTimeout\\(", "message": "고정 대기를 쓴다"}
  ],
  "selection": {"related": null, "full": null, "max_files": 150,
                "full_when": ["package.json", "*.config.*", "**/messages/**", "**/packages/**"]},
  "risk_paths": [],
  "presentation": {"extensions": [".css", ".scss"], "text_only_extensions": []},
  "skills": {},
  "spec_dir": null,
  "publish": {}
}
```

- `markers.tc_regex`의 첫 캡처 그룹에서 쉼표로 나눈 것이 TC 번호다. `foo#TC-1`처럼 앞에 붙은 것이 있으면 `#` 뒤만 쓴다.
- `forbidden`의 줄에 `forge-loop: allow <사유>`가 같은 줄이나 바로 윗줄에 있으면 그 줄은 통과시키고 경고로 남긴다.
- `risk_paths`: `[{"glob": "**/auth/**", "reason": "인증"}]`.
- 경로 무늬는 `fnmatch` 규칙에 `**`(여러 폴더)를 더한 것. 맞추는 함수는 `profile.match_glob(path: str, pattern: str) -> bool` 하나를 만들어 모두가 쓴다.
- `skills`: 범용 스킬 대신 쓸 프로젝트 전용 스킬. 키는 종류(`unit` `integration` `e2e` `screen` `sweep`)나 분야(`ui` `api` `data` `infra`), 값은 스킬 이름. 도구는 읽지 않고 스킬 문서가 읽는다. `runners`의 값은 항상 명령이다.
- `spec_dir`: 작업 명세를 두는 폴더. 비어 있으면 `<data_dir>/specs/`. 도구는 읽지 않는다(명세 경로는 항상 인자로 받는다).

## 3. 기록 (`ledger.py`)

`<data_dir>/ledger.jsonl`. 한 줄에 한 건.

```python
def append(ledger_path: str, record: dict) -> dict   # 검증하고, id·at이 없으면 채워서 덧붙이고, 저장된 dict를 돌려준다. 잘못되면 ValueError
def read(ledger_path: str) -> list[dict]             # 파일이 없으면 []. 깨진 줄은 건너뛰고 건너뛴 수를 알 수 있게 read_with_errors도 둔다
def read_with_errors(ledger_path: str) -> tuple[list[dict], list[str]]
```

- 이미 있는 `id`로는 덧붙일 수 없다. 예외는 `lesson`이다: 교훈의 상태는 같은 `id`의 새 줄로 바꾸고, 같은 번호의 마지막 줄이 현재 상태다(다른 종류의 번호는 쓸 수 없다).
- `kind`가 없는 줄은 깨진 줄로 건너뛴다.

- 덧붙일 때 `fcntl.flock`으로 잠근다. 한 번의 `write`로 한 줄을 쓴다.
- `id`가 없으면 종류별 접두어와 순번: `run`→`R-<n>`, `finding`→`F-<n>`, `lesson`→`L-<n>`, `human`→`H-<n>`, `publish`→`P-<n>`, `friction`→`X-<n>`. n은 같은 종류의 가장 큰 번호 + 1.
- `at`이 없으면 UTC ISO 8601(초 단위, `Z`).

종류별 필수 칸과 허용 값:

| kind | 필수 | 허용 값 |
|---|---|---|
| `run` | `work`, `spec`, `outcome`, `phase`. `tc`는 `phase`가 `gate`가 아니면 필수 | outcome: `pass` `fail` `blocked` `flaky` `error`, 그리고 `phase: recheck`·`by: tool`인 기록에만 `no-target`(15.9). phase: `before-fix` `after-fix` `gate` `recheck` `regression` `post-deploy` |
| `finding` | `found_at`, `class` | found_at: `review` `alpha` `qa` `user` `monitor` `self`. class: `impl` `missing-criteria` `wrong-criteria` `weak-check` `env` `unknown`. layer(선택): `ui` `api` `data` `infra` `contract`. should_catch(선택): `spec` `gate` `test` `review` `none` |
| `lesson` | `from`(목록, 비어 있으면 안 됨), `change`, `status` | status: `draft` `stable` `retired` |
| `human` | `work`, `step`, `minutes`(0 이상 수) | step: `spec-approve` `review` `decision` `triage`. result(선택): `ok` `reject` |
| `publish` | `work`, `view`, `to` | — |
| `friction` | `where`, `note` | 양식이 안 맞아 우회한 일 |

그 밖의 칸(`code`, `env`, `evidence`, `lessons`, `tracker`, `dup_of`, `applies_to`, `reason`, `mutant` 등)은 자유롭게 붙일 수 있고 그대로 저장한다.

## 4. 실행 전 검사 (`gate.py`)

```python
def scan_markers(files: list[str], tc_regex: str) -> dict[str, list[str]]   # {"TC-1": ["path", ...]}
def check(spec: dict, files: list[str], profile: dict) -> dict
```

`check` 결과: `{"ok": bool, "errors": [...], "warnings": [...], "covered": {"TC-1": ["a.test.js"]}, "missing": ["TC-2"]}`

| 코드 | 조건 | 수준 |
|---|---|---|
| G001 | 줄이 `new`·`expect-changed`이고 종류가 `human`·`sweep`이 아닌 TC의 표식이 어느 파일에도 없다 | 오류 |
| G002 | 표식이 명세에 없는 TC를 가리킨다 | 경고 |
| G003 | 명세 상태가 `ready`가 아니다(`lint_spec` 결과) | 오류 |
| G010 | 금지 패턴에 걸렸다(패턴 id와 파일·줄을 적는다) | 오류 |
| G011 | 금지 패턴이지만 허용 주석이 있다 | 경고 |
| G020 | 프로필의 정규식(`markers.tc_regex`, `forbidden[].pattern`)이 잘못됐다 | 오류 |

## 5. 기존 테스트 선택 (`selection.py`)

```python
def decide(changed: list[str] | None, profile: dict) -> dict
```

결과: `{"mode": "related|full|none", "reason": "한국어", "files": [...], "command": "..."|None}`

- `changed`가 `None`(알 수 없음) → `full`.
- 하나라도 `full_when`에 맞으면 → `full`(어느 파일이 어느 무늬에 맞았는지 reason에).
- 개수가 `max_files` 초과 → `full`.
- 빈 목록 → `none`.
- 그 밖 → `related`. `command`는 프로필의 `selection.related`에서 `{files}`를 공백으로 이은 경로로 바꾼 것(셸 인용 포함). 프로필에 없으면 `None`.
- `full`의 `command`는 `selection.full`.

## 6. 등급 제안 (`grade.py`)

```python
def suggest(changed: list[str], diff_text: str | None, profile: dict) -> dict
```

결과: `{"grade": 0|1|2, "evidence": ["한국어 근거", ...], "confident": bool}`

- `risk_paths`에 맞는 파일이 있으면 2.
- 그 밖에, `diff_text`가 있고 바뀐 파일이 모두 `presentation.extensions` 또는 `text_only_extensions`이며 바뀐 줄이 글자·간격뿐이라고 판정되면 0. 판정 규칙: 스타일 파일은 바뀐 선언의 속성이 `margin` `padding` `gap` `font-size` `line-height` `letter-spacing` 계열뿐. `text_only_extensions` 파일은 바뀐 줄 쌍에서 ASCII 식별자·기호 부분이 같고 따옴표 안 글자나 비ASCII 글자만 다름.
- 그 밖은 1.
- 증거가 부족하면(예: `diff_text` 없음) 높은 쪽을 고르고 `confident: false`.

## 7. 통과 재확인 (`recheck.py`)

```python
def find_mutants(source: str, lang: str = "js") -> list[dict]
def run(test_file: str, cmd: str, max_mutants: int = 5, lang: str | None = None, timeout: int = 120) -> dict
```

- `find_mutants`: 기댓값이 글자 그대로 적힌 단언을 찾아 바꾼 판을 만든다. 각 항목 `{"line": 12, "matcher": "toHaveCount", "original": "3", "mutated": "4", "source": "<바뀐 전체 본문>"}`.
  - js/ts: `toBe(` `toEqual(` `toStrictEqual(` `toHaveLength(` `toHaveCount(` `toHaveText(` `toContain(` 뒤의 숫자·문자열 리터럴, `assert.equal(`·`assert.strictEqual(`·`assert.deepStrictEqual(`의 마지막 리터럴 인자.
  - py: `assertEqual(`의 마지막 리터럴 인자.
  - 숫자는 +1, 문자열은 뒤에 `__forge_loop__`를 붙인다. `true`/`false`는 뒤집는다.
- `run`: 변이마다 원본 파일을 그 자리에서 바꿔 `cmd`를 돌리고, **반드시 원본으로 되돌린다**(`try/finally`, 시작 전에 원본을 메모리와 임시 파일 양쪽에 보관). 0이 아닌 종료면 `killed`(검사가 제대로 본다), 0이면 `survived`(검사가 약하다), 시간 초과·실행 불가면 `error`.
  - 시작 전에 변이 없이 `cmd`를 한 번 돌려 통과하는지 본다. 통과하지 않으면 재확인을 하지 않고 `{"baseline": "fail"}`로 끝낸다.
  - 결과: `{"file": "...", "baseline": "pass|fail", "mutants": [{"line":..,"matcher":..,"original":..,"mutated":..,"verdict":"killed|survived|error"}], "summary": {"killed":n,"survived":n,"error":n,"skipped":n}}`

## 8. 보기 (`views.py`)

```python
def checkpoint(spec: dict, records: list[dict]) -> str     # 인계 체크포인트 Markdown
def review_packet(spec: dict, records: list[dict]) -> str  # 검토 묶음 Markdown
def summary(spec: dict, records: list[dict]) -> str        # 사람용 짧은 요약 Markdown
```

- 같은 입력이면 같은 출력(시각을 넣지 않는다).
- 현재 명세 버전과 다른 버전의 `run`은 결과로 세지 않고 「이전 기준의 기록」으로만 센다.
- TC의 현재 결과는 그 TC의 가장 최근 `run`(phase가 `gate`·`recheck`·`before-fix`가 아닌 것)의 outcome. 없으면 `미실행`.
- `checkpoint`: 작업 번호, 명세 위치와 버전, 상태(검사 결과), 「끝난 것」은 기록에서 센 TC 결과 수로만 적는다(글로 완료를 적지 않는다), 남은 TC, 답 없는 질문, 확인하지 못한 것, 다음 한 단계.
- `review_packet` 순서: ① 사람이 볼 것(판정이 사람인 AC, 종류가 `human`인 TC, 살아남은 변이, 이전 기준의 기록만 있는 TC, 확인하지 못한 것) ② AC별 표(TC, 종류, 결과, 증거) ③ 확인된 사실(기록에서 온 것)과 분석(그 밖)의 구분 ④ 기준이 바뀐 줄(`expect-changed`).
- `summary`: 목표, 결과 한 줄(TC 통과 n/전체), 사람 확인이 남은 것, 미확인.

## 9. 지표 (`stats.py`)

```python
def tc_status(spec: dict, records: list[dict]) -> dict[str, str]         # TC별 현재 결과
def false_pass_candidates(records: list[dict]) -> list[dict]             # 통과 기록 뒤에 같은 work의 finding이 나온 것
def escapes(records: list[dict]) -> dict                                 # found_at × should_catch × class × layer 집계
def lesson_usage(records: list[dict]) -> dict[str, dict]                 # {"L-3": {"used": n, "caught": n}}  caught = 그 교훈이 붙은 run 중 before-fix의 fail
def retire_candidates(records: list[dict], min_opportunities: int = 5) -> list[str]
def human_minutes(records: list[dict], work: str | None = None) -> float
def friction_hotspots(records: list[dict], min_count: int = 2) -> list[dict]  # 같은 where가 2번 이상
```

`retire_candidates`의 기회: `lesson.applies_to.change` 값과 같은 `change` 칸을 가진 `run`의 수. 그 교훈이 `lessons`에 한 번도 없으면 후보.

## 10. 명령줄 (`cli.py`)

```
forge-loop spec lint <명세> [--profile <파일>] [--json]
forge-loop spec seal <명세>
forge-loop gate <명세> --tests <파일...> [--profile <파일>] [--record] [--json]
forge-loop run <명세> --tc <TC...> --phase <phase> [--profile <파일>] [--change <글>] [--lessons <L...>] [--env <글>] [--timeout N] [--json] -- <명령...>
forge-loop record --profile <파일> --json '<기록 JSON>'
forge-loop select [--changed <파일...> | --git-base <ref>] [--profile <파일>] [--json]
forge-loop grade --changed <파일...> [--diff <파일>] [--profile <파일>] [--json]
forge-loop recheck <테스트 파일> --cmd '<명령>' [--max N] [--json]
forge-loop view <checkpoint|review|summary> <명세> [--profile <파일>]
forge-loop stats <tc-status|ready|false-pass|escapes|lessons|retire|human|friction> [--spec <명세>] [--profile <파일>...] [--before-deploy] [--json]
forge-loop doctor [--profile <파일>]
```

종료 코드: 0 = 통과·준비됨, 1 = 오류·위반, 2 = 아직 준비 안 됨(`blocked`·`draft`)·확인하지 못함, 3 = 잘못된 사용.
`--json`이 없으면 사람이 읽는 한국어 출력, 있으면 위 결과 dict를 그대로 JSON으로.

통합하면서 정한 것:
- 기록 파일의 위치는 프로필 파일이 있는 폴더 기준의 `<data_dir>/ledger.jsonl`. `--profile`이 없으면 현재 폴더 기준.
- `gate --tests`는 폴더도 받는다(아래 파일을 모두 본다. `.git`·`node_modules` 등은 건너뛴다).
- `gate --record`는 `phase: gate`인 `run` 한 건을 남긴다(`outcome`은 `pass`·`fail`, `codes`에 오류 코드).
- `select`에 `--changed`도 `--git-base`도 없으면 바뀐 파일을 알 수 없는 것으로 보고 `full`.
- `recheck`의 종료 코드: 살아남은 변이·오류·baseline 실패·`conflict`는 1, 바꿀 단언이 하나도 없거나 건너뛴 변이가 남으면 2(통과로 세지 않는다), 모두 잡으면 0.
- `view`와 `stats tc-status`는 기록 전체를 넘기고, 작업 번호·명세 버전으로 거르는 일은 `views`·`stats`가 한다.
- `stats human --spec <명세>`는 그 작업의 분만 센다.

## 11. 검증에서 나온 수정 (독립 검토·시나리오 실행 뒤)

독립 검토와 시나리오 실행에서 나온 수정의 상세다. 앞 절의 표와 명령 목록에는 이미 반영했다. 앞 절의 설명과 다르면 이 절이 맞다.

### 11.1 명세 (`spec.py`)

- S011은 오류가 아니다. `warnings`에 싣고 상태는 `draft`가 된다(승인 전의 기준 변경은 사람만 풀 수 있다).
- S008: 등급 값은 `0`·`1`·`2` 또는 `2 (설명)` 꼴만 받는다. `1oops` 같은 값은 S008.
- S015(오류): 필수 글 칸이 비었다. 대상은 머리말 `목표`, AC의 `확인할 것`, TC의 `내용`.
- S016(경고): 종류가 `human`·`sweep`이 아닌 TC의 `실행` 칸이 비었거나 `준비 안 됨`이다.
- 봉인: `fingerprint(spec: dict) -> str`. 작업 번호, 명세 버전, 등급, AC(id·원문·확인할 것·근거·판정), TC(id·덮는 AC·내용·유형·종류·실행·언제·줄·분야), 제약을 정해진 순서의 JSON으로 만들어 sha256의 앞 12자(16진수).
  - 승인 칸 끝에 `#<12자>`를 적을 수 있다: `- 승인: 홍길동 2026-01-01 #a1b2c3d4e5f6`. `meta.approved_seal`에 담는다(없으면 빈 글자).
  - `lint_spec(spec: dict, require_seal: bool = False) -> dict`.
  - S017(경고, 상태는 `draft`): 봉인값이 있는데 지금 내용의 `fingerprint`와 다르다(승인 뒤에 기준이 바뀌었다). 또는 `require_seal`인데 승인에 봉인값이 없다.
- 분야 값에 `logic`(화면·서버·데이터·배포가 아닌 순수 로직·라이브러리)을 더한다.

### 11.2 프로필 (`profile.py`)

기본값에 더하는 것:

```json
{
  "approval": {"require_seal": false},
  "selection": {"test_globs": []},
  "forbidden": [
    {"id": "focused-test", "pattern": "\\b(?:test|it|describe)\\s*\\.\\s*only\\s*\\(", "message": "일부 테스트만 도는 표식이 남아 있다"},
    {"id": "skipped-test", "pattern": "\\b(?:test|it|describe)\\s*\\.\\s*(?:skip|fixme|todo)\\s*\\(", "message": "건너뛰는 테스트가 있다"},
    {"id": "skip-option", "pattern": "\\{[^}\\n]*\\b(?:skip|only|todo)\\s*:\\s*true", "message": "옵션으로 건너뛰거나 일부만 도는 테스트가 있다"},
    {"id": "py-skip", "pattern": "@\\s*(?:unittest\\s*\\.\\s*skip|pytest\\s*\\.\\s*mark\\s*\\.\\s*(?:skip|xfail))", "message": "건너뛰는 테스트가 있다"},
    {"id": "fixed-wait", "pattern": "waitForTimeout\\s*\\(", "message": "고정 대기를 쓴다"}
  ]
}
```

### 11.3 기록 (`ledger.py`)

- `run`의 `outcome`이 `pass`이고 `phase`가 `gate`가 아니면 `evidence`가 필수다.
- `finding.layer` 허용 값에 `logic`을 더한다.
- 덧붙이기가 끝까지 쓰이지 않으면 잠금 안에서 파일을 원래 길이로 되돌리고 `OSError`. 쓴 뒤 `os.fsync`.
- 읽을 때도 `validate`를 적용한다. 통과하지 못한 줄은 깨진 줄로 센다(통과 집계에 넣지 않는다).
- `run`의 자유 칸 `by`: 도구가 실행해 적은 것은 `tool`, 손으로 적은 것은 `manual`. 명령줄이 채운다.

### 11.4 실행 전 검사 (`gate.py`)

- TC 표식과 허용 문구(`forge-loop: allow <사유>`)는 그 줄의 주석 시작(`//` `#` `/*` `<!--` `--`, 또는 줄 머리의 `*`) 뒤에 있을 때만 인정한다. 문자열 안의 글자는 세지 않는다.
- 결과에 `"allowed": [{"where": "경로:줄", "pattern": "<id>", "reason": "<사유>"}]`를 더한다.
- `lint_spec`을 부를 때 `profile["approval"]["require_seal"]`을 넘긴다.
- 프로필의 정규식은 믿는 입력으로 본다(프로필은 실행 명령도 담는 프로젝트 설정이다). 실행 시간 제한은 두지 않는다.

### 11.5 기존 테스트 선택 (`selection.py`)

- `selection.related`가 비어 있으면 `full`(이유를 적는다. `command`는 `selection.full`).
- `selection.test_globs`가 비어 있지 않으면 실행 도구가 테스트 파일만 받는다는 뜻이다. 바뀐 파일 가운데 테스트 무늬에 맞지 않는 것이 하나라도 있으면 `full`(소스가 바뀌었는데 관련 테스트를 찾을 방법이 없다). 모두 테스트 파일이면 `related`이고 `{files}`에는 그 파일들이 들어간다.
- `-`로 시작하는 상대 경로는 `./`를 붙여 옵션으로 읽히지 않게 한다.

### 11.6 등급 제안 (`grade.py`)

- hunk 머리글이 예고한 줄 수와 실제 줄 수가 다르면(잘린 diff) 1, `confident: false`.
- `text_only_extensions` 판정에서 따옴표 안 글자가 식별자 꼴(`^[A-Za-z0-9_.\-/:]+$`)이면 글자로 보지 않는다(키·경로·식별자가 바뀐 것은 0이 아니다).

### 11.7 통과 재확인 (`recheck.py`)

- 대상 파일마다 잠금을 잡는다(원본을 읽기 전부터 마지막 복구까지). 이미 잡혀 있으면 아무것도 건드리지 않고 `ValueError`.
- 대상이 심볼릭 링크면 시작하지 않고 `ValueError`. 복구할 때 경로가 링크로 바뀌어 있으면 링크를 지우고 보통 파일로 원본을 쓴다.
- 명령은 새 세션에서 실행하고, 시간 초과면 프로세스 그룹 전체를 끝내고 기다린 뒤 복구한다.
- `SIGTERM`·`SIGHUP`을 받아도 복구한 뒤 끝낸다(주 스레드에서 돌 때. 끝나면 이전 처리기를 되돌린다).
- 종료 코드 126·127, 128 이상(신호), 음수는 `error`다. `killed`로 세지 않는다.
- 복구 시점에 파일 내용이 원본도 아니고 방금 쓴 변이도 아니면(도는 동안 누가 고쳤다) 그 내용을 시스템 임시 폴더에 따로 보관하고 원본을 되돌린 뒤, 남은 변이를 돌리지 않는다. 결과에 `"conflict": "<보관 경로>"`를 더하고 그 변이는 `error`.
- 한계(문서에 적는다): 0이 아닌 종료가 그 단언의 실패 때문인지는 가리지 못한다.

### 11.8 지표와 보기 (`stats.py`, `views.py`)

- TC의 현재 결과에서 `before-fix` 기록도 뺀다(고치기 전의 결과는 지금의 결과가 아니다).
- `retire_candidates`의 기회: 그 교훈의 첫 줄 뒤에 나온 `run` 가운데 `change`가 같은 것의 **서로 다른 `work` 수**.
- `stats.readiness(spec: dict, records: list[dict], require_seal: bool = False) -> dict`:

  ```json
  {"done": false, "spec_status": "ready", "gate": "pass|fail|none",
   "tc": {"pass": 3, "total": 5}, "not_passed": ["TC-4", "TC-5"],
   "recheck_open": ["TC-2"], "manual_pass": ["TC-1"], "pending_post_deploy": ["TC-3"],
   "allowed": [{"where": "...", "pattern": "...", "reason": "..."}], "reasons": ["한국어 한 줄", "..."]}
  ```

  - `gate`: 현재 버전의 가장 최근 `phase: gate` 기록의 결과. 없으면 `none`.
  - `not_passed`: 종류가 `human`이 아닌 TC 가운데 현재 결과가 `pass`가 아닌 것.
  - `recheck_open`: 가장 최근 `recheck` 기록이 `fail`·`error`인 TC.
  - `manual_pass`: 현재 결과가 `pass`인데 그 기록의 `by`가 `tool`이 아닌 TC.
  - `pending_post_deploy`: `언제`에 `post-deploy`가 있는데 현재 버전의 `phase: post-deploy` `pass`가 없는 TC.
  - `allowed`: 가장 최근 gate 기록의 `allowed`.
  - `done`: 명세가 `ready`이고, `gate`가 `pass`이고, `not_passed`·`recheck_open`·`pending_post_deploy`가 모두 비었을 때만 참. `reasons`에는 참이 아닌 이유를 한 줄씩.
- `views`의 세 함수는 `broken: int = 0`과 `require_seal: bool = False`를 더 받는다. `broken`이 0보다 크면 맨 위에 「기록 파일에 읽지 못한 줄이 n개 있다. 아래 결과는 확정이 아니다」를 넣는다.
- 세 보기 모두 `readiness`의 내용을 보인다: 명세 상태, 실행 전 검사 결과, 재확인 미결, 손으로 적은 통과, 배포 뒤 확인이 남은 TC, 허용한 금지 패턴. `summary`의 「사람 확인이 남은 것」은 이 가운데 하나라도 있으면 「없음」이라고 쓰지 않는다. 검토 묶음의 「사람이 볼 것」에 손으로 적은 통과와 허용한 금지 패턴을 넣는다.

### 11.9 명령줄 (`cli.py`)

```
forge-loop spec lint <명세> [--profile <파일>] [--json]
forge-loop spec seal <명세>                       # 봉인값 한 줄 출력. 사람이 승인 칸에 적는다
forge-loop verify <명세> --tests <파일...> --tc <TC...> [--profile <파일>] [--json]  # 부분 진단. 전체 검증을 대신하지 않는다
forge-loop run <명세> --tc <TC...> --phase <phase> [--profile <파일>] [--change <글>] [--lessons <L...>] [--env <글>] [--timeout N] -- <명령...>
forge-loop stats ready --spec <명세> [--profile <파일>] [--json]
```

- `run`: 명령을 실제로 실행해 TC마다 `run` 한 건을 남긴다. 종료 0이면 `pass`, 0이 아니면 `fail`, 실행하지 못했거나 시간 초과·신호면 `error`. 출력 전체를 `<data_dir>/evidence/`에 저장하고 그 경로를 `evidence`에, 명령과 종료 코드를 `cmd`·`exit_code`에, `by: "tool"`을 적는다. 종료 코드: `pass` 0, `fail` 1, `error` 2.
- `record`로 적는 `run`에는 `by: "manual"`을 붙인다(받은 값은 덮어쓴다. 12.8절).
- `gate`: 오류가 G003뿐이고 명세 상태가 `blocked`·`draft`면 종료 2. `--record`는 `warnings`(코드 목록)와 `allowed`도 남긴다.
- `recheck`: 건너뛴 변이가 있으면(`summary.skipped > 0`) 종료 2. `conflict`가 있으면 종료 1.
- `grade`: `confident`가 거짓이면 종료 2.
- `view`·`stats`: 기록 파일에 읽지 못한 줄이 있으면 경고를 내고 종료 2.
- `stats ready`: `readiness` 결과. `done`이면 0, 아니면 2. `--before-deploy`를 주면 「언제」가 `post-deploy`·`periodic`뿐인 TC를 빼고 판정하고(`before_deploy_done`, `deferred`, `open_before_deploy`를 결과에 더한다) 그 결과로 종료 코드를 정한다.
- `run`은 명세가 `ready`가 아니면 명령을 돌리지 않는다(`invalid` 1, `blocked`·`draft` 2).

## 12. 두 번째 검토 뒤의 수정

두 번째 독립 검토(두 곳)에서 나온 수정이다. 앞 절과 다르면 이 절이 맞다.

### 12.1 명세 (`spec.py`)

- S001: 작업 번호는 `^[A-Za-z0-9][A-Za-z0-9._-]*$` 꼴이어야 한다(파일 이름에 쓰인다). 아니면 S001 오류.
- S003: 판정이 `machine`인 AC는 종류가 `human`이 아닌 TC가 하나 이상 덮어야 한다. `human` TC만 덮으면 S003.
- `fingerprint`에 머리말 `목표`와 사용자 시나리오 목록(`scenarios`)을 더한다(사람이 승인하는 내용이다).
- 승인 칸의 마지막 낱말이 `#`으로 시작하는데 `#` 뒤가 12자 16진수가 아니면(`#4403af4b9dfc!`, `#abc`) 그 낱말은 이름에 넣지 않고 `#`을 뺀 글자를 그대로 `meta.approved_seal`에 담는다. 지문과 다르므로 S017이 난다(봉인처럼 적었는데 틀린 값은 봉인 없는 승인으로 읽지 않는다).

### 12.2 기록 (`ledger.py`)

- `evidence`는 비어 있지 않은 글자이거나, 비어 있지 않은 글자들로 된 비어 있지 않은 목록이어야 한다. `false`·`0`·`[""]`는 증거가 아니다(필수인 곳에서는 없는 것으로, 적혀 있는 곳에서는 잘못된 값으로 거부).

### 12.3 실행 전 검사 (`gate.py`)

- 주석 판정은 파일 전체에서 상태를 이어 간다(여러 줄 주석 `/* */`·`<!-- -->`, 여러 줄 문자열인 백틱과 삼중 따옴표). 앞줄에서 열린 문자열 안의 `// tc:`와 허용 문구는 인정하지 않는다. (구현됨: `_scan_line`, `_file_spans`)
- 금지 패턴은 줄마다가 아니라 파일 전체 글에서 `re.MULTILINE`으로 찾는다(`^`·`$`는 여전히 줄 기준, `.`은 줄을 넘지 않는다). 위치는 맞은 부분의 마지막 줄이다. 허용 주석은 그 줄, 그 윗줄, 맞은 부분 첫 줄의 윗줄에서 찾는다.
- 기본 금지 패턴 `skip-option`은 여러 줄에 걸친 옵션도 잡는다: `\{[^}]*\b(?:skip|only|todo)\s*:\s*true` (`profile.py` 기본값과 `examples/profile.json`).
- G021(오류): `files`에 든 파일을 읽지 못했다(없음·권한). 이진 파일(널 바이트)은 전처럼 건너뛴다.
- `check` 결과에 `"files": {"<받은 경로 그대로>": "<내용 sha256의 앞 16자>"}`를 더한다(읽은 파일 전부. 이진 파일 제외).

### 12.4 지표 (`stats.py`)

- `partition_runs`: `run`에 `seal` 칸이 있고 현재 `spec.fingerprint(spec)`와 다르면 버전이 같아도 「이전 기준의 기록」이다(기준 내용이 바뀐 뒤의 옛 결과를 다시 쓰지 않는다). `seal`이 없는 기록은 전처럼 버전만 본다.
- `gate_files(spec, records) -> dict[str, str]`: 현재 기준의 가장 최근 `phase: gate` 기록의 `files`(없으면 `{}`).
- `readiness(spec, records, require_seal=False, changed_tests=())`:
  - `changed_tests`(글자 목록)는 가장 최근 실행 전 검사 뒤에 내용이 바뀌었거나 없어진 테스트 파일이다. 부르는 쪽(명령줄)이 `gate_files`의 값과 지금 파일을 대조해 넘긴다. 비어 있지 않고 `gate`가 `pass`였으면 `gate`는 `"stale"`이 되고 이유 「실행 전 검사 뒤에 테스트 파일이 바뀌었다: <경로들>. 다시 검사한다」가 붙는다(`done`은 거짓).
  - `recheck_open`: 가장 최근 `recheck` 기록이 `pass`가 아닌 TC(`blocked`·`flaky`로 덮어도 닫히지 않는다).
  - 새 키 `off_plan_pass`: 현재 결과가 `pass`이고 그 기록의 `cmd_matches_spec`이 `false`인 TC(명세의 실행 칸과 다른 명령으로 통과). `done`을 막지 않고 사람이 볼 것으로 보인다.
  - 결과에 `"changed_tests": [...]`도 그대로 싣는다.

### 12.5 보기 (`views.py`)

- 세 함수가 `changed_tests: Sequence[str] = ()`를 더 받아 `readiness`에 넘긴다. `gate`가 `stale`이면 「실행 전 검사: 다시 필요(검사 뒤 테스트 파일이 바뀜)」.
- 「살아남은 변이」는 TC마다 가장 최근 `recheck` 기록만 본다. 뒤에 `pass`로 닫힌 TC의 옛 실패는 현재 항목으로 세지 않는다.
- `off_plan_pass`를 「사람이 볼 것」(검토 묶음 ①, 요약의 「사람 확인이 남은 것」, 사람이 볼 것 건수)에 「명세의 실행 칸과 다른 명령으로 통과: TC-n (명령: …)」으로 넣는다.

### 12.6 통과 재확인 (`recheck.py`)

- 복구할 때 수정 시각도 원래 값으로 되돌린다(`os.utime`, 처음에 읽어 둔 `atime_ns`·`mtime_ns`).
- 명령이 끝난 뒤 파일이 방금 쓴 변이가 아니라 원본으로 돌아가 있으면(명령이 파일을 되돌렸다) 그 변이는 `error`다. `killed`로 세지 않는다.
- 대상 파일의 하드 링크가 둘 이상이면(`st_nlink > 1`) 시작하지 않고 `ValueError`(다른 경로로 같은 파일을 동시에 바꿀 수 있다).

### 12.7 등급 제안 (`grade.py`)

- hunk를 읽다가 예고한 줄 수보다 많이 나오면(잔량이 음수) 1, `confident: false`.
- `text_only_extensions` 판정에서 따옴표 안의 글자는 양쪽(옛 줄·새 줄) 모두 공백이나 비ASCII 글자를 담고 있을 때만 글자로 본다. `eval('allowed()')` → `eval('forbidden()')` 같은 것은 0이 아니다.
- 따옴표 밖의 비ASCII 글자가 바뀌었는데 그 줄에 ASCII 식별자·기호가 함께 있으면(`const 허용 = true` → `const 거부 = true`) 0이 아니다. 줄 전체가 꺾쇠 태그와 글자뿐인 경우(`<p>안녕</p>`)만 글자 변경으로 본다.

### 12.8 명령줄 (`cli.py`)

- `record`: `run` 기록의 `by`는 받은 값과 관계없이 `manual`로 덮어쓴다. `phase: gate`인 `run`은 받지 않는다(종료 1). 실행 전 검사 기록은 `gate --record`만 남긴다.
- `gate --record`: 기록에 `files`(프로필 폴더 기준 상대 경로 → 해시)와 `seal`(현재 지문)을 남긴다.
- `run`:
  - 현재 기준의 가장 최근 실행 전 검사가 `pass`가 아니거나, 그 뒤에 테스트 파일이 바뀌었으면 명령을 돌리지 않는다(종료 2, 이유 출력).
  - 기록에 `seal`(현재 지문)과 `cmd_matches_spec`(그 TC의 실행 칸이 비어 있지 않고 명령 글자에 들어 있으면 참)을 남긴다.
  - 증거 파일 이름에는 작업 번호의 안전한 글자만 쓰고(`[A-Za-z0-9._-]` 밖은 `_`), 증거 폴더 안에 겹치지 않는 이름으로 만든다.
  - 도는 중에 `SIGTERM`·`SIGHUP`·`SIGINT`를 받으면 명령의 프로세스 그룹을 끝낸 뒤 끝난다.
- `stats ready`·`view`: `gate_files`와 지금 파일을 대조해 `changed_tests`를 넘긴다. 기록 파일에 읽지 못한 줄이 있으면 JSON의 `done`도 거짓이고 이유에 그 사실이 들어간다.
- `stats ready --before-deploy`: 미룬 TC는 `recheck_open`에서도 뺀다.

### 12.9 이 도구가 막지 못하는 것

- 기록 파일(`ledger.jsonl`)과 명세는 보통 파일이다. 쓰기 권한이 있는 쪽이 직접 고치면 막을 수 없다. 기록 파일은 버전 관리에 넣어 변경이 보이게 한다.
- `run`은 넘겨받은 명령이 그 TC를 정말 확인하는지 알지 못한다. 종료 코드 하나가 `--tc`의 모든 TC 결과가 된다. 그래서 고치기 전 실패, 통과 재확인, 「명세의 실행 칸과 다른 명령」 표시, 사람의 검토 묶음이 있다.
- 코드가 바뀐 뒤 옛 통과 기록이 유효한지는 가리지 못한다(테스트 파일과 명세 내용의 변경만 본다).
- 봉인이 필수가 아니면(`approval.require_seal: false`) 승인 칸에서 봉인값을 지우는 것만으로 내용 대조가 꺼진다.

## 13. 흐름을 가볍게 (사용자 결정)

사용자가 정한 것: ① 결함 수정은 버그마다 사람이 승인 줄을 붙이지 않는다. 도구가 처음 기준을 기억했다가 바뀌면 끝 보고에 보인다. ② 검증은 명령 하나로 도구가 전부 돌린다(명령을 에이전트가 고르지 않는다). ③ 「사람 확인」으로 넘기던 것은 에이전트가 직접 확인하고 증거를 남긴다. 사람의 마지막 확인은 해도 되고 안 해도 된다. ④ 고치다 찾은 다른 결함은 에이전트가 처리한다. ⑤ 끝 보고는 한 장이다.

앞 절과 다르면 이 절이 맞다.

### 13.1 승인 (`spec.py`, `profile.py`, `gate.py`)

- 프로필 기본값에 `approval.required_from_grade: 2`를 더한다. 이 등급 이상만 시작 전에 사람 승인이 필요하다.
- `lint_spec(spec, require_seal=False, approval_from_grade=0)`. 등급이 `approval_from_grade`보다 작으면 승인이 없어도 `draft`가 아니다(S007·S017을 내지 않는다). 기본값 0은 「항상 승인 필요」로 지금과 같다.
- 예외: 줄이 `expect-changed`인 TC가 있으면 등급과 관계없이 승인이 필요하다(S011, `draft`). 있던 기준을 바꾸는 일이기 때문이다.
- `gate.check`는 프로필의 `approval.required_from_grade`를 `lint_spec`에 넘긴다.

### 13.2 기록 (`ledger.py`)

- 새 종류 `baseline`: 필수 `work`, `spec`(버전), `seal`, `criteria`(객체). 접두어 `B`. 그 작업의 기준을 처음 본 시점의 내용이다.
  `criteria`의 모양: `{"goal": "...", "acs": [{"id","original","check","basis","judge"}], "tcs": [{"id","covers","text","type","kind","run","when","row","domain"}], "constraints": ["..."], "scenarios": ["..."]}` (`parse_spec` 결과에서 그대로).
- `finding`의 선택 칸 `handled`: `fixed-here`(이 작업에서 같이 고침) `new-work`(새 작업으로 엶. `new_work`에 작업 번호) `asked`(기준이 없어 물음) `none`.
- `run`의 `by` 값은 `tool`(도구가 명령을 돌림) `agent`(에이전트가 직접 확인하고 증거를 남김) `manual`(그 밖에 손으로 적음) 셋이다. 허용 값 검사를 더한다(없으면 통과).

### 13.3 지표 (`stats.py`)

`readiness(spec, records, require_seal=False, changed_tests=(), approval_from_grade=0)`. 더하는 것:

- `baseline`: 그 작업의 첫 `baseline` 기록의 id(없으면 `None`). 버전과 관계없이 작업 번호로 찾는다.
- `criteria_changes`: 첫 `baseline`의 `criteria`와 지금 명세를 대조한 목록. 항목 `{"id": "AC-1"|"TC-2"|"goal"|"constraints"|"scenarios", "change": "changed"|"added"|"removed", "before": "<한 줄>", "after": "<한 줄>"}`. AC는 `확인할 것`·`판정`, TC는 `내용`·`종류`·`실행`·`줄`·`덮는 AC`가 바뀌면 `changed`다. `baseline`이 없으면 빈 목록. `done`을 막지 않는다(보고에 보인다).
- `direct`: 종류가 `human`인 TC(에이전트나 사람이 직접 확인하는 것)의 상태. `{"checked": {"TC-5": "agent"}, "failed": ["TC-6"], "blocked": ["TC-7"], "missing": ["TC-8"]}`. 그 TC의 현재 결과 기록(현재 기준, `gate`·`recheck`·`before-fix` 아님)이 `pass`면 `checked`(값은 그 기록의 `by`가 `agent`면 `agent`, 아니면 `manual`), `fail`이면 `failed`, 그 밖의 결과면 `blocked`, 기록이 없으면 `missing`.
  - `failed`·`blocked`·`missing`이 하나라도 있으면 `done`은 거짓이고 이유가 붙는다(직접 확인이 안 된 채 끝내지 않는다).
  - `manual_pass`에서 종류가 `human`인 TC는 뺀다(`direct`에 나온다).
- `proof`: 줄이 `new`·`expect-changed`이고 종류가 `human`·`sweep`이 아닌 TC마다 `"fail-to-pass"`(현재 기준에 `by: tool`인 `before-fix`의 `fail`이 있고 현재 결과가 `pass`) / `"rechecked"`(가장 최근 `recheck`가 `pass`) / `"none"`. 결과 키 `proof`는 `{TC: 값}`, `unproven`은 값이 `none`이고 현재 결과가 `pass`인 TC 목록. `unproven`은 `done`을 막지 않고 보고의 「확인이 약한 것」에 나온다.

### 13.4 끝 보고 (`views.py`)

`report(spec, records, broken=0, require_seal=False, changed_tests=(), approval_from_grade=0, changed_files=())` → Markdown 한 장. 다른 세 보기도 `approval_from_grade`를 받아 넘긴다.

순서와 문구(항목이 없으면 그 절에 「없음」 한 줄):

```
## 끝 보고: <작업 번호>

- 요청: <요청 원본>
- 목표: <목표>

**판정: <끝났다 | 아직 끝나지 않았다(이유 n개)>**
- <이유...>

### 답해 주실 것
- <답 없는 질문, `handled: asked`인 finding의 질문. 없으면 「없음」>

### 고쳐졌다고 본 기준
1. <AC 확인할 것> (근거: <근거>)

### 확인 결과 (도구가 직접 돌린 것)
- TC-1 <내용>: 고치기 전 실패 → 고친 뒤 통과
- TC-2 <내용>: 처음부터 통과 → 일부러 틀리게 바꿔 보니 테스트가 잡아냄
- TC-4 <내용>(기존 테스트): 그대로 통과
- TC-3 <내용>: 실패

### 에이전트가 직접 확인한 것
- TC-5 <내용>: 확인함 (증거: <경로들>) <적힌 메모>
- TC-6 <내용>: 확인하지 못함 — <메모>

### 중간에 기준이 바뀐 적
- TC-2: 「<before>」 → 「<after>」

### 같이 고친 것과 새로 연 작업
- F-2 <요약>: 이 작업에서 같이 고침
- F-3 <요약>: 새 작업 W-...로 이어서 함(그 작업의 끝 보고를 따로 본다)
- F-4 <요약>: 기준이 없어 고치지 않음. 답해 주실 것: <질문>

### 확인이 약한 것
- <도구가 찾은 것만: unproven, off_plan_pass, manual_pass, 허용한 금지 패턴>

### 확인하지 못한 것
- <명세의 「확인하지 못한 것」을 적힌 대로>

### 고친 곳
- <changed_files. 받지 못했으면 「도구가 뽑지 못했다 …」. 목록이 있으면 끝에 「(비교한 시점 뒤에 바뀐 파일 전부다. 이어서 한 다른 작업의 파일도 함께 나온다)」>
```

- TC 한 줄의 결과 글은 `proof`·현재 결과·`row`로 정한다: `fail-to-pass` → 「고치기 전 실패 → 고친 뒤 통과」, `rechecked` → 「처음부터 통과 → 일부러 틀리게 바꿔 보니 테스트가 잡아냄」, `keep` 줄의 통과 → 「그대로 통과」, 통과인데 증명 없음 → 「통과(고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못함)」(재확인이 미결이면 「통과(일부러 틀리게 바꿔도 테스트가 잡지 못함)」), 그 밖 → 결과 그대로(실패·막힘·미실행). 실패의 가장 최근 기록이 `via: full`이면 「(이 TC의 테스트는 통과했지만 기존 테스트 전체를 돌리면 실패한다)」를 붙인다.
- 「같이 고친 것과 새로 연 작업」은 그 작업의 `finding` 기록(`work`가 같은 것)에서 만든다. `summary`·`note`·`actual` 가운데 있는 글을 요약으로 쓴다.
- 사용자에게 보이는 글에 `gate`·`seal`·`readiness` 같은 도구 안의 낱말을 쓰지 않는다.

### 13.5 고친 것을 되돌려 실패를 확인하기 (`revert.py`, 새 모듈)

```python
def run_with_base(swap: dict[str, bytes | None], action: Callable[[], T]) -> T
class RevertError(OSError)   # .kept_dir: 원본을 보관한 폴더
```

- `swap`은 경로 → 기준 시점의 내용(`None`이면 기준 시점에는 없던 파일이라 잠시 치운다). 모든 파일을 그 내용으로 바꾼 뒤 `action()`을 부르고, **어떻게 끝나든** 원래 내용·권한·수정 시각으로 되돌린 다음 `action`의 결과를 돌려준다(예외는 되돌린 뒤 다시 던진다).
- `recheck.py`와 같은 수준으로 지킨다: 시작 전에 원본을 시스템 임시 폴더에 보관, 잠금과 링크 거부는 15.7의 규칙, 하드 링크 대상 거부, `SIGTERM`·`SIGHUP`·`SIGINT`를 받아도 되돌린 뒤 끝남, 되돌린 뒤 바이트 대조. 되돌리는 시점에 파일이 우리가 둔 내용이 아니면(도는 동안 누가 고침) 그 내용을 보관하고 원본을 되돌린 뒤 `RevertError`.
- 없던 폴더는 만들지 않는다(바꿀 파일의 폴더는 지금 있어야 한다). 치운 파일의 빈 폴더는 그대로 둔다.

### 13.6 명령줄 (`cli.py`)

```
forge-loop verify <명세> --tests <파일...> [--profile <파일>] [--before | --base <ref>] [--max N] [--timeout N] [--json]
forge-loop check <명세> --tc <TC> --result <pass|fail|blocked> --note <글> [--evidence <파일...>] [--profile <파일>]
forge-loop view <checkpoint|review|summary|report> <명세> [--profile <파일>] [--base <ref> [--until <ref>]]
```

- `verify`는 명세의 TC마다 「실행」 칸에 적힌 명령을 **그대로** 돌린다. 에이전트가 명령을 넘기지 않는다. 같은 명령을 쓰는 TC는 한 번에 돌린다. 대상은 종류가 `human`·`sweep`이 아니고 「언제」가 배포 뒤·주기뿐이 아닌 TC다. 실행 칸이 비었거나 `준비 안 됨`이면 그 TC는 `blocked`로 기록한다.
  - 공통: 명세 검사(`ready`가 아니면 돌리지 않는다) → 첫 실행이면 `baseline` 기록 → 실행 전 검사와 기록.
  - `--before`(고치기 전에 부른다): 줄이 `new`·`expect-changed`인 TC의 명령을 돌려 `before-fix`로 기록한다. 종료 0.
  - `--before` 없이(고친 뒤에 부른다):
    1. `--base <ref>`가 있으면 git에서 그 시점 이후 바뀐 파일 가운데 **그 시점에도 있던 파일**만, 테스트(`--tests`의 파일·폴더, `selection.test_globs`에 맞는 것)·명세·프로필·기록 폴더를 빼고 `revert.run_with_base`로 그 시점 내용으로 되돌린 채 `new`·`expect-changed` TC의 명령을 돌려 `before-fix`로 기록한다(고친 것을 빼면 실패하는지). 그 시점에 없던 새 파일은 치우지 않는다. 치우면 테스트가 기대는 새 파일이 사라져 「파일이 없어서 실패」가 증명으로 적힐 수 있다. 새 파일만으로 고친 경우는 실패를 보지 못하고 재확인으로 넘어간다. 이 단계의 기록은 파일이 제대로 돌아온 뒤에만 쓴다. 되돌리지 못했으면(`ValueError`·`RevertError`) 기록하지 않고 표준 오류에 경고를 낸 뒤 2번으로 간다. 기준 시점을 모르면(없는 시점, `-`로 시작하는 글, 저장소 아님) 명령줄은 아무것도 돌리거나 기록하기 전에 사용 오류(종료 3)로 멈춘다(15.1, 15.8).
    2. 모든 대상 TC의 명령을 돌려 `new`·`expect-changed`는 `after-fix`, `keep`은 `regression`으로 기록한다.
    3. 프로필에 `selection.full`이 있으면 한 번 돌린다(기존 테스트 전체). 통과면 `keep` TC의 `regression` 통과로 남기되, 2번에서 자기 명령이 실패한 `keep` TC에는 남기지 않는다(그 TC를 증명하는 것은 자기 명령이라 전체의 통과로 덮으면 거짓 통과가 된다). 실패면 `verify`의 결과가 실패다. 이때 2번에서 실패한 TC가 있으면 다른 TC에 실패를 덧씌우지 않고, 2번이 모두 통과였으면 `keep` TC(없으면 모든 대상 TC)에 `via: full` 실패를 남긴다(끝 보고에 「이 TC의 테스트는 통과했지만 기존 테스트 전체를 돌리면 실패한다」).
    4. 통과했는데 증명이 되는 `before-fix` 실패 기록이 없는 `new`·`expect-changed` TC는, 그 TC를 덮는 테스트 파일(표식, 또는 `markers.by`가 `command`면 실행 칸의 명령이 가리키는 파일)을 `recheck.run`으로 재확인하고 `recheck`로 기록한다. 판정은 15.2의 규칙대로 TC마다 자기 명령으로 한다(이 줄의 옛 「파일 단위」 규칙은 15.2로 바뀜). 그 TC의 명령이 잡은 변이가 없으면 기록하지 않는다 → 「확인이 약한 것」.
    5. `readiness`를 내고 끝 보고(`views.report`)를 출력한다. 종료: `done`이면 0, 실패한 TC·검사가 있으면 1, 그 밖(직접 확인이 남음 등)은 2.
  - 도구가 남기는 기록은 모두 `by: tool`, `seal`, `evidence`를 갖는다.
  - 모든 명령은 프로젝트 폴더(`base_dir`: 프로필의 `root`, `null`이면 프로필 파일이 있는 폴더, 프로필이 없으면 현재 폴더)에서 돈다(14.1). `run`의 `--` 뒤 명령과 `select --git-base`의 git도 같다. 명령줄에 준 경로(명세, `--tests`, `--evidence`, `--profile`)는 현재 폴더에서 찾는다.
- `check`: 종류가 `human`인 TC를 에이전트가 직접 확인한 결과를 남긴다(`by: agent`, `phase: after-fix`). `pass`·`fail`에는 `--evidence`가 필수이고 파일이 실제로 있어야 한다. 파일은 `<data_dir>/evidence/`로 복사해 그 경로와 내용 해시를 기록한다. `blocked`(확인하지 못함)는 증거 없이 `--note`에 이유를 적는다.
- `record`: `run`의 `by`는 여전히 `manual`로 덮어쓴다(`agent`·`tool`은 위 두 명령만 남긴다).
- `view report`: 끝 보고. `--base`가 있으면 그 뒤 바뀐 파일 목록(기록 폴더 제외)을 「고친 곳」에 넣는다. `--base`가 없으면 「도구가 뽑지 못했다」고 적는다(`views.report`의 `changed_files=None`). `--base`나 `--until`의 시점을 모르면 보고를 내지 않고 사용 오류(종료 3)다. `--until`만 주어도 사용 오류(종료 3)다(15.6).
- 모든 명령이 프로필의 `approval.required_from_grade`를 `lint_spec`·`readiness`·보기에 넘긴다.

## 14. 여러 건을 끝까지, 따로 평가까지 (사용자 요청)

「올라와 있는 버그를 처음부터 끝까지 고쳐」 한 번으로 여러 건을 차례로 돌고, 건마다 다른 문맥의 평가를 받아 지적이 나오면 고치고 다시 평가받는 흐름을 도구가 판정한다. 13절과 다르면 이 절이 맞다.

### 14.1 프로필과 기록을 프로젝트 밖에 (`profile.py`, `cli.py`)

- 프로필 키 `root`(문자열 또는 `null`, 기본 `null`): 프로젝트 폴더. 상대 경로면 프로필 파일이 있는 폴더 기준이다. `null`이면 프로필 파일이 있는 폴더(프로필이 없으면 현재 폴더).
- `base_dir`(명령이 도는 곳, git을 보는 곳, 기록에 적는 상대 경로의 기준) = `root`의 실제 경로. `root`가 폴더가 아니면 사용 오류(종료 3).
- `data_dir`이 상대 경로면 **프로필 파일이 있는 폴더** 기준이다(`root` 기준이 아니다). 절대 경로면 그대로.
- `spec_dir`이 상대 경로면 `root`(프로젝트 폴더) 기준이다. 명세를 프로젝트 밖에 두려면 절대 경로를 쓰거나 명령에 명세 경로를 직접 준다.
- 프로필 폴더와 `base_dir`은 둘 다 실제 경로(`realpath`)로 쥔다. `_Context`에 `profile_dir`을 더한다.
- 증거 경로는 지금처럼 `base_dir` 기준 상대 경로로 적는다(`..`로 시작할 수 있다).
- `doctor`가 프로젝트 폴더와 기록 폴더를 한 줄씩 보인다.

### 14.2 `verify`의 실행을 교훈 통계에 세기

- `forge-loop verify ... [--change <변경 종류 이름>] [--lessons <L...>]`. 그 호출이 남기는 `new`·`expect-changed` TC의 `before-fix`·`after-fix` 기록(`--before`, `--base`, 고친 뒤 실행 모두)에 `change`, `lessons` 칸으로 적는다. `regression`·`recheck`·`via: full` 기록에는 적지 않는다.

### 14.3 따로 평가 (`ledger.py`, `stats.py`, `views.py`, `cli.py`)

작업한 에이전트와 다른 문맥의 평가자(하위 에이전트, 다른 모델, 사람)가 결과를 평가한 기록이다. 평가에서 고칠 것이 나오면 고치고 다시 평가받아야 끝난다.

- 프로필 `review.required_from_grade`(정수 또는 `null`, 기본 `null` = 요구하지 않음). 명세의 등급이 이 값 이상이면 평가가 필요하다. 등급을 읽을 수 없으면 필요한 것으로 본다.
- 기록 종류 `review`(번호 접두어 `V`). 필수 칸 `work`, `spec`, `seal`, `outcome`(`pass`·`fail`·`blocked`), `reviewer`(누가 평가했는지, 빈 글 불가), `note`. 선택 칸 `evidence`(글 목록), `findings`(0 이상의 정수, 고칠 것으로 나온 건수), `code`(평가자가 본 코드의 커밋 번호).
- 명령: `forge-loop review <명세> --result <pass|fail|blocked> --reviewer <누가> --note <요약> [--evidence <평가 글 파일...>] [--findings N] [--code <커밋>] [--profile <파일>]`. `pass`·`fail`에는 `--evidence`가 필수이고 파일이 실제로 있어야 한다(`check`와 같이 `<data_dir>/evidence/`로 복사). `blocked`는 증거 없이 `--note`에 이유. `pass`인데 `--findings`가 1 이상이면 사용 오류. 명세 버전과 지금의 지문(`seal`)을 도구가 적는다. `--code`를 주면 `--base`와 같은 방법(15.1)으로 커밋 번호로 바꿔 `code`에 적고, 끝 보고의 평가 줄에 「평가한 코드: <앞 10자리>」로 보인다. 바꾸지 못하면 아무것도 남기지 않고 사용 오류다. 평가 사이에 코드가 바뀌어도 어느 평가가 어느 코드를 봤는지 남기기 위한 칸이며, 판정에는 쓰지 않는다. 종료 0, 사용 오류 3. `record`는 `review` 종류를 받지 않는다(손으로 평가 통과를 적는 길을 두지 않는다).
- `stats.readiness(..., review_from_grade=None)`: 결과에 `review` 키를 더한다: `{"required": bool, "state": "none"|"pass"|"fail"|"blocked"|"stale", "id": <기록 번호 또는 None>, "rounds": <이 기준에서 fail로 끝난 평가 수>}`.
  - 그 작업의 `review` 기록 가운데 `seal`이 지금 지문과 같은 것 중 가장 최근 것이 상태를 정한다. 지금 지문의 것이 없고 다른 지문의 것만 있으면 `stale`, 하나도 없으면 `none`.
  - 가장 최근 평가가 `pass`여도, 그 뒤에(기록 파일의 순서) 그 작업·지금 지문의 `by: tool`·`by: agent` 실행 기록 가운데 `outcome`이 `fail`·`error`인 것이 있으면 `stale`이다(평가한 뒤에 무언가 깨졌다). `phase`가 `before-fix`인 기록은 세지 않는다(고친 것을 빼고 본 실패는 기대한 실패다). 실행 전 검사의 실패는 센다(테스트 구성이 깨진 채 평가가 유효할 수는 없다).
  - `pass`·`fail` 평가 기록에 `evidence`가 비어 있으면 읽는 쪽이 `blocked`(평가하지 못함)로 읽는다. 기록 파일을 손으로 고쳐 증거 없는 통과를 넣는 길을 막는다.
  - `required`이고 `state`가 `pass`가 아니면 `done`은 `False`이고 이유를 더한다: `none` 「따로 평가하지 않았다」, `fail` 「따로 평가에서 고칠 것이 나왔고 다시 평가받지 않았다」, `blocked` 「따로 평가하지 못했다」, `stale` 「평가한 뒤에 기준이 바뀌었거나 실패가 나왔다. 다시 평가한다」.
  - `required`가 아니면 평가 기록이 어떻든 `done`에 영향이 없다(보고에는 보인다).
- `lint_spec`의 인자는 그대로 둔다. `cli`의 `_Context.policy`를 명세 검사용과 끝 판정용으로 나누거나, 끝 판정·보기에만 `review_from_grade`를 넘긴다.
- `verify`의 종료: `review.state`가 `fail`이면 1(직접 확인 실패와 같다). 평가만 남았으면 2. `stats ready --before-deploy`도 평가가 필요한데 `pass`가 아니면 끝이 아니다.
- 끝 보고(`views.report(..., review_from_grade=None)`): 「에이전트가 직접 확인한 것」 다음에 절을 하나 더한다.

  ```
  ### 따로 평가한 것
  - 평가함 — <reviewer>: 고칠 것 없음 (평가 글: <evidence...>) <note>
  - 앞선 평가 <rounds>번에서 고칠 것이 나와 고친 뒤 다시 평가받았다      ← rounds가 1 이상일 때만
  - 고칠 것으로 끝난 평가가 <N>번이다(기준이 바뀐 앞선 평가 포함). 상한 3번에 이르렀으므로 더 평가받지 않고, 남은 지적을 이 보고와 함께 사람에게 넘긴다      ← 상태가 pass가 아니고 N이 3 이상일 때만
  ```

  상태별 첫 줄: `fail` → 「- 평가에서 고칠 것이 나옴 — <reviewer> (평가 글: …) <note>」(`findings`가 1 이상이면 `<reviewer>` 뒤에 「: 고칠 것 N건」을 적는다. `fail`에서만 적는다), `blocked` → 「- 평가하지 못함 — <note>」(평가 글이 없는 `pass`·`fail` 기록이면 「- 평가하지 못함 — 평가 글이 없는 기록이라 평가로 세지 않는다」), `none`이고 필요 → 「- 아직 평가하지 않음」, `none`이고 필요 없음 → 프로필이 평가를 아예 요구하지 않으면 「- 하지 않음 (이 프로젝트 설정은 따로 평가를 요구하지 않는다)」, 요구하지만 이 작업의 등급이 그보다 낮으면 「- 하지 않음 (이 등급의 작업은 따로 평가를 요구하지 않는다)」, `stale` → 「- 다시 평가해야 함 (평가한 뒤에 기준이 바뀌었거나 실패가 나왔다)」(평가 글이 없어졌거나 바뀐 때의 글은 15.8). 도구 안의 낱말을 쓰지 않는다(13.4의 규칙 그대로).
  상한 줄의 N은 `rounds`와 달리 지문과 상관없이 그 작업의 `review` 기록 가운데 `outcome`이 `fail`인 것을 모두 센다. 기준을 바꿀 때마다 `rounds`가 0으로 돌아가 「다시 평가한다」만 보이면, 문서(`test` 스킬 2절 5번)가 정한 상한에 이르렀는지 끝 보고로는 알 수 없기 때문이다. 판정(`done`)은 바꾸지 않는다.
- 체크포인트·요약 보기의 끝 판정 줄에 「- 따로 평가: <상태를 한국어로>」 한 줄을 더한다.

### 14.4 여러 건 요약 (`views.py`, `cli.py`)

- 명령: `forge-loop overview [<명세>...] --profile <파일> [--json]`. 명세를 주지 않으면 명세 폴더(프로필 `spec_dir`, 비어 있으면 `<data_dir>/specs/`)의 `*.md` 전부를 이름 순으로.
- 출력(`views.overview`):

  ```
  ## 여러 건 요약: 끝난 것 <n> / 전체 <m>

  - <작업 번호> — <목표>: 끝났다
  - <작업 번호> — <목표>: 아직 끝나지 않았다(이유 <k>개)
    - <이유...>

  ### 답해 주실 것
  - <작업 번호> <13.4의 「답해 주실 것」 한 줄에서 맨 앞 「- 」를 뺀 것>
  ```

  「답해 주실 것」이 없으면 「- 없음」. 판정과 이유는 그 명세의 끝 보고와 글자까지 같다(같은 함수를 쓴다).
- 종료: 모두 끝났으면 0, 아니면 2. 주어진 명세 파일이 없으면 사용 오류 3. 명세 폴더에 명세가 하나도 없으면 「명세가 없다」와 종료 2. `--json`은 `{"done": n, "total": m, "works": [{"work", "goal", "done", "reasons", "asks"}]}`.

### 14.5 문서가 따를 흐름 (`skills/`)

- 한 건: 13절의 다섯 걸음에서 「직접 확인」 다음, 「끝 보고」 앞에 **따로 평가**가 들어간다. 프로필이 평가를 요구하지 않으면 건너뛴다. 평가자는 작업한 에이전트의 대화를 물려받지 않은 다른 문맥이어야 한다. 평가자에게 주는 것: 요청 원본, 명세, 바뀐 내용(diff), `verify`가 낸 끝 보고, 증거 파일 경로, 프로젝트 규칙 위치. 평가자가 보는 것: 원인을 고쳤는가(증상만 가리지 않았는가), 새 테스트가 기준을 정말 확인하는가, 같은 패턴이 다른 곳에 남았는가, 주변을 깨뜨리지 않았는가, 프로젝트 규칙을 어기지 않았는가, 증거(갈무리)가 메모가 말하는 것을 정말 보여 주는가. 고칠 것이 나오면 `review --result fail`로 남기고, 건마다 `finding`(`found_at: review`)으로 적고, 고치고, `verify`를 다시 부르고, 다시 평가받는다. 세 번 평가받고도 고칠 것이 남으면 그만두고 끝 보고를 그대로 보인다. 평가자를 띄울 수 없으면 `blocked`로 남긴다(평가한 척하지 않는다).
- 여러 건: 건마다 `start`부터 끝 보고까지 간 뒤 다음 건으로 간다. 멈추는 때(등급 2, 기대값 고침, 막는 질문)에 걸린 건은 건너뛰고 이유를 남긴 채 다음 건을 한다. 프로젝트 규칙이 커밋을 허용하면 한 건이 끝날 때마다 그 건만 커밋하고 다음 건의 `--base`는 그 커밋이다(그래야 「고친 곳」과 되돌려 보기가 건별로 갈린다). 다 돌면 `forge-loop overview`의 출력과 건별 끝 보고를 차례로 보인다. 그 뒤 `retro` 스킬로 이번에 나온 발견·마찰을 한 번 훑는다.

### 14.6 실제 저장소에서 필요해진 것 (`gate.py`, `verify.py`, `profile.py`)

- **표식 없이 덮음 가리기**: 프로필 `markers.by`(`comment` 기본, `command`). `command`면 테스트 파일 안의 표식을 읽지 않는다. 줄이 `new`·`expect-changed`이고 종류가 `human`·`sweep`이 아닌 TC는, 그 TC의 실행 칸 명령이 `--tests`로 받은 테스트 파일을 이름으로 가리켜야 덮인 것이다(명령의 낱말 하나가 파일 경로의 끝부분과 폴더 단위로 같다. 폴더만 적은 것은 인정하지 않는다). 아니면 G001. G002는 내지 않는다. 그 밖의 값은 G020. 주석에 계획·명세 번호를 적지 못하게 하는 프로젝트에서 쓴다.
- **빈 실행 감지**: 프로필 `selection.empty_run_pattern`(정규식 또는 `null`). TC 명령이나 전체 실행의 출력이 여기에 맞으면 종료 코드가 0이어도 `error`로 기록하고 `note`에 「테스트가 하나도 돌지 않았다」를 적는다. 테스트 이름으로 걸러 도는 명령에서 이름이 틀리면 0건이 돌고 종료 0이 되는 실행기가 있다.
- **재확인 명령**: (15.2로 바뀜. 명령을 잇지 않고 명령마다 따로 돌려 TC별로 판정한다.)

## 15. 세 번째 검토의 지적

가볍게 바꾼 코드(13절)를 검토자가 다시 봤다. 재현 입력이 붙은 지적 8건이고 모두 고친다. 앞 절과 다르면 이 절이 맞다.

### 15.1 기준 시점 인자를 git 옵션으로 읽지 않는다 (`verify.py`, `cli.py`)

- `--base`, `--until`, `select --git-base`로 받은 글은 먼저 `git rev-parse --verify --quiet --end-of-options <글>^{commit}`으로 커밋 번호로 바꾼다. 바꾸지 못하면(없는 시점, `-`로 시작하는 글, 저장소 아님) 명령줄은 「기준 시점을 모른다: <옵션> <글>」과 사용 오류(종료 3)로 멈추고, 아무것도 돌리거나 기록하지 않으며, 그 글을 다른 git 명령에 넘기지 않는다. 뒤의 git 명령에는 커밋 번호만 넘긴다.
- 재현: `--base=--output=<경로>`를 주면 그 경로의 파일이 덮어써졌다.
- `select --git-base`의 `git diff`도 `verify.changed_since`와 같이 `--relative`로 프로젝트 폴더 기준 경로를 낸다.

### 15.2 재확인은 TC마다 자기 명령으로 판정한다 (`verify.py`, `recheck.py`)

- `recheck.run(path, command, ..., cwd=None)`: 명령을 `cwd`에서 돌린다. `verify`는 프로젝트 폴더(`base_dir`)를 넘긴다(재현: 다른 폴더에서 `verify`를 부르면 재확인만 호출한 폴더에서 돌아 오류가 났다).
- 한 테스트 파일에 대해, 그 파일을 덮는 `new`·`expect-changed` TC들의 서로 다른 명령마다 `recheck.run`을 한 번씩 돌린다(명세 순서). 증명이 필요한 TC(통과했고 도구의 고치기 전 실패가 없는 것)마다 이렇게 정한다.
  - 그 TC의 명령으로 돈 재확인이 돌지 못했으면(기준 실행이 통과가 아님, 충돌, 오류) `error`.
  - 어느 명령으로도 잡히지 않은 변이가 하나라도 있으면 그 파일의 증명이 필요한 TC 모두 `fail`(파일 안에 아무도 확인하지 않는 단언이 있다).
  - 아니고, 그 TC의 명령이 변이를 하나 이상 잡았으면 `pass`.
  - 아니면(그 TC의 명령이 잡은 변이가 없다) 기록하지 않는다. 그 TC는 「확인이 약한 것」에 남는다.
  - 건너뛴 변이가 있어 위 어느 것도 정해지지 않으면 `blocked`.
- 기록의 `cmd`는 그 TC의 명령이다. 증거 파일에는 명령별 결과를 모두 담는다.
- 재현: 한 파일에 단언이 있는 테스트(TC-1)와 단언이 없는 테스트(TC-2)를 두고 TC마다 자기 테스트만 도는 명령을 적으면, TC-2도 TC-1의 명령으로 재확인되어 「잡아냄」으로 나왔다.
- 끝 보고: 가장 최근 재확인이 `error`면 「통과(틀리게 바꿔 보는 확인을 돌리지 못함)」으로 적는다(「잡지 못함」과 구분).

### 15.3 증명은 그때의 테스트 파일에 묶는다 (`verify.py`, `stats.py`)

- 도구가 남기는 `before-fix` 기록과 `recheck` 기록에 `files`(그 TC를 덮는 테스트 파일 경로 → 그때의 내용 해시, 실행 전 검사 기록과 같은 꼴)를 적는다.
- `proof`의 `fail-to-pass`·`rechecked`는 그 기록의 `files`가 비어 있지 않고, 모든 경로가 지금 유효한 실행 전 검사 기록의 `files`에 같은 해시로 있을 때만 센다. `files`가 없는 기록은 증명으로 세지 않는다.
- 재현: 실패하는 단언으로 `--before`를 남긴 뒤 테스트 본문을 단언 없는 것으로 바꾸면 「고치기 전 실패 → 고친 뒤 통과」와 종료 0이 나왔다.

### 15.4 직접 확인하는 TC는 `check`로만 (`cli.py`, `stats.py`)

- `run`은 종류가 `human`인 TC를 받지 않는다(사용 오류 3).
- `readiness`의 `direct.checked`에는 `by`가 `agent`(`check`)이거나 `manual`(`record`, 증거 필수)인 통과만 든다. `by: tool`인 기록은 직접 확인으로 세지 않는다(그 TC는 `missing`).
- 재현: `run ... --tc <human TC> -- /usr/bin/true` 한 번으로 `verify`가 종료 0이 됐다.

### 15.5 증거 파일을 판정할 때 다시 본다 (`cli.py`, `stats.py`, `views.py`)

- `check`·`review`가 남긴 기록은 증거 파일의 경로와 내용 해시를 갖는다. 끝 판정을 내는 모든 명령(`verify`, `view *`, `stats ready`, `overview`)은 판정을 정하는 기록(직접 확인하는 TC마다 가장 최근 기록, 가장 최근 평가 기록)의 증거 파일이 지금도 있고 해시가 같은지 본다.
- `stats.readiness(..., bad_evidence=())`: 증거가 없어졌거나 바뀐 기록 번호 목록. 여기에 든 직접 확인 기록의 TC는 `direct.missing`으로 가고 이유 「직접 확인의 증거 파일이 없어졌거나 바뀌었다: <TC>」가 붙는다. 여기에 든 평가 기록이면 `review.state`가 `stale`이다.
- 끝 보고의 그 줄에는 「증거가 없어졌거나 바뀜」을 적는다.
- 재현: `check`로 통과를 남긴 뒤 복사된 증거 파일을 지워도 종료 0이었다.

### 15.6 끝 보고의 「고친 곳」에 끝 시점 (`cli.py`, `verify.py`)

- `view report <명세> --base <A> [--until <B>]`: `--until`이 있으면 작업 폴더가 아니라 A와 B 사이에 바뀐 파일을 낸다(새로 생겼지만 커밋되지 않은 파일은 없다). 건마다 커밋하는 흐름에서 앞 건의 보고를 나중에 다시 뽑아도 뒤 건의 파일이 섞이지 않는다.

### 15.7 `revert.py` (다른 작업자가 고침)

- 잠금: 바꿀 파일이 든 **실제 폴더** 단위로 건다(폴더를 열어 쥐고 기다리지 않는 `flock`. 잠금 파일은 만들지 않는다). 현재 폴더·임시 폴더 설정·경로 표기와 무관하다. 하나라도 다른 실행이 잡고 있으면 아무것도 건드리지 않고 `ValueError`. 같은 폴더의 서로 다른 파일을 바꾸는 두 실행도 거부된다.
- 링크: 경로의 어느 마디든 심볼릭 링크면 `ValueError`. 예외는 관리자만 만들 수 있는 시스템 링크(링크와 그 위 폴더가 모두 uid 0 소유이고 다른 사용자가 쓸 수 없음)뿐이며 시작할 때 한 번 풀어 받아들인다. 관리자로 돌 때는 예외가 없다.
- 시작한 뒤의 읽기·쓰기는 쥔 폴더를 거친다. 도는 동안 폴더 경로가 링크로 바뀌었으면 링크 너머에는 쓰지 않고 `RevertError`.
- 남는 틈(막지 못한다): 강제 종료·전원 차단 시 파일이 바뀐 채 남는다(원본은 보관 폴더에 있다). 이 모듈을 쓰지 않는 프로그램의 동시 수정은 되돌릴 때 알아챌 뿐이다.

### 15.8 구현하며 정한 것

15.1~15.7을 구현하면서 정한 것이다. 앞 절과 다르면 이 절이 맞다.

- **모르는 기준 시점은 종료 3이다.** `verify --base`, `view report --base`·`--until`, `select --git-base` 모두 명령줄(`cli._commit`)에서 먼저 커밋 번호로 바꾸고, 바꾸지 못하면 아무것도 돌리거나 기록하기 전에 사용 오류로 멈춘다. 13.6의 「경고하고 계속」은 되돌리다 실패한 때(`ValueError`·`RevertError`)에만 남는다. `verify.run`을 직접 부르면(명령줄을 거치지 않으면) 모르는 시점에서도 멈추지 않고 `base.used=False`와 이유를 돌려준 뒤 2번부터 계속한다.
- **재확인 판정의 순서.** 한 파일에 대해 TC마다: 자기 명령의 재확인이 돌지 못했으면 `error` → 합친 판정에 `survived`가 있으면 `fail` → 건너뛴 변이나 돌지 못한 다른 명령 때문에 `killed`가 아닌 변이가 남았으면 `blocked` → 자기 명령이 잡은 변이가 있으면 `pass` → 아니면 기록하지 않는다. `blocked`가 `pass`보다 먼저다.
- **시작하지 못한 재확인은 `error`로 기록한다.** 잠금을 다른 실행이 쥐고 있다, 링크를 거부했다, 명령을 돌릴 수 없다, 테스트가 하나도 돌지 않았다(`recheck.run`의 `ValueError`·`OSError`, 기준 실행이 통과가 아님). `note`에 「틀리게 바꿔 보는 확인을 돌리지 못했다: <까닭>」을 적는다.
- **TC마다 재확인 기록은 한 건이다.** 한 TC를 여러 파일이 덮으면 가장 나쁜 판정(`fail` > `error` > `blocked` > `pass`)이 그 기록의 `outcome`이다. `evidence`에는 파일별 증거를 모두 담는다.
- **재확인 미결이 닫히는 길은 15.9의 1번이 정한다.** (처음에는 「통과로만 닫힌다」였고, 뒤에 `--base`로 증명해도 풀리지 않는 결함이 있어 고쳤다.)
- **`run --phase before-fix`의 기록은 증명이 아니다.** `files`를 적지 않으므로 15.3에 따라 `fail-to-pass`로 세지 않는다. `files`는 `verify`(`--before`, `--base`)가 남기는 `before-fix`와 `recheck` 기록에만 있다.
- **증거를 다시 보는 범위.** `by: agent`인 직접 확인(TC마다 가장 최근 기록, `pass`·`fail`)과 지금 기준의 가장 최근 평가(`pass`·`fail`)뿐이다. `by: manual` 기록과 `blocked`는 보지 않는다. 증거 경로에 해시(`evidence_hashes`)가 적히지 않은 기록은 바뀐 것으로 센다. 평가 글이 없는 평가 기록은 여기 들지 않고 14.3대로 `blocked`로 읽는다.
- **증거 때문에 낡은 평가의 글.** 이유는 「따로 평가의 증거 파일이 없어졌거나 바뀌었다. 다시 평가한다」(`REVIEW_EVIDENCE_LOST`), 끝 보고는 「- 다시 평가해야 함 (증거가 없어졌거나 바뀜: 평가한 기록은 있지만 평가 글을 지금은 볼 수 없다)」, 체크포인트·요약은 「다시 평가해야 함(증거가 없어졌거나 바뀜)」이다. 「기준이 바뀌었다」는 글을 쓰지 않는다(사실과 다르다). 직접 확인은 이유 「직접 확인의 증거 파일이 없어졌거나 바뀌었다: <TC>」, 끝 보고 「증거가 없어졌거나 바뀜 (확인한 기록은 있지만 지금은 세지 않는다. 다시 확인하고 증거를 남긴다)」다. `readiness`의 결과에 `evidence_lost: {"direct": [TC...], "review": bool}`와 `recheck_state: {TC: 가장 최근 재확인 결과}`를 더한다.
- **`findings`는 `fail`에서만 보인다.** 끝 보고의 「고칠 것 N건」은 상태가 `fail`이고 `findings`가 1 이상인 정수일 때만 적는다. `pass`의 줄은 늘 「고칠 것 없음」이다.
- **`verify --json`의 `recheck`.** 파일마다 한 항목 `{"file", "tc": [TC...], "outcomes": {TC: 판정 또는 null}, "outcome": <그 파일에서 가장 나쁜 판정 또는 null>, "commands": [{"cmd", "summary", "reason"}]}`이다. 변이 수 요약은 항목 맨 위가 아니라 `commands`의 명령마다 있다(항목에 `summary` 키는 없다). `reason`은 그 명령으로 재확인하지 못한 까닭이고 했으면 `null`이다.
- **경로의 기준.** 명령줄에 준 경로(명세, `--tests`, `--evidence`, `--profile`)는 현재 폴더에서 찾고, 명세의 실행 칸 명령만 `base_dir`에서 돈다. `recheck` 명령은 `cwd`를 넘기지 않아 현재 폴더에서 돈다. `select --git-base`와 `view report`는 둘 다 기록 폴더의 파일을 뺀다(`source_changes`).
- **`markers.by: command`의 `cd`.** 명령이 `cd <폴더>` 한 뒤 `../`로 옆 폴더의 테스트 파일을 가리키면 옮겨 간 폴더에서 경로를 풀어 맞춰 본다(`cd app/web && <실행 도구> ../shared/a.test.js` → `app/shared/a.test.js`). 풀고도 `..`가 남는 낱말은 인정하지 않는다.
- **`markers.by: command`의 JVM 테스트 선택자.** 명령의 `--tests <선택자>`·`--tests=<선택자>`(Gradle 테스트 거르기)는 패키지와 클래스 이름으로 풀어 `.java`·`.kt`·`.groovy`·`.scala` 파일 경로 끝과 폴더 단위로 맞춘다(`--tests 'pkg.FooTest'`·`'pkg.FooTest.method'`·`'*.FooTest'`·`'pkg.FooTest$Inner'` → `…/pkg/FooTest.java`). 끝 조각은 메서드 이름일 수 있어 빼고도 맞춰 본다. 가운데에 `*`가 남는 넓은 선택자(`pkg.*`)는 인정하지 않는다.

### 15.9 여러 건을 돌려 보고 드러난 다섯 가지

15.8을 쓴 뒤에 고친 것이다. 15.8의 해당 줄은 이 절을 가리키게 맞춰 두었다.

1. **통과하지 못한 재확인이 풀리는 길** (`stats.readiness`, `verify._recheck_unproven`). `recheck_open`은 TC마다 가장 최근 `recheck` 기록이 `pass`도 `no-target`도 아니고(`stats.RECHECK_SETTLED`) 그 TC의 `proof`가 `fail-to-pass`가 아닐 때 선다. `verify`는 증명이 `none`인 통과한 TC를 모두 다시 재확인한다(15.2 그대로). 다시 돌린 판정이 없고(자기 명령이 잡은 변이가 없다) 그 TC의 앞선 재확인 기록이 `no-target`이 아닌 다른 판정으로 남아 있으면 `outcome: "no-target"`인 `recheck` 기록을 남긴다. 앞선 기록이 없으면 전과 같이 기록하지 않는다. `no-target`은 `phase: recheck`, `by: tool`인 기록에만 쓸 수 있고(`ledger.validate`), 증명으로 세지 않는다(그 TC는 `unproven`에 남는다).
2. **끝내지 못한 재확인의 글** (`views._tool_result`). 가장 최근 재확인이 `fail`이면 「통과(일부러 틀리게 바꿔도 테스트가 잡지 못함)」, `error`면 「통과(틀리게 바꿔 보는 확인을 돌리지 못함)」, 그 밖의 미결(`blocked` 등)이면 「통과(틀리게 바꿔 보는 확인을 끝내지 못함)」이다. 살아남은 변이를 보지 않았는데 「잡지 못함」이라고 적지 않는다.
3. **`select --git-base`는 기록 폴더를 뺀다** (`cli._cmd_select`). `verify.source_changes`로 뽑아, 프로젝트 안에 있는 `data_dir` 아래 파일을 바뀐 파일로 세지 않는다. `--changed`로 직접 준 목록은 그대로 쓴다.
4. **덜 적힌 결함 기록을 받지 않는다** (`ledger.append`의 `_check_complete`). `finding`의 `handled`가 `new-work`면 `new_work`, `asked`면 `question`이 비어 있지 않은 글자여야 한다. 아니면 `ValueError`(「finding 기록에 필수 칸이 없다: <칸>」), `record` 명령은 종료 1이다. 쓸 때만 본다. 이미 적힌 줄은 깨진 줄로 세지 않고 그대로 읽는다.
5. **승인을 기다리는 작업이 「답해 주실 것」에 나온다** (`views._asks`). 명세 상태가 `draft`면 끝 보고와 `overview`(글·`--json`의 `asks`)의 「답해 주실 것」 맨 앞에 「작업 명세를 승인해 주셔야 한다. 승인 확인 코드: #<12자>」 한 줄이 든다. 코드는 `spec seal`이 내는 값과 같다. `blocked`(막는 질문 미답)인 명세는 질문만 보인다.

## 16. 여러 작업을 돌린 뒤 되돌아보며 고친 것

작업마다 프로필·기록 폴더를 따로 두고 여러 건을 머지까지 돌린 뒤, 기록 전체를 되짚다 막힌 곳을 고쳤다. 앞 절과 다르면 이 절이 맞다.

1. **`stats`는 여러 기록을 합쳐 센다** (`cli._cmd_stats`, `cli._stats_records`). `--profile`을 여러 번 줄 수 있다. 각 프로필의 기록 파일을 읽어 이어 붙이고, 번호가 겹치지 않게 `id`·`lessons`·`from`·`dup_of`의 값 앞에 `<기록 폴더 이름>/`을 붙인다(`unit-a-data/F-1`). 기록 폴더 이름이 겹치면 `<순번>:<이름>/`이다. 같은 기록 폴더를 가리키는 프로필을 두 번 주면 사용 오류(종료 3). `tc-status`·`ready`는 작업 하나의 판정이라 프로필을 둘 이상 주면 사용 오류다. 읽지 못한 줄은 모든 기록 파일의 것을 더해 지금처럼 경고하고 종료 2. 프로필이 하나면 전과 같다(번호를 고치지 않는다). 계기: 같은 `where`의 마찰이 여러 작업의 기록에 한 번씩 있어 `stats friction`(같은 `where` 2번 이상)이 어느 기록에서도 보이지 않았다.
2. **`false-pass`는 `should_catch: none`인 결함을 세지 않는다** (`stats.false_pass_candidates`). 이 고리의 어느 단계도 잡을 수 없던 결함(같은 작업 중에 찾은 다른 원인의 기존 결함 등)은 앞선 통과가 거짓이었다는 신호가 아니다. 결과의 모양은 그대로다.
3. **도구가 돌린 실행 기록에 코드 시점을 적는다** (`verify.code_stamp`, `verify._Session.record`, `cli._cmd_run`). `verify`·`run`이 남기는 `run` 기록(`before-fix`·`after-fix`·`regression`·`recheck`, `via: full` 포함)에 `code`(돌린 때의 `HEAD` 커밋 번호)를 적고, 커밋하지 않은 소스 변경(기록 폴더 밖)이 있었으면 `code_dirty: true`를 더한다. 되돌리기 전에 한 번 잰다. 고친 것을 되돌려 돈 기록(`via: base`)에는 `base`(`--base`를 바꾼 커밋 번호)도 적는다. git 저장소가 아니면 적지 않는다. 판정에는 쓰지 않는다. 계기: 기록의 `at`은 적은 시각이라 나중에 몰아 적은 기록에서 머지 전 검증과 머지 뒤 재검증을 가를 수 없었고, 머지 부모를 기준으로 main 끝에서 돌린 재검증이 기록만으로는 드러나지 않았다.
4. **`doctor`는 실행 파일을 프로젝트 폴더 기준으로 찾는다** (`cli._program_found`). 명령 앞의 `cd <폴더> &&`(여러 번 가능)는 건너뛰고 그 폴더를 기준으로 삼는다. 경로가 든 실행 파일(`./gradlew`)은 PATH가 아니라 그 폴더 기준으로 있는지·실행할 수 있는지 본다. 경로가 없는 이름은 전처럼 PATH에서 찾는다. 계기: `./gradlew`를 호출한 폴더 기준으로 찾아 있는 파일도 「없다」로 나와 `bash ./gradlew`로 고쳐 적어 넘어갔다.

## 17. 흐름 기록·재개·마감 (설계 토론 뒤의 추가)

상태를 따로 저장하지 않는다. 명세 검사·끝 판정·아래 두 기록 종류에서 매번 계산한다(`flow` 모듈).

기록 종류 둘을 더했다. 기존 `run`은 TC 결과와 증거를 요구해 단계 사건을 담을 수 없어서 얹지 않았다.

| 종류 | 필수 칸 | 뜻 |
|---|---|---|
| `link` (`K-n`) | `work`, `role`(`handoff`·`record`·`worktree`·`branch`·`workdir`), `path` | 작업에 핸드오프 문서·건별 기록·그 작업이 만든 산출물을 잇는다. 문서는 역할마다 마지막 것이 현재 값이고, 산출물은 등록한 것 전부가 정리 대상이다 |
| `step` (`S-n`) | `work`, `event` | `plan`(`entry`, `stages`), `enter`·`exit`(`stage`), `skip`·`deviate`(`stage`, `note`), `return`, `wait`·`cancel`(`note`), `resume` |

명령.

- `forge-loop-hint prepare [--session-id <ID>] [--parent <작업 번호> | --independent <프로필> <명세> …]`: 독립 작업은 `--independent`를 건마다 반복한다. JSON의 `items`는 건별 판정, `selected`는 연결한 작업 번호 또는 `null`이다. `review`가 있으면 해당 ID들의 조건과 검사를 모두 보여 준 뒤 `decision`으로 확인한다. `selected`만으로 실행하지 않는다. 응답 후 나머지를 재판정한다. 세션 복구와 위임 조건은 `HOSTS.md`를 따른다.
- OMP에서 자율 진행을 위임받은 작업은 `forge-loop-hint prepare --autopilot`으로 같은 옵션을 쓴다. JSON `autopilot`이 참이면 `forge-loop-hint advance`가 검증 기록과 범위를 대조해 `continue`, `held`와 다음 `work`·`cwd`·`guide` 또는 중단 `reason`을 반환한다. `advance --pause`는 작업이나 원장을 지우지 않고 재개만 중단한다.
- `forge-loop link <작업> --role <역할> --path <경로>`: 브랜치가 아니면 절대 경로로 적는다.
- `forge-loop step <작업> --event <사건> [--stage] [--note] [--skill] [--spec] [--entry] [--stages] [--screen]`: `plan`은 진입 방식의 기대 단계를 적는다(`flow.expected_stages`). `impl`은 명세·구현·검증·평가·게시, `test-only`는 검증·보고, `retro`는 증거·회고, `handoff`는 인계·재개 확인, `spec-revise`는 `--stages`로 영향받는 단계만. 화면 변경(`--screen`)이면 검증 앞에 화면 비교가 들어간다. 계획 기록이 없고 명세를 알면 `impl`을 기대한다. 마감(대조·요약·정리)은 단계가 아니다.
- 다른 기록에서 읽히는 단계는 손으로 적지 않는다(`flow.derived_stages`). 명세 검사가 `ready`면 `spec`, 실행 기록이 있으면 `implement`, 끝 판정에 남은 이유가 따로 평가뿐이거나 없으면 `verify`, 게시 기록이 있으면 `publish`다. `review`는 끝 판정이 나고 현재 기준의 평가가 통과(`pass`)했을 때만 끝낸 단계로 센다. `step exit`로 평가 통과를 대신할 수 없다. 평가가 필수가 아니고 통과 기록도 없으면 `next`와 `close`에서 `review`를 기대 단계와 끝낸 단계 모두에서 뺀다. 손으로 남기는 것은 기본과 다른 계획, 건너뜀, 이탈·복귀, 대기·재개, 중단, 그리고 읽히지 않는 단계(`screen-compare`, `report` 등)의 종료다.
- `forge-loop next <명세> [--json]`: 상태(`invalid`·`blocked`·`awaiting-approval`·`ready`·`running`·`verified`·`review-waived`·`reviewed`·`published`·`confirmed`·`cancelled`), 기다리는 것, 기록된 차선·엔진, 핸드오프·건별 기록 경로, 남은 단계, 다음 행동. 다음 행동은 체크포인트의 「다음 한 단계」와 같은 계산이고, 풀리지 않은 대기·돌아오지 않은 이탈이 있으면 그것이 먼저다. 끝 판정이 나기 전에는 건너뛴 단계도 남은 단계에 나온다.
- `forge-loop close <작업> [--spec <명세>] [--json]`: 끝 판정, 기대 단계와 실제 기록, 건너뜀, 돌아오지 않은 이탈, 마찰 건수, 등록한 산출물, 마감 순서. 명세를 주지 않으면 명세 폴더의 `<작업 번호>.md`를 찾는다. 끝 판정이 났고 이상이 없으면 종료 0, 그 밖에는 2다(끝 판정이 아직이다, 명세를 찾지 못했다, 기록 없는 단계가 있다 등). 중단한 작업은 끝 판정 없이 닫는다. 명세의 작업 번호가 다르면 종료 3.
- 명세가 있는 진행 작업은 필수 단계를 건너뛴 기록만으로 마감하지 않는다. `publish`는 사유를 남겨 생략할 수 있다. 검증 뒤에도 필수 단계나 복귀가 남으면 `running`, 게시했거나 게시가 불필요하고 나머지 단계를 마쳤으면 `confirmed`다. 체크포인트와 `next`는 같은 다음 행동을 표시한다.
- 마감 실패 사유(`causes`)와 같은 명세·단계·TC·명령에서 반복된 실패·오류는 작업별 `friction` 개선 후보로 한 번씩 남긴다. 반복 후보의 `from`은 실행 기록 번호다. 고치기 전 재현 실패는 제외한다. 읽을 수 없는 원장에는 마감 후보를 쓰지 않는다.
  - `--profile`을 지정한 `close`가 성공하면 현재 워크트리의 활성 작업과 대조한다. 작업 번호, 프로필과 명세의 실제 경로가 모두 일치할 때만 `active.json`과 `stop-blocks.json`을 지운다. 마감에 실패하거나 일치하지 않으면 둘 다 그대로 둔다.

상태를 정하는 법(`flow.state`). 중단 기록이 있으면 `cancelled`. 명세가 `draft`거나 풀리지 않은 `wait`가 있으면 `awaiting-approval`. 끝 판정이 아직이면, 남은 이유가 따로 평가뿐일 때 `verified`, 그 밖에는 실행이나 단계 진입이 있으면 `running`, 없으면 `ready`. 끝 판정이 나고 게시 전이면 필수 여부와 관계없이 평가를 통과했을 때 `reviewed`, 평가가 필수가 아니어서 통과 없이 게시할 수 있을 때 `review-waived`다. 게시한 뒤에는 배포 뒤 확인이 남았으면 `published`, 아니면 `confirmed`다.

이미 있던 것으로 채운 자리. 명세 승인 대기는 `spec lint`의 `draft`, 게시 전 관문은 `stats ready --before-deploy`(종료 2면 게시하지 않는다), 평가 뒤 바뀐 코드는 `review --code`와 증거 대조, 루프 밖 직접 확인의 편입은 `check`다. 새 상태 기계를 따로 두지 않았다.

막지 못하는 것. 손으로 적은 `step` 기록은 선언이다. 제대로 했는지는 산출물과 다시 돌린 결과로 본다. 기록이 없으면 통과가 아니라 미확인이다.

연습용 프로젝트를 세 모델로 돌려 본 뒤 고친 것. 처음에는 단계마다 종료를 손으로 적게 했고 마감 세 단계도 기대 단계에 넣었다. 그 결과 한 번 돌 때 `step` 호출이 스무 번 안팎이었고, `close`를 처음 부르면 자기 단계의 기록이 없어 언제나 종료 2였고, 검증·평가를 건너뜀으로 적은 끝나지 않은 작업이 「이상 없음」으로 닫혔다. 그래서 읽히는 단계는 기록에서 읽고, 마감을 단계에서 빼고, `close`가 끝 판정을 함께 보게 했다.
