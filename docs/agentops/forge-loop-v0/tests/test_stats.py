from __future__ import annotations

import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))

from forge_loop import spec as spec_module  # noqa: E402
from forge_loop import stats  # noqa: E402

WORK = "W-20260101-todo-delete"
OTHER = "W-20260102-order-total"


def make_spec(version: str = "v2") -> dict:
    return {
        "work_id": WORK,
        "meta": {"version": version},
        "tcs": [{"id": "TC-1"}, {"id": "TC-2"}, {"id": "TC-3"}],
    }


def run(rid: str, tc, outcome: str, phase: str = "after-fix", work: str = WORK, spec: str = "v2", **extra) -> dict:
    record = {"kind": "run", "id": rid, "work": work, "spec": spec, "outcome": outcome, "phase": phase}
    if tc is not None:
        record["tc"] = tc
    record.update(extra)
    return record


def finding(fid: str, work: str = WORK, **extra) -> dict:
    record = {"kind": "finding", "id": fid, "work": work, "found_at": "qa", "class": "impl"}
    record.update(extra)
    return record


class TcStatusTest(unittest.TestCase):
    def test_latest_current_run_wins(self) -> None:
        records = [run("R-1", "TC-1", "fail", phase="before-fix"), run("R-2", "TC-1", "pass")]
        self.assertEqual(
            stats.tc_status(make_spec(), records),
            {"TC-1": "pass", "TC-2": stats.NOT_RUN, "TC-3": stats.NOT_RUN},
        )

    def test_later_fail_overrides_earlier_pass(self) -> None:
        records = [run("R-1", "TC-1", "pass"), run("R-2", "TC-1", "fail", phase="regression")]
        self.assertEqual(stats.tc_status(make_spec(), records)["TC-1"], "fail")

    def test_tc_may_be_string_or_list(self) -> None:
        records = [run("R-1", ["TC-1", "TC-2"], "pass"), run("R-2", "TC-3", "flaky")]
        self.assertEqual(stats.tc_status(make_spec(), records), {"TC-1": "pass", "TC-2": "pass", "TC-3": "flaky"})

    def test_other_work_is_ignored(self) -> None:
        records = [run("R-1", "TC-1", "pass", work=OTHER)]
        self.assertEqual(stats.tc_status(make_spec(), records)["TC-1"], stats.NOT_RUN)

    def test_other_version_is_ignored(self) -> None:
        records = [run("R-1", "TC-1", "pass", spec="v1")]
        self.assertEqual(stats.tc_status(make_spec(), records)["TC-1"], stats.NOT_RUN)

    def test_old_version_does_not_override_current(self) -> None:
        records = [run("R-1", "TC-1", "fail"), run("R-2", "TC-1", "pass", spec="v1")]
        self.assertEqual(stats.tc_status(make_spec(), records)["TC-1"], "fail")

    def test_gate_and_recheck_are_not_results(self) -> None:
        records = [
            run("R-1", "TC-1", "pass", phase="gate"),
            run("R-2", "TC-2", "pass", phase="recheck"),
            run("R-3", "TC-3", "fail"),
            run("R-4", "TC-3", "pass", phase="recheck"),
        ]
        self.assertEqual(
            stats.tc_status(make_spec(), records),
            {"TC-1": stats.NOT_RUN, "TC-2": stats.NOT_RUN, "TC-3": "fail"},
        )

    def test_tc_not_in_spec_is_not_reported(self) -> None:
        self.assertNotIn("TC-9", stats.tc_status(make_spec(), [run("R-1", "TC-9", "pass")]))

    def test_no_records(self) -> None:
        self.assertEqual(set(stats.tc_status(make_spec(), []).values()), {stats.NOT_RUN})

    def test_before_fix_is_not_the_current_result(self) -> None:
        records = [
            run("R-1", "TC-1", "pass", phase="before-fix"),
            run("R-2", "TC-2", "pass"),
            run("R-3", "TC-2", "fail", phase="before-fix"),
            run("R-4", "TC-3", "fail", phase="before-fix"),
        ]
        self.assertEqual(
            stats.tc_status(make_spec(), records),
            {"TC-1": stats.NOT_RUN, "TC-2": "pass", "TC-3": stats.NOT_RUN},
        )


class FalsePassTest(unittest.TestCase):
    def test_pass_then_finding_is_candidate(self) -> None:
        records = [run("R-1", "TC-1", "pass"), run("R-2", "TC-2", "pass"), finding("F-1", **{"class": "weak-check"})]
        self.assertEqual(
            stats.false_pass_candidates(records),
            [{"work": WORK, "finding": "F-1", "class": "weak-check", "passed_runs": ["R-1", "R-2"]}],
        )

    def test_finding_with_tc_only_counts_that_tc(self) -> None:
        records = [run("R-1", "TC-1", "pass"), run("R-2", ["TC-2", "TC-3"], "pass"), finding("F-1", tc="TC-2")]
        self.assertEqual(stats.false_pass_candidates(records)[0]["passed_runs"], ["R-2"])

    def test_finding_with_tc_that_never_passed_is_not_candidate(self) -> None:
        records = [run("R-1", "TC-1", "pass"), finding("F-1", tc="TC-3")]
        self.assertEqual(stats.false_pass_candidates(records), [])

    def test_pass_after_finding_is_not_candidate(self) -> None:
        records = [finding("F-1"), run("R-1", "TC-1", "pass")]
        self.assertEqual(stats.false_pass_candidates(records), [])

    def test_fail_run_is_not_candidate(self) -> None:
        records = [run("R-1", "TC-1", "fail"), finding("F-1")]
        self.assertEqual(stats.false_pass_candidates(records), [])

    def test_other_work_pass_is_not_candidate(self) -> None:
        records = [run("R-1", "TC-1", "pass", work=OTHER), finding("F-1")]
        self.assertEqual(stats.false_pass_candidates(records), [])

    def test_gate_and_recheck_pass_are_not_candidates(self) -> None:
        records = [run("R-1", None, "pass", phase="gate"), run("R-2", "TC-1", "pass", phase="recheck"), finding("F-1")]
        self.assertEqual(stats.false_pass_candidates(records), [])

    def test_finding_without_work_is_not_candidate(self) -> None:
        records = [run("R-1", "TC-1", "pass"), {"kind": "finding", "id": "F-1", "found_at": "qa", "class": "impl"}]
        self.assertEqual(stats.false_pass_candidates(records), [])

    def test_finding_no_step_could_catch_is_not_candidate(self) -> None:
        records = [run("R-1", "TC-1", "pass"), finding("F-1", should_catch="none"), finding("F-2", should_catch="spec")]
        self.assertEqual([item["finding"] for item in stats.false_pass_candidates(records)], ["F-2"])


class EscapesTest(unittest.TestCase):
    def test_counts_by_each_axis_and_cross(self) -> None:
        records = [
            finding("F-1", should_catch="test", layer="ui"),
            finding("F-2", should_catch="test", layer="ui"),
            finding("F-3", found_at="user", **{"class": "missing-criteria"}),
            run("R-1", "TC-1", "pass"),
        ]
        result = stats.escapes(records)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["by_found_at"], {"qa": 2, "user": 1})
        self.assertEqual(result["by_should_catch"], {"test": 2, "unknown": 1})
        self.assertEqual(result["by_class"], {"impl": 2, "missing-criteria": 1})
        self.assertEqual(result["by_layer"], {"ui": 2, "unknown": 1})
        self.assertEqual(result["cross"], [
            {"found_at": "qa", "should_catch": "test", "class": "impl", "layer": "ui", "count": 2},
            {"found_at": "user", "should_catch": "unknown", "class": "missing-criteria", "layer": "unknown", "count": 1},
        ])

    def test_dup_of_is_not_counted(self) -> None:
        records = [finding("F-1"), finding("F-2", dup_of="F-1")]
        result = stats.escapes(records)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["cross"][0]["count"], 1)

    def test_no_findings(self) -> None:
        result = stats.escapes([run("R-1", "TC-1", "fail")])
        self.assertEqual(result, {"total": 0, "by_found_at": {}, "by_should_catch": {}, "by_class": {},
                                  "by_layer": {}, "cross": []})


class LessonUsageTest(unittest.TestCase):
    def test_used_and_caught(self) -> None:
        records = [
            run("R-1", "TC-1", "fail", phase="before-fix", lessons=["L-1", "L-2"]),
            run("R-2", "TC-1", "pass", phase="after-fix", lessons=["L-1"]),
            run("R-3", "TC-2", "pass", phase="before-fix", lessons=["L-2"]),
            run("R-4", "TC-2", "fail", phase="regression", lessons=["L-2"]),
        ]
        self.assertEqual(
            stats.lesson_usage(records),
            {"L-1": {"used": 2, "caught": 1}, "L-2": {"used": 3, "caught": 1}},
        )

    def test_lesson_never_attached_is_absent(self) -> None:
        records = [
            {"kind": "lesson", "id": "L-5", "from": ["F-1"], "change": "x", "status": "draft"},
            run("R-1", "TC-1", "fail", phase="before-fix"),
        ]
        self.assertEqual(stats.lesson_usage(records), {})

    def test_one_key_per_lesson_id(self) -> None:
        records = [
            {"kind": "lesson", "id": "L-1", "from": ["F-1"], "change": "x", "status": "draft"},
            {"kind": "lesson", "id": "L-1", "from": ["F-1"], "change": "x", "status": "stable"},
            run("R-1", "TC-1", "fail", phase="before-fix", lessons=["L-1", "L-1"]),
            run("R-2", "TC-1", "pass", lessons="L-1"),
        ]
        self.assertEqual(stats.lesson_usage(records), {"L-1": {"used": 2, "caught": 1}})


def lesson(lid: str, status: str = "stable", change: str | None = "list-delete") -> dict:
    record = {"kind": "lesson", "id": lid, "from": ["F-1"], "change": "삭제 뒤 건수를 다시 센다", "status": status}
    if change is not None:
        record["applies_to"] = {"change": change}
    return record


def opportunities(count: int, change: str = "list-delete", lessons=None) -> list[dict]:
    """작업 `count`개가 같은 종류의 변경을 한 번씩 실행한 기록."""
    extra = {"change": change}
    if lessons is not None:
        extra["lessons"] = lessons
    return [run(f"R-{n}", "TC-1", "pass", work=f"W-20260201-task-{n}", **extra) for n in range(1, count + 1)]


