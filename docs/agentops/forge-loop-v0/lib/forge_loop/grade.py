"""등급 제안: 변경 내용(diff)에서 확인된 증거로만 0을 준다. 불확실하면 높은 쪽."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .profile import DEFAULT_PROFILE, match_glob

MAX_EVIDENCE = 5

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DECLARATION = re.compile(r"^([A-Za-z][A-Za-z-]*)\s*:\s*[^;{}]+;$")
_SPACING_PROPERTY = re.compile(
    r"^(?:(?:margin|padding)(?:-(?:top|right|bottom|left|(?:inline|block)(?:-(?:start|end))?))?"
    r"|(?:grid-)?(?:row-|column-)?gap|font-size|line-height|letter-spacing)$")
# `${...}`가 든 백틱 글자는 코드가 들어 있으므로 글자로 보지 않는다.
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`(?:[^`\\$]|\\.|\$(?!\{))*`')
# 따옴표 안이 화면에 보이는 글자라고 볼 근거: 공백이나 비ASCII 글자가 있다. 없으면 키·경로·식별자·코드 조각일 수 있다
# (`"delete"` → `"create"`, `eval('allowed()')` → `eval('forbidden()')`).
_TEXT_LIKE = re.compile(r"\s|[^\x00-\x7f]")
_TAG = re.compile(r"</?[A-Za-z][^<>]*>")
_PROSE_REST = re.compile(r"[\s.,!?]*")
_NON_ASCII_RUN = re.compile(r"[^\x00-\x7f]+(?:\s+[^\x00-\x7f]+)*")
_SPACE = re.compile(r"\s+")
_OCTAL = re.compile(rb"\\([0-7]{1,3})")
# 내용 줄 없이 파일의 성격을 바꾸는 머리줄. 이름·권한·존재가 바뀌면 표시만 바뀐 것이 아니다.
_STRUCTURAL = ("new file mode", "deleted file mode", "rename from", "rename to", "copy from", "copy to",
               "old mode", "new mode", "Binary files", "GIT binary patch")

Change = Tuple[str, int, str]  # (부호, 줄 번호, 내용)


class _FileDiff:
    def __init__(self, old: Optional[str], new: Optional[str]) -> None:
        self.old = old
        self.new = new
        self.structural: Optional[str] = None
        self.blocks: List[List[Change]] = []
        self.header_done = False
        self.hunks = 0
        # hunk 머리줄이 예고한 줄 수와 실제 줄 수가 다르다. 보이는 줄만으로 판정하면 잘린 부분을 못 본다.
        self.miscounted = False

    @property
    def path(self) -> str:
        return self.new or self.old or ""


def _norm(path: str) -> str:
    text = path.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _unquote(text: str) -> str:
    """git이 비ASCII·공백 경로를 `"a/\\355\\225\\234.css"`처럼 적은 것을 푼다."""
    text = text.strip()
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    raw = text[1:-1].encode("utf-8")
    raw = _OCTAL.sub(lambda match: bytes([int(match.group(1), 8) & 0xFF]), raw)
    raw = raw.replace(b'\\"', b'"').replace(b"\\t", b"\t").replace(b"\\\\", b"\\")
    return raw.decode("utf-8", errors="replace")


def _strip_side(text: str, prefix: str) -> Optional[str]:
    text = _unquote(text.split("\t", 1)[0])
    if text == "/dev/null":
        return None
    return _norm(text[2:] if text.startswith(prefix) else text)


def _git_header_paths(rest: str) -> Tuple[Optional[str], Optional[str]]:
    rest = rest.strip()
    if rest.startswith('"'):
        end = rest.find('" ', 1)
        if end > 0:
            return _strip_side(rest[:end + 1], "a/"), _strip_side(rest[end + 2:], "b/")
        return _strip_side(rest, "a/"), None
    splits = [index for index in range(len(rest)) if rest.startswith(" b/", index) or rest.startswith(' "b/', index)]
    for index in splits:
        left, right = _strip_side(rest[:index], "a/"), _strip_side(rest[index + 1:], "b/")
        if left == right:
            return left, right
    if splits:
        return _strip_side(rest[:splits[0]], "a/"), _strip_side(rest[splits[0] + 1:], "b/")
    return _strip_side(rest, "a/"), None


def _parse_diff(diff_text: str) -> List[_FileDiff]:
    files: List[_FileDiff] = []
    current: Optional[_FileDiff] = None
    old_left = new_left = 0
    old_no = new_no = 0
    block: Optional[List[Change]] = None

    # 줄 수를 세어 hunk 안팎을 가린다. 세지 않으면 `-- x`를 지운 줄(`--- x`)이 파일 머리줄로 읽힌다.
    for line in diff_text.splitlines():
        if current is not None and (old_left > 0 or new_left > 0):
            sign = line[:1]
            if sign == "\\":
                continue
            if sign == "-" and old_left > 0:
                if block is None:
                    block = []
                    current.blocks.append(block)
                block.append(("-", old_no, line[1:]))
                old_no += 1
                old_left -= 1
                continue
            if sign == "+" and new_left > 0:
                if block is None:
                    block = []
                    current.blocks.append(block)
                block.append(("+", new_no, line[1:]))
                new_no += 1
                new_left -= 1
                continue
            if sign in (" ", ""):
                block = None
                old_no += 1
                new_no += 1
                old_left -= 1
                new_left -= 1
                if old_left < 0 or new_left < 0:
                    # 한쪽이 예고한 줄 수를 넘었다. 넘은 채로 두면 잔량이 0 이하라 맞게 끝난 hunk로 읽힌다.
                    current.miscounted = True
                    old_left = new_left = 0
                continue
            # 줄 수와 맞지 않는 줄: hunk가 잘린 것으로 보고 머리줄로 다시 읽는다.
            current.miscounted = True
            old_left = new_left = 0
        block = None
        if line.startswith("diff --git "):
            current = _FileDiff(*_git_header_paths(line[len("diff --git "):]))
            files.append(current)
        elif line.startswith("--- "):
            if current is None or current.header_done or current.blocks:
                current = _FileDiff(None, None)
                files.append(current)
            current.header_done = True
            current.old = _strip_side(line[4:], "a/")
            if current.old is None:
                current.structural = current.structural or "새 파일"
        elif line.startswith("+++ ") and current is not None:
            current.new = _strip_side(line[4:], "b/")
            if current.new is None:
                current.structural = current.structural or "지운 파일"
        elif line.startswith("@@") and current is not None:
            match = _HUNK.match(line)
            if match is None:
                current.structural = current.structural or "읽지 못한 hunk 머리줄"
                continue
            current.hunks += 1
            old_no, new_no = int(match.group(1)), int(match.group(3))
            old_left = int(match.group(2)) if match.group(2) is not None else 1
            new_left = int(match.group(4)) if match.group(4) is not None else 1
        elif current is not None and current.hunks and line[:1] in ("+", "-", " "):
            # 예고한 줄 수를 다 읽은 뒤에 내용 줄이 더 나왔다.
            current.miscounted = True
        elif current is not None:
            for prefix in _STRUCTURAL:
                if line.startswith(prefix):
                    current.structural = current.structural or line.strip()
                    break
    if current is not None and (old_left > 0 or new_left > 0):
        current.miscounted = True
    return [item for item in files if item.path]


def _has_extension(path: str, extensions: Any) -> bool:
    lowered = path.lower()
    return any(isinstance(ext, str) and ext and lowered.endswith(ext.lower()) for ext in extensions or [])


def _style_blockers(item: _FileDiff) -> List[str]:
    blockers: List[str] = []
    for block in item.blocks:
        for sign, number, content in block:
            text = content.strip()
            match = _DECLARATION.match(text)
            if match is None:
                blockers.append(f"{item.path}:{number}: 간격·글자 크기 선언이 아닌 줄이 바뀌었다({sign}{text})")
            elif not _SPACING_PROPERTY.match(match.group(1).lower()):
                blockers.append(f"{item.path}:{number}: 간격·글자 크기가 아닌 속성 {match.group(1)}이(가) 바뀌었다")
    return blockers


def _split_quoted(line: str) -> Tuple[str, List[str]]:
    """(따옴표 안을 비운 줄, 따옴표 안에 있던 글자들)."""
    inner: List[str] = []

    def blank(match: re.Match[str]) -> str:
        quoted = match.group(0)
        inner.append(quoted[1:-1])
        return quoted[0] * 2

    return _QUOTED.sub(blank, line), inner


def _skeleton(outside: str) -> str:
    """비ASCII 글자를 지운 나머지(ASCII 식별자·기호)."""
    return _SPACE.sub(" ", _NON_ASCII_RUN.sub("", outside)).strip()


def _only_tags_and_text(outside: str) -> bool:
    """줄이 꺾쇠 태그와 글자(비ASCII, 공백, 문장 부호)뿐인가. 태그가 하나는 있어야 한다."""
    return bool(_TAG.search(outside)) and bool(
        _PROSE_REST.fullmatch(_NON_ASCII_RUN.sub("", _TAG.sub("", outside))))


def _pair_blocker(before: str, after: str) -> Optional[str]:
    """옛 줄과 새 줄의 차이가 화면에 보이는 글자뿐이 아니면 그 이유."""
    outside_before, quoted_before = _split_quoted(before)
    outside_after, quoted_after = _split_quoted(after)
    if _skeleton(outside_before) != _skeleton(outside_after) or len(quoted_before) != len(quoted_after):
        return "글자 밖의 식별자·기호가 바뀌었다"
    for old, new in zip(quoted_before, quoted_after):
        if old != new and not (_TEXT_LIKE.search(old) and _TEXT_LIKE.search(new)):
            return "따옴표 안의 키·경로·코드처럼 생긴 글자가 바뀌었다(양쪽 모두 공백이나 비ASCII 글자가 있어야 글자로 본다)"
    if _SPACE.sub(" ", outside_before).strip() != _SPACE.sub(" ", outside_after).strip():
        # 따옴표 밖의 비ASCII는 식별자일 수 있다(`const 허용 = true`).
        if (_TAG.findall(outside_before) != _TAG.findall(outside_after)
                or not _only_tags_and_text(outside_before) or not _only_tags_and_text(outside_after)):
            return "따옴표 밖의 비ASCII 글자가 바뀌었는데 줄이 꺾쇠 태그와 글자뿐이 아니다"
    return None


def _text_blockers(item: _FileDiff) -> List[str]:
    blockers: List[str] = []
    for block in item.blocks:
        removed = [change for change in block if change[0] == "-"]
        added = [change for change in block if change[0] == "+"]
        number = (added or removed)[0][1]
        if len(removed) != len(added):
            blockers.append(
                f"{item.path}:{number}: 지운 줄 {len(removed)}개와 더한 줄 {len(added)}개의 수가 달라 글자만 바뀌었는지 알 수 없다")
            continue
        for before, after in zip(removed, added):
            reason = _pair_blocker(before[2], after[2])
            if reason is not None:
                blockers.append(f"{item.path}:{after[1]}: {reason}")
    return blockers


def _risk_evidence(paths: List[str], profile: Dict[str, Any]) -> List[str]:
    evidence: List[str] = []
    for path in paths:
        for entry in profile.get("risk_paths") or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("glob"), str):
                continue
            if match_glob(path, entry["glob"]):
                reason = str(entry.get("reason") or "사유 없음")
                evidence.append(f"{path}: 위험 경로 「{entry['glob']}」에 맞는다({reason})")
                break
    return evidence


def _result(grade: int, evidence: List[str], confident: bool) -> Dict[str, Any]:
    return {"grade": grade, "evidence": evidence, "confident": confident}


def _limited(lines: List[str]) -> List[str]:
    if len(lines) <= MAX_EVIDENCE:
        return lines
    return lines[:MAX_EVIDENCE] + [f"그 밖에 {len(lines) - MAX_EVIDENCE}건 더 있다"]


def suggest(changed: List[str], diff_text: Optional[str], profile: Dict[str, Any]) -> Dict[str, Any]:
    """바뀐 파일과 diff로 등급을 제안한다. 0은 diff에서 확인된 때만 준다."""
    changed_paths: List[str] = []
    for path in changed or []:
        normalized = _norm(str(path))
        if normalized and normalized not in changed_paths:
            changed_paths.append(normalized)
    diff_files = _parse_diff(diff_text) if diff_text and diff_text.strip() else []

    # 위험 경로는 changed에 빠졌더라도 diff에 있으면 본다. 빠뜨린 쪽이 낮은 등급을 받지 않게 한다.
    risk_candidates = list(changed_paths)
    for item in diff_files:
        for path in (item.new, item.old):
            if path and path not in risk_candidates:
                risk_candidates.append(path)
    risk = _risk_evidence(risk_candidates, profile)
    if risk:
        return _result(2, risk, True)

    if not diff_text or not diff_text.strip():
        return _result(1, ["변경 내용(diff)이 없어 등급 0 여부를 판정하지 못했다. 높은 쪽으로 골랐다"], False)
    if not diff_files:
        return _result(1, ["변경 내용(diff)에서 바뀐 파일을 읽지 못해 등급 0 여부를 판정하지 못했다"], False)
    cut = [f"{item.path}: hunk 머리줄이 예고한 줄 수와 실제 줄 수가 다르다" for item in diff_files if item.miscounted]
    if cut:
        return _result(1, _limited(cut) + ["변경 내용(diff)이 잘렸을 수 있어 등급 0 여부를 판정하지 못했다"], False)

    in_diff = {item.path for item in diff_files}
    known = in_diff | {item.old for item in diff_files if item.old}
    gaps = [f"{path}: 바뀐 파일 목록에 있는데 변경 내용(diff)에 없다" for path in changed_paths if path not in known]
    gaps += [f"{path}: 변경 내용(diff)에 있는데 바뀐 파일 목록에 없다"
             for path in sorted(in_diff) if path not in changed_paths]
    if gaps:
        return _result(1, _limited(gaps) + ["바뀐 파일을 모두 보지 못해 등급 0 여부를 판정하지 못했다"], False)

    presentation = profile.get("presentation") or {}
    style_ext = presentation.get("extensions", DEFAULT_PROFILE["presentation"]["extensions"])
    text_ext = presentation.get("text_only_extensions", DEFAULT_PROFILE["presentation"]["text_only_extensions"])
    blockers: List[str] = []
    for item in diff_files:
        if _has_extension(item.path, style_ext):
            rule = _style_blockers
        elif _has_extension(item.path, text_ext):
            rule = _text_blockers
        else:
            blockers.append(f"{item.path}: 스타일·글자 전용 파일이 아니다")
            continue
        if item.structural:
            blockers.append(f"{item.path}: 내용 줄 밖의 변경이 있다({item.structural})")
        elif not item.blocks:
            blockers.append(f"{item.path}: 바뀐 줄을 읽지 못했다")
        else:
            blockers.extend(rule(item))
    if blockers:
        return _result(1, _limited(blockers), True)
    return _result(
        0, [f"바뀐 파일 {len(diff_files)}개가 모두 스타일·글자 전용 파일이고, 바뀐 줄이 글자·간격뿐이다"], True)
