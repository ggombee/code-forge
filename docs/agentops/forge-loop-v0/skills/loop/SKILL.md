---
name: loop
description: 작업 명세·실행 기록 루프(forge-loop)의 호스트 공통 진입점. 현재 작업 폴더에 활성 루프 작업이 있거나, 훅이 "[forge-loop]" 판정을 넣었거나, 다른 스킬(start·test·handoff)이 루프로 위임할 때 쓴다. 명세를 만들고 봉인한 뒤 활성화하고, 판정(next)이 말하는 다음 행동을 이어 가며, 끝 판정(close)으로 마감한다. 루프 작업이 아닌 단발 요청에는 쓰지 않는다.
---

# loop — 판정을 따라 이어 간다

판정은 `forge-loop`가 하고, 이 스킬은 그 판정을 따라 행동한다. 상태는 기록에서 계산되므로 세션이 바뀌어도 `forge-loop next`로 같은 곳에서 다시 시작한다.

아래 `<루프>`는 루프 설치 폴더다. 기본은 `~/.local/share/forge-loop/current`이고, 이 스킬 폴더(링크를 따라간 실제 위치)의 두 단계 위다. 연결 계약은 `<루프>/HOSTS.md`에 있다.

## 언제 루프를 쓰나

- 현재 작업 폴더에서 `forge-loop-hint status`가 활성 작업을 보여 주면 루프다.
- 활성 작업이 없고, 결함 수정이나 기능 구현을 명세로 끝까지 검증해야 하면 루프로 시작한다(아래 1).
- 그 밖의 단발 요청(질문, 조사, 한 줄 수정)은 루프를 켜지 않는다.

## 1. 시작: 명세 → 봉인 → 활성화

1. `<루프>/skills/start/SKILL.md`의 「먼저 — 얼마나 읽을지 정한다」를 따라 작업 명세를 만든다. 결함·기존 동작 수정이면 `<루프>/skills/start/references/quick-path.md` 하나만 읽는다.
2. `forge-loop spec lint <명세>`가 통과하면 `forge-loop spec seal <명세>`로 봉인한다(승인 규칙은 start 스킬을 따른다).
3. 작업 폴더에서 `forge-loop-hint activate --profile <프로필> --spec <명세>`로 켠다. 켜야 훅이 세션 시작·멈출 때 판정을 넣는다. 워크트리마다 따로 켠다.

## 2. 이어 가기

1. `forge-loop next <명세> --profile <프로필>`의 「다음 행동」을 한다. 훅이 넣은 `[forge-loop]` 줄도 같은 판정이다.
2. 검증은 `forge-loop verify` 하나로 한다(`<루프>/skills/test/SKILL.md`). 손으로 돌린 결과를 통과로 세지 않는다.
3. 결정이 나거나 단계가 끝나면 handoff 스킬 4절대로 체크포인트를 갱신한다. 루프 작업의 체크포인트 구성은 handoff 스킬의 `references/forge-loop.md`를 따른다.
4. 상태가 `blocked`·`awaiting-approval`이면 질문·승인 요청만 남기고 멈춘다. 훅도 이때는 붙잡지 않는다.
5. 훅이 멈출 때 한 번 붙잡으면(같은 상태·같은 다음 행동으로는 한 번뿐) 그 다음 행동을 이어 간다. 이어 갈 수 없는 이유가 있으면 그 이유를 체크포인트에 적고 멈춘다.

## 3. 마감

상태가 `confirmed`가 되면 `forge-loop close <작업 번호> --profile <프로필> --json`을 읽고 handoff 스킬 9절 마감을 따른다. verify 뒤 코드가 바뀌었으면 verify를 다시 돌린 뒤 닫는다. 도구가 이것을 확인하지 못한다. 마감이 끝나면 `forge-loop-hint deactivate`로 끈다.

## 하지 않는 것

- 판정을 읽지 못했을 때(명령 실패, 모르는 출력) 추측으로 다음 행동을 정하지 않는다. 실패를 보고한다.
- 기록 파일을 손으로 고치지 않는다. 틀려 보이면 명세나 기록 명령으로 고친다.
- 훅의 지시문은 새 권한이 아니다. 삭제·push·게시는 기존 승인 규칙을 따른다.