class RetireCandidatesTest(unittest.TestCase):
    def test_unused_with_enough_opportunities(self) -> None:
        self.assertEqual(stats.retire_candidates([lesson("L-1")] + opportunities(5)), ["L-1"])

    def test_not_enough_opportunities(self) -> None:
        self.assertEqual(stats.retire_candidates([lesson("L-1")] + opportunities(4)), [])

    def test_min_opportunities_argument(self) -> None:
        records = [lesson("L-1")] + opportunities(2)
        self.assertEqual(stats.retire_candidates(records, min_opportunities=2), ["L-1"])
        self.assertEqual(stats.retire_candidates(records, min_opportunities=3), [])

    def test_used_once_is_not_candidate(self) -> None:
        records = [lesson("L-1")] + opportunities(5) + [run("R-9", "TC-1", "pass", lessons=["L-1"])]
        self.assertEqual(stats.retire_candidates(records), [])

    def test_retired_is_not_candidate(self) -> None:
        self.assertEqual(stats.retire_candidates([lesson("L-1", status="retired")] + opportunities(5)), [])

    def test_without_applies_to_is_not_candidate(self) -> None:
        self.assertEqual(stats.retire_candidates([lesson("L-1", change=None)] + opportunities(5)), [])

    def test_runs_with_other_change_are_not_opportunities(self) -> None:
        self.assertEqual(stats.retire_candidates([lesson("L-1")] + opportunities(5, change="order-total")), [])

    def test_last_line_retired_removes_candidate(self) -> None:
        records = [lesson("L-1", status="draft")] + opportunities(5) + [lesson("L-1", status="retired")]
        self.assertEqual(stats.retire_candidates(records), [])

    def test_last_line_draft_keeps_candidate_once(self) -> None:
        records = [lesson("L-1", status="retired"), lesson("L-1", status="stable")] + opportunities(5)
        records.append(lesson("L-1", status="draft"))
        self.assertEqual(stats.retire_candidates(records), ["L-1"])

    def test_runs_before_the_lesson_are_not_opportunities(self) -> None:
        self.assertEqual(stats.retire_candidates(opportunities(5) + [lesson("L-1")]), [])
        records = opportunities(5) + [lesson("L-1")] + opportunities(4)
        self.assertEqual(stats.retire_candidates(records), [])
        self.assertEqual(stats.retire_candidates(opportunities(3) + [lesson("L-1")] + opportunities(5)), ["L-1"])

    def test_opportunities_are_counted_from_the_first_line_of_the_lesson(self) -> None:
        records = [lesson("L-1", status="draft")] + opportunities(5) + [lesson("L-1", status="stable")]
        self.assertEqual(stats.retire_candidates(records), ["L-1"])

    def test_one_work_is_one_opportunity(self) -> None:
        same_work = [
            run(f"R-{n}", f"TC-{n % 3 + 1}", "pass" if n % 2 else "fail", change="list-delete") for n in range(1, 9)
        ]
        self.assertEqual(stats.retire_candidates([lesson("L-1")] + same_work), [])
        self.assertEqual(stats.retire_candidates([lesson("L-1")] + same_work, min_opportunities=1), ["L-1"])
        self.assertEqual(stats.retire_candidates([lesson("L-1")] + same_work + opportunities(4)), ["L-1"])


def full_spec(direct: bool = False) -> dict:
    """실제 명세 검사에서 `ready`가 나오는 명세. `direct`면 직접 확인하는 TC-2가 더 있다."""
    spec = {
        "work_id": WORK,
        "path": "specs/todo-delete.md",
        "meta": {"goal": "할 일을 지우면 목록과 건수가 바로 바뀐다", "source": "docs/requirements.md",
                 "input": "결함", "grade": 1, "grade_reason": "동작이 바뀌지만 새 흐름 없음",
                 "lane": "목표", "engine": "goal", "version": "v2",
                 "approved_by": "검토자A", "approved_at": "2026-01-01"},
        "acs": [
            {"id": "AC-1", "original": "지우면 목록에서 사라진다", "check": "삭제 뒤 목록에 그 항목이 없다",
             "basis": "docs/requirements.md#L10", "judge": "machine"},
            {"id": "AC-2", "original": "지울 때 어색하지 않다", "check": "삭제 움직임이 자연스럽다",
             "basis": "", "judge": "human"},
        ],
        "tcs": [
            {"id": "TC-1", "covers": ["AC-1"], "text": "항목 1개 삭제 → 목록 길이 0", "type": "변경 뒤 갱신",
             "kind": "unit", "run": "node --test", "when": ["impl", "pr"], "row": "new", "domain": "ui"},
        ],
        "questions": [], "constraints": [], "unverified": [], "phases": [], "errors": [], "warnings": [],
    }
    if direct:
        spec["tcs"].append(direct_tc("TC-2", "삭제 움직임을 눈으로 본다"))
    return spec


def direct_tc(tc_id: str, text: str = "눈으로 본다") -> dict:
    return {"id": tc_id, "covers": ["AC-2"], "text": text, "type": "보기", "kind": "human", "run": "", "when": [],
            "row": "new", "domain": "ui"}


def tool_tc(tc_id: str, row: str = "new", kind: str = "unit") -> dict:
    return {"id": tc_id, "covers": ["AC-1"], "text": f"{tc_id}의 내용", "type": "변경 뒤 갱신", "kind": kind,
            "run": "node --test", "when": ["pr"], "row": row, "domain": "ui"}


GATE_PASS = run("R-1", None, "pass", phase="gate")
TOOL_PASS = run("R-2", "TC-1", "pass", evidence="out/tc-1.log", by="tool")


def sealed(spec: dict, *runs: dict) -> list[dict]:
    """도구가 남기는 기록처럼, 그 명세 내용의 봉인값을 붙인다."""
    seal = spec_module.fingerprint(spec)
    return [dict(item, seal=seal) for item in runs]


def changed_spec() -> dict:
    """버전은 그대로 두고 TC 내용만 바꾼 뒤 새 봉인으로 다시 승인받은 명세."""
    spec = full_spec()
    spec["tcs"][0]["text"] = "항목 3개 중 1개 삭제 → 목록 길이 2"
    spec["meta"]["approved_seal"] = spec_module.fingerprint(spec)
    return spec


class SealedRunsTest(unittest.TestCase):
    def test_same_version_with_changed_content_does_not_inherit_old_runs(self) -> None:
        original = full_spec()
        records = sealed(original, GATE_PASS, TOOL_PASS)
        self.assertTrue(stats.readiness(original, records)["done"], "내용이 그대로면 봉인이 맞아 현재 기준이다")

        spec = changed_spec()
        self.assertEqual(spec["meta"]["version"], original["meta"]["version"])
        self.assertNotEqual(spec_module.fingerprint(spec), spec_module.fingerprint(original))
        current, stale = stats.partition_runs(spec, records)
        self.assertEqual(current, [])
        self.assertEqual([item["id"] for item in stale], ["R-1", "R-2"])
        self.assertEqual(stats.latest_results(spec, records), {})
        self.assertEqual(stats.tc_status(spec, records), {"TC-1": stats.NOT_RUN})
        result = stats.readiness(spec, records)
        self.assertEqual(result["spec_status"], "ready")
        self.assertFalse(result["done"])
        self.assertEqual(result["gate"], "none")
        self.assertEqual(result["tc"], {"pass": 0, "total": 1})
        self.assertEqual(result["not_passed"], ["TC-1"])

    def test_runs_sealed_with_the_current_content_count(self) -> None:
        spec = changed_spec()
        old = sealed(full_spec(), GATE_PASS, TOOL_PASS)
        new = sealed(spec, run("R-3", None, "pass", phase="gate"),
                     run("R-4", "TC-1", "pass", evidence="out/tc-1.log", by="tool"))
        current, stale = stats.partition_runs(spec, old + new)
        self.assertEqual([item["id"] for item in current], ["R-3", "R-4"])
        self.assertEqual([item["id"] for item in stale], ["R-1", "R-2"])
        self.assertTrue(stats.readiness(spec, old + new)["done"])

    def test_old_sealed_result_does_not_override_or_reopen_current_ones(self) -> None:
        spec = changed_spec()
        old = sealed(full_spec(), run("R-1", None, "fail", phase="gate"), run("R-2", "TC-1", "fail"),
                     run("R-3", "TC-1", "fail", phase="recheck"))
        new = sealed(spec, run("R-4", None, "pass", phase="gate"),
                     run("R-5", "TC-1", "pass", evidence="out/tc-1.log", by="tool"))
        for records in (old + new, new + old):
            result = stats.readiness(spec, records)
            self.assertTrue(result["done"])
            self.assertEqual(result["recheck_open"], [])

    def test_run_without_seal_is_judged_by_version_only(self) -> None:
        spec = changed_spec()
        for extra in ({}, {"seal": ""}, {"seal": None}, {"seal": "  "}):
            with self.subTest(extra=extra):
                records = [dict(GATE_PASS, **extra), dict(TOOL_PASS, **extra)]
                current, stale = stats.partition_runs(spec, records)
                self.assertEqual(len(current), 2)
                self.assertEqual(stale, [])
                self.assertTrue(stats.readiness(spec, records)["done"])
        old_version = [run("R-9", "TC-1", "pass", spec="v1")]
        self.assertEqual(stats.partition_runs(spec, old_version), ([], old_version))

    def test_matching_seal_does_not_rescue_another_version_or_work(self) -> None:
        spec = full_spec()
        records = sealed(spec, run("R-1", "TC-1", "pass", spec="v1"), run("R-2", "TC-1", "pass", work=OTHER),
                         run("R-3", "TC-1", "fail"))
        current, stale = stats.partition_runs(spec, records)
        self.assertEqual([item["id"] for item in current], ["R-3"])
        self.assertEqual([item["id"] for item in stale], ["R-1"])
        self.assertEqual(stats.tc_status(spec, records)["TC-1"], "fail")

    def test_inputs_are_not_modified(self) -> None:
        spec, records = changed_spec(), sealed(full_spec(), GATE_PASS, TOOL_PASS)
        before = copy.deepcopy((spec, records))
        stats.partition_runs(spec, records)
        self.assertEqual((spec, records), before)


