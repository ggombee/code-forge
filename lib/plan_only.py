"""Correlate Claude prompt and Stop payloads without writing project state."""
import json
import os
from hashlib import sha256
from pathlib import Path
import re
import stat
import sys
import tempfile


START = re.compile(r"^\s*/(?:code-forge:)?start\s")
PLAN_ONLY = re.compile(r"\s--plan-only(?:\s|$)")


def marker(session_id):
    if not isinstance(session_id, str) or not session_id:
        return None
    key = sha256(session_id.encode()).hexdigest()
    return Path(tempfile.gettempdir()) / f"code-forge-plan-only-{os.getuid()}-{key}"


def active(session_id):
    path = marker(session_id)
    if path is None:
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()


def submit(payload):
    prompt = payload.get("prompt")
    plan_only = isinstance(prompt, str) and START.search(prompt) and PLAN_ONLY.search(prompt)
    session_id = payload.get("session_id")
    path = marker(session_id)
    if path is not None:
        if plan_only:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                if not active(session_id):
                    raise
            else:
                os.close(fd)
        else:
            # Multiple Stop dispatches may belong to the same turn. Clear only
            # on the next submitted prompt, not on the first Stop.
            path.unlink(missing_ok=True)
    return 10 if plan_only else 0


if __name__ == "__main__":
    sys.exit(submit(json.load(sys.stdin)))
