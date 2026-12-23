"""명령 하나로 검증을 끝까지 돌린다.

명세의 TC마다 「실행」 칸에 적힌 명령을 그대로 돌린다. 무엇을 돌릴지를 에이전트가 고르지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Dict, Iterable, List, Optional, Pattern, Tuple

from . import gate, ledger, profile as profile_module, recheck, revert, runner, spec, stats

_LATER = {"post-deploy", "periodic"}
_NEW_ROWS = ("new", "expect-changed")
_NOT_RUN_KINDS = ("human", "sweep")
# 교훈 통계가 세는 실행: 새로 만들거나 기대값을 고친 TC의 고치기 전·고친 뒤 결과.
_LESSON_PHASES = ("before-fix", "after-fix")
# 증명으로 쓰이는 기록: 그때의 테스트 파일 해시를 함께 적는다.
_PROOF_PHASES = ("before-fix", "recheck")
_EMPTY_RUN_NOTE = "테스트가 하나도 돌지 않았다"
# 한 TC를 덮는 파일이 여럿이면 가장 나쁜 판정이 그 TC의 판정이다.
_RECHECK_RANK = {"pass": 1, "blocked": 2, "error": 3, "fail": 4}


def policy(profile: Dict[str, Any]) -> Dict[str, Any]:
    """프로필의 승인 규칙. 명세 검사(`lint_spec`)에 넘긴다. 끝 판정과 보기에는 `end_rules`를 넘긴다."""
    return profile_module.approval_policy(profile)


def review_from_grade(profile: Dict[str, Any]) -> Optional[int]:
    """따로 평가가 필요해지는 등급. 프로필이 요구하지 않으면 `None`."""
    review = profile.get("review") if isinstance(profile.get("review"), dict) else {}
    grade = review.get("required_from_grade")
    return grade if isinstance(grade, int) and not isinstance(grade, bool) else None


def end_rules(profile: Dict[str, Any]) -> Dict[str, Any]:
    """끝 판정과 보기에 넘기는 규칙: 승인 규칙에 따로 평가의 등급을 더한 것. 명세 검사에는 `policy`만 넘긴다."""
    return dict(policy(profile), review_from_grade=review_from_grade(profile))


def empty_run_pattern(profile: Dict[str, Any]) -> Optional[Pattern[str]]:
    """출력이 이 무늬에 맞으면 테스트가 하나도 돌지 않은 실행이다. 정규식이 아니면 `ValueError`."""
    text = (profile.get("selection") or {}).get("empty_run_pattern")
    if not text:
        return None
    try:
        return re.compile(text, re.MULTILINE)
    except re.error as error:
        raise ValueError(f"프로필의 selection.empty_run_pattern이 정규식이 아니다: {error}") from error


def criteria_of(loaded: Dict[str, Any]) -> Dict[str, Any]:
    """그 작업의 기준을 처음 본 시점의 내용. 나중에 바뀌었는지 대조하는 데 쓴다."""
    meta = loaded.get("meta") or {}
    return {
        "goal": meta.get("goal") or "",
        "acs": [dict(ac) for ac in loaded.get("acs") or []],
        "tcs": [dict(tc) for tc in loaded.get("tcs") or []],
        "constraints": list(loaded.get("constraints") or []),
        "scenarios": list(loaded.get("scenarios") or []),
    }


def ensure_baseline(loaded: Dict[str, Any], ledger_file: str) -> Optional[str]:
    """이 작업의 첫 기준 기록이 없으면 남긴다. 남긴 기록의 번호(이미 있으면 `None`)."""
    work = loaded.get("work_id")
    for record in ledger.read(ledger_file):
        if record.get("kind") == "baseline" and record.get("work") == work:
            return None
    saved = ledger.append(ledger_file, {
        "kind": "baseline",
        "work": work,
        "spec": (loaded.get("meta") or {}).get("version"),
        "seal": spec.fingerprint(loaded),
        "criteria": criteria_of(loaded),
    })
    return saved["id"]


def record_gate(loaded: Dict[str, Any], result: Dict[str, Any], ledger_file: str, base_dir: str) -> Dict[str, Any]:
    return ledger.append(ledger_file, {
        "kind": "run",
        "work": loaded.get("work_id"),
        "spec": (loaded.get("meta") or {}).get("version"),
        "seal": spec.fingerprint(loaded),
        "phase": "gate",
        "outcome": "pass" if result["ok"] else "fail",
        "codes": sorted({issue.get("code") for issue in result.get("errors", [])}),
        "warnings": sorted({issue.get("code") for issue in result.get("warnings", [])}),
        "allowed": result.get("allowed", []),
        # 같은 폴더를 다른 이름(심볼릭 링크)으로 불러도 같은 경로로 적는다. 다르게 적히면 바뀌지 않은 파일이 바뀐 것으로 읽힌다.
        "files": {_inside(base_dir, path): digest for path, digest in result.get("files", {}).items()},
        "by": "tool",
    })


def _runnable(tc: Dict[str, Any]) -> bool:
    when = set(tc.get("when") or [])
    return tc.get("kind") not in _NOT_RUN_KINDS and not (when and when <= _LATER)


def _command(tc: Dict[str, Any]) -> str:
    text = str(tc.get("run") or "").strip()
    compact = text.replace(" ", "").lower()
    return "" if compact.startswith("준비안됨") or compact.startswith("notready") else text


def _groups(tcs: List[Dict[str, Any]]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """같은 명령을 쓰는 TC를 묶는다(명세에 적힌 순서). 명령이 없는 TC는 빈 명령 묶음으로 간다."""
    order: List[str] = []
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for tc in tcs:
        command = _command(tc)
        if command not in grouped:
            grouped[command] = []
            order.append(command)
        grouped[command].append(tc)
    return [(command, grouped[command]) for command in order]


class _Session:
    def __init__(self, loaded: Dict[str, Any], ledger_file: str, base_dir: str, timeout: int,
                 change: Optional[str] = None, lessons: Optional[List[str]] = None,
                 empty_run: Optional[Pattern[str]] = None) -> None:
        self.loaded = loaded
        self.ledger_file = ledger_file
        self.base_dir = base_dir
        self.timeout = timeout
        self.change = change or None
        self.lessons = list(lessons) if lessons else None
        self.empty_run = empty_run
        self.work = str(loaded.get("work_id") or "work")
        self.version = (loaded.get("meta") or {}).get("version")
        self.seal = spec.fingerprint(loaded)
        self.evidence_dir = os.path.join(os.path.dirname(ledger_file), "evidence")
        # TC → 그 TC를 덮는 테스트 파일과 실행 전 검사가 읽은 내용의 해시. 증명이 되는 기록은 이것을 함께 적는다.
        # 테스트 파일이 나중에 바뀌면 그 기록은 지금 테스트의 증명이 아니다.
        self.files_of: Dict[str, Dict[str, str]] = {}
        # 목록이면 기록을 바로 쓰지 않고 모아 둔다. 고친 것을 되돌려 돌리는 동안의 결과는
        # 파일이 제대로 돌아온 것을 확인한 뒤에만 기록으로 남는다.
        self.held: Optional[List[Dict[str, Any]]] = None
        # 기록마다 붙이는 코드 시점(`code_stamp`)과, 고친 것을 되돌려 돌리는 동안의 기준 커밋.
        self.stamp: Dict[str, Any] = {}
        self.base: Optional[str] = None

    def record(self, tc_id: str, phase: str, outcome: str, **extra: Any) -> None:
        record: Dict[str, Any] = {
            "kind": "run", "work": self.work, "spec": self.version, "seal": self.seal,
            "tc": tc_id, "phase": phase, "outcome": outcome, "by": "tool",
        }
        if phase in _LESSON_PHASES:
            record.update({key: value for key, value in (("change", self.change), ("lessons", self.lessons))
                           if value is not None})
        if phase in _PROOF_PHASES and self.files_of.get(tc_id):
            record["files"] = dict(self.files_of[tc_id])
        record.update({key: value for key, value in extra.items() if value is not None})
        record.update(self.stamp)
        if self.base:
            record["base"] = self.base
        if self.held is not None:
            self.held.append(record)
        else:
            ledger.append(self.ledger_file, record)

    def release(self, keep: bool) -> None:
        held, self.held = self.held or [], None
        if keep:
            for record in held:
                ledger.append(self.ledger_file, record)

    def execute(self, command: str) -> Tuple[str, Optional[int], bytes, Optional[str]]:
        """명령을 프로젝트 폴더에서 돌린다. (결과, 종료 코드, 출력, 결과를 고쳐 읽은 까닭)."""
        outcome, exit_code, output = runner.execute(command, self.timeout, cwd=self.base_dir)
        # 테스트가 0건 돈 실행은 종료 코드가 무엇이든 그 TC를 확인한 것이 아니다. 통과로도 「고치기 전 실패」로도 세지 않는다.
        if self.empty_run is not None and self.empty_run.search(output.decode("utf-8", errors="replace")):
            return "error", exit_code, output, _EMPTY_RUN_NOTE
        return outcome, exit_code, output, None

    def run_group(self, command: str, tcs: List[Dict[str, Any]], phase_of: Any, via: Optional[str] = None
                  ) -> Dict[str, Any]:
        """한 명령을 돌려 그 명령을 쓰는 TC마다 기록한다. `phase_of(tc)`가 `None`인 TC는 기록하지 않는다."""
        ids = [str(tc["id"]) for tc in tcs]
        if not command:
            for tc in tcs:
                phase = phase_of(tc)
                if phase:
                    self.record(str(tc["id"]), phase, "blocked", note="명세의 실행 칸이 비었거나 준비 안 됨이다")
            return {"tc": ids, "cmd": "", "outcome": "blocked", "exit_code": None, "evidence": None}
        outcome, exit_code, output, remark = self.execute(command)
        evidence = runner.save_evidence(
            self.evidence_dir, self.base_dir, self.work, via or "run", command, output, exit_code)
        for tc in tcs:
            phase = phase_of(tc)
            if phase:
                self.record(str(tc["id"]), phase, outcome, cmd=command, cmd_matches_spec=True,
                            exit_code=exit_code, evidence=evidence, via=via, note=remark)
        result = {"tc": ids, "cmd": command, "outcome": outcome, "exit_code": exit_code, "evidence": evidence}
        return dict(result, note=remark) if remark else result


def _git(base_dir: str, *args: str) -> Optional[bytes]:
    try:
        done = subprocess.run(["git", *args], cwd=base_dir, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def worktree_root(base_dir: str) -> Optional[str]:
    """같은 저장소의 연결 워크트리도 구별한다. Git 작업 폴더가 아니면 `None`."""
    top = _git(base_dir, "rev-parse", "--show-toplevel")
    return os.path.realpath(os.fsdecode(top.removesuffix(b"\n"))) if top else None


def resolve_commit(base_dir: str, ref: str) -> Optional[str]:
    """사용자가 준 시점의 글을 커밋 번호로 바꾼다. 바꾸지 못하면 `None`(없는 시점, `-`로 시작하는 글, 저장소 아님).

    받은 글은 여기 말고 어느 git 명령에도 넘기지 않는다. `--output=<경로>` 같은 글이 옵션으로 읽히면 파일이 덮어써진다.
    """
    if not isinstance(ref, str) or not ref.strip() or ref.startswith("-"):
        return None
    found = _git(base_dir, "rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}")
    commit = (found or b"").decode("ascii", "replace").strip()
    return commit if re.fullmatch(r"[0-9a-f]{40,64}", commit) else None


def changed_since(base_dir: str, commit: str, until: Optional[str] = None) -> Optional[List[str]]:
    """그 시점 이후 바뀐 파일(`base_dir` 기준 경로). 알 수 없으면 `None`.

    `until`이 없으면 지금 작업 폴더까지(커밋하지 않은 것과 새 파일 포함), 있으면 두 시점 사이에 바뀐 것만이다.
    `commit`과 `until`은 `resolve_commit`이 돌려준 커밋 번호여야 한다.
    """
    if until is not None:
        between = _git(base_dir, "diff", "--name-only", "--relative", "-z", commit, until)
        if between is None:
            return None
        listed = between
    else:
        tracked = _git(base_dir, "diff", "--name-only", "--relative", "-z", commit)
        untracked = _git(base_dir, "ls-files", "--others", "--exclude-standard", "-z")
        if tracked is None or untracked is None:
            return None
        listed = tracked + untracked
    names = [name.decode("utf-8", "surrogateescape") for name in listed.split(b"\0") if name]
    return sorted(set(names))


def _inside(base_dir: str, path: str) -> str:
    """`base_dir` 기준 경로. 심볼릭 링크로 같은 곳을 다르게 부르는 경우(임시 폴더 등)에도 같게 나온다."""
    return os.path.relpath(os.path.realpath(path), os.path.realpath(base_dir))


def _is_kept(name: str, keep: Iterable[str]) -> bool:
    return any(name == kept or name.startswith(kept + os.sep) for kept in keep)


def source_changes(base_dir: str, commit: str, ledger_file: str, until: Optional[str] = None
                   ) -> Optional[List[str]]:
    """그 시점 이후(`until`이 있으면 그 시점까지) 바뀐 파일에서 이 도구의 기록 폴더를 뺀 것. 끝 보고의 「고친 곳」에 쓴다."""
    changed = changed_since(base_dir, commit, until)
    if changed is None:
        return None
    data_dir = _inside(base_dir, os.path.dirname(os.path.abspath(ledger_file)))
    return [name for name in changed if not _is_kept(name, [data_dir])]


def code_stamp(base_dir: str, ledger_file: str) -> Dict[str, Any]:
    """실행 기록에 붙일 코드 시점: `{"code": <HEAD 커밋>}`, 커밋하지 않은 소스 변경이 있으면 `"code_dirty": True`.

    기록의 `at`은 적은 시각이라 나중에 몰아 적으면 실행 시점을 말해 주지 못한다. 어느 코드에서 돌았는지를
    커밋으로 남겨야 머지 뒤 재검증과 머지 전 검증, 평가자가 본 코드(`review --code`)를 기록끼리 맞춰 볼 수 있다.
    git 저장소가 아니면 빈 dict.
    """
    head = resolve_commit(base_dir, "HEAD")
    if head is None:
        return {}
    stamp: Dict[str, Any] = {"code": head}
    if source_changes(base_dir, head, ledger_file):
        stamp["code_dirty"] = True
    return stamp


def bad_evidence(loaded: Dict[str, Any], records: List[Dict[str, Any]], base_dir: str) -> List[str]:
    """끝 판정을 정하는 직접 확인·평가 기록 가운데 증거 파일이 없어졌거나 바뀐 것의 기록 번호.

    `check`·`review`는 증거 파일을 복사해 두고 경로와 내용 해시를 적는다. 그 파일이 지금도 그대로일 때만
    그 기록을 센다. 해시가 적히지 않은 증거도 그대로인지 알 수 없으므로 세지 않는다.
    """
    bad: List[str] = []
    for record in stats.evidence_bound_records(loaded, records):
        paths = stats.as_list(record.get("evidence")) if isinstance(record.get("evidence"), (str, list)) else []
        if record.get("kind") == "review" and not paths:
            continue  # 평가 글이 없는 평가는 `stats`가 「평가하지 못함」으로 읽는다.
        hashes = record.get("evidence_hashes")
        hashes = hashes if isinstance(hashes, dict) else {}
        intact = bool(paths) and all(
            hashes.get(path) and runner.file_digest(os.path.join(base_dir, path)) == hashes[path] for path in paths)
        if not intact and record.get("id"):
            bad.append(str(record["id"]))
    return bad


def _swap_for_base(base_dir: str, base_ref: str, tests: List[str], profile: Dict[str, Any], ledger_file: str,
                   keep_paths: Iterable[str]) -> Tuple[Optional[Dict[str, Optional[bytes]]], str]:
    """고친 것을 되돌리려면 어느 파일을 무슨 내용으로 바꿔야 하는지.

    테스트(파일이든 폴더든), 명세, 프로필, 기록 폴더는 그대로 둔다. 기준 시점에 없던 새 파일도 그대로 둔다.
    새 파일 가운데 무엇이 고친 것이고 무엇이 테스트가 기대는 파일인지 도구는 모른다. 잘못 치우면
    「파일이 없어서 실패」가 「고치기 전 실패」로 적힌다. 그대로 두면 최악이 「실패를 못 봤다」이고,
    그 TC는 재확인으로 넘어간다.
    """
    changed = changed_since(base_dir, base_ref)
    if changed is None:
        return None, "git에서 바뀐 파일을 알 수 없다(저장소가 아니거나 기준 시점이 없다)"
    keep = {_inside(base_dir, path) for path in [*tests, *keep_paths] if path}
    keep.add(_inside(base_dir, os.path.dirname(os.path.abspath(ledger_file))))
    test_globs = (profile.get("selection") or {}).get("test_globs") or []
    swap: Dict[str, Optional[bytes]] = {}
    for name in changed:
        if _is_kept(name, keep):
            continue
        if any(profile_module.match_glob(name, pattern) for pattern in test_globs):
            continue
        content = _git(base_dir, "show", f"{base_ref}:./{name}")
        if content is None:
            continue
        swap[os.path.join(base_dir, name)] = content
    return swap, ""


def run(loaded: Dict[str, Any], tests: List[str], profile: Dict[str, Any], ledger_file: str, base_dir: str, *,
        before: bool = False, base_ref: Optional[str] = None, max_mutants: int = 20, timeout: int = 600,
        keep_paths: Iterable[str] = (), change: Optional[str] = None, lessons: Optional[List[str]] = None,
        selected: Optional[List[str]] = None) -> Dict[str, Any]:
    empty_run = empty_run_pattern(profile)
    rules = policy(profile)
    lint = spec.lint_spec(loaded, **rules)
    result: Dict[str, Any] = {"mode": "before" if before else "after", "spec_status": lint["status"], "runs": []}
    if lint["status"] != "ready":
        return dict(result, stopped="spec", lint=lint)

    targets = [tc for tc in loaded.get("tcs") or [] if tc.get("id") and _runnable(tc)]
    if selected is not None:
        ids = set(selected)
        targets = [tc for tc in targets if tc["id"] in ids and _command(tc)]
        if not ids or ids != {tc["id"] for tc in targets} or before or base_ref:
            raise ValueError("부분 검증에는 구현 단계의 실행 가능한 TC만 지정한다")
        result["mode"] = "partial"

    result["baseline_recorded"] = ensure_baseline(loaded, ledger_file)
    checked = gate.check(loaded, tests, profile)
    result["gate"] = checked
    # A partial run cannot grant a full gate pass. Only missing coverage
    # outside its scope may be deferred; every other error still stops it.
    if selected is None or not checked["ok"]:
        record_gate(loaded, checked, ledger_file, base_dir)
    if not checked["ok"] and (selected is None or any(
            issue["code"] != "G001" or issue["where"] in ids for issue in checked["errors"])):
        return dict(result, stopped="gate")

    session = _Session(loaded, ledger_file, base_dir, timeout, change, lessons, empty_run)
    # 되돌리기 전에 잰다. 되돌리는 동안의 작업 폴더는 커밋과 다르게 보인다.
    session.stamp = code_stamp(base_dir, ledger_file)
    session.files_of = {
        tc_id: {_inside(base_dir, path): checked["files"][path] for path in paths if path in checked.get("files", {})}
        for tc_id, paths in checked.get("covered", {}).items()
    }
    fresh = [tc for tc in targets if (tc.get("row") or "new") in _NEW_ROWS]

    if before:
        for command, tcs in _groups(fresh):
            result["runs"].append(dict(session.run_group(command, tcs, lambda tc: "before-fix", "before"),
                                       phase="before-fix"))
        return result

    if base_ref:
        # 받은 글은 커밋 번호로 바꾼 뒤에만 쓴다. 바꾸지 못하면 그 글을 git에 넘기지 않는다.
        commit = resolve_commit(base_dir, base_ref)
        if commit is None:
            swap, reason = None, "기준 시점을 모른다(저장소가 아니거나 그런 시점이 없다)"
        else:
            swap, reason = _swap_for_base(base_dir, commit, tests, profile, ledger_file, keep_paths)
        if swap is None:
            result["base"] = {"used": False, "ref": base_ref, "reason": reason}
        elif not swap:
            result["base"] = {"used": False, "ref": base_ref,
                              "reason": "기준 시점에도 있던 파일 가운데 바뀐 소스 파일이 없다(새 파일은 되돌리지 않는다)"}
        else:
            def without_the_fix() -> List[Dict[str, Any]]:
                return [dict(session.run_group(command, tcs, lambda tc: "before-fix", "base"), phase="before-fix")
                        for command, tcs in _groups(fresh)]
            session.held = []
            session.base = commit
            try:
                reverted = revert.run_with_base(swap, without_the_fix)
            except (ValueError, OSError) as error:
                # 되돌리는 중에 문제가 났으면 그동안 본 실패가 고치기 전의 것인지 알 수 없다. 기록하지 않는다.
                session.release(keep=False)
                result["base"] = {"used": False, "ref": base_ref, "reason": str(error)}
            except BaseException:
                session.release(keep=False)
                raise
            else:
                session.release(keep=True)
                result["runs"].extend(reverted)
                result["base"] = {"used": True, "ref": base_ref,
                                  "reverted": sorted(os.path.relpath(path, base_dir) for path in swap)}
            finally:
                session.base = None

    phase_after = lambda tc: "after-fix" if (tc.get("row") or "new") in _NEW_ROWS else "regression"  # noqa: E731
    via = "partial" if selected is not None else "after"
    for command, tcs in _groups(targets):
        result["runs"].append(dict(session.run_group(command, tcs, phase_after, via), phase="after"))

    if selected is not None:
        # Do not run selection.full or mutate a shared test file on a partial authorization.
        records = ledger.read(ledger_file)
        result["ready"] = stats.readiness(loaded, records, bad_evidence=bad_evidence(loaded, records, base_dir),
                                          **end_rules(profile))
        return result

    full = (profile.get("selection") or {}).get("full")
    if full and full not in {run["cmd"] for run in result["runs"] if run.get("phase") == "after"}:
        outcome, exit_code, output, remark = session.execute(full)
        evidence = runner.save_evidence(session.evidence_dir, base_dir, session.work, "full", full, output, exit_code)
        result["full"] = {"cmd": full, "outcome": outcome, "exit_code": exit_code, "evidence": evidence}
        if remark:
            result["full"]["note"] = remark
        after_runs = [run for run in result["runs"] if run.get("phase") == "after"]
        own_failed = any(run["outcome"] != "pass" for run in after_runs)
        failed_ids = {str(tc_id) for run in after_runs if run["outcome"] != "pass" for tc_id in run.get("tc") or []}
        kept = [tc for tc in targets if tc.get("row") == "keep"]
        if outcome == "pass":
            # 전체가 통과해도 자기 명령이 실패한 TC는 덮지 않는다. 그 TC를 증명하는 것은 자기 명령이다.
            marked = [tc for tc in kept if str(tc["id"]) not in failed_ids]
        elif own_failed:
            # TC 자기 명령이 이미 실패로 적혔다. 전체가 깨진 까닭이 그것일 수 있으니 다른 TC에 실패를 덧씌우지 않는다.
            marked = []
        else:
            # 각자는 통과했는데 전체가 깨졌다. 이 변경이 다른 곳을 깨뜨린 것이고, 그 사실이 기록에 남아야 끝 판정이 막힌다.
            marked = kept or targets
        for tc in marked:
            session.record(str(tc["id"]), "regression", outcome, cmd=full, cmd_matches_spec=True,
                           exit_code=exit_code, evidence=evidence, via="full", note=remark)

    end = end_rules(profile)
    result["recheck"] = _recheck_unproven(session, loaded, fresh, checked.get("covered", {}), max_mutants, end)

    records = ledger.read(ledger_file)
    result["ready"] = stats.readiness(
        loaded, records, changed_tests=(), bad_evidence=bad_evidence(loaded, records, base_dir), **end)
    return result


def _recheck_ran(found: Dict[str, Any]) -> bool:
    """그 명령으로 재확인이 돌았는가. 돌지 못한 실행의 변이 판정은 아무것도 말해 주지 않는다."""
    return "failed" not in found and found.get("baseline") == "pass" and not found.get("conflict")


def _recheck_trouble(found: Dict[str, Any]) -> Optional[str]:
    """그 명령으로는 틀리게 바꿔 보는 확인을 하지 못한 까닭. 했으면 `None`."""
    if "failed" in found:
        return str(found["failed"])
    if found.get("baseline") != "pass":
        return "바꾸기 전에도 명령이 통과하지 않는다(실패했거나, 돌지 못했거나, 테스트가 하나도 돌지 않았다)"
    if found.get("conflict"):
        return "도는 동안 누가 테스트 파일을 고쳤다"
    if (found.get("summary") or {}).get("error"):
        return "틀리게 바꾼 뒤 명령이 끝까지 돌지 못했다(실행 오류, 시간 초과, 테스트가 하나도 돌지 않음)"
    return None


def _combined_mutants(runs: List[Tuple[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """한 파일의 변이마다 명령들의 판정을 합친다.

    어느 한 명령이라도 잡았으면 `killed`, 모든 명령이 돌았는데 아무도 잡지 못했으면 `survived`,
    그 밖(돌지 못한 명령이나 건너뛴 변이가 있어 알 수 없음)은 `skipped`·`error`다.
    """
    ran = [found for _, found in runs if _recheck_ran(found)]
    total = max((len(found.get("mutants") or []) + int((found.get("summary") or {}).get("skipped") or 0)
                 for found in ran), default=0)
    combined: List[Dict[str, Any]] = []
    for index in range(total):
        verdicts: List[str] = []
        shown: Dict[str, Any] = {}
        for _, found in runs:
            mutants = found.get("mutants") or []
            if not _recheck_ran(found):
                verdicts.append("error")
            elif index < len(mutants):
                verdicts.append(str(mutants[index].get("verdict")))
                shown = shown or mutants[index]
            else:
                verdicts.append("skipped")
        if "killed" in verdicts:
            verdict = "killed"
        elif all(item == "survived" for item in verdicts):
            verdict = "survived"
        else:
            verdict = "error" if "error" in verdicts else "skipped"
        combined.append({"line": shown.get("line"), "matcher": shown.get("matcher"), "verdict": verdict})
    return combined


def _recheck_outcome(own: Dict[str, Any], combined: List[Dict[str, Any]]) -> Optional[str]:
    """한 파일에 대해, 자기 명령의 재확인(`own`)과 파일 전체의 합친 판정으로 그 TC의 판정을 정한다."""
    if _recheck_trouble(own) is not None:
        return "error"
    verdicts = {item["verdict"] for item in combined}
    if "survived" in verdicts:
        return "fail"  # 파일 안에 어느 TC의 명령도 확인하지 않는 단언이 있다.
    if verdicts - {"killed"}:
        return "blocked"  # 돌리지 못한 변이가 남아 있어 위의 어느 쪽인지 정해지지 않았다.
    if (own.get("summary") or {}).get("killed"):
        return "pass"
    return None  # 이 TC의 명령이 잡은 변이가 없다. 재확인하지 못한 것이므로 통과로도 실패로도 적지 않는다.


def _recheck_unproven(session: _Session, loaded: Dict[str, Any], fresh: List[Dict[str, Any]],
                      covered: Dict[str, List[str]], max_mutants: int, rules: Dict[str, Any]
                      ) -> List[Dict[str, Any]]:
    """통과했는데 고치기 전에 실패한 적이 없는 TC는 그 테스트가 정말 보는지 따로 확인한다.

    TC마다 자기 명령으로 판정한다. 한 파일에 여러 TC의 테스트가 있을 때 다른 TC의 명령이 잡은 변이로
    「잡아냄」을 얻지 못한다. 앞서 통과하지 못한 재확인이 남은 TC도 여기서 다시 돌고, 새 기록이 그 TC의 판정이 된다.
    """
    records = ledger.read(session.ledger_file)
    ready = stats.readiness(loaded, records, changed_tests=(), **rules)
    proof = ready.get("proof", {})
    # TC마다 지금까지의 가장 최근 재확인 판정.
    earlier: Dict[str, str] = ready.get("recheck_state", {})
    status = stats.tc_status(loaded, records)
    need = [tc for tc in fresh
            if proof.get(str(tc["id"])) == "none" and status.get(str(tc["id"])) == "pass" and _command(tc)]
    paths: List[str] = []
    for tc in need:
        paths.extend(path for path in covered.get(str(tc["id"]), []) if path not in paths)

    reports: List[Dict[str, Any]] = []
    # TC → 파일마다의 (판정, 증거 파일, 합친 변이 판정, 돌지 못한 까닭)
    judged: Dict[str, List[Tuple[Optional[str], str, List[Dict[str, Any]], Optional[str]]]] = {}
    for path in paths:
        commands: List[str] = []
        for tc in fresh:
            command = _command(tc)
            if command and command not in commands and path in covered.get(str(tc["id"]), []):
                commands.append(command)
        runs: List[Tuple[str, Dict[str, Any]]] = []
        for command in commands:
            try:
                found = recheck.run(path, command, max_mutants=max_mutants, cwd=session.base_dir,
                                    empty_run=session.empty_run)
            except (ValueError, OSError) as error:
                found = {"file": path, "failed": str(error)}
            runs.append((command, found))
        combined = _combined_mutants(runs)
        evidence = runner.save_evidence(
            session.evidence_dir, session.base_dir, session.work, "recheck", f"recheck {path}",
            json.dumps({"file": path, "mutants": combined,
                        "commands": [dict(found, cmd=command) for command, found in runs]},
                       ensure_ascii=False, indent=2).encode("utf-8"), None)
        by_command = dict(runs)
        outcomes: Dict[str, Optional[str]] = {}
        for tc in need:
            tc_id = str(tc["id"])
            if path not in covered.get(tc_id, []):
                continue
            own = by_command[_command(tc)]
            outcomes[tc_id] = _recheck_outcome(own, combined)
            judged.setdefault(tc_id, []).append((outcomes[tc_id], evidence, combined, _recheck_trouble(own)))
        decided = [outcome for outcome in outcomes.values() if outcome is not None]
        reports.append({
            "file": path, "tc": list(outcomes), "outcomes": outcomes,
            "outcome": max(decided, key=lambda item: _RECHECK_RANK[item]) if decided else None,
            "commands": [{"cmd": command, "summary": found.get("summary"), "reason": _recheck_trouble(found)}
                         for command, found in runs],
        })

    for tc in need:
        tc_id = str(tc["id"])
        decided_here = [item for item in judged.get(tc_id, []) if item[0] is not None]
        if not decided_here:
            # 이번에는 이 TC의 명령으로 틀리게 바꿔 볼 단언이 없었다. 앞에 남은 재확인 기록(코드가 잠시 깨져 있던 때의
            # 막힘 등)은 지금 상태를 말하지 않으므로, 그 사실을 새 기록으로 남겨 가장 최근 기록이 정하게 한다.
            # 앞선 재확인 기록이 없는 TC는 전과 같이 기록하지 않는다.
            if judged.get(tc_id) and earlier.get(tc_id) not in (None, "no-target"):
                evidence_files = [item[1] for item in judged[tc_id]]
                session.record(
                    tc_id, "recheck", "no-target", cmd=_command(tc),
                    evidence=evidence_files[0] if len(evidence_files) == 1 else evidence_files,
                    mutant=[mutant for item in judged[tc_id] for mutant in item[2]],
                    note="다시 돌려 보니 이 TC의 명령으로 틀리게 바꿔 볼 단언이 없다. 앞의 재확인 기록은 지금 상태가 아니다")
            continue
        outcome = max((item[0] for item in decided_here), key=lambda item: _RECHECK_RANK[str(item)])
        evidence_files = [item[1] for item in judged[tc_id]]
        trouble = next((item[3] for item in decided_here if item[3]), None)
        session.record(
            tc_id, "recheck", str(outcome), cmd=_command(tc),
            evidence=evidence_files[0] if len(evidence_files) == 1 else evidence_files,
            mutant=[mutant for item in judged[tc_id] for mutant in item[2]],
            note=f"틀리게 바꿔 보는 확인을 돌리지 못했다: {trouble}" if outcome == "error" and trouble else None)
    return reports
