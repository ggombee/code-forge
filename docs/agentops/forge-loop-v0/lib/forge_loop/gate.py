"""실행 전 검사: TC 표식이 있는지(덮음)와 금지 패턴."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
from bisect import bisect_right
from typing import Any, Dict, List, NamedTuple, Optional, Pattern, Tuple

from .profile import DEFAULT_PROFILE
from .spec import lint_spec

Issue = Dict[str, str]

_MARKED_ROWS = ("new", "expect-changed")
_UNMARKED_KINDS = ("human", "sweep")

_ALLOW = re.compile(r"forge-loop:\s*allow\b(.*)")
# 사유 뒤에 붙은 주석 닫는 표시는 사유가 아니다. `/* forge-loop: allow */ test.skip(`의
# 뒤쪽 코드를 사유로 읽으면 사유 없는 허용이 통과한다.
_COMMENT_CLOSE = re.compile(r"\*/|-->")
_QUOTES = "'\"`"
_TRIPLE_QUOTES = ('"""', "'''")
# 여러 줄에 걸칠 수 있는 문자열. 나머지 따옴표는 그 줄에서 끝나는 것으로 본다.
_LONG_QUOTES = ("`",) + _TRIPLE_QUOTES
_BLOCK_COMMENTS = (("/*", "*/"), ("<!--", "-->"))
_Spans = List[Tuple[int, int]]
# 다음 줄로 넘어가는 상태: ("comment", 닫는 표시) 또는 ("string", 닫는 따옴표)
_Carried = Tuple[str, str]


def _issue(code: str, message: str, where: str) -> Issue:
    return {"code": code, "message": message, "where": where}


class _Source(NamedTuple):
    path: str
    lines: List[str]
    digest: str


def _string_end(line: str, index: int) -> int:
    """한 줄짜리 문자열의 여는 따옴표 자리에서 시작해 닫는 따옴표 다음 자리를 돌려준다.

    닫히지 않았으면 줄 끝까지 문자열로 본다. 표식을 놓치면 G001로 드러나지만,
    문자열의 안쪽을 주석으로 읽으면 드러나지 않는다.
    """
    quote = line[index]
    cursor = index + 1
    while cursor < len(line):
        if line[cursor] == "\\":
            cursor += 2
        elif line[cursor] == quote:
            return cursor + 1
        else:
            cursor += 1
    return len(line)


def _long_string_end(line: str, index: int, quote: str) -> int:
    """여러 줄에 걸칠 수 있는 문자열(백틱, 삼중 따옴표)의 닫는 표시 다음 자리. 이 줄에서 닫히지 않으면 -1."""
    cursor = index
    while cursor < len(line):
        if line[cursor] == "\\":
            cursor += 2
        elif line.startswith(quote, cursor):
            return cursor + len(quote)
        else:
            cursor += 1
    return -1


def _block_end(line: str, index: int, close: str) -> int:
    found = line.find(close, index)
    return len(line) if found < 0 else found + len(close)


def _line_comment_at(line: str, index: int) -> bool:
    if line.startswith("//", index):
        return True
    # `this.#count`나 `count--`, `--count`는 주석이 아니다. 낱말처럼 떨어져 있을 때만 주석 시작으로 본다.
    if index > 0 and not line[index - 1].isspace():
        return False
    if line[index] == "#":
        return True
    return line.startswith("--", index) and (index + 2 == len(line) or line[index + 2].isspace())


