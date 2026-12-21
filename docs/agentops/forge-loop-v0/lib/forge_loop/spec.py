"""작업 명세(Markdown) 읽기와 검사.

`parse_spec`은 글자를 dict로 바꾸기만 하고, 규칙 판정(S001~S017)은 `lint_spec`이 한다.
읽는 중에 생긴 형식 문제는 코드 `S000`으로 `errors`에 담는다.
`fingerprint`는 승인이 묶이는 내용(기준)의 봉인값을 낸다.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

Issue = Dict[str, str]
Line = Tuple[int, str]

KINDS = ("unit", "integration", "e2e", "screen", "sweep", "human", "contract", "migration", "static")
WHENS = ("impl", "pr", "post-deploy", "periodic")
ROWS = ("new", "expect-changed", "keep")
JUDGES = ("machine", "human")

_PREAMBLE = "_preamble"
_OTHER = "_other"


def _norm(text: str) -> str:
    """제목·키를 견줄 때 쓰는 꼴: 공백, 밑줄, 붙임표, 강조 기호를 빼고 소문자로."""
    return re.sub(r"[\s_\-*`]+", "", text).lower()


def _norm_value(text: str) -> str:
    """값을 견줄 때 쓰는 꼴: 공백만 빼고 소문자로(`post-deploy`의 붙임표는 남긴다)."""
    return re.sub(r"\s+", "", text).lower()


def _aliases(table: Dict[str, Iterable[str]]) -> Dict[str, Tuple[str, ...]]:
    return {field: tuple(_norm(name) for name in names) for field, names in table.items()}


_META_ALIASES = _aliases({
    "goal": ("목표", "goal"),
    "source": ("요청 원본", "source"),
    "input": ("입력", "input"),
    "grade": ("등급", "grade"),
    "grade_reason": ("등급 근거", "grade_reason"),
    "lane": ("차선", "lane"),
    "engine": ("엔진", "engine"),
    "version": ("명세 버전", "version"),
    "approval": ("승인", "approval"),
})

_SECTION_ALIASES = _aliases({
    "acs": ("인수 조건", "ac", "acceptance", "acceptance criteria"),
    "tcs": ("테스트 케이스", "tc", "test cases"),
    "questions": ("질문", "questions"),
    "constraints": ("제약", "constraints"),
    "unverified": ("확인하지 못한 것", "unverified"),
    "phases": ("단계와 인계 지점", "phases"),
    "scenarios": ("사용자 시나리오", "시나리오", "scenarios", "user scenarios"),
})

_AC_COLUMNS = _aliases({
    "id": ("ID",),
    "original": ("원문", "original"),
    "check": ("확인할 것", "check"),
    "basis": ("근거", "basis"),
    "judge": ("판정", "judge"),
})

_TC_COLUMNS = _aliases({
    "id": ("ID",),
    "covers": ("덮는 AC", "covers", "ac"),
    "text": ("내용", "text"),
    "type": ("유형", "type"),
    "kind": ("종류", "kind"),
    "run": ("실행", "run"),
    "when": ("언제", "when"),
    "row": ("줄", "row"),
    "domain": ("분야", "domain"),
})

_QUESTION_COLUMNS = _aliases({
    "id": ("ID",),
    "blocking": ("막는가", "blocking"),
    "text": ("질문", "question", "text"),
    "answer": ("답", "answer"),
    "answered_by": ("답한 사람", "answered_by"),
})

_SECTION_LABELS = {"acs": "인수 조건", "tcs": "테스트 케이스", "questions": "질문"}

_JUDGE_VALUES = {"기계": "machine", "사람": "human", "machine": "machine", "human": "human"}
_KIND_VALUES = {
    "단위": "unit", "통합": "integration", "e2e": "e2e", "화면측정": "screen", "전수확인": "sweep",
    "사람확인": "human", "계약대조": "contract", "마이그레이션": "migration", "정적검증": "static",
}
_KIND_VALUES.update({kind: kind for kind in KINDS})
_WHEN_VALUES = {"구현": "impl", "pr": "pr", "배포뒤": "post-deploy", "주기": "periodic"}
_WHEN_VALUES.update({when: when for when in WHENS})
_ROW_VALUES = {"새로만듦": "new", "기대값고침": "expect-changed", "그대로돌림": "keep"}
_ROW_VALUES.update({row: row for row in ROWS})

# 모르는 값·빈칸은 「막는다」로 읽는다. 막지 않는다고 분명히 적은 것만 풀어 준다.
_NOT_BLOCKING = {"아니오", "아니요", "아님", "안막음", "안막는다", "n", "no", "false", "x", "0"}

_EMPTY_CELLS = {"-", "—", "–"}
_NO_ANSWER = {"", "대기", "미정", "tbd", "?"}
_NO_APPROVAL_PREFIXES = ("대기", "미승인", "없음", "pending", "tbd")
_NO_ITEM = {"없음", "해당없음", "none", "n/a"}
_NO_BASIS_PREFIXES = ("없음", "none", "n/a", "미정", "모름", "?")

# 실행 도구가 없다고 적는 약속된 글. 뒤에 「(Q7)」 같은 덧붙임이 와도 같은 뜻이다.
_NOT_READY_RUN_PREFIXES = ("준비안됨", "notready")
_NO_RUN_NEEDED_KINDS = ("human", "sweep")

# S012는 글자로만 찾는다. 명세 양식에 전용 칸이 없기 때문이다.
_SCENARIO_WORDS = ("시나리오", "scenario")
_FAILURE_WORDS = ("실패", "오류", "에러", "fail", "error")

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")
_META_RE = re.compile(r"^\s*[-*+]\s+([^:：]+?)\s*[:：]\s*(.*)$")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")
_SEPARATOR_CELL_RE = re.compile(r":?-+:?")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_GRADE_RE = re.compile(r"^(\d+)(?:\s*[(（].*[)）])?$")
_SEAL_VALUE_RE = re.compile(r"[0-9a-fA-F]{12}")
# 작업 번호는 기록·산출물의 파일 이름이 된다. 경로 구분자나 `..`으로 밖을 가리키지 못하게 한다.
_WORK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_CODE_SPAN_RE = re.compile(r"^`([^`]*)`")
_LIST_SPLIT_RE = re.compile(r"[,，、·]")
_ID_SPLIT_RE = re.compile(r"[,，、\s]+")
_PLACEHOLDER_RE = re.compile(r"<[^<>]*>")
_PAREN_ONLY_RE = re.compile(r"^[(（][^()（）]*[)）]$")


def _issue(code: str, message: str, where: str) -> Issue:
    return {"code": code, "message": message, "where": where}


def _push(items: List[Issue], item: Issue) -> None:
    if item not in items:
        items.append(item)


def _empty_spec() -> Dict[str, Any]:
    return {
        "work_id": "",
        "meta": {"goal": "", "source": "", "input": "", "grade": None, "grade_reason": "",
                 "lane": "", "engine": "", "version": "", "approved_by": "", "approved_at": "",
                 "approved_seal": ""},
        "acs": [], "tcs": [], "questions": [],
        "constraints": [], "unverified": [], "phases": [], "scenarios": [],
        "errors": [], "warnings": [],
    }


# ---------------------------------------------------------------- 읽기


def _visible_lines(text: str, errors: List[Issue]) -> List[Line]:
    """코드 블록 밖의 줄만 돌려준다. 코드 블록 안의 표·제목은 명세가 아니다."""
    visible: List[Line] = []
    fence: Optional[Tuple[str, int, int]] = None
    for number, raw in enumerate(text.splitlines(), 1):
        match = _FENCE_RE.match(raw)
        if fence is None:
            if match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
                fence = (match.group(1)[0], len(match.group(1)), number)
            else:
                visible.append((number, raw))
        elif (match and match.group(1)[0] == fence[0] and len(match.group(1)) >= fence[1]
              and not match.group(2).strip()):
            fence = None
    if fence is not None:
        errors.append(_issue("S000", f"{fence[2]}번째 줄에서 연 코드 블록이 닫히지 않아 그 뒤를 읽지 못했다",
                             f"L{fence[2]}"))
    return visible


def _heading(line: str) -> Optional[Tuple[int, str]]:
    match = _HEADING_RE.match(line)
    if not match:
        return None
    title = re.sub(r"\s+#+\s*$", "", (match.group(2) or "").strip())
    return len(match.group(1)), title.strip()


def _candidates(title: str) -> List[str]:
    """제목 하나에서 견줄 후보를 뽑는다: 전체, 괄호 앞, 괄호 안, 줄표·쌍점 앞."""
    text = title.strip()
    head = re.split(r"[(（]", text, maxsplit=1)[0]
    parts = [text, head, re.split(r"\s[—–-]\s|[:：]", head, maxsplit=1)[0]]
    parts.extend(re.findall(r"[(（]([^()（）]*)[)）]", text))
    return [norm for norm in (_norm(part) for part in parts) if norm]


def _match_alias(title: str, aliases: Dict[str, Tuple[str, ...]], prefix: bool) -> Optional[str]:
    """같은 이름을 먼저, 없으면 가장 길게 앞이 맞는 한국어 이름을 고른다.

    영어 이름은 똑같을 때만 받는다(`ac`가 다른 낱말의 앞부분과 맞는 일을 막는다).
    """
    best: Optional[str] = None
    best_score = (0, 0)
    for candidate in _candidates(title):
        for field, names in aliases.items():
            for name in names:
                if candidate == name:
                    score = (2, len(name))
                elif prefix and not name.isascii() and candidate.startswith(name):
                    score = (1, len(name))
                else:
                    continue
                if score > best_score:
                    best, best_score = field, score
    return best


def _split_raw(line: str) -> List[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return _CELL_SPLIT_RE.split(body)


def _clean_cell(raw: str) -> str:
    cell = raw.strip().replace("\\|", "|")
    if len(cell) >= 2 and cell[0] == "`" and cell[-1] == "`" and "`" not in cell[1:-1]:
        cell = cell[1:-1].strip()
    return "" if cell in _EMPTY_CELLS else cell


def _is_separator(line: str) -> bool:
    cells = [cell.strip() for cell in _split_raw(line)]
    return bool(cells) and all(_SEPARATOR_CELL_RE.fullmatch(cell) for cell in cells)


def _table_blocks(lines: List[Line]) -> List[List[Line]]:
    blocks: List[List[Line]] = []
    current: List[Line] = []
    for number, line in lines:
        if line.lstrip().startswith("|"):
            current.append((number, line))
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _table_rows(lines: List[Line], aliases: Dict[str, Tuple[str, ...]], label: str,
                errors: List[Issue]) -> List[Dict[str, str]]:
    """표를 머리글 이름으로 읽는다. 칸 순서가 바뀌거나 선택 칸이 없어도 된다."""
    rows: List[Dict[str, str]] = []
    for block in _table_blocks(lines):
        header_no, header_line = block[0]
        header = _split_raw(header_line)
        columns: Dict[str, int] = {}
        for index, title in enumerate(header):
            field = _match_alias(title, aliases, prefix=True)
            if field is not None and field not in columns:
                columns[field] = index
        body = block[1:]
        if body and _is_separator(body[0][1]):
            body = body[1:]
        else:
            errors.append(_issue("S000", f"{label} 표의 머리글 아래에 구분선(|---|)이 없다", f"L{header_no}"))
        if "id" not in columns:
            errors.append(_issue("S000", f"{label} 표에 ID 칸이 없어 읽지 못했다", f"L{header_no}"))
            continue
        for number, line in body:
            cells = [_clean_cell(cell) for cell in _split_raw(line)]
            if not any(cells):
                continue
            if len(cells) > len(header):
                errors.append(_issue(
                    "S000", f"{label} 표의 {number}번째 줄은 칸 수가 머리글보다 많다. 칸 안의 |는 \\|로 적는다",
                    f"L{number}"))
            row = {field: (cells[index] if index < len(cells) else "") for field, index in columns.items()}
            if not row["id"]:
                errors.append(_issue("S000", f"{label} 표의 {number}번째 줄에 ID가 없어 건너뛰었다", f"L{number}"))
                continue
            rows.append(row)
    return rows


def _list_items(lines: List[Line]) -> List[str]:
    items: List[str] = []
    open_item = False
    for _, line in lines:
        match = _BULLET_RE.match(line)
        if match:
            items.append(match.group(1).strip())
            open_item = True
        elif open_item and line.strip() and not line.lstrip().startswith("|"):
            items[-1] = f"{items[-1]} {line.strip()}"
        else:
            open_item = False
    # 「없음」과 괄호뿐인 줄(양식의 안내 글)은 내용이 아니다.
    return [item for item in items
            if item and _norm_value(item) not in _NO_ITEM and item not in _EMPTY_CELLS
            and not _PAREN_ONLY_RE.match(item)]


def _split_approval(value: str) -> Tuple[str, str, str]:
    """승인 칸을 (이름, 날짜, 봉인값)으로 나눈다. 이름이 없으면 승인으로 보지 않는다."""
    text = value.strip()
    lowered = text.lower()
    if not text or text in _EMPTY_CELLS or lowered.startswith(_NO_APPROVAL_PREFIXES) or _PLACEHOLDER_RE.search(text):
        return "", "", ""
    seal = ""
    words = text.split()
    if words[-1].startswith("#"):
        # 봉인처럼 적었으면 꼴이 틀려도 봉인으로 읽는다. 이름에 섞어 넣으면 틀린 봉인이 봉인 없는 승인으로 통과한다.
        written = words[-1][1:]
        if _SEAL_VALUE_RE.fullmatch(written):
            seal = written.lower()
        else:
            # `#`만 적은 것도 빈 값(봉인 없음)으로 떨어지지 않게 `#`을 남긴다.
            seal = written or "#"
        text = " ".join(words[:-1])
    approved_at = ""
    match = _DATE_RE.search(text)
    if match:
        try:
            datetime.date.fromisoformat(match.group(0))
            approved_at = match.group(0)
        except ValueError:
            approved_at = ""
        text = text[:match.start()] + " " + text[match.end():]
    name = re.sub(r"\s+", " ", text).strip(" \t·,/()（）|:-")
    if not name:
        return "", "", ""
    return name, approved_at, seal


def _parse_grade(value: str) -> Optional[int]:
    match = _GRADE_RE.match(value.strip())
    return int(match.group(1)) if match else None


def _to_when(value: str) -> List[str]:
    result: List[str] = []
    for part in _LIST_SPLIT_RE.split(value):
        key = _norm_value(part)
        if not key:
            continue
        when = _WHEN_VALUES.get(key, part.strip().lower())
        if when not in result:
            result.append(when)
    return result


def _to_blocking(value: str) -> bool:
    return _norm_value(value) not in _NOT_BLOCKING


def _to_answer(value: str) -> str:
    return "" if _norm_value(value) in _NO_ANSWER else value


def _read_meta(lines: List[Line], meta: Dict[str, Any], errors: List[Issue]) -> None:
    seen: set = set()
    for number, line in lines:
        match = _META_RE.match(line)
        if not match:
            continue
        key = _match_alias(match.group(1), _META_ALIASES, prefix=False)
        if key is None:
            continue
        if key in seen:
            errors.append(_issue("S000", f"머리말에 「{match.group(1).strip()}」 줄이 두 번 있다. 처음 것만 읽었다",
                                 f"L{number}"))
            continue
        seen.add(key)
        value = match.group(2).strip()
        if key == "approval":
            meta["approved_by"], meta["approved_at"], meta["approved_seal"] = _split_approval(value)
        elif key == "grade":
            meta["grade"] = _parse_grade(value)
        else:
            meta[key] = value


def _unknown_value_warnings(tcs: List[Dict[str, Any]]) -> List[Issue]:
    warnings: List[Issue] = []
    for tc in tcs:
        where = str(tc.get("id", ""))
        kind = tc.get("kind") or ""
        if kind and kind not in KINDS:
            warnings.append(_issue("S013", f"{where}: 모르는 종류 값이다(「{kind}」)", where))
        for when in tc.get("when") or []:
            if when not in WHENS:
                warnings.append(_issue("S013", f"{where}: 모르는 언제 값이다(「{when}」)", where))
    return warnings


def _parse_into(spec: Dict[str, Any], text: str) -> None:
    errors: List[Issue] = spec["errors"]
    sections: Dict[str, List[Line]] = {}
    current = _PREAMBLE
    seen_h1 = False
    for number, line in _visible_lines(text, errors):
        heading = _heading(line)
        if heading is None:
            sections.setdefault(current, []).append((number, line))
            continue
        level, title = heading
        if level == 1:
            if not seen_h1:
                seen_h1 = True
                # 백틱으로 감싼 번호는 통째로 읽는다. 첫 낱말만 떼면 `W 1`이 `W`로 줄어 검사를 지나간다.
                span = _CODE_SPAN_RE.match(title)
                words = title.split()
                spec["work_id"] = span.group(1).strip() if span else (words[0].strip("`") if words else "")
                if current == _PREAMBLE:
                    continue
            current = _OTHER
        elif level == 2:
            current = _match_alias(title, _SECTION_ALIASES, prefix=True) or _OTHER
        # 빈 줄을 끼워 같은 절이 다시 나와도 앞의 표·항목과 이어 붙지 않게 한다.
        sections.setdefault(current, []).append((number, ""))

    _read_meta(sections.get(_PREAMBLE, []), spec["meta"], errors)

    for row in _table_rows(sections.get("acs", []), _AC_COLUMNS, _SECTION_LABELS["acs"], errors):
        judge = row.get("judge", "")
        spec["acs"].append({
            "id": row["id"],
            "original": row.get("original", ""),
            "check": row.get("check", ""),
            "basis": row.get("basis", ""),
            "judge": _JUDGE_VALUES.get(_norm_value(judge), judge.strip().lower()),
        })

    for row in _table_rows(sections.get("tcs", []), _TC_COLUMNS, _SECTION_LABELS["tcs"], errors):
        kind = row.get("kind", "")
        line_kind = row.get("row", "")
        spec["tcs"].append({
            "id": row["id"],
            "covers": [part for part in _ID_SPLIT_RE.split(row.get("covers", "")) if part],
            "text": row.get("text", ""),
            "type": row.get("type", ""),
            "kind": _KIND_VALUES.get(_norm_value(kind), kind.strip().lower()),
            "run": row.get("run", ""),
            "when": _to_when(row.get("when", "")),
            "row": _ROW_VALUES.get(_norm_value(line_kind), line_kind.strip().lower()) if line_kind else "new",
            "domain": row.get("domain", "").strip().lower(),
        })

    for row in _table_rows(sections.get("questions", []), _QUESTION_COLUMNS, _SECTION_LABELS["questions"], errors):
        spec["questions"].append({
            "id": row["id"],
            "blocking": _to_blocking(row.get("blocking", "")),
            "text": row.get("text", ""),
            "answer": _to_answer(row.get("answer", "")),
            "answered_by": row.get("answered_by", ""),
        })

    for name in ("constraints", "unverified", "phases", "scenarios"):
        spec[name] = _list_items(sections.get(name, []))

    spec["warnings"].extend(_unknown_value_warnings(spec["tcs"]))


def parse_spec(text: str) -> dict:
    """Markdown 명세를 dict로 바꾼다. 예외를 던지지 않고 `errors`에 담는다."""
    spec = _empty_spec()
    if not isinstance(text, str):
        spec["errors"].append(_issue("S000", "명세 본문이 글자가 아니다", "spec"))
        return spec
    try:
        _parse_into(spec, text)
    except Exception as exc:  # noqa: BLE001 - 약속: 읽기는 어떤 입력에도 예외를 던지지 않는다
        spec["errors"].append(_issue("S000", f"명세를 읽다가 멈췄다: {exc!r}", "spec"))
    return spec


def load_spec(path: str) -> dict:
    """파일을 읽어 `parse_spec`. 읽지 못하면 빈 명세에 오류를 담아 돌려준다."""
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        spec = _empty_spec()
        spec["errors"].append(_issue("S000", f"명세 파일을 읽을 수 없다: {exc}", str(path)))
    else:
        spec = parse_spec(text)
        header = text.split("\n## ", 1)[0].splitlines()
        if (any(line.rstrip() in ("- 승인:", "- 승인: 대기") for line in header)
                and not any(line.startswith("- 승인 방식:") for line in header)):
            spec["_local_draft"] = True
    spec["path"] = path
    return spec


# ---------------------------------------------------------------- 검사


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _has_word(texts: Iterable[Any], words: Tuple[str, ...]) -> bool:
    return any(word in _text(text).lower() for text in texts for word in words)


def _is_approved(meta: Dict[str, Any]) -> bool:
    return bool(_text(meta.get("approved_by")))


def _has_basis(basis: Any) -> bool:
    text = _text(basis).lower()
    return bool(text) and text not in _EMPTY_CELLS and not text.startswith(_NO_BASIS_PREFIXES)


def _is_run_ready(run: Any) -> bool:
    key = _norm_value(_text(run))
    return bool(key) and key not in _EMPTY_CELLS and not key.startswith(_NOT_READY_RUN_PREFIXES)


def _texts(values: Any) -> List[str]:
    if isinstance(values, str):
        values = [values]
    return [str(value).strip() for value in (values or [])]


def fingerprint(spec: dict) -> str:
    """승인이 묶이는 내용(기준)의 봉인값: 표준형 JSON의 sha256 앞 12자.

    파싱된 값으로 계산하므로 칸 순서·값 이름의 언어·앞뒤 공백 같은 표기 차이는 값을 바꾸지 않는다.
    목표와 사용자 시나리오도 넣는다. 사람이 승인하는 내용이라 승인 뒤에 바뀌면 봉인이 깨져야 한다.
    승인 칸·질문·확인하지 못한 것·단계처럼 기준이 아닌 것은 넣지 않는다. 넣으면 봉인값을 적는 일 자체가 봉인을 깬다.
    """
    meta: Dict[str, Any] = spec.get("meta") or {}
    grade = meta.get("grade")
    content = {
        "work_id": _text(spec.get("work_id")),
        "version": _text(meta.get("version")),
        "goal": _text(meta.get("goal")),
        "scenarios": _texts(spec.get("scenarios")),
        "grade": grade if isinstance(grade, int) and not isinstance(grade, bool) else None,
        "acs": [
            {key: _text(ac.get(key)) for key in ("id", "original", "check", "basis", "judge")}
            for ac in (spec.get("acs") or [])
        ],
        "tcs": [
            {
                "id": _text(tc.get("id")), "covers": _texts(tc.get("covers")), "text": _text(tc.get("text")),
                "type": _text(tc.get("type")), "kind": _text(tc.get("kind")), "run": _text(tc.get("run")),
                "when": _texts(tc.get("when")), "row": _text(tc.get("row")) or "new",
                "domain": _text(tc.get("domain")),
            }
            for tc in (spec.get("tcs") or [])
        ],
        "constraints": _texts(spec.get("constraints")),
    }
    canonical = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


# 명세 승인 생략은 실행 권한이 아니다. 쉘 구문·옵션·전체 테스트 탐색은 받지 않는다.
UNIT_COMMAND = re.compile(
    r"(?:python3 (?:-B )?-m unittest (?:[A-Za-z_]\w*\.)*test_\w+(?:\.[A-Za-z_]\w*)*"
    r"|node --test (?:[\w-]+/)*[\w-]+\.test\.[cm]?js)")
RISK = re.compile(
    r"권한|인증|계정|로그인|보안|승인|결제|금액|요금|삭제|배포|전송|마이그레이션|설정|공용|전역|"
    r"위험|미분류|분류 전|미정|기대값|계약|데이터|외부|네트워크|비밀|저장|파일|법적|서버|"
    r"auth|permission|security|deploy|delete|migration|payment|token|secret|config|shared|"
    r"database|schema|api|http|push|publish|upload|send|install|password|credential|network|billing|"
    r"송금|청구|비밀번호|암호|로그아웃|백업|서명|토큰|과금|비용|가격|결재|"
    r"공유|배치|설치|업로드|다운로드|커밋|푸시|원격|운영|파괴|배송|주문|환불|"
    r"완화|우회|무시|비활성|생략|제외|건너뛰|끄기|skip|disable|bypass|noop|weaken|ignore|sudo|grant|chmod|privilege|"
    r"commit|release|remote|unsafe|unknown|unclassified|refund|order|price|account|remove|drop|write|save", re.I)


def _local_logic(spec: dict, binding: dict) -> bool:
    meta = spec["meta"]
    goal = meta["goal"]
    if (spec["work_id"] != binding["work"] or not spec.get("path")
            or os.path.abspath(spec["path"]) != binding["spec"]
            or hashlib.sha256(goal.encode()).hexdigest() != binding["request"]
            or not meta["grade_reason"].startswith("로컬 로직: ") or meta["version"] != "v1"
            or not spec.get("_local_draft") or spec["phases"]
            or not re.search(r"계산|합계|정렬|반올림|포맷|문자열|필터|파싱|sort|format|sum|parse|filter", goal, re.I)
            or spec["questions"] or spec["unverified"] or len(spec["acs"]) != 1 or not spec["tcs"]):
        return False
    ac = spec["acs"][0]
    if ac["original"] != goal or ac["judge"] != "machine":
        return False
    fields = [goal, meta["grade_reason"], meta["source"], ac["check"], ac["basis"], *spec["scenarios"]]
    for tc in spec["tcs"]:
        if (tc["kind"] != "unit" or tc["domain"] != "logic" or tc["row"] != "new"
                or tc["when"] != ["impl"] or not UNIT_COMMAND.fullmatch(tc["run"])):
            return False
        fields.extend((tc["text"], tc["type"], tc["run"]))
    return (spec["constraints"] == ["바꾸면 안 되는 것: 기존 승인 범위", "사람 승인이 필요한 동작: 기존 권한을 넘는 작업"]
            and not RISK.search(" ".join(fields)))


def lint_spec(spec: dict, require_seal: bool = False, approval_from_grade: int = 0,
              local_binding: Optional[dict] = None) -> dict:
    """S001~S017을 적용한다.

    상태: 오류가 있으면 `invalid` → 막는 질문 미답이면 `blocked` → 승인이 없거나 봉인이 안 맞으면 `draft` → `ready`.
    S005·S007·S011·S017은 오류가 아니라 상태를 정하는 항목이라 `warnings`에 싣는다.
    S011을 오류로 두면 승인 전의 기준 변경이 `invalid`가 되는데, 승인은 사람만 할 수 있어 빠져나갈 길이 없다.

    등급이 `approval_from_grade`보다 작으면 승인이 없어도 `ready`가 될 수 있다(기본값 0은 「항상 승인 필요」).
    기대값을 고치는 줄이 있으면 있던 기준을 바꾸는 일이라 등급과 관계없이 승인이 필요하다.
    """
    errors: List[Issue] = []
    warnings: List[Issue] = []
    for item in spec.get("errors") or []:
        _push(errors, item)
    for item in spec.get("warnings") or []:
        _push(warnings, item)

    meta: Dict[str, Any] = spec.get("meta") or {}
    acs: List[Dict[str, Any]] = list(spec.get("acs") or [])
    tcs: List[Dict[str, Any]] = list(spec.get("tcs") or [])
    questions: List[Dict[str, Any]] = list(spec.get("questions") or [])
    approved = _is_approved(meta)
    expect_changed = False

    work_id = spec.get("work_id")
    if not _text(work_id):
        _push(errors, _issue("S001", "작업 번호(맨 위 # 제목)가 없다", "H1"))
    elif not _WORK_ID_RE.fullmatch(work_id):
        _push(errors, _issue(
            "S001", f"작업 번호는 영문·숫자로 시작하고 영문·숫자·점·밑줄·붙임표만 쓸 수 있다(적힌 값: 「{work_id}」)", "H1"))

    places: Dict[str, List[str]] = {}
    for label, rows in (("인수 조건", acs), ("테스트 케이스", tcs), ("질문", questions)):
        for row in rows:
            places.setdefault(str(row.get("id", "")), []).append(label)
    for row_id, found in places.items():
        if len(found) > 1:
            _push(errors, _issue("S002", f"{row_id}: 같은 ID가 {len(found)}번 나온다({', '.join(found)})", row_id))

    ac_ids = {str(ac.get("id", "")) for ac in acs}
    covered = {str(ac_id) for tc in tcs for ac_id in (tc.get("covers") or [])}
    machine_covered = {str(ac_id) for tc in tcs if _text(tc.get("kind")) != "human"
                       for ac_id in (tc.get("covers") or [])}

    if not acs:
        _push(errors, _issue("S014", "인수 조건(AC)이 하나도 없다", "인수 조건"))

    if not _text(meta.get("goal")):
        _push(errors, _issue("S015", "목표가 비었다", "meta"))

    for ac in acs:
        ac_id = str(ac.get("id", ""))
        if not _text(ac.get("check")):
            _push(errors, _issue("S015", f"{ac_id}: 확인할 것이 비었다", ac_id))
        judge = ac.get("judge")
        if judge not in JUDGES:
            _push(errors, _issue("S000", f"{ac_id}: 판정은 기계 또는 사람이어야 한다(적힌 값: 「{judge or ''}」)", ac_id))
            continue
        if judge != "machine":
            continue
        if ac_id not in covered:
            _push(errors, _issue("S003", f"{ac_id}: 판정이 기계인데 덮는 TC가 없다", ac_id))
        elif ac_id not in machine_covered:
            _push(errors, _issue(
                "S003", f"{ac_id}: 판정이 기계인데 사람 확인 TC만 덮는다. 기계가 돌리는 TC가 하나 이상 있어야 한다", ac_id))
        if not _has_basis(ac.get("basis")):
            _push(errors, _issue("S010", f"{ac_id}: 판정이 기계인데 근거가 비었거나 없음이다", ac_id))

    for tc in tcs:
        tc_id = str(tc.get("id", ""))
        for ac_id in tc.get("covers") or []:
            if str(ac_id) not in ac_ids:
                _push(errors, _issue("S004", f"{tc_id}: 덮는다고 적은 {ac_id} 항목이 인수 조건에 없다", tc_id))
        kind = _text(tc.get("kind"))
        if not kind:
            _push(errors, _issue("S009", f"{tc_id}: 종류가 없다", tc_id))
        if not tc.get("when") and kind != "human":
            _push(errors, _issue("S009", f"{tc_id}: 언제가 없다", tc_id))
        if not _text(tc.get("text")):
            _push(errors, _issue("S015", f"{tc_id}: 내용이 비었다", tc_id))
        if kind not in _NO_RUN_NEEDED_KINDS and not _is_run_ready(tc.get("run")):
            _push(warnings, _issue("S016", f"{tc_id}: 실행 칸이 비었거나 준비 안 됨이다. 이 TC는 지금 돌릴 수 없다", tc_id))
        row = tc.get("row") or "new"
        if row not in ROWS:
            _push(errors, _issue(
                "S000", f"{tc_id}: 줄은 새로 만듦·기대값 고침·그대로 돌림 중 하나여야 한다(적힌 값: 「{row or ''}」)",
                tc_id))
        elif row == "expect-changed":
            expect_changed = True
            if not approved:
                _push(warnings, _issue(
                    "S011", f"{tc_id}: 기대값을 고치는 줄이다. 기준 변경이므로 사람이 보고 승인해야 한다", tc_id))

    if not _text(meta.get("version")):
        _push(errors, _issue("S006", "명세 버전이 없다", "meta"))

    grade = meta.get("grade")
    if isinstance(grade, bool) or not isinstance(grade, int) or grade not in (0, 1, 2):
        _push(errors, _issue("S008", "등급이 없거나 0·1·2가 아니다", "meta"))
    elif grade == 2:
        scenario_texts: List[Any] = [meta.get("source")]
        for ac in acs:
            scenario_texts.extend((ac.get("original"), ac.get("check"), ac.get("basis")))
        for tc in tcs:
            scenario_texts.extend((tc.get("text"), tc.get("type")))
        if not spec.get("scenarios") and not _has_word(scenario_texts, _SCENARIO_WORDS):
            _push(warnings, _issue("S012", "등급 2인데 사용자 시나리오가 없다", "meta"))
        failure_texts = [part for ac in acs for part in (ac.get("original"), ac.get("check"))]
        if not _has_word(failure_texts, _FAILURE_WORDS):
            _push(warnings, _issue("S012", "등급 2인데 「실패를 알 수 있는가」를 묻는 AC가 없다", "meta"))

    for item in _unknown_value_warnings(tcs):
        _push(warnings, item)

    blocked = False
    for question in questions:
        if question.get("blocking") and not _to_answer(_text(question.get("answer"))):
            blocked = True
            question_id = str(question.get("id", ""))
            _push(warnings, _issue("S005", f"{question_id}: 막는 질문인데 답이 없다", question_id))

    grade_known = isinstance(grade, int) and not isinstance(grade, bool)
    approval_needed = expect_changed or not grade_known or grade >= approval_from_grade
    if (local_binding and not errors and not approved and not expect_changed and grade == approval_from_grade == 2
            and require_seal):
        delegation = local_binding.get('delegated')
        if delegation:
            approval_needed = not (spec.get('_local_draft') and spec.get('path')
                                   and os.path.abspath(spec['path']) == local_binding['spec']
                                   and spec['work_id'] == local_binding['work']
                                   and fingerprint(spec) == delegation['seal'])
        elif _local_logic(spec, local_binding):
            approval_needed = False

    if not approved and approval_needed:
        _push(warnings, _issue("S007", "승인이 없다(승인 칸이 비었거나, 대기이거나, 이름이 없다)", "meta"))

    sealed = True
    if approved:
        seal = _text(meta.get("approved_seal"))
        if seal:
            current = fingerprint(spec)
            if not _SEAL_VALUE_RE.fullmatch(seal):
                sealed = False
                _push(warnings, _issue(
                    "S017", f"승인의 봉인값이 12자 16진수가 아니다(적힌 값: 「{seal}」, 지금 내용 #{current}). 다시 승인받아야 한다",
                    "meta"))
            elif seal.lower() != current:
                sealed = False
                _push(warnings, _issue(
                    "S017",
                    f"승인 뒤에 기준이 바뀌었다(승인의 봉인값 #{seal.lower()}, 지금 내용 #{current}). 다시 승인받아야 한다",
                    "meta"))
        elif require_seal and approval_needed:
            sealed = False
            _push(warnings, _issue(
                "S017", f"승인에 봉인값이 없다. 승인 칸 끝에 #{fingerprint(spec)}를 적어야 한다", "meta"))

    if errors:
        status = "invalid"
    elif blocked:
        status = "blocked"
    elif (approval_needed and not approved) or not sealed:
        status = "draft"
    else:
        status = "ready"
    return {"status": status, "errors": errors, "warnings": warnings}
