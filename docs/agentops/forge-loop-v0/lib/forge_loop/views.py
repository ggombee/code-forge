"""명세와 기록에서 만들어 내는 보기. 같은 입력이면 같은 문자열이 나온다(시각·난수 없음)."""
from __future__ import annotations

import json
from typing import Any, Optional, Sequence

from forge_loop import spec as spec_module
from forge_loop import flow, stats

_OUTCOME_LABELS = {
    "pass": "통과",
    "fail": "실패",
    "blocked": "막힘",
    "flaky": "불안정",
    "error": "오류",
    "no-target": "바꿔 볼 단언 없음",
    stats.NOT_RUN: stats.NOT_RUN,
}
# 0이어도 늘 적는 칸. 나머지 결과는 있을 때만 적는다.
_ALWAYS_COUNTED = ("pass", "fail", stats.NOT_RUN)
_EMPTY_NOTES = frozenset({"", "없음", "(없음)", "none", "-"})
_NONE_LINE = "- 없음"
_GATE_LABELS = {"pass": "통과", "fail": "실패", "none": "기록 없음", "stale": "다시 필요(검사 뒤 테스트 파일이 바뀜)"}
_OFF_PLAN = "명세의 실행 칸과 다른 명령으로 통과"
_CHANGE_NAMES = {"goal": "목표", "constraints": "제약", "scenarios": "사용자 시나리오"}
# 끝 보고는 도구를 모르는 사람이 읽는다. 명세 상태 이름 대신 무슨 일인지를 적는다.
_SPEC_STATE_WORDS = {
    "draft": "사람의 승인이 없거나, 승인한 뒤에 기준이 바뀌었다",
    "blocked": "답을 받지 못한 막는 질문이 있다",
    "invalid": "작업 명세에 고쳐야 할 오류가 있다",
}
# 따로 평가의 상태를 읽는 사람의 말로. 기록이 없을 때의 글은 평가가 필요한지에 따라 갈린다.
_REVIEW_WORDS = {
    "pass": "평가함(고칠 것 없음)",
    "fail": "고칠 것이 나옴(고친 뒤 다시 평가받아야 함)",
    "blocked": "평가하지 못함",
    "stale": "다시 평가해야 함(평가한 뒤에 기준이 바뀌었거나 실패가 나왔다)",
}


def _text(value: Any) -> str:
    return "" if value is None else " ".join(str(value).split())


def _label(outcome: str) -> str:
    return _OUTCOME_LABELS.get(outcome, outcome)


def _cell(value: Any) -> str:
    return _text(value).replace("|", "\\|") or "-"


def _evidence(run: dict) -> list[str]:
    value = run.get("evidence")
    if value is None or value == "":
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    result: list[str] = []
    for item in items:
        text = _text(item) if isinstance(item, str) else json.dumps(item, ensure_ascii=False, sort_keys=True)
        if text and text not in result:
            result.append(text)
    return result


def _survived(run: dict) -> bool:
    mutant = run.get("mutant")
    mutants = mutant if isinstance(mutant, list) else [mutant]
    if any(isinstance(m, dict) and m.get("verdict") == "survived" for m in mutants):
        return True
    return run.get("outcome") == "fail"


def _latest_rechecks(recheck_runs: list[dict]) -> list[tuple[dict, list[str]]]:
    """TC마다 가장 최근 재확인 기록만 남긴다: (기록, 그 기록이 아직 가장 최근인 TC들).

    TC가 적히지 않은 기록은 어느 TC의 뒤 기록으로도 덮이지 않으므로 그대로 둔다.
    """
    last_index: dict[str, int] = {}
    for index, run in enumerate(recheck_runs):
        for tc_id in stats.as_list(run.get("tc")):
            last_index[tc_id] = index
    latest: list[tuple[dict, list[str]]] = []
    for index, run in enumerate(recheck_runs):
        tc_ids = stats.as_list(run.get("tc"))
        still_latest = [tc_id for tc_id in tc_ids if last_index[tc_id] == index]
        if still_latest or not tc_ids:
            latest.append((run, still_latest))
    return latest


def _mutant_line(run: dict, tc_ids: list[str]) -> str:
    parts = [_text(run.get("id")) or "(id 없음)", ", ".join(tc_ids) or "(TC 없음)"]
    mutant = run.get("mutant")
    for item in mutant if isinstance(mutant, list) else [mutant]:
        if not isinstance(item, dict) or item.get("verdict") not in (None, "survived"):
            continue
        detail = []
        if item.get("line") is not None:
            detail.append(f"{_text(item.get('line'))}번째 줄")
        if item.get("original") is not None or item.get("mutated") is not None:
            detail.append(f"`{_text(item.get('original'))}` → `{_text(item.get('mutated'))}`")
        if detail:
            parts.append(" ".join(detail))
    return "- " + " · ".join(parts) + " — 기댓값을 틀려도 검사가 실패하지 않았다"


