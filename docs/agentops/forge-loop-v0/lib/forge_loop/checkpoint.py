"""활성 작업의 체크포인트. 명세와 기록은 읽기만 하며 사람 구역은 그대로 둔다."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

from . import activation

_HUMAN = "## 사람이 더한 것"


class WrongTarget(ValueError):
    """활성 작업이 아니므로 훅도 이 작업을 안내하면 안 된다."""


def active_for(state_dir: str | None, *, unrelated_to: dict | None = None) -> dict:
    if not state_dir:
        return {}
    path = os.path.join(state_dir, "active.json")
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return {}
    if not stat.S_ISREG(mode):
        raise WrongTarget("활성 표시가 일반 파일이 아니다")
    active = activation.load_json(path, {})
    work = active.get("work")
    if not isinstance(work, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", work):
        raise WrongTarget("활성 작업 번호를 확인할 수 없다")
    missing = None
    for key in ("profile", "spec"):
        path = active.get(key)
        if not isinstance(path, str) or path != os.path.realpath(path):
            raise WrongTarget(f"활성 {key} 실제 경로를 확인할 수 없다")
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):
                raise WrongTarget(f"활성 {key} 실제 경로를 확인할 수 없다")
        except FileNotFoundError:
            missing = key
    if missing:
        # Only an explicit, disjoint session pin can coexist with a lost legacy target.
        if (unrelated_to and set(active) == {"work", "profile", "spec"}
                and active["work"] != unrelated_to["work"]
                and {active["profile"], active["spec"]}.isdisjoint((unrelated_to["profile"], unrelated_to["spec"]))):
            return {}
        raise WrongTarget(f"활성 {missing} 실제 경로를 확인할 수 없다")
    return active


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@contextmanager
def _directory(folder: Path, read_only: bool):
    """경로의 각 성분을 열어 둔 부모 기준으로 다룬다. 중간 링크도 따라가지 않는다."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(folder.anchor, flags)
    try:
        for name in folder.parts[1:]:
            try:
                child = os.open(name, flags, dir_fd=fd)
            except FileNotFoundError:
                if read_only:
                    yield None
                    return
                os.mkdir(name, 0o700, dir_fd=fd)
                child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _split(old: bytes, rendered: str) -> tuple[bytes, bytes]:
    """기존 view 출력만 교체한다. 다른 명세·알 수 없는 본문은 덮어쓰지 않는다."""
    marker = re.search(rb"(?m)^" + _HUMAN.encode() + rb"[ \t]*\r?$", old)
    end = marker.start() if marker else len(old)
    machine = old[:end].rstrip(b"\r\n")
    lines = machine.decode().splitlines()
    expected = rendered.splitlines()
    if (lines[:4] != expected[:4]
            or [s for s in lines if s.startswith("#")] != [s for s in expected if s.startswith("#")]
            or lines[-2] != "### 다음 한 단계" or not lines[-1].startswith("- ")
            or any(s and not s.startswith("#") and not s.lstrip().startswith("- ") for s in lines)):
        raise ValueError("현재 작업의 체크포인트 형식이 아니다. 기존 파일을 보존한다")
    # 출력 마지막 개행까지만 도구 소유다. 사람 구역 앞의 빈 줄도 보존한다.
    size = len(machine) + (2 if old[len(machine):].startswith(b"\r\n") else 1)
    return old[:size], old[size:]


