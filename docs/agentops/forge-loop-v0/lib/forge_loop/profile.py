"""프로필(JSON) 읽기와 기본값, 경로 무늬 맞추기."""

from __future__ import annotations

import copy
import fnmatch
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_PROFILE: Dict[str, Any] = {
    "version": "v0",
    "data_dir": ".forge-loop",
    "root": None,
    "criteria": {"source": None, "id_pattern": None},
    "approval": {"require_seal": False, "required_from_grade": 2},
    "review": {"required_from_grade": None},
    "runners": {"unit": None, "integration": None, "e2e": None, "screen": None, "sweep": None},
    "markers": {
        "tc_regex": r"(?:tc|covers)\s*[:=]\s*((?:[A-Za-z0-9_.#-]*TC-[A-Za-z0-9_.-]+)"
                    r"(?:\s*,\s*[A-Za-z0-9_.#-]*TC-[A-Za-z0-9_.-]+)*)",
        "by": "comment",
    },
    "forbidden": [
        {"id": "focused-test", "pattern": r"\b(?:test|it|describe)\s*\.\s*only\s*\(",
         "message": "일부 테스트만 도는 표식이 남아 있다"},
        {"id": "skipped-test", "pattern": r"\b(?:test|it|describe)\s*\.\s*(?:skip|fixme|todo)\s*\(",
         "message": "건너뛰는 테스트가 있다"},
        {"id": "skip-option", "pattern": r"\{[^}]*\b(?:skip|only|todo)\s*:\s*true",
         "message": "옵션으로 건너뛰거나 일부만 도는 테스트가 있다"},
        {"id": "py-skip", "pattern": r"@\s*(?:unittest\s*\.\s*skip|pytest\s*\.\s*mark\s*\.\s*(?:skip|xfail))",
         "message": "건너뛰는 테스트가 있다"},
        {"id": "fixed-wait", "pattern": r"waitForTimeout\s*\(", "message": "고정 대기를 쓴다"},
    ],
    "selection": {
        "related": None,
        "full": None,
        "max_files": 150,
        "full_when": ["package.json", "*.config.*", "**/messages/**", "**/packages/**"],
        "test_globs": [],
        "empty_run_pattern": None,
    },
    "risk_paths": [],
    "presentation": {"extensions": [".css", ".scss"], "text_only_extensions": []},
    "skills": {},
    "spec_dir": None,
    "publish": {},
}

LEDGER_FILE = "ledger.jsonl"
MARKER_SOURCES = ("comment", "command")


def _type_name(value: Any) -> str:
    if isinstance(value, dict):
        return "객체"
    if isinstance(value, list):
        return "목록"
    if isinstance(value, bool):
        return "참·거짓"
    if isinstance(value, (int, float)):
        return "수"
    if isinstance(value, str):
        return "글자"
    return "null"


def _merge(base: Any, override: Any, where: str) -> Any:
    """기본값 위에 프로필 값을 얹는다. 객체는 키별로 합치고, 목록과 낱값은 통째로 바꾼다.

    기본값과 모양이 다른 값은 조용히 받지 않는다. 뒤에서 쓰는 쪽이 엉뚱한 곳에서 죽기 때문이다.
    """
    if base is None:
        return copy.deepcopy(override)
    if override is None:
        if isinstance(base, (dict, list)):
            return copy.deepcopy(base)
        raise ValueError(f"프로필의 {where}는 {_type_name(base)}여야 한다(적힌 값: null)")
    if isinstance(base, dict):
        if not isinstance(override, dict):
            raise ValueError(f"프로필의 {where}는 객체여야 한다(적힌 값: {_type_name(override)})")
        merged = copy.deepcopy(base)
        for key, value in override.items():
            child = f"{where}.{key}" if where else str(key)
            merged[key] = _merge(base[key], value, child) if key in base else copy.deepcopy(value)
        return merged
    same_kind = (
        isinstance(override, bool) if isinstance(base, bool)
        else isinstance(override, type(base)) and not isinstance(override, bool)
    )
    if not same_kind:
        raise ValueError(f"프로필의 {where}는 {_type_name(base)}여야 한다(적힌 값: {_type_name(override)})")
    return copy.deepcopy(override)


def _check_open_values(merged: Dict[str, Any]) -> None:
    """기본값이 `null`이라 `_merge`가 모양을 보지 못하는 칸과, 허용 값이 정해진 칸을 본다."""
    root = merged.get("root")
    if root is not None and (not isinstance(root, str) or not root.strip()):
        raise ValueError(f"프로필의 root는 비어 있지 않은 글자이거나 null이어야 한다(적힌 값: {_type_name(root)})")
    grade = merged["review"].get("required_from_grade")
    if grade is not None and (isinstance(grade, bool) or not isinstance(grade, int)):
        raise ValueError(
            f"프로필의 review.required_from_grade는 정수이거나 null이어야 한다(적힌 값: {_type_name(grade)})")
    by = merged["markers"].get("by")
    if by not in MARKER_SOURCES:
        raise ValueError(f"프로필의 markers.by는 {', '.join(MARKER_SOURCES)} 중 하나여야 한다(적힌 값: {by!r})")
    pattern = merged["selection"].get("empty_run_pattern")
    if pattern is not None and not isinstance(pattern, str):
        raise ValueError(
            f"프로필의 selection.empty_run_pattern은 글자이거나 null이어야 한다(적힌 값: {_type_name(pattern)})")