class _Digest:
    """보기들이 함께 쓰는 계산. 숫자는 모두 기록에서 센 것이다."""

    def __init__(self, spec: dict, records: list[dict], broken: int = 0, require_seal: bool = False,
                 changed_tests: Sequence[str] = (), approval_from_grade: int = 0,
                 review_from_grade: Optional[int] = None, bad_evidence: Sequence[str] = (),
                 local_binding: Optional[dict] = None) -> None:
        self.broken = broken
        self.spec = spec
        self.work = _text(spec.get("work_id")) or "(작업 번호 없음)"
        self.meta: dict = spec.get("meta") or {}
        self.version = _text(self.meta.get("version"))
        # 프로필이 어느 등급부터 따로 평가를 요구하는지. `None`이면 어느 등급에도 요구하지 않는다.
        self.review_from_grade = review_from_grade
        self.lint: dict = spec_module.lint_spec(
            spec, require_seal=require_seal, approval_from_grade=approval_from_grade, local_binding=local_binding)
        self.ready: dict = stats.readiness(
            spec, records, require_seal=require_seal, changed_tests=changed_tests,
            approval_from_grade=approval_from_grade, review_from_grade=review_from_grade,
            bad_evidence=bad_evidence, local_binding=local_binding)
        # 평가 상태를 정한 기록. 누가 평가했고 무엇을 남겼는지는 여기서 읽는다.
        self.review: dict = stats.deciding_review(spec, records) or {}
        # 기준이 바뀌어도 이 작업에서 고칠 것으로 끝난 평가는 모두 센다. 상한에 이르렀는지는 기준과 상관없다.
        self.failed_reviews = sum(
            1 for record in records
            if record.get("kind") == "review" and _text(record.get("work")) == self.work
            and record.get("outcome") == "fail")
        self.state = _text(self.lint.get("status")) or "unknown"
        self.acs: list[dict] = [ac for ac in spec.get("acs") or [] if isinstance(ac, dict)]
        self.tcs: list[dict] = [tc for tc in spec.get("tcs") or [] if isinstance(tc, dict) and _text(tc.get("id"))]
        self.status = stats.tc_status(spec, records)
        current, stale = stats.partition_runs(spec, records)
        self.stale_total = len(stale)
        self.result_runs = [r for r in current if _text(r.get("phase")) not in stats.NON_RESULT_PHASES]
        self.gate_runs = [r for r in current if r.get("phase") == "gate"]
        self.recheck_runs = [r for r in current if r.get("phase") == "recheck"]
        # 뒤에 다시 재확인해 닫힌 TC의 옛 실패는 지금 사람이 볼 것이 아니다.
        self.survivors = [(run, tc_ids) for run, tc_ids in _latest_rechecks(self.recheck_runs) if _survived(run)]

        self.latest: dict[str, dict] = stats.latest_results(spec, records)

        stale_by_tc: dict[str, list[str]] = {}
        for run in stale:
            if _text(run.get("phase")) in stats.NON_RESULT_PHASES:
                continue
            for tc_id in stats.as_list(run.get("tc")):
                label = _text(run.get("spec")) or "버전 없음"
                if label == self.version:
                    # 버전이 같은데 이전 기준으로 빠진 것은 봉인이 다른 기록이다.
                    label += " · 기준 내용이 바뀌기 전"
                stale_by_tc.setdefault(tc_id, []).append(label)
        # 현재 기준의 결과가 없는데 옛 기록만 있는 TC: 통과처럼 보이기 쉬워 따로 드러낸다.
        self.stale_only = {
            tc_id: versions
            for tc_id, versions in stale_by_tc.items()
            if self.status.get(tc_id) == stats.NOT_RUN
        }

        self.human_acs = [ac for ac in self.acs if ac.get("judge") == "human"]
        self.human_tcs = [tc for tc in self.tcs if tc.get("kind") == "human"]
        self.unverified = [
            _text(item) for item in spec.get("unverified") or [] if _text(item).lower() not in _EMPTY_NOTES
        ]
        self.open_questions = [
            q for q in spec.get("questions") or [] if isinstance(q, dict) and not _text(q.get("answer"))
        ]
        self.human_records = [
            r for r in records
            if isinstance(r, dict) and r.get("kind") == "human" and _text(r.get("work")) == _text(spec.get("work_id"))
        ]
        self.findings = [
            r for r in records
            if isinstance(r, dict) and r.get("kind") == "finding" and _text(r.get("work")) == _text(spec.get("work_id"))
        ]

    def tc_ids(self) -> list[str]:
        return [_text(tc.get("id")) for tc in self.tcs]

    def count(self, outcome: str) -> int:
        return sum(1 for value in self.status.values() if value == outcome)

    def counts_line(self) -> str:
        parts = [f"{_label(key)} {self.count(key)}" for key in _ALWAYS_COUNTED]
        others = sorted({v for v in self.status.values() if v not in _ALWAYS_COUNTED})
        parts.extend(f"{_label(key)} {self.count(key)}" for key in others)
        return f"TC {len(self.status)}개 중 " + ", ".join(parts)

    def stale_note(self, tc_id: str) -> str:
        versions = self.stale_only.get(tc_id)
        if not versions:
            return ""
        return f"이전 기준의 기록 {len(versions)}건({', '.join(sorted(set(versions)))})만 있음"

    def human_item_count(self) -> int:
        """사람이 아직 봐야 하는 것의 수. 에이전트가 증거와 함께 직접 확인한 것은 세지 않는다."""
        by_agent = {tc_id for tc_id, who in self.ready["direct"]["checked"].items() if who == "agent"}
        open_tcs = [tc for tc in self.human_tcs if _text(tc.get("id")) not in by_agent]
        seen_acs = {ac_id for tc in self.human_tcs if _text(tc.get("id")) in by_agent for ac_id in tc.get("covers") or []}
        open_acs = [ac for ac in self.human_acs if ac.get("id") not in seen_acs]
        return (len(open_acs) + len(open_tcs) + len(self.survivors)
                + len([t for t in self.tc_ids() if t in self.stale_only]) + len(self.unverified)
                + len(self.ready["manual_pass"]) + len(self.ready["off_plan_pass"]) + len(self.ready["allowed"])
                + len(self.ready["criteria_changes"]))

    def head(self, title: str) -> list[str]:
        """맨 위 제목. 다른 문서의 한 절 아래에 붙여 넣을 수 있게 `##`에서 시작한다."""
        lines = [f"## {title}: {self.work}", ""]
        if self.broken > 0:
            warning = f"> 기록 파일에 읽지 못한 줄이 {self.broken}개 있다. 아래 결과는 확정이 아니다"
            lines = [warning, ""] + lines
        return lines

    def approval(self) -> str:
        who = _text(self.meta.get("approved_by"))
        when = _text(self.meta.get("approved_at"))
        if not who:
            return "승인 없음"
        return f"{who} ({when})" if when else who

    def spec_line(self) -> str:
        return (f"{_text(self.spec.get('path')) or '(경로 없음)'} · "
                f"버전 {self.version or '(없음)'} · 상태 `{self.state}`")


def _issue_lines(items: Any) -> list[str]:
    lines = []
    for item in items or []:
        if isinstance(item, dict):
            where = _text(item.get("where"))
            lines.append(f"  - [{_text(item.get('code'))}] {_text(item.get('message'))}" + (f" ({where})" if where else ""))
        else:
            lines.append(f"  - {_text(item)}")
    return lines