def _sync(path: Path, rendered: str, read_only: bool) -> bool:
    generated = rendered.encode()
    with _directory(path.parent, read_only) as folder:
        if folder is None:
            return False
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        except FileNotFoundError:
            prior = None
            tail = f"\n{_HUMAN}\n".encode()
        else:
            with os.fdopen(fd, "rb") as handle:
                prior = os.fstat(fd)
                if not stat.S_ISREG(prior.st_mode) or prior.st_nlink != 1:
                    raise ValueError("체크포인트가 독립된 일반 파일이 아니다")
                machine, tail = _split(handle.read(), rendered)
            if machine == generated:
                return True
        if read_only:
            return False
        temp = ".checkpoint-" + secrets.token_hex(12)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(generated)
                handle.write(tail)
            if prior is None:
                os.link(temp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
            else:
                now = os.stat(path.name, dir_fd=folder, follow_symlinks=False)
                if now.st_ino != prior.st_ino or now.st_ctime_ns != prior.st_ctime_ns:
                    raise ValueError("갱신 도중 체크포인트가 바뀌었다")
                os.replace(temp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
        finally:
            try:
                os.unlink(temp, dir_fd=folder)
            except FileNotFoundError:
                pass
    return True


def _feedback(loaded, records, ready):
    """Use actual verification outcomes, not prose in 'next' or old-version failures."""
    from . import stats, verify

    runs, _ = stats.partition_runs(loaded, records)
    gate = next((r for r in reversed(runs) if r.get("phase") == "gate"), {})
    latest = stats.latest_results(loaded, records)
    automated = [t["id"] for t in loaded.get("tcs", []) if t.get("id") and verify._runnable(t)]
    failures = {latest[k]["id"] for k in automated
                if latest.get(k, {}).get("outcome") in ("fail", "error") and latest[k].get("id")}
    if gate.get("outcome") in ("fail", "error") and gate.get("id"):
        failures.add(gate["id"])
    repeated = any(r.get("kind") == "friction" and r.get("candidate") and
                   failures.intersection(stats.as_list(r.get("from"))) for r in records)
    direct = ready["direct"]
    if failures:
        action = "repair"
    elif (direct["missing"] or direct["blocked"] or direct["failed"] or ready["review"]["state"] == "blocked") and all(
            latest.get(k, {}).get("outcome") == "pass" for k in automated):
        action = "hold"
    else:
        action = "proceed"
    return {"action": action, "runs": sorted(failures), "repeat": repeated}


def refresh(state_dir: str, active: dict, *, read_only: bool = False, feedback: bool = False) -> dict:
    from . import cli, flow, ledger, spec, stats, views

    with activation.locked(state_dir):
        if active_for(state_dir) != active:
            raise WrongTarget("활성 작업이 바뀌었다")
        try:
            context = cli._context(active["profile"])
        except cli._UsageError as error:
            raise WrongTarget(str(error)) from error
        if not activation.belongs(activation.state_dir(context.base_dir), state_dir):
            raise WrongTarget("프로필 root가 현재 워크트리와 다르다")
        loaded = spec.load_spec(active["spec"])
        work = active["work"]
        if loaded["work_id"] != work:
            raise WrongTarget("활성 작업 번호와 명세가 다르다")
        source = Path(context.ledger_file)
        if ".." in source.parts or source.resolve() != source or (source.exists() and not source.is_file()):
            raise WrongTarget("기록 경로에 링크나 상위 경로가 있다")
        records, errors = ledger.read_with_errors(context.ledger_file)
        if errors:
            raise ValueError("읽지 못한 기록이 있어 체크포인트를 갱신하지 않는다")
        changed = cli._changed_tests(context, loaded, records)
        bad = cli._bad_evidence(context, loaded, records)
        options = dict(context.rules, changed_tests=changed, bad_evidence=bad)
        rendered = views.checkpoint(loaded, records, **options)
        inputs = views.flow_inputs(loaded, records, **options)
        info = flow.next_info(work, inputs["meta"], inputs["spec_status"], inputs["ready"], records,
                              inputs["next_step"], inputs["has_runs"])
        own = [r for r in records if r.get("work") == work]
        approvals = [r for r in own if r["kind"] == "human" and r.get("step") in ("spec-approve", "decision")]
        evidence = [r for r in own if r["kind"] in ("run", "review", "baseline")]
        meta = inputs["meta"]
        path = source.parent / "checkpoints" / f"{work}.md"
        ready = inputs["ready"]
        status = stats.tc_status(loaded, records)
        cases = []
        for tc in loaded.get("tcs", []):
            name = tc.get("id", "")
            result = status.get(name)
            if name in ready["evidence_lost"]["direct"]:
                result = "missing"
            case = {"id": name if re.fullmatch(r"TC-[0-9]+", name) else "TC-?",
                    "ac": [a for a in stats.as_list(tc.get("covers")) if re.fullmatch(r"AC-[0-9]+", a)],
                    "outcome": result if result in ("pass", "fail", "blocked", "missing") else "unknown"}
            if name in ready["proof"]:
                case["proof"] = "unproven" if name in ready["unproven"] else ready["proof"][name]
            cases.append(case)
        counts = {"total": len(cases), "passed": sum(c["outcome"] == "pass" for c in cases),
                  "failed": sum(c["outcome"] == "fail" for c in cases), "cases": cases,
                  "unverified": sum(str(v).strip().lower() not in views._EMPTY_NOTES for v in loaded.get("unverified", [])),
                  "review": "waived" if info["state"] == "review-waived" and ready["review"]["state"] == "none"
                            else ready["review"]["state"], "state": info["state"],
                  "automatic": Path(active["spec"]) == Path(state_dir) / work / f"{work}.md",
                  "weak": len(ready["unproven"]), "done": ready["done"]}
        return {
            "work": work, "path": str(path), "digest": hashlib.sha256(rendered.encode()).hexdigest(),
            "counts": counts,
            **({"feedback": _feedback(loaded, own, ready)} if feedback else {}),
            "fresh": _sync(path, rendered, read_only), "next": info["next"],
            "approval": _digest([context.policy, spec.fingerprint(loaded), meta["approved_by"], meta["approved_at"],
                                 meta["approved_seal"], info["waiting"], approvals]),
            "remaining": _digest([rendered.partition("\n### 남은 TC\n")[2], inputs["ready"]["reasons"],
                                  info["stages"]["missing"]]),
            "evidence": _digest([evidence, changed, bad]),
        }
