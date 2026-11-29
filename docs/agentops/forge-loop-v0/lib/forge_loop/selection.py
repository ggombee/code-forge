"""기존 테스트 선택: 바뀐 파일에 닿는 것만 돌릴지, 전체를 돌릴지."""

from __future__ import annotations

import posixpath
import shlex
from typing import Any, Dict, List, Optional, Tuple

from .profile import DEFAULT_PROFILE, match_glob


def _result(mode: str, reason: str, files: List[str], command: Optional[str]) -> Dict[str, Any]:
    return {"mode": mode, "reason": reason, "files": files, "command": command}


def _command(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value.strip() else None


def _matches(path: str, pattern: str) -> bool:
    if match_glob(path, pattern):
        return True
    # `/`가 없는 무늬는 깊이와 무관하게 파일 이름에 맞아야 한다(apps/web/package.json).
    return "/" not in pattern and match_glob(posixpath.basename(path.replace("\\", "/")), pattern)


def _first_full_match(files: List[str], patterns: List[Any]) -> Optional[Tuple[str, str]]:
    for path in files:
        for pattern in patterns:
            if isinstance(pattern, str) and pattern and _matches(path, pattern):
                return path, pattern
    return None


def _as_argument(path: str) -> str:
    # `-`로 시작하는 경로는 실행 도구가 옵션으로 읽는다(`--help`라는 파일이 도움말을 띄우고 종료 0).
    return shlex.quote("./" + path if path.startswith("-") else path)


def decide(changed: Optional[List[str]], profile: Dict[str, Any]) -> Dict[str, Any]:
    """바뀐 파일 목록으로 `related`·`full`·`none`을 고른다. 불확실하면 `full`."""
    defaults = DEFAULT_PROFILE["selection"]
    config = profile.get("selection") or {}
    full = _command(config.get("full"))
    related = _command(config.get("related"))
    full_when = config.get("full_when", defaults["full_when"])
    if not isinstance(full_when, list):
        full_when = defaults["full_when"]
    max_files = config.get("max_files", defaults["max_files"])
    if isinstance(max_files, bool) or not isinstance(max_files, int):
        max_files = defaults["max_files"]
    test_globs = config.get("test_globs", defaults["test_globs"])
    if not isinstance(test_globs, list):
        test_globs = defaults["test_globs"]
    test_globs = [pattern for pattern in test_globs if isinstance(pattern, str) and pattern]

    if changed is None:
        return _result("full", "바뀐 파일을 알 수 없어 전체를 돌린다", [], full)
    files = list(changed)

    hit = _first_full_match(files, full_when)
    if hit is not None:
        return _result("full", f"{hit[0]} 파일이 전체 실행 무늬 「{hit[1]}」에 맞아 전체를 돌린다", files, full)
    if len(files) > max_files:
        return _result("full", f"바뀐 파일이 {len(files)}개로 상한 {max_files}개를 넘어 전체를 돌린다", files, full)
    if not files:
        return _result("none", "바뀐 파일이 없어 돌릴 것이 없다", files, None)

    if related is None:
        return _result(
            "full", "프로필에 닿는 테스트만 돌리는 명령(selection.related)이 없어 전체를 돌린다", files, full)
    reason = f"바뀐 파일 {len(files)}개(상한 {max_files}개)가 전체 실행 무늬에 맞지 않아 닿는 테스트만 돌린다"
    if test_globs:
        # 실행 도구가 테스트 파일만 받는다. 소스 경로를 넘기면 테스트 0개로 「통과」한다.
        sources = [path for path in files if not any(_matches(path, pattern) for pattern in test_globs)]
        if sources:
            which = f"{sources[0]} 파일이" if len(sources) == 1 else f"{sources[0]} 등 {len(sources)}개 파일이"
            return _result(
                "full",
                f"{which} 테스트 무늬({', '.join(test_globs)})에 맞지 않는다. "
                "소스가 바뀌면 닿는 테스트를 찾을 방법이 없어 전체를 돌린다",
                files, full)
        reason = f"바뀐 파일 {len(files)}개(상한 {max_files}개)가 모두 테스트 파일이라 그 파일만 돌린다"
    command = related.replace("{files}", " ".join(_as_argument(path) for path in files))
    return _result("related", reason, files, command)