def _question_line(question: dict) -> str:
    tag = "막는 질문" if question.get("blocking") else "막지 않는 질문"
    return f"- {_text(question.get('id'))} ({tag}): {_text(question.get('text'))}"


def _tc_ref(tc: dict, digest: _Digest) -> str:
    tc_id = _text(tc.get("id"))
    return f"{tc_id} ({_label(digest.status.get(tc_id, stats.NOT_RUN))}) — {_text(tc.get('text'))}"


def _names(tc_ids: list[str]) -> str:
    return ", ".join(tc_ids) or "없음"


def _allowed_lines(allowed: list[dict], indent: str = "") -> list[str]:
    return [
        f"{indent}- {_text(item.get('where')) or '(위치 없음)'} · `{_text(item.get('pattern')) or '(패턴 없음)'}`"
        f" — 사유: {_text(item.get('reason')) or '(없음)'}"
        for item in allowed
    ]


def _manual_pass_line(tc_id: str, digest: _Digest) -> str:
    run = digest.latest.get(tc_id) or {}
    evidence = ", ".join(_evidence(run)) or "없음"
    return (f"- {tc_id} ({_text(run.get('id')) or 'id 없음'}) — 도구가 실행해 남긴 기록이 아니다. "
            f"적힌 증거: {evidence}")


def _command(run: dict) -> str:
    cmd = run.get("cmd")
    if isinstance(cmd, (list, tuple)):
        cmd = " ".join(str(part) for part in cmd)
    return _text(cmd) or "적히지 않음"


def _off_plan_refs(digest: _Digest) -> list[str]:
    return [
        f"{tc_id} (명령: {_command(digest.latest.get(tc_id) or {})})" for tc_id in digest.ready["off_plan_pass"]
    ]


def _off_plan_line(tc: dict, digest: _Digest) -> str:
    tc_id = _text(tc.get("id"))
    run = digest.latest.get(tc_id) or {}
    return (f"- {_OFF_PLAN}: {tc_id} (명령: {_command(run)}) — 명세의 실행 칸: {_text(tc.get('run')) or '비어 있음'}"
            f" · 기록 {_text(run.get('id')) or 'id 없음'}")


def _direct_state(tc_id: str, digest: _Digest) -> str:
    direct = digest.ready["direct"]
    if tc_id in direct["checked"]:
        return "에이전트가 확인함" if direct["checked"][tc_id] == "agent" else "손으로 적은 확인"
    if tc_id in direct["failed"]:
        return "확인에서 실패"
    if tc_id in direct["blocked"]:
        return "확인하지 못함"
    if tc_id in digest.ready["evidence_lost"]["direct"]:
        return "증거가 없어졌거나 바뀜"
    return "아직 확인하지 않음"


def _direct_refs(digest: _Digest) -> list[str]:
    return [f"{_text(tc.get('id'))}({_direct_state(_text(tc.get('id')), digest)})" for tc in digest.human_tcs]


def _direct_line(tc: dict, digest: _Digest) -> str:
    tc_id = _text(tc.get("id"))
    run = digest.latest.get(tc_id) or {}
    line = (f"- {_tc_ref(tc, digest)} · 확인: {_direct_state(tc_id, digest)}"
            f" · 증거: {', '.join(_evidence(run)) or '없음'}")
    note = _text(run.get("note"))
    return line + (f" · 메모: {note}" if note else "")


def _change_line(change: dict) -> str:
    name = _text(change.get("id"))
    name = _CHANGE_NAMES.get(name, name)
    before, after = _text(change.get("before")), _text(change.get("after"))
    if change.get("change") == "added":
        return f"- {name}: 새로 더해짐 「{after}」"
    if change.get("change") == "removed":
        return f"- {name}: 빠짐 「{before}」"
    return f"- {name}: 「{before}」 → 「{after}」"


def _change_names(digest: _Digest) -> str:
    if digest.ready["baseline"] is None:
        return "없음(처음 기준을 적어 둔 기록이 없어 대조하지 못함)"
    names = [_text(change.get("id")) for change in digest.ready["criteria_changes"]]
    return _names([_CHANGE_NAMES.get(name, name) for name in names])


def _readiness_lines(digest: _Digest) -> list[str]:
    """`stats.readiness`의 내용을 그대로 옮긴다. 세 보기가 같은 줄을 쓴다."""
    ready = digest.ready
    if not ready["done"]:
        lines = [f"- 판정: 아직 끝나지 않았다 (이유 {len(ready['reasons'])}개)"]
        lines += [f"  - {reason}" for reason in ready["reasons"]]
    elif digest.human_item_count():
        lines = [f"- 판정: 기록으로 셀 수 있는 조건은 채웠다. 사람이 볼 것 {digest.human_item_count()}건이 남았다(확인하지 못한 것 포함)"]
    else:
        lines = ["- 판정: 끝났다. 기록으로 셀 수 있는 조건을 모두 채웠다. 사람이 볼 것도 남아 있지 않다"]
    lines += [
        f"- 명세 상태: `{ready['spec_status']}`",
        f"- 실행 전 검사: {_GATE_LABELS.get(ready['gate'], ready['gate'])}",
        f"- 재확인 미결: {_names(ready['recheck_open'])}",
        f"- 손으로 적은 통과: {_names(ready['manual_pass'])}",
        f"- {_OFF_PLAN}: {_names(_off_plan_refs(digest))}",
        f"- 배포 뒤 확인이 남은 TC: {_names(ready['pending_post_deploy'])}",
        f"- 직접 확인하는 TC: {_names(_direct_refs(digest))}",
        f"- 따로 평가: {_review_words(digest)}",
        f"- 처음 기준에서 바뀐 것: {_change_names(digest)}",
        "- 허용한 금지 패턴: " + (f"{len(ready['allowed'])}건" if ready["allowed"] else "없음"),
    ]
    return lines + _allowed_lines(ready["allowed"], "  ")