class GateFilesTest(unittest.TestCase):
    FILES = {"test/todo.test.js": "0123456789abcdef", "test/count.test.js": "fedcba9876543210"}

    def gate(self, rid: str, outcome: str = "pass", **extra) -> dict:
        return run(rid, None, outcome, phase="gate", **extra)

    def test_files_of_the_latest_current_gate(self) -> None:
        first = self.gate("R-1", files={"test/old.test.js": "aaaaaaaaaaaaaaaa"})
        self.assertEqual(stats.gate_files(full_spec(), [first, TOOL_PASS, self.gate("R-3", files=self.FILES)]),
                         self.FILES)
        failed = self.gate("R-4", "fail", files={"test/todo.test.js": "bbbbbbbbbbbbbbbb"})
        self.assertEqual(stats.gate_files(full_spec(), [self.gate("R-3", files=self.FILES), failed]),
                         {"test/todo.test.js": "bbbbbbbbbbbbbbbb"}, "실패한 검사라도 가장 최근 것이다")

    def test_no_gate_or_no_files_is_empty(self) -> None:
        with_files = self.gate("R-1", files=self.FILES)
        cases = {
            "기록 없음": [],
            "검사 기록 없음": [dict(TOOL_PASS, files=self.FILES)],
            "files 칸 없음": [GATE_PASS],
            "가장 최근 검사에 files가 없으면 앞의 것을 대신 쓰지 않는다": [with_files, self.gate("R-3")],
            "files가 객체가 아님": [self.gate("R-1", files=["test/todo.test.js"])],
        }
        for why, records in cases.items():
            with self.subTest(why=why):
                self.assertEqual(stats.gate_files(full_spec(), records), {})

    def test_gate_of_other_work_version_or_content_is_ignored(self) -> None:
        mine = self.gate("R-1", files=self.FILES)
        others = [
            self.gate("R-2", files={"x.test.js": "1" * 16}, work=OTHER),
            self.gate("R-3", files={"y.test.js": "2" * 16}, spec="v1"),
        ]
        self.assertEqual(stats.gate_files(full_spec(), [mine] + others), self.FILES)
        self.assertEqual(stats.gate_files(full_spec(), others), {})
        old = sealed(full_spec(), mine)
        self.assertEqual(stats.gate_files(full_spec(), old), self.FILES)
        self.assertEqual(stats.gate_files(changed_spec(), old), {}, "내용이 바뀌기 전의 검사는 지금 기준의 검사가 아니다")

    def test_result_is_a_copy(self) -> None:
        records = [self.gate("R-1", files=dict(self.FILES))]
        stats.gate_files(full_spec(), records)["test/todo.test.js"] = "바꿈"
        self.assertEqual(records[0]["files"], self.FILES)


