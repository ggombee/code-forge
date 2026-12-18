from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))

from forge_loop import ledger  # noqa: E402
from forge_loop import spec as spec_module  # noqa: E402
from forge_loop import views  # noqa: E402

WORK = "W-20260101-todo-delete"
OTHER = "W-20260102-order-total"


def make_spec() -> dict:
    return {
        "work_id": WORK,
        "path": "specs/todo-delete.md",
        "meta": {"goal": "할 일을 지우면 목록과 건수가 바로 바뀐다", "source": "docs/requirements.md",
                 "input": "결함", "grade": 1, "grade_reason": "동작이 바뀌지만 새 흐름 없음",
                 "lane": "목표", "engine": "goal", "version": "v2",
                 "approved_by": "검토자A", "approved_at": "2026-01-01"},
        "acs": [
            {"id": "AC-1", "original": "지우면 목록에서 사라진다", "check": "삭제 뒤 목록에 그 항목이 없다",
             "basis": "docs/requirements.md#L10", "judge": "machine"},
            {"id": "AC-2", "original": "건수가 맞다", "check": "삭제 뒤 건수가 1 줄어든다",
             "basis": "docs/requirements.md#L12", "judge": "machine"},
            {"id": "AC-3", "original": "지울 때 어색하지 않다", "check": "삭제 움직임이 자연스럽다",
             "basis": "", "judge": "human"},
        ],
        "tcs": [
            {"id": "TC-1", "covers": ["AC-1"], "text": "항목 1개 삭제 → 목록 길이 0", "type": "변경 뒤 갱신",
             "kind": "unit", "run": "node --test", "when": ["impl", "pr"], "row": "new", "domain": "ui"},
            {"id": "TC-2", "covers": ["AC-2"], "text": "항목 3개 중 1개 삭제 → 건수 2", "type": "변경 뒤 갱신",
             "kind": "unit", "run": "node --test", "when": ["impl", "pr"], "row": "expect-changed", "domain": "ui"},
            {"id": "TC-3", "covers": ["AC-3"], "text": "삭제 움직임을 눈으로 본다", "type": "보기",
             "kind": "human", "run": "", "when": [], "row": "new", "domain": "ui"},
        ],
        "questions": [],
        "constraints": ["기존 테스트의 단언을 바꾸지 않는다"],
        "unverified": ["항목이 1000개일 때의 속도"],
        "phases": [],
        "errors": [], "warnings": [],
    }


def run(rid: str, tc, outcome: str, phase: str = "after-fix", work: str = WORK, spec: str = "v2", **extra) -> dict:
    record = {"kind": "run", "id": rid, "work": work, "spec": spec, "outcome": outcome, "phase": phase}
    if tc is not None:
        record["tc"] = tc
    record.update(extra)
    return record


RECORDS = [
    run("R-1", "TC-1", "fail", phase="before-fix"),
    run("R-2", "TC-1", "pass", evidence="out/tc-1.log"),
    run("R-3", "TC-2", "fail", evidence=["out/tc-2.log"]),
    run("R-4", "TC-1", "pass", phase="recheck",
        mutant={"line": 12, "matcher": "toBe", "original": "0", "mutated": "1", "verdict": "survived"}),
    {"kind": "human", "id": "H-1", "work": WORK, "step": "spec-approve", "minutes": 5},
]

OTHER_WORK_RECORDS = [
    run("R-90", "TC-2", "pass", work=OTHER, evidence="out/other.log"),
    run("R-91", "TC-3", "pass", work=OTHER),
    run("R-92", "TC-1", "fail", work=OTHER, phase="recheck"),
    {"kind": "human", "id": "H-9", "work": OTHER, "step": "review", "minutes": 30},
    {"kind": "finding", "id": "F-9", "work": OTHER, "found_at": "qa", "class": "impl"},
]

GATE_PASS = run("R-0", None, "pass", phase="gate")
# 직접 확인하는 TC-3은 도구가 명령을 돌린 기록으로 확인되지 않는다. 손으로 적은 확인을 따로 둔다.
LOOKED = run("R-0h", "TC-3", "pass", by="manual", evidence="눈으로 봤다")
# 도구가 남기는 증명 기록(고치기 전 실패, 재확인)은 그때 본 테스트 파일의 해시를 함께 적는다.
TEST_FILES = {"검사/목록.검사": "0123456789abcdef"}
GATE_WITH_FILES = run("R-0", None, "pass", phase="gate", files=TEST_FILES)

ALL_VIEWS = (views.checkpoint, views.review_packet, views.summary)


