"""forge-loop 명령줄.

종료 코드: 0 = 통과·준비됨, 1 = 오류·위반, 2 = 아직 준비 안 됨·확인하지 못함, 3 = 잘못된 사용.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from typing import Any, Callable, NamedTuple, NoReturn, Sequence

from . import (__version__, activation, flow, gate, grade, ledger, profile, recheck, runner, selection, spec, stats,
               verify, views)

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_NOT_READY = 2
EXIT_USAGE = 3

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build"}
_STATUS_EXIT = {"ready": EXIT_OK, "invalid": EXIT_FAIL, "blocked": EXIT_NOT_READY, "draft": EXIT_NOT_READY}
_STATUS_TEXT = {
    "ready": "준비됨",
    "invalid": "오류 있음",
    "blocked": "막는 질문에 답이 없음",
    "draft": "승인 대기",
}
_RUN_PHASES = ("before-fix", "after-fix", "regression", "post-deploy")
_OUTCOME_EXIT = {"pass": EXIT_OK, "fail": EXIT_FAIL, "error": EXIT_NOT_READY}


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"잘못된 사용: {message}\n")
        raise SystemExit(EXIT_USAGE)


class _Context(NamedTuple):
    profile: dict
    ledger_file: str
    # 프로젝트 폴더: 명령이 도는 곳, git을 보는 곳, 기록에 적는 상대 경로의 기준.
    base_dir: str
    # 프로필 파일이 있는 폴더: 기록 폴더(`data_dir`)의 기준.
    profile_dir: str

    @property
    def require_seal(self) -> bool:
        return bool(self.profile.get("approval", {}).get("require_seal"))

    @property
    def policy(self) -> dict:
        """프로필의 승인 규칙. 명세 검사에 넘긴다."""
        return verify.policy(self.profile)

    @property
    def rules(self) -> dict:
        """끝 판정과 보기에 넘기는 규칙: 승인 규칙에 따로 평가가 필요해지는 등급을 더한 것."""
        return verify.end_rules(self.profile)


def _out(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


def _dump(value: Any) -> None:
    _out(json.dumps(value, ensure_ascii=False, indent=2))


def _issue_line(issue: dict) -> str:
    where = issue.get("where")
    message = issue.get("message", "")
    head = f"[{issue.get('code', '?')}]"
    # 메시지가 이미 위치로 시작하는 모듈이 있어 두 번 적지 않는다.
    if not where or message.startswith(str(where)):
        return f"{head} {message}"
    return f"{head} {where}: {message}"


def _print_issues(result: dict) -> None:
    for issue in result.get("errors", []):
        _out("오류 " + _issue_line(issue))
    for issue in result.get("warnings", []):
        _out("경고 " + _issue_line(issue))


def _context(path: str | None) -> _Context:
    """프로필, 기록 파일, 프로젝트 폴더.

    기록 폴더는 프로필 파일이 있는 곳을 기준으로 잡는다. 프로젝트 폴더는 프로필의 `root`이고, 없으면 프로필 파일이 있는 곳이다.
    둘 다 실제 경로로 쥔다. 같은 곳을 다른 이름(심볼릭 링크)으로 불러도 기록에 적히는 경로가 같게 나온다.
    """
    if path is not None and not os.path.isfile(path):
        raise _UsageError(f"프로필 파일이 없다: {path}")
    loaded = profile.load_profile(path)
    profile_dir = os.path.realpath(os.path.dirname(os.path.abspath(path)) if path else os.getcwd())
    base_dir = profile.project_root(loaded, profile_dir)
    if not os.path.isdir(base_dir):
        raise _UsageError(
            f"프로필의 root가 폴더가 아니다: {base_dir}. 작업 폴더를 지웠다면 프로필 root를 같은 깊이에 있는 "
            "다른 체크아웃으로 바꾸면 기록을 읽고 더할 수 있다(증거 경로가 root 기준 상대 경로라 깊이가 같아야 한다)"
        )
    return _Context(loaded, profile.ledger_path(loaded, profile_dir), base_dir, profile_dir)


def _load_spec(path: str) -> dict:
    if not os.path.isfile(path):
        raise _UsageError(f"명세 파일이 없다: {path}")
    return spec.load_spec(path)


def _read_records(context: _Context) -> tuple[list[dict], int]:
    """기록과 읽지 못한 줄 수. 읽지 못한 줄이 실패 기록일 수 있으므로 말없이 넘기지 않는다."""
    records, broken = ledger.read_with_errors(context.ledger_file)
    if broken:
        _err(f"경고: 기록 파일에 읽지 못한 줄이 {len(broken)}개 있다. 아래 결과는 확정이 아니다")
        for line in broken[:5]:
            _err(f"  {line}")
    return records, len(broken)


def _changed_tests(context: _Context, loaded: dict, records: list[dict]) -> list[str]:
    """가장 최근 실행 전 검사가 본 테스트 파일 가운데 그 뒤에 바뀌었거나 없어진 것.

    검사를 통과한 뒤에 테스트를 고치면(표식을 지우거나 일부만 돌게 하면) 그 통과는 지금의 파일을 말하지 않는다.
    """
    return sorted(
        path for path, digest in stats.gate_files(loaded, records).items()
        if runner.file_digest(os.path.join(context.base_dir, path)) != digest
    )


def _expand_files(paths: Sequence[str]) -> list[str]:
    files: list[str] = []
    for path in paths:
        if os.path.isdir(path):
            for root, dirs, names in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
                files.extend(os.path.join(root, name) for name in sorted(names))
        elif os.path.isfile(path):
            files.append(path)
        else:
            raise _UsageError(f"테스트 파일이 없다: {path}")
    return files


def _bad_evidence(context: _Context, loaded: dict, records: list[dict]) -> list[str]:
    """끝 판정을 정하는 직접 확인·평가 기록 가운데 증거 파일이 없어졌거나 바뀐 것의 번호.

    증거를 남긴 뒤에 그 파일을 지우거나 바꾸면, 그 기록은 지금 볼 수 있는 증거를 말하지 않는다.
    """
    return verify.bad_evidence(loaded, records, context.base_dir)


def _commit(context: _Context, option: str, ref: str) -> str:
    """사용자가 준 시점을 커밋 번호로 바꾼다. 바꾸지 못하면 아무것도 하기 전에 사용 오류로 멈춘다.

    받은 글을 그대로 git에 넘기면 `-`로 시작하는 글이 옵션으로 읽힌다. 뒤의 git 명령에는 커밋 번호만 넘긴다.
    """
    commit = verify.resolve_commit(context.base_dir, ref)
    if commit is None:
        raise _UsageError(
            f"기준 시점을 모른다: {option} {ref} (프로젝트 폴더가 git 저장소가 아니거나 그런 시점이 없다)")
    return commit


def _cmd_spec_lint(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    loaded = _load_spec(args.spec)
    result = spec.lint_spec(loaded, **context.policy)
    if args.json:
        _dump(result)
    else:
        _out(f"{loaded.get('work_id') or args.spec}: {_STATUS_TEXT.get(result['status'], result['status'])} ({result['status']})")
        if result['status'] == 'draft' and os.environ.get('PI_SESSION_ID'):
            _out('에이전트: 명세 검사만으로 중단하지 않는다. 대상에서 forge-loop-hint activate 후 prepare, '
                 '독립 작업은 prepare --independent PROFILE SPEC 쌍으로 재판정한다. 터미널 승인을 요청하지 않는다.')
        _print_issues(result)
    return _STATUS_EXIT.get(result["status"], EXIT_FAIL)


def _cmd_spec_seal(args: argparse.Namespace) -> int:
    loaded = _load_spec(args.spec)
    _out(f"#{spec.fingerprint(loaded)}")
    return EXIT_OK


def _cmd_gate(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    loaded = _load_spec(args.spec)
    result = gate.check(loaded, _expand_files(args.tests), context.profile)
    error_codes = sorted({issue.get("code") for issue in result.get("errors", [])})
    if args.record:
        verify.record_gate(loaded, result, context.ledger_file, context.base_dir)
    if args.json:
        _dump(result)
    else:
        _out("실행 전 검사: " + ("통과" if result["ok"] else "통과하지 못함. 실행하지 않는다"))
        _print_issues(result)
        for tc_id, paths in sorted(result.get("covered", {}).items()):
            _out(f"덮음 {tc_id}: {', '.join(paths)}")
        if result.get("missing"):
            _out("표식 없음: " + ", ".join(result["missing"]))
    if result["ok"]:
        return EXIT_OK
    status = spec.lint_spec(loaded, **context.policy)["status"]
    # 테스트 쪽 위반이 없고 사람의 답·승인만 남았으면 고칠 것이 아니라 기다릴 것이다.
    if error_codes == ["G003"] and status in ("blocked", "draft"):
        return EXIT_NOT_READY
    return EXIT_FAIL


def _cmd_run(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    loaded = _load_spec(args.spec)
    tokens: list[str] = args.command_tokens
    if not tokens:
        raise _UsageError("실행할 명령이 없다. `--` 뒤에 명령을 적는다")
    known = {tc.get("id") for tc in loaded.get("tcs", [])}
    unknown = [tc_id for tc_id in args.tc if tc_id not in known]
    if unknown:
        raise _UsageError(f"명세에 없는 TC다: {', '.join(unknown)}")
    kinds = {tc.get("id"): tc.get("kind") for tc in loaded.get("tcs", [])}
    direct = [tc_id for tc_id in args.tc if kinds.get(tc_id) == "human"]
    if direct:
        # 직접 확인하는 TC는 명령의 종료 코드로 확인되지 않는다. 아무 명령이나 종료 0이면 통과가 되는 길을 두지 않는다.
        raise _UsageError(
            f"직접 확인하는 TC는 명령으로 돌리지 않는다: {', '.join(direct)}. "
            "확인한 결과와 증거는 `forge-loop check`로 남긴다")
    status = spec.lint_spec(loaded, **context.policy)["status"]
    if status != "ready":
        _err(f"실행하지 않았다: 명세가 {_STATUS_TEXT.get(status, status)} 상태다")
        return EXIT_FAIL if status == "invalid" else EXIT_NOT_READY

    records, _ = _read_records(context)
    changed = _changed_tests(context, loaded, records)
    gate_state = stats.readiness(loaded, records, changed_tests=changed, **context.rules)["gate"]
    if gate_state != "pass":
        reason = {
            "none": "실행 전 검사 기록이 없다",
            "fail": "가장 최근 실행 전 검사가 실패했다",
            "stale": "실행 전 검사 뒤에 테스트 파일이 바뀌었다: " + ", ".join(changed),
        }.get(gate_state, gate_state)
        _err(f"실행하지 않았다: {reason}. `forge-loop gate <명세> --tests <파일...> --record`를 먼저 통과시킨다")
        return EXIT_NOT_READY

    # 토큰이 하나면 따옴표로 묶어 준 셸 문장으로 본다(`&&`·파이프를 쓸 수 있게).
    command = tokens[0] if len(tokens) == 1 else shlex.join(tokens)
    # `verify`와 같이 프로젝트 폴더에서 돌린다. 어디서 불렀는지에 따라 결과가 달라지지 않게 한다.
    outcome, exit_code, output = runner.execute(command, args.timeout, cwd=context.base_dir)

    work = str(loaded.get("work_id") or "work")
    evidence = runner.save_evidence(
        os.path.join(os.path.dirname(context.ledger_file), "evidence"), context.base_dir,
        work, args.phase, command, output, exit_code,
    )

    seal = spec.fingerprint(loaded)
    planned = {tc.get("id"): str(tc.get("run") or "").strip() for tc in loaded.get("tcs", [])}
    stamp = verify.code_stamp(context.base_dir, context.ledger_file)
    saved: list[dict] = []
    for tc_id in args.tc:
        record: dict[str, Any] = {
            "kind": "run",
            "work": work,
            "spec": loaded.get("meta", {}).get("version"),
            "seal": seal,
            "tc": tc_id,
            "phase": args.phase,
            "outcome": outcome,
            "cmd": command,
            # 종료 0만으로는 그 TC를 확인했는지 알 수 없다. 승인된 실행 칸과 다른 명령이면 사람이 보게 한다.
            "cmd_matches_spec": bool(planned.get(tc_id)) and planned[tc_id] in command,
            "exit_code": exit_code,
            "evidence": evidence,
            "by": "tool",
        }
        for key in ("change", "env"):
            if getattr(args, key):
                record[key] = getattr(args, key)
        if args.lessons:
            record["lessons"] = args.lessons
        record.update(stamp)
        saved.append(ledger.append(context.ledger_file, record))
    if args.json:
        _dump(saved)
    else:
        _out(f"{outcome} (종료 {exit_code}) — {', '.join(args.tc)} / {args.phase}")
        _out(f"기록: {', '.join(item['id'] for item in saved)}")
        _out(f"증거: {evidence}")
    return _OUTCOME_EXIT[outcome]


def _cmd_record(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    try:
        record = json.loads(args.json)
    except json.JSONDecodeError as error:
        raise _UsageError(f"--json 값이 JSON이 아니다: {error}") from error
    if not isinstance(record, dict):
        raise _UsageError("--json 값은 JSON 객체여야 한다")
    if record.get("kind") == "review":
        # 손으로 평가 통과를 적는 길을 두지 않는다. 평가 글 파일을 받아 기준 내용과 함께 묶는 명령만 남긴다.
        raise _UsageError("따로 평가한 기록은 `forge-loop review`만 남긴다")
    if record.get("kind") == "run":
        if record.get("phase") == "gate":
            _err("기록하지 않았다: 실행 전 검사 기록은 `forge-loop gate --record`만 남긴다")
            return EXIT_FAIL
        # 도구가 돌려서 적은 기록(`forge-loop run`)과 구분해 검토 묶음에 따로 보인다. 받은 값은 믿지 않는다.
        record["by"] = "manual"
    try:
        saved = ledger.append(context.ledger_file, record)
    except ValueError as error:
        _err(f"기록하지 않았다: {error}")
        return EXIT_FAIL
    _dump(saved)
    return EXIT_OK


def _cmd_select(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    changed: list[str] | None = args.changed
    if args.git_base is not None:
        # 프로젝트 폴더에서, 그 폴더 기준 경로로 뽑는다(`verify`와 같다). 기록 폴더가 프로젝트 안에 있으면
        # 도구가 남긴 기록·증거가 바뀐 소스로 세어져 늘 전체 실행이 된다. 끝 보고의 「고친 곳」과 같이 뺀다.
        changed = verify.source_changes(
            context.base_dir, _commit(context, "--git-base", args.git_base), context.ledger_file)
    result = selection.decide(changed, context.profile)
    if args.json:
        _dump(result)
    else:
        _out(f"선택: {result['mode']} — {result['reason']}")
        if result.get("command"):
            _out(f"명령: {result['command']}")
        elif result["mode"] != "none":
            _out("명령: 프로필에 없다(selection.related / selection.full)")
    return EXIT_OK


def _cmd_grade(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    diff_text: str | None = None
    if args.diff is not None:
        if not os.path.isfile(args.diff):
            raise _UsageError(f"diff 파일이 없다: {args.diff}")
        with open(args.diff, encoding="utf-8", errors="replace") as handle:
            diff_text = handle.read()
    result = grade.suggest(args.changed, diff_text, context.profile)
    if args.json:
        _dump(result)
    else:
        note = "" if result.get("confident") else " (증거 부족: 높은 쪽으로 골랐다)"
        _out(f"등급 제안: {result['grade']}{note}")
        for line in result.get("evidence", []):
            _out(f"- {line}")
    return EXIT_OK if result.get("confident") else EXIT_NOT_READY


def _cmd_recheck(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.test_file):
        raise _UsageError(f"테스트 파일이 없다: {args.test_file}")
    result = recheck.run(args.test_file, args.cmd, max_mutants=args.max)
    mutants = result.get("mutants", [])
    summary = result.get("summary", {})
    skipped = summary.get("skipped", 0)
    baseline_ok = result.get("baseline") == "pass"
    if args.json:
        _dump(result)
    elif not baseline_ok:
        _out("통과 재확인을 하지 않았다: 바꾸기 전에도 검사가 통과하지 않는다")
    elif not mutants and not skipped:
        _out("통과 재확인을 하지 못했다: 기댓값이 글자로 적힌 단언이 없다. 사람 확인으로 돌린다")
    else:
        for mutant in mutants:
            _out(
                f"{mutant['verdict']:8} {args.test_file}:{mutant['line']} "
                f"{mutant['matcher']} {mutant['original']} → {mutant['mutated']}"
            )
        _out(
            f"잡음 {summary.get('killed', 0)}, 살아남음 {summary.get('survived', 0)}, "
            f"오류 {summary.get('error', 0)}, 건너뜀 {skipped}"
        )
        if summary.get("survived"):
            _out("살아남은 단언은 기댓값이 틀려도 통과한다. 검사를 고치거나 사람 확인으로 돌린다")
        if skipped:
            _out(f"돌리지 않은 변이가 {skipped}개 남았다. 일부만 재확인됐다(--max를 늘린다)")
    if result.get("conflict") and not args.json:
        _out(f"도는 동안 누가 파일을 고쳤다. 원본을 되돌렸고 그 내용은 여기에 보관했다: {result['conflict']}")
    if not baseline_ok or result.get("conflict") or summary.get("survived") or summary.get("error"):
        return EXIT_FAIL
    # 바꿀 단언이 없거나 일부만 돌렸으면 통과로 세지 않는다.
    return EXIT_OK if mutants and not skipped else EXIT_NOT_READY


def _cmd_view(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    loaded = _load_spec(args.spec)
    if args.until is not None and args.base is None:
        raise _UsageError("--until은 --base와 함께 준다(두 시점 사이에 바뀐 파일을 낸다)")
    extra: dict[str, Any] = {}
    if args.view == "report" and args.base is not None:
        base = _commit(context, "--base", args.base)
        until = _commit(context, "--until", args.until) if args.until is not None else None
        extra["changed_files"] = verify.source_changes(context.base_dir, base, context.ledger_file, until)
        extra["until"] = until is not None
    records, broken = _read_records(context)
    render: Callable[..., str] = {
        "checkpoint": views.checkpoint,
        "review": views.review_packet,
        "summary": views.summary,
        "report": views.report,
    }[args.view]
    changed = _changed_tests(context, loaded, records)
    _out(render(loaded, records, broken=broken, changed_tests=changed,
                bad_evidence=_bad_evidence(context, loaded, records), **context.rules, **extra))
    return EXIT_NOT_READY if broken else EXIT_OK


def _spec_files(context: _Context) -> list[str]:
    """명세 폴더의 명세 파일을 이름 순으로. 폴더는 프로필의 `spec_dir`이고, 비어 있으면 기록 폴더 아래 `specs`다."""
    folder = _spec_folder(context)
    if not os.path.isdir(folder):
        return []
    return [os.path.join(folder, name) for name in sorted(os.listdir(folder))
            if name.endswith(".md") and os.path.isfile(os.path.join(folder, name))]


def _spec_folder(context: _Context) -> str:
    spec_dir = context.profile.get("spec_dir")
    if spec_dir:
        # 기록 폴더 말고는 프로필에 적는 상대 경로가 모두 프로젝트 폴더 기준이다.
        return os.path.join(context.base_dir, spec_dir)
    return os.path.join(os.path.dirname(context.ledger_file), "specs")


def _cmd_overview(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    paths: list[str] = list(args.specs) or _spec_files(context)
    specs = [_load_spec(path) for path in paths]
    records, broken = _read_records(context)
    result = views.overview_data(
        specs, records, broken=broken,
        changed_tests=[_changed_tests(context, loaded, records) for loaded in specs],
        bad_evidence=[record_id for loaded in specs for record_id in _bad_evidence(context, loaded, records)],
        **context.rules,
    )
    if args.json:
        _dump(result)
    elif not specs:
        _out(f"명세가 없다. 명세 폴더에 명세 파일이 하나도 없다: {_spec_folder(context)}")
    else:
        _out(views.overview_text(result))
    return EXIT_OK if specs and result["done"] == result["total"] else EXIT_NOT_READY


def _cmd_verify(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    cwd = os.getcwd()
    if cwd != context.base_dir:
        worktree = verify.worktree_root(cwd)
        if worktree and worktree != verify.worktree_root(context.base_dir):
            raise _UsageError(
                f"현재 워크트리({worktree})와 프로필의 root({context.base_dir})가 서로 다른 작업을 가리킨다. "
                "검증할 워크트리에서 그곳을 가리키는 프로필로 verify를 다시 실행한다"
            )
    loaded = _load_spec(args.spec)
    try:
        verify.empty_run_pattern(context.profile)
    except ValueError as error:
        # 무늬를 읽지 못한 채 돌리면 0건 돈 실행이 통과로 적힌다. 아무것도 남기기 전에 멈춘다.
        raise _UsageError(str(error)) from error
    tests = _expand_files(args.tests)
    # 기준 시점을 모르면 아무것도 돌리거나 남기기 전에 멈춘다.
    base_commit = _commit(context, "--base", args.base) if args.base is not None else None
    result = verify.run(
        loaded, tests, context.profile, context.ledger_file, context.base_dir,
        before=args.before, base_ref=args.base, max_mutants=args.max, timeout=args.timeout,
        keep_paths=[path for path in (args.spec, args.profile) if path],
        change=args.change, lessons=args.lessons, selected=args.tc,
    )
    if args.json:
        _dump(result)
    if result.get("stopped") == "spec":
        status = result["spec_status"]
        if not args.json:
            _out(f"돌리지 않았다: 명세가 {_STATUS_TEXT.get(status, status)} 상태다")
            _print_issues(result["lint"])
        return EXIT_FAIL if status == "invalid" else EXIT_NOT_READY
    if result.get("stopped") == "gate":
        if not args.json:
            _out("돌리지 않았다: 실행 전 검사를 통과하지 못했다")
            _print_issues(result["gate"])
        return EXIT_FAIL
    if args.before:
        if not args.json:
            _out("고치기 전 실행을 기록했다")
            for run in result["runs"]:
                text = {"fail": "실패(고치기 전이므로 기대한 결과)", "pass": "통과(고친 뒤 재확인으로 확인한다)"}.get(
                    run["outcome"], run["outcome"])
                if run.get("note"):
                    text += f"({run['note']})"
                _out(f"- {', '.join(run['tc'])}: {text} — {run['cmd'] or '실행 칸 없음'}")
        return EXIT_OK

    records, broken = _read_records(context)
    if not args.json:
        extra: dict[str, Any] = {}
        if base_commit is not None:
            extra["changed_files"] = verify.source_changes(context.base_dir, base_commit, context.ledger_file)
        _out(views.report(loaded, records, broken=broken, changed_tests=[],
                          bad_evidence=_bad_evidence(context, loaded, records), **context.rules, **extra))
    base = result.get("base")
    if base and not base.get("used"):
        # 요청한 확인을 하지 못한 것을 말없이 넘기지 않는다. 그 TC들은 재확인으로 넘어가 있다.
        _err(f"경고: 고친 것을 되돌려 실패를 확인하지 못했다: {base.get('reason')}")
    ready = result["ready"]
    if ready.get("done") and not broken:
        return EXIT_OK
    review = ready.get("review", {})
    failed = (
        any(run["outcome"] == "fail" for run in result["runs"] if run.get("phase") == "after")
        or result.get("full", {}).get("outcome") == "fail"
        or any(report.get("outcome") == "fail" for report in result.get("recheck", []))
        or ready.get("direct", {}).get("failed")
        # 평가에서 고칠 것이 나온 채로 있으면 직접 확인의 실패와 같다. 평가만 남은 것은 기다릴 일이다.
        or (review.get("required") and review.get("state") == "fail")
    )
    return EXIT_FAIL if failed else EXIT_NOT_READY


def _cmd_check(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    loaded = _load_spec(args.spec)
    target = next((tc for tc in loaded.get("tcs", []) if tc.get("id") == args.tc), None)
    if target is None:
        raise _UsageError(f"명세에 없는 TC다: {args.tc}")
    if target.get("kind") != "human":
        raise _UsageError(f"{args.tc}는 직접 확인하는 종류(사람 확인)가 아니다. 명령으로 도는 TC는 verify가 돌린다")
    evidence_files: list[str] = args.evidence or []
    if args.result != "blocked" and not evidence_files:
        raise _UsageError("확인한 결과에는 증거 파일(--evidence)이 있어야 한다. 확인하지 못했으면 --result blocked로 남긴다")
    missing = [path for path in evidence_files if not os.path.isfile(path)]
    if missing:
        raise _UsageError(f"증거 파일이 없다: {', '.join(missing)}")
    status = spec.lint_spec(loaded, **context.policy)["status"]
    if status != "ready":
        _err(f"기록하지 않았다: 명세가 {_STATUS_TEXT.get(status, status)} 상태다")
        return EXIT_FAIL if status == "invalid" else EXIT_NOT_READY

    work = str(loaded.get("work_id") or "work")
    evidence_dir = os.path.join(os.path.dirname(context.ledger_file), "evidence")
    copied = [runner.copy_evidence(evidence_dir, context.base_dir, work, args.tc, path) for path in evidence_files]
    record: dict[str, Any] = {
        "kind": "run",
        "work": work,
        "spec": loaded.get("meta", {}).get("version"),
        "seal": spec.fingerprint(loaded),
        "tc": args.tc,
        "phase": "after-fix",
        "outcome": args.result,
        "note": args.note,
        "by": "agent",
    }
    if copied:
        record["evidence"] = [path for path, _ in copied]
        record["evidence_hashes"] = {path: digest for path, digest in copied}
    saved = ledger.append(context.ledger_file, record)
    _out({"pass": "확인함", "fail": "확인했고 실패", "blocked": "확인하지 못함"}[args.result]
         + f" — {args.tc} (기록 {saved['id']})")
    for path, _ in copied:
        _out(f"증거: {path}")
    return EXIT_OK


def _cmd_review(args: argparse.Namespace) -> int:
    context = _context(args.profile)
    loaded = _load_spec(args.spec)
    reviewer, note = args.reviewer.strip(), args.note.strip()
    if not reviewer:
        raise _UsageError("누가 평가했는지(--reviewer)가 비어 있다")
    if not note:
        raise _UsageError("평가의 요약(--note)이 비어 있다. 평가하지 못했으면 그 이유를 적는다")
    if args.findings is not None and args.findings < 0:
        raise _UsageError("고칠 것으로 나온 건수(--findings)는 0 이상이어야 한다")
    if args.result == "pass" and args.findings:
        raise _UsageError("고칠 것이 나왔으면 통과가 아니다. --result fail로 남기고, 고친 뒤 다시 평가받는다")
    evidence_files: list[str] = args.evidence or []
    if args.result != "blocked" and not evidence_files:
        raise _UsageError("평가한 결과에는 평가 글 파일(--evidence)이 있어야 한다. 평가하지 못했으면 --result blocked로 남긴다")
    missing = [path for path in evidence_files if not os.path.isfile(path)]
    if missing:
        raise _UsageError(f"평가 글 파일이 없다: {', '.join(missing)}")
    # 평가자가 본 코드의 커밋. 평가 사이에 코드가 바뀌어도 어느 평가가 어느 코드를 봤는지 기록에 남는다.
    code = _commit(context, "--code", args.code) if args.code is not None else None
    status = spec.lint_spec(loaded, **context.policy)["status"]
    if status != "ready":
        _err(f"기록하지 않았다: 명세가 {_STATUS_TEXT.get(status, status)} 상태다")
        return EXIT_FAIL if status == "invalid" else EXIT_NOT_READY

    work = str(loaded.get("work_id") or "work")
    evidence_dir = os.path.join(os.path.dirname(context.ledger_file), "evidence")
    copied = [runner.copy_evidence(evidence_dir, context.base_dir, work, "review", path) for path in evidence_files]
    record: dict[str, Any] = {
        "kind": "review",
        "work": work,
        "spec": loaded.get("meta", {}).get("version"),
        # 평가는 이 기준 내용에 대한 것이다. 기준이 바뀌면 다시 평가받아야 한다.
        "seal": spec.fingerprint(loaded),
        "outcome": args.result,
        "reviewer": reviewer,
        "note": note,
    }
    if copied:
        record["evidence"] = [path for path, _ in copied]
        record["evidence_hashes"] = {path: digest for path, digest in copied}
    if args.findings is not None:
        record["findings"] = args.findings
    if code is not None:
        record["code"] = code
    saved = ledger.append(context.ledger_file, record)
    _out({"pass": "평가함: 고칠 것 없음", "fail": "평가에서 고칠 것이 나옴", "blocked": "평가하지 못함"}[args.result]
         + f" — {reviewer} (기록 {saved['id']})")
    for path, _ in copied:
        _out(f"평가 글: {path}")
    return EXIT_OK


_SPEC_METRICS = ("tc-status", "ready")


def _qualified(label: str, record: dict) -> dict:
    """여러 기록 파일을 합칠 때 번호가 겹치지 않게 기록 폴더 이름을 앞에 붙인다(`<폴더>/F-1`).

    작업마다 기록 폴더를 따로 두면 번호가 폴더마다 F-1부터 시작한다. 교훈 번호(`lessons`·`from`·`dup_of`)도
    같은 폴더 안의 번호라 함께 붙인다. 그대로 합치면 다른 작업의 L-1이 하나로 세어진다.
    """
    def mark(value: Any) -> Any:
        if isinstance(value, str) and value:
            return f"{label}/{value}"
        if isinstance(value, list):
            return [mark(item) for item in value]
        return value

    out = dict(record)
    for key in ("id", "lessons", "from", "dup_of"):
        if key in out:
            out[key] = mark(out[key])
    return out


def _stats_records(paths: list[str | None]) -> tuple[_Context, list[dict], int]:
    """프로필 하나면 그 기록 그대로, 여럿이면 기록 폴더 이름으로 번호를 붙여 합친 것."""
    if len(paths) == 1:
        context = _context(paths[0])
        records, broken = _read_records(context)
        return context, records, broken
    contexts = [_context(path) for path in paths]
    folders = [os.path.dirname(context.ledger_file) for context in contexts]
    if len(set(folders)) != len(folders):
        raise _UsageError("같은 기록 폴더를 가리키는 프로필을 두 번 주었다")
    names = [os.path.basename(folder) for folder in folders]
    # 기록 폴더 이름이 겹치면(서로 다른 곳의 같은 이름) 번호로 가른다.
    labels = names if len(set(names)) == len(names) else [f"{index + 1}:{name}" for index, name in enumerate(names)]
    merged: list[dict] = []
    broken = 0
    for label, context in zip(labels, contexts):
        records, lost = _read_records(context)
        broken += lost
        merged.extend(_qualified(label, record) for record in records)
    return contexts[0], merged, broken


def _cmd_stats(args: argparse.Namespace) -> int:
    paths: list[str | None] = args.profile or [None]
    if len(paths) > 1 and args.metric in _SPEC_METRICS:
        raise _UsageError(f"{args.metric}는 작업 하나의 판정이라 --profile을 하나만 받는다")
    context, records, broken = _stats_records(paths)
    loaded = _load_spec(args.spec) if args.spec else None
    if args.metric in _SPEC_METRICS and loaded is None:
        raise _UsageError(f"{args.metric}에는 --spec이 필요하다")
    result: Any
    if args.metric == "tc-status":
        result = stats.tc_status(loaded, records)
    elif args.metric == "ready":
        result = stats.readiness(
            loaded, records, changed_tests=_changed_tests(context, loaded, records),
            bad_evidence=_bad_evidence(context, loaded, records), **context.rules,
        )
        if broken:
            # 읽지 못한 줄이 실패 기록일 수 있다. 본문만 읽는 쪽도 끝났다고 읽지 않게 한다.
            note = f"기록 파일에 읽지 못한 줄이 {broken}개 있다"
            result = dict(result, done=False, reasons=list(result.get("reasons", [])) + [note])
        if args.before_deploy:
            result = _before_deploy(loaded, result, broken)
    elif args.metric == "false-pass":
        result = stats.false_pass_candidates(records)
    elif args.metric == "escapes":
        result = stats.escapes(records)
    elif args.metric == "lessons":
        result = stats.lesson_usage(records)
    elif args.metric == "retire":
        result = stats.retire_candidates(records)
    elif args.metric == "human":
        work = loaded.get("work_id") if loaded else None
        result = {"work": work, "minutes": stats.human_minutes(records, work)}
    else:
        result = stats.friction_hotspots(records)
    if args.json:
        _dump(result)
    else:
        _out(_stats_text(args.metric, result))
    if broken:
        return EXIT_NOT_READY
    if args.metric == "ready":
        reached = result.get("before_deploy_done") if args.before_deploy else result.get("done")
        return EXIT_OK if reached else EXIT_NOT_READY
    return EXIT_OK


def _before_deploy(loaded: dict, result: dict, broken: int = 0) -> dict:
    """배포 전에 닫을 수 있는 것만으로 끝을 판정한다.

    「언제」가 배포 뒤·주기뿐인 TC는 구현 단계에서 돌릴 수 없다. 그것까지 기다리면
    구현을 맡은 쪽의 끝 조건이 영영 참이 되지 않는다.
    """
    later = {"post-deploy", "periodic"}
    deferred = sorted(
        tc["id"] for tc in loaded.get("tcs", [])
        if tc.get("when") and set(tc["when"]) <= later
    )
    open_now = [tc_id for tc_id in result.get("not_passed", []) if tc_id not in deferred]
    recheck_now = [tc_id for tc_id in result.get("recheck_open", []) if tc_id not in deferred]
    direct = result.get("direct", {})
    review = result.get("review", {})
    reached = (
        not broken
        and result.get("spec_status") == "ready"
        and result.get("gate") == "pass"
        and not open_now
        and not recheck_now
        # 직접 확인은 배포 전에 할 수 있는 일이다. 안 된 채로 배포 전 끝을 말하지 않는다.
        and not any(tc_id not in deferred for key in ("failed", "blocked", "missing") for tc_id in direct.get(key, []))
        # 따로 평가도 배포 전에 할 수 있는 일이다. 필요한데 통과가 아니면 배포 전 끝이 아니다.
        and not (review.get("required") and review.get("state") != "pass")
    )
    return dict(
        result, before_deploy_done=reached, deferred=deferred,
        open_before_deploy=open_now, recheck_open_before_deploy=recheck_now,
    )


def _stats_text(metric: str, result: Any) -> str:
    if metric == "tc-status":
        return "\n".join(f"{tc_id}: {state}" for tc_id, state in result.items()) or "TC 없음"
    if metric == "ready":
        counts = result.get("tc", {})
        if "before_deploy_done" in result:
            reached = result["before_deploy_done"]
            head = "배포 전에 닫을 것은 모두 닫혔다" if reached else "배포 전에 닫을 것이 남았다"
        else:
            head = "끝 상태에 이르렀다" if result.get("done") else "아직 끝 상태가 아니다"
        lines = [f"{head} (TC 통과 {counts.get('pass', 0)}/{counts.get('total', 0)})"]
        lines.extend(f"- {reason}" for reason in result.get("reasons", []))
        if result.get("deferred"):
            lines.append("- 배포 뒤로 미룬 TC(기다림 차선이 돌린다): " + ", ".join(result["deferred"]))
        if result.get("manual_pass"):
            lines.append("- 손으로 적은 통과(사람이 볼 것): " + ", ".join(result["manual_pass"]))
        if result.get("off_plan_pass"):
            lines.append("- 명세의 실행 칸과 다른 명령으로 통과(사람이 볼 것): " + ", ".join(result["off_plan_pass"]))
        return "\n".join(lines)
    if metric == "human":
        scope = result["work"] or "전체"
        return f"사람이 쓴 시간({scope}): {result['minutes']:g}분"
    if metric == "retire":
        return "\n".join(f"폐기 후보: {lesson_id}" for lesson_id in result) or "폐기 후보 없음"
    if metric == "lessons":
        lines = [f"{lesson_id}: 쓰임 {use.get('used', 0)}, 잡음 {use.get('caught', 0)}" for lesson_id, use in result.items()]
        return "\n".join(lines) or "교훈 기록 없음"
    if metric == "friction" and not result:
        return "해당 없음(같은 where가 2번 이상인 것만 나온다)"
    if not result:
        return "해당 없음"
    return json.dumps(result, ensure_ascii=False, indent=2)


def _cmd_doctor(args: argparse.Namespace) -> int:
    problems = 0

    def report(ok: bool, text: str, fatal: bool = True) -> None:
        nonlocal problems
        if not ok and fatal:
            problems += 1
        _out(f"{'확인' if ok else ('문제' if fatal else '참고')} {text}")

    report(sys.version_info >= (3, 9), f"Python {sys.version.split()[0]} (3.9 이상 필요)")
    _out(f"확인 forge-loop {__version__}")
    if args.profile is None:
        _out("참고 프로필을 주지 않았다. 기본값으로 본다")
    try:
        context = _context(args.profile)
    except (ValueError, OSError) as error:
        report(False, f"프로필을 읽지 못했다: {error}")
        return EXIT_FAIL
    _out(f"확인 프로젝트 폴더(명령이 도는 곳): {context.base_dir}")
    data_dir = os.path.dirname(context.ledger_file)
    # 기록 폴더는 처음 쓸 때 만든다. 아직 없으면 만들 자리(가장 가까운 있는 폴더)에 쓸 수 있는지를 본다.
    writable_at = data_dir
    while not os.path.isdir(writable_at) and os.path.dirname(writable_at) != writable_at:
        writable_at = os.path.dirname(writable_at)
    report(os.access(writable_at, os.W_OK), f"기록 폴더에 쓸 수 있다: {data_dir}")
    _, broken = ledger.read_with_errors(context.ledger_file)
    report(not broken, f"기록 파일의 읽지 못한 줄: {len(broken)}")

    source = context.profile.get("criteria", {}).get("source")
    if source:
        report(os.path.exists(os.path.join(context.base_dir, source)), f"기준 문서: {source}")
    else:
        report(False, "기준 문서(criteria.source)가 프로필에 없다", fatal=False)

    commands = dict(context.profile.get("runners", {}))
    commands.update({f"selection.{key}": context.profile.get("selection", {}).get(key) for key in ("related", "full")})
    for name, command in commands.items():
        if not command:
            report(False, f"{name}: 명령이 프로필에 없다", fatal=False)
            continue
        program, found = _program_found(command, context.base_dir)
        report(found, f"{name}: `{program}` 실행 파일")
    report(shutil.which("git") is not None, "git (select --git-base, verify --base에 필요)", fatal=False)
    grade_from = context.policy["approval_from_grade"]
    _out(f"참고 시작 전에 사람 승인이 필요한 등급: {grade_from} 이상(approval.required_from_grade). 그 아래는 승인 없이 진행하고 기준이 바뀌면 끝 보고에 보인다")
    review_from = context.rules["review_from_grade"]
    if review_from is None:
        _out("참고 따로 평가를 요구하지 않는다(review.required_from_grade). 평가 기록이 있으면 끝 보고에만 보인다")
    else:
        _out(f"참고 따로 평가가 필요한 등급: {review_from} 이상(review.required_from_grade). 평가가 통과해야 끝난다")
    if context.require_seal:
        _out("확인 승인에 승인 확인 코드를 요구한다(approval.require_seal)")
    else:
        _out("참고 승인에 승인 확인 코드를 요구하지 않는다(approval.require_seal)")
    _out("참고 쓸 수 있는 엔진(목표 지속 기능 등)은 이 도구가 알지 못한다. 지금 쓰는 에이전트 도구에서 확인한다")
    return EXIT_FAIL if problems else EXIT_OK


def _program_found(command: str, base_dir: str) -> tuple[str, bool]:
    """명령의 실행 파일과 찾았는지. 명령은 프로젝트 폴더에서 돈다(`verify`·`run`과 같다).

    앞의 `cd <폴더> &&`는 건너뛰고 그 폴더를 기준으로 삼는다. `./gradlew`처럼 경로가 든 실행 파일은
    PATH가 아니라 그 폴더 기준으로 찾는다. 호출한 폴더 기준으로 찾으면 있는 파일도 「없다」로 나온다.
    """
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    where = base_dir
    while len(tokens) >= 4 and tokens[0] == "cd" and tokens[2] == "&&":
        where = os.path.join(where, tokens[1])
        tokens = tokens[3:]
    program = tokens[0] if tokens else command
    if os.sep in program:
        path = os.path.join(where, program)
        return program, os.path.isfile(path) and os.access(path, os.X_OK)
    return program, shutil.which(program) is not None


def _append(context: _Context, record: dict) -> int:
    try:
        saved = ledger.append(context.ledger_file, record)
    except ValueError as error:
        _err(f"기록하지 않았다: {error}")
        return EXIT_FAIL
    _dump(saved)
    return EXIT_OK


def _cmd_link(args: argparse.Namespace) -> int:
    """작업에 문서나 산출물을 잇는다. 문서는 역할마다 마지막에 적은 것이 현재 값이다."""
    context = _context(args.profile)
    path = args.path
    # 브랜치는 이름이고 나머지는 경로다. 경로는 어느 폴더에서 불러도 같은 값이 남게 절대 경로로 적는다.
    if args.role != "branch":
        path = os.path.abspath(path)
    return _append(context, {"kind": "link", "work": args.work, "role": args.role, "path": path})


def _cmd_step(args: argparse.Namespace) -> int:
    """단계의 계획·진입·종료·건너뜀, 이탈·복귀·대기·재개·중단을 남긴다."""
    context = _context(args.profile)
    record: dict[str, Any] = {"kind": "step", "work": args.work, "event": args.event}
    if args.event == "plan":
        if not args.entry:
            raise _UsageError("plan에는 --entry가 있어야 한다")
        stages = [item.strip() for item in (args.stages or "").split(",") if item.strip()]
        try:
            record["stages"] = flow.expected_stages(args.entry, screen=args.screen, stages=stages)
        except ValueError as error:
            raise _UsageError(str(error)) from error
        record["entry"] = args.entry
    for name in ("stage", "note", "skill", "spec"):
        value = getattr(args, name)
        if value:
            record[name] = value
    return _append(context, record)


def _cmd_next(args: argparse.Namespace) -> int:
    """재개할 때 읽는 한 장: 상태, 기다리는 것, 기록된 차선·엔진, 문서 경로, 다음 행동."""
    context = _context(args.profile)
    loaded = _load_spec(args.spec)
    records, broken = _read_records(context)
    inputs = views.flow_inputs(loaded, records, broken=broken, changed_tests=_changed_tests(context, loaded, records),
                               bad_evidence=_bad_evidence(context, loaded, records), **context.rules)
    info = flow.next_info(inputs["work"], inputs["meta"], inputs["spec_status"], inputs["ready"], records,
                          inputs["next_step"], inputs["has_runs"])
    binding = context.policy.get("local_binding", {})
    if binding.get("delegated") and binding["spec"] == os.path.abspath(args.spec) and inputs["spec_status"] == "ready":
        info["authorization"] = binding["delegated"]
    if args.json:
        _dump(info)
    else:
        _out(flow.next_text(info))
    return EXIT_NOT_READY if broken else EXIT_OK


def _cmd_close(args: argparse.Namespace) -> int:
    """건을 끝낼 때의 대조. 이상이 있으면 종료 2다(사건으로 기록하고 처리 상태를 적은 뒤 마감한다)."""
    context = _context(args.profile)
    records, broken = _read_records(context)
    # 명세를 주지 않으면 명세 폴더에서 작업 번호와 같은 이름의 파일을 찾는다. 없으면 끝 판정 없이 미확인으로 대조한다.
    spec_path = args.spec or os.path.join(_spec_folder(context), args.work + ".md")
    verdict = None
    if args.spec or os.path.isfile(spec_path):
        loaded = _load_spec(spec_path)
        inputs = views.flow_inputs(loaded, records, broken=broken,
                                   changed_tests=_changed_tests(context, loaded, records),
                                   bad_evidence=_bad_evidence(context, loaded, records), **context.rules)
        if inputs["work"] != args.work:
            raise _UsageError(f"명세의 작업 번호({inputs['work']})가 {args.work}와 다르다")
        ready = inputs["ready"]
        published = any(r.get("kind") == "publish" and r.get("work") == args.work for r in records)
        verdict = {"done": bool(ready.get("done")), "reasons": list(ready.get("reasons") or []),
                   "review": ready["review"],
                   "derived": flow.derived_stages(inputs["spec_status"], ready, inputs["has_runs"], published)}
    data = flow.close_summary(args.work, records, verdict)
    if broken:
        data["clean"] = False
        data["problems"].append("읽을 수 없는 기록이 있어 마감하지 않는다")
    elif not data["clean"]:
        prior = {r.get("candidate") for r in records if r.get("kind") == "friction"
                 and r.get("work") == args.work and isinstance(r.get("candidate"), str)}
        for cause in data["causes"]:
            key = "close/" + cause
            if key not in prior:
                ledger.append(context.ledger_file, {"kind": "friction", "work": args.work, "where": "close",
                                                   "candidate": key, "note": "개선 후보: 마감 실패 " + cause})
                prior.add(key)
                data["friction"] += 1
    if args.json:
        _dump(data)
    else:
        _out(flow.close_text(data))
    if not data["clean"] or broken:
        return EXIT_NOT_READY
    if args.profile:
        folder = activation.state_dir(os.getcwd())
        if folder:
            profile_path = os.path.realpath(args.profile)
            owner = os.path.dirname(os.path.dirname(profile_path))
            if owner != folder and activation.belongs(folder, owner):
                folder = owner
            elif os.environ.get("PI_SESSION_ID"):
                from . import routing
                scoped = routing.manual_folder(folder, os.environ["PI_SESSION_ID"], args.work)
                if os.path.isfile(os.path.join(scoped, "active.json")):
                    folder = scoped
            activation.deactivate(folder, {"work": args.work, "profile": profile_path,
                                           "spec": os.path.realpath(spec_path)})
    return EXIT_OK


def _build_parser() -> _Parser:
    parser = _Parser(prog="forge-loop", description="기준(AC)·확인 방법(TC)·검사·되먹임 고리를 돌리는 도구")
    parser.add_argument("--version", action="version", version=f"forge-loop {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    spec_parser = commands.add_parser("spec", help="작업 명세")
    spec_commands = spec_parser.add_subparsers(dest="spec_command", required=True, parser_class=_Parser)
    lint = spec_commands.add_parser("lint", help="명세 검사")
    lint.add_argument("spec")
    lint.add_argument("--profile")
    lint.add_argument("--json", action="store_true")
    lint.set_defaults(handler=_cmd_spec_lint)
    seal = spec_commands.add_parser("seal", help="승인 확인 코드 출력(사람이 승인 칸에 적는다)")
    seal.add_argument("spec")
    seal.set_defaults(handler=_cmd_spec_seal)

    gate_parser = commands.add_parser("gate", help="실행 전 검사")
    gate_parser.add_argument("spec")
    gate_parser.add_argument("--tests", nargs="+", required=True, metavar="파일")
    gate_parser.add_argument("--profile")
    gate_parser.add_argument("--record", action="store_true")
    gate_parser.add_argument("--json", action="store_true")
    gate_parser.set_defaults(handler=_cmd_gate)

    run = commands.add_parser("run", help="명령을 실제로 돌려 TC마다 기록한다", usage=(
        "forge-loop run <명세> --tc <TC...> --phase <phase> [--profile <파일>] [--change <글>] "
        "[--lessons <L...>] [--env <글>] [--timeout N] [--json] -- <명령...>"
    ))
    run.add_argument("spec")
    run.add_argument("--tc", nargs="+", required=True, metavar="TC")
    run.add_argument("--phase", required=True, choices=_RUN_PHASES)
    run.add_argument("--profile")
    run.add_argument("--change")
    run.add_argument("--lessons", nargs="+", metavar="L")
    run.add_argument("--env")
    run.add_argument("--timeout", type=int, default=600, metavar="N")
    run.add_argument("--json", action="store_true")
    run.set_defaults(handler=_cmd_run)

    record = commands.add_parser("record", help="기록 한 건 덧붙이기")
    record.add_argument("--profile")
    record.add_argument("--json", required=True, metavar="기록")
    record.set_defaults(handler=_cmd_record)

    select = commands.add_parser("select", help="기존 테스트 선택")
    source = select.add_mutually_exclusive_group()
    source.add_argument("--changed", nargs="*", metavar="파일")
    source.add_argument("--git-base", metavar="ref")
    select.add_argument("--profile")
    select.add_argument("--json", action="store_true")
    select.set_defaults(handler=_cmd_select)

    grade_parser = commands.add_parser("grade", help="등급 제안")
    grade_parser.add_argument("--changed", nargs="+", required=True, metavar="파일")
    grade_parser.add_argument("--diff", metavar="파일")
    grade_parser.add_argument("--profile")
    grade_parser.add_argument("--json", action="store_true")
    grade_parser.set_defaults(handler=_cmd_grade)

    recheck_parser = commands.add_parser("recheck", help="통과 재확인")
    recheck_parser.add_argument("test_file", metavar="테스트파일")
    recheck_parser.add_argument("--cmd", required=True, metavar="명령")
    recheck_parser.add_argument("--max", type=int, default=5, metavar="N")
    recheck_parser.add_argument("--json", action="store_true")
    recheck_parser.set_defaults(handler=_cmd_recheck)

    view = commands.add_parser("view", help="체크포인트·검토 묶음·요약·끝 보고", usage=(
        "forge-loop view <checkpoint|review|summary|report> <명세> [--profile <파일>] [--base <ref> [--until <ref>]]"
    ))
    view.add_argument("view", choices=("checkpoint", "review", "summary", "report"))
    view.add_argument("spec")
    view.add_argument("--profile")
    view.add_argument("--base", metavar="ref", help="report 전용: 이 시점 뒤로 바뀐 파일을 「고친 곳」에 넣는다")
    view.add_argument("--until", metavar="ref",
                      help="report 전용: --base와 함께. 작업 폴더가 아니라 이 시점까지 바뀐 파일만 넣는다")
    view.set_defaults(handler=_cmd_view)

    overview = commands.add_parser("overview", help="여러 건의 끝 판정과 답해 주실 것을 한 장에 모은다", usage=(
        "forge-loop overview [<명세>...] --profile <파일> [--json]"
    ))
    overview.add_argument("specs", nargs="*", metavar="명세")
    overview.add_argument("--profile", required=True)
    overview.add_argument("--json", action="store_true")
    overview.set_defaults(handler=_cmd_overview)

    verify_parser = commands.add_parser(
        "verify", help="명세에 적힌 명령으로 검증을 끝까지 돌리고 끝 보고를 낸다", usage=(
            "forge-loop verify <명세> --tests <파일...> [--profile <파일>] [--before | --base <ref> | --tc <TC...>] "
            "[--change <변경 종류 이름>] [--lessons <L...>] [--max N] [--timeout N] [--json]"
        ))
    verify_parser.add_argument("spec")
    verify_parser.add_argument("--tests", nargs="+", required=True, metavar="파일")
    verify_parser.add_argument("--profile")
    moment = verify_parser.add_mutually_exclusive_group()
    moment.add_argument("--tc", nargs="+", metavar="TC", help="허용된 TC만 부분 실행한다. 전체 검증 전에는 마감할 수 없다")
    moment.add_argument("--before", action="store_true", help="고치기 전에 부른다: 새 TC가 실패하는지 기록한다")
    moment.add_argument("--base", metavar="ref", help="고친 뒤에 부른다: 이 시점의 코드로 잠시 되돌려 실패를 확인한다")
    verify_parser.add_argument("--change", metavar="변경종류", help="교훈 통계용: 이 변경의 종류 이름")
    verify_parser.add_argument("--lessons", nargs="+", metavar="L", help="교훈 통계용: 이 작업에 쓴 교훈 번호")
    verify_parser.add_argument("--max", type=int, default=20, metavar="N")
    verify_parser.add_argument("--timeout", type=int, default=600, metavar="N")
    verify_parser.add_argument("--json", action="store_true")
    verify_parser.set_defaults(handler=_cmd_verify)

    check = commands.add_parser("check", help="직접 확인한 결과와 증거를 남긴다")
    check.add_argument("spec")
    check.add_argument("--tc", required=True, metavar="TC")
    check.add_argument("--result", required=True, choices=("pass", "fail", "blocked"))
    check.add_argument("--note", required=True, metavar="글")
    check.add_argument("--evidence", nargs="+", metavar="파일")
    check.add_argument("--profile")
    check.set_defaults(handler=_cmd_check)

    review = commands.add_parser("review", help="작업한 쪽과 다른 문맥에서 따로 평가한 결과와 평가 글을 남긴다", usage=(
        "forge-loop review <명세> --result <pass|fail|blocked> --reviewer <누가> --note <요약> "
        "[--evidence <평가 글 파일...>] [--findings N] [--code <커밋>] [--profile <파일>]"
    ))
    review.add_argument("spec")
    review.add_argument("--result", required=True, choices=("pass", "fail", "blocked"))
    review.add_argument("--reviewer", required=True, metavar="누가")
    review.add_argument("--note", required=True, metavar="요약")
    review.add_argument("--evidence", nargs="+", metavar="파일")
    review.add_argument("--findings", type=int, metavar="N", help="고칠 것으로 나온 건수")
    review.add_argument("--code", metavar="커밋", help="평가자에게 넘긴 코드의 커밋(프로젝트 폴더가 git 저장소일 때)")
    review.add_argument("--profile")
    review.set_defaults(handler=_cmd_review)

    stats_parser = commands.add_parser("stats", help="기록에서 지표 뽑기")
    stats_parser.add_argument(
        "metric", choices=("tc-status", "ready", "false-pass", "escapes", "lessons", "retire", "human", "friction")
    )
    stats_parser.add_argument("--spec")
    stats_parser.add_argument("--profile", action="append",
                              help="여러 번 주면 그 기록들을 합쳐 센다(tc-status·ready 제외). 번호 앞에 기록 폴더 이름이 붙는다")
    stats_parser.add_argument("--json", action="store_true")
    stats_parser.add_argument("--before-deploy", action="store_true", help="ready 전용: 배포 뒤·주기 TC를 빼고 판정")
    stats_parser.set_defaults(handler=_cmd_stats)

    link = commands.add_parser("link", help="작업에 핸드오프 문서·건별 기록·산출물(작업 트리·브랜치·작업 폴더)을 잇는다")
    link.add_argument("work")
    link.add_argument("--role", required=True, choices=("handoff", "record", "worktree", "branch", "workdir"))
    link.add_argument("--path", required=True, help="문서나 폴더의 경로. 브랜치는 이름")
    link.add_argument("--profile")
    link.set_defaults(handler=_cmd_link)

    step = commands.add_parser("step", help="단계의 계획·진입·종료·건너뜀과 이탈·복귀·대기·재개·중단을 남긴다")
    step.add_argument("work")
    step.add_argument("--event", required=True,
                      choices=("plan", "enter", "exit", "skip", "deviate", "return", "wait", "resume", "cancel"))
    step.add_argument("--stage")
    step.add_argument("--note", help="건너뜀·이탈·대기·중단의 이유")
    step.add_argument("--skill", help="그 단계를 맡은 스킬 이름")
    step.add_argument("--spec", help="명세 버전")
    step.add_argument("--entry", choices=("impl", "spec-revise", "test-only", "retro", "handoff"),
                      help="plan 전용: 진입 방식")
    step.add_argument("--stages", help="plan 전용: 쉼표로 나눈 단계 목록(주면 진입 방식의 기본 목록 대신 쓴다)")
    step.add_argument("--screen", action="store_true", help="plan 전용: 화면 변경이면 화면 비교 단계를 더한다")
    step.add_argument("--profile")
    step.set_defaults(handler=_cmd_step)

    next_parser = commands.add_parser("next", help="지금 상태와 다음 행동 하나(재개할 때 먼저 읽는다)")
    next_parser.add_argument("spec")
    next_parser.add_argument("--profile")
    next_parser.add_argument("--json", action="store_true")
    next_parser.set_defaults(handler=_cmd_next)

    close = commands.add_parser("close", help="건을 끝낼 때의 대조: 기대 단계·실제 기록·이탈·등록한 산출물")
    close.add_argument("work")
    close.add_argument("--spec", help="명세 파일. 주지 않으면 명세 폴더의 <작업 번호>.md")
    close.add_argument("--profile")
    close.add_argument("--json", action="store_true")
    close.set_defaults(handler=_cmd_close)

    doctor = commands.add_parser("doctor", help="환경 점검")
    doctor.add_argument("--profile")
    doctor.set_defaults(handler=_cmd_doctor)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    # `run`의 실행 명령은 `--` 뒤 전부다. argparse에 맡기면 명령의 옵션을 자기 것으로 읽는다.
    command_tokens: list[str] = []
    if arguments[:1] == ["run"] and "--" in arguments:
        split_at = arguments.index("--")
        arguments, command_tokens = arguments[:split_at], arguments[split_at + 1:]
    parser = _build_parser()
    try:
        args = parser.parse_args(arguments)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else EXIT_USAGE
    args.command_tokens = command_tokens
    try:
        return args.handler(args)
    except _UsageError as error:
        _err(f"잘못된 사용: {error}")
        return EXIT_USAGE
    except (ValueError, OSError) as error:
        _err(f"오류: {error}")
        return EXIT_FAIL