class ReadinessTest(unittest.TestCase):
    def test_done_when_everything_is_on_record(self) -> None:
        self.assertEqual(stats.readiness(full_spec(), [GATE_PASS, TOOL_PASS]), {
            "done": True, "spec_status": "ready", "gate": "pass", "tc": {"pass": 1, "total": 1},
            "not_passed": [], "recheck_open": [], "recheck_state": {}, "manual_pass": [], "off_plan_pass": [],
            "pending_post_deploy": [], "allowed": [],
            "direct": {"checked": {}, "failed": [], "blocked": [], "missing": []},
            "review": {"required": False, "state": "none", "id": None, "rounds": 0},
            "evidence_lost": {"direct": [], "review": False},
            "proof": {"TC-1": "none"}, "unproven": ["TC-1"], "baseline": None, "criteria_changes": [],
            "changed_tests": [], "reasons": [],
        })

    def test_no_records_is_not_done(self) -> None:
        result = stats.readiness(full_spec(direct=True), [])
        self.assertFalse(result["done"])
        self.assertEqual(result["gate"], "none")
        self.assertEqual(result["not_passed"], ["TC-1"], "직접 확인하는 TC는 넣지 않는다")
        self.assertEqual(result["reasons"],
                         ["실행 전 검사 기록이 없다", "통과하지 않은 TC: TC-1", "직접 확인이 남은 TC: TC-2"])

    def test_open_recheck_after_pass_is_not_done(self) -> None:
        for outcome in ("error", "fail", "blocked", "flaky"):
            with self.subTest(outcome=outcome):
                records = [GATE_PASS, TOOL_PASS, run("R-3", "TC-1", outcome, phase="recheck")]
                result = stats.readiness(full_spec(), records)
                self.assertFalse(result["done"])
                self.assertEqual(result["recheck_open"], ["TC-1"])
                self.assertEqual(result["tc"], {"pass": 1, "total": 1})
                self.assertEqual(len(result["reasons"]), 1)
                self.assertIn("TC-1", result["reasons"][0])

    def test_later_recheck_pass_closes_it(self) -> None:
        records = [GATE_PASS, TOOL_PASS, run("R-3", "TC-1", "error", phase="recheck"),
                   run("R-4", "TC-1", "pass", phase="recheck", evidence="out/recheck.json")]
        result = stats.readiness(full_spec(), records)
        self.assertEqual(result["recheck_open"], [])
        self.assertTrue(result["done"])

    def test_blocked_or_flaky_recheck_does_not_close_a_failed_one(self) -> None:
        for cover in ("blocked", "flaky", "error"):
            with self.subTest(cover=cover):
                records = [GATE_PASS, TOOL_PASS, run("R-3", "TC-1", "fail", phase="recheck"),
                           run("R-4", "TC-1", cover, phase="recheck")]
                result = stats.readiness(full_spec(), records)
                self.assertEqual(result["recheck_open"], ["TC-1"])
                self.assertFalse(result["done"])
                self.assertEqual(result["reasons"], ["재확인이 끝나지 않은 TC: TC-1"])
                closed = records + [run("R-5", "TC-1", "pass", phase="recheck", evidence="out/recheck.json")]
                result = stats.readiness(full_spec(), closed)
                self.assertEqual(result["recheck_open"], [])
                self.assertTrue(result["done"], "통과만 미결을 닫는다")

    def test_tc_without_recheck_is_not_open(self) -> None:
        records = [GATE_PASS, TOOL_PASS, run("R-3", "TC-9", "blocked", phase="recheck")]
        result = stats.readiness(full_spec(), records)
        self.assertEqual(result["recheck_open"], ["TC-9"], "명세에 없는 TC의 미결도 숨기지 않는다")
        self.assertEqual(stats.readiness(full_spec(), [GATE_PASS, TOOL_PASS])["recheck_open"], [])

    def test_recheck_of_other_work_or_version_is_not_counted(self) -> None:
        records = [GATE_PASS, TOOL_PASS, run("R-3", "TC-1", "fail", phase="recheck", work=OTHER),
                   run("R-4", "TC-1", "fail", phase="recheck", spec="v1")]
        self.assertTrue(stats.readiness(full_spec(), records)["done"])

    def test_unapproved_spec_is_not_done(self) -> None:
        spec = full_spec()
        spec["meta"]["approved_by"] = ""
        result = stats.readiness(spec, [GATE_PASS, TOOL_PASS])
        self.assertFalse(result["done"])
        self.assertEqual(result["spec_status"], spec_module.lint_spec(copy.deepcopy(spec))["status"])
        self.assertNotEqual(result["spec_status"], "ready")
        self.assertEqual(len(result["reasons"]), 1)
        self.assertIn(result["spec_status"], result["reasons"][0])

    def test_gate_fail_is_not_done(self) -> None:
        records = [GATE_PASS, TOOL_PASS, run("R-3", None, "fail", phase="gate", codes=["G002"])]
        result = stats.readiness(full_spec(), records)
        self.assertFalse(result["done"])
        self.assertEqual(result["gate"], "fail")
        self.assertEqual(len(result["reasons"]), 1)

    def test_latest_gate_of_current_version_wins(self) -> None:
        failed = run("R-3", None, "fail", phase="gate")
        self.assertEqual(stats.readiness(full_spec(), [failed, TOOL_PASS, GATE_PASS])["gate"], "pass")
        old = [run("R-4", None, "pass", phase="gate", spec="v1"), run("R-5", None, "pass", phase="gate", work=OTHER)]
        self.assertEqual(stats.readiness(full_spec(), old + [TOOL_PASS])["gate"], "none")
        self.assertEqual(stats.readiness(full_spec(), [failed] + old + [TOOL_PASS])["gate"], "fail")

    def test_gate_outcome_other_than_pass_reads_as_fail(self) -> None:
        records = [run("R-1", None, "error", phase="gate"), TOOL_PASS]
        self.assertEqual(stats.readiness(full_spec(), records)["gate"], "fail")

    def test_manual_pass_is_listed(self) -> None:
        for extra in ({}, {"by": "manual"}):
            with self.subTest(extra=extra):
                records = [GATE_PASS, run("R-2", "TC-1", "pass", evidence="눈으로 봤다", **extra)]
                result = stats.readiness(full_spec(), records)
                self.assertEqual(result["manual_pass"], ["TC-1"])
        records = [GATE_PASS, run("R-2", "TC-1", "pass", evidence="눈으로 봤다", by="manual"), TOOL_PASS]
        self.assertEqual(stats.readiness(full_spec(), records)["manual_pass"], [], "현재 결과를 정한 기록만 본다")
        records = [GATE_PASS, run("R-2", "TC-1", "fail", by="manual")]
        self.assertEqual(stats.readiness(full_spec(), records)["manual_pass"], [], "통과가 아니면 넣지 않는다")

    def test_pending_post_deploy(self) -> None:
        spec = full_spec()
        spec["tcs"][0]["when"] = ["pr", "post-deploy"]
        result = stats.readiness(spec, [GATE_PASS, TOOL_PASS])
        self.assertFalse(result["done"])
        self.assertEqual(result["pending_post_deploy"], ["TC-1"])
        old = run("R-3", "TC-1", "pass", phase="post-deploy", spec="v1", evidence="out/prod.log", by="tool")
        self.assertEqual(stats.readiness(spec, [GATE_PASS, TOOL_PASS, old])["pending_post_deploy"], ["TC-1"])
        after = run("R-4", "TC-1", "pass", phase="post-deploy", evidence="out/prod.log", by="tool")
        result = stats.readiness(spec, [GATE_PASS, TOOL_PASS, after])
        self.assertEqual(result["pending_post_deploy"], [])
        self.assertTrue(result["done"])
        failed = run("R-5", "TC-1", "fail", phase="post-deploy")
        result = stats.readiness(spec, [GATE_PASS, TOOL_PASS, after, failed])
        self.assertEqual(result["pending_post_deploy"], ["TC-1"])
        self.assertEqual(result["not_passed"], ["TC-1"])

    def test_allowed_comes_from_the_latest_gate_record(self) -> None:
        note = {"where": "test/todo.test.js:12", "pattern": "fixed-wait", "reason": "움직임이 끝나기를 기다린다"}
        first = run("R-1", None, "pass", phase="gate", allowed=[note])
        result = stats.readiness(full_spec(), [first, TOOL_PASS])
        self.assertEqual(result["allowed"], [note])
        self.assertTrue(result["done"], "허용한 것은 사람이 볼 것이지 끝내지 못하는 이유는 아니다")
        later = run("R-3", None, "pass", phase="gate", allowed=[])
        self.assertEqual(stats.readiness(full_spec(), [first, TOOL_PASS, later])["allowed"], [])

    def test_before_fix_pass_does_not_make_it_done(self) -> None:
        records = [GATE_PASS, run("R-2", "TC-1", "pass", phase="before-fix", evidence="out/tc-1.log", by="tool")]
        result = stats.readiness(full_spec(), records)
        self.assertFalse(result["done"])
        self.assertEqual(result["not_passed"], ["TC-1"])

    def test_require_seal_is_passed_to_lint(self) -> None:
        lint = mock.Mock(return_value={"status": "draft", "errors": [], "warnings": []})
        with mock.patch.object(spec_module, "lint_spec", lint):
            spec = full_spec()
            result = stats.readiness(spec, [GATE_PASS, TOOL_PASS], require_seal=True)
            lint.assert_called_once_with(spec, require_seal=True, approval_from_grade=0)
            self.assertEqual(result["spec_status"], "draft")
            self.assertFalse(result["done"])
            stats.readiness(spec, [GATE_PASS, TOOL_PASS])
            lint.assert_called_with(spec, require_seal=False, approval_from_grade=0)
            stats.readiness(spec, [GATE_PASS, TOOL_PASS], approval_from_grade=2)
            lint.assert_called_with(spec, require_seal=False, approval_from_grade=2)

    def test_changed_tests_make_a_passed_gate_stale(self) -> None:
        records = [GATE_PASS, TOOL_PASS]
        self.assertTrue(stats.readiness(full_spec(), records)["done"])
        result = stats.readiness(full_spec(), records, changed_tests=["test/todo.test.js"])
        self.assertFalse(result["done"])
        self.assertEqual(result["gate"], "stale")
        self.assertEqual(result["changed_tests"], ["test/todo.test.js"])
        self.assertEqual(result["reasons"], ["실행 전 검사 뒤에 테스트 파일이 바뀌었다: test/todo.test.js. 다시 검사한다"])
        self.assertEqual(result["tc"], {"pass": 1, "total": 1}, "TC 결과는 그대로 센다")
        self.assertEqual(result["not_passed"], [])

        several = stats.readiness(full_spec(), records, False, ("test/b.test.js", "test/a.test.js"))
        self.assertEqual(several["changed_tests"], ["test/b.test.js", "test/a.test.js"], "받은 순서 그대로 싣는다")
        self.assertIn("test/b.test.js, test/a.test.js. 다시 검사한다", several["reasons"][0])

    def test_without_changed_tests_the_gate_is_as_recorded(self) -> None:
        records = [GATE_PASS, TOOL_PASS]
        for call in (
            lambda: stats.readiness(full_spec(), records),
            lambda: stats.readiness(full_spec(), records, False),
            lambda: stats.readiness(full_spec(), records, require_seal=False, changed_tests=()),
            lambda: stats.readiness(full_spec(), records, changed_tests=[]),
        ):
            result = call()
            self.assertEqual(result["gate"], "pass")
            self.assertEqual(result["changed_tests"], [])
            self.assertTrue(result["done"])

    def test_changed_tests_do_not_soften_a_failed_or_missing_gate(self) -> None:
        changed = ["test/todo.test.js"]
        failed = stats.readiness(full_spec(), [run("R-1", None, "fail", phase="gate"), TOOL_PASS], changed_tests=changed)
        self.assertEqual(failed["gate"], "fail")
        self.assertEqual(failed["reasons"], ["가장 최근 실행 전 검사가 실패했다"])
        self.assertEqual(failed["changed_tests"], changed)
        missing = stats.readiness(full_spec(), [TOOL_PASS], changed_tests=changed)
        self.assertEqual(missing["gate"], "none")
        self.assertEqual(missing["reasons"], ["실행 전 검사 기록이 없다"])
        self.assertEqual(missing["changed_tests"], changed)

    def test_stale_gate_is_cleared_by_checking_again(self) -> None:
        # 다시 검사해 통과하면 부르는 쪽의 대조 결과가 비고, 그때 비로소 통과로 읽는다.
        records = [GATE_PASS, TOOL_PASS, run("R-3", None, "pass", phase="gate")]
        self.assertTrue(stats.readiness(full_spec(), records, changed_tests=[])["done"])
        self.assertEqual(stats.readiness(full_spec(), records, changed_tests=["test/todo.test.js"])["gate"], "stale")

    def test_off_plan_pass_is_listed_but_does_not_block(self) -> None:
        off_plan = dict(TOOL_PASS, cmd="true", cmd_matches_spec=False)
        result = stats.readiness(full_spec(), [GATE_PASS, off_plan])
        self.assertEqual(result["off_plan_pass"], ["TC-1"])
        self.assertTrue(result["done"], "사람이 볼 것이지 끝내지 못하는 이유는 아니다")
        self.assertEqual(result["reasons"], [])

    def test_off_plan_pass_needs_an_explicit_false_on_the_current_pass(self) -> None:
        cases = {
            "칸이 없다": [TOOL_PASS],
            "명세의 명령으로 돌렸다": [dict(TOOL_PASS, cmd="node --test", cmd_matches_spec=True)],
            "뒤에 명세의 명령으로 다시 통과했다": [
                dict(TOOL_PASS, cmd="true", cmd_matches_spec=False),
                run("R-3", "TC-1", "pass", evidence="out/tc-1.log", by="tool", cmd="node --test",
                    cmd_matches_spec=True),
            ],
            "통과가 아니다": [run("R-2", "TC-1", "fail", by="tool", cmd="false", cmd_matches_spec=False)],
            "현재 결과를 정하지 않는 기록이다": [
                TOOL_PASS,
                run("R-3", "TC-1", "pass", phase="recheck", evidence="out/r.json", cmd_matches_spec=False),
                run("R-4", "TC-1", "pass", phase="before-fix", evidence="out/b.log", cmd_matches_spec=False),
            ],
            "이전 기준의 기록이다": [TOOL_PASS, run("R-3", "TC-1", "pass", spec="v1", cmd_matches_spec=False)],
        }
        for why, records in cases.items():
            with self.subTest(why=why):
                self.assertEqual(stats.readiness(full_spec(), [GATE_PASS] + records)["off_plan_pass"], [])
        later = [GATE_PASS, TOOL_PASS, run("R-3", "TC-1", "pass", evidence="out/x.log", by="tool", cmd="true",
                                           cmd_matches_spec=False)]
        self.assertEqual(stats.readiness(full_spec(), later)["off_plan_pass"], ["TC-1"], "가장 최근 통과를 본다")

    def test_inputs_are_not_modified(self) -> None:
        note = {"where": "a:1", "pattern": "fixed-wait", "reason": "x"}
        spec, records = full_spec(), [run("R-1", None, "pass", phase="gate", allowed=[note]), dict(TOOL_PASS)]
        before = copy.deepcopy((spec, records))
        changed = ["test/todo.test.js"]
        result = stats.readiness(spec, records, changed_tests=changed)
        result["allowed"][0]["reason"] = "바꿈"
        result["changed_tests"].append("바꿈")
        self.assertEqual((spec, records), before)
        self.assertEqual(changed, ["test/todo.test.js"])


DIRECT_PASS = run("R-20", "TC-2", "pass", evidence="out/tc-2.png", by="agent")