def _scan_line(line: str, carried: Optional[_Carried]) -> Tuple[_Spans, Optional[_Carried]]:
    """그 줄에서 주석인 구간들과, 다음 줄로 넘어가는 상태(닫히지 않은 여러 줄 주석·문자열).

    언어를 가리지 않는다. 아는 시작 표시는 `//` `#` `--`(줄 끝까지), `/*` `<!--`(닫는 표시까지,
    여러 줄), 줄 머리의 `*`(여러 줄 주석의 이어지는 줄)다. 문자열 안은 세지 않는다. 백틱과
    삼중 따옴표는 여러 줄에 걸치므로, 앞줄에서 열린 문자열 안의 `// tc:`를 주석으로 읽지 않는다.
    """
    spans: _Spans = []
    index = 0
    if carried is None:
        lead = len(line) - len(line.lstrip())
        if line.startswith("*", lead):
            end = _block_end(line, lead, "*/")
            spans.append((lead, end))
            index = end
    elif carried[0] == "comment":
        found = line.find(carried[1])
        if found < 0:
            return [(0, len(line))], carried
        index = found + len(carried[1])
        spans.append((0, index))
    else:
        index = _long_string_end(line, 0, carried[1])
        if index < 0:
            return [], carried
    while index < len(line):
        char = line[index]
        if char in _QUOTES:
            quote = line[index:index + 3] if line[index:index + 3] in _TRIPLE_QUOTES else char
            if quote not in _LONG_QUOTES:
                index = _string_end(line, index)
                continue
            end = _long_string_end(line, index + len(quote), quote)
            if end < 0:
                return spans, ("string", quote)
            index = end
            continue
        if _line_comment_at(line, index):
            spans.append((index, len(line)))
            break
        for opener, close in _BLOCK_COMMENTS:
            if line.startswith(opener, index):
                found = line.find(close, index + len(opener))
                if found < 0:
                    spans.append((index, len(line)))
                    return spans, ("comment", close)
                spans.append((index, found + len(close)))
                index = found + len(close)
                break
        else:
            index += 1
    return spans, None


def _file_spans(lines: List[str]) -> List[_Spans]:
    """파일의 줄마다 주석 구간. 줄을 따로 보면 여러 줄 문자열의 안쪽이 주석으로 읽힌다."""
    result: List[_Spans] = []
    carried: Optional[_Carried] = None
    for line in lines:
        spans, carried = _scan_line(line, carried)
        result.append(spans)
    return result


def _marker_ids(line: str, spans: _Spans, pattern: Pattern[str]) -> List[str]:
    """주석 안의 표식만 센다. 문자열에 같은 글자가 있다고 TC를 덮은 것이 아니다."""
    found: List[str] = []
    if not spans:
        return found
    group = 1 if pattern.groups else 0
    # 줄 전체에서 찾고 잡힌 번호의 자리로 가린다. 주석 안에서만 찾으면 `^`로 줄 머리에 맞춘 프로필 정규식이 맞지 않는다.
    for match in pattern.finditer(line):
        captured = match.group(group) or ""
        at = match.start(group) + len(captured) - len(captured.lstrip())
        if not any(start <= at < end for start, end in spans):
            continue
        for part in captured.split(","):
            tc_id = part.strip().rsplit("#", 1)[-1].strip()
            if tc_id:
                found.append(tc_id)
    return found


def _collect_markers(texts: List[_Source], pattern: Pattern[str]) -> Dict[str, List[str]]:
    markers: Dict[str, List[str]] = {}
    for source in texts:
        for line, spans in zip(source.lines, _file_spans(source.lines)):
            for tc_id in _marker_ids(line, spans, pattern):
                paths = markers.setdefault(tc_id, [])
                if source.path not in paths:
                    paths.append(source.path)
    return markers


def _read_all(files: List[str]) -> Tuple[List[_Source], List[Tuple[str, str]]]:
    """(읽은 글 파일들, 읽지 못한 (경로, 이유)들). 이진 파일(널 바이트)은 어느 쪽에도 넣지 않는다."""
    texts: List[_Source] = []
    unreadable: List[Tuple[str, str]] = []
    seen = set()
    for path in files:
        if path in seen:
            continue
        seen.add(path)
        try:
            with open(path, "rb") as handle:
                raw = handle.read()
        except OSError as exc:
            unreadable.append((path, exc.strerror or type(exc).__name__))
            continue
        if b"\x00" in raw:
            continue
        texts.append(_Source(path, raw.decode("utf-8", errors="replace").splitlines(),
                             hashlib.sha256(raw).hexdigest()[:16]))
    return texts, unreadable


