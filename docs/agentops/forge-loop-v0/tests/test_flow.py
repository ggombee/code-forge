"""흐름 보기: 문서·산출물 연결, 기대 단계 대조, 상태와 다음 행동, 끝낼 때의 대조."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from forge_loop import flow, ledger  # noqa: E402

BIN = os.path.join(ROOT, "bin", "forge-loop")
READY_SPEC = os.path.join(ROOT, "examples", "spec-example.md")
DRAFT_SPEC = os.path.join(ROOT, "tests", "fixtures", "spec", "s007-draft.md")


def step(event: str, stage: str = "", **extra) -> dict:
    record = {"kind": "step", "work": "W-1", "event": event}
    if stage:
        record["stage"] = stage
    record.update(extra)
    return record


def plan(*stages: str, entry: str = "impl") -> dict:
    return step("plan", entry=entry, stages=list(stages))


class RecordRulesTest(unittest.TestCase):
    def test_plan_needs_entry_and_stages(self) -> None:
        ledger.validate(plan("spec", "verify"))
        with self.assertRaises(ValueError):
            ledger.validate(step("plan", entry="impl", stages=[]))
        with self.assertRaises(ValueError):
            ledger.validate(step("plan", stages=["spec"]))

    def test_skip_deviate_wait_cancel_need_a_reason(self) -> None:
        for event in ("skip", "deviate"):
            with self.subTest(event=event):
                with self.assertRaises(ValueError):
                    ledger.validate(step(event, "review"))
                ledger.validate(step(event, "review", note="사유"))
        for event in ("wait", "cancel"):
            with self.subTest(event=event):
                with self.assertRaises(ValueError):
                    ledger.validate(step(event))
                ledger.validate(step(event, note="사유"))

    def test_enter_and_exit_need_a_stage(self) -> None:
        with self.assertRaises(ValueError):
            ledger.validate(step("enter"))
        ledger.validate(step("exit", "verify"))

    def test_link_role_is_limited(self) -> None:
        ledger.validate({"kind": "link", "work": "W-1", "role": "record", "path": "/tmp/w1.md"})
        with self.assertRaises(ValueError):
            ledger.validate({"kind": "link", "work": "W-1", "role": "notes", "path": "/tmp/w1.md"})


class ExpectedStagesTest(unittest.TestCase):
    def test_entries_ask_only_for_what_they_need(self) -> None:
        self.assertEqual(flow.expected_stages("test-only"), ["verify", "report"])
        self.assertEqual(flow.expected_stages("retro"), ["evidence", "retro"])
        self.assertEqual(flow.expected_stages("handoff"), ["handoff", "resume-check"])
        self.assertNotIn("implement", flow.expected_stages("test-only"))

    def test_screen_work_adds_compare_before_verify(self) -> None:
        stages = flow.expected_stages("impl", screen=True)
        self.assertEqual(stages.index("screen-compare") + 1, stages.index("verify"))
        self.assertNotIn("screen-compare", flow.expected_stages("impl"))

    def test_spec_revision_must_name_its_stages(self) -> None:
        with self.assertRaises(ValueError):
            flow.expected_stages("spec-revise")
        self.assertEqual(flow.expected_stages("spec-revise", stages=["verify", "review"]), ["verify", "review"])


class StageSummaryTest(unittest.TestCase):
    def test_unrecorded_stage_is_missing_not_passed(self) -> None:
        records = [plan("spec", "verify", "review"), step("exit", "spec"), step("exit", "verify")]
        summary = flow.stage_summary(records, "W-1")
        self.assertEqual(summary["missing"], ["review"])

    def test_skip_is_reported_apart_from_done(self) -> None:
        records = [plan("spec", "review"), step("exit", "spec"), step("skip", "review", note="등급 0")]
        summary = flow.stage_summary(records, "W-1")
        self.assertEqual(summary["missing"], [])
        self.assertEqual([item["stage"] for item in summary["skipped"]], ["review"])
        self.assertNotIn("review", summary["done"])

    def test_deviation_stays_open_until_return(self) -> None:
        records = [plan("verify"), step("deviate", "verify", note="루프 밖 수동 검증")]
        self.assertEqual(len(flow.stage_summary(records, "W-1")["open_deviations"]), 1)
        records.append(step("return", "verify"))
        self.assertEqual(flow.stage_summary(records, "W-1")["open_deviations"], [])

    def test_latest_plan_wins_and_revisions_are_counted(self) -> None:
        records = [plan("spec", "verify"), step("exit", "spec"), plan("verify", "review", entry="spec-revise")]
        summary = flow.stage_summary(records, "W-1")
        self.assertEqual(summary["expected"], ["verify", "review"])
        self.assertEqual(summary["plan_revisions"], 1)

    def test_other_work_is_not_counted(self) -> None:
        records = [plan("verify"), dict(step("exit", "verify"), work="W-2")]
        self.assertEqual(flow.stage_summary(records, "W-1")["missing"], ["verify"])


class StateTest(unittest.TestCase):
    READY = {"done": True, "reasons": [], "review": {"required": False, "state": "none"}, "pending_post_deploy": []}

    def summary(self, *records: dict) -> dict:
        return flow.stage_summary(list(records), "W-1")

    def test_draft_spec_and_open_wait_are_awaiting_approval(self) -> None:
        self.assertEqual(flow.state("draft", self.READY, self.summary(), False, False), "awaiting-approval")
        waiting = self.summary(step("wait", note="문구 A/B 결정"))
        self.assertEqual(flow.state("ready", dict(self.READY, done=False, reasons=["x"]), waiting, True, False),
                         "awaiting-approval")
        resumed = self.summary(step("wait", note="문구 A/B 결정"), step("resume"))
        self.assertEqual(flow.state("ready", dict(self.READY, done=False, reasons=["x"]), resumed, True, False),
                         "running")

    def test_only_review_left_is_verified(self) -> None:
        ready = {"done": False, "reasons": ["따로 평가가 없다"], "review": {"required": True, "state": "none"}}
        self.assertEqual(flow.state("ready", ready, self.summary(), True, False), "verified")

    def test_done_is_reviewed_then_published_then_confirmed(self) -> None:
        self.assertEqual(flow.state("ready", self.READY, self.summary(), True, False), "reviewed")
        pending = dict(self.READY, pending_post_deploy=["TC-9"])
        self.assertEqual(flow.state("ready", pending, self.summary(), True, True), "published")
        self.assertEqual(flow.state("ready", self.READY, self.summary(), True, True), "confirmed")

    def test_not_started_is_ready_and_cancel_wins(self) -> None:
        not_done = dict(self.READY, done=False, reasons=["실행하지 않은 TC"])
        self.assertEqual(flow.state("ready", not_done, self.summary(), False, False), "ready")
        cancelled = self.summary(step("cancel", note="범위 밖"))
        self.assertEqual(flow.state("ready", self.READY, cancelled, True, True), "cancelled")


class CloseSummaryTest(unittest.TestCase):
    def test_clean_close_lists_registered_artifacts_only(self) -> None:
        records = [
            plan("verify", "report", entry="test-only"), step("exit", "verify"), step("exit", "report"),
            {"kind": "link", "work": "W-1", "role": "worktree", "path": "/work/w1"},
            {"kind": "link", "work": "W-1", "role": "branch", "path": "fix/w1"},
            {"kind": "link", "work": "W-2", "role": "worktree", "path": "/work/other"},
            {"kind": "link", "work": "W-1", "role": "record", "path": "/notes/w1.md"},
        ]
        data = flow.close_summary("W-1", records)
        self.assertTrue(data["clean"])
        self.assertEqual(data["artifacts"]["worktree"], ["/work/w1"])
        self.assertEqual(data["artifacts"]["branch"], ["fix/w1"])
        self.assertEqual(data["record"], "/notes/w1.md")
        self.assertNotIn("/work/other", flow.close_text(data))

    def test_missing_plan_and_open_deviation_are_problems(self) -> None:
        self.assertFalse(flow.close_summary("W-1", [])["clean"])
        records = [plan("verify"), step("exit", "verify"), step("deviate", "verify", note="수동 검증")]
        data = flow.close_summary("W-1", records)
        self.assertFalse(data["clean"])
        self.assertIn("돌아오지 않은 이탈", data["problems"][0])

    def test_document_link_keeps_the_latest(self) -> None:
        records = [{"kind": "link", "work": "W-1", "role": "handoff", "path": "/a.md"},
                   {"kind": "link", "work": "W-1", "role": "handoff", "path": "/b.md"}]
        self.assertEqual(flow.links(records, "W-1")["handoff"], "/b.md")


class CliFlowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="forge-loop-flow-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.profile = os.path.join(self.folder, "profile.json")
        with open(self.profile, "w", encoding="utf-8") as handle:
            json.dump({}, handle)

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, BIN, *args, "--profile", self.profile], capture_output=True, text=True,
                              timeout=120)

    def work_of(self, spec: str) -> str:
        return json.loads(self.cli("next", spec, "--json").stdout)["work"]

    def test_next_reads_recorded_documents_and_first_action(self) -> None:
        work = self.work_of(READY_SPEC)
        note = os.path.join(self.folder, "any-name.md")
        self.assertEqual(self.cli("link", work, "--role", "record", "--path", note).returncode, 0)
        done = self.cli("next", READY_SPEC, "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        info = json.loads(done.stdout)
        self.assertEqual(info["state"], "ready")
        self.assertEqual(info["record"], os.path.abspath(note))
        self.assertTrue(info["next"])

    def test_wait_then_resume_changes_the_state(self) -> None:
        work = self.work_of(READY_SPEC)
        self.assertEqual(self.cli("step", work, "--event", "wait", "--note", "A안/B안 결정").returncode, 0)
        waiting = json.loads(self.cli("next", READY_SPEC, "--json").stdout)
        self.assertEqual(waiting["state"], "awaiting-approval")
        self.assertIn("A안/B안 결정", waiting["next"])
        self.assertEqual(self.cli("step", work, "--event", "resume").returncode, 0)
        self.assertEqual(json.loads(self.cli("next", READY_SPEC, "--json").stdout)["state"], "ready")

    def test_draft_spec_waits_for_approval(self) -> None:
        strict = os.path.join(self.folder, "strict.json")
        with open(strict, "w", encoding="utf-8") as handle:
            json.dump({"approval": {"required_from_grade": 0}}, handle)
        done = subprocess.run([sys.executable, BIN, "next", DRAFT_SPEC, "--profile", strict, "--json"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(json.loads(done.stdout)["state"], "awaiting-approval")

    def test_close_exit_code_follows_the_comparison(self) -> None:
        self.assertEqual(self.cli("close", "W-9").returncode, 2, "계획이 없으면 미확인이다")
        self.assertEqual(self.cli("step", "W-9", "--event", "plan", "--entry", "test-only").returncode, 0)
        self.assertEqual(self.cli("step", "W-9", "--event", "exit", "--stage", "verify").returncode, 0)
        self.assertEqual(self.cli("close", "W-9").returncode, 2)
        self.assertEqual(self.cli("step", "W-9", "--event", "exit", "--stage", "report").returncode, 0)
        done = self.cli("close", "W-9")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("이상 없음", done.stdout)

    def test_step_without_reason_is_rejected(self) -> None:
        self.assertEqual(self.cli("step", "W-9", "--event", "skip", "--stage", "review").returncode, 1)
        self.assertEqual(self.cli("step", "W-9", "--event", "plan").returncode, 3)
        self.assertEqual(self.cli("step", "W-9", "--event", "plan", "--entry", "spec-revise").returncode, 3)


if __name__ == "__main__":
    unittest.main()
