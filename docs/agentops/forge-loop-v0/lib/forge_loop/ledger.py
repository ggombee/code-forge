"""기록(JSONL) 쓰기·읽기. 한 줄에 한 건."""

from __future__ import annotations

import datetime
import fcntl
import hashlib
import json
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

ID_PREFIXES: Dict[str, str] = {
    "run": "R", "finding": "F", "lesson": "L", "human": "H", "publish": "P", "friction": "X", "baseline": "B",
    "review": "V", "link": "K", "step": "S",
}

REQUIRED: Dict[str, Tuple[str, ...]] = {
    "run": ("work", "spec", "outcome", "phase"),
    "finding": ("found_at", "class"),
    "lesson": ("from", "change", "status"),
    "human": ("work", "step", "minutes"),
    "publish": ("work", "view", "to"),
    "friction": ("where", "note"),
    "baseline": ("work", "spec", "seal", "criteria"),
    "review": ("work", "spec", "seal", "outcome", "reviewer", "note"),
    # 작업에 문서(핸드오프·건별 기록)와 그 작업이 만든 산출물(작업 트리·브랜치·작업 폴더)을 잇는다.
    "link": ("work", "role", "path"),
    # 단계의 계획·진입·종료·건너뜀과 이탈·복귀·대기·재개·중단. 상태는 여기서 계산하고 따로 저장하지 않는다.
    "step": ("work", "event"),
}

# 필수 칸이든 선택 칸이든, 값이 있으면 여기 적힌 것 중 하나여야 한다.
ALLOWED: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "run": {
        # `no-target`은 재확인을 다시 돌렸는데 그 TC의 명령으로 틀리게 바꿔 볼 단언이 없었다는 뜻이다. 도구만 적는다.
        "outcome": ("pass", "fail", "blocked", "flaky", "error", "no-target"),
        "phase": ("before-fix", "after-fix", "gate", "recheck", "regression", "post-deploy"),
        "by": ("tool", "agent", "manual"),
    },
    "finding": {
        "found_at": ("review", "alpha", "qa", "user", "monitor", "self"),
        "class": ("impl", "missing-criteria", "wrong-criteria", "weak-check", "env", "unknown"),
        "layer": ("ui", "api", "data", "infra", "contract", "logic"),
        "should_catch": ("spec", "gate", "test", "review", "none"),
        "handled": ("fixed-here", "new-work", "asked", "none"),
    },
    "lesson": {"status": ("draft", "stable", "retired")},
    "human": {
        "step": ("spec-approve", "review", "decision", "triage"),
        "result": ("ok", "reject"),
    },
    "publish": {},
    "friction": {},
    "baseline": {},
    "review": {"outcome": ("pass", "fail", "blocked")},
    "link": {"role": ("handoff", "record", "worktree", "branch", "workdir")},
    "step": {
        "event": ("plan", "enter", "exit", "skip", "deviate", "return", "wait", "resume", "cancel"),
        "entry": ("impl", "spec-revise", "test-only", "retro", "handoff"),
    },
}

# 처리 방법마다 뒤에 읽을 사람이 꼭 필요한 칸. 쓸 때만 본다(이미 적힌 줄은 그대로 읽는다).
_HANDLED_NEEDS: Dict[str, str] = {"new-work": "new_work", "asked": "question"}


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return not value
    return False