def _open_lines(digest: _Digest) -> list[str]:
    """끝났다고 말하기 전에 사람이 알아야 하는 미결. 하나라도 있으면 요약은 「없음」이라고 쓰지 않는다."""
    ready = digest.ready
    lines: list[str] = []
    if ready["spec_status"] != "ready":
        lines.append(f"- 명세가 `ready`가 아니다: `{ready['spec_status']}` (승인: {digest.approval()})")
    if ready["gate"] != "pass":
        lines.append(f"- 실행 전 검사: {_GATE_LABELS.get(ready['gate'], ready['gate'])}")
    if ready["recheck_open"]:
        lines.append(f"- 재확인 미결: {_names(ready['recheck_open'])}")
    if ready["manual_pass"]:
        lines.append(f"- 손으로 적은 통과: {_names(ready['manual_pass'])} (도구가 실행해 남긴 기록이 아니다)")
    if ready["off_plan_pass"]:
        lines.append(f"- {_OFF_PLAN}: {_names(_off_plan_refs(digest))}")
    if ready["pending_post_deploy"]:
        lines.append(f"- 배포 뒤 확인이 남은 TC: {_names(ready['pending_post_deploy'])}")
    if ready["review"]["required"] and ready["review"]["state"] != "pass":
        lines.append(f"- 따로 평가: {_review_words(digest)}")
    if ready["allowed"]:
        lines.append(f"- 허용한 금지 패턴: {len(ready['allowed'])}건")
    if ready["criteria_changes"]:
        lines.append(f"- 처음 기준에서 바뀐 것: {_change_names(digest)}")
    return lines


def _next_step(digest: _Digest) -> str:
    if digest.state == "invalid":
        errors = _issue_lines(digest.lint.get("errors"))
        return "명세 오류를 고친다" + (": " + errors[0].strip()[2:] if errors else "")
    if digest.state == "blocked":
        blocking = [q for q in digest.open_questions if q.get("blocking")]
        if blocking:
            return f"막는 질문의 답을 받는다: {_text(blocking[0].get('id'))} — {_text(blocking[0].get('text'))}"
        return "막는 질문의 답을 받는다"
    if digest.state == "draft":
        return "승인을 받는다" + (f" (명세 버전 {digest.version})" if digest.version else "")

    def first(match) -> dict | None:
        return next((tc for tc in digest.tcs if match(digest.status.get(_text(tc.get("id")), stats.NOT_RUN))), None)

    failed = first(lambda s: s == "fail")
    if failed:
        return f"실패한 TC를 고친다: {_tc_ref(failed, digest)}"
    troubled = first(lambda s: s not in ("pass", stats.NOT_RUN))
    if troubled:
        return f"결과가 확정되지 않은 TC를 다시 본다: {_tc_ref(troubled, digest)}"
    not_run = first(lambda s: s == stats.NOT_RUN)
    if not_run:
        if not_run.get("kind") == "human":
            return f"직접 확인하고 증거를 남긴다: {_tc_ref(not_run, digest)}"
        return f"실행하지 않은 TC를 돌린다: {_tc_ref(not_run, digest)}"
    # TC가 다 통과했어도 실행 전 검사·재확인·배포 뒤 확인이 남았으면 넘길 때가 아니다.
    if digest.ready["reasons"]:
        return f"끝내지 못하는 이유부터 푼다: {digest.ready['reasons'][0]}"
    remaining = digest.human_item_count()
    note = f"사람이 볼 것 {remaining}건을 보고에 남긴다. " if remaining else ""
    return note + "게시 권한이 있으면 게시하고, 게시하지 않으면 publish 생략 사유를 기록한다"


def checkpoint(spec: dict, records: list[dict], broken: int = 0, require_seal: bool = False,
               changed_tests: Sequence[str] = (), approval_from_grade: int = 0,
               review_from_grade: Optional[int] = None, bad_evidence: Sequence[str] = (),
               local_binding: Optional[dict] = None) -> str:
    d = _Digest(spec, records, broken, require_seal, changed_tests, approval_from_grade, review_from_grade,
                bad_evidence, local_binding)
    errors = d.lint.get("errors") or []
    warnings = d.lint.get("warnings") or []
    lines = d.head("인계 체크포인트") + [
        "### 명세",
        f"- 위치: {_text(spec.get('path')) or '(경로 없음)'}",
        f"- 버전: {d.version or '(없음)'}",
        f"- 상태: `{d.state}` (오류 {len(errors)}, 경고 {len(warnings)})",
    ]
    lines += _issue_lines(errors) + _issue_lines(warnings)
    lines += ["", "### 끝낼 수 있는가 (기록에서 센 것)"] + _readiness_lines(d)
    lines += ["", "### 끝난 것 (기록에서 센 수)", f"- {d.counts_line()}"]
    if d.stale_total:
        lines.append(f"- 이전 기준의 기록: {d.stale_total}건 (결과로 세지 않음)")

    lines += ["", "### 남은 TC"]
    remaining = [tc for tc in d.tcs if d.status.get(_text(tc.get("id"))) != "pass"]
    for tc in remaining:
        note = d.stale_note(_text(tc.get("id")))
        lines.append(f"- {_tc_ref(tc, d)}" + (f" ({note})" if note else ""))
    if not remaining:
        lines.append(_NONE_LINE)

    lines += ["", "### 답 없는 질문"]
    lines += [_question_line(q) for q in d.open_questions] or [_NONE_LINE]
    lines += ["", "### 확인하지 못한 것"]
    lines += [f"- {item}" for item in d.unverified] or [_NONE_LINE]
    info = flow.next_info(d.work, d.meta, d.state, d.ready, records, _next_step(d), bool(d.result_runs))
    lines += ["", "### 다음 한 단계", f"- {info['next']}"]
    return "\n".join(lines) + "\n"


def _ac_table(d: _Digest) -> list[str]:
    lines = ["| AC | 판정 | TC | 종류 | 결과 | 증거 |", "|---|---|---|---|---|---|"]

    def tc_cells(tc: dict) -> str:
        tc_id = _text(tc.get("id"))
        run = d.latest.get(tc_id)
        evidence = ", ".join(_evidence(run)) if run and d.status.get(tc_id) != stats.NOT_RUN else ""
        return (f"{_cell(tc_id)} | {_cell(tc.get('kind'))} | "
                f"{_cell(_label(d.status.get(tc_id, stats.NOT_RUN)))} | {_cell(evidence)}")

    known = {_text(ac.get("id")) for ac in d.acs}
    for ac in d.acs:
        ac_id = _text(ac.get("id"))
        head = f"| {_cell(ac_id)} | {_cell(ac.get('judge'))} | "
        covering = [tc for tc in d.tcs if ac_id in stats.as_list(tc.get("covers"))]
        for tc in covering:
            lines.append(head + tc_cells(tc) + " |")
        if not covering:
            lines.append(head + "- | - | - | - |")
    # 어느 AC에도 걸리지 않은 TC도 숨기지 않는다.
    for tc in d.tcs:
        if not known.intersection(stats.as_list(tc.get("covers"))):
            lines.append("| - | - | " + tc_cells(tc) + " |")
    return lines


