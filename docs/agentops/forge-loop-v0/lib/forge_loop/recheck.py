"""통과 재확인: 기댓값을 틀리게 바꿨을 때 검사가 실제로 실패하는지 본다."""
from __future__ import annotations

import contextlib
import decimal
import fcntl
import hashlib
import os
import re
import signal
import stat
import subprocess
import tempfile
import threading
import time
import warnings
from typing import Any, Iterator, NamedTuple, Optional, Pattern

MARK = "__forge_loop__"

_EXPECT_MATCHERS = (
    "toBe",
    "toEqual",
    "toStrictEqual",
    "toHaveLength",
    "toHaveCount",
    "toHaveText",
    "toContain",
)
_JS_EXPECT = re.compile(r"\.(%s)\s*\(" % "|".join(_EXPECT_MATCHERS))
_JS_ASSERT = re.compile(r"assert\s*\.\s*(equal|strictEqual|deepStrictEqual)\s*\(")
_PY_ASSERT = re.compile(r"assertEqual\s*\(")
_NEGATED = re.compile(r"\.\s*not\s*\Z")
_PY_KEYWORD_ARG = re.compile(r"[A-Za-z_]\w*\s*=(?!=)")
_PY_STRING_PREFIX = re.compile(r"(?:[rR][bB]?|[bB][rR]?|[uU])?")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9_]*)(\.[0-9]+)?\Z")
_REGEX_BEFORE_CHARS = "(,=:[!&|?{};+-*%~^\n\r"
_REGEX_BEFORE_WORDS = frozenset(
    ("return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "do", "else", "yield", "await")
)
_VERDICTS = {"fail": "killed", "pass": "survived", "error": "error"}
_STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
# 명령을 끝낸 뒤 그 명령이 낳은 프로세스가 사라지기를 기다리는 한도(초)
_GROUP_EXIT_WAIT = 5.0

# 호출의 몇 번째 인자가 기댓값인가
_FIRST = 0
_SECOND = 1


class RestoreError(OSError):
    """원본을 되돌리지 못했다. `backup_path`에 원본 보관본이 남아 있다."""

    def __init__(self, path: str, backup_path: str, reason: str) -> None:
        super().__init__(f"원본을 되돌리지 못했다: {path} ({reason}). 원본 보관본: {backup_path}")
        self.path = path
        self.backup_path = backup_path


def find_mutants(source: str, lang: str = "js") -> list[dict]:
    py = lang.lower() in ("py", "python")
    mutants: list[dict] = []
    index, size = 0, len(source)
    while index < size:
        after = _skip_noncode(source, index, py)
        if after > index:
            index = after
            continue
        call = _match_call(source, index, py)
        if call is not None:
            matcher, args_start, position = call
            span = _expected_span(source, _split_args(source, args_start, py), position, py)
            if span is not None:
                start, end = span
                original = source[start:end]
                mutated = _mutate_literal(original, py)
                if mutated is not None:
                    mutants.append(
                        {
                            "line": source.count("\n", 0, start) + 1,
                            "matcher": matcher,
                            "original": original,
                            "mutated": mutated,
                            "source": source[:start] + mutated + source[end:],
                        }
                    )
        index += 1
    return mutants


def run(
    test_file: str,
    cmd: str,
    max_mutants: int = 5,
    lang: Optional[str] = None,
    timeout: int = 120,
    cwd: Optional[str] = None,
    empty_run: Optional[Pattern[str]] = None,
) -> dict:
    """변이마다 파일을 그 자리에서 바꿔 `cmd`를 돌리고, 어떤 길로 끝나든 원본(내용·권한·수정 시각)으로 되돌린다.

    같은 파일의 재확인이 이미 돌고 있거나, 대상이 심볼릭 링크이거나 하드 링크가 둘 이상이면
    아무것도 건드리지 않고 `ValueError`.
    도는 동안 누가 파일을 고쳤으면 그 내용을 임시 폴더에 보관하고 결과의 `conflict`에 경로를 적는다.
    0이 아닌 종료가 그 단언의 실패 때문인지는 가리지 못한다.

    `cmd`는 `cwd`에서 돈다(`None`이면 지금 폴더). `test_file`은 부르는 쪽의 지금 폴더 기준 그대로다.
    `empty_run`은 「테스트가 하나도 돌지 않았다」는 출력의 무늬다. 맞으면 종료 코드가 무엇이든 그 실행은 `error`다
    (0건 돈 실행의 0이 아닌 종료를 「변이를 잡았다」로 읽지 않는다).
    """
    if lang is None:
        lang = "py" if os.path.splitext(test_file)[1].lower() == ".py" else "js"
    # 신호 쪽을 바깥에 둔다: 잠금까지 푼 뒤에 받은 신호를 넘긴다
    with _StopSignals() as stop, _locked(test_file):
        return _recheck(test_file, cmd, max(max_mutants, 0), lang, timeout, stop, cwd, empty_run)


class _Kept(NamedTuple):
    """되돌리는 데 필요한 것. `backup`은 메모리 밖에 둔 원본 보관본의 경로다."""

    path: str
    original: bytes
    mode: int
    atime_ns: int
    mtime_ns: int
    backup: str


def _recheck(test_file: str, cmd: str, limit: int, lang: str, timeout: int, stop: _StopSignals,
             cwd: Optional[str] = None, empty_run: Optional[Pattern[str]] = None) -> dict:
    original, info = _read_original(test_file)
    try:
        text = original.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"UTF-8로 읽을 수 없는 파일이다: {test_file}") from error

    summary = {"killed": 0, "survived": 0, "error": 0, "skipped": 0}
    result: dict = {"file": test_file, "baseline": "fail", "mutants": [], "summary": summary}
    backup = _keep("recheck", test_file, original)
    kept = _Kept(test_file, original, stat.S_IMODE(info.st_mode), info.st_atime_ns, info.st_mtime_ns, backup)
    written: Optional[bytes] = None
    finished = False
    try:
        outcome = _execute(cmd, timeout, stop, cwd, empty_run)
        _, aside = _settle(kept, None)
        if outcome == "pass":
            result["baseline"] = "pass"
            mutants = find_mutants(text, lang)
            for index, mutant in enumerate(mutants):
                # 누가 파일을 고치고 있으면 그 위에 변이를 더 쓰지 않는다
                if index >= limit or aside is not None:
                    summary["skipped"] = len(mutants) - index
                    break
                written = mutant["source"].encode("utf-8")
                _write_mutant(kept, written)
                outcome = _execute(cmd, timeout, stop, cwd, empty_run)
                intact, aside = _settle(kept, written)
                written = None
                # 끝났을 때 파일이 우리가 둔 그대로가 아니면 종료 코드는 그 변이에 대해 아무것도 말해 주지 않는다
                verdict = _VERDICTS[outcome] if intact else "error"
                summary[verdict] += 1
                result["mutants"].append(
                    {
                        "line": mutant["line"],
                        "matcher": mutant["matcher"],
                        "original": mutant["original"],
                        "mutated": mutant["mutated"],
                        "verdict": verdict,
                    }
                )
        if aside is not None:
            result["conflict"] = aside
        finished = True
        return result
    finally:
        # 정상으로 끝났으면 이미 되돌린 뒤라 확인만 한다. 예외·신호로 나가는 길에서는 여기서 되돌린다
        _, late = _settle(kept, written)
        # 여기까지 왔으면 원본과 같다는 것을 확인한 뒤다. 되돌리지 못했으면 위에서 예외가 나고 보관본이 남는다
        _discard(kept.backup)
        if late is not None:
            result.setdefault("conflict", late)
            if not finished:
                # 결과를 돌려주지 못하는 길이라, 보관한 곳을 알릴 방법이 이것뿐이다
                warnings.warn(f"도는 동안 누가 고친 내용을 보관했다: {late}", RuntimeWarning, stacklevel=3)