class DirectCheckTest(unittest.TestCase):
    def test_agent_pass_with_everything_else_is_done(self) -> None:
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, DIRECT_PASS])
        self.assertEqual(result["direct"], {"checked": {"TC-2": "agent"}, "failed": [], "blocked": [], "missing": []})
        self.assertTrue(result["done"])
        self.assertEqual(result["reasons"], [])

    def test_missing_direct_check_is_not_done(self) -> None:
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS])
        self.assertEqual(result["direct"], {"checked": {}, "failed": [], "blocked": [], "missing": ["TC-2"]})
        self.assertFalse(result["done"])
        self.assertEqual(result["reasons"], ["직접 확인이 남은 TC: TC-2"])
        self.assertEqual(result["not_passed"], [], "직접 확인은 통과하지 않은 TC와 따로 센다")

    def test_every_state_is_sorted_and_explained(self) -> None:
        spec = full_spec(direct=True)
        spec["tcs"] += [direct_tc(f"TC-{number}") for number in range(3, 10)]
        records = [
            GATE_PASS, TOOL_PASS, DIRECT_PASS,
            run("R-21", "TC-3", "pass", evidence="눈으로 봤다", by="manual"),
            run("R-22", "TC-4", "pass", evidence="눈으로 봤다"),
            run("R-23", "TC-5", "fail", by="agent", evidence="out/tc-5.png"),
            run("R-24", "TC-6", "blocked", by="agent", note="화면을 띄울 수 없었다"),
            run("R-25", "TC-7", "flaky", by="agent"),
            run("R-26", "TC-8", "error", by="agent"),
        ]
        result = stats.readiness(spec, records)
        self.assertEqual(result["direct"], {
            "checked": {"TC-2": "agent", "TC-3": "manual", "TC-4": "manual"},
            "failed": ["TC-5"], "blocked": ["TC-6", "TC-7", "TC-8"], "missing": ["TC-9"],
        })
        self.assertFalse(result["done"])
        self.assertEqual(result["reasons"], [
            "직접 확인에서 실패한 TC: TC-5", "직접 확인을 하지 못한 TC: TC-6, TC-7, TC-8", "직접 확인이 남은 TC: TC-9",
        ])

    def test_each_unfinished_state_alone_blocks_done(self) -> None:
        for outcome, key in (("fail", "failed"), ("blocked", "blocked")):
            with self.subTest(outcome=outcome):
                records = [GATE_PASS, TOOL_PASS, run("R-20", "TC-2", outcome, by="agent")]
                result = stats.readiness(full_spec(direct=True), records)
                self.assertEqual(result["direct"][key], ["TC-2"])
                self.assertFalse(result["done"])
                self.assertEqual(len(result["reasons"]), 1)

    def test_only_a_current_result_record_counts(self) -> None:
        cases = {
            "고치기 전의 기록": dict(DIRECT_PASS, phase="before-fix"),
            "재확인 기록": dict(DIRECT_PASS, phase="recheck"),
            "이전 버전의 기록": dict(DIRECT_PASS, spec="v1"),
            "다른 작업의 기록": dict(DIRECT_PASS, work=OTHER),
        }
        for why, record in cases.items():
            with self.subTest(why=why):
                result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, record])
                self.assertEqual(result["direct"]["missing"], ["TC-2"])
                self.assertFalse(result["done"])

    def test_latest_record_decides(self) -> None:
        blocked = run("R-21", "TC-2", "blocked", by="agent", note="다시 보니 화면이 안 뜬다")
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, DIRECT_PASS, blocked])
        self.assertEqual(result["direct"], {"checked": {}, "failed": [], "blocked": ["TC-2"], "missing": []})
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, blocked, DIRECT_PASS])
        self.assertEqual(result["direct"]["checked"], {"TC-2": "agent"})
        self.assertTrue(result["done"])

    def test_direct_tc_is_not_a_manual_pass(self) -> None:
        by_hand = run("R-20", "TC-2", "pass", evidence="눈으로 봤다", by="manual")
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, by_hand])
        self.assertEqual(result["manual_pass"], [])
        self.assertEqual(result["direct"]["checked"], {"TC-2": "manual"})
        hand_run = run("R-2", "TC-1", "pass", evidence="눈으로 봤다", by="manual")
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, hand_run, by_hand])
        self.assertEqual(result["manual_pass"], ["TC-1"], "도구가 돌리는 TC의 손 기록은 여전히 드러낸다")

    def test_spec_without_direct_tc_has_nothing_to_check(self) -> None:
        result = stats.readiness(full_spec(), [GATE_PASS, TOOL_PASS])
        self.assertEqual(result["direct"], {"checked": {}, "failed": [], "blocked": [], "missing": []})
        self.assertTrue(result["done"])

    def test_a_command_run_by_the_tool_is_not_a_direct_check(self) -> None:
        by_tool = run("R-20", "TC-2", "pass", evidence="out/true.log", by="tool", cmd="/usr/bin/true")
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, by_tool])
        self.assertEqual(result["direct"], {"checked": {}, "failed": [], "blocked": [], "missing": ["TC-2"]})
        self.assertFalse(result["done"])
        self.assertEqual(result["reasons"], ["직접 확인이 남은 TC: TC-2"])
        self.assertEqual(stats.tc_status(full_spec(direct=True), [by_tool])["TC-2"], stats.NOT_RUN)
        after_check = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, DIRECT_PASS, by_tool])
        self.assertEqual(after_check["direct"]["checked"], {"TC-2": "agent"},
                         "도구가 돌린 기록은 앞서 남긴 직접 확인을 덮지도 못한다")
        failed_by_tool = run("R-21", "TC-2", "fail", by="tool", cmd="/usr/bin/false")
        result = stats.readiness(full_spec(direct=True), [GATE_PASS, TOOL_PASS, failed_by_tool])
        self.assertEqual(result["direct"]["missing"], ["TC-2"])

    def test_direct_check_whose_evidence_is_gone_or_changed_does_not_count(self) -> None:
        spec = full_spec(direct=True)
        records = [GATE_PASS, TOOL_PASS, DIRECT_PASS]
        self.assertTrue(stats.readiness(spec, records, bad_evidence=[])["done"])
        result = stats.readiness(spec, records, bad_evidence=["R-20"])
        self.assertFalse(result["done"])
        self.assertEqual(result["direct"], {"checked": {}, "failed": [], "blocked": [], "missing": ["TC-2"]})
        self.assertEqual(result["reasons"], ["직접 확인의 증거 파일이 없어졌거나 바뀌었다: TC-2"])
        self.assertEqual(result["evidence_lost"], {"direct": ["TC-2"], "review": False})
        other = stats.readiness(spec, records, bad_evidence=["R-2", "R-99"])
        self.assertTrue(other["done"], "직접 확인의 가장 최근 기록이 아닌 번호는 아무것도 바꾸지 않는다")
        again = run("R-21", "TC-2", "pass", evidence="out/tc-2-again.png", by="agent")
        self.assertTrue(stats.readiness(spec, records + [again], bad_evidence=["R-20"])["done"],
                        "다시 확인해 새 증거를 남기면 끝난다")

    def test_records_whose_evidence_must_still_be_there(self) -> None:
        spec = full_spec(direct=True)
        spec["tcs"].append(direct_tc("TC-3"))
        by_hand = run("R-21", "TC-3", "pass", evidence="눈으로 봤다", by="manual")
        blocked = review("V-1", spec, "blocked")
        passed = review("V-2", spec)
        bound = stats.evidence_bound_records(spec, [GATE_PASS, TOOL_PASS, DIRECT_PASS, by_hand, blocked, passed])
        self.assertEqual([record["id"] for record in bound], ["R-20", "V-2"],
                         "도구가 돌린 TC의 기록, 손으로 적은 기록, 앞선 평가는 들지 않는다")
        later_blocked = run("R-22", "TC-2", "blocked", by="agent", note="화면이 안 뜬다")
        bound = stats.evidence_bound_records(spec, [DIRECT_PASS, later_blocked, passed, review("V-3", spec, "blocked")])
        self.assertEqual(bound, [], "가장 최근 기록이 「하지 못함」이면 볼 증거가 없다")