def review_packet(spec: dict, records: list[dict], broken: int = 0, require_seal: bool = False,
                  changed_tests: Sequence[str] = (), approval_from_grade: int = 0,
                  review_from_grade: Optional[int] = None, bad_evidence: Sequence[str] = (),
                  local_binding: Optional[dict] = None) -> str:
    d = _Digest(spec, records, broken, require_seal, changed_tests, approval_from_grade, review_from_grade,
                bad_evidence, local_binding)
    lines = d.head("검토 묶음") + [f"- 명세: {d.spec_line()}", f"- 목표: {_text(d.meta.get('goal')) or '(없음)'}"]
    lines += _readiness_lines(d)

    lines += ["", "### ① 사람이 볼 것", "", "#### 판정이 사람인 AC"]
    lines += [f"- {_text(ac.get('id'))}: {_text(ac.get('check'))} (원문: {_text(ac.get('original')) or '없음'})"
              for ac in d.human_acs] or [_NONE_LINE]
    lines += ["", "#### 직접 확인하는 TC"]
    lines += [_direct_line(tc, d) for tc in d.human_tcs] or [_NONE_LINE]
    lines += ["", "#### 처음 기준에서 바뀐 것"]
    if d.ready["baseline"] is None:
        lines.append(f"- {_change_names(d)}")
    else:
        lines += [_change_line(change) for change in d.ready["criteria_changes"]] or [_NONE_LINE]
    lines += ["", "#### 살아남은 변이"]
    lines += [_mutant_line(run, tc_ids) for run, tc_ids in d.survivors] or [_NONE_LINE]
    lines += ["", "#### 이전 기준의 기록만 있는 TC"]
    lines += [f"- {tc_id}: {d.stale_note(tc_id)}" for tc_id in d.tc_ids() if tc_id in d.stale_only] or [_NONE_LINE]
    lines += ["", "#### 확인하지 못한 것"]
    lines += [f"- {item}" for item in d.unverified] or [_NONE_LINE]
    lines += ["", "#### 손으로 적은 통과"]
    lines += [_manual_pass_line(tc_id, d) for tc_id in d.ready["manual_pass"]] or [_NONE_LINE]
    lines += ["", "#### 다른 명령으로 통과한 TC"]
    lines += [_off_plan_line(tc, d) for tc in d.tcs if _text(tc.get("id")) in d.ready["off_plan_pass"]] or [_NONE_LINE]
    lines += ["", "#### 허용한 금지 패턴"]
    lines += _allowed_lines(d.ready["allowed"]) or [_NONE_LINE]

    lines += ["", "### ② AC별 표", ""] + _ac_table(d)

    outcomes = [_text(r.get("outcome")) for r in d.result_runs]
    passed, failed = outcomes.count("pass"), outcomes.count("fail")
    evidence = sorted({path for run in d.result_runs + d.recheck_runs + d.gate_runs for path in _evidence(run)})
    lines += [
        "", "### ③ 확인된 사실과 분석", "", "#### 확인된 사실 (기록에서 온 것)",
        f"- 현재 기준({d.version or '버전 없음'}) 실행 {len(outcomes)}건: 통과 {passed}, 실패 {failed}, "
        f"그 밖 {len(outcomes) - passed - failed}",
        f"- TC 현재 결과: {d.counts_line()}",
        f"- 실행 전 검사 기록 {len(d.gate_runs)}건, 재확인 기록 {len(d.recheck_runs)}건(살아남은 변이 {len(d.survivors)}건)",
        f"- 이전 기준의 기록: {d.stale_total}건 (결과로 세지 않음)",
        f"- 사람 확인 기록: {len(d.human_records)}건, {stats.human_minutes(d.human_records):g}분",
        "- 증거 경로:" + ("" if evidence else " 없음"),
    ]
    lines += [f"  - {path}" for path in evidence]
    grade = d.meta.get("grade")
    lines += [
        "", "#### 분석 (기록에 없는 것)",
        f"- 등급 {_text(grade) if grade is not None else '(없음)'} — 근거: {_text(d.meta.get('grade_reason')) or '(없음)'}",
        f"- 명세 검사 상태: `{d.state}` (오류 {len(d.lint.get('errors') or [])}, 경고 {len(d.lint.get('warnings') or [])})",
        "- 확인하지 못한 것:" + ("" if d.unverified else " 없음"),
    ]
    lines += [f"  - {item}" for item in d.unverified]

    lines += ["", "### ④ 기준이 바뀐 줄"]
    changed = [tc for tc in d.tcs if tc.get("row") == "expect-changed"]
    for tc in changed:
        covers = ", ".join(stats.as_list(tc.get("covers"))) or "없음"
        lines.append(f"- {_tc_ref(tc, d)} (덮는 AC: {covers})")
    if changed:
        lines.append(f"- 승인자: {d.approval()}")
    else:
        lines.append(_NONE_LINE)
    return "\n".join(lines) + "\n"