# ---------------------------------------------------------------------------
# 본문 따라가기
# ---------------------------------------------------------------------------


def _skip_noncode(source: str, index: int, py: bool) -> int:
    """index에서 문자열·주석·정규식 리터럴이 시작하면 그 끝을, 아니면 index를 돌려준다."""
    char = source[index]
    if py:
        if char == "#":
            return _line_end(source, index)
        if char in "'\"":
            return _scan_string(source, index, py)[0]
        return index
    if char in "'\"`":
        return _scan_string(source, index, py)[0]
    if char == "/":
        following = source[index + 1 : index + 2]
        if following == "/":
            return _line_end(source, index)
        if following == "*":
            close = source.find("*/", index + 2)
            return len(source) if close < 0 else close + 2
        return _regex_end(source, index)
    return index


def _line_end(source: str, index: int) -> int:
    end = source.find("\n", index)
    return len(source) if end < 0 else end


def _scan_string(source: str, index: int, py: bool) -> tuple[int, bool, bool]:
    """여는 따옴표 자리에서 시작해 (끝 다음 자리, 제대로 닫혔는가, 보간이 있는가)를 돌려준다."""
    quote = source[index]
    size = len(source)
    if py and source.startswith(quote * 3, index):
        cursor = index + 3
        while cursor < size:
            if source[cursor] == "\\":
                cursor += 2
            elif source.startswith(quote * 3, cursor):
                return cursor + 3, True, False
            else:
                cursor += 1
        return size, False, False
    interpolated = False
    cursor = index + 1
    while cursor < size:
        char = source[cursor]
        if char == "\\":
            cursor += 2
        elif char == quote:
            return cursor + 1, True, interpolated
        elif quote == "`" and char == "$" and source.startswith("{", cursor + 1):
            interpolated = True
            cursor = _skip_interpolation(source, cursor + 2)
        elif quote != "`" and char == "\n":
            # 닫히지 않은 따옴표(산문 속 아포스트로피 등)가 뒤의 줄까지 삼키지 않게 줄 끝에서 끊는다
            return cursor, False, False
        else:
            cursor += 1
    return size, False, interpolated


