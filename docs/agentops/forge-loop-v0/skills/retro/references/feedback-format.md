# 지적 기록 양식

검토자·사용자·검사 도구에게서 지적이 여러 건 한꺼번에 들어왔을 때 쓰는 사람용 양식이다. 한 건씩 들어오면 이 파일 없이 바로 `finding`을 적는다.

기계가 읽는 것은 기록(`finding`)이다. 이 파일은 받은 그대로를 보존하는 원문이고, 항목마다 `finding` 한 건으로 옮긴다.

## 파일

`<data_dir>/feedback/<날짜>-<출처>.md`. 받은 묶음 하나에 파일 하나.

```markdown
---
date: 2026-01-05
source: qa
work: W-20260101-delete-count
items:
  - id: 1
    screen: 할 일 목록 > 삭제 버튼
    severity: major
    expected: 삭제 뒤 건수가 1 줄어든다
    actual: 목록에서는 사라지지만 건수가 그대로다
  - id: 2
    screen: 할 일 추가 창
    severity: minor
    expected: 닫았다 다시 열면 입력란이 비어 있다
    actual: 이전에 쓴 글이 남아 있다
---

# 받은 지적 원문

(받은 글을 고치지 않고 붙인다)
```

## 칸

| 칸 | 값 | 뜻 |
|---|---|---|
| `date` | `YYYY-MM-DD` | 지적을 받은 날 |
| `source` | `user` `design` `qa` `review` `monitor` `self` | 누가 찾았나. 사용자 / 디자인 검수 / 검사 담당 / 코드·결과 검토 / 운영 중 감시 / 작업자 자신 |
| `work` | 작업 번호 | 어느 작업의 결과에 대한 지적인가. 모르면 비운다 |
| `items[].id` | 파일 안 순번 | 기록 번호(`F-n`)와 다르다. 옮긴 뒤 옆에 `F-n`을 적어 둔다 |
| `items[].screen` | 화면·위치 | 화면이 없으면 주소·파일·명령 등 결함이 보이는 자리 |
| `items[].severity` | `critical` `major` `minor` | 아래 기준 |
| `items[].expected` | 기대 | 지적한 사람이 기대한 동작. 원문 그대로 |
| `items[].actual` | 실제 | 실제로 본 동작 |

심각도 기준:

| 값 | 기준 |
|---|---|
| `critical` | 주된 흐름이 막힌다, 자료가 잘못 저장·삭제된다, 권한이 뚫린다 |
| `major` | 기능이 기준과 다르게 동작하지만 돌아갈 길이 있다 |
| `minor` | 표시·문구·간격처럼 동작에는 영향이 없다 |

`critical`은 1회여도 검토 대상이다.

## 기록(`finding`)과의 대응

| 지적 기록 | `finding` 칸 | 필수 | 옮기는 법 |
|---|---|---|---|
| `date` | `at` | 자동 | 비우면 기록 시각이 들어간다. 받은 날을 남기려면 `at`에 그날을 UTC ISO 8601로 적는다 |
| `source: user` | `found_at: user` | 필수 | 그대로 |
| `source: qa` | `found_at: qa` | 필수 | 그대로. 배포 뒤 확인 환경에서 도는 검사가 찾았으면 `alpha` |
| `source: review` | `found_at: review` | 필수 | 그대로 |
| `source: monitor` | `found_at: monitor` | 필수 | 그대로 |
| `source: self` | `found_at: self` | 필수 | 그대로 |
| `source: design` | `found_at: review` + `source: "design"` | 필수 | 허용 값에 `design`이 없다. `review`로 적고 자유 칸 `source`에 원래 값을 남긴다 |
| `work` | `work` | 선택 | 있어야 허위 통과(`stats false-pass`)가 세어진다 |
| `items[].screen` | `screen` | 선택(자유 칸) | 그대로 |
| `items[].severity` | `severity` | 선택(자유 칸) | 그대로 |
| `items[].expected` | `expected` | 선택(자유 칸) | 그대로 |
| `items[].actual` | `actual` | 선택(자유 칸) | 그대로 |
| (없음) | `class` | 필수 | 회고 1단계에서 판단해 채운다. 지적한 사람이 채우지 않는다 |
| (없음) | `should_catch` | 선택 | 회고 1단계에서 판단해 채운다. 비우면 놓침 분포에서 빠진다 |
| (없음) | `layer` | 선택 | `ui` `api` `data` `infra` `contract` `logic` 중 결함이 있던 층 |
| (없음) | `missing` | 선택(자유 칸) | 없었던 TC 유형이나 잘못 고른 종류. 반복을 세는 열쇠다 |
| (없음) | `dup_of` | 선택(자유 칸) | 같은 결함의 재오픈·중복이면 처음 것의 번호 |
| (없음) | `tracker` | 선택(자유 칸) | 추적 도구에 등록된 번호 |
| 파일 경로 | `evidence` | 선택(자유 칸) | 이 지적 파일의 경로와 항목 순번 |

옮긴 예:

```
forge-loop record --profile forge-loop.json --json '{"kind":"finding","work":"W-20260101-delete-count","found_at":"qa","class":"weak-check","should_catch":"test","layer":"ui","severity":"major","screen":"할 일 목록 > 삭제 버튼","expected":"삭제 뒤 건수가 1 줄어든다","actual":"목록에서는 사라지지만 건수가 그대로다","missing":"변경 뒤 같은 자원을 읽는 다른 곳의 갱신","evidence":".forge-loop/feedback/2026-01-05-qa.md#1"}'
```

## 지키는 것

- 받은 글을 요약하거나 고쳐 쓰지 않는다. `expected`·`actual`은 원문에서 뽑는다.
- 한 항목에 결함이 둘이면 둘로 나눈다. 한 `finding`에 갈래는 하나다.
- 지적이 결함이 아니라 새 요청이면 `finding`으로 적지 않는다. 새 작업의 요청 원본으로 넘긴다.
- 사람 이름은 적지 않는다. 출처는 역할(`source`)로만 남긴다.