def summary(spec: dict, records: list[dict], broken: int = 0, require_seal: bool = False,
            changed_tests: Sequence[str] = (), approval_from_grade: int = 0,
            review_from_grade: Optional[int] = None, bad_evidence: Sequence[str] = (),
            local_binding: Optional[dict] = None) -> str:
    d = _Digest(spec, records, broken, require_seal, changed_tests, approval_from_grade, review_from_grade,
                bad_evidence, local_binding)
    result = f"- 결과: TC 통과 {d.count('pass')}/{len(d.status)}"
    extra = [f"{_label(key)} {d.count(key)}" for key in sorted(set(d.status.values())) if key != "pass"]
    if extra:
        result += " (" + ", ".join(extra) + ")"
    lines = d.head("요약") + [f"- 목표: {_text(d.meta.get('goal')) or '(없음)'}", result]
    if d.stale_total:
        lines.append(f"- 이전 기준의 기록: {d.stale_total}건 (결과로 세지 않음)")

    lines += _readiness_lines(d)

    lines += ["", "### 사람 확인이 남은 것"]
    human = [f"- 판정이 사람인 AC: {', '.join(_text(ac.get('id')) for ac in d.human_acs)}"] if d.human_acs else []
    if d.human_tcs:
        human.append(f"- 직접 확인하는 TC: {', '.join(_direct_refs(d))}")
    if d.survivors:
        human.append(f"- 살아남은 변이: {len(d.survivors)}건")
    stale_only = [tc_id for tc_id in d.tc_ids() if tc_id in d.stale_only]
    if stale_only:
        human.append(f"- 이전 기준의 기록만 있는 TC: {', '.join(stale_only)}")
    lines += (human + _open_lines(d)) or [_NONE_LINE]
    lines += ["", "### 미확인"]
    lines += [f"- {item}" for item in d.unverified] or [_NONE_LINE]
    return "\n".join(lines) + "\n"


def _plain_reasons(d: _Digest) -> list[str]:
    reasons: list[str] = []
    if d.broken > 0:
        reasons.append(f"기록 파일에 읽지 못한 줄이 {d.broken}개 있어 결과를 확정할 수 없다")
    spec_reason = stats.spec_reason(d.ready["spec_status"])
    for reason in d.ready["reasons"]:
        if reason == spec_reason:
            state = _SPEC_STATE_WORDS.get(d.ready["spec_status"], "상태를 알 수 없다")
            reason = f"작업 명세가 아직 준비되지 않았다: {state}"
        reasons.append(reason)
    return reasons


def _tool_result(tc: dict, d: _Digest) -> str:
    tc_id = _text(tc.get("id"))
    outcome = d.status.get(tc_id, stats.NOT_RUN)
    if outcome != "pass":
        note = d.stale_note(tc_id)
        if not note and (d.latest.get(tc_id) or {}).get("via") == "full":
            note = "이 TC의 테스트는 통과했지만 기존 테스트 전체를 돌리면 실패한다"
        return _label(outcome) + (f"({note})" if note else "")
    proof = d.ready["proof"].get(tc_id)
    if proof == "fail-to-pass":
        result = "고치기 전 실패 → 고친 뒤 통과"
    elif proof == "rechecked":
        result = "처음부터 통과 → 일부러 틀리게 바꿔 보니 테스트가 잡아냄"
    elif proof == "none" and d.ready["recheck_state"].get(tc_id) == "error":
        # 확인을 돌리지 못한 것과 돌렸는데 잡지 못한 것은 다른 일이다.
        result = "통과(틀리게 바꿔 보는 확인을 돌리지 못함)"
    elif proof == "none" and d.ready["recheck_state"].get(tc_id) == "fail":
        result = "통과(일부러 틀리게 바꿔도 테스트가 잡지 못함)"
    elif proof == "none" and tc_id in d.ready["recheck_open"]:
        # 틀리게 바꿔 보지 못한 단언이 남았을 뿐이다. 살아남은 단언을 본 것이 아니다.
        result = "통과(틀리게 바꿔 보는 확인을 끝내지 못함)"
    elif proof == "none":
        result = "통과(고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못함)"
    elif tc.get("row") == "keep":
        result = "그대로 통과"
    else:
        result = "통과"
    # 이 절의 제목은 도구가 돌렸다고 말한다. 손으로 적은 통과가 그 말에 묻히지 않게 한다.
    return result + (" — 도구가 돌린 기록이 아니다" if tc_id in d.ready["manual_pass"] else "")


def _tool_line(tc: dict, d: _Digest) -> str:
    text = _text(tc.get("text"))
    kept = "(기존 테스트)" if tc.get("row") == "keep" and "기존 테스트" not in text else ""
    return f"- {_text(tc.get('id'))} {text}{kept}: {_tool_result(tc, d)}"


def _direct_report_line(tc: dict, d: _Digest) -> str:
    tc_id = _text(tc.get("id"))
    direct = d.ready["direct"]
    run = d.latest.get(tc_id) or {}
    note = _text(run.get("note"))
    head = f"- {tc_id} {_text(tc.get('text'))}: "
    if tc_id in direct["blocked"]:
        return head + f"확인하지 못함 — {note or '(이유가 적히지 않음)'}"
    if tc_id in d.ready["evidence_lost"]["direct"]:
        return head + "증거가 없어졌거나 바뀜 (확인한 기록은 있지만 지금은 세지 않는다. 다시 확인하고 증거를 남긴다)"
    if tc_id in direct["missing"]:
        return head + "아직 확인하지 않음"
    if tc_id in direct["failed"]:
        state = "확인했더니 실패"
    else:
        state = "확인함" if direct["checked"].get(tc_id) == "agent" else "확인함(에이전트가 아니라 손으로 적은 기록)"
    return head + f"{state} (증거: {', '.join(_evidence(run)) or '없음'})" + (f" {note}" if note else "")


def _finding_line(record: dict) -> str:
    brief = next((text for text in (_text(record.get(key)) for key in ("summary", "note", "actual")) if text),
                 "(요약이 적히지 않음)")
    handled = record.get("handled")
    if handled == "fixed-here":
        how = "이 작업에서 같이 고침"
    elif handled == "new-work":
        target = _text(record.get("new_work"))
        how = (f"새 작업 {target}로 이어서 함(그 작업의 끝 보고를 따로 본다)" if target
               else "새 작업으로 이어서 함(작업 번호가 적히지 않음)")
    elif handled == "asked":
        how = f"기준이 없어 고치지 않음. 답해 주실 것: {_text(record.get('question')) or '(질문이 적히지 않음)'}"
    elif handled == "none":
        how = "처리하지 않음"
    else:
        how = "어떻게 처리했는지 적히지 않음"
    return f"- {_text(record.get('id')) or '(번호 없음)'} {brief}: {how}"