def scan_markers(files: List[str], tc_regex: str) -> Dict[str, List[str]]:
    """파일의 주석에서 TC 표식을 찾아 `{TC 번호: [경로...]}`로 돌려준다.

    `tc_regex`가 잘못된 정규식이면 `re.error`. `check`는 이를 G020으로 바꿔 돌려준다.
    읽지 못한 파일은 여기서는 건너뛴다(알릴 자리가 없다). `check`가 G021로 알린다.
    """
    return _collect_markers(_read_all(files)[0], re.compile(tc_regex))


def _allow_reason(line: str, spans: _Spans) -> Optional[str]:
    """허용 주석의 사유. 주석 안에 허용 문구가 없거나 사유가 비었으면 `None`."""
    for start, end in spans:
        match = _ALLOW.search(line, start, end)
        if match is not None:
            reason = _COMMENT_CLOSE.split(match.group(1), 1)[0].strip()
            if reason:
                return reason
    return None


def _compile_forbidden(profile: Dict[str, Any], errors: List[Issue]) -> List[Tuple[str, str, Pattern[str]]]:
    forbidden = profile.get("forbidden", DEFAULT_PROFILE["forbidden"])
    if not isinstance(forbidden, list):
        errors.append(_issue("G020", "프로필의 forbidden이 목록이 아니어서 금지 패턴을 검사하지 못했다", "forbidden"))
        return []
    compiled: List[Tuple[str, str, Pattern[str]]] = []
    for index, entry in enumerate(forbidden):
        where = f"forbidden[{index}]"
        if not isinstance(entry, dict) or not isinstance(entry.get("pattern"), str) or not entry["pattern"]:
            errors.append(_issue("G020", f"{where}: 금지 패턴 항목에 pattern(글자)이 없어 검사하지 못했다", where))
            continue
        pattern_id = str(entry.get("id") or where)
        try:
            # `^`·`$`는 줄 기준으로 둔다. 파일 전체에서 찾으므로 이것이 없으면 한 줄 패턴이 맞지 않는다.
            pattern = re.compile(entry["pattern"], re.MULTILINE)
        except re.error as exc:
            errors.append(_issue(
                "G020", f"{pattern_id}: 금지 패턴의 정규식이 잘못되어 검사하지 못했다({exc})", where))
            continue
        compiled.append((pattern_id, str(entry.get("message") or ""), pattern))
    return compiled


def _scan_forbidden(texts: List[_Source], patterns: List[Tuple[str, str, Pattern[str]]],
                    errors: List[Issue], warnings: List[Issue], allowed: List[Dict[str, str]]) -> None:
    for source in texts:
        lines = source.lines
        if not lines:
            continue
        # 줄마다 찾으면 여러 줄에 걸친 옵션(`{` 다음 줄의 `skip: true`)을 놓친다.
        text = "\n".join(lines)
        starts: List[int] = []
        offset = 0
        for line in lines:
            starts.append(offset)
            offset += len(line) + 1
        # (맞은 부분의 마지막 줄, 패턴 순서) → 맞은 부분의 첫 줄. 같은 줄의 같은 패턴은 한 번만 적는다.
        hits: Dict[Tuple[int, int], int] = {}
        for order, (_, _, pattern) in enumerate(patterns):
            for match in pattern.finditer(text):
                first = bisect_right(starts, match.start()) - 1
                last = bisect_right(starts, max(match.start(), match.end() - 1)) - 1
                hits.setdefault((last, order), first)
        if not hits:
            continue
        spans = _file_spans(lines)
        for (last, order), first in sorted(hits.items()):
            reason = None
            for index in (last, last - 1, first - 1):
                if reason is None and index >= 0:
                    reason = _allow_reason(lines[index], spans[index])
            pattern_id, message, _ = patterns[order]
            where = f"{source.path}:{last + 1}"
            label = f"{pattern_id}: {message}" if message else pattern_id
            if reason is None:
                errors.append(_issue("G010", f"금지 패턴 {label}", where))
            else:
                warnings.append(_issue("G011", f"금지 패턴 {label} — 허용 주석이 있다(사유: {reason})", where))
                allowed.append({"where": where, "pattern": pattern_id, "reason": reason})