def section(text: str, heading: str) -> str:
    """제목 줄부터 같은 깊이 이상의 다음 제목 앞까지."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(heading))
    depth = len(heading) - len(heading.lstrip("#"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        stripped = lines[i].lstrip("#")
        hashes = len(lines[i]) - len(stripped)
        if 0 < hashes <= depth and stripped.startswith(" "):
            end = i
            break
    return "\n".join(lines[start:end])


class ViewsTestBase(unittest.TestCase):
    lint_result: dict = {"status": "ready", "errors": [], "warnings": []}

    def setUp(self) -> None:
        # 보기의 규칙만 본다. 명세 검사의 세부는 그 모듈의 테스트가 맡는다.
        self.seal_calls: list = []
        self.grade_calls: list = []

        def fake_lint(spec: dict, require_seal: bool = False, approval_from_grade: int = 0,
                      local_binding: dict | None = None) -> dict:
            self.seal_calls.append(require_seal)
            self.grade_calls.append(approval_from_grade)
            return copy.deepcopy(self.lint_result)

        patcher = mock.patch.object(spec_module, "lint_spec", side_effect=fake_lint)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.spec = make_spec()


class DeterminismTest(ViewsTestBase):
    def test_same_input_same_output(self) -> None:
        for view in ALL_VIEWS:
            first = view(copy.deepcopy(self.spec), copy.deepcopy(RECORDS))
            second = view(copy.deepcopy(self.spec), copy.deepcopy(RECORDS))
            self.assertEqual(first, second, view.__name__)
            self.assertTrue(first.strip())

    def test_inputs_are_not_modified(self) -> None:
        records = copy.deepcopy(RECORDS)
        for view in ALL_VIEWS:
            view(self.spec, records)
        self.assertEqual(self.spec, make_spec())
        self.assertEqual(records, RECORDS)

    def test_other_work_records_do_not_change_output(self) -> None:
        mixed = OTHER_WORK_RECORDS[:2] + RECORDS[:2] + OTHER_WORK_RECORDS[2:] + RECORDS[2:]
        for view in ALL_VIEWS:
            self.assertEqual(view(self.spec, RECORDS), view(self.spec, mixed), view.__name__)

    def test_same_work_record_does_change_output(self) -> None:
        more = RECORDS + [run("R-5", "TC-2", "pass")]
        for view in ALL_VIEWS:
            self.assertNotEqual(view(self.spec, RECORDS), view(self.spec, more), view.__name__)


class StaleVersionTest(ViewsTestBase):
    RECORDS = [run("R-1", "TC-1", "pass", spec="v1"), run("R-2", "TC-2", "pass", spec="v1"), run("R-3", "TC-2", "pass")]

    def test_old_pass_is_not_counted(self) -> None:
        checkpoint = views.checkpoint(self.spec, self.RECORDS)
        self.assertIn("TC 3개 중 통과 1, 실패 0, 미실행 2", checkpoint)
        self.assertIn("이전 기준의 기록: 2건", checkpoint)
        self.assertIn("통과 1/3", views.summary(self.spec, self.RECORDS))

    def test_stale_only_tc_is_listed_for_human(self) -> None:
        packet = views.review_packet(self.spec, self.RECORDS)
        stale = section(packet, "#### 이전 기준의 기록만 있는 TC")
        self.assertIn("TC-1", stale)
        self.assertIn("v1", stale)
        self.assertNotIn("TC-2", stale)
        self.assertIn("| AC-1 | machine | TC-1 | unit | 미실행 |", packet)
        self.assertIn("이전 기준의 기록만 있는 TC: TC-1", views.summary(self.spec, self.RECORDS))

    def test_current_version_has_no_stale_section_entries(self) -> None:
        records = [run("R-1", "TC-1", "pass")]
        packet = views.review_packet(self.spec, records)
        self.assertIn("- 없음", section(packet, "#### 이전 기준의 기록만 있는 TC"))
        self.assertNotIn("이전 기준의 기록:", views.checkpoint(self.spec, records))

    def test_same_version_sealed_with_older_content_is_an_old_record(self) -> None:
        old_seal = spec_module.fingerprint(self.spec)
        records = [run("R-1", "TC-1", "pass", evidence="out/tc-1.log", by="tool", seal=old_seal)]
        self.assertIn("통과 1/3", views.summary(self.spec, records), "내용이 그대로면 현재 기준의 통과다")

        self.spec["tcs"][0]["text"] = "항목 3개 중 1개 삭제 → 목록 길이 2"
        self.assertNotEqual(spec_module.fingerprint(self.spec), old_seal)
        summary = views.summary(self.spec, records)
        self.assertIn("통과 0/3", summary)
        self.assertIn("이전 기준의 기록: 1건", summary)
        self.assertIn("이전 기준의 기록만 있는 TC: TC-1", summary)
        packet = views.review_packet(self.spec, records)
        self.assertIn("- TC-1: 이전 기준의 기록 1건(v2 · 기준 내용이 바뀌기 전)만 있음",
                      section(packet, "#### 이전 기준의 기록만 있는 TC"))
        self.assertIn("| AC-1 | machine | TC-1 | unit | 미실행 | - |", packet)
        self.assertIn("TC 3개 중 통과 0, 실패 0, 미실행 3", views.checkpoint(self.spec, records))


class NextStepTest(ViewsTestBase):
    def next_step(self, records: list) -> str:
        return section(views.checkpoint(self.spec, records), "### 다음 한 단계")

    def test_failed_tc_comes_first(self) -> None:
        step = self.next_step(RECORDS)
        self.assertIn("TC-2", step)
        self.assertIn("실패", step)
        self.assertNotIn("TC-3", step)

    def test_not_run_tc_when_nothing_failed(self) -> None:
        step = self.next_step([run("R-1", "TC-1", "pass"), run("R-2", "TC-2", "pass")])
        self.assertIn("TC-3", step)
        self.assertNotIn("TC-2", step)

    def test_human_items_when_all_passed(self) -> None:
        step = self.next_step([GATE_PASS, run("R-1", ["TC-1", "TC-2", "TC-3"], "pass")])
        self.assertIn("사람이 볼 것", step)
        self.assertNotIn("TC-", step)

    def test_open_reason_comes_before_handing_over(self) -> None:
        passed = run("R-1", ["TC-1", "TC-2", "TC-3"], "pass", by="tool")
        cases = {
            "실행 전 검사 기록이 없다": [passed, LOOKED],
            "가장 최근 실행 전 검사가 실패했다": [GATE_PASS, passed, LOOKED, run("R-2", None, "fail", phase="gate")],
            "재확인이 끝나지 않은 TC: TC-2": [GATE_PASS, passed, LOOKED, run("R-2", "TC-2", "error", phase="recheck")],
        }
        for reason, records in cases.items():
            with self.subTest(reason=reason):
                step = self.next_step(records)
                self.assertIn(reason, step)
                self.assertNotIn("검토 묶음", step)

    def test_post_deploy_left_is_the_next_step(self) -> None:
        self.spec["tcs"][0]["when"] = ["pr", "post-deploy"]
        step = self.next_step([GATE_PASS, run("R-1", ["TC-1", "TC-2", "TC-3"], "pass", by="tool"), LOOKED])
        self.assertIn("배포 뒤 확인이 남은 TC: TC-1", step)

    def test_invalid_spec(self) -> None:
        self.lint_result = {"status": "invalid", "warnings": [],
                            "errors": [{"code": "S003", "message": "덮는 TC가 없다", "where": "AC-2"}]}
        step = self.next_step(RECORDS)
        self.assertIn("명세 오류를 고친다", step)
        self.assertIn("S003", step)
        self.assertNotIn("TC-2", step)

    def test_blocked_spec_points_at_unanswered_blocking_question(self) -> None:
        self.lint_result = {"status": "blocked", "errors": [], "warnings": []}
        self.spec["questions"] = [
            {"id": "Q1", "blocking": True, "text": "되돌리기가 있는가", "answer": "없다", "answered_by": "검토자A"},
            {"id": "Q2", "blocking": False, "text": "색은 무엇인가", "answer": "", "answered_by": ""},
            {"id": "Q3", "blocking": True, "text": "지운 항목을 보관하는가", "answer": "", "answered_by": ""},
        ]
        checkpoint = views.checkpoint(self.spec, RECORDS)
        step = section(checkpoint, "### 다음 한 단계")
        self.assertIn("Q3", step)
        self.assertNotIn("Q1", step)
        self.assertNotIn("Q2", step)
        open_questions = section(checkpoint, "### 답 없는 질문")
        self.assertIn("Q2", open_questions)
        self.assertIn("Q3", open_questions)
        self.assertNotIn("Q1", open_questions)

    def test_draft_spec(self) -> None:
        self.lint_result = {"status": "draft", "errors": [], "warnings": []}
        step = self.next_step(RECORDS)
        self.assertIn("승인을 받는다", step)
        self.assertNotIn("TC-2", step)


class ReviewPacketTest(ViewsTestBase):
    def test_section_order(self) -> None:
        packet = views.review_packet(self.spec, RECORDS)
        positions = [packet.index(h) for h in ("### ① 사람이 볼 것", "### ② AC별 표", "### ③ 확인된 사실과 분석",
                                               "### ④ 기준이 바뀐 줄")]
        self.assertEqual(positions, sorted(positions))
        first_section = next(line for line in packet.splitlines() if line.startswith("### "))
        self.assertEqual(first_section, "### ① 사람이 볼 것")

    def test_human_items_are_in_first_section(self) -> None:
        first = section(views.review_packet(self.spec, RECORDS), "### ① 사람이 볼 것")
        self.assertIn("AC-3", section(first, "#### 판정이 사람인 AC"))
        self.assertNotIn("AC-1", section(first, "#### 판정이 사람인 AC"))
        self.assertIn("TC-3", section(first, "#### 직접 확인하는 TC"))
        self.assertNotIn("TC-1", section(first, "#### 직접 확인하는 TC"))
        self.assertNotIn("사람이 확인하는 TC", first)
        survivors = section(first, "#### 살아남은 변이")
        self.assertIn("R-4", survivors)
        self.assertIn("TC-1", survivors)
        self.assertIn("항목이 1000개일 때의 속도", section(first, "#### 확인하지 못한 것"))

    def test_recheck_fail_outcome_counts_as_survivor(self) -> None:
        records = [run("R-1", "TC-2", "fail", phase="recheck")]
        self.assertIn("R-1", section(views.review_packet(self.spec, records), "#### 살아남은 변이"))

    def test_killed_mutant_and_old_or_other_rechecks_are_not_survivors(self) -> None:
        records = [
            run("R-1", "TC-1", "pass", phase="recheck", mutant={"line": 3, "verdict": "killed"}),
            run("R-2", "TC-1", "fail", phase="recheck", spec="v1"),
            run("R-3", "TC-1", "fail", phase="recheck", work=OTHER),
            run("R-4", "TC-1", "fail", phase="regression", mutant={"verdict": "survived"}),
        ]
        survivors = section(views.review_packet(self.spec, records), "#### 살아남은 변이")
        self.assertEqual(survivors.splitlines()[1:], ["- 없음"])

    def test_no_human_items(self) -> None:
        self.spec["acs"] = self.spec["acs"][:2]
        self.spec["tcs"] = self.spec["tcs"][:2]
        self.spec["unverified"] = ["없음"]
        records = [run("R-1", "TC-1", "pass", by="tool")]
        first = section(views.review_packet(self.spec, records), "### ① 사람이 볼 것")
        self.assertEqual(first.count("- 없음"), 9)

    def test_ac_table_shows_result_and_evidence(self) -> None:
        table = section(views.review_packet(self.spec, RECORDS), "### ② AC별 표")
        self.assertIn("| AC-1 | machine | TC-1 | unit | 통과 | out/tc-1.log |", table)
        self.assertIn("| AC-2 | machine | TC-2 | unit | 실패 | out/tc-2.log |", table)
        self.assertIn("| AC-3 | human | TC-3 | human | 미실행 | - |", table)

    def test_facts_and_analysis_are_separate(self) -> None:
        packet = views.review_packet(self.spec, RECORDS)
        facts = section(packet, "#### 확인된 사실 (기록에서 온 것)")
        analysis = section(packet, "#### 분석 (기록에 없는 것)")
        self.assertIn("실행 3건: 통과 1, 실패 2", facts)
        self.assertIn("out/tc-1.log", facts)
        self.assertIn("out/tc-2.log", facts)
        self.assertNotIn("동작이 바뀌지만 새 흐름 없음", facts)
        self.assertNotIn("항목이 1000개일 때의 속도", facts)
        self.assertIn("동작이 바뀌지만 새 흐름 없음", analysis)
        self.assertIn("항목이 1000개일 때의 속도", analysis)
        self.assertNotIn("out/tc-1.log", analysis)

    def test_expect_changed_row_and_approver(self) -> None:
        changed = section(views.review_packet(self.spec, RECORDS), "### ④ 기준이 바뀐 줄")
        self.assertIn("TC-2", changed)
        self.assertNotIn("TC-1", changed)
        self.assertIn("승인자: 검토자A (2026-01-01)", changed)

    def test_expect_changed_without_approval_says_so(self) -> None:
        self.spec["meta"]["approved_by"] = ""
        changed = section(views.review_packet(self.spec, RECORDS), "### ④ 기준이 바뀐 줄")
        self.assertIn("승인 없음", changed)

    def test_no_expect_changed_rows(self) -> None:
        self.spec["tcs"][1]["row"] = "keep"
        changed = section(views.review_packet(self.spec, RECORDS), "### ④ 기준이 바뀐 줄")
        self.assertNotIn("TC-", changed)
        self.assertIn("- 없음", changed)


class NoRecordsTest(ViewsTestBase):
    def test_everything_is_not_run_and_nothing_claims_done(self) -> None:
        for records in ([], OTHER_WORK_RECORDS):
            checkpoint = views.checkpoint(self.spec, records)
            packet = views.review_packet(self.spec, records)
            summary = views.summary(self.spec, records)
            self.assertIn("TC 3개 중 통과 0, 실패 0, 미실행 3", checkpoint)
            self.assertIn("통과 0/3", summary)
            for tc_id in ("TC-1", "TC-2", "TC-3"):
                self.assertIn(tc_id, section(checkpoint, "### 남은 TC"))
            table = section(packet, "### ② AC별 표")
            self.assertEqual(table.count("| 미실행 |"), 3)
            for text in (checkpoint, packet, summary):
                self.assertNotIn("완료", text)
                self.assertNotIn("채웠다", text)
                self.assertIn("아직 끝나지 않았다", text)
                self.assertEqual(set(re.findall(r"통과 (\d+)", text)), {"0"})
                self.assertNotIn("| 통과 |", text)

    def test_pass_record_does_raise_the_count(self) -> None:
        records = [run("R-1", "TC-1", "pass")]
        self.assertIn("TC 3개 중 통과 1, 실패 0, 미실행 2", views.checkpoint(self.spec, records))
        self.assertNotIn("TC-1", section(views.checkpoint(self.spec, records), "### 남은 TC"))


class SummaryTest(ViewsTestBase):
    def test_contents(self) -> None:
        summary = views.summary(self.spec, RECORDS)
        self.assertIn("할 일을 지우면 목록과 건수가 바로 바뀐다", summary)
        self.assertIn("통과 1/3", summary)
        human = section(summary, "### 사람 확인이 남은 것")
        self.assertIn("AC-3", human)
        self.assertIn("TC-3", human)
        self.assertIn("살아남은 변이: 1건", human)
        self.assertIn("항목이 1000개일 때의 속도", section(summary, "### 미확인"))

    def test_nothing_left_for_human(self) -> None:
        self.spec["acs"] = self.spec["acs"][:2]
        self.spec["tcs"] = self.spec["tcs"][:2]
        self.spec["unverified"] = []
        summary = views.summary(self.spec, [GATE_PASS, run("R-1", ["TC-1", "TC-2"], "pass", by="tool")])
        self.assertIn("통과 2/2", summary)
        self.assertEqual(section(summary, "### 사람 확인이 남은 것").split("\n")[1:], ["- 없음", ""])
        self.assertIn("- 없음", section(summary, "### 미확인"))
        self.assertIn("조건을 모두 채웠다", summary)

    def test_open_items_are_never_reported_as_none(self) -> None:
        self.spec["acs"] = self.spec["acs"][:2]
        self.spec["tcs"] = self.spec["tcs"][:2]
        self.spec["unverified"] = []
        self.spec["tcs"][1]["when"] = ["post-deploy"]
        passed = run("R-1", ["TC-1", "TC-2"], "pass", by="tool")
        deployed = run("R-5", "TC-2", "pass", phase="post-deploy", by="tool")
        note = {"where": "test/todo.test.js:12", "pattern": "fixed-wait", "reason": "움직임이 끝나기를 기다린다"}
        cases = {
            "실행 전 검사: 기록 없음": [passed, deployed],
            "실행 전 검사: 실패": [GATE_PASS, passed, deployed, run("R-2", None, "fail", phase="gate")],
            "재확인 미결: TC-1": [GATE_PASS, passed, deployed, run("R-2", "TC-1", "error", phase="recheck")],
            "손으로 적은 통과: TC-2": [GATE_PASS, passed, deployed, run("R-2", "TC-2", "pass", by="manual")],
            "배포 뒤 확인이 남은 TC: TC-2": [GATE_PASS, passed],
            "허용한 금지 패턴: 1건": [run("R-0", None, "pass", phase="gate", allowed=[note]), passed, deployed],
        }
        for expected, records in cases.items():
            with self.subTest(expected=expected):
                summary = views.summary(self.spec, records)
                self.assertIn("통과 2/2", summary)
                human = section(summary, "### 사람 확인이 남은 것")
                self.assertIn(expected, human)
                self.assertNotIn("- 없음", human)
                self.assertNotIn("조건을 모두 채웠다", summary)
        clean = views.summary(self.spec, [GATE_PASS, passed, deployed])
        self.assertIn("- 없음", section(clean, "### 사람 확인이 남은 것"), "미결이 없으면 여전히 없음이다")

    def test_spec_that_is_not_ready_is_named(self) -> None:
        self.lint_result = {"status": "draft", "errors": [], "warnings": []}
        self.spec["meta"]["approved_by"] = ""
        summary = views.summary(self.spec, [GATE_PASS, run("R-1", ["TC-1", "TC-2", "TC-3"], "pass", by="tool")])
        human = section(summary, "### 사람 확인이 남은 것")
        self.assertIn("`draft`", human)
        self.assertIn("승인 없음", human)
        self.assertIn("아직 끝나지 않았다", summary)


class ReadinessInViewsTest(ViewsTestBase):
    NOTE = {"where": "test/todo.test.js:12", "pattern": "fixed-wait", "reason": "움직임이 끝나기를 기다린다"}

    def records(self) -> list:
        return [
            run("R-0", None, "fail", phase="gate", allowed=[self.NOTE]),
            run("R-1", ["TC-1", "TC-2"], "pass", evidence="눈으로 봤다", by="manual"),
            run("R-2", "TC-2", "error", phase="recheck"),
        ]

    def test_every_view_shows_readiness(self) -> None:
        self.spec["tcs"][0]["when"] = ["post-deploy"]
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(self.spec, self.records())
                self.assertIn("- 판정: 아직 끝나지 않았다", text)
                self.assertIn("- 명세 상태: `ready`", text)
                self.assertIn("- 실행 전 검사: 실패", text)
                self.assertIn("- 재확인 미결: TC-2", text)
                self.assertIn("- 손으로 적은 통과: TC-1, TC-2", text)
                self.assertIn("- 배포 뒤 확인이 남은 TC: TC-1", text)
                self.assertIn("- 허용한 금지 패턴: 1건", text)
                self.assertIn("test/todo.test.js:12 · `fixed-wait` — 사유: 움직임이 끝나기를 기다린다", text)

    def test_every_view_shows_clean_readiness_too(self) -> None:
        records = [GATE_PASS, run("R-1", ["TC-1", "TC-2", "TC-3"], "pass", by="tool"), LOOKED]
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(self.spec, records)
                self.assertIn("- 판정: 기록으로 셀 수 있는 조건은 채웠다. 사람이 볼 것 3건이 남았다(확인하지 못한 것 포함)", text)
                self.assertIn("- 실행 전 검사: 통과", text)
                for label in ("재확인 미결", "손으로 적은 통과", "명세의 실행 칸과 다른 명령으로 통과",
                              "배포 뒤 확인이 남은 TC", "허용한 금지 패턴"):
                    self.assertIn(f"- {label}: 없음", text)

    def test_review_packet_lists_manual_pass_and_allowed_for_human(self) -> None:
        first = section(views.review_packet(self.spec, self.records()), "### ① 사람이 볼 것")
        manual = section(first, "#### 손으로 적은 통과")
        self.assertIn("- TC-1 (R-1)", manual)
        self.assertIn("- TC-2 (R-1)", manual)
        self.assertIn("눈으로 봤다", manual)
        allowed = section(first, "#### 허용한 금지 패턴")
        self.assertIn("test/todo.test.js:12", allowed)
        self.assertIn("fixed-wait", allowed)
        self.assertIn("움직임이 끝나기를 기다린다", allowed)

    def test_tool_pass_and_older_gate_notes_are_not_listed(self) -> None:
        records = [
            run("R-0", None, "pass", phase="gate", allowed=[self.NOTE]),
            run("R-1", "TC-1", "pass", by="manual"),
            run("R-2", "TC-1", "pass", by="tool"),
            run("R-3", None, "pass", phase="gate"),
        ]
        first = section(views.review_packet(self.spec, records), "### ① 사람이 볼 것")
        self.assertEqual(section(first, "#### 손으로 적은 통과").split("\n")[1:], ["- 없음", ""])
        self.assertEqual(section(first, "#### 허용한 금지 패턴").split("\n")[1:], ["- 없음"])

    def test_before_fix_pass_is_not_shown_as_pass(self) -> None:
        records = [run("R-1", "TC-1", "pass", phase="before-fix", evidence="out/before.log")]
        self.assertIn("TC 3개 중 통과 0, 실패 0, 미실행 3", views.checkpoint(self.spec, records))
        self.assertIn("| AC-1 | machine | TC-1 | unit | 미실행 | - |", views.review_packet(self.spec, records))
        self.assertIn("통과 0/3", views.summary(self.spec, records))

    def test_require_seal_reaches_lint(self) -> None:
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                self.seal_calls.clear()
                view(self.spec, RECORDS)
                self.assertEqual(set(self.seal_calls), {False})
                self.seal_calls.clear()
                view(self.spec, RECORDS, require_seal=True)
                self.assertEqual(set(self.seal_calls), {True})


class ChangedTestsTest(ViewsTestBase):
    CHANGED = ["test/todo.test.js"]
    STALE = "- 실행 전 검사: 다시 필요(검사 뒤 테스트 파일이 바뀜)"

    def records(self) -> list:
        return [GATE_PASS, run("R-1", ["TC-1", "TC-2", "TC-3"], "pass", by="tool"), LOOKED]

    def test_stale_gate_is_shown_in_every_view(self) -> None:
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(self.spec, self.records(), changed_tests=self.CHANGED)
                self.assertIn(self.STALE, text)
                self.assertIn("- 판정: 아직 끝나지 않았다 (이유 1개)", text)
                self.assertIn("  - 실행 전 검사 뒤에 테스트 파일이 바뀌었다: test/todo.test.js. 다시 검사한다", text)
                self.assertNotIn("- 실행 전 검사: 통과", text)
                self.assertNotIn("채웠다", text)

    def test_summary_and_next_step_name_the_stale_gate(self) -> None:
        summary = views.summary(self.spec, self.records(), changed_tests=self.CHANGED)
        self.assertIn(self.STALE, section(summary, "### 사람 확인이 남은 것"))
        checkpoint = views.checkpoint(self.spec, self.records(), changed_tests=self.CHANGED)
        step = section(checkpoint, "### 다음 한 단계")
        self.assertIn("실행 전 검사 뒤에 테스트 파일이 바뀌었다: test/todo.test.js", step)
        self.assertNotIn("검토 묶음", step)

    def test_calls_without_changed_tests_are_unchanged(self) -> None:
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                plain = view(self.spec, self.records())
                self.assertIn("- 실행 전 검사: 통과", plain)
                self.assertNotIn("다시 필요", plain)
                self.assertIn("채웠다", plain)
                self.assertEqual(view(self.spec, self.records(), 0, False), plain)
                self.assertEqual(view(self.spec, self.records(), broken=0, require_seal=False), plain)
                self.assertEqual(view(self.spec, self.records(), changed_tests=()), plain)
                self.assertEqual(view(self.spec, self.records(), changed_tests=[]), plain)

    def test_changed_tests_do_not_relabel_a_failed_or_missing_gate(self) -> None:
        passed = self.records()[1:]
        failed = [run("R-0", None, "fail", phase="gate")] + passed
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                self.assertIn("- 실행 전 검사: 실패", view(self.spec, failed, changed_tests=self.CHANGED))
                self.assertIn("- 실행 전 검사: 기록 없음", view(self.spec, passed, changed_tests=self.CHANGED))


class LatestRecheckTest(ViewsTestBase):
    PASSED = [GATE_PASS, run("R-1", ["TC-1", "TC-2", "TC-3"], "pass", by="tool"), LOOKED]
    FAILED = run("R-2", "TC-2", "fail", phase="recheck",
                 mutant={"line": 12, "matcher": "toBe", "original": "2", "mutated": "3", "verdict": "survived"})
    CLOSED = run("R-3", "TC-2", "pass", phase="recheck", evidence="out/recheck.json",
                 mutant={"line": 12, "matcher": "toBe", "original": "2", "mutated": "3", "verdict": "killed"})

    def survivors(self, records: list) -> list:
        return section(views.review_packet(self.spec, records), "#### 살아남은 변이").splitlines()[1:]

    def test_open_recheck_is_a_survivor(self) -> None:
        records = self.PASSED + [self.FAILED]
        self.assertEqual(self.survivors(records),
                         ["- R-2 · TC-2 · 12번째 줄 `2` → `3` — 기댓값을 틀려도 검사가 실패하지 않았다"])
        self.assertIn("- 살아남은 변이: 1건", section(views.summary(self.spec, records), "### 사람 확인이 남은 것"))

    def test_recheck_closed_by_a_later_pass_is_not_a_survivor(self) -> None:
        records = self.PASSED + [self.FAILED, self.CLOSED]
        self.assertEqual(self.survivors(records), ["- 없음"])
        packet = views.review_packet(self.spec, records)
        self.assertIn("재확인 기록 2건(살아남은 변이 0건)", packet)
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(self.spec, records)
                self.assertIn("- 재확인 미결: 없음", text)
                self.assertIn("사람이 볼 것 3건이 남았다", text, "닫힌 재확인은 사람이 볼 것으로 세지 않는다")
        self.assertNotIn("살아남은 변이", views.summary(self.spec, records))

    def test_pass_followed_by_fail_is_a_survivor(self) -> None:
        records = self.PASSED + [dict(self.CLOSED, id="R-2"), dict(self.FAILED, id="R-3")]
        self.assertEqual(len(self.survivors(records)), 1)
        self.assertIn("R-3 · TC-2", self.survivors(records)[0])

    def test_each_tc_is_judged_by_its_own_latest_recheck(self) -> None:
        shared = run("R-2", ["TC-1", "TC-2"], "fail", phase="recheck")
        closed_one = run("R-3", "TC-1", "pass", phase="recheck", evidence="out/recheck.json")
        self.assertEqual(self.survivors(self.PASSED + [shared]),
                         ["- R-2 · TC-1, TC-2 — 기댓값을 틀려도 검사가 실패하지 않았다"])
        self.assertEqual(self.survivors(self.PASSED + [shared, closed_one]),
                         ["- R-2 · TC-2 — 기댓값을 틀려도 검사가 실패하지 않았다"])
        closed_both = run("R-4", "TC-2", "pass", phase="recheck", evidence="out/recheck.json")
        self.assertEqual(self.survivors(self.PASSED + [shared, closed_one, closed_both]), ["- 없음"])

    def test_fail_covered_by_blocked_or_flaky_stays_open_in_every_view(self) -> None:
        for cover in ("blocked", "flaky"):
            records = self.PASSED + [self.FAILED, run("R-3", "TC-2", cover, phase="recheck")]
            for view in ALL_VIEWS:
                with self.subTest(cover=cover, view=view.__name__):
                    text = view(self.spec, records)
                    self.assertIn("- 재확인 미결: TC-2", text)
                    self.assertIn("아직 끝나지 않았다", text)
                    self.assertNotIn("채웠다", text)
            self.assertIn("- 재확인 미결: TC-2", section(views.summary(self.spec, records), "### 사람 확인이 남은 것"))

    def test_recheck_without_tc_is_not_hidden(self) -> None:
        records = self.PASSED + [run("R-2", None, "fail", phase="recheck"), self.CLOSED]
        self.assertEqual(self.survivors(records), ["- R-2 · (TC 없음) — 기댓값을 틀려도 검사가 실패하지 않았다"])


class OffPlanPassTest(ViewsTestBase):
    LABEL = "- 명세의 실행 칸과 다른 명령으로 통과: "

    def records(self, **off_plan) -> list:
        return [
            GATE_PASS,
            run("R-1", ["TC-1", "TC-3"], "pass", by="tool", evidence="out/a.log", cmd="node --test",
                cmd_matches_spec=True),
            run("R-2", "TC-2", "pass", by="tool", evidence="out/b.log", **off_plan),
            LOOKED,
        ]

    def test_every_view_names_the_tc_and_the_command(self) -> None:
        records = self.records(cmd="true", cmd_matches_spec=False)
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(self.spec, records)
                self.assertIn(self.LABEL + "TC-2 (명령: true)", text)
                self.assertIn("- 판정: 기록으로 셀 수 있는 조건은 채웠다. 사람이 볼 것 4건이 남았다(확인하지 못한 것 포함)", text)
                self.assertNotIn("아직 끝나지 않았다", text, "사람이 볼 것이지 끝내지 못하는 이유는 아니다")

    def test_review_packet_lists_it_in_the_first_section(self) -> None:
        packet = views.review_packet(self.spec, self.records(cmd="true", cmd_matches_spec=False))
        first = section(packet, "### ① 사람이 볼 것")
        self.assertEqual(
            section(first, "#### 다른 명령으로 통과한 TC").splitlines()[1:],
            [self.LABEL + "TC-2 (명령: true) — 명세의 실행 칸: node --test · 기록 R-2"],
        )

    def test_summary_never_says_nothing_is_left(self) -> None:
        self.spec["acs"] = self.spec["acs"][:2]
        self.spec["tcs"] = self.spec["tcs"][:2]
        self.spec["unverified"] = []
        records = self.records(cmd="npm test -- --grep 건수", cmd_matches_spec=False)
        summary = views.summary(self.spec, records)
        human = section(summary, "### 사람 확인이 남은 것")
        self.assertEqual(human.splitlines()[1:], [self.LABEL + "TC-2 (명령: npm test -- --grep 건수)"])
        self.assertIn("사람이 볼 것 1건이 남았다", summary)
        self.assertNotIn("조건을 모두 채웠다", summary)
        step = section(views.checkpoint(self.spec, records), "### 다음 한 단계")
        self.assertIn("사람이 볼 것 1건", step)

        clean = views.summary(self.spec, self.records(cmd="node --test", cmd_matches_spec=True))
        self.assertIn("- 없음", section(clean, "### 사람 확인이 남은 것"))
        self.assertIn("조건을 모두 채웠다", clean)

    def test_matching_or_unmarked_command_is_not_listed(self) -> None:
        for off_plan in ({}, {"cmd": "node --test"}, {"cmd": "node --test", "cmd_matches_spec": True}):
            records = self.records(**off_plan)
            for view in ALL_VIEWS:
                with self.subTest(off_plan=off_plan, view=view.__name__):
                    text = view(self.spec, records)
                    self.assertIn(self.LABEL + "없음", text)
                    self.assertIn("사람이 볼 것 3건이 남았다", text)
            packet = views.review_packet(self.spec, records)
            self.assertEqual(section(packet, "#### 다른 명령으로 통과한 TC").splitlines()[1:], ["- 없음"])

    def test_command_is_shown_on_one_line_even_when_missing(self) -> None:
        cases = {
            "npm test\n  -- --grep 건수": "npm test -- --grep 건수",
            None: "적히지 않음",
            "": "적히지 않음",
        }
        for cmd, shown in cases.items():
            with self.subTest(cmd=cmd):
                records = self.records(cmd=cmd, cmd_matches_spec=False)
                self.assertIn(self.LABEL + f"TC-2 (명령: {shown})", views.summary(self.spec, records))


class LayoutTest(ViewsTestBase):
    WARNING = "기록 파일에 읽지 못한 줄이 {}개 있다. 아래 결과는 확정이 아니다"

    def test_headings_start_at_second_level(self) -> None:
        titles = ("## 인계 체크포인트: " + WORK, "## 검토 묶음: " + WORK, "## 요약: " + WORK)
        for view, title in zip(ALL_VIEWS, titles):
            for broken in (0, 3):
                with self.subTest(view=view.__name__, broken=broken):
                    headings = [line for line in view(self.spec, RECORDS, broken=broken).splitlines()
                                if line.startswith("#")]
                    self.assertEqual(headings[0], title)
                    self.assertEqual([line for line in headings if not line.startswith("##")], [])
                    self.assertEqual([line for line in headings[1:] if not line.startswith("###")], [])

    def test_broken_lines_put_a_warning_on_top(self) -> None:
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                clean = view(self.spec, RECORDS)
                self.assertNotIn("읽지 못한 줄", clean)
                self.assertEqual(view(self.spec, RECORDS, broken=0), clean)
                warned = view(self.spec, RECORDS, broken=2)
                self.assertIn(self.WARNING.format(2), warned.splitlines()[0])
                self.assertTrue(warned.endswith(clean), "경고 말고는 달라지지 않는다")

    def test_truncated_ledger_line_is_not_silently_dropped(self) -> None:
        folder = tempfile.mkdtemp(prefix="forge-loop-views-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "ledger.jsonl")
        ledger.append(path, run("R-1", "TC-1", "pass", evidence="out/tc-1.log", by="tool"))
        whole = json.dumps(dict(run("R-2", "TC-1", "fail"), at="2026-01-01T00:00:00Z"), ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(whole[: len(whole) // 2])
        records, errors = ledger.read_with_errors(path)
        self.assertEqual(len(errors), 1)
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                self.assertIn(self.WARNING.format(1), view(self.spec, records, broken=len(errors)).splitlines()[0])


class RealLintTest(unittest.TestCase):
    PASSED = [GATE_PASS, run("R-1", ["TC-1", "TC-2", "TC-3"], "pass", evidence="out/all.log", by="tool"), LOOKED]

    def test_status_comes_from_lint_spec(self) -> None:
        spec = make_spec()
        status = spec_module.lint_spec(copy.deepcopy(spec))["status"]
        self.assertIn(f"상태: `{status}`", views.checkpoint(spec, RECORDS))

    def test_all_passed_and_recorded(self) -> None:
        summary = views.summary(make_spec(), self.PASSED)
        self.assertIn("TC 통과 3/3", summary)
        self.assertIn("채웠다", summary)
        self.assertNotIn("아직 끝나지 않았다", summary)

    def test_recheck_error_after_pass_is_not_reported_as_finished(self) -> None:
        records = self.PASSED + [run("R-2", "TC-1", "error", phase="recheck")]
        summary = views.summary(make_spec(), records)
        self.assertIn("TC 통과 3/3", summary)
        self.assertIn("아직 끝나지 않았다", summary)
        self.assertIn("재확인 미결: TC-1", section(summary, "### 사람 확인이 남은 것"))
        self.assertNotIn("채웠다", summary)

    def test_spec_without_approver_is_not_reported_as_finished(self) -> None:
        spec = make_spec()
        spec["meta"]["approved_by"] = ""
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(spec, self.PASSED)
                self.assertIn("아직 끝나지 않았다", text)
                self.assertIn("명세 상태가 `draft`다", text)
                self.assertNotIn("채웠다", text)
        self.assertIn("승인 없음", section(views.summary(spec, self.PASSED), "### 사람 확인이 남은 것"))

    def test_gate_fail_is_not_reported_as_finished(self) -> None:
        records = self.PASSED + [run("R-2", None, "fail", phase="gate", codes=["G002"])]
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(make_spec(), records)
                self.assertIn("아직 끝나지 않았다", text)
                self.assertIn("가장 최근 실행 전 검사가 실패했다", text)
                self.assertNotIn("채웠다", text)


def report_spec() -> dict:
    """끝 보고용 명세. 보고에 그대로 실리는 글은 한국어로만 적는다(도구 안의 낱말이 새는지 보기 위해)."""
    spec = make_spec()
    spec["acs"][0]["basis"] = "요구 문서 10번째 줄"
    spec["acs"][1]["basis"] = "요구 문서 12번째 줄"
    for tc in spec["tcs"]:
        tc["run"] = "" if tc["kind"] == "human" else "목록 검사 실행"
    spec["tcs"] += [
        {"id": "TC-4", "covers": ["AC-1"], "text": "있던 목록 검사", "type": "회귀", "kind": "unit",
         "run": "목록 검사 실행", "when": ["pr"], "row": "keep", "domain": "ui"},
        {"id": "TC-5", "covers": ["AC-3"], "text": "빈 목록 안내를 눈으로 본다", "type": "보기", "kind": "human",
         "run": "", "when": [], "row": "new", "domain": "ui"},
    ]
    return spec


def baseline_of(spec: dict, bid: str = "B-1", work: str = WORK) -> dict:
    criteria = {"goal": spec["meta"]["goal"], "acs": copy.deepcopy(spec["acs"]), "tcs": copy.deepcopy(spec["tcs"]),
                "constraints": list(spec["constraints"]), "scenarios": []}
    return {"kind": "baseline", "id": bid, "work": work, "spec": "v2", "seal": "0" * 12, "criteria": criteria}


def finding(fid: str, work: str = WORK, **extra) -> dict:
    record = {"kind": "finding", "id": fid, "work": work, "found_at": "self", "class": "impl"}
    record.update(extra)
    return record


def done_records(spec: dict) -> list:
    return [
        baseline_of(spec),
        GATE_WITH_FILES,
        run("R-1", "TC-1", "fail", phase="before-fix", by="tool", files=TEST_FILES),
        run("R-2", "TC-1", "pass", by="tool", evidence="증거/하나.txt"),
        run("R-3", "TC-2", "pass", by="tool", evidence="증거/둘.txt"),
        run("R-4", "TC-2", "pass", phase="recheck", by="tool", evidence="증거/재확인.txt", files=TEST_FILES),
        run("R-5", "TC-4", "pass", phase="regression", by="tool", evidence="증거/넷.txt"),
        run("R-6", "TC-3", "pass", by="agent", evidence=["증거/화면.png"], note="움직임이 끊기지 않았다"),
        run("R-7", "TC-5", "pass", by="agent", evidence="증거/안내.png"),
    ]


def without(records: list, *ids: str) -> list:
    return [record for record in records if record.get("id") not in ids]


def body(text: str, heading: str) -> list:
    return [line for line in section(text, heading).splitlines()[1:] if line]


class ReportTest(ViewsTestBase):
    DONE = "**판정: 끝났다**"
    TOOL = "### 확인 결과 (도구가 직접 돌린 것)"
    DIRECT = "### 에이전트가 직접 확인한 것"
    REVIEW = "### 따로 평가한 것"
    CHANGES = "### 중간에 기준이 바뀐 적"
    FINDINGS = "### 같이 고친 것과 새로 연 작업"
    WEAK = "### 확인이 약한 것"
    UNVERIFIED = "### 확인하지 못한 것"
    FILES = "### 고친 곳"
    NO_BASELINE = "- 없음 (처음 기준을 적어 둔 기록이 없어 대조하지 못했다)"

    def setUp(self) -> None:
        super().setUp()
        self.spec = report_spec()
        self.records = done_records(self.spec)

    def test_one_page_in_the_agreed_order(self) -> None:
        text = views.report(self.spec, self.records)
        lines = text.splitlines()
        self.assertEqual([line for line in lines if line.startswith("#")], [
            f"## 끝 보고: {WORK}", "### 답해 주실 것", "### 고쳐졌다고 본 기준", self.TOOL, self.DIRECT, self.REVIEW,
            self.CHANGES, self.FINDINGS, self.WEAK, self.UNVERIFIED, self.FILES,
        ])
        self.assertEqual(lines[:6], [
            f"## 끝 보고: {WORK}", "", f"- 요청: {self.spec['meta']['source']}", f"- 목표: {self.spec['meta']['goal']}",
            "", self.DONE,
        ])
        self.assertEqual(body(text, "### 고쳐졌다고 본 기준"), [
            "1. 삭제 뒤 목록에 그 항목이 없다 (근거: 요구 문서 10번째 줄)",
            "2. 삭제 뒤 건수가 1 줄어든다 (근거: 요구 문서 12번째 줄)",
            "3. 삭제 움직임이 자연스럽다 (근거: 없음)",
        ])

    def test_what_the_reader_must_answer_sits_right_under_the_verdict(self) -> None:
        self.assertEqual(body(views.report(self.spec, self.records), "### 답해 주실 것"), ["- 없음"])
        self.spec["questions"] = [{"id": "Q1", "blocking": False, "text": "빈 목록의 문구는 무엇인가", "answer": ""},
                                  {"id": "Q2", "blocking": False, "text": "답이 있는 질문", "answer": "그대로 둔다"}]
        records = self.records + [
            finding("F-4", summary="되살리는 길이 없음", handled="asked", question="되살리기가 필요한가"),
            finding("F-5", summary="같이 고친 것", handled="fixed-here"),
        ]
        self.assertEqual(body(views.report(self.spec, records), "### 답해 주실 것"), [
            "- Q1 (막지 않는 질문): 빈 목록의 문구는 무엇인가",
            "- F-4: 되살리기가 필요한가",
        ])

    def test_same_input_same_output_and_inputs_are_kept(self) -> None:
        spec, records = copy.deepcopy(self.spec), copy.deepcopy(self.records)
        first = views.report(spec, records, changed_files=["src/todo.js"])
        self.assertEqual(first, views.report(spec, records, changed_files=["src/todo.js"]))
        self.assertEqual((spec, records), (self.spec, self.records))
        mixed = OTHER_WORK_RECORDS + self.records
        self.assertEqual(views.report(self.spec, mixed), views.report(self.spec, self.records))

    def test_finished_is_said_only_when_the_records_say_so(self) -> None:
        self.assertIn(self.DONE, views.report(self.spec, self.records))
        cases = {
            "기록이 없다": [],
            "실행 전 검사가 없다": without(self.records, "R-0"),
            "TC 하나가 실패했다": self.records + [run("R-8", "TC-2", "fail", by="tool")],
            "재확인이 실패했다": self.records + [run("R-8", "TC-2", "fail", phase="recheck", by="tool")],
        }
        for why, records in cases.items():
            with self.subTest(why=why):
                text = views.report(self.spec, records)
                self.assertNotIn(self.DONE, text)
                verdict = next(line for line in text.splitlines() if line.startswith("**판정"))
                count = int(re.fullmatch(r"\*\*판정: 아직 끝나지 않았다\(이유 (\d+)개\)\*\*", verdict).group(1))
                start = text.splitlines().index(verdict)
                reasons = []
                for line in text.splitlines()[start + 1:]:
                    if not line.startswith("- "):
                        break
                    reasons.append(line)
                self.assertEqual(len(reasons), count)
                self.assertGreater(count, 0)

    def test_unread_ledger_lines_keep_it_unfinished(self) -> None:
        clean = views.report(self.spec, self.records)
        self.assertNotIn("읽지 못한 줄", clean)
        text = views.report(self.spec, self.records, broken=2)
        lines = text.splitlines()
        self.assertEqual(lines[0], "> 기록 파일에 읽지 못한 줄이 2개 있다. 아래 결과는 확정이 아니다")
        self.assertIn("**판정: 아직 끝나지 않았다(이유 1개)**", lines)
        self.assertIn("- 기록 파일에 읽지 못한 줄이 2개 있어 결과를 확정할 수 없다", lines)
        self.assertNotIn(self.DONE, text)

    def test_tool_results_tell_how_each_tc_was_proven(self) -> None:
        self.assertEqual(body(views.report(self.spec, self.records), self.TOOL), [
            "- TC-1 항목 1개 삭제 → 목록 길이 0: 고치기 전 실패 → 고친 뒤 통과",
            "- TC-2 항목 3개 중 1개 삭제 → 건수 2: 처음부터 통과 → 일부러 틀리게 바꿔 보니 테스트가 잡아냄",
            "- TC-4 있던 목록 검사(기존 테스트): 그대로 통과",
        ])
        failed = self.records + [run("R-8", "TC-1", "fail", by="tool"), run("R-9", "TC-4", "error", by="tool")]
        lines = body(views.report(self.spec, failed), self.TOOL)
        self.assertEqual(lines[0], "- TC-1 항목 1개 삭제 → 목록 길이 0: 실패")
        self.assertEqual(lines[2], "- TC-4 있던 목록 검사(기존 테스트): 오류")
        not_run = body(views.report(self.spec, without(self.records, "R-3", "R-4")), self.TOOL)
        self.assertEqual(not_run[1], "- TC-2 항목 3개 중 1개 삭제 → 건수 2: 미실행")

    def test_before_fix_fail_must_come_from_the_tool(self) -> None:
        for extra in ({}, {"by": "manual"}, {"by": "agent"}):
            with self.subTest(extra=extra):
                records = without(self.records, "R-1") + [run("R-1", "TC-1", "fail", phase="before-fix", **extra)]
                line = body(views.report(self.spec, records), self.TOOL)[0]
                self.assertNotIn("고치기 전 실패 →", line)

    def test_pass_without_proof_is_listed_as_weak_but_does_not_block(self) -> None:
        clean = views.report(self.spec, self.records)
        self.assertEqual(body(clean, self.WEAK), ["- 없음"])
        self.assertEqual(body(clean, self.UNVERIFIED), ["- 항목이 1000개일 때의 속도"],
                         "명세에 적어 둔 것은 도구가 찾은 약한 확인과 섞지 않고 적힌 대로 보인다")
        text = views.report(self.spec, without(self.records, "R-1", "R-4"))
        unproven = "통과(고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못함)"
        self.assertEqual(body(text, self.TOOL)[:2], [
            f"- TC-1 항목 1개 삭제 → 목록 길이 0: {unproven}",
            f"- TC-2 항목 3개 중 1개 삭제 → 건수 2: {unproven}",
        ])
        weak = body(text, self.WEAK)
        self.assertEqual(weak, ["- TC-1: 통과했지만 고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못했다",
                                "- TC-2: 통과했지만 고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못했다"])
        self.assertFalse(any(line.startswith("- TC-4") for line in weak), "있던 테스트는 증명을 따지지 않는다")
        self.assertIn(self.DONE, text)

    def test_weak_section_gathers_everything_a_reader_should_doubt(self) -> None:
        note = {"where": "검사/목록.검사:12", "pattern": "고정 대기", "reason": "움직임이 끝나기를 기다린다"}
        records = without(self.records, "R-0", "R-2", "R-5") + [
            run("R-0", None, "pass", phase="gate", allowed=[note], files=TEST_FILES),
            run("R-2", "TC-1", "pass", by="tool", evidence="증거/하나.txt", cmd="다른 명령", cmd_matches_spec=False),
            run("R-5", "TC-4", "pass", phase="regression", by="manual", evidence="눈으로 봤다"),
        ]
        text = views.report(self.spec, records)
        self.assertEqual(body(text, self.WEAK), [
            "- TC-1 (명령: 다른 명령): 명세의 실행 칸과 다른 명령으로 통과",
            "- TC-4: 도구가 돌린 기록이 아니라 손으로 적은 통과다",
            "- 허용한 금지 패턴: 검사/목록.검사:12 · `고정 대기` — 사유: 움직임이 끝나기를 기다린다",
        ])
        self.assertIn("- TC-4 있던 목록 검사(기존 테스트): 그대로 통과 — 도구가 돌린 기록이 아니다", body(text, self.TOOL))
        self.spec["unverified"] = ["없음"]
        self.assertEqual(body(views.report(self.spec, self.records), self.UNVERIFIED), ["- 없음"])

    def test_direct_check_by_agent_shows_evidence(self) -> None:
        self.assertEqual(body(views.report(self.spec, self.records), self.DIRECT), [
            "- TC-3 삭제 움직임을 눈으로 본다: 확인함 (증거: 증거/화면.png) 움직임이 끊기지 않았다",
            "- TC-5 빈 목록 안내를 눈으로 본다: 확인함 (증거: 증거/안내.png)",
        ])
        for extra in ({}, {"by": "manual"}):
            with self.subTest(extra=extra):
                records = without(self.records, "R-7") + [run("R-7", "TC-5", "pass", evidence="증거/안내.png", **extra)]
                line = body(views.report(self.spec, records), self.DIRECT)[1]
                self.assertIn("확인함(에이전트가 아니라 손으로 적은 기록) (증거: 증거/안내.png)", line)

    def test_a_command_run_by_the_tool_is_not_shown_as_a_direct_check(self) -> None:
        records = without(self.records, "R-7") + [
            run("R-7", "TC-5", "pass", evidence="증거/명령 출력.txt", by="tool", cmd="/usr/bin/true")]
        text = views.report(self.spec, records)
        self.assertEqual(body(text, self.DIRECT)[1], "- TC-5 빈 목록 안내를 눈으로 본다: 아직 확인하지 않음")
        self.assertIn("- 직접 확인이 남은 TC: TC-5", text.splitlines())
        self.assertNotIn(self.DONE, text)

    def test_direct_check_whose_evidence_is_gone_says_so(self) -> None:
        text = views.report(self.spec, self.records, bad_evidence=["R-7"])
        lines = body(text, self.DIRECT)
        self.assertEqual(lines[0], "- TC-3 삭제 움직임을 눈으로 본다: 확인함 (증거: 증거/화면.png) 움직임이 끊기지 않았다")
        self.assertIn("- TC-5 빈 목록 안내를 눈으로 본다: 증거가 없어졌거나 바뀜", lines[1])
        self.assertNotIn("확인함", lines[1])
        self.assertIn("**판정: 아직 끝나지 않았다(이유 1개)**", text)
        self.assertIn("- 직접 확인의 증거 파일이 없어졌거나 바뀌었다: TC-5", text.splitlines())
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                other = view(self.spec, self.records, bad_evidence=["R-7"])
                self.assertIn("TC-5(증거가 없어졌거나 바뀜)", other)
                self.assertIn("아직 끝나지 않았다", other)

    def test_recheck_that_could_not_run_is_not_said_to_have_missed(self) -> None:
        could_not = without(self.records, "R-4") + [
            run("R-4", "TC-2", "error", phase="recheck", by="tool", evidence="증거/재확인.txt", files=TEST_FILES)]
        line = body(views.report(self.spec, could_not), self.TOOL)[1]
        self.assertEqual(line, "- TC-2 항목 3개 중 1개 삭제 → 건수 2: 통과(틀리게 바꿔 보는 확인을 돌리지 못함)")
        self.assertNotIn("잡지 못함", line)
        missed = without(self.records, "R-4") + [
            run("R-4", "TC-2", "fail", phase="recheck", by="tool", evidence="증거/재확인.txt", files=TEST_FILES)]
        line = body(views.report(self.spec, missed), self.TOOL)[1]
        self.assertEqual(line, "- TC-2 항목 3개 중 1개 삭제 → 건수 2: 통과(일부러 틀리게 바꿔도 테스트가 잡지 못함)")

    def test_proof_seen_with_another_test_file_is_not_reported_as_proof(self) -> None:
        rewritten = run("R-8", None, "pass", phase="gate", files={"검사/목록.검사": "f" * 16})
        lines = body(views.report(self.spec, self.records + [rewritten]), self.TOOL)
        unproven = "통과(고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못함)"
        self.assertEqual(lines[:2], [f"- TC-1 항목 1개 삭제 → 목록 길이 0: {unproven}",
                                     f"- TC-2 항목 3개 중 1개 삭제 → 건수 2: {unproven}"])

    def test_changed_files_between_two_points_say_what_they_leave_out(self) -> None:
        text = views.report(self.spec, self.records, changed_files=["src/목록.js"], until=True)
        self.assertEqual(body(text, "### 고친 곳"), [
            "- src/목록.js", "- (비교한 두 시점 사이에 바뀐 파일이다. 그 뒤에 바뀐 것과 커밋하지 않은 것은 나오지 않는다)"])
        open_ended = views.report(self.spec, self.records, changed_files=["src/목록.js"])
        self.assertEqual(body(open_ended, "### 고친 곳")[1],
                         "- (비교한 시점 뒤에 바뀐 파일 전부다. 이어서 한 다른 작업의 파일도 함께 나온다)")

    def test_missing_direct_check_is_not_finished(self) -> None:
        text = views.report(self.spec, without(self.records, "R-7"))
        self.assertEqual(body(text, self.DIRECT)[1], "- TC-5 빈 목록 안내를 눈으로 본다: 아직 확인하지 않음")
        self.assertIn("**판정: 아직 끝나지 않았다(이유 1개)**", text)
        self.assertIn("- 직접 확인이 남은 TC: TC-5", text.splitlines())
        self.assertFalse(any(line.startswith("- TC-5") for line in body(text, self.TOOL)), "직접 확인은 도구 절에 넣지 않는다")

    def test_blocked_or_failed_direct_check_says_so(self) -> None:
        blocked = without(self.records, "R-7") + [run("R-7", "TC-5", "blocked", by="agent", note="화면을 띄울 수 없었다")]
        text = views.report(self.spec, blocked)
        self.assertEqual(body(text, self.DIRECT)[1], "- TC-5 빈 목록 안내를 눈으로 본다: 확인하지 못함 — 화면을 띄울 수 없었다")
        self.assertIn("- 직접 확인을 하지 못한 TC: TC-5", text.splitlines())
        self.assertNotIn(self.DONE, text)
        bare = without(self.records, "R-7") + [run("R-7", "TC-5", "blocked", by="agent")]
        self.assertIn("확인하지 못함 — (이유가 적히지 않음)", body(views.report(self.spec, bare), self.DIRECT)[1])
        failed = without(self.records, "R-7") + [
            run("R-7", "TC-5", "fail", by="agent", evidence="증거/안내.png", note="안내가 없다")]
        text = views.report(self.spec, failed)
        self.assertEqual(body(text, self.DIRECT)[1],
                         "- TC-5 빈 목록 안내를 눈으로 본다: 확인했더니 실패 (증거: 증거/안내.png) 안내가 없다")
        self.assertIn("- 직접 확인에서 실패한 TC: TC-5", text.splitlines())
        self.assertNotIn(self.DONE, text)

    def test_spec_without_direct_checks_says_none(self) -> None:
        self.spec["tcs"] = [tc for tc in self.spec["tcs"] if tc["kind"] != "human"]
        self.assertEqual(body(views.report(self.spec, self.records), self.DIRECT), ["- 없음"])

    def test_criteria_changed_after_the_first_look_are_shown(self) -> None:
        self.assertEqual(body(views.report(self.spec, self.records), self.CHANGES), ["- 없음"])
        self.spec["tcs"][1]["text"] = "항목 3개 중 2개 삭제 → 건수 1"
        self.spec["tcs"][0]["run"] = "다른 검사 실행"
        self.spec["tcs"] = self.spec["tcs"][:4] + [dict(self.spec["tcs"][3], id="TC-6", text="새로 넣은 검사")]
        self.spec["meta"]["goal"] = "할 일을 지우면 목록이 바로 바뀐다"
        self.assertEqual(body(views.report(self.spec, self.records), self.CHANGES), [
            "- 목표: 「할 일을 지우면 목록과 건수가 바로 바뀐다」 → 「할 일을 지우면 목록이 바로 바뀐다」",
            "- TC-1: 「항목 1개 삭제 → 목록 길이 0 (실행: 목록 검사 실행)」 → 「항목 1개 삭제 → 목록 길이 0 (실행: 다른 검사 실행)」",
            "- TC-2: 「항목 3개 중 1개 삭제 → 건수 2」 → 「항목 3개 중 2개 삭제 → 건수 1」",
            "- TC-5: 빠짐 「빈 목록 안내를 눈으로 본다」",
            "- TC-6: 새로 더해짐 「새로 넣은 검사」",
        ])

    def test_without_a_first_look_there_is_nothing_to_compare(self) -> None:
        self.spec["tcs"][1]["text"] = "항목 3개 중 2개 삭제 → 건수 1"
        for why, records in {
            "처음 기준의 기록이 없다": without(self.records, "B-1"),
            "다른 작업의 것뿐이다": without(self.records, "B-1") + [baseline_of(report_spec(), work=OTHER)],
        }.items():
            with self.subTest(why=why):
                self.assertEqual(body(views.report(self.spec, records), self.CHANGES), [self.NO_BASELINE])

    def test_findings_say_how_each_was_handled(self) -> None:
        self.assertEqual(body(views.report(self.spec, self.records), self.FINDINGS), ["- 없음"])
        records = self.records + [
            finding("F-2", summary="빈 목록에서 건수가 음수", handled="fixed-here"),
            finding("F-3", note="정렬 뒤 삭제하면 다른 항목이 지워짐", handled="new-work", new_work="W-20260103-sort-delete"),
            finding("F-4", actual="지운 항목을 되살리는 길이 없음", handled="asked", question="되살리기가 필요한가"),
            finding("F-5", summary="글자가 잘림", handled="none"),
            finding("F-6", summary="처리 칸이 없는 것"),
            finding("F-7", handled="new-work"),
            finding("F-8", work=OTHER, summary="다른 작업의 결함", handled="fixed-here"),
            finding("F-9", work="", summary="작업 번호가 없는 결함", handled="fixed-here"),
        ]
        self.assertEqual(body(views.report(self.spec, records), self.FINDINGS), [
            "- F-2 빈 목록에서 건수가 음수: 이 작업에서 같이 고침",
            "- F-3 정렬 뒤 삭제하면 다른 항목이 지워짐: 새 작업 W-20260103-sort-delete로 이어서 함(그 작업의 끝 보고를 따로 본다)",
            "- F-4 지운 항목을 되살리는 길이 없음: 기준이 없어 고치지 않음. 답해 주실 것: 되살리기가 필요한가",
            "- F-5 글자가 잘림: 처리하지 않음",
            "- F-6 처리 칸이 없는 것: 어떻게 처리했는지 적히지 않음",
            "- F-7 (요약이 적히지 않음): 새 작업으로 이어서 함(작업 번호가 적히지 않음)",
        ])

    def test_changed_files_are_listed(self) -> None:
        self.assertEqual(body(views.report(self.spec, self.records, changed_files=[]), self.FILES), ["- 없음"])
        self.assertEqual(body(views.report(self.spec, self.records), self.FILES),
                         ["- 도구가 뽑지 못했다 (어느 시점과 비교할지 받지 못했거나 그 시점을 찾지 못했다)"],
                         "바뀐 파일을 알 수 없는 것을 「없음」이라고 적지 않는다")
        text = views.report(self.spec, self.records, changed_files=["src/todo.js", "src/count.js"])
        self.assertEqual(body(text, self.FILES), [
            "- src/todo.js", "- src/count.js",
            "- (비교한 시점 뒤에 바뀐 파일 전부다. 이어서 한 다른 작업의 파일도 함께 나온다)",
        ])

    def test_no_tool_words_reach_the_reader(self) -> None:
        note = {"where": "검사/목록.검사:12", "pattern": "고정 대기", "reason": "움직임이 끝나기를 기다린다"}
        changed = report_spec()
        changed["tcs"][0].update(kind="integration", row="keep", covers=["AC-2"])
        changed["acs"][0]["judge"] = "human"
        messy = without(self.records, "R-0", "R-7") + [
            run("R-0", None, "pass", phase="gate", allowed=[note]),
            run("R-7", "TC-5", "blocked", by="agent", note="화면을 띄울 수 없었다"),
            run("R-8", "TC-2", "flaky", by="tool"),
            run("R-9", "TC-4", "pass", phase="regression", by="manual", evidence="증거/넷.txt"),
            finding("F-2", summary="빈 목록에서 건수가 음수", handled="fixed-here"),
            finding("F-3", summary="정렬 뒤 삭제", handled="new-work", new_work="W-20260103-sort-delete"),
            finding("F-4", summary="되살리기", handled="asked", question="되살리기가 필요한가"),
            finding("F-5", summary="글자가 잘림", handled="none"),
        ]
        texts = {"다 끝난 것": views.report(self.spec, self.records, changed_files=["고친/파일"])}
        for status in ("draft", "blocked", "invalid", "unknown"):
            self.lint_result = {"status": status, "errors": [], "warnings": []}
            texts[status] = views.report(changed, messy, broken=1, changed_tests=["검사/목록.검사"])
            texts[status + " · 기록 없음"] = views.report(changed, [])
        self.lint_result = {"status": "ready", "errors": [], "warnings": []}
        broke = dict(run("R-10", "TC-2", "fail", by="tool"), seal=spec_module.fingerprint(self.spec))
        reviewed = {
            "평가: 아직 안 함": [],
            "평가: 고칠 것 없음": [review("V-1", self.spec)],
            "평가: 고칠 것이 나옴": [review("V-1", self.spec, "fail", findings=2)],
            "평가: 고치고 다시 평가받음": [review("V-1", self.spec, "fail"), review("V-2", self.spec)],
            "평가: 하지 못함": [review("V-1", self.spec, "blocked", note="평가자를 띄울 수 없었다", evidence=None)],
            "평가: 한 뒤에 실패가 나옴": [review("V-1", self.spec), broke],
            "평가: 한 뒤에 기준이 바뀜": [review("V-1", changed)],
        }
        for why, more in reviewed.items():
            texts[why] = views.report(self.spec, self.records + more, review_from_grade=1)
            texts[why + " · 요구하지 않음"] = views.report(self.spec, self.records + more)
        other = report_spec()
        other["work_id"] = OTHER
        texts["여러 건 요약"] = views.overview([self.spec, other], messy + reviewed["평가: 고칠 것이 나옴"],
                                           broken=1, review_from_grade=1)
        texts["여러 건 요약 · 다 끝난 것"] = views.overview([self.spec], self.records + [review("V-1", self.spec)],
                                                    review_from_grade=1)
        hidden = ("gate", "seal", "readiness", "before-fix", "after-fix", "recheck", "regression", "baseline",
                  "draft", "ready", "blocked", "invalid", "unknown", "manual", "agent", "tool", "human", "machine",
                  "pass", "fail", "flaky", "proof", "unproven", "fixed-here", "new-work", "asked", "none",
                  "integration", "keep", "expect-changed", "criteria", "direct")
        for why, text in texts.items():
            with self.subTest(why=why):
                lowered = text.lower()
                for word in hidden:
                    self.assertNotIn(word, lowered)
                # 작업·TC·결함 번호와 증거 파일의 확장자는 기록에서 온 이름이다. 그 밖의 영어 낱말은 없어야 한다.
                # `TC`·`AC`는 명세에 사람이 적는 번호의 이름이라 남긴다.
                # 요청 원본은 사람이 한 말이나 문서 이름을 그대로 옮긴 줄이라 뺀다.
                rest = "\n".join(line for line in text.splitlines() if not line.startswith("- 요청: "))
                rest = re.sub(r"\b(?:TC|AC|F|W)-[\w-]+", "", rest)
                rest = re.sub(r"증거/\S+?\.(?:png|txt)", "", rest)
                # 승인 확인 코드는 명세에서 뽑은 값이다(사람이 승인 칸에 그대로 옮겨 적는다).
                rest = re.sub(r"승인 확인 코드: #[0-9a-f]{12}", "", rest)
                self.assertEqual([word for word in re.findall(r"[A-Za-z]{2,}", rest) if word not in ("TC", "AC")], [])
        self.assertIn("작업 명세가 아직 준비되지 않았다: 사람의 승인이 없거나, 승인한 뒤에 기준이 바뀌었다", texts["draft"])
        self.assertIn("- TC-1: 「항목 1개 삭제 → 목록 길이 0 (종류: 단위, 줄: 새로 만듦, 덮는 AC: AC-1)」 → "
                      "「항목 1개 삭제 → 목록 길이 0 (종류: 통합, 줄: 그대로 돌림, 덮는 AC: AC-2)」", texts["draft"])
        self.assertIn("- AC-1: 「삭제 뒤 목록에 그 항목이 없다 (판정: 기계)」 → 「삭제 뒤 목록에 그 항목이 없다 (판정: 사람)」",
                      texts["draft"])


class LightFlowInOtherViewsTest(ViewsTestBase):
    EVERY_VIEW = ALL_VIEWS + (views.report,)

    def setUp(self) -> None:
        super().setUp()
        self.spec = report_spec()
        self.records = done_records(self.spec)

    def test_approval_from_grade_reaches_lint_and_readiness(self) -> None:
        for view in self.EVERY_VIEW:
            with self.subTest(view=view.__name__):
                self.grade_calls.clear()
                view(self.spec, self.records)
                self.assertEqual(set(self.grade_calls), {0})
                self.assertGreaterEqual(len(self.grade_calls), 2, "보기와 지표가 같은 값으로 검사한다")
                self.grade_calls.clear()
                view(self.spec, self.records, approval_from_grade=2)
                self.assertEqual(set(self.grade_calls), {2})

    def test_every_view_shows_who_checked_directly(self) -> None:
        records = without(self.records, "R-7")
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                text = view(self.spec, records)
                self.assertIn("- 직접 확인하는 TC: TC-3(에이전트가 확인함), TC-5(아직 확인하지 않음)", text)
                self.assertIn("직접 확인이 남은 TC: TC-5", text)
                self.assertIn("아직 끝나지 않았다", text)
                self.assertNotIn("사람이 확인하는 TC", text)
        states = {
            "손으로 적은 확인": run("R-7", "TC-5", "pass", by="manual", evidence="증거/안내.png"),
            "확인에서 실패": run("R-7", "TC-5", "fail", by="agent"),
            "확인하지 못함": run("R-7", "TC-5", "blocked", by="agent", note="화면을 띄울 수 없었다"),
        }
        for state, record in states.items():
            with self.subTest(state=state):
                self.assertIn(f"TC-5({state})", views.summary(self.spec, records + [record]))

    def test_spec_without_direct_checks_shows_none(self) -> None:
        self.spec["tcs"] = [tc for tc in self.spec["tcs"] if tc["kind"] != "human"]
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                self.assertIn("- 직접 확인하는 TC: 없음", view(self.spec, self.records))

    def test_review_packet_names_checker_and_evidence(self) -> None:
        lines = body(views.review_packet(self.spec, self.records), "#### 직접 확인하는 TC")
        self.assertEqual(lines, [
            "- TC-3 (통과) — 삭제 움직임을 눈으로 본다 · 확인: 에이전트가 확인함 · 증거: 증거/화면.png · 메모: 움직임이 끊기지 않았다",
            "- TC-5 (통과) — 빈 목록 안내를 눈으로 본다 · 확인: 에이전트가 확인함 · 증거: 증거/안내.png",
        ])
        lines = body(views.review_packet(self.spec, without(self.records, "R-7")), "#### 직접 확인하는 TC")
        self.assertEqual(lines[1], "- TC-5 (미실행) — 빈 목록 안내를 눈으로 본다 · 확인: 아직 확인하지 않음 · 증거: 없음")

    def test_every_view_shows_criteria_changes(self) -> None:
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                self.assertIn("- 처음 기준에서 바뀐 것: 없음", view(self.spec, self.records).splitlines())
                self.assertIn("- 처음 기준에서 바뀐 것: 없음(처음 기준을 적어 둔 기록이 없어 대조하지 못함)",
                              view(self.spec, without(self.records, "B-1")).splitlines())
        self.spec["tcs"][1]["text"] = "항목 3개 중 2개 삭제 → 건수 1"
        self.spec["constraints"] = []
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__, changed=True):
                self.assertIn("- 처음 기준에서 바뀐 것: TC-2, 제약", view(self.spec, self.records).splitlines())
        packet = views.review_packet(self.spec, self.records)
        self.assertEqual(body(packet, "#### 처음 기준에서 바뀐 것"), [
            "- TC-2: 「항목 3개 중 1개 삭제 → 건수 2」 → 「항목 3개 중 2개 삭제 → 건수 1」",
            "- 제약: 빠짐 「기존 테스트의 단언을 바꾸지 않는다」",
        ])
        self.assertIn("- 처음 기준에서 바뀐 것: TC-2, 제약",
                      section(views.summary(self.spec, self.records), "### 사람 확인이 남은 것"))
        unchanged = views.summary(report_spec(), self.records)
        self.assertNotIn("처음 기준에서 바뀐 것", section(unchanged, "### 사람 확인이 남은 것"))

    def test_next_step_for_a_missing_direct_check(self) -> None:
        text = views.checkpoint(self.spec, without(self.records, "R-7"))
        self.assertIn("직접 확인하고 증거를 남긴다: TC-5", section(text, "### 다음 한 단계"))
        self.assertNotIn("직접 확인하고 증거를 남긴다", views.checkpoint(self.spec, self.records))


def review(vid: str, spec: dict, outcome: str = "pass", work: str = WORK, **extra) -> dict:
    """`forge-loop review`가 남기는 기록처럼, 평가한 시점의 기준 내용을 함께 적는다."""
    record = {"kind": "review", "id": vid, "work": work, "spec": "v2", "seal": spec_module.fingerprint(spec),
              "outcome": outcome, "reviewer": "다른 문맥의 평가자", "note": "원인을 고쳤고 주변도 그대로다",
              "evidence": ["증거/평가.txt"]}
    record.update(extra)
    return {key: value for key, value in record.items() if value is not None}


class ReviewInViewsTest(ViewsTestBase):
    HEAD = "### 따로 평가한 것"
    DONE = "**판정: 끝났다**"
    STALE_LINE = "- 다시 평가해야 함 (평가한 뒤에 기준이 바뀌었거나 실패가 나왔다)"

    def setUp(self) -> None:
        super().setUp()
        self.spec = report_spec()
        self.records = done_records(self.spec)

    def report(self, *more: dict, grade=1) -> str:
        return views.report(self.spec, self.records + list(more), review_from_grade=grade)

    def test_section_sits_between_direct_checks_and_criteria_changes(self) -> None:
        headings = [line for line in self.report().splitlines() if line.startswith("### ")]
        at = headings.index(self.HEAD)
        self.assertEqual((headings[at - 1], headings[at + 1]), ("### 에이전트가 직접 확인한 것", "### 중간에 기준이 바뀐 적"))

    def test_profile_that_asks_for_no_review_says_so_and_is_finished(self) -> None:
        for text in (views.report(self.spec, self.records), self.report(grade=None)):
            self.assertEqual(body(text, self.HEAD), ["- 하지 않음 (이 프로젝트 설정은 따로 평가를 요구하지 않는다)"])
            self.assertIn(self.DONE, text)

    def test_work_below_the_review_grade_says_this_grade_needs_none(self) -> None:
        text = self.report(grade=2)
        self.assertEqual(body(text, self.HEAD), ["- 하지 않음 (이 등급의 작업은 따로 평가를 요구하지 않는다)"])
        self.assertNotIn("이 프로젝트 설정은 따로 평가를 요구하지 않는다", text, "설정은 평가를 요구한다. 이 등급이 아닐 뿐이다")
        self.assertIn(self.DONE, text)
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                self.assertIn("- 따로 평가: 하지 않음(이 등급의 작업은 따로 평가를 요구하지 않는다)",
                              view(self.spec, self.records, review_from_grade=2).splitlines())

    def test_review_whose_paper_is_gone_must_be_done_again(self) -> None:
        text = views.report(self.spec, self.records + [review("V-1", self.spec)], review_from_grade=1,
                            bad_evidence=["V-1"])
        self.assertEqual(len(body(text, self.HEAD)), 1)
        self.assertIn("- 다시 평가해야 함 (증거가 없어졌거나 바뀜", body(text, self.HEAD)[0])
        self.assertIn("**판정: 아직 끝나지 않았다(이유 1개)**\n- 따로 평가의 증거 파일이 없어졌거나 바뀌었다. 다시 평가한다\n", text)
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                other = view(self.spec, self.records + [review("V-1", self.spec)], review_from_grade=1,
                             bad_evidence=["V-1"])
                self.assertIn("- 따로 평가: 다시 평가해야 함(증거가 없어졌거나 바뀜)", other.splitlines())

    def test_a_pass_written_without_a_review_paper_is_not_shown_as_a_review(self) -> None:
        for outcome in ("pass", "fail"):
            with self.subTest(outcome=outcome):
                text = self.report(review("V-1", self.spec, outcome, evidence=None, note="고칠 것 없다고 적음"))
                self.assertEqual(body(text, self.HEAD), ["- 평가하지 못함 — 평가 글이 없는 기록이라 평가로 세지 않는다"])
                self.assertIn("- 따로 평가하지 못했다", text.splitlines())
                self.assertNotIn(self.DONE, text)

    def test_needed_but_not_done_yet_keeps_the_report_unfinished(self) -> None:
        text = self.report()
        self.assertEqual(body(text, self.HEAD), ["- 아직 평가하지 않음"])
        self.assertIn("**판정: 아직 끝나지 않았다(이유 1개)**\n- 따로 평가하지 않았다\n", text)

    def test_passing_review_names_the_reviewer_the_paper_and_the_note(self) -> None:
        text = self.report(review("V-1", self.spec))
        self.assertEqual(body(text, self.HEAD), [
            "- 평가함 — 다른 문맥의 평가자: 고칠 것 없음 (평가 글: 증거/평가.txt) 원인을 고쳤고 주변도 그대로다",
        ])
        self.assertIn(self.DONE, text)
        two = self.report(review("V-1", self.spec, evidence=["증거/평가.txt", "증거/둘째.txt"]))
        self.assertIn("(평가 글: 증거/평가.txt, 증거/둘째.txt)", section(two, self.HEAD))

    def test_findings_are_said_and_keep_it_unfinished(self) -> None:
        text = self.report(review("V-1", self.spec, "fail", note="같은 원인이 정렬에도 남았다", findings=1))
        self.assertEqual(body(text, self.HEAD), [
            "- 평가에서 고칠 것이 나옴 — 다른 문맥의 평가자: 고칠 것 1건 (평가 글: 증거/평가.txt) 같은 원인이 정렬에도 남았다",
        ])
        three = self.report(review("V-1", self.spec, "fail", note="같은 원인이 정렬에도 남았다", findings=3))
        self.assertIn("다른 문맥의 평가자: 고칠 것 3건 (평가 글:", body(three, self.HEAD)[0])
        for findings in (None, 0):
            with self.subTest(findings=findings):
                uncounted = self.report(review("V-1", self.spec, "fail", note="같은 원인이 정렬에도 남았다",
                                               findings=findings))
                self.assertEqual(body(uncounted, self.HEAD), [
                    "- 평가에서 고칠 것이 나옴 — 다른 문맥의 평가자 (평가 글: 증거/평가.txt) 같은 원인이 정렬에도 남았다",
                ])
        self.assertIn("**판정: 아직 끝나지 않았다(이유 1개)**\n- 따로 평가에서 고칠 것이 나왔고 다시 평가받지 않았다\n", text)

    def test_review_passed_after_fixing_tells_how_many_rounds_it_took(self) -> None:
        found = review("V-1", self.spec, "fail", note="같은 원인이 정렬에도 남았다")
        text = self.report(found, review("V-2", self.spec))
        self.assertEqual(body(text, self.HEAD), [
            "- 평가함 — 다른 문맥의 평가자: 고칠 것 없음 (평가 글: 증거/평가.txt) 원인을 고쳤고 주변도 그대로다",
            "- 앞선 평가 1번에서 고칠 것이 나와 고친 뒤 다시 평가받았다",
        ])
        self.assertIn(self.DONE, text)
        thrice = self.report(found, review("V-2", self.spec, "fail"), review("V-3", self.spec))
        self.assertEqual(body(thrice, self.HEAD)[1], "- 앞선 평가 2번에서 고칠 것이 나와 고친 뒤 다시 평가받았다")
        still_open = self.report(found, review("V-2", self.spec, "fail"))
        self.assertEqual(len(body(still_open, self.HEAD)), 1, "다시 평가받아 통과한 것이 아니면 그렇게 적지 않는다")

    def test_review_that_could_not_be_done_gives_the_reason(self) -> None:
        text = self.report(review("V-1", self.spec, "blocked", note="평가자를 띄울 수 없었다", evidence=None))
        self.assertEqual(body(text, self.HEAD), ["- 평가하지 못함 — 평가자를 띄울 수 없었다"])
        self.assertIn("- 따로 평가하지 못했다", text)

    def test_failure_or_changed_criteria_after_the_review_ask_for_another(self) -> None:
        broke = dict(run("R-8", "TC-2", "fail", by="tool"), seal=spec_module.fingerprint(self.spec))
        text = self.report(review("V-1", self.spec), broke)
        self.assertEqual(body(text, self.HEAD), [self.STALE_LINE])
        self.assertIn("- 평가한 뒤에 기준이 바뀌었거나 실패가 나왔다. 다시 평가한다", text)

        passed = review("V-1", self.spec)
        self.spec["tcs"][1]["text"] = "항목 3개 중 2개 삭제 → 건수 1"
        text = self.report(passed)
        self.assertEqual(body(text, self.HEAD), [self.STALE_LINE])
        self.assertNotIn(self.DONE, text)
        again = self.report(passed, review("V-2", self.spec))
        self.assertIn("- 평가함 — 다른 문맥의 평가자: 고칠 것 없음", section(again, self.HEAD))

    def test_review_not_asked_for_is_shown_but_does_not_hold_the_verdict(self) -> None:
        text = self.report(review("V-1", self.spec, "fail", note="같은 원인이 정렬에도 남았다"), grade=None)
        self.assertIn("- 평가에서 고칠 것이 나옴 — 다른 문맥의 평가자", section(text, self.HEAD))
        self.assertIn(self.DONE, text)

    def test_review_of_other_work_is_not_shown(self) -> None:
        text = self.report(review("V-1", self.spec, work=OTHER))
        self.assertEqual(body(text, self.HEAD), ["- 아직 평가하지 않음"])

    def test_other_views_carry_one_line_for_the_review(self) -> None:
        broke = dict(run("R-8", "TC-2", "fail", by="tool"), seal=spec_module.fingerprint(self.spec))
        cases = {
            "아직 평가하지 않음": ([], 1),
            "하지 않음(이 프로젝트 설정은 따로 평가를 요구하지 않는다)": ([], None),
            "평가함(고칠 것 없음)": ([review("V-1", self.spec)], 1),
            "고칠 것이 나옴(고친 뒤 다시 평가받아야 함)": ([review("V-1", self.spec, "fail")], 1),
            "평가하지 못함": ([review("V-1", self.spec, "blocked")], 1),
            "다시 평가해야 함(평가한 뒤에 기준이 바뀌었거나 실패가 나왔다)": ([review("V-1", self.spec), broke], 1),
        }
        for words, (more, grade) in cases.items():
            for view in ALL_VIEWS:
                with self.subTest(words=words, view=view.__name__):
                    text = view(self.spec, self.records + more, review_from_grade=grade)
                    self.assertIn(f"- 따로 평가: {words}", text.splitlines())

    def test_other_views_do_not_call_it_finished_while_the_review_is_open(self) -> None:
        for view in ALL_VIEWS:
            with self.subTest(view=view.__name__):
                waiting = view(self.spec, self.records, review_from_grade=1)
                self.assertIn("- 판정: 아직 끝나지 않았다 (이유 1개)", waiting)
                self.assertIn("  - 따로 평가하지 않았다", waiting)
                closed = view(self.spec, self.records + [review("V-1", self.spec)], review_from_grade=1)
                self.assertNotIn("아직 끝나지 않았다", closed)
        checkpoint = views.checkpoint(self.spec, self.records, review_from_grade=1)
        self.assertIn("끝내지 못하는 이유부터 푼다: 따로 평가하지 않았다", section(checkpoint, "### 다음 한 단계"))

    def test_summary_lists_an_open_review_among_what_is_left(self) -> None:
        left = "### 사람 확인이 남은 것"
        self.assertIn("- 따로 평가: 아직 평가하지 않음", section(views.summary(self.spec, self.records, review_from_grade=1), left))
        closed = views.summary(self.spec, self.records + [review("V-1", self.spec)], review_from_grade=1)
        self.assertNotIn("따로 평가", section(closed, left))
        self.assertNotIn("따로 평가", section(views.summary(self.spec, self.records), left))


class OverviewTest(ViewsTestBase):
    OTHER_GOAL = "주문 합계가 맞게 나온다"

    def setUp(self) -> None:
        super().setUp()
        self.spec = report_spec()
        self.other = report_spec()
        self.other["work_id"] = OTHER
        self.other["meta"]["goal"] = self.OTHER_GOAL
        self.records = done_records(self.spec)

    def other_done(self) -> list:
        return [dict(record, id=f"{record['id']}-b", work=OTHER) for record in done_records(self.other)]

    def test_one_done_and_one_not_in_the_agreed_text(self) -> None:
        self.assertEqual(views.overview([self.spec, self.other], self.records), "\n".join([
            "## 여러 건 요약: 끝난 것 1 / 전체 2",
            "",
            f"- {WORK} — 할 일을 지우면 목록과 건수가 바로 바뀐다: 끝났다",
            f"- {OTHER} — {self.OTHER_GOAL}: 아직 끝나지 않았다(이유 3개)",
            "  - 실행 전 검사 기록이 없다",
            "  - 통과하지 않은 TC: TC-1, TC-2, TC-4",
            "  - 직접 확인이 남은 TC: TC-3, TC-5",
            "",
            "### 답해 주실 것",
            "- 없음",
            "",
        ]))

    def test_all_done(self) -> None:
        text = views.overview([self.spec, self.other], self.records + self.other_done())
        self.assertEqual(text.splitlines()[:4], [
            "## 여러 건 요약: 끝난 것 2 / 전체 2", "",
            f"- {WORK} — 할 일을 지우면 목록과 건수가 바로 바뀐다: 끝났다",
            f"- {OTHER} — {self.OTHER_GOAL}: 끝났다",
        ])

    def test_what_must_be_answered_is_gathered_with_the_work_number(self) -> None:
        self.spec["questions"] = [{"id": "Q1", "blocking": False, "text": "빈 목록의 문구는 무엇인가", "answer": ""},
                                  {"id": "Q2", "blocking": False, "text": "답이 있는 질문", "answer": "그대로 둔다"}]
        records = self.records + self.other_done() + [
            finding("F-4", work=OTHER, summary="되살리는 길이 없음", handled="asked", question="되살리기가 필요한가"),
            finding("F-5", work=OTHER, summary="같이 고친 것", handled="fixed-here"),
        ]
        text = views.overview([self.spec, self.other], records)
        self.assertEqual(body(text, "### 답해 주실 것"), [
            f"- {WORK} Q1 (막지 않는 질문): 빈 목록의 문구는 무엇인가",
            f"- {OTHER} F-4: 되살리기가 필요한가",
        ])
        for spec in (self.spec, self.other):
            asked = body(views.report(spec, records), "### 답해 주실 것")
            work = spec["work_id"]
            self.assertEqual([f"- {work} {line[2:]}" for line in asked],
                             [line for line in body(text, "### 답해 주실 것") if line.startswith(f"- {work} ")],
                             "끝 보고의 「답해 주실 것」과 같은 줄이다")

    def test_verdict_and_reasons_are_the_same_letters_as_each_end_report(self) -> None:
        broke = dict(run("R-8", "TC-2", "fail", by="tool"), seal=spec_module.fingerprint(self.spec))
        records = self.records + [review("V-1", self.spec), broke]
        rules = {"broken": 2, "review_from_grade": 1, "changed_tests": ["검사/목록.검사"]}
        text = views.overview([self.spec, self.other], records, broken=2, review_from_grade=1,
                              changed_tests=[["검사/목록.검사"], ["검사/목록.검사"]])
        lines = text.splitlines()
        for spec in (self.spec, self.other):
            report = views.report(spec, records, **rules).splitlines()
            at = next(index for index, line in enumerate(report) if line.startswith("**판정: "))
            verdict = report[at][len("**판정: "):-2]
            reasons = report[at + 1:report.index("", at)]
            self.assertGreater(len(reasons), 1)
            head = next(index for index, line in enumerate(lines) if line.startswith(f"- {spec['work_id']} — "))
            self.assertTrue(lines[head].endswith(f": {verdict}"), lines[head])
            self.assertEqual(lines[head + 1:head + 1 + len(reasons)], ["  " + reason for reason in reasons])

    def test_data_has_the_agreed_shape(self) -> None:
        records = self.records + [finding("F-4", summary="되살리는 길이 없음", handled="asked", question="되살리기가 필요한가")]
        self.assertEqual(views.overview_data([self.spec, self.other], records), {
            "done": 1, "total": 2,
            "works": [
                {"work": WORK, "goal": "할 일을 지우면 목록과 건수가 바로 바뀐다", "done": True, "reasons": [],
                 "asks": ["F-4: 되살리기가 필요한가"]},
                {"work": OTHER, "goal": self.OTHER_GOAL, "done": False,
                 "reasons": ["실행 전 검사 기록이 없다", "통과하지 않은 TC: TC-1, TC-2, TC-4",
                             "직접 확인이 남은 TC: TC-3, TC-5"],
                 "asks": []},
            ],
        })

    def test_each_work_is_judged_with_the_same_rules_as_its_report(self) -> None:
        waiting = views.overview_data([self.spec], self.records, review_from_grade=1)
        self.assertEqual((waiting["done"], waiting["works"][0]["reasons"]), (0, ["따로 평가하지 않았다"]))
        reviewed = views.overview_data([self.spec], self.records + [review("V-1", self.spec)], review_from_grade=1)
        self.assertEqual(reviewed["done"], 1)
        unread = views.overview_data([self.spec], self.records, broken=1)
        self.assertEqual(unread["works"][0]["reasons"], ["기록 파일에 읽지 못한 줄이 1개 있어 결과를 확정할 수 없다"])
        changed = views.overview_data([self.spec, self.other], self.records + self.other_done(),
                                      changed_tests=[[], ["검사/목록.검사"]])
        self.assertEqual([work["done"] for work in changed["works"]], [True, False],
                         "바뀐 테스트 파일은 그 건에만 걸린다")

    def test_same_input_same_output_and_inputs_are_kept(self) -> None:
        specs, records = [copy.deepcopy(self.spec), copy.deepcopy(self.other)], copy.deepcopy(self.records)
        first = views.overview(specs, records)
        self.assertEqual(first, views.overview(specs, records))
        self.assertEqual((specs, records), ([self.spec, self.other], self.records))

    def test_spec_without_a_goal_says_so(self) -> None:
        self.other["meta"]["goal"] = ""
        text = views.overview([self.other], [])
        self.assertIn(f"- {OTHER} — (목표가 적히지 않음): 아직 끝나지 않았다(이유 3개)", text)


class RecheckWordingTest(ViewsTestBase):
    TOOL = "### 확인 결과 (도구가 직접 돌린 것)"
    TEXT = "- TC-2 항목 3개 중 1개 삭제 → 건수 2: "

    def setUp(self) -> None:
        super().setUp()
        self.spec = report_spec()
        self.records = done_records(self.spec)

    def line(self, *rechecks: dict) -> str:
        return body(views.report(self.spec, without(self.records, "R-4") + list(rechecks)), self.TOOL)[1]

    def recheck(self, outcome: str, rid: str = "R-4") -> dict:
        return run(rid, "TC-2", outcome, phase="recheck", by="tool", evidence="증거/재확인.txt", files=TEST_FILES)

    def test_a_recheck_that_could_not_be_finished_is_not_said_to_have_missed(self) -> None:
        line = self.line(self.recheck("blocked"))
        self.assertEqual(line, self.TEXT + "통과(틀리게 바꿔 보는 확인을 끝내지 못함)")
        self.assertNotIn("잡지 못함", line)
        self.assertEqual(self.line(self.recheck("fail")), self.TEXT + "통과(일부러 틀리게 바꿔도 테스트가 잡지 못함)")

    def test_a_rerun_that_found_nothing_to_change_reads_as_not_confirmed(self) -> None:
        records = without(self.records, "R-4") + [self.recheck("blocked"), self.recheck("no-target", "R-9")]
        text = views.report(self.spec, records)
        self.assertEqual(body(text, self.TOOL)[1],
                         self.TEXT + "통과(고치기 전에 실패하는지도, 틀리게 바꾸면 잡는지도 확인하지 못함)")
        self.assertIn("**판정: 끝났다**", text)
        self.assertIn("- TC-2: 통과했지만", section(text, "### 확인이 약한 것"))


class ApprovalAskTest(unittest.TestCase):
    """명세 상태는 실제 명세 검사에서 온다(승인 확인 코드도 그 명세의 것이다)."""

    ASKS = "### 답해 주실 것"

    def setUp(self) -> None:
        self.spec = report_spec()
        self.spec["meta"]["approved_by"] = ""
        self.code = "#" + spec_module.fingerprint(self.spec)
        self.ask = f"작업 명세를 승인해 주셔야 한다. 승인 확인 코드: {self.code}"

    def test_work_waiting_for_approval_is_asked_with_its_code(self) -> None:
        self.assertEqual(spec_module.lint_spec(copy.deepcopy(self.spec))["status"], "draft")
        self.assertEqual(body(views.report(self.spec, []), self.ASKS), [f"- {self.ask}"])
        text = views.overview([self.spec], [])
        self.assertEqual(text.split(self.ASKS + "\n", 1)[1].splitlines(), [f"- {WORK} {self.ask}"])
        self.assertEqual(views.overview_data([self.spec], [])["works"][0]["asks"], [self.ask])

    def test_approved_work_is_not_asked(self) -> None:
        self.assertEqual(body(views.report(report_spec(), []), self.ASKS), ["- 없음"])

    def test_work_blocked_by_a_question_shows_only_the_question(self) -> None:
        self.spec["questions"] = [{"id": "Q1", "blocking": True, "text": "몇 글자에서 자르는가", "answer": ""}]
        self.assertEqual(spec_module.lint_spec(copy.deepcopy(self.spec))["status"], "blocked")
        self.assertEqual(body(views.report(self.spec, []), self.ASKS), ["- Q1 (막는 질문): 몇 글자에서 자르는가"])


if __name__ == "__main__":
    unittest.main()