def _skip_interpolation(source: str, index: int) -> int:
    """`${` 다음 자리에서 시작해 짝이 맞는 `}` 다음 자리를 돌려준다."""
    depth = 0
    size = len(source)
    while index < size:
        after = _skip_noncode(source, index, False)
        if after > index:
            index = after
            continue
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            if depth == 0:
                return index + 1
            depth -= 1
        index += 1
    return size


def _regex_end(source: str, index: int) -> int:
    """`/`가 정규식 리터럴의 시작이면 그 끝을, 나눗셈이면 index를 돌려준다.

    정규식 안의 따옴표를 문자열의 시작으로 잘못 읽지 않으려고 구분한다.
    """
    before = index - 1
    while before >= 0 and source[before] in " \t":
        before -= 1
    if before >= 0 and source[before] not in _REGEX_BEFORE_CHARS:
        word_start = before
        while word_start >= 0 and _is_identifier_char(source[word_start]):
            word_start -= 1
        if source[word_start + 1 : before + 1] not in _REGEX_BEFORE_WORDS:
            return index
    in_class = False
    cursor = index + 1
    size = len(source)
    while cursor < size:
        char = source[cursor]
        if char == "\n":
            return index
        if char == "\\":
            cursor += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
        elif char == "/":
            return cursor + 1
        cursor += 1
    return index


def _is_identifier_char(char: str) -> bool:
    return char.isalnum() or char in "_$"


# ---------------------------------------------------------------------------
# 단언 찾기
# ---------------------------------------------------------------------------


def _match_call(source: str, index: int, py: bool) -> Optional[tuple[str, int, int]]:
    """index에서 단언 호출이 시작하면 (matcher, 인자가 시작하는 자리, 기댓값의 위치)를 돌려준다."""
    char = source[index]
    if char == "." and not py:
        found = _JS_EXPECT.match(source, index)
        # `.not.toBe(3)`은 기댓값을 4로 바꿔도 여전히 통과하므로, 바꿔 보는 것이 아무것도 말해 주지 않는다
        if found is not None and not _NEGATED.search(source, max(index - 40, 0), index):
            return found.group(1), found.end(), _FIRST
        return None
    if char != "a" or (index > 0 and _is_identifier_char(source[index - 1])):
        return None
    if py:
        found = _PY_ASSERT.match(source, index)
        return ("assertEqual", found.end(), _SECOND) if found is not None else None
    found = _JS_ASSERT.match(source, index)
    return ("assert." + found.group(1), found.end(), _SECOND) if found is not None else None