def _weak_lines(d: _Digest) -> list[str]:
    ready = d.ready
    lines = [f"- {tc_id}: 통과했지만 고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못했다"
             for tc_id in ready["unproven"]]
    lines += [f"- {ref}: {_OFF_PLAN}" for ref in _off_plan_refs(d)]
    lines += [f"- {tc_id}: 도구가 돌린 기록이 아니라 손으로 적은 통과다" for tc_id in ready["manual_pass"]]
    return lines + ["- 허용한 금지 패턴: " + line[2:] for line in _allowed_lines(ready["allowed"])]


def _asks(d: _Digest) -> list[str]:
    """사람이 답해야 하는 것. 보고 한가운데에 묻히지 않게 판정 바로 아래에 모은다."""
    lines: list[str] = []
    if d.state == "draft":
        # 막는 질문이 남은 명세는 여기 오지 않는다. 답에 따라 명세가 바뀌면 코드도 바뀌므로 그때는 질문만 보인다.
        lines.append(f"- 작업 명세를 승인해 주셔야 한다. 승인 확인 코드: #{spec_module.fingerprint(d.spec)}")
    lines += [_question_line(question) for question in d.open_questions]
    for record in d.findings:
        if record.get("handled") == "asked":
            question = _text(record.get("question")) or "(질문이 적히지 않음)"
            lines.append(f"- {_text(record.get('id')) or '(번호 없음)'}: {question}")
    return lines


def _no_review_words(d: _Digest) -> str:
    """따로 평가를 하지 않았고 필요하지도 않을 때, 왜 필요하지 않은지."""
    if d.review_from_grade is None:
        return "이 프로젝트 설정은 따로 평가를 요구하지 않는다"
    return "이 등급의 작업은 따로 평가를 요구하지 않는다"


def _review_words(d: _Digest) -> str:
    review = d.ready["review"]
    if review["state"] == "none":
        return "아직 평가하지 않음" if review["required"] else f"하지 않음({_no_review_words(d)})"
    if d.ready["evidence_lost"]["review"]:
        return "다시 평가해야 함(증거가 없어졌거나 바뀜)"
    return _REVIEW_WORDS[review["state"]]


def _review_report_lines(d: _Digest) -> list[str]:
    review = d.ready["review"]
    state = review["state"]
    if state == "none":
        return ["- 아직 평가하지 않음" if review["required"] else f"- 하지 않음 ({_no_review_words(d)})"]
    if d.ready["evidence_lost"]["review"]:
        return ["- 다시 평가해야 함 (증거가 없어졌거나 바뀜: 평가한 기록은 있지만 평가 글을 지금은 볼 수 없다)"]
    if state == "stale":
        return ["- 다시 평가해야 함 (평가한 뒤에 기준이 바뀌었거나 실패가 나왔다)"]
    note = _text(d.review.get("note"))
    if state == "blocked":
        if d.review.get("outcome") in ("pass", "fail"):
            # 평가 글 없이 결과만 적힌 기록이다. 적힌 요약을 평가의 결과처럼 보이지 않는다.
            return ["- 평가하지 못함 — 평가 글이 없는 기록이라 평가로 세지 않는다"]
        return [f"- 평가하지 못함 — {note or '(이유가 적히지 않음)'}"]
    who = _text(d.review.get("reviewer")) or "(누가 평가했는지 적히지 않음)"
    code = _text(d.review.get("code"))
    if code:
        who += f" (평가한 코드: {code[:10]})"
    papers = f"(평가 글: {', '.join(_evidence(d.review)) or '없음'})" + (f" {note}" if note else "")
    if state == "fail":
        findings = d.review.get("findings")
        counted = isinstance(findings, int) and not isinstance(findings, bool) and findings >= 1
        return [f"- 평가에서 고칠 것이 나옴 — {who}" + (f": 고칠 것 {findings}건" if counted else "") + f" {papers}"]
    lines = [f"- 평가함 — {who}: 고칠 것 없음 {papers}"]
    if review["rounds"] >= 1:
        lines.append(f"- 앞선 평가 {review['rounds']}번에서 고칠 것이 나와 고친 뒤 다시 평가받았다")
    return lines

# 문서(`test` 스킬 2절 5번)가 정한 평가 상한. 세 번 받고도 고칠 것이 남으면 더 받지 않고 끝 보고로 마친다.
_REVIEW_CAP = 3


def _review_cap_lines(d: _Digest) -> list[str]:
    """평가가 아직 통과하지 않았고 고칠 것으로 끝난 평가가 상한에 이르렀으면, 「다시 평가한다」 대신 멈출 때임을 알린다."""
    if d.ready["review"]["state"] == "pass" or d.failed_reviews < _REVIEW_CAP:
        return []
    return [f"- 고칠 것으로 끝난 평가가 {d.failed_reviews}번이다(기준이 바뀐 앞선 평가 포함). 상한 {_REVIEW_CAP}번에 "
            "이르렀으므로 더 평가받지 않고, 남은 지적을 이 보고와 함께 사람에게 넘긴다"]


def _verdict(reasons: list[str]) -> str:
    return f"아직 끝나지 않았다(이유 {len(reasons)}개)" if reasons else "끝났다"