def _is_evidence(value: Any) -> bool:
    """증거로 읽을 수 있는 값: 비어 있지 않은 글자, 또는 그런 글자들로 된 비어 있지 않은 목록."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item.strip() for item in value)


def validate(record: dict) -> None:
    """기록 한 건이 종류별 필수 칸과 허용 값을 지키는지 본다. 어기면 `ValueError`."""
    if not isinstance(record, dict):
        raise ValueError("기록은 객체(dict)여야 한다")
    kind = record.get("kind")
    if not isinstance(kind, str) or kind not in REQUIRED:
        raise ValueError(f"kind는 {', '.join(REQUIRED)} 중 하나여야 한다(적힌 값: {kind!r})")

    missing = [name for name in REQUIRED[kind] if _is_blank(record.get(name))]
    if kind == "run" and record.get("phase") != "gate" and _is_blank(record.get("tc")):
        missing.append("tc")
    # 증거 없는 통과는 주장일 뿐이다. gate의 통과는 검사 결과 자체가 근거라 예외다.
    # `false`·`0`·`[""]`처럼 칸만 채운 값은 증거가 아니므로 없는 것으로 본다.
    evidence = record.get("evidence")
    if (kind == "run" and record.get("outcome") == "pass" and record.get("phase") != "gate"
            and not _is_evidence(evidence)):
        missing.append("evidence")
    if missing:
        raise ValueError(f"{kind} 기록에 필수 칸이 없다: {', '.join(missing)}")
    if kind == "run" and record.get("outcome") == "no-target" and (
            record.get("phase") != "recheck" or record.get("by") != "tool"):
        raise ValueError("run 기록의 outcome no-target은 도구가 남기는 재확인 기록(phase recheck, by tool)에만 쓴다")
    # 필수가 아닌 곳에서도 모양은 같다. 보기와 집계가 이 칸을 증거로 그대로 보이기 때문이다.
    if evidence is not None and not _is_evidence(evidence):
        raise ValueError(
            f"{kind} 기록의 evidence는 비어 있지 않은 글자이거나 비어 있지 않은 글자들의 목록이어야 한다(적힌 값: {evidence!r})"
        )

    for name, allowed in ALLOWED[kind].items():
        value = record.get(name)
        if value is None:
            continue
        if not isinstance(value, str) or value not in allowed:
            raise ValueError(f"{kind} 기록의 {name}은 {', '.join(allowed)} 중 하나여야 한다(적힌 값: {value!r})")

    if kind == "lesson":
        source = record["from"]
        if not isinstance(source, list) or any(not isinstance(item, str) or not item.strip() for item in source):
            raise ValueError("lesson 기록의 from은 비어 있지 않은 글자 목록이어야 한다")
    if kind == "human":
        minutes = record["minutes"]
        if (isinstance(minutes, bool) or not isinstance(minutes, (int, float))
                or not math.isfinite(minutes) or minutes < 0):
            raise ValueError(f"human 기록의 minutes는 0 이상의 수여야 한다(적힌 값: {minutes!r})")
    # 기준 대조가 이 칸을 객체로 읽는다. 목록이나 글자면 「바뀐 것 없음」으로 잘못 보인다.
    if kind == "baseline" and not isinstance(record["criteria"], dict):
        raise ValueError(f"baseline 기록의 criteria는 객체여야 한다(적힌 값: {record['criteria']!r})")
    if kind == "review":
        for name in ("reviewer", "note"):
            if not isinstance(record[name], str):
                raise ValueError(f"review 기록의 {name}은 글자여야 한다(적힌 값: {record[name]!r})")
        # 평가 글은 한 번에 여러 개일 수 있어 늘 목록으로 적는다.
        if evidence is not None and not isinstance(evidence, list):
            raise ValueError(f"review 기록의 evidence는 글자들의 목록이어야 한다(적힌 값: {evidence!r})")
        findings = record.get("findings")
        if findings is not None and (isinstance(findings, bool) or not isinstance(findings, int) or findings < 0):
            raise ValueError(f"review 기록의 findings는 0 이상의 정수여야 한다(적힌 값: {findings!r})")
    if kind == "step":
        event = record["event"]
        if event == "plan":
            stages = record.get("stages")
            if (not isinstance(stages, list) or not stages
                    or any(not isinstance(item, str) or not item.strip() for item in stages)):
                raise ValueError("step 기록의 plan에는 비어 있지 않은 글자들의 stages 목록이 있어야 한다")
            if _is_blank(record.get("entry")):
                raise ValueError("step 기록에 필수 칸이 없다: entry")
        if event in ("enter", "exit", "skip", "deviate") and _is_blank(record.get("stage")):
            raise ValueError("step 기록에 필수 칸이 없다: stage")
        # 건너뜀·이탈·대기·중단은 이유가 없으면 뒤에 읽는 사람이 정당한 예외인지 가릴 수 없다.
        if event in ("skip", "deviate", "wait", "cancel") and _is_blank(record.get("note")):
            raise ValueError("step 기록에 필수 칸이 없다: note")

    for name in ("id", "at"):
        value = record.get(name)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{name}은 비어 있지 않은 글자여야 한다(적힌 값: {value!r})")

    try:
        json.dumps(record, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"기록을 JSON으로 바꿀 수 없다: {exc}") from exc


def _check_complete(record: dict) -> None:
    """새로 쓰는 기록에만 보는 것. 기록은 지울 수 없어, 빠뜨린 칸을 나중에 채울 길이 없다. 어기면 `ValueError`."""
    if record["kind"] == "finding":
        needed = _HANDLED_NEEDS.get(record.get("handled"))
        value = record.get(needed) if needed else None
        if needed and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"finding 기록에 필수 칸이 없다: {needed}")


def _parse_lines(data: bytes, strict: bool = True) -> Tuple[List[dict], List[str]]:
    """`strict`면 `validate`를 통과하지 못한 줄도 깨진 줄로 센다."""
    records: List[dict] = []
    errors: List[str] = []
    for number, raw in enumerate(data.split(b"\n"), 1):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            errors.append(f"{number}번째 줄: JSON으로 읽을 수 없다({exc})")
            continue
        if not isinstance(record, dict):
            errors.append(f"{number}번째 줄: 객체가 아니다")
            continue
        if not isinstance(record.get("kind"), str):
            errors.append(f"{number}번째 줄: kind가 없다")
            continue
        if strict:
            try:
                validate(record)
            except ValueError as exc:
                errors.append(f"{number}번째 줄: 기록 규칙에 맞지 않는다({exc})")
                continue
        records.append(record)
    return records, errors


def _read_all(fd: int) -> bytes:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks: List[bytes] = []
    while True:
        chunk = os.read(fd, 1 << 20)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _next_id(kind: str, records: List[dict]) -> str:
    prefix = ID_PREFIXES[kind]
    pattern = re.compile(rf"^{prefix}-(\d+)$")
    highest = 0
    for record in records:
        match = pattern.match(str(record.get("id", "")))
        if match:
            highest = max(highest, int(match.group(1)))
    return f"{prefix}-{highest + 1}"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _failure_key(record: dict) -> Optional[str]:
    if (record.get("kind") != "run" or record.get("phase") == "before-fix"
            or record.get("outcome") not in ("error", "fail")):
        return None
    keys = ("spec", "seal", "phase", "tc", "outcome", "codes", "exit_code", "cmd")
    values = json.dumps([record.get(key) for key in keys], sort_keys=True)
    return hashlib.sha256(values.encode()).hexdigest()


def _repeat_candidate(run: dict, records: List[dict]) -> Optional[dict]:
    key = _failure_key(run)
    if not key:
        return None
    previous = None
    for item in reversed(records):
        if item.get("work") != run["work"]:
            continue
        if item.get("kind") == "friction" and item.get("candidate") == key:
            return None
        if not previous and item.get("id") and _failure_key(item) == key:
            previous = item["id"]
    if previous:
        return {"id": _next_id("friction", records), "at": run["at"], "kind": "friction",
                "work": run["work"], "where": "verify/" + run["phase"], "candidate": key,
                "note": f"개선 후보: {run['outcome']} 반복 ({previous}, {run['id']})",
                "from": [previous, run["id"]]}
    return None


def append(ledger_path: str, record: dict) -> dict:
    """검증하고, `id`·`at`이 없으면 채워서 덧붙이고, 저장된 dict를 돌려준다. 잘못되면 `ValueError`.

    이미 있는 `id`를 다시 쓰려 해도 `ValueError`다(다른 기록이 그 번호를 가리키기 때문이다).
    예외는 `lesson` 하나다. 교훈의 상태는 같은 `id`의 새 줄로 바꾸고 마지막 줄이 현재 상태다.
    """
    validate(record)
    _check_complete(record)
    folder = os.path.dirname(os.path.abspath(ledger_path))
    os.makedirs(folder, exist_ok=True)
    fd = os.open(ledger_path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        # 순번을 정하는 읽기와 쓰기가 한 잠금 안에 있어야 번호가 겹치지 않는다.
        fcntl.flock(fd, fcntl.LOCK_EX)
        existing = _read_all(fd)
        # 번호는 규칙에 안 맞는 줄의 것도 센다. 읽을 때 건너뛰는 줄이라도 그 번호를 다시 쓰면 가리키는 곳이 둘이 된다.
        records, _ = _parse_lines(existing, strict=False)

        if record["kind"] == "friction" and record.get("candidate"):
            for other in records:
                if (other.get("kind") == "friction" and other.get("work") == record.get("work")
                        and other.get("candidate") == record["candidate"]):
                    return other

        given_id: Optional[str] = record.get("id")
        same_id = [other for other in records if other.get("id") == given_id]
        if given_id is None:
            record_id = _next_id(record["kind"], records)
        elif same_id and not (record["kind"] == "lesson" and all(other.get("kind") == "lesson" for other in same_id)):
            raise ValueError(f"id {given_id}는 이미 기록에 있다")
        else:
            record_id = given_id

        stored: Dict[str, Any] = {"id": record_id, "at": record.get("at") or _now(), "kind": record["kind"]}
        stored.update((key, value) for key, value in record.items() if key not in stored)

        line = json.dumps(stored, ensure_ascii=False, allow_nan=False) + "\n"
        # 반복 실패와 후보를 한 잠금·한 쓰기로 남긴다. 정상 실행은 추가 기록이 없다.
        candidate = _repeat_candidate(stored, records)
        if candidate:
            line += json.dumps(candidate, ensure_ascii=False, allow_nan=False) + "\n"
        # 앞 줄이 줄바꿈 없이 끝났으면(손으로 고쳤거나 쓰다 끊김) 그 줄에 이어 붙지 않게 한다.
        if existing and not existing.endswith(b"\n"):
            line = "\n" + line
        data = line.encode("utf-8")
        try:
            if os.write(fd, data) != len(data):
                raise OSError(f"기록을 끝까지 쓰지 못했다: {ledger_path}")
            os.fsync(fd)
        except OSError:
            # 잘린 줄이 남으면 다음 읽기에서 깨진 줄이 되고 그 뒤의 줄과 붙는다. 잠금 안에서 되돌린다.
            os.ftruncate(fd, len(existing))
            raise
    finally:
        os.close(fd)
    return stored


def read_with_errors(ledger_path: str) -> Tuple[List[dict], List[str]]:
    """(기록 목록, 건너뛴 줄의 설명 목록). 파일이 없으면 둘 다 빈 목록."""
    try:
        fd = os.open(ledger_path, os.O_RDONLY)
    except FileNotFoundError:
        return [], []
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        data = _read_all(fd)
    finally:
        os.close(fd)
    return _parse_lines(data)


def read(ledger_path: str) -> List[dict]:
    """기록 목록. 파일이 없으면 `[]`. 깨진 줄은 건너뛴다(몇 줄인지는 `read_with_errors`)."""
    return read_with_errors(ledger_path)[0]