def _path_parts(text: str) -> List[str]:
    return [part for part in os.path.normpath(text).replace(os.sep, "/").split("/") if part not in ("", ".")]


_JVM_TEST_SOURCES = (".java", ".kt", ".groovy", ".scala")


def _test_selectors(words: List[str]) -> List[str]:
    """`--tests <선택자>`·`--tests=<선택자>`로 받은 테스트 선택자(Gradle 테스트 거르기)."""
    selectors: List[str] = []
    for index, word in enumerate(words):
        if word == "--tests" and index + 1 < len(words):
            selectors.append(words[index + 1])
        elif word.startswith("--tests="):
            selectors.append(word[len("--tests="):])
    return selectors


def _selects_test_class(path: str, selector: str) -> bool:
    """선택자가 그 파일의 테스트 클래스를 가리키는가.

    `pkg.FooTest`·`pkg.FooTest.method`·`*.FooTest`·`FooTest`·`pkg.FooTest$Inner`를 패키지와 클래스 이름으로 풀어
    파일 경로 끝(`pkg/FooTest.java`)과 폴더 단위로 맞춘다. 끝 조각은 메서드 이름일 수 있어 빼고도 맞춰 본다.
    가운데에 `*`가 남는 넓은 선택자(`pkg.*`)는 어느 파일인지 말하지 않으므로 인정하지 않는다.
    """
    stem, extension = os.path.splitext(path)
    if extension not in _JVM_TEST_SOURCES:
        return False
    name = selector.split("$", 1)[0]
    if name.startswith("*."):
        name = name[2:]
    name = name.rstrip("*")
    if not name or "*" in name:
        return False
    parts = [part for part in name.split(".") if part]
    target = _path_parts(stem)
    for size in (len(parts), len(parts) - 1):
        if 0 < size <= len(target) and target[-size:] == parts[:size]:
            return True
    return False


def _named_in_command(path: str, command: str) -> bool:
    """명령이 그 테스트 파일을 이름으로 가리키는가.

    명령의 낱말 하나가 파일 경로의 끝부분과 폴더 단위로 같아야 한다(`cd app && run src/a.test.js`의
    `src/a.test.js`). 폴더만 적은 명령은 어느 파일인지 말하지 않으므로 인정하지 않는다.
    명령이 `cd <폴더>`로 옮겨 간 뒤 `..`로 옆 폴더의 파일을 가리키면(`cd app/web && run ../shared/a.test.js`)
    옮겨 간 폴더에서 풀어 본 경로(`app/shared/a.test.js`)로도 맞춰 본다. 풀고도 `..`가 남는 낱말은 인정하지 않는다.
    """
    target = _path_parts(path)
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    moved = ""
    for index, word in enumerate(words):
        if index > 0 and words[index - 1] == "cd":
            moved = os.path.normpath(os.path.join(moved, word)) if not os.path.isabs(word) else word
            continue
        candidates = [word]
        if moved and not os.path.isabs(word):
            candidates.append(os.path.join(moved, word))
        for candidate in candidates:
            parts = _path_parts(candidate)
            if parts and ".." not in parts and len(parts) <= len(target) and target[-len(parts):] == parts:
                return True
    return any(_selects_test_class(path, selector) for selector in _test_selectors(words))