def load_profile(path: Optional[str]) -> dict:
    """프로필을 읽어 기본값과 깊게 합친다. `None`이거나 파일이 없으면 기본값.

    파일이 있는데 JSON이 깨졌거나 모양이 다르면 `ValueError`. 기본값으로 넘어가면
    프로젝트가 적어 둔 금지 패턴·위험 경로가 말없이 빠지기 때문이다.
    """
    if path is None or not os.path.isfile(path):
        return copy.deepcopy(DEFAULT_PROFILE)
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            loaded = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"프로필을 읽을 수 없다({path}): {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValueError(f"프로필의 맨 위는 객체여야 한다({path})")
    merged = _merge(DEFAULT_PROFILE, loaded, "")
    _check_open_values(merged)
    # 자동 등록 프로필에만 요청 예외를 연다. 복사본·다른 작업·엄격한 설정은 제외한다.
    approval = merged["approval"]
    key = approval.pop("local_request", None)
    merged.pop("_local_binding", None)
    if (isinstance(key, str) and approval == {"require_seal": True, "required_from_grade": 2}
            and not merged["risk_paths"] and not merged["selection"]["full"] and merged["data_dir"] == "data"):
        from . import activation
        profile = Path(path).absolute()
        directory = profile.parent
        folder = directory.parent
        if folder.name == key and profile.resolve() == profile and activation.belongs(
                activation.state_dir(project_root(merged, str(directory))), str(folder)):
            # 마감 뒤 active.json이 사라져도 같은 작업의 과거 판정을 재현한다.
            if profile.name == "profile.json":
                merged["_local_binding"] = {"request": key, "work": directory.name,
                                            "spec": str(directory / f"{directory.name}.md")}
    profile = Path(path).absolute()
    receipt = profile.parent / 'authorization.json'
    if (profile.name == 'profile.json' and (receipt.exists() or receipt.is_symlink())
            and approval == {'require_seal': True, 'required_from_grade': 2}
            and not merged['risk_paths'] and not merged['selection']['full']):
        from . import activation, delegation
        binding = merged.pop('_local_binding', None)
        resolved = delegation.resolve(profile, activation.state_dir(project_root(merged, str(profile.parent))), binding, merged)
        if resolved:
            merged['_local_binding'] = resolved
    return merged


def approval_policy(profile: dict) -> dict:
    approval = profile.get("approval") if isinstance(profile.get("approval"), dict) else {}
    grade = approval.get("required_from_grade", 0)
    rules = {"require_seal": bool(approval.get("require_seal")),
             "approval_from_grade": grade if isinstance(grade, int) and not isinstance(grade, bool) else 0}
    if profile.get("_local_binding"):
        rules["local_binding"] = profile["_local_binding"]
    return rules


def ledger_path(profile: dict, profile_dir: str) -> str:
    """기록 파일의 위치: `<profile_dir>/<data_dir>/ledger.jsonl`. `data_dir`이 절대 경로면 그대로 쓴다.

    `profile_dir`은 프로필 파일이 있는 폴더다. 프로젝트 폴더(`root`)가 다른 곳이어도 기록은 프로필 곁에 남는다.
    """
    data_dir = profile.get("data_dir") or DEFAULT_PROFILE["data_dir"]
    return os.path.join(profile_dir, data_dir, LEDGER_FILE)


def project_root(profile: dict, profile_dir: str) -> str:
    """프로젝트 폴더의 실제 경로. 명령이 도는 곳이자 git을 보는 곳이고, 기록에 적는 상대 경로의 기준이다.

    `root`가 상대 경로면 프로필 파일이 있는 폴더 기준이고, 없으면 그 폴더 자체다. 폴더가 정말 있는지는 부르는 쪽이 본다.
    """
    root = profile.get("root")
    return os.path.realpath(os.path.join(profile_dir, root) if root else profile_dir)


def _segments(text: str) -> List[str]:
    return [part for part in text.replace("\\", "/").split("/") if part not in ("", ".")]


def _match_segments(names: List[str], patterns: List[str]) -> bool:
    memo: Dict[Tuple[int, int], bool] = {}

    def walk(name_at: int, pattern_at: int) -> bool:
        key = (name_at, pattern_at)
        if key in memo:
            return memo[key]
        if pattern_at == len(patterns):
            result = name_at == len(names)
        elif patterns[pattern_at] == "**":
            result = any(walk(next_at, pattern_at + 1) for next_at in range(name_at, len(names) + 1))
        else:
            result = (name_at < len(names)
                      and fnmatch.fnmatchcase(names[name_at], patterns[pattern_at])
                      and walk(name_at + 1, pattern_at + 1))
        memo[key] = result
        return result

    return walk(0, 0)


def match_glob(path: str, pattern: str) -> bool:
    """경로가 무늬에 맞는지 본다. `fnmatch` 규칙에 `**`를 더했다.

    - `*` `?` `[...]`는 폴더 하나 안에서만 맞는다(`/`를 넘지 않는다). 대소문자를 가린다.
    - `**`는 폴더 0개 이상에 맞는다.
    - `/`가 없는 무늬(`package.json`, `*.config.*`)는 어느 깊이에서든 파일 이름에 맞춘다.
    - `/`가 있는 무늬(`src/*.js`)는 맨 위 폴더부터 맞춘다. `/`로 끝나면 그 폴더 아래 전부다.
    """
    names = _segments(path)
    text = pattern.strip().replace("\\", "/")
    if not names or not text:
        return False
    anchored = "/" in text.rstrip("/")
    patterns = _segments(text)
    if text.endswith("/"):
        patterns.append("**")
    if not anchored:
        patterns.insert(0, "**")
    collapsed: List[str] = []
    for part in patterns:
        if part == "**" and collapsed and collapsed[-1] == "**":
            continue
        collapsed.append(part)
    return _match_segments(names, collapsed)