class ProofTest(unittest.TestCase):
    # 도구가 남기는 증명 기록은 그때 본 테스트 파일의 해시를 함께 적는다(실행 전 검사 기록과 같은 꼴).
    FILES = {"test/todo.test.js": "0123456789abcdef"}
    GATE = run("R-1", None, "pass", phase="gate", files=FILES)
    BEFORE_FAIL = run("R-10", "TC-1", "fail", phase="before-fix", by="tool", files=FILES)
    RECHECK_PASS = run("R-11", "TC-1", "pass", phase="recheck", by="tool", evidence="out/recheck.json", files=FILES)

    def proof(self, *records: dict, spec: dict | None = None, gate: dict | None = None) -> dict:
        return stats.readiness(spec or full_spec(), [gate or self.GATE] + list(records))

    def test_before_fix_failure_counts_only_for_the_test_file_it_was_seen_with(self) -> None:
        rewritten = dict(self.GATE, id="R-30", files={"test/todo.test.js": "f" * 16})
        cases = {
            "그 뒤에 테스트 파일 내용이 바뀜": [self.BEFORE_FAIL, rewritten, TOOL_PASS],
            "어느 파일을 봤는지 적히지 않음": [run("R-10", "TC-1", "fail", phase="before-fix", by="tool"), TOOL_PASS],
            "빈 파일 목록": [dict(self.BEFORE_FAIL, files={}), TOOL_PASS],
            "파일 칸이 객체가 아님": [dict(self.BEFORE_FAIL, files=["test/todo.test.js"]), TOOL_PASS],
            "지금 검사한 파일에 없는 파일": [dict(self.BEFORE_FAIL, files={"test/gone.test.js": "0123456789abcdef"}),
                                  TOOL_PASS],
            "한 파일이라도 해시가 다름": [dict(self.BEFORE_FAIL, files=dict(self.FILES, **{"test/b.test.js": "1" * 16})),
                                 dict(self.GATE, id="R-31", files=dict(self.FILES, **{"test/b.test.js": "2" * 16})),
                                 TOOL_PASS],
        }
        for why, records in cases.items():
            with self.subTest(why=why):
                result = self.proof(*records)
                self.assertEqual(result["proof"], {"TC-1": "none"})
                self.assertEqual(result["unproven"], ["TC-1"])
        same = self.proof(self.BEFORE_FAIL, dict(self.GATE, id="R-30"), TOOL_PASS)
        self.assertEqual(same["proof"], {"TC-1": "fail-to-pass"}, "다시 검사해도 파일이 그대로면 증명도 그대로다")
        stale = stats.readiness(full_spec(), [self.GATE, self.BEFORE_FAIL, TOOL_PASS],
                                changed_tests=["test/todo.test.js"])
        self.assertEqual(stale["proof"], {"TC-1": "none"}, "검사 뒤에 바뀐 것으로 알려진 파일의 증명도 세지 않는다")

    def test_recheck_pass_counts_only_for_the_test_file_it_was_run_on(self) -> None:
        rewritten = dict(self.GATE, id="R-30", files={"test/todo.test.js": "f" * 16})
        cases = {
            "그 뒤에 테스트 파일 내용이 바뀜": [TOOL_PASS, self.RECHECK_PASS, rewritten],
            "어느 파일을 봤는지 적히지 않음":
                [TOOL_PASS, run("R-11", "TC-1", "pass", phase="recheck", by="tool", evidence="out/recheck.json")],
        }
        for why, records in cases.items():
            with self.subTest(why=why):
                result = self.proof(*records)
                self.assertEqual(result["proof"], {"TC-1": "none"})
                self.assertEqual(result["recheck_open"], [], "통과한 재확인이 미결로 바뀌지는 않는다. 증명으로만 세지 않는다")

    def test_tool_fail_before_and_pass_after(self) -> None:
        result = self.proof(self.BEFORE_FAIL, TOOL_PASS)
        self.assertEqual(result["proof"], {"TC-1": "fail-to-pass"})
        self.assertEqual(result["unproven"], [])
        both = self.proof(self.BEFORE_FAIL, TOOL_PASS, self.RECHECK_PASS)
        self.assertEqual(both["proof"], {"TC-1": "fail-to-pass"})

    def test_fail_before_is_not_proof_without_a_tool_pass_after(self) -> None:
        cases = {
            "고친 뒤에도 실패": [self.BEFORE_FAIL, run("R-2", "TC-1", "fail", by="tool")],
            "고친 뒤 기록이 없음": [self.BEFORE_FAIL],
            "고치기 전에 통과": [dict(self.BEFORE_FAIL, outcome="pass", evidence="out/b.log"), TOOL_PASS],
            "고치기 전 실패를 손으로 적음": [dict(self.BEFORE_FAIL, by="manual"), TOOL_PASS],
            "고치기 전 실패를 에이전트가 적음": [dict(self.BEFORE_FAIL, by="agent"), TOOL_PASS],
            "누가 적었는지 없음": [run("R-10", "TC-1", "fail", phase="before-fix"), TOOL_PASS],
            "이전 버전의 실패": [dict(self.BEFORE_FAIL, spec="v1"), TOOL_PASS],
            "다른 작업의 실패": [dict(self.BEFORE_FAIL, work=OTHER), TOOL_PASS],
            "다른 TC의 실패": [dict(self.BEFORE_FAIL, tc="TC-9"), TOOL_PASS],
        }
        for why, records in cases.items():
            with self.subTest(why=why):
                self.assertEqual(self.proof(*records)["proof"], {"TC-1": "none"})

    def test_pass_from_the_start_needs_a_passed_recheck(self) -> None:
        result = self.proof(TOOL_PASS, self.RECHECK_PASS)
        self.assertEqual(result["proof"], {"TC-1": "rechecked"})
        self.assertEqual(result["unproven"], [])
        reopened = self.proof(TOOL_PASS, self.RECHECK_PASS, run("R-12", "TC-1", "fail", phase="recheck", by="tool"))
        self.assertEqual(reopened["proof"], {"TC-1": "none"}, "가장 최근 재확인만 본다")
        self.assertEqual(reopened["recheck_open"], ["TC-1"])
        old = self.proof(TOOL_PASS, dict(self.RECHECK_PASS, spec="v1"))
        self.assertEqual(old["proof"], {"TC-1": "none"})

    def test_unproven_is_a_pass_without_either_and_does_not_block(self) -> None:
        result = self.proof(TOOL_PASS)
        self.assertEqual(result["proof"], {"TC-1": "none"})
        self.assertEqual(result["unproven"], ["TC-1"])
        self.assertTrue(result["done"], "확인이 약한 것은 보고에 보일 뿐 끝내는 것을 막지 않는다")
        self.assertEqual(result["reasons"], [])
        for why, records in {"실패": [run("R-2", "TC-1", "fail", by="tool")], "미실행": []}.items():
            with self.subTest(why=why):
                result = self.proof(*records)
                self.assertEqual(result["proof"], {"TC-1": "none"})
                self.assertEqual(result["unproven"], [], "통과하지 않은 것은 통과하지 않은 TC로 드러난다")

    def test_only_new_and_changed_rows_of_tool_run_kinds_are_judged(self) -> None:
        spec = full_spec(direct=True)
        spec["tcs"] += [tool_tc("TC-3", row="expect-changed"), tool_tc("TC-4", row="keep"),
                        tool_tc("TC-5", kind="sweep"), tool_tc("TC-6", row="")]
        passed = run("R-2", ["TC-1", "TC-3", "TC-4", "TC-5", "TC-6"], "pass", evidence="out/all.log", by="tool")
        result = self.proof(passed, DIRECT_PASS, spec=spec)
        self.assertEqual(result["proof"], {"TC-1": "none", "TC-3": "none", "TC-6": "none"},
                         "있던 테스트·직접 확인·전수 확인은 넣지 않는다. 빈 줄 칸은 새로 만든 것이다")
        self.assertEqual(result["unproven"], ["TC-1", "TC-3", "TC-6"])
        self.assertTrue(result["done"])
        before = run("R-10", ["TC-3", "TC-4"], "fail", phase="before-fix", by="tool", files=self.FILES)
        recheck = run("R-11", ["TC-6", "TC-5"], "pass", phase="recheck", by="tool", evidence="out/recheck.json",
                      files=self.FILES)
        result = self.proof(before, passed, recheck, DIRECT_PASS, spec=spec)
        self.assertEqual(result["proof"], {"TC-1": "none", "TC-3": "fail-to-pass", "TC-6": "rechecked"})
        self.assertEqual(result["unproven"], ["TC-1"])


def criteria_of(spec: dict) -> dict:
    return {"goal": spec["meta"]["goal"], "acs": copy.deepcopy(spec["acs"]), "tcs": copy.deepcopy(spec["tcs"]),
            "constraints": list(spec["constraints"]), "scenarios": list(spec.get("scenarios") or [])}


def baseline(spec: dict, bid: str = "B-1", work: str = WORK, version: str = "v2") -> dict:
    return {"kind": "baseline", "id": bid, "work": work, "spec": version,
            "seal": spec_module.fingerprint(spec), "criteria": criteria_of(spec)}


class CriteriaChangesTest(unittest.TestCase):
    TEXT = "항목 1개 삭제 → 목록 길이 0"

    def setUp(self) -> None:
        self.first = full_spec(direct=True)
        self.first["constraints"] = ["기존 테스트의 단언을 바꾸지 않는다"]
        self.first["scenarios"] = ["할 일을 하나 지운다"]
        self.records = [baseline(self.first)]
        self.spec = copy.deepcopy(self.first)

    def changes(self) -> list:
        result = stats.readiness(self.spec, self.records)
        self.assertEqual(result["criteria_changes"], stats.criteria_changes(self.spec, self.records))
        return result["criteria_changes"]

    def test_no_baseline_is_an_empty_list(self) -> None:
        self.spec["tcs"][0]["text"] = "항목 2개 삭제 → 목록 길이 0"
        for why, records in {"기록 없음": [], "다른 작업의 것뿐": [baseline(self.first, work=OTHER)]}.items():
            with self.subTest(why=why):
                result = stats.readiness(self.spec, records)
                self.assertIsNone(result["baseline"])
                self.assertEqual(result["criteria_changes"], [])

    def test_unchanged_spec_has_no_changes(self) -> None:
        result = stats.readiness(self.spec, self.records)
        self.assertEqual(result["baseline"], "B-1")
        self.assertEqual(result["criteria_changes"], [])

    def test_notation_only_differences_are_not_changes(self) -> None:
        self.spec["meta"]["goal"] = "  " + self.spec["meta"]["goal"] + " "
        self.spec["acs"][0]["check"] += "  "
        tc = self.spec["tcs"][0]
        tc.update(text=" " + tc["text"] + "\n", run=" node --test ", row="", kind="unit ")
        self.spec["tcs"][1]["covers"] = [" AC-2 "]
        self.spec["constraints"] = [" 기존 테스트의 단언을 바꾸지 않는다 ", "  "]
        self.assertEqual(self.changes(), [])
        self.records[0]["criteria"]["tcs"][0]["covers"] = ["AC-2", "AC-1"]
        self.spec["tcs"][0]["covers"] = ["AC-1", "AC-2"]
        self.assertEqual(self.changes(), [], "덮는 AC의 순서는 뜻이 아니다")

    def test_columns_outside_the_criteria_are_not_changes(self) -> None:
        self.spec["acs"][0].update(original="지우면 없어진다", basis="docs/other.md#L1")
        self.spec["tcs"][0].update(type="회귀", when=["pr"], domain="api")
        self.spec["unverified"] = ["항목이 1000개일 때의 속도"]
        self.spec["meta"]["grade_reason"] = "다시 적음"
        self.assertEqual(self.changes(), [])

    def test_changed_tc_text_shows_before_and_after(self) -> None:
        self.spec["tcs"][0]["text"] = "항목 2개 삭제 →\n 목록 길이 0"
        self.assertEqual(self.changes(), [
            {"id": "TC-1", "change": "changed", "before": self.TEXT, "after": "항목 2개 삭제 → 목록 길이 0"},
        ])

    def test_changed_tc_columns_are_named_in_the_line(self) -> None:
        cases = {
            "kind": ("integration", "(종류: 단위)", "(종류: 통합)"),
            "run": ("npm test", "(실행: node --test)", "(실행: npm test)"),
            "row": ("keep", "(줄: 새로 만듦)", "(줄: 그대로 돌림)"),
            "covers": (["AC-1", "AC-2"], "(덮는 AC: AC-1)", "(덮는 AC: AC-1, AC-2)"),
        }
        for key, (value, before, after) in cases.items():
            with self.subTest(key=key):
                self.spec = copy.deepcopy(self.first)
                self.spec["tcs"][0][key] = value
                self.assertEqual(self.changes(), [
                    {"id": "TC-1", "change": "changed", "before": f"{self.TEXT} {before}",
                     "after": f"{self.TEXT} {after}"},
                ])
        self.spec = copy.deepcopy(self.first)
        self.spec["tcs"][0].update(text="다른 내용", kind="human", run="")
        self.assertEqual(self.changes(), [
            {"id": "TC-1", "change": "changed", "before": f"{self.TEXT} (종류: 단위, 실행: node --test)",
             "after": "다른 내용 (종류: 직접 확인, 실행: (비어 있음))"},
        ])

    def test_changed_ac_check_and_judge(self) -> None:
        self.spec["acs"][0]["check"] = "삭제 뒤 목록이 비어 있다"
        self.spec["acs"][1]["judge"] = "machine"
        self.assertEqual(self.changes(), [
            {"id": "AC-1", "change": "changed", "before": "삭제 뒤 목록에 그 항목이 없다", "after": "삭제 뒤 목록이 비어 있다"},
            {"id": "AC-2", "change": "changed", "before": "삭제 움직임이 자연스럽다 (판정: 사람)",
             "after": "삭제 움직임이 자연스럽다 (판정: 기계)"},
        ])

    def test_added_and_removed_rows(self) -> None:
        self.spec["acs"].append({"id": "AC-3", "original": "", "check": "건수가 1 줄어든다", "basis": "", "judge": "human"})
        self.spec["tcs"] = [self.spec["tcs"][0], tool_tc("TC-3")]
        self.assertEqual(self.changes(), [
            {"id": "AC-3", "change": "added", "before": "", "after": "건수가 1 줄어든다"},
            {"id": "TC-2", "change": "removed", "before": "삭제 움직임을 눈으로 본다", "after": ""},
            {"id": "TC-3", "change": "added", "before": "", "after": "TC-3의 내용"},
        ])

    def test_goal_constraints_and_scenarios(self) -> None:
        self.spec["meta"]["goal"] = "할 일을 지우면 목록이 바로 바뀐다"
        self.spec["constraints"] = []
        self.spec["scenarios"].append("지운 뒤 건수를 본다")
        self.assertEqual(self.changes(), [
            {"id": "goal", "change": "changed", "before": "할 일을 지우면 목록과 건수가 바로 바뀐다",
             "after": "할 일을 지우면 목록이 바로 바뀐다"},
            {"id": "constraints", "change": "removed", "before": "기존 테스트의 단언을 바꾸지 않는다", "after": ""},
            {"id": "scenarios", "change": "changed", "before": "할 일을 하나 지운다",
             "after": "할 일을 하나 지운다 / 지운 뒤 건수를 본다"},
        ])
        self.records = [baseline(full_spec(direct=True))]
        self.spec = copy.deepcopy(self.first)
        self.assertEqual(self.changes(), [
            {"id": "constraints", "change": "added", "before": "", "after": "기존 테스트의 단언을 바꾸지 않는다"},
            {"id": "scenarios", "change": "added", "before": "", "after": "할 일을 하나 지운다"},
        ])

    def test_first_baseline_of_this_work_is_the_one_compared(self) -> None:
        later = copy.deepcopy(self.first)
        later["tcs"][0]["text"] = "항목 2개 삭제 → 목록 길이 0"
        other = copy.deepcopy(self.first)
        other["tcs"][0]["text"] = "다른 작업의 내용"
        self.records = [baseline(other, "B-1", work=OTHER), baseline(self.first, "B-2", version="v1"),
                        baseline(later, "B-3")]
        self.spec = later
        result = stats.readiness(self.spec, self.records)
        self.assertEqual(result["baseline"], "B-2", "버전이 올라가도 처음 본 기준과 대조한다")
        self.assertEqual(result["criteria_changes"], [
            {"id": "TC-1", "change": "changed", "before": self.TEXT, "after": "항목 2개 삭제 → 목록 길이 0"},
        ])

    def test_changes_are_shown_but_do_not_block(self) -> None:
        self.spec["tcs"][0]["text"] = "항목 2개 삭제 → 목록 길이 0"
        result = stats.readiness(self.spec, self.records + [GATE_PASS, TOOL_PASS, DIRECT_PASS])
        self.assertEqual(len(result["criteria_changes"]), 1)
        self.assertTrue(result["done"])

    def test_inputs_are_not_modified(self) -> None:
        self.spec["tcs"][0]["text"] = "항목 2개 삭제 → 목록 길이 0"
        before = copy.deepcopy((self.spec, self.records))
        result = stats.readiness(self.spec, self.records)
        result["criteria_changes"][0]["before"] = "바꿈"
        result["direct"]["missing"].append("바꿈")
        self.assertEqual((self.spec, self.records), before)


