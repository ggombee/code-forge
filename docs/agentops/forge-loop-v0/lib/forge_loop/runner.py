"""명령을 실제로 돌리고 출력을 증거 파일로 남긴다. `run`·`verify`가 함께 쓴다."""
from __future__ import annotations

import datetime
import hashlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from typing import Any, Optional, Tuple


class _Interrupted(Exception):
    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


def _end_group(process: subprocess.Popen) -> None:
    # 셸만 끝내면 그 아래 프로세스가 남는다. 새 세션으로 띄웠으므로 그룹 전체를 끝낸다.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def execute(command: str, timeout: int, cwd: Optional[str] = None) -> Tuple[str, Optional[int], bytes]:
    """명령을 돌려 (결과, 종료 코드, 출력)을 돌려준다.

    0이 아닌 종료 가운데 「실행하지 못함」(126·127)과 신호 종료(128 이상, 음수)는
    검사가 실패한 것이 아니라 판정하지 못한 것이므로 `error`다.
    """
    try:
        process = subprocess.Popen(
            command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True, cwd=cwd,
        )
    except OSError as error:
        return "error", None, f"실행하지 못했다: {error}\n".encode("utf-8")

    def stop(signum: int, _frame: Any) -> None:
        raise _Interrupted(signum)

    # 이 도구가 끝내라는 신호를 받고 그냥 죽으면 돌리던 명령이 남는다. 받아서 그룹을 끝낸 뒤 끝난다.
    previous: dict = {}
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            previous[signum] = signal.signal(signum, stop)
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _end_group(process)
        output, _ = process.communicate()
        return "error", None, output + f"\n시간 초과({timeout}초)\n".encode("utf-8")
    except _Interrupted as interrupted:
        _end_group(process)
        process.wait()
        raise SystemExit(128 + interrupted.signum) from None
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        _end_group(process)
    code = process.returncode
    if code == 0:
        return "pass", code, output
    if code in (126, 127) or code >= 128 or code < 0:
        return "error", code, output
    return "fail", code, output


def safe_name(text: str) -> str:
    """파일 이름에 쓸 수 있는 글자만 남긴다. 명세에서 온 글자에 경로 구분자가 섞이면 폴더 밖에 쓰게 된다."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", text).lstrip(".") or "work"


def _stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def save_evidence(evidence_dir: str, base_dir: str, work: str, label: str, command: str,
                  output: bytes, exit_code: Optional[int]) -> str:
    """출력을 증거 폴더에 겹치지 않는 이름으로 저장하고 `base_dir` 기준 경로를 돌려준다."""
    os.makedirs(evidence_dir, exist_ok=True)
    handle_fd, path = tempfile.mkstemp(
        prefix=f"{safe_name(work)}-{safe_name(label)}-{_stamp()}-", suffix=".log", dir=evidence_dir
    )
    with os.fdopen(handle_fd, "wb") as handle:
        handle.write(f"$ {command}\n".encode("utf-8"))
        handle.write(output)
        handle.write(f"\n[exit {exit_code}]\n".encode("utf-8"))
    os.chmod(path, 0o644)
    return os.path.relpath(path, base_dir)


def copy_evidence(evidence_dir: str, base_dir: str, work: str, label: str, source: str) -> Tuple[str, str]:
    """에이전트가 낸 증거 파일(화면 갈무리 등)을 증거 폴더로 복사한다. (경로, 내용 해시)를 돌려준다."""
    os.makedirs(evidence_dir, exist_ok=True)
    extension = os.path.splitext(source)[1]
    handle_fd, path = tempfile.mkstemp(
        prefix=f"{safe_name(work)}-{safe_name(label)}-{_stamp()}-",
        suffix=extension if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", extension) else "",
        dir=evidence_dir,
    )
    os.close(handle_fd)
    shutil.copyfile(source, path)
    os.chmod(path, 0o644)
    return os.path.relpath(path, base_dir), file_digest(path) or ""


def file_digest(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()[:16]
    except OSError:
        return None
