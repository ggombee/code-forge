"""현재 Git 워크트리의 활성 작업과 Stop 기록. 명령줄과 호스트 훅이 함께 쓴다."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
from contextlib import contextmanager


def state_dir(cwd: str) -> str | None:
    """호출한 폴더의 Git 디렉터리만 본다. 훅이 물려받은 다른 작업 폴더의 설정은 쓰지 않는다."""
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    try:
        result = subprocess.run(["git", "-C", cwd, "rev-parse", "--is-inside-work-tree", "--absolute-git-dir"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    inside, _, git_dir = result.stdout.partition(b"\n")
    if result.returncode or inside != b"true" or not git_dir:
        return None
    folder = os.path.join(os.fsdecode(git_dir.removesuffix(b"\n")), "forge-loop")
    return None if os.path.islink(folder) else folder


def load_json(path: str, default: dict) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict) else default


@contextmanager
def locked(folder: str):
    """확인과 삭제 사이에 다른 작업이 활성화되지 않도록 교체되지 않는 폴더를 잠근다."""
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def deactivate(folder: str, expected: dict | None = None) -> None:
    """명시적으로 끌 때만 대조를 생략한다."""
    if not os.path.isdir(folder):
        return
    with locked(folder):
        path = os.path.join(folder, "active.json")
        if expected is not None:
            if not os.path.isfile(path) or os.path.islink(path):
                return
            active = load_json(path, {})
            if any(active.get(key) != value for key, value in expected.items()):
                return
        for target in (os.path.join(folder, "stop-blocks.json"), path):
            try:
                os.remove(target)
            except FileNotFoundError:
                pass
