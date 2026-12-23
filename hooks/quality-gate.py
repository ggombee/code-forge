"""Claude Stop payload, output and state adapter for the reusable checker."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "lib"))
from quality_gate import Gate  # noqa: E402
from plan_only import active as plan_only_active  # noqa: E402
from runtime import git, project_root, safe_path  # noqa: E402
from state_io import file_lock  # noqa: E402


def encode(data):
    return json.dumps(data, ensure_ascii=True, separators=(",", ":"))


def emit(event):
    if os.environ.get("FORGE_OUTPUT") == "json":
        print(encode(event), file=sys.stderr)
    else:
        print("[quality-gate:{type}] {status}: {detail}".format(**event), file=sys.stderr)


def emit_route(root, data):
    binary = PLUGIN_ROOT / "bin/forge"
    result = subprocess.run([str(binary), "emit-event"], cwd=root,
                            input=encode(dict(data, producer="quality-gate")),
                            text=True, capture_output=True, timeout=5)
    if result.returncode:
        emit(dict(type="runtime", status="warn", detail="route update failed: " + result.stderr.strip()))


def record(root, result, session_id):
    state = root / ".claude/state"
    flag = state / "reflect.flag"
    log = state / "quality.jsonl"
    lock = state / ".quality.jsonl.lock"  # session-init.sh holds it while it moves old rows out
    for path in (state, flag, log, lock, state / "route.json", state / ".route.json.tmp"):
        if not safe_path(root, path):
            raise ValueError("unsafe state path: " + str(path))
    state.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    events = list(result["events"])
    failed = sorted({e["type"] for e in events if e["status"] == "fail"})
    if result["status"] == "fail":
        flag.write_text("# REFLECT REQUIRED — 이전 턴 품질 검증 실패\n"
                        "# 명시적 확인: ack: <이유>\n---\n"
                        + "timestamp: " + timestamp + "\nsession_id: " + json.dumps(session_id) + "\n"
                        + "failed_blocks:\n" + "".join("  - " + name + "\n" for name in failed)
                        + "failed_files:\n" + "".join("  - " + json.dumps(f) + "\n" for f in result["changed_files"])
                        + "---\n")
    elif result["status"] == "pass" and flag.is_file():
        flag.unlink()
        events.append(dict(type="reflect", status="pass", detail="REFLECT flag 해제 — 품질 검증 통과"))
    with file_lock(lock, timeout=10), log.open("a") as stream:
        for event in events:
            stream.write(encode(dict(event, ts=timestamp, sid=session_id)) + "\n")
    for event in events:
        emit(event)
    blocks = sorted({e["type"] for e in events if e["status"] in {"warn", "fail"}})
    emit_route(root, {"last_gate": {"status": result["status"], "blocks": " ".join(blocks)}})
    if result["changed_files"]:
        progress = state / "progress.md"
        fresh = progress.is_file() and time.time() - progress.stat().st_mtime < 3600
        safe_session = session_id if re.fullmatch(r"[A-Za-z0-9_-]+", session_id) else hashlib.sha256(session_id.encode()).hexdigest()
        home = Path.home().resolve()
        marker = home / ".code-forge" / ("foreman-" + time.strftime("%Y%m%d") + "-" + safe_session + "-f3a-emit")
        if not fresh and not marker.exists():
            if not safe_path(home, marker):
                raise ValueError("unsafe wrapup marker")
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
            emit_route(root, {"wrapup_hint": {"ts": timestamp}})
            emit(dict(type="wrapup", status="warn", detail="변경 있음 + 기본 progress 미갱신 — 재개 시 기존 활성 체크포인트 또는 /handoff 확인"))


def main():
    try:
        raw = "" if sys.stdin.isatty() else sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise ValueError("Stop payload must be an object")
        cwd = payload.get("cwd", os.getcwd())
        root = project_root(os.fsdecode(git(cwd, "rev-parse", "--show-toplevel")).rstrip("\n"))
        session_id = payload.get("session_id") or os.environ.get("CLAUDE_SESSION_ID") or str(int(time.time()))
        if not isinstance(session_id, str):
            raise ValueError("invalid session_id")
        if plan_only_active(session_id):
            return 0
        result = Gate(root).check()
        record(root, result, session_id)
    except Exception as error:
        emit(dict(type="runtime", status="warn", detail=str(error)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