def review(vid: str, spec: dict, outcome: str = "pass", work: str = WORK, **extra) -> dict:
    """`forge-loop review`가 남기는 기록처럼, 평가한 시점의 기준 내용과 (통과·지적이면) 평가 글을 함께 적는다."""
    record = {"kind": "review", "id": vid, "work": work, "spec": "v2", "seal": spec_module.fingerprint(spec),
              "outcome": outcome, "reviewer": "다른 문맥의 평가자", "note": "평가 요약"}
    if outcome != "blocked":
        record["evidence"] = ["out/review.md"]
    record.update(extra)
    return record


class ReviewTest(unittest.TestCase):
    NONE = "따로 평가하지 않았다"
    FAIL = "따로 평가에서 고칠 것이 나왔고 다시 평가받지 않았다"
    BLOCKED = "따로 평가하지 못했다"
    STALE = "평가한 뒤에 기준이 바뀌었거나 실패가 나왔다. 다시 평가한다"

    def setUp(self) -> None:
        self.spec = full_spec()
        self.passed = sealed(self.spec, GATE_PASS, TOOL_PASS)

    def ready(self, *more: dict, grade: int | None = 1, spec: dict | None = None) -> dict:
        return stats.readiness(spec or self.spec, self.passed + list(more), review_from_grade=grade)

    def test_profile_that_asks_for_nothing_needs_no_review(self) -> None:
        result = stats.readiness(self.spec, self.passed)
        self.assertTrue(result["done"])
        self.assertEqual(result["review"], {"required": False, "state": "none", "id": None, "rounds": 0})

    def test_review_is_needed_from_the_given_grade(self) -> None:
        cases = {(0, 1): False, (1, 1): True, (2, 1): True, (1, 2): False, (0, 0): True, (None, 1): True,
                 (None, 0): True, (1, None): False, (None, None): False}
        for (spec_grade, from_grade), needed in cases.items():
            with self.subTest(spec_grade=spec_grade, from_grade=from_grade):
                spec = full_spec()
                spec["meta"]["grade"] = spec_grade
                state = stats.review_state(spec, [], from_grade)
                self.assertEqual(state, {"required": needed, "state": "none", "id": None, "rounds": 0},
                                 "등급을 읽을 수 없으면 필요한 것으로 본다")

    def test_without_a_review_it_is_not_done(self) -> None:
        result = self.ready()
        self.assertFalse(result["done"])
        self.assertEqual(result["reasons"], [self.NONE])
        self.assertEqual(result["review"], {"required": True, "state": "none", "id": None, "rounds": 0})

    def test_a_passing_review_closes_it(self) -> None:
        result = self.ready(review("V-1", self.spec))
        self.assertTrue(result["done"], result["reasons"])
        self.assertEqual(result["review"], {"required": True, "state": "pass", "id": "V-1", "rounds": 0})

    def test_findings_keep_it_open_until_it_is_reviewed_again(self) -> None:
        found = review("V-1", self.spec, "fail", findings=2)
        result = self.ready(found)
        self.assertEqual(result["reasons"], [self.FAIL])
        self.assertEqual(result["review"], {"required": True, "state": "fail", "id": "V-1", "rounds": 1})
        fixed = sealed(self.spec, run("R-9", "TC-1", "pass", evidence="out/again.log", by="tool"))
        self.assertEqual(self.ready(found, *fixed)["reasons"], [self.FAIL], "고쳐서 다시 통과해도 평가를 다시 받아야 한다")
        result = self.ready(found, *fixed, review("V-2", self.spec))
        self.assertTrue(result["done"], result["reasons"])
        self.assertEqual(result["review"], {"required": True, "state": "pass", "id": "V-2", "rounds": 1})
        twice = self.ready(found, review("V-2", self.spec, "fail"), review("V-3", self.spec))
        self.assertEqual(twice["review"]["rounds"], 2)

    def test_a_review_that_could_not_be_done_keeps_it_open(self) -> None:
        result = self.ready(review("V-1", self.spec, "blocked", note="평가자를 띄울 수 없었다"))
        self.assertEqual(result["reasons"], [self.BLOCKED])
        self.assertEqual(result["review"], {"required": True, "state": "blocked", "id": "V-1", "rounds": 0})

    def test_the_latest_review_of_the_current_criteria_decides(self) -> None:
        cases = {
            ("pass", "fail"): "fail", ("fail", "pass"): "pass", ("pass", "blocked"): "blocked",
            ("fail", "blocked"): "blocked", ("blocked", "pass"): "pass",
        }
        for outcomes, expected in cases.items():
            with self.subTest(outcomes=outcomes):
                reviews = [review(f"V-{number}", self.spec, outcome) for number, outcome in enumerate(outcomes, 1)]
                state = self.ready(*reviews)["review"]
                self.assertEqual((state["state"], state["id"]), (expected, "V-2"))

    def test_review_of_older_criteria_is_stale(self) -> None:
        old = review("V-1", self.spec)
        changed = changed_spec()
        records = sealed(changed, GATE_PASS, TOOL_PASS) + [old]
        result = stats.readiness(changed, records, review_from_grade=1)
        self.assertEqual(result["reasons"], [self.STALE])
        self.assertEqual(result["review"], {"required": True, "state": "stale", "id": "V-1", "rounds": 0})
        again = stats.readiness(changed, records + [review("V-2", changed)], review_from_grade=1)
        self.assertTrue(again["done"], again["reasons"])
        self.assertEqual(again["review"]["state"], "pass")
        failed_before = [review("V-1", self.spec, "fail")]
        state = stats.review_state(changed, failed_before + [review("V-2", changed)], 1)
        self.assertEqual(state["rounds"], 0, "이전 기준에서 나온 지적은 이 기준의 횟수로 세지 않는다")

    def test_a_failure_seen_after_a_passing_review_makes_it_stale(self) -> None:
        cases = {
            "도구가 돌린 실패": run("R-9", "TC-1", "fail", by="tool"),
            "도구가 돌린 오류": run("R-9", "TC-1", "error", by="tool"),
            "에이전트가 직접 확인한 실패": run("R-9", "TC-1", "fail", by="agent"),
            "기존 테스트 실패": run("R-9", "TC-1", "fail", phase="regression", by="tool"),
            "재확인 실패": run("R-9", "TC-1", "fail", phase="recheck", by="tool"),
            "실행 전 검사 실패": run("R-9", None, "fail", phase="gate", by="tool"),
        }
        for why, broken in cases.items():
            with self.subTest(why=why):
                result = self.ready(review("V-1", self.spec), *sealed(self.spec, broken))
                self.assertEqual(result["review"], {"required": True, "state": "stale", "id": "V-1", "rounds": 0})
                self.assertIn(self.STALE, result["reasons"])
        fixed = sealed(self.spec, run("R-9", "TC-1", "fail", by="tool"),
                       run("R-10", "TC-1", "pass", evidence="out/again.log", by="tool"))
        still = self.ready(review("V-1", self.spec), *fixed)
        self.assertEqual(still["reasons"], [self.STALE], "다시 통과해도 그 평가는 깨지기 전의 것이다")
        again = self.ready(review("V-1", self.spec), *fixed, review("V-2", self.spec))
        self.assertTrue(again["done"], again["reasons"])

    def test_what_does_not_make_a_passing_review_stale(self) -> None:
        other_spec = changed_spec()
        cases = {
            "평가 전의 실패": sealed(self.spec, run("R-8", "TC-1", "fail", by="tool")) + [review("V-1", self.spec)],
            "고치기 전 실행의 실패(기대한 결과)":
                [review("V-1", self.spec)] + sealed(self.spec, run("R-9", "TC-1", "fail", phase="before-fix", by="tool")),
            "고치기 전 실행의 오류":
                [review("V-1", self.spec)] + sealed(self.spec, run("R-9", "TC-1", "error", phase="before-fix", by="tool")),
            "손으로 적은 실패": [review("V-1", self.spec)] + sealed(self.spec, run("R-9", "TC-9", "fail", by="manual")),
            "다른 작업의 실패": [review("V-1", self.spec)] + sealed(self.spec, run("R-9", "TC-1", "fail", by="tool", work=OTHER)),
            "이전 기준의 실패": [review("V-1", self.spec)] + sealed(other_spec, run("R-9", "TC-9", "fail", by="tool")),
            "막힘": [review("V-1", self.spec)] + sealed(self.spec, run("R-9", "TC-9", "blocked", by="tool")),
            "통과": [review("V-1", self.spec)] + sealed(self.spec, run("R-9", "TC-1", "pass", by="tool", evidence="out/x.log")),
        }
        for why, records in cases.items():
            with self.subTest(why=why):
                self.assertEqual(stats.review_state(self.spec, self.passed + records, 1)["state"], "pass")

    def test_when_not_required_the_review_is_shown_but_blocks_nothing(self) -> None:
        for outcome in ("fail", "blocked", "pass"):
            with self.subTest(outcome=outcome):
                result = self.ready(review("V-1", self.spec, outcome), grade=None)
                self.assertTrue(result["done"], result["reasons"])
                self.assertEqual((result["review"]["required"], result["review"]["state"]), (False, outcome))
        self.spec["meta"]["grade"] = 0
        self.passed = sealed(self.spec, GATE_PASS, TOOL_PASS)
        self.assertTrue(self.ready(grade=1)["done"], "등급이 기준보다 낮으면 평가 없이 끝난다")

    def test_reviews_of_other_work_are_not_counted(self) -> None:
        result = self.ready(review("V-1", self.spec, work=OTHER))
        self.assertEqual(result["review"], {"required": True, "state": "none", "id": None, "rounds": 0})

    def test_review_whose_paper_is_gone_or_changed_must_be_done_again(self) -> None:
        lost = "따로 평가의 증거 파일이 없어졌거나 바뀌었다. 다시 평가한다"
        result = stats.readiness(self.spec, self.passed + [review("V-1", self.spec)], review_from_grade=1,
                                 bad_evidence=["V-1"])
        self.assertFalse(result["done"])
        self.assertEqual(result["review"], {"required": True, "state": "stale", "id": "V-1", "rounds": 0})
        self.assertEqual(result["reasons"], [lost])
        self.assertEqual(result["evidence_lost"], {"direct": [], "review": True})
        earlier = stats.readiness(self.spec, self.passed + [review("V-1", self.spec, "fail"), review("V-2", self.spec)],
                                  review_from_grade=1, bad_evidence=["V-1"])
        self.assertTrue(earlier["done"], "앞선 평가의 평가 글은 판정을 정하지 않는다")
        not_needed = stats.readiness(self.spec, self.passed + [review("V-1", self.spec)], bad_evidence=["V-1"])
        self.assertTrue(not_needed["done"], "평가가 필요 없는 설정이면 끝을 막지 않는다")
        self.assertEqual(not_needed["review"]["state"], "stale")

    def test_a_pass_or_findings_without_a_review_paper_is_not_a_review(self) -> None:
        for outcome in ("pass", "fail"):
            for why, evidence in {"칸 없음": None, "빈 목록": [], "빈 글": ""}.items():
                with self.subTest(outcome=outcome, why=why):
                    bare = review("V-1", self.spec, outcome, evidence=evidence)
                    result = self.ready(bare)
                    self.assertFalse(result["done"])
                    self.assertEqual(result["review"]["state"], "blocked")
                    self.assertEqual(result["reasons"], [self.BLOCKED])

    def test_inputs_are_not_modified(self) -> None:
        records = self.passed + [review("V-1", self.spec, "fail"), review("V-2", self.spec)]
        before = copy.deepcopy((self.spec, records))
        stats.readiness(self.spec, records, review_from_grade=1)["review"]["rounds"] = 9
        self.assertEqual((self.spec, records), before)


