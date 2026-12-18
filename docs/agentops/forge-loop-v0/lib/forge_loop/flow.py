"""작업의 흐름을 기록에서 읽는다: 문서·산출물 연결, 기대 단계, 지금 상태와 다음 행동, 끝낼 때의 대조.

여기 있는 것은 모두 보기다. 상태를 따로 저장하지 않고 명세와 기록에서 매번 계산한다.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

# 문서 연결은 마지막 것 하나가 현재 값이고, 산출물은 등록한 것 전부가 정리 대상이다.
DOC_ROLES = ("handoff", "record")
ARTIFACT_ROLES = ("worktree", "branch", "workdir")

# 진입 방식마다 기대하는 단계. `spec-revise`는 영향받는 단계만 다시 요구하므로 부르는 쪽이 단계를 준다.
# 마감(대조·요약·정리)은 단계로 세지 않는다. `close`가 그 대조이고, 자기가 끝났다는 기록을 자기가 요구할 수 없다.
ENTRY_STAGES: Dict[str, tuple] = {
    "impl": ("spec", "implement", "verify", "review", "publish"),
    "test-only": ("verify", "report"),
    "retro": ("evidence", "retro"),
    "handoff": ("handoff", "resume-check"),
}
SCREEN_STAGE = "screen-compare"

STATE_WORDS = {
    "invalid": "명세 오류",
    "blocked": "막는 질문의 답을 기다린다",
    "awaiting-approval": "사람의 승인·결정을 기다린다",
    "ready": "시작할 수 있다",
    "running": "진행 중",
    "verified": "검증은 끝났고 따로 평가가 남았다",
    "review-waived": "검증을 마쳤고 따로 평가가 필수는 아니다. 게시할 수 있다",
    "reviewed": "평가까지 끝났다. 게시할 수 있다",
    "published": "게시했다. 배포 뒤 확인이 남았다",
    "confirmed": "끝났다",
    "cancelled": "중단했다",
}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _of_work(records: Sequence[dict], work: str, kind: str) -> List[dict]:
    return [r for r in records if isinstance(r, dict) and r.get("kind") == kind and _text(r.get("work")) == work]


def links(records: Sequence[dict], work: str) -> Dict[str, Any]:
    """작업에 연결된 문서와 등록한 산출물. 문서는 역할마다 마지막 것, 산출물은 등록 순서대로 겹치지 않게."""
    found: Dict[str, Any] = {role: "" for role in DOC_ROLES}
    found.update({role: [] for role in ARTIFACT_ROLES})
    for record in _of_work(records, work, "link"):
        role, path = _text(record.get("role")), _text(record.get("path"))
        if role in DOC_ROLES:
            found[role] = path
        elif role in ARTIFACT_ROLES and path not in found[role]:
            found[role].append(path)
    return found


def expected_stages(entry: str, screen: bool = False, stages: Optional[Sequence[str]] = None) -> List[str]:
    """진입 방식의 기대 단계. 단계를 직접 주면 그것이 이긴다(명세 개정처럼 영향받는 단계만 요구할 때)."""
    if stages:
        cleaned = [_text(stage) for stage in stages if _text(stage)]
        if not cleaned:
            raise ValueError("단계 목록이 비어 있다")
        return cleaned
    if entry not in ENTRY_STAGES:
        raise ValueError(f"진입 방식 {entry!r}은 단계를 직접 줘야 한다(--stages)")
    plan = list(ENTRY_STAGES[entry])
    if screen and entry == "impl":
        plan.insert(plan.index("verify"), SCREEN_STAGE)
    return plan


def _only_review_left(ready: Dict[str, Any]) -> bool:
    """끝 판정에 남은 이유가 따로 평가뿐인가."""
    review = ready.get("review") or {}
    review_open = bool(review.get("required")) and review.get("state") != "pass"
    return review_open and not [r for r in ready.get("reasons") or [] if "평가" not in r]


def derived_stages(spec_status: str, ready: Dict[str, Any], has_runs: bool, published: bool) -> List[str]:
    """명세 검사·실행·평가·게시 기록에서 읽히는 단계. 손으로 적은 종료 기록이 없어도 끝난 것으로 센다."""
    done: List[str] = []
    if spec_status == "ready":
        done.append("spec")
    if has_runs:
        done.append("implement")
        if ready.get("done") or _only_review_left(ready):
            done.append("verify")
        if ready.get("done") and (ready.get("review") or {}).get("state") == "pass":
            done.append("review")
    if published:
        done.append("publish")
    return done


def stage_summary(records: Sequence[dict], work: str, derived: Optional[Sequence[str]] = None,
                  *, review: Optional[dict] = None) -> Dict[str, Any]:
    """기대 단계와 실제 기록의 대조. 기록이 없는 단계는 통과가 아니라 미확인이다.

    `derived`는 다른 기록에서 읽힌 단계다. 명세를 아는 호출(`derived`가 `None`이 아니다)이면 단계 계획이 없을 때
    구현 작업의 기본 단계를 기대한다.
    """
    steps = _of_work(records, work, "step")
    plans = [s for s in steps if s.get("event") == "plan"]
    plan = plans[-1] if plans else None
    expected = [_text(stage) for stage in (plan or {}).get("stages") or []]
    if plan is None and derived is not None:
        expected = list(ENTRY_STAGES["impl"])
    # 평가가 필수가 아니고 통과 기록도 없으면 끝낸 단계나 남은 단계 어느 쪽에도 넣지 않는다.
    if review and review.get("required") is False and review.get("state") != "pass":
        expected = [stage for stage in expected if stage != "review"]
    entered: List[str] = []
    done: List[str] = []
    skipped: List[dict] = []
    deviations: List[dict] = []
    waits: List[dict] = []
    cancelled: Optional[dict] = None
    for step in steps:
        event, stage = step.get("event"), _text(step.get("stage"))
        if event == "enter" and stage not in entered:
            entered.append(stage)
        elif event == "exit" and stage not in done:
            if stage == "review" and review is not None and review.get("state") != "pass":
                continue  # 단계 종료 선언은 평가 통과의 근거가 아니다.
            done.append(stage)
        elif event == "skip":
            skipped.append({"stage": stage, "note": _text(step.get("note")), "id": step.get("id")})
        elif event == "deviate":
            deviations.append({"stage": stage, "note": _text(step.get("note")), "id": step.get("id"), "returned": False})
        elif event == "return":
            for item in reversed(deviations):
                if not item["returned"] and (not stage or item["stage"] == stage):
                    item["returned"] = True
                    break
        elif event == "wait":
            waits.append({"stage": stage, "note": _text(step.get("note")), "id": step.get("id"), "open": True})
        elif event == "resume":
            for item in reversed(waits):
                if item["open"]:
                    item["open"] = False
                    break
        elif event == "cancel":
            cancelled = {"note": _text(step.get("note")), "id": step.get("id")}
    # 명세가 있는 작업에서는 생략 사유가 필수 검증을 대신하지 않는다.
    skipped_names = [item["stage"] for item in skipped
                     if derived is None or cancelled or item["stage"] == "publish"]
    for stage in derived or ():
        if stage in expected and stage not in done:
            done.append(stage)
    # 건너뜀 기록만으로는 단계를 채운 것으로 보지 않는다. 따로 세어 사람이 이유를 보게 한다.
    missing = [stage for stage in expected if stage not in done and stage not in skipped_names]
    return {
        "planned": plan is not None or derived is not None,
        "entry": _text((plan or {}).get("entry")) or ("impl" if derived is not None else ""),
        "plan_revisions": max(len(plans) - 1, 0),
        "expected": expected,
        "entered": entered,
        "done": done,
        "skipped": skipped,
        "missing": missing,
        "off_plan": [stage for stage in done if expected and stage not in expected],
        "open_deviations": [item for item in deviations if not item["returned"]],
        "deviations": deviations,
        "open_waits": [item for item in waits if item["open"]],
        "cancelled": cancelled,
    }


def state(spec_status: str, ready: Dict[str, Any], summary: Dict[str, Any], has_runs: bool, published: bool) -> str:
    """지금 상태 이름 하나. 명세 검사·끝 판정·단계 기록에서 정한다."""
    if summary["cancelled"]:
        return "cancelled"
    if spec_status == "invalid":
        return "invalid"
    if spec_status == "blocked":
        return "blocked"
    if spec_status == "draft" or summary["open_waits"]:
        return "awaiting-approval"
    if not ready.get("done"):
        # 평가만 남은 경우는 검증이 끝난 것이다. 그 밖에 이유가 있으면 아직 진행 중이다.
        if _only_review_left(ready) and has_runs:
            return "verified"
        if published and not [r for r in ready.get("reasons") or [] if "평가" not in r]:
            return "published"
        return "running" if has_runs or summary["entered"] else "ready"
    if summary["open_deviations"] or any(stage != "publish" for stage in summary["missing"]):
        return "running"
    if not published and (not summary["planned"] or "publish" in summary["missing"]):
        return "reviewed" if (ready.get("review") or {}).get("state") == "pass" else "review-waived"
    return "published" if ready.get("pending_post_deploy") else "confirmed"


def next_info(work: str, meta: Dict[str, Any], spec_status: str, ready: Dict[str, Any], records: Sequence[dict],
              next_step: str, has_runs: bool) -> Dict[str, Any]:
    """재개할 때 읽는 한 장: 상태, 기다리는 것, 기록된 차선·엔진, 문서 경로, 다음 행동."""
    published = bool(_of_work(records, work, "publish"))
    summary = stage_summary(records, work, derived_stages(spec_status, ready, has_runs, published),
                            review=ready.get("review"))
    current = state(spec_status, ready, summary, has_runs, published)
    waiting = ""
    if summary["open_waits"]:
        waiting = summary["open_waits"][-1]["note"]
    elif spec_status == "draft":
        waiting = "명세 승인"
    action = next_step
    if current == "cancelled":
        action = "중단한 작업이다. 다시 하려면 새 단계 계획을 기록한다"
    elif summary["open_waits"]:
        action = f"기다리는 결정을 받는다: {waiting}"
    elif summary["open_deviations"] and current not in ("invalid", "blocked", "awaiting-approval"):
        item = summary["open_deviations"][-1]
        action = f"벗어난 곳으로 돌아온다({item['stage'] or '단계 미상'}: {item['note']})"
    elif current == "verified":
        action = (f"{next_step} · forge-loop view review로 검토 자료를 준비한다. "
                  "구현자와 다른 검토자(사람·하위 에이전트·다른 모델)에게 맡긴다. "
                  "이전 미사용은 금지가 아니다. 계정과 전송 범위는 현재 허용 여부를 확인한다.")
    elif current == "running" and ready.get("done"):
        missing = [stage for stage in summary["missing"] if stage != "publish"]
        action = "필수 단계를 수행하고 근거를 남긴다: " + ", ".join(missing)
    elif current == "confirmed":
        action = f"forge-loop close {work}로 마감한다"
    found = links(records, work)
    return {
        "work": work,
        "state": current,
        "state_words": STATE_WORDS.get(current, current),
        "waiting": waiting,
        "lane": _text(meta.get("lane")),
        "engine": _text(meta.get("engine")),
        "handoff": found["handoff"],
        "record": found["record"],
        "next": action,
        # 끝 판정이 나기 전에는 건너뛴 단계도 남은 것으로 보인다. 건너뜀 기록이 끝나지 않은 일을 가리지 않게 한다.
        "stages": {"expected": summary["expected"], "done": summary["done"],
                   "missing": summary["missing"] if ready.get("done")
                   else [stage for stage in summary["expected"] if stage not in summary["done"]]},
    }


def next_text(info: Dict[str, Any]) -> str:
    lines = [f"작업: {info['work']}", f"상태: {info['state']} — {info['state_words']}"]
    if info["waiting"]:
        lines.append(f"기다리는 것: {info['waiting']}")
    lines.append(f"기록된 차선·엔진: {info['lane'] or '(없음)'} · {info['engine'] or '(없음)'}")
    if info["handoff"]:
        lines.append(f"핸드오프 문서: {info['handoff']}")
    if info["record"]:
        lines.append(f"건별 기록: {info['record']}")
    if info["stages"]["expected"]:
        left = info["stages"]["missing"]
        lines.append("남은 단계: " + (", ".join(left) if left else "없음"))
    lines.append(f"그다음: {info['next']}")
    return "\n".join(lines) + "\n"


def close_summary(work: str, records: Sequence[dict], verdict: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """건을 끝낼 때의 대조: 끝 판정 ↔ 기대 단계 ↔ 실제 기록 ↔ 이탈 ↔ 마찰 ↔ 정리할 산출물.

    `verdict`는 명세를 찾았을 때의 끝 판정이다(`derived`, `done`, `reasons`, `review`). 없으면 단계 기록만 대조하고 미확인으로 적는다.
    """
    summary = stage_summary(records, work, None if verdict is None else verdict.get("derived") or [],
                            review=(verdict or {}).get("review"))
    found = links(records, work)
    friction = [r for r in records if isinstance(r, dict) and r.get("kind") == "friction"
                and _text(r.get("work")) == work]
    problems: List[str] = []
    causes: List[str] = []
    if verdict is None:
        causes.append("missing-spec")
        problems.append("명세를 찾지 못해 끝 판정과 대조하지 못했다(미확인). `--spec`으로 명세를 준다")
    elif not verdict.get("done") and not summary["cancelled"]:
        causes.append("not-ready")
        reasons = [_text(reason) for reason in verdict.get("reasons") or []]
        problems.append("끝 판정이 아직이다: " + ("; ".join(reasons) or "이유 미상"))
    if not summary["planned"]:
        causes.append("missing-plan")
        problems.append("기대 단계 목록이 기록돼 있지 않다(미확인)")
    if summary["missing"]:
        causes.extend("missing:" + stage for stage in summary["missing"])
        problems.append("기록 없는 단계: " + ", ".join(summary["missing"]))
    if summary["open_deviations"]:
        causes.append("deviation")
        problems.append("돌아오지 않은 이탈: " + ", ".join(
            f"{item['stage'] or '단계 미상'}({item['note']})" for item in summary["open_deviations"]))
    if summary["open_waits"]:
        causes.append("wait")
        problems.append("풀리지 않은 대기: " + ", ".join(item["note"] for item in summary["open_waits"]))
    return {
        "work": work,
        "clean": not problems,
        "problems": problems,
        "causes": causes,
        "expected": summary["expected"],
        "done": summary["done"],
        "skipped": summary["skipped"],
        "off_plan": summary["off_plan"],
        "deviations": summary["deviations"],
        "friction": len(friction),
        "handoff": found["handoff"],
        "record": found["record"],
        "artifacts": {role: found[role] for role in ARTIFACT_ROLES},
    }


def close_text(data: Dict[str, Any]) -> str:
    lines = [f"## 끝낼 때의 대조: {data['work']}", ""]
    if data["clean"]:
        lines.append("- 판정: 이상 없음. 끝 판정이 났고, 기대한 단계가 모두 기록돼 있고, 돌아오지 않은 이탈이 없다")
    else:
        lines.append(f"- 판정: 확인할 것 {len(data['problems'])}건. 사건으로 기록하고 처리 상태를 적는다")
        lines += [f"  - {problem}" for problem in data["problems"]]
    lines.append("- 기대 단계: " + (", ".join(data["expected"]) or "(기록 없음)"))
    lines.append("- 끝낸 단계: " + (", ".join(data["done"]) or "없음"))
    if data["skipped"]:
        lines.append("- 건너뛴 단계: " + ", ".join(f"{item['stage']}({item['note']})" for item in data["skipped"]))
    if data["off_plan"]:
        lines.append("- 계획에 없던 단계: " + ", ".join(data["off_plan"]))
    lines.append(f"- 이탈 {len(data['deviations'])}건, 마찰 {data['friction']}건")
    lines += ["", "### 마감 순서", "1. 회고(`retro`): 적용할 것을 적용한다",
              "2. 핸드오프 문서에 요약 몇 줄과 완료 표시를 올린다"
              + (f" ({data['handoff']})" if data["handoff"] else ""),
              "3. 건별 기록은 지우지 않고 남긴다" + (f" ({data['record']})" if data["record"] else ""),
              "4. 아래 등록한 산출물을 승인받아 정리한다(미커밋 변경·원격에 없는 커밋이 있으면 보류)"]
    lines += ["", "### 이 작업이 등록한 산출물"]
    any_artifact = False
    for role, label in (("worktree", "작업 트리"), ("branch", "브랜치"), ("workdir", "작업 폴더")):
        for path in data["artifacts"][role]:
            lines.append(f"- {label}: {path}")
            any_artifact = True
    if not any_artifact:
        lines.append("- 없음")
    return "\n".join(lines) + "\n"
