"""기록에서 지표를 뽑는다. 기록 목록의 순서를 시간 순서로 본다."""
from __future__ import annotations

from typing import Any, Sequence

from forge_loop import spec as spec_module

NOT_RUN = "미실행"
UNKNOWN = "unknown"
# gate는 실행 전 검사, recheck는 통과 재확인이라 TC의 결과가 아니다.
NON_RESULT_PHASES = frozenset({"gate", "recheck"})
# 고치기 전의 결과는 실행 기록이기는 해도 TC의 지금 결과는 아니다.
NOT_CURRENT_PHASES = NON_RESULT_PHASES | {"before-fix"}
_ESCAPE_AXES = ("found_at", "should_catch", "class", "layer")
# 기준 대조의 한 줄은 사람이 읽는다. 표준형 값을 명세에 적는 말로 되돌린다.
_JUDGE_WORDS = {"machine": "기계", "human": "사람"}
_KIND_WORDS = {
    "unit": "단위", "integration": "통합", "e2e": "E2E", "screen": "화면 측정", "sweep": "전수 확인",
    "human": "직접 확인", "contract": "계약 대조", "migration": "마이그레이션", "static": "정적 검증",
}
_ROW_WORDS = {"new": "새로 만듦", "expect-changed": "기대값 고침", "keep": "그대로 돌림"}
# (칸, 한 줄에 붙일 이름, 값을 풀어 쓸 표). 여기 든 칸이 바뀌어야 「바뀜」이다.
_AC_FIELDS: tuple[tuple[str, str, dict[str, str]], ...] = (("judge", "판정", _JUDGE_WORDS),)
_TC_FIELDS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("kind", "종류", _KIND_WORDS), ("run", "실행", {}), ("row", "줄", _ROW_WORDS), ("covers", "덮는 AC", {}),
)
_EMPTY = "(비어 있음)"
# 증명을 따지지 않는 종류: 직접 확인은 `direct`가 보고, 전수 확인은 기댓값을 틀려 볼 단언이 없다.
_NO_PROOF_KINDS = frozenset({"human", "sweep"})
# 재확인 미결을 닫는 판정: 통과, 그리고 다시 돌려 보니 그 TC의 명령으로 틀리게 바꿔 볼 단언이 없었다는 기록.
RECHECK_SETTLED = ("pass", "no-target")
# 평가가 필요한데 통과가 아닐 때 끝 판정에 붙는 이유.
REVIEW_REASONS = {
    "none": "따로 평가하지 않았다",
    "fail": "따로 평가에서 고칠 것이 나왔고 다시 평가받지 않았다",
    "blocked": "따로 평가하지 못했다",
    "stale": "평가한 뒤에 기준이 바뀌었거나 실패가 나왔다. 다시 평가한다",
}
# 평가는 있었지만 그 평가 글을 지금은 볼 수 없을 때의 이유. 「기준이 바뀌었다」고 적으면 사실과 다르다.
REVIEW_EVIDENCE_LOST = "따로 평가의 증거 파일이 없어졌거나 바뀌었다. 다시 평가한다"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def as_list(value: Any) -> list[str]:
    """문자열 하나, 쉼표로 이은 문자열, 목록을 모두 문자열 목록으로 맞춘다."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    result: list[str] = []
    for item in items:
        text = _text(item)
        if text and text not in result:
            result.append(text)
    return result


def _runs(records: list[dict]) -> list[dict]:
    return [r for r in records if isinstance(r, dict) and r.get("kind") == "run"]


def _is_result_run(run: dict) -> bool:
    return _text(run.get("phase")) not in NON_RESULT_PHASES


def partition_runs(spec: dict, records: list[dict]) -> tuple[list[dict], list[dict]]:
    """이 작업의 run을 (현재 기준, 이전 기준)으로 나눈다. 다른 작업의 기록은 버린다.

    현재 기준은 명세 버전이 같고, `seal`이 적혀 있으면 지금 명세 내용의 봉인값과도 같은 기록이다.
    """
    work = _text(spec.get("work_id"))
    version = _text((spec.get("meta") or {}).get("version"))
    seal: str | None = None
    current: list[dict] = []
    stale: list[dict] = []
    for run in _runs(records):
        if _text(run.get("work")) != work:
            continue
        is_current = _text(run.get("spec")) == version
        noted = _text(run.get("seal"))
        if is_current and noted:
            # 버전 번호는 그대로 두고 내용만 바꾼 명세가 옛 결과를 물려받지 않게 한다.
            if seal is None:
                seal = spec_module.fingerprint(spec)
            is_current = noted == seal
        (current if is_current else stale).append(run)
    return current, stale


def _latest_gate(current: list[dict]) -> dict | None:
    gate_runs = [run for run in current if run.get("phase") == "gate"]
    return gate_runs[-1] if gate_runs else None


def gate_files(spec: dict, records: list[dict]) -> dict[str, str]:
    """현재 기준의 가장 최근 실행 전 검사가 읽은 파일과 그 내용의 해시. 기록이나 칸이 없으면 `{}`."""
    gate_run = _latest_gate(partition_runs(spec, records)[0])
    files = gate_run.get("files") if gate_run else None
    if not isinstance(files, dict):
        return {}
    return {str(path): str(digest) for path, digest in files.items()}


def latest_results(spec: dict, records: list[dict]) -> dict[str, dict]:
    """TC별로 현재 결과를 정하는 run. 현재 기준의 것만 보고 gate·recheck·before-fix는 뺀다.

    직접 확인하는 TC는 누가 보고 증거를 남긴 기록만 결과다. 도구가 명령을 돌린 기록(`by: tool`)은 세지 않는다.
    아무 명령이나 종료 0으로 끝내는 것으로 「직접 확인함」이 되지 않게 한다.
    """
    latest: dict[str, dict] = {}
    current, _ = partition_runs(spec, records)
    direct_ids = {_text(tc.get("id")) for tc in spec.get("tcs") or []
                  if isinstance(tc, dict) and tc.get("kind") == "human"}
    for run in current:
        if _text(run.get("phase")) in NOT_CURRENT_PHASES or not _text(run.get("outcome")):
            continue
        by_tool = _text(run.get("by")) == "tool"
        for tc_id in as_list(run.get("tc")):
            if by_tool and tc_id in direct_ids:
                continue
            latest[tc_id] = run
    return latest


def tc_status(spec: dict, records: list[dict]) -> dict[str, str]:
    status = {_text(tc.get("id")): NOT_RUN for tc in spec.get("tcs") or [] if _text(tc.get("id"))}
    for tc_id, run in latest_results(spec, records).items():
        if tc_id in status:
            status[tc_id] = _text(run.get("outcome"))
    return status


def _one_line(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _field(item: dict, key: str) -> Any:
    """견줄 값. 앞뒤 공백, 덮는 AC의 순서, 빈 줄 칸(`new`와 같다)은 표기 차이라 값에 넣지 않는다."""
    if key == "covers":
        return tuple(sorted(as_list(item.get(key))))
    if key == "row":
        return _text(item.get(key)) or "new"
    return _text(item.get(key))


def _shown(item: dict, key: str, words: dict[str, str]) -> str:
    if key == "covers":
        return ", ".join(as_list(item.get(key))) or _EMPTY
    value = _field(item, key)
    return _one_line(words.get(value, value)) or _EMPTY


def _by_id(items: Any) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and _text(item.get("id")):
            found.setdefault(_text(item.get("id")), item)
    return found


def _row_changes(before: Any, after: Any, main: str, fields: tuple[tuple[str, str, dict[str, str]], ...]) -> list[dict]:
    old, new = _by_id(before), _by_id(after)
    changes: list[dict] = []
    for item_id, was in old.items():
        now = new.get(item_id)
        if now is None:
            changes.append({"id": item_id, "change": "removed",
                            "before": _one_line(_text(was.get(main))) or _EMPTY, "after": ""})
            continue
        moved = [entry for entry in fields if _field(was, entry[0]) != _field(now, entry[0])]
        if not moved and _field(was, main) == _field(now, main):
            continue

        def line(item: dict) -> str:
            notes = ", ".join(f"{label}: {_shown(item, key, words)}" for key, label, words in moved)
            return (_one_line(_text(item.get(main))) or _EMPTY) + (f" ({notes})" if notes else "")

        changes.append({"id": item_id, "change": "changed", "before": line(was), "after": line(now)})
    for item_id, now in new.items():
        if item_id not in old:
            changes.append({"id": item_id, "change": "added", "before": "",
                            "after": _one_line(_text(now.get(main))) or _EMPTY})
    return changes


def _whole_change(name: str, before: list[str], after: list[str]) -> list[dict]:
    if before == after:
        return []
    change = "added" if not before else "removed" if not after else "changed"
    return [{"id": name, "change": change,
             "before": " / ".join(_one_line(item) for item in before),
             "after": " / ".join(_one_line(item) for item in after)}]


def _notes(value: Any) -> list[str]:
    items = [value] if isinstance(value, str) else value if isinstance(value, (list, tuple)) else []
    return [text for text in (_text(item) for item in items) if text]


def first_baseline(spec: dict, records: list[dict]) -> dict | None:
    """이 작업의 기준을 처음 본 시점의 기록. 버전이 올라가도 처음 것이 기준이라 작업 번호로만 찾는다."""
    work = _text(spec.get("work_id"))
    for record in records:
        if isinstance(record, dict) and record.get("kind") == "baseline" and _text(record.get("work")) == work:
            return record
    return None


def criteria_changes(spec: dict, records: list[dict]) -> list[dict]:
    """처음 기준과 지금 명세를 대조한다. 처음 기준의 기록이 없으면 `[]`(대조할 것이 없다)."""
    record = first_baseline(spec, records)
    criteria = record.get("criteria") if record else None
    if not isinstance(criteria, dict):
        return []
    changes = _whole_change("goal", _notes(criteria.get("goal")), _notes((spec.get("meta") or {}).get("goal")))
    changes += _row_changes(criteria.get("acs"), spec.get("acs"), "check", _AC_FIELDS)
    changes += _row_changes(criteria.get("tcs"), spec.get("tcs"), "text", _TC_FIELDS)
    for name in ("constraints", "scenarios"):
        changes += _whole_change(name, _notes(criteria.get(name)), _notes(spec.get(name)))
    return changes


def spec_reason(spec_status: str) -> str:
    return f"명세 상태가 `{spec_status}`다(`ready`여야 한다)"


def _work_reviews(spec: dict, records: list[dict]) -> list[tuple[int, dict, bool]]:
    """이 작업의 평가 기록: (기록 파일에서의 자리, 기록, 지금 기준 내용을 평가한 것인가)."""
    work = _text(spec.get("work_id"))
    seal = spec_module.fingerprint(spec)
    return [
        (index, record, _text(record.get("seal")) == seal)
        for index, record in enumerate(records)
        if isinstance(record, dict) and record.get("kind") == "review" and _text(record.get("work")) == work
    ]


def deciding_review(spec: dict, records: list[dict]) -> dict | None:
    """평가 상태를 정하는 기록: 지금 기준의 가장 최근 평가, 없으면 이전 기준의 가장 최근 평가."""
    found = _work_reviews(spec, records)
    current = [record for _, record, is_current in found if is_current]
    if current:
        return current[-1]
    return found[-1][1] if found else None


def _has_evidence(record: dict) -> bool:
    evidence = record.get("evidence")
    return bool(as_list(evidence)) if isinstance(evidence, (str, list, tuple)) else False


def evidence_bound_records(spec: dict, records: list[dict]) -> list[dict]:
    """끝 판정을 정하는 기록 가운데 증거 파일에 기대는 것: 직접 확인하는 TC마다 가장 최근의 에이전트 확인, 가장 최근 평가.

    부르는 쪽이 이 기록들의 증거 파일이 지금도 그대로인지 보고, 아닌 것의 번호를 `readiness(bad_evidence=...)`로 넘긴다.
    손으로 적은 기록(`by: manual`)은 증거가 파일이 아닐 수 있고 해시도 없어 여기 들지 않는다(보고에 손으로 적었다고 나온다).
    """
    latest = latest_results(spec, records)
    bound = [
        latest[_text(tc.get("id"))] for tc in spec.get("tcs") or []
        if isinstance(tc, dict) and tc.get("kind") == "human" and _text(tc.get("id")) in latest
    ]
    bound = [run for run in bound if _text(run.get("by")) == "agent" and run.get("outcome") in ("pass", "fail")]
    current = [record for _, record, is_current in _work_reviews(spec, records) if is_current]
    if current and current[-1].get("outcome") in ("pass", "fail"):
        bound.append(current[-1])
    return bound


def review_state(spec: dict, records: list[dict], review_from_grade: int | None = None,
                 bad_evidence: Sequence[str] = ()) -> dict:
    """작업한 쪽과 다른 문맥의 평가가 필요한지와, 지금 기준에서 그 평가가 어디까지 왔는지."""
    grade = (spec.get("meta") or {}).get("grade")
    grade_known = isinstance(grade, int) and not isinstance(grade, bool)
    # 등급을 읽을 수 없으면 필요한 것으로 본다. 모르는 것을 가벼운 쪽으로 읽지 않는다.
    required = review_from_grade is not None and (not grade_known or grade >= review_from_grade)
    found = _work_reviews(spec, records)
    current = [(index, record) for index, record, is_current in found if is_current]
    rounds = sum(1 for _, record in current if record.get("outcome") == "fail")
    decided = deciding_review(spec, records)
    if not current:
        state = "stale" if found else "none"
    else:
        at, latest = current[-1]
        outcome = _text(latest.get("outcome"))
        # 통과·지적 말고는 모두 「평가하지 못함」으로 읽는다(모르는 값을 통과 쪽으로 읽지 않는다).
        state = outcome if outcome in ("pass", "fail") else "blocked"
        if state != "blocked" and not _has_evidence(latest):
            # 평가 글이 없는 통과·지적은 주장일 뿐이다. 기록 파일을 손으로 고쳐 통과를 적어도 평가로 세지 않는다.
            state = "blocked"
        elif state != "blocked" and _text(latest.get("id")) in _ids(bad_evidence):
            state = "stale"
        elif state == "pass" and _broke_after(spec, records[at + 1:]):
            state = "stale"
    return {
        "required": required, "state": state,
        "id": (_text(decided.get("id")) or None) if decided else None, "rounds": rounds,
    }


def _ids(value: Any) -> set[str]:
    items = [value] if isinstance(value, str) else value or ()
    return {_text(item) for item in items if _text(item)}


def review_evidence_lost(spec: dict, records: list[dict], bad_evidence: Sequence[str] = ()) -> bool:
    """지금 기준의 가장 최근 평가가 평가 글이 없어졌거나 바뀌어서 세지 않는 것인가."""
    current = [record for _, record, is_current in _work_reviews(spec, records) if is_current]
    return bool(current) and _has_evidence(current[-1]) and current[-1].get("outcome") in ("pass", "fail") \
        and _text(current[-1].get("id")) in _ids(bad_evidence)


def _broke_after(spec: dict, later: list[dict]) -> bool:
    """평가가 통과한 뒤에 도구나 에이전트가 본 실패·오류가 있는가.

    고치기 전 실행은 뺀다. 그 실패는 기대한 결과이고, 고친 뒤의 상태를 말하지 않는다
    (같은 `verify` 호출이 고친 뒤 실행을 따로 돌려 그 결과로 판정한다).
    """
    work = _text(spec.get("work_id"))
    seal = spec_module.fingerprint(spec)
    return any(
        _text(run.get("work")) == work and _text(run.get("seal")) == seal
        and _text(run.get("by")) in ("tool", "agent") and run.get("outcome") in ("fail", "error")
        and run.get("phase") != "before-fix"
        for run in _runs(later)
    )


def readiness(
    spec: dict, records: list[dict], require_seal: bool = False, changed_tests: Sequence[str] = (),
    approval_from_grade: int = 0, review_from_grade: int | None = None, bad_evidence: Sequence[str] = (),
    local_binding: dict | None = None,
) -> dict:
    """이 작업을 끝났다고 말할 수 있는지와, 아니라면 그 이유. 모두 명세와 기록에서 센다.

    `changed_tests`는 가장 최근 실행 전 검사 뒤에 내용이 바뀌었거나 없어진 테스트 파일이다.
    파일을 읽는 일은 부르는 쪽이 한다(`gate_files`의 값과 지금 파일을 대조한다).
    `bad_evidence`는 `evidence_bound_records`의 기록 가운데 증거 파일이 없어졌거나 바뀐 것의 번호다(이것도 부르는 쪽이 본다).
    """
    lost = _ids(bad_evidence)
    changed = [changed_tests] if isinstance(changed_tests, str) else [str(path) for path in changed_tests]
    lint = spec_module.lint_spec(spec, require_seal=require_seal, approval_from_grade=approval_from_grade,
                                 local_binding=local_binding)
    spec_status = _text(lint.get("status")) or UNKNOWN
    tcs = [tc for tc in spec.get("tcs") or [] if isinstance(tc, dict) and _text(tc.get("id"))]
    tc_ids = [_text(tc.get("id")) for tc in tcs]
    status = tc_status(spec, records)
    latest = latest_results(spec, records)
    current, _ = partition_runs(spec, records)

    gate_run = _latest_gate(current)
    gate = "none"
    allowed: list[dict] = []
    if gate_run is not None:
        # 통과가 아닌 것은 모두 실패로 본다(오류·막힘을 통과 쪽으로 읽지 않는다).
        gate = "pass" if gate_run.get("outcome") == "pass" else "fail"
        noted = gate_run.get("allowed")
        allowed = [dict(item) for item in noted if isinstance(item, dict)] if isinstance(noted, list) else []
    # 검사가 본 파일과 지금 파일이 다르면 그 통과는 지금 파일의 통과가 아니다.
    if gate == "pass" and changed:
        gate = "stale"

    # 검사가 읽은 테스트 파일과 그 해시. 증명이 되는 기록은 이 파일들에 묶여 있어야 한다.
    noted_files = gate_run.get("files") if gate_run else None
    checked_files = {str(path): str(digest) for path, digest in noted_files.items()} \
        if isinstance(noted_files, dict) else {}

    def bound_to_tests(run: dict) -> bool:
        """그 기록이 본 테스트 파일이 지금 검사한 파일과 같은가. 파일을 적지 않은 기록은 무엇을 봤는지 알 수 없다."""
        files = run.get("files")
        return isinstance(files, dict) and bool(files) and all(
            str(path) not in changed and checked_files.get(str(path)) == str(digest)
            for path, digest in files.items())

    last_recheck: dict[str, str] = {}
    last_recheck_run: dict[str, dict] = {}
    last_post_deploy: dict[str, str] = {}
    partial: set[str] = set()
    for run in current:
        # A standalone run or post-deploy check cannot replace the skipped verification.
        if run.get("via") == "partial":
            partial.update(as_list(run.get("tc")))
        elif partial and run.get("via") == "after":
            partial.difference_update(as_list(run.get("tc")))
        target = {"recheck": last_recheck, "post-deploy": last_post_deploy}.get(_text(run.get("phase")))
        if target is None:
            continue
        for tc_id in as_list(run.get("tc")):
            target[tc_id] = _text(run.get("outcome"))
            if target is last_recheck:
                last_recheck_run[tc_id] = run

    human_ids = [_text(tc.get("id")) for tc in tcs if tc.get("kind") == "human"]
    not_passed = [tc_id for tc_id in tc_ids if tc_id not in human_ids and status[tc_id] != "pass"]
    # 직접 확인하는 TC의 통과는 `direct`가 누가 확인했는지와 함께 보인다.
    manual_pass = [
        tc_id for tc_id in tc_ids
        if tc_id not in human_ids and status[tc_id] == "pass" and _text(latest[tc_id].get("by")) != "tool"
    ]
    # 종료 0만으로는 그 TC를 확인했는지 알 수 없다. 승인된 실행 칸과 다른 명령이면 사람이 보게 한다.
    off_plan_pass = [
        tc_id for tc_id in tc_ids
        if status[tc_id] == "pass" and latest[tc_id].get("cmd_matches_spec") is False
    ]
    # 배포 뒤 확인이 한 번 통과했어도 그 뒤에 다시 돌려 통과하지 못했으면 남은 것이다.
    pending_post_deploy = [
        _text(tc.get("id")) for tc in tcs
        if "post-deploy" in as_list(tc.get("when")) and last_post_deploy.get(_text(tc.get("id"))) != "pass"
    ]

    direct: dict[str, Any] = {"checked": {}, "failed": [], "blocked": [], "missing": []}
    lost_direct: list[str] = []
    for tc_id in human_ids:
        outcome = status[tc_id]
        if outcome != NOT_RUN and _text(latest[tc_id].get("id")) in lost:
            # 확인했다는 기록은 있지만 그 증거를 지금은 볼 수 없다. 확인하지 않은 것과 같이 다룬다.
            direct["missing"].append(tc_id)
            lost_direct.append(tc_id)
        elif outcome == "pass":
            direct["checked"][tc_id] = "agent" if _text(latest[tc_id].get("by")) == "agent" else "manual"
        elif outcome == NOT_RUN:
            direct["missing"].append(tc_id)
        else:
            direct["failed" if outcome == "fail" else "blocked"].append(tc_id)

    # 고친 것을 빼면 실패하는지는 도구가 돌린 기록만 믿는다. 손으로 적은 「고치기 전 실패」는 증명이 아니다.
    # 그 실패를 본 테스트 파일이 지금 파일과 같아야 한다. 뒤에 단언을 지운 테스트가 옛 실패를 물려받지 않는다.
    failed_before = {
        tc_id for run in current
        if run.get("phase") == "before-fix" and run.get("outcome") == "fail" and _text(run.get("by")) == "tool"
        and bound_to_tests(run)
        for tc_id in as_list(run.get("tc"))
    }
    proof: dict[str, str] = {}
    for tc in tcs:
        tc_id = _text(tc.get("id"))
        if (_text(tc.get("row")) or "new") not in ("new", "expect-changed") or _text(tc.get("kind")) in _NO_PROOF_KINDS:
            continue
        if tc_id in failed_before and status[tc_id] == "pass":
            proof[tc_id] = "fail-to-pass"
        elif last_recheck.get(tc_id) == "pass" and bound_to_tests(last_recheck_run[tc_id]):
            proof[tc_id] = "rechecked"
        else:
            proof[tc_id] = "none"
    unproven = [tc_id for tc_id, value in proof.items() if value == "none" and status[tc_id] == "pass"]
    # 명세에 없는 TC의 재확인이라도 미결이면 숨기지 않는다. TC마다 가장 최근 재확인 기록이 정한다.
    # 통과와, 다시 돌려 보니 틀리게 바꿔 볼 단언이 없었다는 기록만 미결을 닫는다. 막힘·불안정으로 덮어 적어도 풀리지 않는다.
    # 고치기 전 실패가 지금의 테스트 파일로 확인된 TC는 재확인이 필요 없으므로 앞선 재확인 기록에 잡히지 않는다.
    recheck_open = [
        tc_id for tc_id in tc_ids + sorted(set(last_recheck) - set(tc_ids))
        if tc_id in last_recheck and last_recheck[tc_id] not in RECHECK_SETTLED
        and proof.get(tc_id) != "fail-to-pass"
    ]
    baseline = first_baseline(spec, records)

    reasons: list[str] = []
    if spec_status != "ready":
        reasons.append(spec_reason(spec_status))
    if gate == "none":
        reasons.append("실행 전 검사 기록이 없다")
    elif gate == "fail":
        reasons.append("가장 최근 실행 전 검사가 실패했다")
    elif gate == "stale":
        reasons.append(f"실행 전 검사 뒤에 테스트 파일이 바뀌었다: {', '.join(changed)}. 다시 검사한다")
    if not_passed:
        reasons.append(f"통과하지 않은 TC: {', '.join(not_passed)}")
    if partial:
        reasons.append(f"부분 실행한 TC는 전체 verify로 다시 확인한다: {', '.join(tc for tc in tc_ids if tc in partial)}")
    if recheck_open:
        reasons.append(f"재확인이 끝나지 않은 TC: {', '.join(recheck_open)}")
    if pending_post_deploy:
        reasons.append(f"배포 뒤 확인이 남은 TC: {', '.join(pending_post_deploy)}")
    # 직접 확인이 안 된 채로 끝내지 않는다. 사람의 마지막 확인은 선택이지만 확인 자체는 있어야 한다.
    if direct["failed"]:
        reasons.append(f"직접 확인에서 실패한 TC: {', '.join(direct['failed'])}")
    if direct["blocked"]:
        reasons.append(f"직접 확인을 하지 못한 TC: {', '.join(direct['blocked'])}")
    still_missing = [tc_id for tc_id in direct["missing"] if tc_id not in lost_direct]
    if still_missing:
        reasons.append(f"직접 확인이 남은 TC: {', '.join(still_missing)}")
    if lost_direct:
        reasons.append(f"직접 확인의 증거 파일이 없어졌거나 바뀌었다: {', '.join(lost_direct)}")
    review = review_state(spec, records, review_from_grade, bad_evidence)
    review_lost = review_evidence_lost(spec, records, bad_evidence)
    # 평가에서 고칠 것이 나오면 고치고 다시 평가받아야 끝난다. 요구하지 않는 설정이면 보고에만 보인다.
    if review["required"] and review["state"] != "pass":
        reasons.append(REVIEW_EVIDENCE_LOST if review_lost else REVIEW_REASONS[review["state"]])

    return {
        "done": not reasons,
        "spec_status": spec_status,
        "gate": gate,
        "tc": {"pass": sum(1 for value in status.values() if value == "pass"), "total": len(status)},
        "not_passed": not_passed,
        "recheck_open": recheck_open,
        "recheck_state": dict(last_recheck),
        "manual_pass": manual_pass,
        "off_plan_pass": off_plan_pass,
        "pending_post_deploy": pending_post_deploy,
        "allowed": allowed,
        "direct": direct,
        "review": review,
        "evidence_lost": {"direct": lost_direct, "review": review_lost},
        "proof": proof,
        "unproven": unproven,
        "baseline": (_text(baseline.get("id")) or None) if baseline else None,
        "criteria_changes": criteria_changes(spec, records),
        "changed_tests": changed,
        "reasons": reasons,
    }


def false_pass_candidates(records: list[dict]) -> list[dict]:
    passes_by_work: dict[str, list[dict]] = {}
    candidates: list[dict] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        kind = record.get("kind")
        work = _text(record.get("work"))
        if kind == "run":
            if work and record.get("outcome") == "pass" and _is_result_run(record):
                passes_by_work.setdefault(work, []).append(record)
        elif kind == "finding" and work and _text(record.get("should_catch")) != "none":
            # `should_catch: none`은 이 고리의 어느 단계도 잡을 수 없던 결함(같은 작업 중에 찾은 다른 원인의 기존 결함 등)이다.
            # 그 앞의 통과가 거짓이었다는 신호가 아니다.
            wanted = set(as_list(record.get("tc")))
            passed = [
                _text(run.get("id")) or "(id 없음)"
                for run in passes_by_work.get(work, [])
                if not wanted or wanted.intersection(as_list(run.get("tc")))
            ]
            if passed:
                candidates.append({
                    "work": work,
                    "finding": record.get("id"),
                    "class": _text(record.get("class")) or UNKNOWN,
                    "passed_runs": passed,
                })
    return candidates


def escapes(records: list[dict]) -> dict:
    totals: dict[str, dict[str, int]] = {axis: {} for axis in _ESCAPE_AXES}
    cross: dict[tuple[str, ...], int] = {}
    total = 0
    for record in records:
        if not isinstance(record, dict) or record.get("kind") != "finding" or record.get("dup_of"):
            continue
        total += 1
        key = tuple(_text(record.get(axis)) or UNKNOWN for axis in _ESCAPE_AXES)
        cross[key] = cross.get(key, 0) + 1
        for axis, value in zip(_ESCAPE_AXES, key):
            totals[axis][value] = totals[axis].get(value, 0) + 1
    result: dict[str, Any] = {"total": total}
    for axis in _ESCAPE_AXES:
        result["by_" + axis] = dict(sorted(totals[axis].items()))
    result["cross"] = [
        {**dict(zip(_ESCAPE_AXES, key)), "count": count}
        for key, count in sorted(cross.items(), key=lambda item: (-item[1], item[0]))
    ]
    return result


def lesson_usage(records: list[dict]) -> dict[str, dict]:
    usage: dict[str, dict] = {}
    for run in _runs(records):
        caught = run.get("phase") == "before-fix" and run.get("outcome") == "fail"
        for lesson_id in as_list(run.get("lessons")):
            entry = usage.setdefault(lesson_id, {"used": 0, "caught": 0})
            entry["used"] += 1
            if caught:
                entry["caught"] += 1
    return dict(sorted(usage.items()))


def retire_candidates(records: list[dict], min_opportunities: int = 5) -> list[str]:
    # 기록은 덧붙이기만 하므로 같은 번호의 교훈이 다시 나오면 뒤의 것이 현재 상태다.
    lessons: dict[str, dict] = {}
    first_line: dict[str, int] = {}
    for index, record in enumerate(records):
        if isinstance(record, dict) and record.get("kind") == "lesson" and _text(record.get("id")):
            lessons[_text(record.get("id"))] = record
            first_line.setdefault(_text(record.get("id")), index)
    runs = _runs(records)
    used = {lesson_id for run in runs for lesson_id in as_list(run.get("lessons"))}
    candidates: list[str] = []
    for lesson_id, lesson in lessons.items():
        if lesson.get("status") == "retired" or lesson_id in used:
            continue
        applies_to = lesson.get("applies_to")
        change = _text(applies_to.get("change")) if isinstance(applies_to, dict) else ""
        if not change:
            continue
        # 교훈이 생기기 전의 실행은 그 교훈을 쓸 기회가 아니었다. 한 작업의 TC 여러 개·재실행도 기회 1번이다.
        works = {
            _text(record.get("work"))
            for record in records[first_line[lesson_id] + 1:]
            if isinstance(record, dict) and record.get("kind") == "run" and _text(record.get("change")) == change
        }
        works.discard("")
        opportunities = len(works)
        if opportunities >= min_opportunities:
            candidates.append(lesson_id)
    return candidates


def human_minutes(records: list[dict], work: str | None = None) -> float:
    total = 0.0
    for record in records:
        if not isinstance(record, dict) or record.get("kind") != "human":
            continue
        if work is not None and _text(record.get("work")) != work:
            continue
        minutes = record.get("minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes < 0:
            continue
        total += float(minutes)
    return total


def friction_hotspots(records: list[dict], min_count: int = 2) -> list[dict]:
    notes_by_where: dict[str, list[str]] = {}
    for record in records:
        if not isinstance(record, dict) or record.get("kind") != "friction":
            continue
        where = _text(record.get("where"))
        if where:
            notes_by_where.setdefault(where, []).append(_text(record.get("note")))
    hotspots = [
        {"where": where, "count": len(notes), "notes": notes}
        for where, notes in notes_by_where.items()
        if len(notes) >= min_count
    ]
    hotspots.sort(key=lambda item: (-item["count"], item["where"]))
    return hotspots