class HumanMinutesTest(unittest.TestCase):
    RECORDS = [
        {"kind": "human", "work": WORK, "step": "review", "minutes": 10},
        {"kind": "human", "work": WORK, "step": "decision", "minutes": 2.5},
        {"kind": "human", "work": OTHER, "step": "review", "minutes": 4},
        {"kind": "run", "work": WORK, "minutes": 100},
    ]

    def test_all_works(self) -> None:
        self.assertEqual(stats.human_minutes(self.RECORDS), 16.5)

    def test_one_work(self) -> None:
        self.assertEqual(stats.human_minutes(self.RECORDS, WORK), 12.5)
        self.assertEqual(stats.human_minutes(self.RECORDS, "W-none"), 0.0)

    def test_invalid_minutes_are_skipped(self) -> None:
        records = [
            {"kind": "human", "work": WORK, "step": "review", "minutes": "5"},
            {"kind": "human", "work": WORK, "step": "review", "minutes": -3},
            {"kind": "human", "work": WORK, "step": "review"},
        ]
        self.assertEqual(stats.human_minutes(records), 0.0)


class FrictionHotspotsTest(unittest.TestCase):
    RECORDS = [
        {"kind": "friction", "where": "spec-table", "note": "칸이 모자랐다"},
        {"kind": "friction", "where": "gate", "note": "표식 위치"},
        {"kind": "friction", "where": "review", "note": "한 번뿐"},
        {"kind": "friction", "where": "gate", "note": "표식 형식"},
        {"kind": "friction", "where": "gate", "note": "허용 주석"},
        {"kind": "friction", "where": "spec-table", "note": "줄 값이 헷갈렸다"},
        {"kind": "finding", "where": "review", "found_at": "qa", "class": "impl"},
    ]

    def test_sorted_by_count(self) -> None:
        self.assertEqual(stats.friction_hotspots(self.RECORDS), [
            {"where": "gate", "count": 3, "notes": ["표식 위치", "표식 형식", "허용 주석"]},
            {"where": "spec-table", "count": 2, "notes": ["칸이 모자랐다", "줄 값이 헷갈렸다"]},
        ])

    def test_below_min_count_is_left_out(self) -> None:
        self.assertNotIn("review", [item["where"] for item in stats.friction_hotspots(self.RECORDS)])
        self.assertEqual([item["where"] for item in stats.friction_hotspots(self.RECORDS, min_count=3)], ["gate"])


class RecheckClearedTest(unittest.TestCase):
    """통과하지 못한 재확인도 뒤의 증명이나 다시 돌린 재확인으로 풀린다."""

    FILES = {"test/todo.test.js": "0123456789abcdef"}
    GATE = run("R-1", None, "pass", phase="gate", files=FILES)
    BEFORE_FAIL = run("R-10", "TC-1", "fail", phase="before-fix", by="tool", files=FILES)

    def test_fail_to_pass_proof_is_not_held_back_by_an_older_recheck(self) -> None:
        for outcome in ("error", "blocked", "fail"):
            with self.subTest(outcome=outcome):
                older = run("R-3", "TC-1", outcome, phase="recheck", by="tool", files=self.FILES)
                result = stats.readiness(full_spec(), [self.GATE, TOOL_PASS, older, self.BEFORE_FAIL, TOOL_PASS])
                self.assertEqual(result["proof"], {"TC-1": "fail-to-pass"})
                self.assertEqual(result["recheck_open"], [])
                self.assertEqual(result["reasons"], [])
                self.assertTrue(result["done"])

    def test_a_failure_seen_with_another_test_file_does_not_clear_the_recheck(self) -> None:
        older = run("R-3", "TC-1", "fail", phase="recheck", by="tool", files=self.FILES)
        unbound = dict(self.BEFORE_FAIL, files={"test/todo.test.js": "f" * 16})
        result = stats.readiness(full_spec(), [self.GATE, TOOL_PASS, older, unbound, TOOL_PASS])
        self.assertEqual(result["proof"], {"TC-1": "none"})
        self.assertEqual(result["recheck_open"], ["TC-1"])
        self.assertEqual(result["reasons"], ["재확인이 끝나지 않은 TC: TC-1"])

    def test_a_rerun_that_found_nothing_to_change_closes_an_older_recheck(self) -> None:
        for outcome in ("error", "blocked", "fail"):
            with self.subTest(outcome=outcome):
                older = run("R-3", "TC-1", outcome, phase="recheck", by="tool", files=self.FILES)
                rerun = run("R-4", "TC-1", "no-target", phase="recheck", by="tool", files=self.FILES)
                result = stats.readiness(full_spec(), [self.GATE, TOOL_PASS, older, rerun])
                self.assertEqual(result["recheck_open"], [])
                self.assertEqual(result["recheck_state"], {"TC-1": "no-target"})
                self.assertEqual(result["proof"], {"TC-1": "none"}, "닫힐 뿐이고 증명이 되지는 않는다")
                self.assertEqual(result["unproven"], ["TC-1"])
                self.assertTrue(result["done"])
                again = stats.readiness(full_spec(), [self.GATE, TOOL_PASS, rerun, dict(older, id="R-5")])
                self.assertEqual(again["recheck_open"], ["TC-1"], "가장 최근 재확인 기록이 정한다")


if __name__ == "__main__":
    unittest.main()