def _split_args(source: str, index: int, py: bool) -> Optional[list[tuple[int, int]]]:
    """여는 괄호 다음 자리에서 시작해 맨 바깥 쉼표로 나눈 인자 범위들을 돌려준다. 짝이 안 맞으면 None."""
    spans: list[tuple[int, int]] = []
    depth = 0
    arg_start = index
    size = len(source)
    while index < size:
        after = _skip_noncode(source, index, py)
        if after > index:
            index = after
            continue
        char = source[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                if char != ")":
                    return None
                spans.append((arg_start, index))
                return spans
            depth -= 1
        elif char == "," and depth == 0:
            spans.append((arg_start, index))
            arg_start = index + 1
        index += 1
    return None


def _expected_span(
    source: str, spans: Optional[list[tuple[int, int]]], position: int, py: bool
) -> Optional[tuple[int, int]]:
    if spans is None:
        return None
    trimmed = [_trim(source, start, end) for start, end in spans]
    if trimmed[-1][0] == trimmed[-1][1]:
        trimmed.pop()  # 인자가 없거나 마지막에 쉼표가 붙은 경우
    texts = [source[start:end] for start, end in trimmed]
    # 펼침 인자가 있으면 몇 번째가 기댓값인지 알 수 없다
    if any(not text or text.startswith("*") or text.startswith("...") for text in texts):
        return None
    if py:
        trimmed = [span for span, text in zip(trimmed, texts) if not _PY_KEYWORD_ARG.match(text)]
    # 기댓값 뒤에는 설명·옵션 인자가 하나까지만 올 수 있다
    if len(trimmed) not in (position + 1, position + 2):
        return None
    return trimmed[position]


def _trim(source: str, start: int, end: int) -> tuple[int, int]:
    while start < end and source[start].isspace():
        start += 1
    while end > start and source[end - 1].isspace():
        end -= 1
    return start, end


# ---------------------------------------------------------------------------
# 리터럴 바꾸기
# ---------------------------------------------------------------------------


def _mutate_literal(text: str, py: bool) -> Optional[str]:
    truthy, falsy = ("True", "False") if py else ("true", "false")
    if text == truthy:
        return falsy
    if text == falsy:
        return truthy
    if _NUMBER.match(text):
        return _bump_number(text, py)
    return _mark_string(text, py)


def _bump_number(text: str, py: bool) -> Optional[str]:
    digits = text.replace("_", "")
    significant = sum(char.isdigit() for char in digits)
    if "." not in digits:
        # js의 숫자는 배정밀도라서 자릿수가 많으면 +1이 같은 값이 된다
        if not py and significant > 15:
            return None
        return str(int(digits) + 1)
    if significant > 15:
        return None
    return format(decimal.Decimal(digits) + 1, "f")


def _mark_string(text: str, py: bool) -> Optional[str]:
    start = _PY_STRING_PREFIX.match(text).end() if py else 0
    if start >= len(text) or text[start] not in ("'\"" if py else "'\"`"):
        return None
    end, closed, interpolated = _scan_string(text, start, py)
    if not closed or interpolated or end != len(text):
        return None
    width = 3 if py and text.startswith(text[start] * 3, start) else 1
    return text[:-width] + MARK + text[-width:]


# ---------------------------------------------------------------------------
# 실행과 복구
# ---------------------------------------------------------------------------


class _Stopped(BaseException):
    """끝내라는 신호를 받았다. `finally`의 복구를 거쳐 나가려고 예외로 바꾼 것이다."""


class _StopSignals:
    """`SIGTERM`·`SIGHUP`·`SIGINT`를 받아도 원본을 되돌린 뒤에 끝나게 한다.

    신호는 명령을 기다리는 동안에만 예외(`_Stopped`)가 된다. 파일을 쓰거나 되돌리는 도중에 오면
    적어만 두고 다음 명령을 띄우기 전에 멈춘다. 쓰다 만 파일로 끝나지 않게 하려는 것이다.
    나갈 때 이전 처리기를 되돌려 놓고, 받은 신호를 그 처리기에 다시 보낸다.
    """

    def __init__(self) -> None:
        self.received: Optional[int] = None
        self._waiting = False
        self._previous: dict[int, Any] = {}

    def __enter__(self) -> _StopSignals:
        # 처리기는 주 스레드에서만 바꿀 수 있다. 다른 스레드에서 돌 때 신호는 주 스레드의 몫이다
        if threading.current_thread() is threading.main_thread():
            for signum in _STOP_SIGNALS:
                previous = signal.getsignal(signum)
                # 무시하게 해 둔 신호는 계속 무시한다. None은 파이썬 밖에서 건 처리기라 되돌려 놓을 수 없다
                if previous is not None and previous != signal.SIG_IGN:
                    self._previous[signum] = previous
                    signal.signal(signum, self._handle)
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        for signum, previous in self._previous.items():
            signal.signal(signum, previous)
        # 되돌리지 못했다는 예외만은 신호보다 먼저다. 프로세스가 끝나 버리면 원본 보관본의 위치를 알릴 길이 없다
        if self.received is None or (exc_type is not None and issubclass(exc_type, RestoreError)):
            return
        if self._previous[self.received] is signal.default_int_handler:
            raise KeyboardInterrupt() from None
        os.kill(os.getpid(), self.received)
        # 이전 처리기가 프로세스를 끝내지 않았다(적어만 두는 처리기 등)
        raise SystemExit(128 + self.received) from None

    def _handle(self, signum: int, frame: Any) -> None:
        if self.received is None:
            self.received = signum
        if self._waiting:
            self._waiting = False
            raise _Stopped()

    def check(self) -> None:
        """받아 둔 신호가 있으면 지금 멈춘다."""
        if self.received is not None:
            self._waiting = False
            raise _Stopped()

    def arm(self) -> None:
        """이제부터는 신호가 오면 바로 멈춘다. 그 전에 와 있었으면 지금 멈춘다."""
        self._waiting = True
        self.check()

    def disarm(self) -> None:
        self._waiting = False


@contextlib.contextmanager
def _locked(path: str) -> Iterator[None]:
    """대상 파일마다 하나뿐인 잠금을 잡는다. 이미 잡혀 있으면 기다리지 않고 `ValueError`.

    두 실행이 겹치면 뒤에 온 쪽이 변이본을 원본으로 알고 보관했다가 그것으로 「되돌린다」.
    """
    key = hashlib.sha256(os.fsencode(os.path.realpath(path))).hexdigest()[:16]
    lock_path = os.path.join(tempfile.gettempdir(), f"forge-loop-recheck-{key}.lock")
    while True:
        descriptor = os.open(lock_path, os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # 앞선 실행이 나가면서 지운 파일을 잠갔을 수 있다. 그러면 같은 이름의 새 파일을 다른 실행이 잠근다
            if os.path.samestat(os.fstat(descriptor), os.stat(lock_path)):
                break
        except BlockingIOError:
            os.close(descriptor)
            raise ValueError(f"이 파일의 재확인이 이미 돌고 있다: {path}") from None
        except FileNotFoundError:
            pass
        except BaseException:
            os.close(descriptor)
            raise
        os.close(descriptor)
    try:
        yield
    finally:
        # 잠금을 쥔 채로 지운다. 풀고 나서 지우면 그 사이에 잠근 다른 실행의 잠금 파일을 지우게 된다
        try:
            os.unlink(lock_path)
        except OSError:
            pass
        os.close(descriptor)


def _execute(cmd: str, timeout: int, stop: _StopSignals, cwd: Optional[str] = None,
             empty_run: Optional[Pattern[str]] = None) -> str:
    """`pass`·`fail`·`error` 가운데 하나."""
    stop.check()
    # 바뀐 판의 바이트코드가 캐시에 남으면 다음 변이나 되돌린 원본이 그것으로 돌 수 있다
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    # 출력을 파이프로 받으면 손자 프로세스가 파이프를 쥐고 있는 동안 기다리게 된다. 출력을 봐야 할 때는 파일로 받는다.
    sink = tempfile.TemporaryFile() if empty_run is not None else None
    try:
        return _execute_into(cmd, timeout, stop, cwd, env, sink, empty_run)
    finally:
        if sink is not None:
            sink.close()


def _execute_into(cmd: str, timeout: int, stop: _StopSignals, cwd: Optional[str], env: dict,
                  sink: Any, empty_run: Optional[Pattern[str]]) -> str:
    try:
        # 새 세션으로 띄워야 명령이 낳은 프로세스까지 그룹째 끝낼 수 있다
        process = subprocess.Popen(
            cmd,
            shell=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if sink is None else sink,
            stderr=subprocess.DEVNULL if sink is None else subprocess.STDOUT,
            env=env,
            start_new_session=True,
            cwd=cwd,
        )
    except OSError:
        return "error"
    code: Optional[int] = None
    try:
        try:
            stop.arm()
            code = process.wait(timeout=timeout)
        finally:
            stop.disarm()
    except subprocess.TimeoutExpired:
        pass
    finally:
        _end_group(process)
    if sink is not None and empty_run is not None:
        sink.seek(0)
        # 테스트가 0건 돈 실행은 통과도 실패도 아니다. 그 변이를 잡았는지 말해 주지 않는다.
        if empty_run.search(sink.read().decode("utf-8", errors="replace")):
            return "error"
    if code == 0:
        return "pass"
    # 126·127은 셸이 명령을 실행하지 못한 것이고 128 이상과 음수는 신호로 죽은 것이다. 단언이 실패했다는 증거가 아니다
    if code is None or code in (126, 127) or code >= 128 or code < 0:
        return "error"
    return "fail"


def _end_group(process: subprocess.Popen) -> None:
    """명령이 낳은 프로세스를 모두 끝내고, 사라진 것을 본 뒤에 돌아온다.

    남겨 두면 되돌린 뒤에 파일을 다시 고칠 수 있다(`(sleep 2; echo x >> 파일) & wait`가 시간 초과로 끝난 경우).
    새 세션은 터미널의 Ctrl-C도 받지 못하므로, 끊겨서 나가는 길에도 여기서 끝내야 한다.
    """
    _kill_group(process.pid)
    process.wait()
    # 셸의 자식들은 우리가 거둘 수 없다. 그룹이 빌 때까지 본다
    deadline = time.monotonic() + _GROUP_EXIT_WAIT
    while _kill_group(process.pid) and time.monotonic() < deadline:
        time.sleep(0.01)


def _kill_group(group: int) -> bool:
    """그룹 전체에 SIGKILL을 보낸다. 받을 프로세스가 남아 있지 않으면 False."""
    try:
        os.killpg(group, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        # 좀비만 남은 그룹에 EPERM을 돌려주는 시스템이 있다
        return False
    return True


def _no_follow(path: str, flags: int) -> int:
    # `open`의 opener. 링크를 따라가면 그것이 가리키는 다른 파일을 읽고 쓰게 된다
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


def _read_original(path: str) -> tuple[bytes, os.stat_result]:
    try:
        with open(path, "rb", opener=_no_follow) as handle:
            original, info = handle.read(), os.fstat(handle.fileno())
    except OSError as error:
        if os.path.islink(path):
            raise ValueError(
                f"심볼릭 링크는 재확인하지 않는다. 링크가 가리키는 파일의 경로를 준다: {path}"
            ) from error
        raise
    # 그 자리에서 고쳐 쓰므로 다른 이름으로도 변이가 보이고, 그쪽에서 고친 것을 알아채지 못한다
    if info.st_nlink > 1:
        raise ValueError(f"하드 링크가 {info.st_nlink}개인 파일은 재확인하지 않는다(다른 경로로 같은 파일이 바뀔 수 있다): {path}")
    return original, info


def _keep(label: str, path: str, content: bytes) -> str:
    """내용을 시스템 임시 폴더에 따로 적어 두고 그 경로를 돌려준다."""
    descriptor, kept_at = tempfile.mkstemp(prefix=f"forge-loop-{label}-", suffix="-" + os.path.basename(path))
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(content)
    return kept_at


def _discard(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _seen(path: str) -> Optional[bytes]:
    """그 자리에 보통 파일이 있으면 그 내용. 없거나 링크·폴더처럼 다른 것이 놓여 있으면 None."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, "rb", opener=_no_follow) as handle:
            return handle.read()
    except OSError:
        return None


def _write_plain(path: str, data: bytes) -> None:
    """그 자리에 보통 파일로 쓴다. 링크처럼 다른 것이 놓여 있으면 따라가지 않고 지운 뒤 새로 만든다."""
    try:
        in_the_way = not stat.S_ISREG(os.lstat(path).st_mode)
    except FileNotFoundError:
        in_the_way = False
    if in_the_way:
        os.unlink(path)
    with open(path, "wb", opener=_no_follow) as handle:
        handle.write(data)


def _write_mutant(kept: _Kept, data: bytes) -> None:
    _write_plain(kept.path, data)
    # 초 단위 수정 시각과 크기로 캐시를 판단하는 도구(.pyc 등)가 원본의 캐시로 변이를 돌리지 않게 한다
    info = os.stat(kept.path)
    if info.st_mtime_ns // 10**9 == kept.mtime_ns // 10**9:
        os.utime(kept.path, ns=(info.st_atime_ns, kept.mtime_ns + 10**9))


def _settle(kept: _Kept, mutant: Optional[bytes]) -> tuple[bool, Optional[str]]:
    """명령이 끝난 뒤의 파일을 보고 원본으로 되돌린다.

    돌려주는 값은 (파일이 우리가 둔 그대로였는가, 남의 내용을 보관한 경로).
    변이를 돌린 뒤인데 원본으로 돌아가 있으면 명령이 파일을 되돌린 것이다. 그 명령은 변이를
    보지 못했을 수 있으므로 그대로였다고 하지 않는다(보관할 남의 내용은 없다).
    """
    seen = _seen(kept.path)
    aside = _restore(kept, mutant)
    intact = aside is None and seen is not None and seen == (kept.original if mutant is None else mutant)
    return intact, aside


def _restore(kept: _Kept, mutant: Optional[bytes]) -> Optional[str]:
    """내용·권한·수정 시각을 원본으로 되돌린다. 원본도 방금 쓴 변이도 아닌 내용은 덮어쓰기 전에 보관하고 그 경로를 돌려준다.

    쓰기 직전에 읽어 틈을 줄일 뿐이다. 그 읽기와 쓰기 사이에 바깥에서 고친 내용은 보관 없이 덮인다.
    """
    aside = None
    try:
        current = _seen(kept.path)
        if current != kept.original:
            if current is not None and current != mutant:
                try:
                    aside = _keep("conflict", kept.path, current)
                except OSError as error:
                    reason = f"남이 고친 내용을 보관하지 못해 덮어쓰지 않았다: {error}"
                    raise RestoreError(kept.path, kept.backup, reason) from error
            _write_plain(kept.path, kept.original)
        if stat.S_IMODE(os.lstat(kept.path).st_mode) != kept.mode:
            os.chmod(kept.path, kept.mode)
    except RestoreError:
        raise
    except OSError as error:
        raise RestoreError(kept.path, kept.backup, str(error)) from error
    if _seen(kept.path) != kept.original:
        raise RestoreError(kept.path, kept.backup, "되돌린 뒤의 내용이 원본과 다르다")
    try:
        # 내용을 확인한 읽기보다 뒤에 둔다. 수정 시각이 달라진 채로 두면 캐시·빌드 도구가 파일이 바뀐 것으로 본다
        if os.lstat(kept.path).st_mtime_ns != kept.mtime_ns:
            os.utime(kept.path, ns=(kept.atime_ns, kept.mtime_ns), follow_symlinks=False)
    except OSError as error:
        raise RestoreError(kept.path, kept.backup, f"수정 시각을 되돌리지 못했다: {error}") from error
    return aside