def report(spec: dict, records: list[dict], broken: int = 0, require_seal: bool = False,
           changed_tests: Sequence[str] = (), approval_from_grade: int = 0,
           changed_files: Optional[Sequence[str]] = None, review_from_grade: Optional[int] = None,
           bad_evidence: Sequence[str] = (), until: bool = False, local_binding: Optional[dict] = None) -> str:
    """끝 보고 한 장. 도구를 모르는 사람이 읽으므로 도구 안의 낱말을 쓰지 않는다.

    `until`이 참이면 `changed_files`가 두 시점 사이에 바뀐 파일만이다(작업 폴더의 것이 섞이지 않았다).
    """
    d = _Digest(spec, records, broken, require_seal, changed_tests, approval_from_grade, review_from_grade,
                bad_evidence, local_binding)
    reasons = _plain_reasons(d)
    verdict = _verdict(reasons)
    lines = d.head("끝 보고") + [
        f"- 요청: {_text(d.meta.get('source')) or '(요청 원본이 적히지 않음)'}",
        f"- 목표: {_text(d.meta.get('goal')) or '(목표가 적히지 않음)'}",
        "", f"**판정: {verdict}**",
    ]
    lines += [f"- {reason}" for reason in reasons]
    lines += ["", "### 답해 주실 것"]
    lines += _asks(d) or [_NONE_LINE]

    lines += ["", "### 고쳐졌다고 본 기준"]
    lines += [
        f"{number}. {_text(ac.get('check')) or '(확인할 것이 적히지 않음)'} (근거: {_text(ac.get('basis')) or '없음'})"
        for number, ac in enumerate(d.acs, 1)
    ] or [_NONE_LINE]
    lines += ["", "### 확인 결과 (도구가 직접 돌린 것)"]
    lines += [_tool_line(tc, d) for tc in d.tcs if tc.get("kind") != "human"] or [_NONE_LINE]
    lines += ["", "### 에이전트가 직접 확인한 것"]
    lines += [_direct_report_line(tc, d) for tc in d.human_tcs] or [_NONE_LINE]
    lines += ["", "### 따로 평가한 것"] + _review_report_lines(d) + _review_cap_lines(d)
    lines += ["", "### 중간에 기준이 바뀐 적"]
    if d.ready["baseline"] is None:
        lines.append("- 없음 (처음 기준을 적어 둔 기록이 없어 대조하지 못했다)")
    else:
        lines += [_change_line(change) for change in d.ready["criteria_changes"]] or [_NONE_LINE]
    lines += ["", "### 같이 고친 것과 새로 연 작업"]
    lines += [_finding_line(record) for record in d.findings] or [_NONE_LINE]
    lines += ["", "### 확인이 약한 것"]
    lines += _weak_lines(d) or [_NONE_LINE]
    lines += ["", "### 확인하지 못한 것"]
    lines += [f"- {item}" for item in d.unverified] or [_NONE_LINE]
    lines += ["", "### 고친 곳"]
    if changed_files is None:
        lines.append("- 도구가 뽑지 못했다 (어느 시점과 비교할지 받지 못했거나 그 시점을 찾지 못했다)")
    else:
        files = [changed_files] if isinstance(changed_files, str) else list(changed_files)
        listed = [f"- {_text(path)}" for path in files if _text(path)]
        # 커밋하지 않은 채 이어서 한 작업이 있으면 그 파일도 같은 목록에 나온다. 읽는 사람이 이 작업의 것으로만 읽지 않게 한다.
        # 끝 시점을 받았으면 두 시점 사이의 것만이라 그 말이 맞지 않는다.
        scope = ("- (비교한 두 시점 사이에 바뀐 파일이다. 그 뒤에 바뀐 것과 커밋하지 않은 것은 나오지 않는다)" if until
                 else "- (비교한 시점 뒤에 바뀐 파일 전부다. 이어서 한 다른 작업의 파일도 함께 나온다)")
        lines += listed + [scope] if listed else [_NONE_LINE]
    return "\n".join(lines) + "\n"


def overview_data(specs: Sequence[dict], records: list[dict], broken: int = 0, require_seal: bool = False,
                  changed_tests: Sequence[Sequence[str]] = (), approval_from_grade: int = 0,
                  review_from_grade: Optional[int] = None, bad_evidence: Sequence[str] = (),
                  local_binding: Optional[dict] = None) -> dict:
    """여러 건의 끝 판정을 한데 모은다. 건마다의 판정·이유·물음은 그 명세의 끝 보고와 같은 계산에서 나온다.

    `changed_tests`는 명세와 같은 순서의 목록이다(건마다 실행 전 검사 뒤에 바뀐 테스트 파일).
    `bad_evidence`는 증거 파일이 없어졌거나 바뀐 기록의 번호다(기록 번호는 건끼리 겹치지 않아 한 목록으로 받는다).
    """
    works: list[dict] = []
    for index, spec in enumerate(specs):
        changed = changed_tests[index] if index < len(changed_tests) else ()
        d = _Digest(spec, records, broken, require_seal, changed, approval_from_grade, review_from_grade,
                    bad_evidence, local_binding)
        reasons = _plain_reasons(d)
        works.append({
            "work": d.work, "goal": _text(d.meta.get("goal")), "done": not reasons, "reasons": reasons,
            "asks": [line[2:] for line in _asks(d)],
        })
    return {"done": sum(1 for work in works if work["done"]), "total": len(works), "works": works}


def overview_text(data: dict) -> str:
    lines = [f"## 여러 건 요약: 끝난 것 {data['done']} / 전체 {data['total']}", ""]
    for work in data["works"]:
        lines.append(f"- {work['work']} — {work['goal'] or '(목표가 적히지 않음)'}: {_verdict(work['reasons'])}")
        lines += [f"  - {reason}" for reason in work["reasons"]]
    lines += ["", "### 답해 주실 것"]
    lines += [f"- {work['work']} {ask}" for work in data["works"] for ask in work["asks"]] or [_NONE_LINE]
    return "\n".join(lines) + "\n"


def overview(specs: Sequence[dict], records: list[dict], broken: int = 0, require_seal: bool = False,
             changed_tests: Sequence[Sequence[str]] = (), approval_from_grade: int = 0,
             review_from_grade: Optional[int] = None, bad_evidence: Sequence[str] = (),
             local_binding: Optional[dict] = None) -> str:
    """여러 건 요약 한 장. 끝 보고와 같이 도구 안의 낱말을 쓰지 않는다."""
    return overview_text(overview_data(
        specs, records, broken, require_seal, changed_tests, approval_from_grade, review_from_grade, bad_evidence,
        local_binding))


def flow_inputs(spec: dict, records: list[dict], broken: int = 0, require_seal: bool = False,
                changed_tests: Sequence[str] = (), approval_from_grade: int = 0,
                review_from_grade: Optional[int] = None, bad_evidence: Sequence[str] = (),
                local_binding: Optional[dict] = None) -> dict:
    """`forge-loop next`가 쓰는 재료. 체크포인트의 「다음 한 단계」와 같은 계산을 쓴다."""
    d = _Digest(spec, records, broken, require_seal, changed_tests, approval_from_grade, review_from_grade,
                bad_evidence, local_binding)
    return {"work": d.work, "meta": d.meta, "spec_status": d.state, "ready": d.ready,
            "next_step": _next_step(d), "has_runs": bool(d.result_runs)}