def check(spec: Dict[str, Any], files: List[str], profile: Dict[str, Any]) -> Dict[str, Any]:
    """명세·테스트 파일·프로필로 실행 전 검사를 한다. 예외를 던지지 않고 항목으로 돌려준다."""
    errors: List[Issue] = []
    warnings: List[Issue] = []
    allowed: List[Dict[str, str]] = []

    approval = profile.get("approval")
    require_seal = bool(approval.get("require_seal")) if isinstance(approval, dict) else False
    from_grade = approval.get("required_from_grade") if isinstance(approval, dict) else 0
    if isinstance(from_grade, bool) or not isinstance(from_grade, int):
        from_grade = 0
    status = lint_spec(spec, require_seal=require_seal, approval_from_grade=from_grade).get("status")
    if status != "ready":
        errors.append(_issue(
            "G003", f"명세 상태가 ready가 아니다(현재: {status}). 명세를 먼저 고친다",
            str(spec.get("work_id") or spec.get("path") or "spec")))

    texts, unreadable = _read_all(files)
    for path, why in unreadable:
        errors.append(_issue("G021", f"테스트 파일을 읽지 못했다({why}): {path}", path))

    tcs = [tc for tc in (spec.get("tcs") or []) if isinstance(tc, dict) and tc.get("id")]
    known = [str(tc["id"]) for tc in tcs]
    need = [tc for tc in tcs if (tc.get("row") or "new") in _MARKED_ROWS and tc.get("kind") not in _UNMARKED_KINDS]
    covered: Dict[str, List[str]] = {}
    missing: List[str] = []

    def not_covered(tc_id: str, message: str) -> None:
        if tc_id not in missing:
            missing.append(tc_id)
            errors.append(_issue("G001", f"{tc_id}: {message}", tc_id))

    marker_rules = profile.get("markers") or {}
    by = marker_rules.get("by") or "comment"
    if by == "command":
        # 테스트 파일에 표식을 남기지 않는 프로젝트. TC의 실행 칸이 가리키는 파일이 그 TC를 덮는다.
        for tc in need:
            tc_id = str(tc["id"])
            paths = [source.path for source in texts if _named_in_command(source.path, str(tc.get("run") or ""))]
            if paths:
                covered[tc_id] = paths
            else:
                not_covered(tc_id, "실행 칸의 명령이 받은 테스트 파일 가운데 어느 것도 이름으로 가리키지 않는다")
    elif by == "comment":
        tc_regex = marker_rules.get("tc_regex") or DEFAULT_PROFILE["markers"]["tc_regex"]
        try:
            markers = _collect_markers(texts, re.compile(tc_regex))
        except (re.error, TypeError) as exc:
            # 표식을 읽지 못했으면 「표식 없음」이라고 단정하지 않는다. G020 하나로 막는다.
            errors.append(_issue(
                "G020", f"markers.tc_regex: 표식을 찾는 정규식이 잘못되어 덮음을 검사하지 못했다({exc})",
                "markers.tc_regex"))
        else:
            covered = {tc_id: list(markers[tc_id]) for tc_id in known if tc_id in markers}
            for tc in need:
                if str(tc["id"]) not in markers:
                    not_covered(str(tc["id"]), "표식이 어느 테스트 파일에도 없다")
            for tc_id, paths in markers.items():
                if tc_id not in known:
                    warnings.append(_issue(
                        "G002", f"{tc_id}: 표식이 명세에 없는 TC를 가리킨다({', '.join(paths)})", tc_id))
    else:
        errors.append(_issue(
            "G020", f"markers.by: `comment`나 `command`여야 한다(적힌 값: {by!r}). 덮음을 검사하지 못했다", "markers.by"))

    _scan_forbidden(texts, _compile_forbidden(profile, errors), errors, warnings, allowed)

    return {"ok": not errors, "errors": errors, "warnings": warnings, "covered": covered, "missing": missing,
            "allowed": allowed, "files": {source.path: source.digest for source in texts}}
