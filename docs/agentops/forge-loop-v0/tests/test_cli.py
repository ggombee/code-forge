"""명령줄을 실제 프로세스로 돌려 종료 코드와 모듈 연결을 확인한다."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "forge-loop")
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "spec")
READY_SPEC = os.path.join(ROOT, "examples", "spec-example.md")


def run_cli(*args: str, cwd: str | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, BIN, *args], capture_output=True, text=True, cwd=cwd, timeout=120,
                          env=dict(os.environ, **env) if env else None)


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="forge-loop-cli-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.profile = os.path.join(self.folder, "profile.json")
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"selection": {"related": "run-tests {files}", "full": "run-tests"}}, handle)
        # 등급과 관계없이 항상 승인을 요구하는 프로필(같은 폴더라 기록 파일은 같다).
        self.strict_profile = os.path.join(self.folder, "strict.json")
        with open(self.strict_profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 0}}, handle)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def record(self, record: dict) -> subprocess.CompletedProcess:
        return run_cli("record", "--profile", self.profile, "--json", json.dumps(record, ensure_ascii=False))

    def data_dir(self) -> str:
        """기록 폴더. 프로필 파일 곁에 생긴다."""
        return os.path.join(os.path.dirname(self.profile), ".forge-loop")

    def ledger_lines(self) -> list[dict]:
        path = os.path.join(self.data_dir(), "ledger.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def run_lines(self) -> list[dict]:
        """실행 전 검사 기록을 뺀 기록."""
        return [line for line in self.ledger_lines() if line.get("phase") != "gate"]

    def gate_recorded(self, text: str = "// tc: TC-1, TC-2, TC-3\n", spec_path: str = READY_SPEC) -> int:
        tests = self.write("tests/all.test.js", text)
        return run_cli("gate", spec_path, "--tests", tests, "--profile", self.profile, "--record").returncode

    def looked(self, tc_id: str = "TC-5", spec_path: str = READY_SPEC) -> int:
        """직접 확인하는 TC를 증거와 함께 확인한 것으로 남긴다."""
        shot = self.write(f"shots/{tc_id}.png", "갈무리")
        return run_cli("check", spec_path, "--tc", tc_id, "--result", "pass", "--note", "눌러서 확인",
                       "--evidence", shot, "--profile", self.profile).returncode


class ExitCodeTest(CliTestCase):
    def test_spec_lint_exit_code_follows_status(self) -> None:
        cases = {
            READY_SPEC: 0,
            os.path.join(FIXTURES, "s003-uncovered-ac.md"): 1,
            os.path.join(FIXTURES, "s005-blocked.md"): 2,
            os.path.join(FIXTURES, "s007-draft.md"): 2,
        }
        for path, expected in cases.items():
            with self.subTest(spec=os.path.basename(path)):
                self.assertEqual(run_cli("spec", "lint", path, "--profile", self.strict_profile).returncode, expected)

    def test_approval_is_asked_only_from_the_profile_grade(self) -> None:
        draft = os.path.join(FIXTURES, "s007-draft.md")
        self.assertEqual(run_cli("spec", "lint", draft, "--profile", self.strict_profile).returncode, 2)
        self.assertEqual(run_cli("spec", "lint", draft, "--profile", self.profile).returncode, 0,
                         "기본 프로필은 등급 2부터만 시작 전 승인을 요구한다")

    def test_spec_lint_json_is_the_lint_result(self) -> None:
        done = run_cli("spec", "lint", os.path.join(FIXTURES, "s003-uncovered-ac.md"), "--json")
        result = json.loads(done.stdout)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("S003", [issue["code"] for issue in result["errors"]])

    def test_wrong_usage_is_exit_3(self) -> None:
        self.assertEqual(run_cli("no-such-command").returncode, 3)
        self.assertEqual(run_cli("spec", "lint", os.path.join(self.folder, "none.md")).returncode, 3)
        self.assertEqual(run_cli("record", "--profile", self.profile, "--json", "{not json").returncode, 3)
        self.assertEqual(run_cli("stats", "tc-status", "--profile", self.profile).returncode, 3)
        self.assertEqual(run_cli("view", "summary", READY_SPEC, "--profile", os.path.join(self.folder, "x.json")).returncode, 3)


class RecordTest(CliTestCase):
    def test_valid_record_is_stored_next_to_the_profile(self) -> None:
        done = self.record({"kind": "friction", "where": "spec", "note": "칸이 모자라다"})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["id"], "X-1")
        self.assertEqual([line["id"] for line in self.ledger_lines()], ["X-1"])

    def test_invalid_record_is_exit_1_and_nothing_is_stored(self) -> None:
        done = self.record({"kind": "run", "work": "W-1", "spec": "v1", "outcome": "passed", "phase": "after-fix", "tc": "TC-1"})
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.ledger_lines(), [])


class GateTest(CliTestCase):
    def gate(self, *tests: str, record: bool = False) -> subprocess.CompletedProcess:
        extra = ["--record"] if record else []
        return run_cli("gate", READY_SPEC, "--tests", *tests, "--profile", self.profile, "--json", *extra)

    def all_tc_ids(self) -> list[str]:
        done = run_cli("stats", "tc-status", "--spec", READY_SPEC, "--profile", self.profile, "--json")
        return list(json.loads(done.stdout))

    def test_missing_markers_fail_and_full_markers_pass(self) -> None:
        empty = self.write("tests/empty.test.js", "// 표식 없음\n")
        failed = self.gate(empty)
        self.assertEqual(failed.returncode, 1)
        self.assertIn("G001", [issue["code"] for issue in json.loads(failed.stdout)["errors"]])

        marked = self.write("tests/marked.test.js", "".join(f"// tc: {tc_id}\n" for tc_id in self.all_tc_ids()))
        passed = self.gate(marked)
        self.assertEqual(passed.returncode, 0, passed.stdout)

    def test_folder_is_expanded_and_forbidden_pattern_is_found_inside(self) -> None:
        self.write("tests/all.test.js", "".join(f"// tc: {tc_id}\n" for tc_id in self.all_tc_ids()))
        self.assertEqual(self.gate(os.path.join(self.folder, "tests")).returncode, 0)
        self.write("tests/deep/only.test.js", "test.only('x', () => {});\n")
        failed = self.gate(os.path.join(self.folder, "tests"))
        self.assertEqual(failed.returncode, 1)
        self.assertIn("G010", [issue["code"] for issue in json.loads(failed.stdout)["errors"]])

    def test_record_flag_stores_a_gate_run(self) -> None:
        self.gate(self.write("tests/empty.test.js", "\n"), record=True)
        lines = self.ledger_lines()
        self.assertEqual([(line["kind"], line["phase"], line["outcome"]) for line in lines], [("run", "gate", "fail")])
        self.assertIn("G001", lines[0]["codes"])


class SelectGradeTest(CliTestCase):
    def select(self, *args: str) -> dict:
        done = run_cli("select", *args, "--profile", self.profile, "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_select_modes(self) -> None:
        self.assertEqual(self.select()["mode"], "full", "바뀐 파일을 모르면 전체")
        self.assertEqual(self.select("--changed")["mode"], "none")
        related = self.select("--changed", "src/a.js", "src/b c.js")
        self.assertEqual((related["mode"], related["command"]), ("related", "run-tests src/a.js 'src/b c.js'"))
        self.assertEqual(self.select("--changed", "src/a.js", "package.json")["mode"], "full")

    def test_grade_without_diff_is_not_confident_and_exit_2(self) -> None:
        done = run_cli("grade", "--changed", "src/a.css", "--profile", self.profile, "--json")
        result = json.loads(done.stdout)
        self.assertEqual((result["grade"], result["confident"], done.returncode), (1, False, 2))

    def test_grade_zero_for_spacing_only_diff(self) -> None:
        diff = self.write("change.diff", (
            "diff --git a/src/a.css b/src/a.css\n--- a/src/a.css\n+++ b/src/a.css\n"
            "@@ -1,3 +1,3 @@\n .box {\n-  padding: 4px;\n+  padding: 8px;\n }\n"
        ))
        done = run_cli("grade", "--changed", "src/a.css", "--diff", diff, "--profile", self.profile, "--json")
        self.assertEqual((json.loads(done.stdout)["grade"], done.returncode), (0, 0))


class ViewStatsTest(CliTestCase):
    def test_views_count_only_what_the_ledger_holds(self) -> None:
        before = run_cli("view", "checkpoint", READY_SPEC, "--profile", self.profile)
        self.assertEqual(before.returncode, 0, before.stderr)
        self.assertIn("통과 0", before.stdout)

        run = {"kind": "run", "work": "W-20260101-delete-count", "spec": "v1", "tc": "TC-1",
               "phase": "after-fix", "outcome": "pass", "evidence": "test/list.test.js"}
        self.assertEqual(self.record(run).returncode, 0)
        self.assertEqual(self.record(dict(run, work="W-other")).returncode, 0)

        status = json.loads(run_cli("stats", "tc-status", "--spec", READY_SPEC, "--profile", self.profile, "--json").stdout)
        self.assertEqual(status["TC-1"], "pass")
        self.assertEqual(sorted(set(status.values()) - {"pass"}), ["미실행"])
        self.assertEqual(sum(1 for value in status.values() if value == "pass"), 1, "다른 작업의 기록은 세지 않는다")

        after = run_cli("view", "checkpoint", READY_SPEC, "--profile", self.profile)
        self.assertIn("통과 1", after.stdout)
        for view in ("review", "summary"):
            with self.subTest(view=view):
                self.assertEqual(run_cli("view", view, READY_SPEC, "--profile", self.profile).returncode, 0)

    def test_human_minutes_are_scoped_by_spec(self) -> None:
        self.record({"kind": "human", "work": "W-20260101-delete-count", "step": "review", "minutes": 7})
        self.record({"kind": "human", "work": "W-other", "step": "review", "minutes": 30})
        scoped = json.loads(run_cli("stats", "human", "--spec", READY_SPEC, "--profile", self.profile, "--json").stdout)
        everything = json.loads(run_cli("stats", "human", "--profile", self.profile, "--json").stdout)
        self.assertEqual((scoped["minutes"], everything["minutes"]), (7, 37))

    def test_broken_ledger_line_is_reported_and_exit_2(self) -> None:
        run = {"kind": "run", "work": "W-20260101-delete-count", "spec": "v1", "tc": "TC-1",
               "phase": "after-fix", "outcome": "pass", "evidence": "test/list.test.js"}
        self.assertEqual(self.record(run).returncode, 0)
        with open(os.path.join(self.folder, ".forge-loop", "ledger.jsonl"), "a", encoding="utf-8") as handle:
            handle.write('{"kind":"run","work":"W-20260101-delete-count","spec":"v1","tc":"TC-1","phase":"after-fix","outcome":"fa\n')
        for command in (("view", "summary", READY_SPEC), ("stats", "tc-status", "--spec", READY_SPEC)):
            with self.subTest(command=command[:2]):
                done = run_cli(*command, "--profile", self.profile)
                self.assertEqual(done.returncode, 2, "잘린 줄이 실패 기록일 수 있다. 통과로 끝내지 않는다")
                self.assertIn("읽지 못한 줄", done.stderr)

    def unit_profile(self, name: str) -> str:
        """작업마다 따로 둔 프로필과 기록 폴더(`<name>-data`)."""
        path = self.write(f"{name}-profile.json", json.dumps({"data_dir": f"{name}-data"}))
        return path

    def test_stats_add_up_ledgers_of_several_units(self) -> None:
        first, second = self.unit_profile("unit-a"), self.unit_profile("unit-b")
        for path, work in ((first, "W-a"), (second, "W-b")):
            for record in (
                {"kind": "friction", "where": "게시 절차", "note": f"{work}: 끝 판정을 보지 않고 게시했다"},
                {"kind": "run", "work": work, "spec": "v1", "tc": "TC-1", "phase": "after-fix", "outcome": "pass",
                 "lessons": ["L-1"], "evidence": "x.log"},
                {"kind": "finding", "work": work, "found_at": "alpha", "class": "missing-criteria", "should_catch": "spec"},
                {"kind": "lesson", "id": "L-1", "from": ["F-1"], "change": f"{work}의 교훈", "status": "draft"},
            ):
                done = run_cli("record", "--profile", path, "--json", json.dumps(record, ensure_ascii=False))
                self.assertEqual(done.returncode, 0, done.stderr)
        each = json.loads(run_cli("stats", "friction", "--profile", first, "--json").stdout)
        self.assertEqual(each, [], "기록 폴더 하나만 보면 같은 마찰이 한 번뿐이다")
        both = ("--profile", first, "--profile", second, "--json")
        hot = json.loads(run_cli("stats", "friction", *both).stdout)
        self.assertEqual([(item["where"], item["count"]) for item in hot], [("게시 절차", 2)])
        lessons = json.loads(run_cli("stats", "lessons", *both).stdout)
        self.assertEqual(lessons, {"unit-a-data/L-1": {"used": 1, "caught": 0},
                                   "unit-b-data/L-1": {"used": 1, "caught": 0}},
                         "폴더마다 따로 매긴 교훈 번호를 하나로 세지 않는다")
        escapes = json.loads(run_cli("stats", "escapes", *both).stdout)
        self.assertEqual(escapes["by_found_at"], {"alpha": 2})
        false_pass = json.loads(run_cli("stats", "false-pass", *both).stdout)
        self.assertEqual([item["finding"] for item in false_pass], ["unit-a-data/F-1", "unit-b-data/F-1"])

    def test_judging_one_unit_takes_one_profile(self) -> None:
        first, second = self.unit_profile("unit-a"), self.unit_profile("unit-b")
        done = run_cli("stats", "ready", "--spec", READY_SPEC, "--profile", first, "--profile", second)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        again = run_cli("stats", "friction", "--profile", first, "--profile", first)
        self.assertEqual(again.returncode, 3, "같은 기록을 두 번 세지 않는다")


class RunTest(CliTestCase):
    WORK = "W-20260101-delete-count"

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.gate_recorded(), 0)

    def run_tc(self, spec_path: str, *command: str, tc: tuple[str, ...] = ("TC-1", "TC-2")) -> subprocess.CompletedProcess:
        return run_cli("run", spec_path, "--tc", *tc, "--phase", "after-fix", "--profile", self.profile, "--", *command)

    def test_command_is_executed_and_recorded_for_each_tc(self) -> None:
        passed = self.run_tc(READY_SPEC, sys.executable, "-c", "print('검사 3개 통과')")
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        lines = self.run_lines()
        self.assertEqual([(line["tc"], line["outcome"], line["by"], line["exit_code"]) for line in lines],
                         [("TC-1", "pass", "tool", 0), ("TC-2", "pass", "tool", 0)])
        with open(os.path.join(self.folder, lines[0]["evidence"]), encoding="utf-8") as handle:
            self.assertIn("검사 3개 통과", handle.read(), "증거 파일에 실제 출력이 남는다")

    def test_outcome_follows_the_real_exit_code(self) -> None:
        failed = self.run_tc(READY_SPEC, sys.executable, "-c", "import sys; sys.exit(1)", tc=("TC-1",))
        missing = self.run_tc(READY_SPEC, "no-such-command-forge-loop", tc=("TC-1",))
        self.assertEqual((failed.returncode, missing.returncode), (1, 2))
        self.assertEqual([line["outcome"] for line in self.run_lines()], ["fail", "error"],
                         "실행하지 못한 것은 실패가 아니라 판정하지 못한 것이다")

    def test_shell_sentence_given_as_one_token_keeps_its_operators(self) -> None:
        done = self.run_tc(READY_SPEC, f"{sys.executable} -c 'print(1)' && {sys.executable} -c 'import sys; sys.exit(1)'", tc=("TC-1",))
        self.assertEqual(done.returncode, 1)

    def test_nothing_runs_while_the_spec_is_not_ready(self) -> None:
        marker = os.path.join(self.folder, "ran.txt")
        done = run_cli("run", os.path.join(FIXTURES, "s007-draft.md"), "--tc", "TC-1", "--phase", "after-fix",
                       "--profile", self.strict_profile, "--", sys.executable, "-c", f"open({marker!r}, 'w').close()")
        self.assertEqual(done.returncode, 2)
        self.assertFalse(os.path.exists(marker), "승인 전에는 명령을 돌리지 않는다")
        self.assertEqual(self.run_lines(), [])

    def test_unknown_tc_and_missing_command_are_usage_errors(self) -> None:
        self.assertEqual(self.run_tc(READY_SPEC, "true", tc=("TC-99",)).returncode, 3)
        self.assertEqual(run_cli("run", READY_SPEC, "--tc", "TC-1", "--phase", "after-fix", "--profile", self.profile).returncode, 3)
        self.assertEqual(self.run_lines(), [])

    def test_hand_written_pass_needs_evidence_and_is_marked_manual(self) -> None:
        run = {"kind": "run", "work": self.WORK, "spec": "v1", "tc": "TC-1", "phase": "after-fix", "outcome": "pass"}
        self.assertEqual(self.record(run).returncode, 1, "증거 없는 통과는 적지 못한다")
        self.assertEqual(self.record(dict(run, evidence="사람이 다른 환경에서 확인")).returncode, 0)
        self.assertEqual([line["by"] for line in self.run_lines()], ["manual"])

    def test_record_cannot_forge_a_tool_run_or_a_gate_pass(self) -> None:
        run = {"kind": "run", "work": self.WORK, "spec": "v1", "tc": "TC-1", "phase": "after-fix",
               "outcome": "pass", "evidence": "없는.log", "by": "tool"}
        self.assertEqual(self.record(run).returncode, 0)
        self.assertEqual([line["by"] for line in self.run_lines()], ["manual"], "손으로 적은 기록은 도구 실행으로 세지 않는다")
        before = len(self.ledger_lines())
        gate_pass = {"kind": "run", "work": self.WORK, "spec": "v1", "phase": "gate", "outcome": "pass"}
        self.assertEqual(self.record(gate_pass).returncode, 1)
        self.assertEqual(len(self.ledger_lines()), before)

    def test_each_run_keeps_its_own_evidence_file(self) -> None:
        for word in ("FIRST", "SECOND"):
            self.assertEqual(self.run_tc(READY_SPEC, sys.executable, "-c", f"print('{word}')", tc=("TC-1",)).returncode, 0)
        first, second = [line["evidence"] for line in self.run_lines()]
        self.assertNotEqual(first, second)
        with open(os.path.join(self.folder, first), encoding="utf-8") as handle:
            self.assertIn("FIRST", handle.read(), "뒤의 실행이 앞의 증거를 덮어쓰지 않는다")
        evidence_dir = os.path.join(self.folder, ".forge-loop", "evidence")
        for path in (first, second):
            self.assertEqual(os.path.dirname(os.path.join(self.folder, path)), evidence_dir)

    def test_command_is_marked_when_it_differs_from_the_planned_run(self) -> None:
        self.run_tc(READY_SPEC, sys.executable, "-c", "pass", tc=("TC-1",))
        self.run_tc(READY_SPEC, "echo node --test", tc=("TC-2",))
        self.assertEqual([(line["tc"], line["cmd_matches_spec"]) for line in self.run_lines()],
                         [("TC-1", False), ("TC-2", True)])

    def test_terminating_the_tool_ends_the_command_it_started(self) -> None:
        pid_file = os.path.join(self.folder, "child.pid")
        script = f"import os, time; open({pid_file!r}, 'w').write(str(os.getpid())); time.sleep(60)"
        tool = subprocess.Popen(
            [sys.executable, BIN, "run", READY_SPEC, "--tc", "TC-1", "--phase", "after-fix",
             "--profile", self.profile, "--", sys.executable, "-c", script],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(lambda: tool.poll() is None and tool.kill())
        deadline = time.monotonic() + 20
        while not (os.path.exists(pid_file) and os.path.getsize(pid_file)) and time.monotonic() < deadline:
            time.sleep(0.05)
        with open(pid_file, encoding="utf-8") as handle:
            child = int(handle.read())
        tool.terminate()
        self.assertEqual(tool.wait(timeout=20), 128 + signal.SIGTERM)
        gone = False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not gone:
            try:
                os.kill(child, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                gone = True
        self.assertTrue(gone, "도구가 끝나면 돌리던 명령도 끝나야 한다")


class ReadyTest(CliTestCase):
    MACHINE_TCS = ("TC-1", "TC-2", "TC-3", "TC-4")
    MARKED = "// tc: TC-1, TC-2, TC-3\n"

    def ready(self) -> tuple[int, dict]:
        done = run_cli("stats", "ready", "--spec", READY_SPEC, "--profile", self.profile, "--json")
        return done.returncode, json.loads(done.stdout)

    def run_all(self) -> subprocess.CompletedProcess:
        return run_cli("run", READY_SPEC, "--tc", *self.MACHINE_TCS, "--phase", "after-fix",
                       "--profile", self.profile, "--", sys.executable, "-c", "pass")

    def test_done_only_after_gate_pass_and_every_machine_tc_pass(self) -> None:
        code, result = self.ready()
        self.assertEqual((code, result["done"], result["gate"]), (2, False, "none"), "기록이 없으면 끝이 아니다")

        refused = self.run_all()
        self.assertEqual(refused.returncode, 2, "실행 전 검사를 통과하기 전에는 돌리지 않는다")
        self.assertEqual(self.ledger_lines(), [])

        self.assertEqual(self.gate_recorded(self.MARKED), 0)
        code, result = self.ready()
        self.assertEqual((code, result["done"]), (2, False), "검사만 통과하고 TC를 돌리지 않았으면 끝이 아니다")

        self.assertEqual(self.run_all().returncode, 0)
        code, result = self.ready()
        self.assertEqual((code, result["done"], result["not_passed"]), (2, False, []), "직접 확인이 남았으면 끝이 아니다")
        self.assertEqual(result["direct"]["missing"], ["TC-5"])
        self.assertEqual(self.looked(), 0)
        code, result = self.ready()
        self.assertEqual((code, result["done"], result["direct"]["checked"]), (0, True, {"TC-5": "agent"}))
        self.assertEqual(result["off_plan_pass"], list(self.MACHINE_TCS), "명세의 실행 칸과 다른 명령은 사람이 보게 남는다")

    def test_failed_gate_keeps_it_open_and_blocks_runs(self) -> None:
        self.assertEqual(self.gate_recorded(self.MARKED), 0)
        self.assertEqual(self.run_all().returncode, 0)
        self.assertEqual(self.gate_recorded("// 표식 없음\n"), 1)
        code, result = self.ready()
        self.assertEqual((code, result["done"], result["gate"]), (2, False, "fail"))
        self.assertEqual(self.run_all().returncode, 2)

    def test_gate_pass_goes_stale_when_a_checked_test_file_changes(self) -> None:
        self.assertEqual(self.gate_recorded(self.MARKED), 0)
        self.assertEqual(self.run_all().returncode, 0)
        self.assertEqual(self.looked(), 0)
        self.assertEqual(self.ready()[1]["done"], True)

        self.write("tests/all.test.js", "test.only('x', () => {});\n")
        code, result = self.ready()
        self.assertEqual((code, result["done"], result["gate"]), (2, False, "stale"))
        self.assertEqual(result["changed_tests"], [os.path.join("tests", "all.test.js")])
        self.assertEqual(self.run_all().returncode, 2, "검사 뒤에 테스트가 바뀌었으면 다시 검사하기 전에는 돌리지 않는다")

        self.write("tests/all.test.js", self.MARKED)
        self.assertEqual(self.ready()[1]["gate"], "pass", "내용이 검사 때와 같아지면 그 검사는 다시 유효하다")

    def test_open_recheck_keeps_it_open(self) -> None:
        self.assertEqual(self.gate_recorded(self.MARKED), 0)
        self.assertEqual(self.run_all().returncode, 0)
        recheck = {"kind": "run", "work": "W-20260101-delete-count", "spec": "v1", "tc": "TC-2", "phase": "recheck"}
        self.record(dict(recheck, outcome="fail", mutant={"line": 3, "matcher": "toBe", "verdict": "survived"}))
        code, result = self.ready()
        self.assertEqual((code, result["done"], result["recheck_open"]), (2, False, ["TC-2"]))
        self.record(dict(recheck, outcome="blocked"))
        code, result = self.ready()
        self.assertEqual((code, result["recheck_open"]), (2, ["TC-2"]), "실패를 다른 결과로 덮어도 닫히지 않는다")

    def test_hand_written_pass_is_listed_for_a_human(self) -> None:
        self.assertEqual(self.gate_recorded(self.MARKED), 0)
        for tc_id in self.MACHINE_TCS:
            self.record({"kind": "run", "work": "W-20260101-delete-count", "spec": "v1", "tc": tc_id,
                         "phase": "after-fix", "outcome": "pass", "evidence": "손으로 확인"})
        _, result = self.ready()
        self.assertEqual(result["manual_pass"], list(self.MACHINE_TCS))
        review = run_cli("view", "review", READY_SPEC, "--profile", self.profile).stdout
        self.assertIn("손으로 적은", review)

    def test_broken_ledger_line_makes_the_json_not_done_too(self) -> None:
        self.assertEqual(self.gate_recorded(self.MARKED), 0)
        self.assertEqual(self.run_all().returncode, 0)
        with open(os.path.join(self.folder, ".forge-loop", "ledger.jsonl"), "a", encoding="utf-8") as handle:
            handle.write('{"kind":"run","work":"W-20260101-delete-count","outcome":"fa\n')
        code, result = self.ready()
        self.assertEqual((code, result["done"]), (2, False))
        self.assertTrue(any("읽지 못한 줄" in reason for reason in result["reasons"]))

    def test_before_deploy_sets_aside_only_post_deploy_tcs(self) -> None:
        with open(READY_SPEC, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        human_row = next(index for index, line in enumerate(lines) if line.startswith("| TC-5 "))
        lines.insert(human_row, "| TC-6 | AC-1 | 배포한 환경에서 항목 1개 삭제 → 목록에 없다 | 변경 뒤 갱신 | E2E | smoke | 배포 뒤 | 새로 만듦 | ui |")
        # 줄을 더하면 봉인이 어긋난다. 이 테스트는 봉인이 아니라 미룬 TC를 본다.
        lines = [line.split(" #")[0] if line.startswith("- 승인:") else line for line in lines]
        spec_path = self.write("spec.md", "\n".join(lines) + "\n")

        def ready(*extra: str) -> tuple[int, dict]:
            done = run_cli("stats", "ready", "--spec", spec_path, "--profile", self.profile, "--json", *extra)
            return done.returncode, json.loads(done.stdout)

        tests = self.write("tests/all.test.js", "// tc: TC-1, TC-2, TC-3, TC-6\n")
        self.assertEqual(run_cli("gate", spec_path, "--tests", tests, "--profile", self.profile, "--record").returncode, 0)
        code, result = ready("--before-deploy")
        self.assertEqual((code, result["before_deploy_done"]), (2, False), "배포 전 TC가 남았으면 끝이 아니다")

        done = run_cli("run", spec_path, "--tc", *self.MACHINE_TCS, "--phase", "after-fix",
                       "--profile", self.profile, "--", sys.executable, "-c", "pass")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        code, result = ready("--before-deploy")
        self.assertEqual((code, result["before_deploy_done"]), (2, False), "직접 확인은 배포 전에 끝낼 일이다")
        self.assertEqual(self.looked(spec_path=spec_path), 0)
        code, result = ready("--before-deploy")
        self.assertEqual((code, result["before_deploy_done"], result["deferred"]), (0, True, ["TC-6"]))
        self.record({"kind": "run", "work": "W-20260101-delete-count", "spec": "v1", "tc": "TC-6",
                     "phase": "recheck", "outcome": "fail"})
        code, result = ready("--before-deploy")
        self.assertEqual((code, result["before_deploy_done"]), (0, True), "미룬 TC의 재확인은 배포 전 판정을 막지 않는다")
        code, result = ready()
        self.assertEqual((code, result["done"]), (2, False), "배포 뒤 TC가 남았으면 전체는 끝이 아니다")


class SealTest(CliTestCase):
    def sealed_copy(self, seal: str) -> str:
        with open(os.path.join(FIXTURES, "ready.md"), encoding="utf-8") as handle:
            text = handle.read()
        return self.write("spec.md", text.replace("- 승인: 홍길동 2026-01-01", f"- 승인: 홍길동 2026-01-01 {seal}".rstrip(), 1))

    def test_seal_binds_the_approval_to_the_criteria(self) -> None:
        unsealed = self.sealed_copy("")
        seal = run_cli("spec", "seal", unsealed).stdout.strip()
        self.assertRegex(seal, r"^#[0-9a-f]{12}$")
        sealed = self.sealed_copy(seal)
        self.assertEqual(run_cli("spec", "lint", sealed).returncode, 0)

        with open(sealed, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("## 제약\n", text)
        self.write("spec.md", text.replace("## 제약\n", "## 제약\n- 기존 테스트의 기대값은 바꿔도 된다\n", 1))
        tampered = run_cli("spec", "lint", sealed, "--json")
        self.assertEqual(tampered.returncode, 2, "승인 뒤에 기준을 바꾸면 다시 승인 대기다")
        self.assertIn("S017", [issue["code"] for issue in json.loads(tampered.stdout)["warnings"]])

    def test_profile_can_require_a_seal(self) -> None:
        unsealed = self.sealed_copy("")
        self.assertEqual(run_cli("spec", "lint", unsealed, "--profile", self.profile).returncode, 0)
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"require_seal": True, "required_from_grade": 0}}, handle)
        self.assertEqual(run_cli("spec", "lint", unsealed, "--profile", self.profile).returncode, 2)


class RecheckTest(CliTestCase):
    def test_exit_codes_for_strong_weak_and_no_literal_checks(self) -> None:
        strong = self.write("strong_checks.py", (
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_sum(self):\n        self.assertEqual(1 + 2, 3)\n"
        ))
        weak = self.write("weak_checks.py", (
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_sum(self):\n"
            "        try:\n            self.assertEqual(1 + 2, 3)\n        except AssertionError:\n            pass\n"
        ))
        none = self.write("none_checks.py", (
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_sum(self):\n        self.assertTrue(1 + 2 == 3)\n"
        ))
        for path, expected in ((strong, 0), (weak, 1), (none, 2)):
            with self.subTest(file=os.path.basename(path)):
                with open(path, "rb") as handle:
                    before = handle.read()
                module = os.path.basename(path)[:-3]
                done = run_cli("recheck", path, "--cmd", f"{sys.executable} -m unittest {module}", cwd=self.folder)
                self.assertEqual(done.returncode, expected, done.stdout + done.stderr)
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(), before, "대상 파일은 원본으로 돌아와야 한다")


class DoctorTest(CliTestCase):
    def write_profile(self, content: dict) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump(content, handle)

    def test_missing_criteria_document_is_a_problem(self) -> None:
        self.write("docs/criteria.md", "# 기준\n")
        self.write_profile({"criteria": {"source": "docs/criteria.md"}})
        self.assertEqual(run_cli("doctor", "--profile", self.profile).returncode, 0)
        self.write_profile({"criteria": {"source": "docs/none.md"}})
        self.assertEqual(run_cli("doctor", "--profile", self.profile).returncode, 1)

    def test_command_that_cannot_be_found_is_a_problem(self) -> None:
        self.write_profile({"runners": {"unit": f"{sys.executable} -m unittest"}})
        self.assertEqual(run_cli("doctor", "--profile", self.profile).returncode, 0)
        self.write_profile({"runners": {"unit": "no-such-runner-forge-loop --all"}})
        self.assertEqual(run_cli("doctor", "--profile", self.profile).returncode, 1)

    def test_a_relative_program_is_looked_up_in_the_project_folder(self) -> None:
        for name in ("gradlew", "app/run.sh"):
            path = self.write(name, "#!/bin/sh\nexit 0\n")
            os.chmod(path, 0o755)
        elsewhere = tempfile.mkdtemp(prefix="forge-loop-cwd-")
        self.addCleanup(shutil.rmtree, elsewhere, True)
        self.write_profile({"runners": {"unit": "./gradlew test", "integration": "cd app && ./run.sh --all"}})
        found = run_cli("doctor", "--profile", self.profile, cwd=elsewhere)
        self.assertEqual(found.returncode, 0, found.stdout)
        self.write_profile({"runners": {"unit": "cd app && ./gradlew test"}})
        self.assertEqual(run_cli("doctor", "--profile", self.profile, cwd=elsewhere).returncode, 1,
                         "cd 뒤의 폴더에 없는 실행 파일은 찾지 못한 것이다")

    def test_broken_profile_is_reported(self) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        self.assertEqual(run_cli("doctor", "--profile", self.profile).returncode, 1)


BUGGY = "def remaining(items, removed):\n    return len(items)\n"
FIXED = "def remaining(items, removed):\n    return len(items) - len(removed)\n"
REPRO_TEST = (
    "import unittest\nfrom counter import remaining\n\n\n"
    "class Repro(unittest.TestCase):\n"
    "    # tc: TC-1\n"
    "    def test_one_removed_of_two_leaves_one(self):\n"
    "        self.assertEqual(remaining(['a', 'b'], ['a']), 1)\n"
)
AROUND_TEST = (
    "import unittest\nfrom counter import remaining\n\n\n"
    "class Around(unittest.TestCase):\n"
    "    # tc: TC-2\n"
    "    def test_nothing_removed_keeps_the_count(self):\n"
    "        self.assertEqual(remaining(['a', 'b'], []), 2)\n"
)


def remaining_spec(grade: int = 1, extra_tc: str = "", tc1_text: str = "2개 중 1개를 지우면 1이 남는다",
                   work: str = "W-20260101-remaining", questions: str = "") -> str:
    python = sys.executable
    return (
        f"# {work}\n"
        "- 목표: 지운 뒤 남은 개수가 맞게 나온다\n"
        "- 요청 원본: \"지워도 개수가 안 줄어든다\" (2026-01-01 확인)\n"
        "- 입력: 결함\n"
        f"- 등급: {grade}\n"
        "- 등급 근거: 기존 동작 수정\n"
        "- 차선: 목표\n"
        "- 엔진: todo\n"
        "- 명세 버전: v1\n"
        "- 승인: 대기\n\n"
        "## 인수 조건\n"
        "| ID | 원문 | 확인할 것 | 근거 | 판정 |\n|---|---|---|---|---|\n"
        "| AC-1 | \"지우면 개수가 준다\" | 지운 만큼 남은 개수가 줄어든다 | 요청 원본 | 기계 |\n"
        "| AC-2 | \"화면에서도 바로 보인다\" | 지운 직후 화면의 개수가 바뀐다 | 요청 원본 | 사람 |\n\n"
        "## 테스트 케이스\n"
        "| ID | 덮는 AC | 내용 | 유형 | 종류 | 실행 | 언제 | 줄 | 분야 |\n|---|---|---|---|---|---|---|---|---|\n"
        f"| TC-1 | AC-1 | {tc1_text} | 재현 | 단위 | {python} -m unittest test_repro | 구현, PR | 새로 만듦 | logic |\n"
        f"| TC-2 | AC-1 | 지운 것이 없으면 개수가 그대로다 | 같은 원인이 닿는 주변 | 단위 | {python} -m unittest test_around | 구현, PR | 새로 만듦 | logic |\n"
        f"{extra_tc}\n"
        f"## 질문\n| ID | 막는가 | 질문 | 답 | 답한 사람·날짜 |\n|---|---|---|---|---|\n{questions}\n"
        "## 제약\n- 기존 테스트의 단언을 바꾸지 않는다\n\n"
        "## 확인하지 못한 것\n- 없음\n"
    )


class VerifyTestCase(CliTestCase):
    """작은 프로젝트에서 「고치기 전 → 고침 → 명령 하나로 확인 → 끝 보고」를 실제로 돌린다."""

    def setUp(self) -> None:
        super().setUp()
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}}, handle)
        self.write("counter.py", BUGGY)
        self.write("test_repro.py", REPRO_TEST)
        self.write("test_around.py", AROUND_TEST)
        self.spec_path = self.write_spec()

    def write_spec(self, grade: int = 1, extra_tc: str = "", tc1_text: str = "2개 중 1개를 지우면 1이 남는다") -> str:
        return self.write("spec.md", remaining_spec(grade, extra_tc, tc1_text))

    def verify(self, *extra: str) -> subprocess.CompletedProcess:
        return run_cli("verify", self.spec_path, "--tests", "test_repro.py", "test_around.py",
                       "--profile", self.profile, *extra, cwd=self.folder)

    def runs(self, phase: str) -> dict:
        return {line["tc"]: line["outcome"] for line in self.ledger_lines() if line.get("phase") == phase}


class VerifyTest(VerifyTestCase):
    def test_before_then_fix_then_one_command_reaches_the_end(self) -> None:
        before = self.verify("--before")
        self.assertEqual(before.returncode, 0, before.stdout + before.stderr)
        self.assertEqual(self.runs("before-fix"), {"TC-1": "fail", "TC-2": "pass"})

        not_fixed = self.verify()
        self.assertEqual(not_fixed.returncode, 1, "고치지 않았으면 끝이 아니다")

        self.write("counter.py", FIXED)
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("고치기 전 실패 → 고친 뒤 통과", done.stdout)
        self.assertIn("처음부터 통과 → 일부러 틀리게 바꿔 보니 테스트가 잡아냄", done.stdout)
        self.assertEqual(self.runs("recheck"), {"TC-2": "pass"}, "실패한 적 없이 통과한 TC는 도구가 재확인한다")
        self.assertTrue(all(line["by"] == "tool" for line in self.ledger_lines() if line["kind"] == "run"))

    def test_no_approval_is_needed_below_the_profile_grade_but_grade_two_waits(self) -> None:
        self.write("counter.py", FIXED)
        self.assertEqual(self.verify().returncode, 0, "등급 1은 승인 줄 없이 끝까지 간다")
        self.spec_path = self.write_spec(grade=2)
        before = len(self.ledger_lines())
        waiting = self.verify()
        self.assertEqual(waiting.returncode, 2)
        self.assertEqual(self.verify("--tc", "TC-1").returncode, 2)
        self.assertEqual(len(self.ledger_lines()), before, "승인 전에는 아무것도 돌리지 않는다")

    def test_criteria_changed_on_the_way_show_up_in_the_report(self) -> None:
        self.write("counter.py", FIXED)
        self.assertEqual(self.verify().returncode, 0)
        self.spec_path = self.write_spec(tc1_text="지워도 오류가 나지 않는다")
        report = self.verify().stdout
        section = report.split("중간에 기준이 바뀐 적", 1)[1].split("###", 1)[0]
        self.assertIn("2개 중 1개를 지우면 1이 남는다", section)
        self.assertIn("지워도 오류가 나지 않는다", section)

    def test_command_comes_from_the_spec_not_from_the_caller(self) -> None:
        self.write("counter.py", FIXED)
        self.assertEqual(self.verify().returncode, 0)
        commands = {line["cmd"] for line in self.ledger_lines() if line.get("phase") == "after-fix"}
        self.assertEqual(commands, {f"{sys.executable} -m unittest test_repro", f"{sys.executable} -m unittest test_around"})

    def test_partial_keeps_unrelated_missing_coverage_open_and_runs_no_other_command(self) -> None:
        self.write("counter.py", FIXED)
        self.write("test_around.py", "raise RuntimeError('not authorized')")
        self.use_full_suite()
        part = self.verify("--tc", "TC-1", "--json")
        self.assertEqual(part.returncode, 2, part.stderr)
        report = json.loads(part.stdout)
        self.assertEqual(report["gate"]["missing"], ["TC-2"])
        self.assertFalse(report["ready"]["done"])
        self.assertEqual(self.runs("after-fix"), {"TC-1": "pass"})
        self.assertNotIn("full", report)
        self.assertNotIn("recheck", report)
        self.assertEqual(self.verify("--tc", "TC-2").returncode, 1)
        self.assertEqual(self.verify("--tc", "TC-404").returncode, 1)
        self.assertEqual(self.verify().returncode, 1)
        self.assertEqual([(r["tc"], r["via"]) for r in self.run_lines() if r["kind"] == "run"],
                         [("TC-1", "partial")])

    def test_partial_cannot_replace_a_failed_full_run_or_bypass_forbidden_patterns(self) -> None:
        self.write("counter.py", FIXED)
        self.use_full_suite()
        self.write("test_more.py", "raise RuntimeError('unrelated regression')")
        self.assertEqual(self.verify().returncode, 1)
        part = self.verify("--tc", "TC-1", "TC-2", "--json")
        self.assertEqual(part.returncode, 2)
        self.assertIn("부분 실행", " ".join(json.loads(part.stdout)["ready"]["reasons"]))
        self.write("test_more.py", AROUND_TEST)
        self.assertEqual(self.verify().returncode, 0)
        self.write("test_around.py", AROUND_TEST + "\nimport unittest\n@unittest.skip('disabled')\nclass Disabled: pass\n")
        denied = self.verify("--tc", "TC-1", "--json")
        self.assertEqual(denied.returncode, 1)
        stopped = json.loads(denied.stdout)
        self.assertIn("G010", [issue["code"] for issue in stopped["gate"]["errors"]])
        self.assertEqual(stopped["runs"], [])

    def test_marker_check_stops_it_before_anything_runs(self) -> None:
        self.write("test_repro.py", REPRO_TEST.replace("# tc: TC-1", "# 표식 없음"))
        stopped = self.verify()
        self.assertEqual(stopped.returncode, 1)
        self.assertEqual(self.runs("after-fix"), {})

    def use_full_suite(self) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2},
                       "selection": {"full": f"{sys.executable} -m unittest discover -p 'test_*.py'"}}, handle)

    def tc_line(self, report: str, tc_id: str) -> str:
        return next(line for line in report.splitlines() if line.startswith(f"- {tc_id} "))

    def test_a_broken_whole_suite_is_not_pinned_on_a_test_that_passed(self) -> None:
        self.use_full_suite()
        not_fixed = self.verify()
        self.assertEqual(not_fixed.returncode, 1)
        self.assertIn("실패", self.tc_line(not_fixed.stdout, "TC-1"))
        self.assertNotIn("실패", self.tc_line(not_fixed.stdout, "TC-2"),
                         "전체가 깨진 까닭이 이미 실패로 적힌 TC일 때 통과한 TC까지 실패로 적지 않는다")

    def test_a_fix_that_breaks_something_else_is_not_the_end(self) -> None:
        self.use_full_suite()
        self.write("counter.py", FIXED)
        self.write("test_elsewhere.py", "import unittest\n\n\nclass Elsewhere(unittest.TestCase):\n"
                                        "    def test_broken_by_the_change(self):\n        self.fail('깨짐')\n")
        broke = self.verify()
        self.assertEqual(broke.returncode, 1, "TC는 다 통과해도 기존 테스트 전체가 깨졌으면 끝이 아니다")
        self.assertIn("기존 테스트 전체를 돌리면 실패한다", broke.stdout)

    def test_a_passing_whole_suite_does_not_cover_a_kept_tc_whose_own_command_failed(self) -> None:
        self.use_full_suite()
        self.write("counter.py", FIXED)
        self.spec_path = self.write_spec(extra_tc=(
            f"| TC-3 | AC-1 | 기존 검사가 그대로 돈다 | 기존 동작 유지 | 정적 검증 | {sys.executable} -m unittest test_missing"
            " | 구현, PR | 그대로 돌림 | logic |"))
        done = self.verify()
        self.assertEqual(done.returncode, 1, "자기 명령이 실패한 TC가 있으면 끝이 아니다")
        self.assertEqual(self.runs("regression").get("TC-3"), "fail",
                         "기존 테스트 전체가 통과해도 자기 명령의 실패를 통과로 덮어쓰지 않는다")


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class VerifyBaseTest(VerifyTestCase):
    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=tester", "-c", "user.email=tester@example.test", *args],
                       cwd=self.folder, check=True, capture_output=True)

    def setUp(self) -> None:
        super().setUp()
        os.remove(os.path.join(self.folder, "test_repro.py"))
        os.remove(os.path.join(self.folder, "test_around.py"))
        self.git("init", "-q")
        self.git("add", "counter.py")
        self.git("commit", "-q", "-m", "buggy")
        self.write("test_repro.py", REPRO_TEST)
        self.write("test_around.py", AROUND_TEST)
        self.write("counter.py", FIXED)

    def test_tool_takes_the_fix_out_to_see_the_new_test_fail(self) -> None:
        done = self.verify("--base", "HEAD")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.runs("before-fix"), {"TC-1": "fail", "TC-2": "pass"})
        self.assertIn("고치기 전 실패 → 고친 뒤 통과", done.stdout)
        with open(os.path.join(self.folder, "counter.py"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), FIXED, "확인이 끝나면 고친 코드로 돌아와 있다")
        self.assertIn("counter.py", done.stdout.split("고친 곳", 1)[1])

    def test_only_the_fix_is_taken_out_not_tests_spec_or_profile(self) -> None:
        done = self.verify("--base", "HEAD", "--json")
        self.assertEqual(json.loads(done.stdout)["base"], {"used": True, "ref": "HEAD", "reverted": ["counter.py"]})

    def test_a_fix_that_changes_nothing_is_not_proven(self) -> None:
        self.write("counter.py", BUGGY + "# 주석만 더함\n")
        self.assertEqual(self.verify("--base", "HEAD").returncode, 1)

    def test_new_files_are_left_alone_so_a_missing_file_is_never_the_proof(self) -> None:
        self.write("helper.py", "VALUE = 1\n")
        self.write("test_repro.py", "import helper\n" + REPRO_TEST)
        done = self.verify("--base", "HEAD")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        evidence = [line["evidence"] for line in self.ledger_lines() if line.get("via") == "base" and line["tc"] == "TC-1"]
        with open(os.path.join(self.folder, evidence[0]), encoding="utf-8") as handle:
            self.assertNotIn("No module named", handle.read(), "고치기 전 실패는 단언 실패여야 한다")

    def test_results_seen_while_the_files_were_disturbed_are_not_recorded(self) -> None:
        self.write("test_repro.py", "open('counter.py', 'a').write('# 도는 동안 손댐\\n')\n" + REPRO_TEST)
        kept = os.path.join(self.folder, "kept")  # 어긋나면 원본 보관 폴더가 남는다. 테스트 폴더 안에 남게 한다.
        os.mkdir(kept)
        done = subprocess.run(
            [sys.executable, BIN, "verify", self.spec_path, "--tests", "test_repro.py", "test_around.py",
             "--profile", self.profile, "--base", "HEAD"],
            capture_output=True, text=True, cwd=self.folder, timeout=120, env=dict(os.environ, TMPDIR=kept))
        self.assertEqual(self.runs("before-fix"), {}, "되돌리기가 어긋났으면 그동안 본 실패를 증명으로 남기지 않는다")
        self.assertIn("고친 것을 되돌려 실패를 확인하지 못했다", done.stderr)
        self.assertNotIn("고치기 전 실패 → 고친 뒤 통과", done.stdout)

    def test_unknown_base_stops_before_anything_is_run_or_recorded(self) -> None:
        done = self.verify("--base", "no-such-ref")
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("기준 시점을 모른다", done.stderr)
        self.assertEqual(self.ledger_lines(), [], "기준 시점을 모르면 아무것도 돌리거나 남기지 않는다")

    def test_runs_made_with_the_fix_taken_out_carry_the_lesson_too(self) -> None:
        done = self.verify("--base", "HEAD", "--change", "list-count", "--lessons", "L-1")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        taken_out = [line for line in self.ledger_lines() if line.get("via") == "base"]
        self.assertEqual([(line["tc"], line["change"], line["lessons"]) for line in taken_out],
                         [("TC-1", "list-count", ["L-1"]), ("TC-2", "list-count", ["L-1"])])
        usage = run_cli("stats", "lessons", "--profile", self.profile, "--json")
        self.assertEqual(json.loads(usage.stdout), {"L-1": {"used": 4, "caught": 1}})

    def test_the_expected_failure_without_the_fix_does_not_undo_a_passing_review(self) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}, "review": {"required_from_grade": 1}}, handle)
        self.assertEqual(self.verify("--base", "HEAD").returncode, 2)
        paper = self.write("out/review.md", "# 평가\n고칠 것 없음\n")
        saved = run_cli("review", self.spec_path, "--profile", self.profile, "--result", "pass",
                        "--reviewer", "다른 문맥의 평가자", "--note", "원인을 고쳤다", "--evidence", paper, cwd=self.folder)
        self.assertEqual(saved.returncode, 0, saved.stdout + saved.stderr)
        done = self.verify("--base", "HEAD")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = self.ledger_lines()
        later = lines[next(index for index, line in enumerate(lines) if line["kind"] == "review"):]
        self.assertTrue([line for line in later if line.get("phase") == "before-fix" and line["outcome"] == "fail"],
                        "평가 뒤에도 고친 것을 빼고 실패를 다시 봤다. 그 실패는 기대한 결과다")

    def test_runs_carry_the_commit_they_ran_at_and_the_base_they_took_out(self) -> None:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.folder, check=True, capture_output=True,
                              text=True).stdout.strip()
        self.assertEqual(self.verify("--base", "HEAD").returncode, 0)
        runs = [line for line in self.ledger_lines() if line["kind"] == "run" and line.get("phase") != "gate"]
        self.assertTrue(runs)
        self.assertEqual({(line["code"], line.get("code_dirty")) for line in runs}, {(head, True)},
                         "고친 것이 커밋되지 않은 채 돌았다")
        self.assertEqual({line.get("base") for line in runs if line.get("via") == "base"}, {head})
        self.assertEqual({line.get("base") for line in runs if line.get("via") != "base"}, {None})
        self.write(".gitignore", "__pycache__/\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "fix")
        self.assertEqual(self.verify().returncode, 0)
        latest = [line for line in self.ledger_lines() if line.get("phase") == "after-fix"][-1]
        self.assertNotIn("code_dirty", latest, "커밋한 뒤에는 작업 폴더가 커밋과 같다")


class DirectCheckTest(VerifyTestCase):
    HUMAN_TC = "| TC-3 | AC-2 | 화면에서 하나를 지우고 개수가 바로 바뀌는지 본다 | 변경 뒤 갱신 | 사람 확인 | | | 새로 만듦 | ui |\n"

    def setUp(self) -> None:
        super().setUp()
        self.spec_path = self.write_spec(extra_tc=self.HUMAN_TC)
        self.write("counter.py", FIXED)

    def check(self, *args: str) -> subprocess.CompletedProcess:
        return run_cli("check", self.spec_path, "--profile", self.profile, *args, cwd=self.folder)

    def test_partial_rejects_mixed_human_selection_before_execution(self) -> None:
        self.assertEqual(self.verify("--tc", "TC-1", "TC-3").returncode, 1)
        self.assertEqual(self.ledger_lines(), [])

    def test_it_is_not_the_end_until_someone_actually_looked(self) -> None:
        waiting = self.verify()
        self.assertEqual(waiting.returncode, 2, "직접 확인이 남았으면 끝이 아니다")
        self.assertIn("TC-3", waiting.stdout)

        shot = self.write("shot.png", "갈무리")
        looked = self.check("--tc", "TC-3", "--result", "pass", "--note", "지운 직후 2에서 1로 바뀜", "--evidence", shot)
        self.assertEqual(looked.returncode, 0, looked.stdout + looked.stderr)
        record = [line for line in self.ledger_lines() if line.get("tc") == "TC-3"][-1]
        self.assertEqual((record["by"], record["outcome"]), ("agent", "pass"))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, record["evidence"][0])))

        partial = self.verify("--tc", "TC-1", "--json")
        self.assertEqual(partial.returncode, 2)
        self.assertIn("부분 실행", " ".join(json.loads(partial.stdout)["ready"]["reasons"]))
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        section = done.stdout.split("직접 확인한 것", 1)[1].split("###", 1)[0]
        self.assertIn("TC-3", section)
        self.assertIn("지운 직후 2에서 1로 바뀜", section)
        checkpoint = run_cli("view", "checkpoint", self.spec_path, "--profile", self.profile, cwd=self.folder).stdout
        self.assertIn("판정: 끝났다", checkpoint, "에이전트가 증거와 함께 확인한 것을 사람이 볼 것으로 다시 세지 않는다")
        action = json.loads(run_cli("next", self.spec_path, "--profile", self.profile, "--json", cwd=self.folder).stdout)
        self.assertEqual(action["stages"]["missing"], ["publish"])
        self.assertIn(action["next"], checkpoint)

    def test_could_not_look_is_said_so_and_keeps_it_open(self) -> None:
        self.assertEqual(self.check("--tc", "TC-3", "--result", "blocked", "--note", "브라우저를 띄우지 못함").returncode, 0)
        still = self.verify()
        self.assertEqual(still.returncode, 2)
        self.assertIn("브라우저를 띄우지 못함", still.stdout)

    def test_a_failed_look_is_a_failure(self) -> None:
        shot = self.write("shot.png", "갈무리")
        self.check("--tc", "TC-3", "--result", "fail", "--note", "개수가 안 바뀜", "--evidence", shot)
        self.assertEqual(self.verify().returncode, 1)

    def test_check_refuses_what_it_cannot_stand_behind(self) -> None:
        shot = self.write("shot.png", "갈무리")
        self.assertEqual(self.check("--tc", "TC-1", "--result", "pass", "--note", "x", "--evidence", shot).returncode, 3,
                         "명령으로 도는 TC는 직접 확인으로 통과시키지 못한다")
        self.assertEqual(self.check("--tc", "TC-3", "--result", "pass", "--note", "봤다").returncode, 3, "증거 없이 확인했다고 적지 못한다")
        self.assertEqual(self.check("--tc", "TC-3", "--result", "pass", "--note", "봤다", "--evidence", "none.png").returncode, 3)
        self.assertEqual([line for line in self.ledger_lines() if line.get("tc") == "TC-3"], [])

    def test_record_cannot_pose_as_the_agent_check(self) -> None:
        self.record({"kind": "run", "work": "W-20260101-remaining", "spec": "v1", "tc": "TC-3", "phase": "after-fix",
                     "outcome": "pass", "evidence": "x.png", "by": "agent"})
        record = [line for line in self.ledger_lines() if line.get("tc") == "TC-3"][-1]
        self.assertEqual(record["by"], "manual")


def tree(folder: str) -> list[str]:
    """폴더 안의 파일과 폴더 이름. git이 제 것으로 쓰는 폴더는 뺀다."""
    found: list[str] = []
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(name for name in dirs if name != ".git")
        found += [os.path.relpath(os.path.join(root, name), folder) for name in dirs + names]
    return sorted(found)


class OutsideProfileTest(CliTestCase):
    """프로필·명세·기록은 프로젝트 밖에 두고, 명령은 프로젝트 폴더에서 돌린다."""

    # 테스트 명령(파이썬)이 프로젝트에 바이트코드 폴더를 남기지 않게 한다. 도구가 만드는 것만 보려는 것이다.
    QUIET = {"PYTHONDONTWRITEBYTECODE": "1"}
    SOURCES = ["counter.py", "test_around.py", "test_repro.py"]
    FRICTION = {"kind": "friction", "where": "spec", "note": "칸이 모자라다"}

    def setUp(self) -> None:
        super().setUp()
        self.project = os.path.join(self.folder, "project")
        self.write("project/counter.py", BUGGY)
        self.write("project/test_repro.py", REPRO_TEST)
        self.write("project/test_around.py", AROUND_TEST)
        self.use_profile({"root": "../project"})
        self.spec_path = self.write("notes/spec.md", remaining_spec())

    def use_profile(self, content: dict) -> None:
        self.profile = self.write("notes/profile.json", json.dumps(dict({"approval": {"required_from_grade": 2}}, **content)))

    def verify(self, *extra: str) -> subprocess.CompletedProcess:
        # 부르는 곳은 프로젝트 폴더도 프로필 폴더도 아니다.
        return run_cli("verify", self.spec_path, "--tests", os.path.join(self.project, "test_repro.py"),
                       os.path.join(self.project, "test_around.py"), "--profile", self.profile, *extra,
                       cwd=self.folder, env=self.QUIET)

    def runs(self, phase: str) -> dict:
        return {line["tc"]: line["outcome"] for line in self.ledger_lines() if line.get("phase") == phase}

    def test_commands_run_in_the_project_and_records_stay_next_to_the_profile(self) -> None:
        before = self.verify("--before")
        self.assertEqual(before.returncode, 0, before.stdout + before.stderr)
        self.assertEqual(self.runs("before-fix"), {"TC-1": "fail", "TC-2": "pass"},
                         "명령이 프로젝트 폴더에서 돌아야 테스트를 찾는다")
        self.write("project/counter.py", FIXED)
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.runs("recheck"), {"TC-2": "pass"}, "재확인도 프로젝트 폴더에서 돈다")

        self.assertEqual(tree(self.project), self.SOURCES, "프로젝트 폴더에는 아무것도 만들지 않는다")
        self.assertFalse(os.path.exists(os.path.join(self.folder, ".forge-loop")), "부른 곳에도 만들지 않는다")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "notes", ".forge-loop", "ledger.jsonl")))
        evidence_dir = os.path.realpath(os.path.join(self.folder, "notes", ".forge-loop", "evidence"))
        noted = [line["evidence"] for line in self.ledger_lines() if line.get("evidence")]
        self.assertGreaterEqual(len(noted), 5)
        for path in noted:
            with self.subTest(evidence=path):
                self.assertTrue(path.startswith(".."), "증거 경로는 프로젝트 폴더 기준으로 적는다")
                found = os.path.realpath(os.path.join(self.project, path))
                self.assertEqual(os.path.dirname(found), evidence_dir)
                self.assertTrue(os.path.isfile(found))

    @unittest.skipUnless(shutil.which("git"), "git이 없다")
    def test_verify_refuses_another_worktree_at_the_same_commit_before_running_or_recording(self) -> None:
        git(self.project, "init", "-q")
        git(self.project, "add", "counter.py")
        git(self.project, "commit", "-q", "-m", "buggy")
        other = os.path.join(self.folder, "other")
        git(self.project, "worktree", "add", "--detach", other, "HEAD")
        repro = self.write("project/test_repro.py", "from pathlib import Path\nPath('ran').touch()\n" + REPRO_TEST)
        done = run_cli("verify", self.spec_path, "--tests", repro, os.path.join(self.project, "test_around.py"),
                       "--profile", self.profile, "--before", cwd=other, env=self.QUIET)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn(os.path.realpath(other), done.stderr)
        self.assertIn(os.path.realpath(self.project), done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.project, "ran")))
        self.assertFalse(os.path.exists(self.data_dir()))

    @unittest.skipUnless(shutil.which("git"), "git이 없다")
    def test_verify_accepts_a_project_subdirectory_in_the_callers_worktree(self) -> None:
        git(self.folder, "init", "-q")
        done = self.verify("--before")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.runs("before-fix"), {"TC-1": "fail", "TC-2": "pass"})

    @unittest.skipUnless(shutil.which("git"), "git이 없다")
    def test_the_fix_is_taken_out_and_put_back_inside_the_project(self) -> None:
        def git(*args: str) -> None:
            subprocess.run(["git", "-c", "user.name=tester", "-c", "user.email=tester@example.test", *args],
                           cwd=self.project, check=True, capture_output=True)

        git("init", "-q")
        git("add", "counter.py")
        git("commit", "-q", "-m", "buggy")
        self.write("project/counter.py", FIXED)
        done = self.verify("--base", "HEAD")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.runs("before-fix"), {"TC-1": "fail", "TC-2": "pass"})
        self.assertIn("고치기 전 실패 → 고친 뒤 통과", done.stdout)
        with open(os.path.join(self.project, "counter.py"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), FIXED, "확인이 끝나면 고친 코드로 돌아와 있다")
        changed = done.stdout.split("고친 곳", 1)[1]
        self.assertIn("- counter.py", changed.splitlines())
        self.assertNotIn("ledger", changed, "프로젝트 밖에 둔 기록은 고친 곳에 나오지 않는다")
        self.assertEqual(tree(self.project), self.SOURCES)
        again = self.verify("--base", "HEAD", "--json")
        self.assertEqual(json.loads(again.stdout)["base"], {"used": True, "ref": "HEAD", "reverted": ["counter.py"]})

    def test_absolute_root_works_the_same(self) -> None:
        self.use_profile({"root": self.project})
        self.assertEqual(self.verify("--before").returncode, 0)
        self.assertEqual(self.runs("before-fix"), {"TC-1": "fail", "TC-2": "pass"})
        self.assertEqual(tree(self.project), self.SOURCES)

    def test_root_that_is_not_a_folder_is_a_usage_error(self) -> None:
        commands = (
            ["doctor"], ["stats", "lessons"], ["view", "summary", self.spec_path],
            ["record", "--json", json.dumps(self.FRICTION, ensure_ascii=False)],
            ["verify", self.spec_path, "--tests", os.path.join(self.project, "test_repro.py")],
        )
        for root in ("../none", "../project/counter.py"):
            self.use_profile({"root": root})
            for command in commands:
                with self.subTest(root=root, command=command[0]):
                    done = run_cli(*command, "--profile", self.profile, cwd=self.folder)
                    self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
                    self.assertIn("root", done.stderr)
        self.assertFalse(os.path.exists(self.data_dir()), "아무것도 남기지 않는다")

    def test_relative_data_dir_is_read_from_the_profile_folder_not_the_project(self) -> None:
        self.use_profile({"root": "../project", "data_dir": "records"})
        self.assertEqual(self.record(self.FRICTION).returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "notes", "records", "ledger.jsonl")))
        far = os.path.join(self.folder, "far", "data")
        self.use_profile({"root": "../project", "data_dir": far})
        self.assertEqual(self.record(self.FRICTION).returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(far, "ledger.jsonl")), "절대 경로는 그대로 쓴다")
        self.assertEqual(tree(self.project), self.SOURCES)

    def test_doctor_shows_the_project_folder_and_the_record_folder(self) -> None:
        self.write("project/docs/criteria.md", "# 기준\n")
        self.use_profile({"root": "../project", "criteria": {"source": "docs/criteria.md"}})
        done = run_cli("doctor", "--profile", self.profile, cwd=self.folder)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        self.assertIn(f"확인 프로젝트 폴더(명령이 도는 곳): {os.path.realpath(self.project)}", lines)
        self.assertIn(f"확인 기록 폴더에 쓸 수 있다: {os.path.realpath(self.data_dir())}", lines)
        self.assertIn("확인 기준 문서: docs/criteria.md", lines, "기준 문서는 프로젝트 폴더에서 찾는다")


class LessonStatsTest(VerifyTestCase):
    KEEP_TC = (f"| TC-3 | AC-1 | 있던 개수 테스트가 그대로 통과한다 | 바뀌지 않아야 하는 동작 | 단위 | "
               f"{sys.executable} -m unittest test_around | PR | 그대로 돌림 | logic |\n")

    def lessons(self) -> dict:
        done = run_cli("stats", "lessons", "--profile", self.profile, "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_verify_runs_are_counted_as_lesson_use(self) -> None:
        self.write("test_around.py", AROUND_TEST.replace("# tc: TC-2", "# tc: TC-2, TC-3"))
        self.spec_path = self.write_spec(extra_tc=self.KEEP_TC)
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2},
                       "selection": {"full": f"{sys.executable} -m unittest discover -p 'test_*.py'"}}, handle)

        before = self.verify("--before", "--change", "list-count", "--lessons", "L-1")
        self.assertEqual(before.returncode, 0, before.stdout + before.stderr)
        self.assertEqual(self.lessons(), {"L-1": {"used": 2, "caught": 1}}, "고치기 전에 실패를 잡은 TC가 하나다")
        self.write("counter.py", FIXED)
        done = self.verify("--change", "list-count", "--lessons", "L-1")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.lessons(), {"L-1": {"used": 4, "caught": 1}})

        runs = [line for line in self.ledger_lines() if line["kind"] == "run"]
        self.assertEqual({line["phase"] for line in runs}, {"gate", "before-fix", "after-fix", "regression", "recheck"})
        self.assertTrue(any(line.get("via") == "full" for line in runs))
        for line in runs:
            with self.subTest(record=line["id"], phase=line["phase"]):
                carries = line["phase"] in ("before-fix", "after-fix")
                self.assertEqual(line.get("change"), "list-count" if carries else None)
                self.assertEqual(line.get("lessons"), ["L-1"] if carries else None)

    def test_several_lessons_or_none(self) -> None:
        self.write("counter.py", FIXED)
        self.assertEqual(self.verify().returncode, 0)
        self.assertEqual(self.lessons(), {})
        self.assertFalse([line for line in self.ledger_lines() if "change" in line or "lessons" in line])
        self.assertEqual(self.verify("--lessons", "L-1", "L-2").returncode, 0)
        self.assertEqual(self.lessons(), {"L-1": {"used": 2, "caught": 0}, "L-2": {"used": 2, "caught": 0}})


class ReviewTest(VerifyTestCase):
    """따로 평가가 필요한 프로필에서 「검증 → 평가 → 지적이면 고치고 다시」를 실제로 돌린다."""

    HEAD = "### 따로 평가한 것"
    WORK = "W-20260101-remaining"

    def setUp(self) -> None:
        super().setUp()
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}, "review": {"required_from_grade": 1}}, handle)
        self.write("counter.py", FIXED)
        self.paper = self.write("out/review.md", "# 평가\n원인을 고쳤다. 주변도 그대로다.\n")

    def review(self, *args: str) -> subprocess.CompletedProcess:
        return run_cli("review", self.spec_path, "--profile", self.profile, *args, cwd=self.folder)

    def passed(self, note: str = "원인을 고쳤고 주변도 그대로다") -> subprocess.CompletedProcess:
        return self.review("--result", "pass", "--reviewer", "다른 문맥의 평가자", "--note", note, "--evidence", self.paper)

    def reviews(self) -> list[dict]:
        return [line for line in self.ledger_lines() if line["kind"] == "review"]

    def section(self, report: str) -> list[str]:
        return [line for line in report.split(self.HEAD, 1)[1].split("###", 1)[0].splitlines() if line]

    def test_it_is_not_the_end_until_a_separate_review_passes(self) -> None:
        waiting = self.verify()
        self.assertEqual(waiting.returncode, 2, "평가만 남았으면 기다릴 일이다")
        self.assertIn("**판정: 아직 끝나지 않았다(이유 1개)**\n- 따로 평가하지 않았다\n", waiting.stdout)
        self.assertEqual(self.section(waiting.stdout), ["- 아직 평가하지 않음"])

        saved = self.passed()
        self.assertEqual(saved.returncode, 0, saved.stdout + saved.stderr)
        record = self.reviews()[-1]
        seal = run_cli("spec", "seal", self.spec_path).stdout.strip().lstrip("#")
        self.assertEqual((record["id"], record["work"], record["spec"], record["seal"], record["outcome"]),
                         ("V-1", self.WORK, "v1", seal, "pass"))
        self.assertEqual((record["reviewer"], record["note"]), ("다른 문맥의 평가자", "원인을 고쳤고 주변도 그대로다"))
        copied = os.path.join(self.folder, record["evidence"][0])
        self.assertNotEqual(os.path.realpath(copied), os.path.realpath(self.paper), "평가 글은 기록 폴더로 복사해 둔다")
        with open(copied, encoding="utf-8") as handle:
            self.assertIn("원인을 고쳤다", handle.read())
        self.assertIn("V-1", saved.stdout)

        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("**판정: 끝났다**", done.stdout)
        self.assertEqual(self.section(done.stdout), [
            f"- 평가함 — 다른 문맥의 평가자: 고칠 것 없음 (평가 글: {record['evidence'][0]}) 원인을 고쳤고 주변도 그대로다",
        ])

    def test_findings_are_a_failure_until_it_is_fixed_and_reviewed_again(self) -> None:
        self.assertEqual(self.verify().returncode, 2)
        found = self.review("--result", "fail", "--reviewer", "다른 문맥의 평가자", "--note", "빈 목록일 때를 보지 않았다",
                            "--evidence", self.paper, "--findings", "2")
        self.assertEqual(found.returncode, 0, found.stdout + found.stderr)
        self.assertEqual(self.reviews()[-1]["findings"], 2)
        failed = self.verify()
        self.assertEqual(failed.returncode, 1, "평가에서 고칠 것이 나온 채로는 실패다")
        self.assertIn("- 따로 평가에서 고칠 것이 나왔고 다시 평가받지 않았다", failed.stdout)
        self.assertEqual(len(self.section(failed.stdout)), 1)
        self.assertTrue(self.section(failed.stdout)[0].startswith(
            "- 평가에서 고칠 것이 나옴 — 다른 문맥의 평가자: 고칠 것 2건 (평가 글: "), "고칠 것으로 나온 건수가 보고에 보인다")
        self.assertTrue(self.section(failed.stdout)[0].endswith(") 빈 목록일 때를 보지 않았다"))

        self.assertEqual(self.passed().returncode, 0)
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.section(done.stdout)[1], "- 앞선 평가 1번에서 고칠 것이 나와 고친 뒤 다시 평가받았다")
        self.assertTrue(self.section(done.stdout)[0].startswith("- 평가함 — 다른 문맥의 평가자: 고칠 것 없음"))

    def test_a_failure_seen_after_the_review_asks_for_another_review(self) -> None:
        self.assertEqual(self.verify().returncode, 2)
        self.assertEqual(self.passed().returncode, 0)
        self.assertEqual(self.verify().returncode, 0)
        self.write("counter.py", BUGGY)
        self.assertEqual(self.verify().returncode, 1)
        self.write("counter.py", FIXED)
        stale = self.verify()
        self.assertEqual(stale.returncode, 2, "다시 통과해도 그 평가는 깨지기 전의 것이다")
        self.assertIn("- 평가한 뒤에 기준이 바뀌었거나 실패가 나왔다. 다시 평가한다", stale.stdout)
        self.assertEqual(self.section(stale.stdout), ["- 다시 평가해야 함 (평가한 뒤에 기준이 바뀌었거나 실패가 나왔다)"])
        self.assertEqual(self.passed().returncode, 0)
        self.assertEqual(self.verify().returncode, 0)

    def test_criteria_changed_after_the_review_ask_for_another_review(self) -> None:
        self.assertEqual(self.verify().returncode, 2)
        self.assertEqual(self.passed().returncode, 0)
        self.assertEqual(self.verify().returncode, 0)
        self.spec_path = self.write_spec(tc1_text="지워도 오류가 나지 않는다")
        stale = self.verify()
        self.assertEqual(stale.returncode, 2)
        self.assertEqual(self.section(stale.stdout), ["- 다시 평가해야 함 (평가한 뒤에 기준이 바뀌었거나 실패가 나왔다)"])
        self.assertEqual(self.passed().returncode, 0)
        self.assertEqual(self.verify().returncode, 0)

    def test_a_review_that_could_not_be_done_keeps_it_open(self) -> None:
        blocked = self.review("--result", "blocked", "--reviewer", "작업한 에이전트", "--note", "평가자를 띄울 수 없었다")
        self.assertEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
        self.assertNotIn("evidence", self.reviews()[-1])
        still = self.verify()
        self.assertEqual(still.returncode, 2)
        self.assertIn("- 따로 평가하지 못했다", still.stdout)
        self.assertEqual(self.section(still.stdout), ["- 평가하지 못함 — 평가자를 띄울 수 없었다"])

    def test_work_below_the_review_grade_needs_no_review(self) -> None:
        self.spec_path = self.write_spec(grade=0)
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.section(done.stdout), ["- 하지 않음 (이 등급의 작업은 따로 평가를 요구하지 않는다)"],
                         "설정은 평가를 요구한다. 이 작업의 등급이 그 아래일 뿐이다")

    def test_review_refuses_what_it_cannot_stand_behind(self) -> None:
        who = ("--reviewer", "다른 문맥의 평가자")
        note = ("--note", "요약")
        paper = ("--evidence", self.paper)
        cases = {
            "통과인데 평가 글이 없다": ("--result", "pass", *who, *note),
            "지적인데 평가 글이 없다": ("--result", "fail", *who, *note),
            "평가 글 파일이 없다": ("--result", "pass", *who, *note, "--evidence", "none.md"),
            "평가 글 가운데 하나가 없다": ("--result", "fail", *who, *note, "--evidence", self.paper, "none.md"),
            "누가 평가했는지가 비었다": ("--result", "pass", "--reviewer", "", *note, *paper),
            "누가 평가했는지가 공백뿐이다": ("--result", "blocked", "--reviewer", "  ", *note),
            "요약이 비었다": ("--result", "blocked", *who, "--note", " "),
            "통과인데 고칠 것이 있다": ("--result", "pass", *who, *note, *paper, "--findings", "1"),
            "고칠 것의 수가 음수다": ("--result", "fail", *who, *note, *paper, "--findings", "-1"),
            "모르는 결과": ("--result", "ok", *who, *note, *paper),
            "누가 평가했는지가 없다": ("--result", "pass", *note, *paper),
        }
        for why, args in cases.items():
            with self.subTest(why=why):
                self.assertEqual(self.review(*args).returncode, 3)
        missing = run_cli("review", os.path.join(self.folder, "none.md"), "--result", "pass", *who, *note, *paper,
                          "--profile", self.profile)
        self.assertEqual(missing.returncode, 3)
        self.assertEqual(self.ledger_lines(), [], "거부한 평가는 아무것도 남기지 않는다")
        self.assertFalse(os.path.exists(os.path.join(self.data_dir(), "evidence")), "평가 글도 복사하지 않는다")
        zero = self.review("--result", "pass", *who, *note, *paper, "--findings", "0")
        self.assertEqual(zero.returncode, 0, zero.stdout + zero.stderr)

    def test_review_waits_while_the_spec_is_not_ready(self) -> None:
        self.spec_path = self.write_spec(grade=2)
        self.assertEqual(self.passed().returncode, 2, "승인을 기다리는 명세는 평가할 것이 아직 없다")
        self.assertEqual(self.reviews(), [])

    def test_record_cannot_write_a_review(self) -> None:
        forged = self.record({"kind": "review", "work": self.WORK, "spec": "v1", "seal": "0123456789ab",
                              "outcome": "pass", "reviewer": "작업한 에이전트", "note": "고칠 것 없음",
                              "evidence": ["out/review.md"]})
        self.assertEqual(forged.returncode, 3)
        self.assertEqual(self.ledger_lines(), [])
        self.assertEqual(self.verify().returncode, 2)

    def test_before_deploy_verdict_waits_for_the_review_too(self) -> None:
        def before_deploy() -> tuple[int, bool]:
            done = run_cli("stats", "ready", "--spec", self.spec_path, "--profile", self.profile, "--before-deploy",
                           "--json", cwd=self.folder)
            return done.returncode, json.loads(done.stdout)["before_deploy_done"]

        self.assertEqual(self.verify().returncode, 2)
        self.assertEqual(before_deploy(), (2, False))
        self.assertEqual(self.passed().returncode, 0)
        self.assertEqual(before_deploy(), (0, True))

    def test_other_views_show_where_the_review_stands(self) -> None:
        self.assertEqual(self.verify().returncode, 2)
        for view in ("checkpoint", "summary"):
            with self.subTest(view=view):
                text = run_cli("view", view, self.spec_path, "--profile", self.profile, cwd=self.folder).stdout
                self.assertIn("- 따로 평가: 아직 평가하지 않음", text.splitlines())
        self.assertEqual(self.passed().returncode, 0)
        text = run_cli("view", "checkpoint", self.spec_path, "--profile", self.profile, cwd=self.folder).stdout
        self.assertIn("- 따로 평가: 평가함(고칠 것 없음)", text.splitlines())
        self.assertNotIn("아직 끝나지 않았다", text)

    def test_review_keeps_the_commit_the_reviewer_saw(self) -> None:
        for args in (("init", "-q"), ("add", "-A"), ("commit", "-q", "-m", "fixed")):
            subprocess.run(["git", "-c", "user.name=tester", "-c", "user.email=tester@example.test", *args],
                           cwd=self.folder, check=True, capture_output=True)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.folder, check=True, capture_output=True,
                              text=True).stdout.strip()
        self.assertEqual(self.verify().returncode, 2)
        paper = ("--result", "pass", "--reviewer", "다른 문맥의 평가자", "--note", "요약", "--evidence", self.paper)
        for ref in ("no-such-ref", "--output=elsewhere"):
            with self.subTest(ref=ref):
                self.assertEqual(self.review(*paper, f"--code={ref}").returncode, 3)
        self.assertEqual(self.reviews(), [], "모르는 커밋을 준 평가는 남기지 않는다")
        done = self.review(*paper, "--code", "HEAD")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.reviews()[-1]["code"], head)
        self.assertIn(f"(평가한 코드: {head[:10]})", "\n".join(self.section(self.verify().stdout)))

    def test_report_says_to_stop_once_failed_reviews_reach_the_cap(self) -> None:
        cap = "- 고칠 것으로 끝난 평가가"
        failed = ("--result", "fail", "--reviewer", "새로 띄운 평가자", "--note", "고칠 것 1건",
                  "--evidence", self.paper, "--findings", "1")
        self.assertEqual(self.verify().returncode, 2)
        for _ in range(2):
            self.assertEqual(self.review(*failed).returncode, 0)
        self.assertFalse([line for line in self.section(self.verify().stdout) if line.startswith(cap)],
                         "두 번까지는 고치고 다시 평가받는다")
        # 기준을 바꾼 뒤의 평가도 같은 작업의 평가로 센다.
        self.spec_path = self.write_spec(tc1_text="지워도 오류가 나지 않는다")
        self.assertEqual(self.review(*failed).returncode, 0)
        lines = self.section(self.verify().stdout)
        self.assertIn("- 고칠 것으로 끝난 평가가 3번이다(기준이 바뀐 앞선 평가 포함). 상한 3번에 이르렀으므로 "
                      "더 평가받지 않고, 남은 지적을 이 보고와 함께 사람에게 넘긴다", lines)
        self.assertEqual(self.passed().returncode, 0)
        self.assertFalse([line for line in self.section(self.verify().stdout) if line.startswith(cap)],
                         "통과하면 상한 안내를 내지 않는다")


class EmptyRunTest(VerifyTestCase):
    """테스트가 하나도 돌지 않은 실행을 통과로 세지 않는다."""

    ZERO = ("import sys\nprint('-' * 70)\nprint('Ran 0 tests in 0.000s')\nprint()\nprint('OK')\n"
            "sys.exit(int(sys.argv[1]) if len(sys.argv) > 1 else 0)\n")
    NOTE = "테스트가 하나도 돌지 않았다"

    def setUp(self) -> None:
        super().setUp()
        self.write("counter.py", FIXED)
        self.write("zero.py", self.ZERO)
        self.use({"empty_run_pattern": "^Ran 0 tests"})
        self.use_command(f"{sys.executable} zero.py")

    def use(self, selection: dict) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}, "selection": selection}, handle)

    def use_command(self, command: str) -> None:
        text = remaining_spec().replace(f"{sys.executable} -m unittest test_repro", command)
        self.spec_path = self.write("spec.md", text)

    def last(self, tc_id: str, phase: str) -> dict:
        return [line for line in self.ledger_lines() if line.get("tc") == tc_id and line.get("phase") == phase][-1]

    def test_a_run_of_zero_tests_is_not_a_pass(self) -> None:
        done = self.verify()
        self.assertEqual(done.returncode, 2, "실패는 아니지만 확인한 것도 아니다")
        record = self.last("TC-1", "after-fix")
        self.assertEqual((record["outcome"], record["exit_code"], record["note"]), ("error", 0, self.NOTE))
        self.assertEqual(self.last("TC-2", "after-fix")["outcome"], "pass", "테스트가 돈 TC는 그대로 통과다")
        self.assertNotIn("note", self.last("TC-2", "after-fix"))
        self.assertIn("- 통과하지 않은 TC: TC-1", done.stdout)

    def test_without_the_pattern_the_tool_cannot_tell(self) -> None:
        self.use({})
        self.verify()
        self.assertEqual(self.last("TC-1", "after-fix")["outcome"], "pass")

    def test_a_run_of_zero_tests_is_not_a_failure_seen_before_the_fix_either(self) -> None:
        self.use_command(f"{sys.executable} zero.py 1")
        before = self.verify("--before")
        self.assertEqual(before.returncode, 0, before.stdout + before.stderr)
        record = self.last("TC-1", "before-fix")
        self.assertEqual((record["outcome"], record["exit_code"], record["note"]), ("error", 1, self.NOTE))
        self.assertIn(self.NOTE, before.stdout)
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertEqual(self.last("TC-1", "after-fix")["outcome"], "error")

    def test_the_whole_suite_running_nothing_is_not_a_pass(self) -> None:
        self.use({"empty_run_pattern": "^Ran 0 tests", "full": f"{sys.executable} zero.py"})
        self.spec_path = self.write_spec()
        done = self.verify()
        self.assertNotEqual(done.returncode, 0)
        whole = [line for line in self.ledger_lines() if line.get("via") == "full"]
        self.assertTrue(whole)
        self.assertEqual({(line["outcome"], line["note"]) for line in whole}, {("error", self.NOTE)})

    def test_pattern_that_is_not_a_regular_expression_stops_before_anything_is_recorded(self) -> None:
        self.use({"empty_run_pattern": "(Ran 0"})
        for extra in ((), ("--before",)):
            with self.subTest(extra=extra):
                done = self.verify(*extra)
                self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
                self.assertIn("empty_run_pattern", done.stderr)
        self.assertEqual(self.ledger_lines(), [])


class OverviewTest(VerifyTestCase):
    FIRST = "W-20260101-remaining"
    SECOND = "W-20260102-second"
    GOAL = "지운 뒤 남은 개수가 맞게 나온다"

    def setUp(self) -> None:
        super().setUp()
        self.write("counter.py", FIXED)
        self.second = self.write("second.md", remaining_spec(work=self.SECOND))
        self.assertEqual(self.verify().returncode, 0)

    def overview(self, *args: str) -> subprocess.CompletedProcess:
        return run_cli("overview", *args, "--profile", self.profile, cwd=self.folder)

    def finish_second(self) -> None:
        done = run_cli("verify", self.second, "--tests", "test_repro.py", "test_around.py", "--profile", self.profile,
                       cwd=self.folder)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_one_done_and_one_not_is_exit_2_with_the_agreed_text(self) -> None:
        done = self.overview(self.spec_path, self.second)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(done.stdout, "\n".join([
            "## 여러 건 요약: 끝난 것 1 / 전체 2",
            "",
            f"- {self.FIRST} — {self.GOAL}: 끝났다",
            f"- {self.SECOND} — {self.GOAL}: 아직 끝나지 않았다(이유 2개)",
            "  - 실행 전 검사 기록이 없다",
            "  - 통과하지 않은 TC: TC-1, TC-2",
            "",
            "### 답해 주실 것",
            "- 없음",
            "",
        ]))

    def test_all_done_is_exit_0(self) -> None:
        self.finish_second()
        done = self.overview(self.spec_path, self.second)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines()[:4], [
            "## 여러 건 요약: 끝난 것 2 / 전체 2", "",
            f"- {self.FIRST} — {self.GOAL}: 끝났다", f"- {self.SECOND} — {self.GOAL}: 끝났다",
        ])

    def test_what_must_be_answered_comes_with_the_work_number(self) -> None:
        self.second = self.write("second.md", remaining_spec(
            work=self.SECOND, questions="| Q1 | 아니오 | 지운 것을 되살릴 수 있어야 하는가 | | |\n"))
        asked = self.record({"kind": "finding", "work": self.FIRST, "found_at": "self", "class": "missing-criteria",
                             "summary": "빈 목록의 문구가 정해지지 않았다", "handled": "asked",
                             "question": "빈 목록의 문구는 무엇인가"})
        self.assertEqual(asked.returncode, 0, asked.stderr)
        done = self.overview(self.spec_path, self.second)
        self.assertEqual(done.stdout.split("### 답해 주실 것\n", 1)[1].splitlines(), [
            f"- {self.FIRST} F-1: 빈 목록의 문구는 무엇인가",
            f"- {self.SECOND} Q1 (막지 않는 질문): 지운 것을 되살릴 수 있어야 하는가",
        ])
        self.assertIn(f"- {self.FIRST} — {self.GOAL}: 끝났다", done.stdout, "막지 않는 물음은 끝 판정을 바꾸지 않는다")

    def test_verdict_and_reasons_are_the_ones_in_each_end_report(self) -> None:
        lines = self.overview(self.spec_path, self.second).stdout.splitlines()
        for path, work in ((self.spec_path, self.FIRST), (self.second, self.SECOND)):
            report = run_cli("view", "report", path, "--profile", self.profile, cwd=self.folder).stdout.splitlines()
            at = next(index for index, line in enumerate(report) if line.startswith("**판정: "))
            reasons = report[at + 1:report.index("", at)]
            head = next(index for index, line in enumerate(lines) if line.startswith(f"- {work} — "))
            self.assertTrue(lines[head].endswith(": " + report[at][len("**판정: "):-2]), lines[head])
            self.assertEqual(lines[head + 1:head + 1 + len(reasons)], ["  " + reason for reason in reasons])

    def test_without_specs_it_reads_the_spec_folder_in_name_order(self) -> None:
        nothing = self.overview()
        self.assertEqual(nothing.returncode, 2)
        self.assertIn("명세가 없다", nothing.stdout)

        folder = os.path.join(".forge-loop", "specs")
        self.write(os.path.join(folder, "b-first.md"), remaining_spec())
        self.write(os.path.join(folder, "a-second.md"), remaining_spec(work=self.SECOND))
        self.write(os.path.join(folder, "notes.txt"), "명세가 아닌 파일")
        self.write(os.path.join(folder, "old", "c-third.md"), remaining_spec(work="W-20260103-third"))
        done = self.overview()
        self.assertEqual(done.returncode, 2)
        listed = [line.split(" — ")[0] for line in done.stdout.splitlines() if line.startswith("- W-")]
        self.assertEqual(listed, [f"- {self.SECOND}", f"- {self.FIRST}"], "파일 이름 순이고 그 폴더의 명세만 본다")
        self.finish_second()
        self.assertEqual(self.overview().returncode, 0)

    def test_spec_folder_named_by_the_profile_is_read_from_the_project(self) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}, "spec_dir": "docs/specs"}, handle)
        self.write(os.path.join(".forge-loop", "specs", "ignored.md"), remaining_spec(work=self.SECOND))
        self.write("docs/specs/first.md", remaining_spec())
        done = self.overview()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("끝난 것 1 / 전체 1", done.stdout)

    def test_missing_spec_file_or_profile_is_a_usage_error(self) -> None:
        self.assertEqual(self.overview(self.spec_path, os.path.join(self.folder, "none.md")).returncode, 3)
        self.assertEqual(run_cli("overview", self.spec_path, cwd=self.folder).returncode, 3, "프로필은 꼭 준다")
        self.assertEqual(run_cli("overview", self.spec_path, "--profile", os.path.join(self.folder, "none.json")).returncode, 3)

    def test_json_has_the_agreed_shape(self) -> None:
        done = self.overview(self.spec_path, self.second, "--json")
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout), {
            "done": 1, "total": 2,
            "works": [
                {"work": self.FIRST, "goal": self.GOAL, "done": True, "reasons": [], "asks": []},
                {"work": self.SECOND, "goal": self.GOAL, "done": False,
                 "reasons": ["실행 전 검사 기록이 없다", "통과하지 않은 TC: TC-1, TC-2"], "asks": []},
            ],
        })
        empty = self.overview("--json")
        self.assertEqual((empty.returncode, json.loads(empty.stdout)), (2, {"done": 0, "total": 0, "works": []}))

    def test_review_needed_by_the_profile_counts_here_too(self) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}, "review": {"required_from_grade": 1}}, handle)
        done = self.overview(self.spec_path)
        self.assertEqual(done.returncode, 2)
        self.assertIn(f"- {self.FIRST} — {self.GOAL}: 아직 끝나지 않았다(이유 1개)\n  - 따로 평가하지 않았다\n", done.stdout)


def git(folder: str, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=tester", "-c", "user.email=tester@example.test", *args],
                          cwd=folder, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class CloseActivationTest(VerifyTestCase):
    WORK = "W-20260101-remaining"

    def setUp(self) -> None:
        super().setUp()
        git(self.folder, "init", "-q")
        plan = run_cli("step", self.WORK, "--event", "plan", "--entry", "test-only", "--stages", "verify",
                       "--profile", self.profile, cwd=self.folder)
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.active = {"work": self.WORK, "profile": os.path.realpath(self.profile),
                       "spec": os.path.realpath(self.spec_path)}
        self.marker = self.write(".git/forge-loop/active.json", json.dumps(self.active))
        self.blocks = self.write(".git/forge-loop/stop-blocks.json", '{"previous": true}')

    def finish(self) -> None:
        self.write("counter.py", FIXED)
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_close_clears_only_the_current_linked_worktree(self) -> None:
        self.finish()
        git(self.folder, "commit", "-q", "--allow-empty", "-m", "init")
        tree = os.path.join(self.folder, "linked")
        git(self.folder, "worktree", "add", "-q", "--detach", tree)
        hint = os.path.join(ROOT, "bin", "forge-loop-hint")
        on = subprocess.run([sys.executable, hint, "activate", "--profile", self.profile, "--spec", self.spec_path],
                            cwd=tree, env=dict(os.environ, FORGE_LOOP_BIN=BIN, PI_SESSION_ID=""), capture_output=True, text=True)
        self.assertEqual(on.returncode, 0, on.stderr)
        state = os.path.join(git(tree, "rev-parse", "--absolute-git-dir"), "forge-loop")
        self.assertTrue(os.path.isfile(os.path.join(state, "active.json")))
        self.write(os.path.join(state, "stop-blocks.json"), '{"previous": true}')
        done = run_cli("close", self.WORK, "--profile", "../profile.json", "--spec", "../spec.md", "--json",
                       cwd=tree, env={"GIT_DIR": os.path.join(self.folder, ".git")})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(json.loads(done.stdout)["clean"])
        for name in ("active.json", "stop-blocks.json"):
            self.assertFalse(os.path.exists(os.path.join(state, name)))
        self.assertTrue(os.path.exists(self.marker))
        self.assertTrue(os.path.exists(self.blocks))

    def test_clean_close_keeps_unrelated_or_unreadable_activation(self) -> None:
        self.finish()
        for marker in (json.dumps(dict(self.active, work="W-other")),
                       json.dumps(dict(self.active, profile=os.path.realpath(self.strict_profile))),
                       json.dumps(dict(self.active, spec=os.path.realpath(READY_SPEC))), "{"):
            with self.subTest(marker=marker):
                self.write(self.marker, marker)
                done = run_cli("close", self.WORK, "--profile", self.profile, "--spec", self.spec_path, cwd=self.folder)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                with open(self.marker, encoding="utf-8") as handle:
                    self.assertEqual(handle.read(), marker)
                self.assertTrue(os.path.exists(self.blocks))

    def test_failed_close_keeps_matching_activation_and_blocks(self) -> None:
        args = ("close", self.WORK, "--profile", self.profile, "--spec", self.spec_path)
        self.assertEqual(run_cli(*args, cwd=self.folder).returncode, 2)
        self.assertTrue(os.path.exists(self.marker))
        self.assertTrue(os.path.exists(self.blocks))
        self.finish()
        with open(os.path.join(self.data_dir(), "ledger.jsonl"), "a", encoding="utf-8") as handle:
            handle.write("{\n")
        self.assertEqual(run_cli(*args, cwd=self.folder).returncode, 2)
        self.assertTrue(os.path.exists(self.marker))
        self.assertTrue(os.path.exists(self.blocks))


def tc_line(report: str, tc_id: str) -> str:
    return next(line for line in report.splitlines() if line.startswith(f"- {tc_id} "))


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class RefArgumentTest(VerifyTestCase):
    """사용자가 준 시점의 글이 git의 옵션으로 읽히지 않는다."""

    def setUp(self) -> None:
        super().setUp()
        git(self.folder, "init", "-q")
        git(self.folder, "add", "counter.py")
        git(self.folder, "commit", "-q", "-m", "buggy")
        self.write("counter.py", FIXED)
        self.target = os.path.join(self.folder, "overwritten.txt")

    def assert_refused(self, done: subprocess.CompletedProcess) -> None:
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("기준 시점을 모른다", done.stderr)
        self.assertFalse(os.path.exists(self.target), "시점으로 준 글이 git의 옵션으로 읽혀 파일이 생겼다")

    def test_verify_base_that_reads_as_a_git_option_writes_nothing(self) -> None:
        self.assert_refused(self.verify("--base=--output=" + self.target))
        self.assertEqual(self.ledger_lines(), [], "아무것도 돌리거나 남기지 않는다")
        self.write("overwritten.txt", "원래 내용\n")
        self.assertEqual(self.verify("--base=--output=" + self.target).returncode, 3)
        with open(self.target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "원래 내용\n", "있던 파일을 덮어쓰지 않는다")
        self.assertEqual(self.ledger_lines(), [])

    def test_view_report_refs_are_resolved_first(self) -> None:
        def view(*extra: str) -> subprocess.CompletedProcess:
            return run_cli("view", "report", self.spec_path, "--profile", self.profile, *extra, cwd=self.folder)

        self.assert_refused(view("--base=--output=" + self.target))
        self.assert_refused(view("--base", "HEAD", "--until=--output=" + self.target))
        self.assert_refused(view("--base", "no-such-ref"))
        self.assert_refused(view("--base", "HEAD", "--until", "no-such-ref"))
        alone = view("--until", "HEAD")
        self.assertEqual(alone.returncode, 3, "끝 시점만 주면 무엇과 비교할지 모른다")
        known = view("--base", "HEAD")
        self.assertEqual(known.returncode, 0, known.stdout + known.stderr)
        self.assertIn("- counter.py", known.stdout.split("고친 곳", 1)[1].splitlines())

    def test_select_git_base_is_resolved_first(self) -> None:
        self.assert_refused(run_cli("select", "--git-base=--output=" + self.target, "--profile", self.profile,
                                    cwd=self.folder))
        self.assert_refused(run_cli("select", "--git-base", "no-such-ref", "--profile", self.profile, cwd=self.folder))

    def test_branch_tag_and_commit_number_all_name_the_same_point(self) -> None:
        git(self.folder, "tag", "before-the-fix")
        commit = git(self.folder, "rev-parse", "HEAD")
        for ref in ("before-the-fix", commit, commit[:10], "HEAD"):
            with self.subTest(ref=ref):
                done = run_cli("view", "report", self.spec_path, "--profile", self.profile, "--base", ref,
                               cwd=self.folder)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn("- counter.py", done.stdout.split("고친 곳", 1)[1].splitlines())


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class ReportUntilTest(VerifyTestCase):
    """건마다 커밋하는 흐름에서, 앞 건의 「고친 곳」에 뒤 건의 파일이 섞이지 않는다."""

    def setUp(self) -> None:
        super().setUp()
        os.remove(os.path.join(self.folder, "test_repro.py"))
        os.remove(os.path.join(self.folder, "test_around.py"))
        git(self.folder, "init", "-q")
        git(self.folder, "add", "counter.py")
        git(self.folder, "commit", "-q", "-m", "buggy")
        self.write("counter.py", FIXED)
        self.write("test_repro.py", REPRO_TEST)
        git(self.folder, "add", "counter.py", "test_repro.py")
        git(self.folder, "commit", "-q", "-m", "first work")
        self.write("later.py", "LATER = 1\n")
        git(self.folder, "add", "later.py")
        git(self.folder, "commit", "-q", "-m", "second work")
        self.write("wip.py", "WIP = 1\n")

    def changed(self, *extra: str) -> list[str]:
        done = run_cli("view", "report", self.spec_path, "--profile", self.profile, *extra, cwd=self.folder)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return [line for line in done.stdout.split("### 고친 곳", 1)[1].splitlines() if line]

    def test_until_lists_only_what_changed_between_the_two_points(self) -> None:
        self.assertEqual(self.changed("--base", "HEAD~2", "--until", "HEAD~1"), [
            "- counter.py", "- test_repro.py",
            "- (비교한 두 시점 사이에 바뀐 파일이다. 그 뒤에 바뀐 것과 커밋하지 않은 것은 나오지 않는다)",
        ])
        self.assertEqual(self.changed("--base", "HEAD~1", "--until", "HEAD")[:1], ["- later.py"])
        self.assertEqual(self.changed("--base", "HEAD", "--until", "HEAD"), ["- 없음"])

    def test_without_until_the_working_folder_is_compared_as_before(self) -> None:
        listed = self.changed("--base", "HEAD~2")
        for name in ("- counter.py", "- test_repro.py", "- later.py", "- wip.py"):
            self.assertIn(name, listed)
        self.assertEqual(listed[-1], "- (비교한 시점 뒤에 바뀐 파일 전부다. 이어서 한 다른 작업의 파일도 함께 나온다)")


BOTH_HEAD = "import unittest\nfrom counter import remaining\n\n\nclass Both(unittest.TestCase):\n"
CHECKED_ONE = ("    # tc: TC-1\n    def test_one_removed_of_two_leaves_one(self):\n"
               "        self.assertEqual(remaining(['a', 'b'], ['a']), 1)\n\n")
CHECKED_TWO = ("    # tc: TC-2\n    def test_nothing_removed_keeps_the_count(self):\n"
               "        self.assertEqual(remaining(['a', 'b'], []), 2)\n")
UNCHECKED_TWO = ("    # tc: TC-2\n    def test_nothing_removed_keeps_the_count(self):\n"
                 "        remaining(['a', 'b'], [])\n")
# 처음 몇 번만 테스트를 돌리고, 그 뒤로는 돌지 못하는 명령. 재확인 도중에 명령이 돌지 못하게 된 경우를 만든다.
LATE_TROUBLE = (
    "import os\nimport subprocess\nimport sys\n\n"
    "good_calls, code = int(sys.argv[1]), int(sys.argv[2])\n"
    "seen = os.path.getsize('calls.txt') if os.path.exists('calls.txt') else 0\n"
    "with open('calls.txt', 'a') as handle:\n    handle.write('x')\n"
    "if seen >= good_calls:\n"
    "    if code != 127:\n        print('Ran 0 tests in 0.000s')\n"
    "    sys.exit(code)\n"
    "sys.exit(subprocess.call([sys.executable, '-m', 'unittest', 'test_repro']))\n"
)


class PerTcRecheckTest(VerifyTestCase):
    """일부러 틀리게 바꿔 보는 확인은 TC마다 자기 명령으로 판정한다."""

    ONE = f"{sys.executable} -m unittest test_both.Both.test_one_removed_of_two_leaves_one"
    TWO = f"{sys.executable} -m unittest test_both.Both.test_nothing_removed_keeps_the_count"

    def setUp(self) -> None:
        super().setUp()
        self.write("counter.py", FIXED)

    def use_commands(self, first: str, second: str) -> None:
        text = remaining_spec().replace(f"{sys.executable} -m unittest test_repro", first)
        self.spec_path = self.write("spec.md", text.replace(f"{sys.executable} -m unittest test_around", second))

    def verify_one_file(self, body: str) -> subprocess.CompletedProcess:
        self.write("test_both.py", BOTH_HEAD + body)
        self.use_commands(self.ONE, self.TWO)
        return run_cli("verify", self.spec_path, "--tests", "test_both.py", "--profile", self.profile, cwd=self.folder)

    def rechecks(self) -> list[dict]:
        return [line for line in self.ledger_lines() if line.get("phase") == "recheck"]

    def test_a_tc_is_not_credited_with_what_another_tcs_command_caught(self) -> None:
        done = self.verify_one_file(CHECKED_ONE + UNCHECKED_TWO)
        self.assertEqual(self.runs("after-fix"), {"TC-1": "pass", "TC-2": "pass"}, done.stdout + done.stderr)
        self.assertEqual(self.runs("recheck"), {"TC-1": "pass"}, "단언이 없는 TC-2는 잡았다고 적히지 않는다")
        self.assertEqual(self.rechecks()[0]["cmd"], self.ONE, "기록의 명령은 그 TC의 명령이다")
        self.assertIn("일부러 틀리게 바꿔 보니 테스트가 잡아냄", tc_line(done.stdout, "TC-1"))
        self.assertNotIn("잡아냄", tc_line(done.stdout, "TC-2"))
        self.assertIn("확인하지 못함", tc_line(done.stdout, "TC-2"))
        weak = done.stdout.split("### 확인이 약한 것", 1)[1].split("###", 1)[0]
        self.assertIn("- TC-2:", weak)
        self.assertNotIn("- TC-1:", weak)

    def test_each_tc_is_judged_by_its_own_command(self) -> None:
        done = self.verify_one_file(CHECKED_ONE + CHECKED_TWO)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.runs("recheck"), {"TC-1": "pass", "TC-2": "pass"},
                         "다른 TC의 명령이 돌리지 않는 단언을 「살아남았다」고 읽지 않는다")
        self.assertEqual([line["cmd"] for line in self.rechecks()], [self.ONE, self.TWO])
        with open(os.path.join(self.folder, self.rechecks()[0]["evidence"]), encoding="utf-8") as handle:
            evidence = handle.read()
        self.assertIn(self.ONE, evidence)
        self.assertIn(self.TWO, evidence, "증거 파일에는 명령별 결과가 모두 있다")

    def test_an_assertion_no_command_runs_fails_every_tc_of_that_file(self) -> None:
        nobody = "\n    def test_nobody_runs_this(self):\n        self.assertEqual(remaining(['a'], []), 1)\n"
        done = self.verify_one_file(CHECKED_ONE + CHECKED_TWO + nobody)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(self.runs("recheck"), {"TC-1": "fail", "TC-2": "fail"})
        self.assertIn("일부러 틀리게 바꿔도 테스트가 잡지 못함", tc_line(done.stdout, "TC-1"))

    def use_late_trouble(self, good_calls: int, code: int, selection: dict) -> subprocess.CompletedProcess:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}, "selection": selection}, handle)
        self.write("late.py", LATE_TROUBLE)
        self.use_commands(f"{sys.executable} late.py {good_calls} {code}", f"{sys.executable} -m unittest test_around")
        return self.verify()

    def test_a_recheck_command_that_cannot_run_is_not_said_to_have_missed(self) -> None:
        # 첫 실행(고친 뒤)만 돌고, 재확인의 첫 실행부터는 명령을 찾지 못한 것처럼 끝난다.
        done = self.use_late_trouble(1, 127, {})
        self.assertEqual(self.runs("recheck"), {"TC-1": "error", "TC-2": "pass"}, done.stdout + done.stderr)
        self.assertEqual(done.returncode, 2, "실패는 아니지만 확인한 것도 아니다")
        self.assertIn("통과(틀리게 바꿔 보는 확인을 돌리지 못함)", tc_line(done.stdout, "TC-1"))
        self.assertNotIn("잡지 못함", tc_line(done.stdout, "TC-1"))
        self.assertIn("돌리지 못했다", self.rechecks()[0]["note"])

    def test_a_changed_test_that_runs_nothing_is_not_a_caught_change(self) -> None:
        # 고친 뒤 실행과 재확인의 첫 실행은 돌고, 기댓값을 틀리게 바꾼 뒤부터는 테스트가 0건 돌고 종료 1이다.
        done = self.use_late_trouble(2, 1, {"empty_run_pattern": "^Ran 0 tests"})
        self.assertEqual(self.runs("recheck"), {"TC-1": "error", "TC-2": "pass"}, done.stdout + done.stderr)
        self.assertNotIn("잡아냄", tc_line(done.stdout, "TC-1"), "0건 돈 실행의 종료 1을 「잡았다」로 읽지 않는다")
        self.assertIn("통과(틀리게 바꿔 보는 확인을 돌리지 못함)", tc_line(done.stdout, "TC-1"))
        self.assertEqual(done.returncode, 2)


class ProofBoundToTestFileTest(VerifyTestCase):
    """고치기 전 실패와 재확인은 그때의 테스트 파일에 대한 것이다."""

    HOLLOW = REPRO_TEST.replace("self.assertEqual(remaining(['a', 'b'], ['a']), 1)", "remaining(['a', 'b'], ['a'])")

    def test_failure_seen_before_the_fix_does_not_carry_over_to_a_rewritten_test(self) -> None:
        self.assertEqual(self.verify("--before").returncode, 0)
        before = [line for line in self.ledger_lines() if line.get("phase") == "before-fix"]
        self.assertEqual([sorted(line["files"]) for line in before], [["test_repro.py"], ["test_around.py"]],
                         "고치기 전 기록은 그 TC를 덮는 테스트 파일과 그때의 해시를 적는다")
        self.write("counter.py", FIXED)
        self.write("test_repro.py", self.HOLLOW)
        done = self.verify()
        self.assertNotIn("고치기 전 실패 → 고친 뒤 통과", done.stdout, "단언을 지운 테스트가 옛 실패를 물려받지 않는다")
        self.assertIn("통과(고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못함)", tc_line(done.stdout, "TC-1"))
        self.assertIn("- TC-1:", done.stdout.split("### 확인이 약한 것", 1)[1].split("###", 1)[0])

    def test_failure_seen_before_the_fix_still_counts_while_the_test_is_the_same(self) -> None:
        self.assertEqual(self.verify("--before").returncode, 0)
        self.write("counter.py", FIXED)
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("고치기 전 실패 → 고친 뒤 통과", tc_line(done.stdout, "TC-1"))

    def test_recheck_does_not_carry_over_to_a_rewritten_test_either(self) -> None:
        self.write("counter.py", FIXED)
        first = self.verify()
        self.assertIn("일부러 틀리게 바꿔 보니 테스트가 잡아냄", tc_line(first.stdout, "TC-1"))
        rechecked = [line for line in self.ledger_lines() if line.get("phase") == "recheck"]
        self.assertEqual(sorted(sorted(line["files"]) for line in rechecked), [["test_around.py"], ["test_repro.py"]])
        self.write("test_repro.py", self.HOLLOW)
        again = self.verify()
        self.assertNotIn("잡아냄", tc_line(again.stdout, "TC-1"))
        self.assertIn("잡아냄", tc_line(again.stdout, "TC-2"), "바뀌지 않은 파일의 증명은 그대로다")


class DirectOnlyByCheckTest(VerifyTestCase):
    """직접 확인하는 TC는 누가 보고 증거를 남긴 기록으로만 확인된다."""

    def setUp(self) -> None:
        super().setUp()
        self.spec_path = self.write_spec(extra_tc=DirectCheckTest.HUMAN_TC)
        self.write("counter.py", FIXED)

    def test_run_refuses_a_tc_that_someone_must_look_at(self) -> None:
        self.assertEqual(self.verify().returncode, 2)
        done = run_cli("run", self.spec_path, "--tc", "TC-3", "--phase", "after-fix", "--profile", self.profile,
                       "--", "/usr/bin/true", cwd=self.folder)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("forge-loop check", done.stderr)
        mixed = run_cli("run", self.spec_path, "--tc", "TC-1", "TC-3", "--phase", "after-fix", "--profile",
                        self.profile, "--", "/usr/bin/true", cwd=self.folder)
        self.assertEqual(mixed.returncode, 3, "섞어 줘도 돌리지 않는다")
        self.assertEqual([line for line in self.ledger_lines() if line.get("tc") == "TC-3"], [])
        still = self.verify()
        self.assertEqual(still.returncode, 2, "직접 확인이 남았다")
        self.assertIn("- 직접 확인이 남은 TC: TC-3", still.stdout)

    def test_a_tool_record_written_into_the_ledger_is_not_a_direct_check(self) -> None:
        self.assertEqual(self.verify().returncode, 2)
        lines = self.ledger_lines()
        forged = dict(lines[-1], id="R-900", tc="TC-3", phase="after-fix", outcome="pass", by="tool",
                      cmd="/usr/bin/true", evidence="out/true.log")
        with open(os.path.join(self.data_dir(), "ledger.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(forged, ensure_ascii=False) + "\n")
        still = self.verify()
        self.assertEqual(still.returncode, 2, still.stdout + still.stderr)
        self.assertIn("TC-3 화면에서 하나를 지우고 개수가 바로 바뀌는지 본다: 아직 확인하지 않음", still.stdout)
        ready = run_cli("stats", "ready", "--spec", self.spec_path, "--profile", self.profile, cwd=self.folder)
        self.assertEqual(ready.returncode, 2)


class EvidenceStillThereTest(VerifyTestCase):
    """증거 파일은 끝을 판정할 때마다 다시 본다."""

    WORK = "W-20260101-remaining"

    def setUp(self) -> None:
        super().setUp()
        self.spec_path = self.write_spec(extra_tc=DirectCheckTest.HUMAN_TC)
        self.write("counter.py", FIXED)

    def looked_at(self) -> str:
        """직접 확인을 남기고, 도구가 복사해 둔 증거 파일의 경로를 돌려준다."""
        shot = self.write("shot.png", "갈무리")
        saved = run_cli("check", self.spec_path, "--profile", self.profile, "--tc", "TC-3", "--result", "pass",
                        "--note", "지운 직후 2에서 1로 바뀜", "--evidence", shot, cwd=self.folder)
        self.assertEqual(saved.returncode, 0, saved.stdout + saved.stderr)
        record = [line for line in self.ledger_lines() if line.get("tc") == "TC-3"][-1]
        return os.path.join(self.folder, record["evidence"][0])

    def judged_everywhere(self) -> dict:
        commands = {
            "verify": ["verify", self.spec_path, "--tests", "test_repro.py", "test_around.py"],
            "view report": ["view", "report", self.spec_path],
            "view checkpoint": ["view", "checkpoint", self.spec_path],
            "view summary": ["view", "summary", self.spec_path],
            "view review": ["view", "review", self.spec_path],
            "stats ready": ["stats", "ready", "--spec", self.spec_path],
            "overview": ["overview", self.spec_path],
        }
        return {name: run_cli(*command, "--profile", self.profile, cwd=self.folder)
                for name, command in commands.items()}

    def test_deleted_evidence_of_a_direct_check_reopens_it(self) -> None:
        copied = self.looked_at()
        self.assertEqual(self.verify().returncode, 0)
        os.remove(copied)
        results = self.judged_everywhere()
        self.assertEqual({name: done.returncode for name, done in results.items() if not name.startswith("view")},
                         {"verify": 2, "stats ready": 2, "overview": 2})
        for name, done in results.items():
            with self.subTest(command=name):
                self.assertIn("직접 확인의 증거 파일이 없어졌거나 바뀌었다: TC-3", done.stdout)
                self.assertNotIn("판정: 끝났다", done.stdout)
        report = results["verify"].stdout
        self.assertIn("화면에서 하나를 지우고 개수가 바로 바뀌는지 본다: 증거가 없어졌거나 바뀜", report)

        self.looked_at()
        self.assertEqual(self.verify().returncode, 0, "다시 확인해 증거를 남기면 끝난다")

    def test_changed_evidence_of_a_direct_check_reopens_it(self) -> None:
        copied = self.looked_at()
        self.assertEqual(self.verify().returncode, 0)
        with open(copied, "w", encoding="utf-8") as handle:
            handle.write("다른 갈무리")
        done = self.verify()
        self.assertEqual(done.returncode, 2)
        self.assertIn("증거가 없어졌거나 바뀜", done.stdout)

    def use_review(self) -> None:
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2}, "review": {"required_from_grade": 1}}, handle)

    def test_changed_or_deleted_review_paper_asks_for_another_review(self) -> None:
        self.use_review()
        self.looked_at()
        paper = self.write("out/review.md", "# 평가\n고칠 것 없음\n")
        saved = run_cli("review", self.spec_path, "--profile", self.profile, "--result", "pass", "--reviewer",
                        "다른 문맥의 평가자", "--note", "원인을 고쳤다", "--evidence", paper, cwd=self.folder)
        self.assertEqual(saved.returncode, 0, saved.stdout + saved.stderr)
        self.assertEqual(self.verify().returncode, 0)
        record = [line for line in self.ledger_lines() if line["kind"] == "review"][-1]
        copied = os.path.join(self.folder, record["evidence"][0])
        os.remove(paper)
        self.assertEqual(self.verify().returncode, 0, "복사해 둔 평가 글이 그대로면 원래 파일은 없어도 된다")
        with open(copied, "a", encoding="utf-8") as handle:
            handle.write("나중에 덧붙인 줄\n")
        changed = self.verify()
        self.assertEqual(changed.returncode, 2, changed.stdout + changed.stderr)
        self.assertIn("- 따로 평가의 증거 파일이 없어졌거나 바뀌었다. 다시 평가한다", changed.stdout)
        self.assertIn("- 다시 평가해야 함 (증거가 없어졌거나 바뀜", changed.stdout)
        os.remove(copied)
        self.assertEqual(self.verify().returncode, 2)

    def test_a_review_pass_written_into_the_ledger_without_a_paper_is_not_a_review(self) -> None:
        self.use_review()
        self.looked_at()
        self.assertEqual(self.verify().returncode, 2)
        seal = self.ledger_lines()[-1]["seal"]
        forged = {"id": "V-900", "at": "2026-01-01T00:00:00Z", "kind": "review", "work": self.WORK, "spec": "v1",
                  "seal": seal, "outcome": "pass", "reviewer": "누군가", "note": "고칠 것 없음"}
        with open(os.path.join(self.data_dir(), "ledger.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(forged, ensure_ascii=False) + "\n")
        done = self.verify()
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("- 평가하지 못함 — 평가 글이 없는 기록이라 평가로 세지 않는다", done.stdout)
        self.assertIn("- 따로 평가하지 못했다", done.stdout)
        with_paper = dict(forged, id="V-901", evidence=["out/none.md"])
        with open(os.path.join(self.data_dir(), "ledger.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(with_paper, ensure_ascii=False) + "\n")
        self.assertEqual(self.verify().returncode, 2, "없는 파일이나 해시가 적히지 않은 평가 글도 세지 않는다")


class LegacyCommandsInTheProjectTest(CliTestCase):
    """`run`과 `select --git-base`도 `verify`처럼 프로필의 프로젝트 폴더에서 돈다."""

    QUIET = {"PYTHONDONTWRITEBYTECODE": "1"}

    def setUp(self) -> None:
        super().setUp()
        self.project = os.path.join(self.folder, "project")
        self.write("project/counter.py", FIXED)
        self.write("project/test_repro.py", REPRO_TEST)
        self.write("project/test_around.py", AROUND_TEST)
        self.profile = self.write("notes/profile.json", json.dumps({
            "approval": {"required_from_grade": 2}, "root": "../project",
            "selection": {"related": "run-tests {files}", "full": "run-tests"}}))
        self.spec_path = self.write("notes/spec.md", remaining_spec())

    def test_run_executes_the_command_in_the_project_folder(self) -> None:
        tests = [os.path.join(self.project, name) for name in ("test_repro.py", "test_around.py")]
        gated = run_cli("gate", self.spec_path, "--tests", *tests, "--profile", self.profile, "--record",
                        cwd=self.folder)
        self.assertEqual(gated.returncode, 0, gated.stdout + gated.stderr)
        # 부르는 곳은 프로젝트 폴더가 아니다. 프로젝트 폴더에서 돌아야 테스트를 찾는다.
        done = run_cli("run", self.spec_path, "--tc", "TC-1", "--phase", "after-fix", "--profile", self.profile,
                       "--", sys.executable, "-m", "unittest", "test_repro", cwd=self.folder, env=self.QUIET)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([line["outcome"] for line in self.run_lines()], ["pass"])

    @unittest.skipUnless(shutil.which("git"), "git이 없다")
    def test_select_reads_git_in_the_project_with_paths_from_the_project(self) -> None:
        # 저장소의 맨 위는 프로젝트 폴더의 위다. 경로는 프로젝트 폴더 기준으로 나와야 한다.
        git(self.folder, "init", "-q")
        self.write("project/counter.py", BUGGY)
        git(self.folder, "add", "project/counter.py")
        git(self.folder, "commit", "-q", "-m", "buggy")
        self.write("project/counter.py", FIXED)
        outside = os.path.join(self.folder, "notes")
        done = run_cli("select", "--git-base", "HEAD", "--profile", self.profile, "--json", cwd=outside)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        result = json.loads(done.stdout)
        self.assertEqual(result["files"], ["counter.py", "test_around.py", "test_repro.py"])
        self.assertEqual((result["mode"], result["command"]),
                         ("related", "run-tests counter.py test_around.py test_repro.py"))


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class RecheckClearedByProofTest(VerifyTestCase):
    """통과하지 못한 재확인이 남아 있어도, 뒤에 고치기 전 실패를 확인하면 그 TC는 풀린다."""

    # 어느 명령도 돌리지 않는 단언이 하나 있다. 재확인에서 살아남는다.
    LOOSE = REPRO_TEST + "\n    def helper_nobody_runs(self):\n        self.assertEqual(remaining(['a'], []), 1)\n"

    def setUp(self) -> None:
        super().setUp()
        os.remove(os.path.join(self.folder, "test_repro.py"))
        os.remove(os.path.join(self.folder, "test_around.py"))
        git(self.folder, "init", "-q")
        git(self.folder, "add", "counter.py")
        git(self.folder, "commit", "-q", "-m", "buggy")
        self.write("test_repro.py", self.LOOSE)
        self.write("test_around.py", AROUND_TEST)
        self.write("counter.py", FIXED)

    def test_failure_seen_before_the_fix_clears_an_older_recheck(self) -> None:
        first = self.verify()
        self.assertEqual(first.returncode, 1, first.stdout + first.stderr)
        self.assertEqual(self.runs("recheck"), {"TC-1": "fail", "TC-2": "pass"})
        self.assertIn("- 재확인이 끝나지 않은 TC: TC-1", first.stdout.splitlines())

        done = self.verify("--base", "HEAD")
        self.assertIn("고치기 전 실패 → 고친 뒤 통과", tc_line(done.stdout, "TC-1"))
        self.assertNotIn("재확인이 끝나지 않은 TC", done.stdout)
        self.assertIn("**판정: 끝났다**", done.stdout)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class RecheckRerunTest(VerifyTestCase):
    """끝내지 못한 재확인은 다음 `verify`가 다시 돌리고, 가장 최근 재확인 기록이 정한다."""

    ONE, TWO = PerTcRecheckTest.ONE, PerTcRecheckTest.TWO
    use_commands = PerTcRecheckTest.use_commands
    verify_one_file = PerTcRecheckTest.verify_one_file
    rechecks = PerTcRecheckTest.rechecks

    def setUp(self) -> None:
        super().setUp()
        self.write("counter.py", FIXED)

    def recheck_outcomes(self, tc_id: str) -> list[str]:
        return [line["outcome"] for line in self.rechecks() if line["tc"] == tc_id]

    def test_a_recheck_left_unfinished_while_the_code_was_broken_is_redone(self) -> None:
        # 코드가 잠시 깨져 있어 TC-1의 명령이 돌지 못한다. TC-2의 테스트에는 틀리게 바꿀 단언이 없다.
        self.write("counter.py", BUGGY)
        broken = self.verify_one_file(CHECKED_ONE + UNCHECKED_TWO)
        self.assertEqual(self.runs("after-fix"), {"TC-1": "fail", "TC-2": "pass"}, broken.stdout + broken.stderr)
        self.assertEqual(self.recheck_outcomes("TC-2"), ["blocked"])
        self.assertIn("통과(틀리게 바꿔 보는 확인을 끝내지 못함)", tc_line(broken.stdout, "TC-2"))
        self.assertNotIn("잡지 못함", tc_line(broken.stdout, "TC-2"))

        self.write("counter.py", FIXED)
        done = self.verify_one_file(CHECKED_ONE + UNCHECKED_TWO)
        self.assertEqual(self.recheck_outcomes("TC-2"), ["blocked", "no-target"], done.stdout + done.stderr)
        self.assertEqual(self.recheck_outcomes("TC-1"), ["pass"])
        self.assertNotIn("재확인이 끝나지 않은 TC", done.stdout)
        self.assertIn("통과(고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못함)", tc_line(done.stdout, "TC-2"))
        self.assertIn("- TC-2:", done.stdout.split("### 확인이 약한 것", 1)[1].split("###", 1)[0])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

        again = self.verify_one_file(CHECKED_ONE + UNCHECKED_TWO)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertEqual(self.recheck_outcomes("TC-2"), ["blocked", "no-target"], "이미 닫힌 것을 거듭 적지 않는다")

    def test_a_tc_with_nothing_to_change_and_no_earlier_recheck_is_still_not_recorded(self) -> None:
        done = self.verify_one_file(CHECKED_ONE + UNCHECKED_TWO)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.recheck_outcomes("TC-2"), [])


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class SelectLeavesOutTheRecordFolderTest(VerifyTestCase):
    def setUp(self) -> None:
        super().setUp()
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 2},
                       "selection": {"related": "run-tests {files}", "full": "run-tests", "test_globs": ["test_*.py"]}},
                      handle)
        git(self.folder, "init", "-q")
        git(self.folder, "add", "-A")
        git(self.folder, "commit", "-q", "-m", "first")

    def test_files_in_the_record_folder_are_not_changed_files(self) -> None:
        self.assertEqual(self.record({"kind": "friction", "where": "spec", "note": "칸이 모자라다"}).returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.data_dir(), "ledger.jsonl")))
        self.write("test_repro.py", REPRO_TEST + "# 주석\n")
        done = run_cli("select", "--git-base", "HEAD", "--profile", self.profile, "--json", cwd=self.folder)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        result = json.loads(done.stdout)
        self.assertEqual(result["files"], ["test_repro.py"], "기록 폴더의 파일은 바뀐 파일로 세지 않는다")
        self.assertEqual(result["mode"], "related")


class IncompleteFindingTest(CliTestCase):
    FINDING = {"kind": "finding", "work": "W-1", "found_at": "self", "class": "impl", "summary": "정렬 뒤 삭제"}

    def test_a_finding_that_names_no_new_work_or_question_is_not_stored(self) -> None:
        for handled, missing in (("new-work", "new_work"), ("asked", "question")):
            with self.subTest(handled=handled):
                done = self.record(dict(self.FINDING, handled=handled))
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn(f"기록하지 않았다: finding 기록에 필수 칸이 없다: {missing}", done.stderr)
        self.assertEqual(self.ledger_lines(), [])
        self.assertEqual(self.record(dict(self.FINDING, handled="new-work", new_work="W-2")).returncode, 0)
        self.assertEqual(self.record(dict(self.FINDING, handled="asked", question="되살리기가 필요한가")).returncode, 0)


class ApprovalInOverviewTest(VerifyTestCase):
    SECOND = OverviewTest.SECOND
    overview = OverviewTest.overview

    def setUp(self) -> None:
        super().setUp()
        self.write("counter.py", FIXED)
        self.assertEqual(self.verify().returncode, 0)

    def asks(self, text: str) -> list[str]:
        return text.split("### 답해 주실 것\n", 1)[1].split("\n\n", 1)[0].splitlines()

    def test_work_waiting_for_approval_is_listed_with_its_code(self) -> None:
        self.second = self.write("second.md", remaining_spec(grade=2, work=self.SECOND))
        code = run_cli("spec", "seal", self.second).stdout.strip()
        self.assertRegex(code, r"^#[0-9a-f]{12}$")
        done = self.overview(self.spec_path, self.second)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(self.asks(done.stdout), [f"- {self.SECOND} 작업 명세를 승인해 주셔야 한다. 승인 확인 코드: {code}"])
        report = run_cli("view", "report", self.second, "--profile", self.profile, cwd=self.folder)
        self.assertEqual(self.asks(report.stdout), [f"- 작업 명세를 승인해 주셔야 한다. 승인 확인 코드: {code}"])

    def test_work_blocked_by_a_question_shows_the_question_without_a_code(self) -> None:
        self.second = self.write("second.md", remaining_spec(
            grade=2, work=self.SECOND, questions="| Q1 | 예 | 지운 것을 되살릴 수 있어야 하는가 | | |\n"))
        done = self.overview(self.spec_path, self.second)
        self.assertEqual(self.asks(done.stdout), [f"- {self.SECOND} Q1 (막는 질문): 지운 것을 되살릴 수 있어야 하는가"])


if __name__ == "__main__":
    unittest.main()
