import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from forge_loop import ledger  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "ledger")
AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

WORKERS = 8
PER_WORKER = 25

CHILD_SCRIPT = """
import sys
sys.path.insert(0, sys.argv[1])
from forge_loop import ledger
for number in range(int(sys.argv[4])):
    ledger.append(sys.argv[2], {"kind": "run", "work": "W-1", "spec": "v1", "tc": f"TC-{sys.argv[3]}-{number}",
                                "outcome": "pass", "phase": "after-fix", "evidence": "out/run.log"})
"""


def load_fixture(name: str):
    with open(os.path.join(FIXTURES, name), "r", encoding="utf-8") as handle:
        return json.load(handle)


def run_record(**extra) -> dict:
    record = {"kind": "run", "work": "W-1", "spec": "v1", "tc": "TC-1", "outcome": "pass", "phase": "after-fix",
              "evidence": "out/tc-1.log"}
    record.update(extra)
    return record


def raw_lines(path: str) -> list:
    with open(path, "rb") as handle:
        return handle.read().split(b"\n")


class LedgerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="forge-loop-ledger-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.path = os.path.join(self.folder, "ledger.jsonl")


class AppendTest(LedgerTestCase):
    def test_valid_record_of_every_kind_is_stored(self) -> None:
        records = load_fixture("valid-records.json")
        self.assertEqual({record["kind"] for record in records}, set(ledger.REQUIRED))
        stored = [ledger.append(self.path, record) for record in records]
        self.assertEqual([item["id"] for item in stored],
                         ["R-1", "R-2", "R-3", "F-1", "F-2", "L-1", "H-1", "H-2", "P-1", "X-1", "B-1", "F-3", "R-4",
                          "V-1", "V-2", "K-1", "S-1", "S-2"])
        for original, saved in zip(records, stored):
            self.assertRegex(saved["at"], AT_RE)
            for key, value in original.items():
                self.assertEqual(saved[key], value, "붙인 칸은 그대로 저장한다")
        self.assertEqual(ledger.read(self.path), stored, "돌려준 dict와 파일에 쓴 것이 같다")

    def test_input_record_is_not_changed(self) -> None:
        record = run_record()
        before = copy.deepcopy(record)
        ledger.append(self.path, record)
        self.assertEqual(record, before)

    def test_invalid_records_are_rejected_and_nothing_is_written(self) -> None:
        cases = load_fixture("invalid-records.json")
        rejected_kinds = set()
        for case in cases:
            with self.subTest(why=case["why"]):
                with self.assertRaises(ValueError):
                    ledger.append(self.path, case["record"])
                self.assertFalse(os.path.exists(self.path), "거부한 기록은 파일도 만들지 않는다")
                rejected_kinds.add(case["record"].get("kind"))
        self.assertTrue(set(ledger.REQUIRED) <= rejected_kinds, "종류마다 거부 사례가 하나 이상 있다")

    def test_rejections_that_json_fixtures_cannot_express(self) -> None:
        cases = {
            "기록이 dict가 아님": ["kind", "run"],
            "minutes가 NaN": {"kind": "human", "work": "W-1", "step": "review", "minutes": float("nan")},
            "minutes가 무한대": {"kind": "human", "work": "W-1", "step": "review", "minutes": float("inf")},
            "JSON으로 못 바꾸는 값": run_record(evidence={1, 2}),
            "자유 칸의 NaN": run_record(score=float("nan")),
        }
        for why, record in cases.items():
            with self.subTest(why=why):
                with self.assertRaises(ValueError):
                    ledger.append(self.path, record)  # type: ignore[arg-type]
        self.assertFalse(os.path.exists(self.path))

    def test_rejection_leaves_existing_lines_untouched(self) -> None:
        ledger.append(self.path, run_record())
        before = raw_lines(self.path)
        with self.assertRaises(ValueError):
            ledger.append(self.path, run_record(outcome="ok"))
        self.assertEqual(raw_lines(self.path), before)

    def test_gate_run_needs_no_tc_but_other_phases_do(self) -> None:
        gate = {"kind": "run", "work": "W-1", "spec": "v1", "outcome": "fail", "phase": "gate"}
        self.assertEqual(ledger.append(self.path, gate)["id"], "R-1")
        for phase in ("before-fix", "after-fix", "recheck", "regression", "post-deploy"):
            with self.subTest(phase=phase):
                with self.assertRaises(ValueError):
                    ledger.append(self.path, dict(gate, phase=phase))

    def test_every_allowed_value_is_accepted(self) -> None:
        templates = {
            "run": run_record(),
            "finding": {"kind": "finding", "found_at": "qa", "class": "impl"},
            "lesson": {"kind": "lesson", "from": ["F-1"], "change": "건수도 확인한다", "status": "draft"},
            "human": {"kind": "human", "work": "W-1", "step": "review", "minutes": 1},
        }
        # 값마다 함께 있어야 받는 칸.
        goes_with = {
            ("run", "outcome", "no-target"): {"phase": "recheck", "by": "tool"},
            ("finding", "handled", "new-work"): {"new_work": "W-2"},
            ("finding", "handled", "asked"): {"question": "무엇이 맞는가"},
        }
        for kind, template in templates.items():
            for name, values in ledger.ALLOWED[kind].items():
                for value in values:
                    with self.subTest(kind=kind, name=name, value=value):
                        record = dict(template, **{name: value}, **goes_with.get((kind, name, value), {}))
                        if kind == "run" and value == "gate":
                            record.pop("tc")
                        self.assertEqual(ledger.append(self.path, record)[name], value)

    def test_id_is_highest_of_same_kind_plus_one(self) -> None:
        self.assertEqual(ledger.append(self.path, run_record())["id"], "R-1")
        self.assertEqual(ledger.append(self.path, run_record(id="R-10"))["id"], "R-10")
        self.assertEqual(ledger.append(self.path, {"kind": "finding", "found_at": "qa", "class": "impl"})["id"], "F-1")
        self.assertEqual(ledger.append(self.path, run_record())["id"], "R-11")
        self.assertEqual(ledger.append(self.path, run_record(id="first-run"))["id"], "first-run")
        self.assertEqual(ledger.append(self.path, run_record())["id"], "R-12", "순번 꼴이 아닌 id는 세지 않는다")
        self.assertEqual(ledger.append(self.path, {"kind": "friction", "where": "a", "note": "b"})["id"], "X-1")
        ids = [record["id"] for record in ledger.read(self.path)]
        self.assertEqual(len(ids), len(set(ids)))

    def test_existing_id_is_rejected(self) -> None:
        ledger.append(self.path, run_record(id="R-3"))
        with self.assertRaises(ValueError):
            ledger.append(self.path, run_record(id="R-3"))
        self.assertEqual(len(ledger.read(self.path)), 1)

    def test_lesson_state_is_changed_by_appending_the_same_id(self) -> None:
        lesson = {"kind": "lesson", "from": ["F-1"], "change": "삭제 뒤 건수 TC 유형 추가", "status": "draft"}
        first = ledger.append(self.path, lesson)
        ledger.append(self.path, dict(lesson, id=first["id"], status="retired"))
        stored = [record for record in ledger.read(self.path) if record["id"] == first["id"]]
        self.assertEqual([record["status"] for record in stored], ["draft", "retired"])

    def test_lesson_cannot_reuse_the_id_of_another_kind(self) -> None:
        ledger.append(self.path, run_record(id="shared"))
        with self.assertRaises(ValueError):
            ledger.append(self.path, {"kind": "lesson", "id": "shared", "from": ["F-1"], "change": "x", "status": "draft"})
        self.assertEqual(len(ledger.read(self.path)), 1)

    def test_given_at_is_kept_and_missing_at_is_utc_seconds(self) -> None:
        given = ledger.append(self.path, run_record(at="2026-01-01T09:00:00Z"))
        self.assertEqual(given["at"], "2026-01-01T09:00:00Z")
        filled = ledger.append(self.path, run_record())
        self.assertRegex(filled["at"], AT_RE)

    def test_folder_is_created(self) -> None:
        path = os.path.join(self.folder, "a", "b", ".forge-loop", "ledger.jsonl")
        ledger.append(path, run_record())
        self.assertEqual(len(ledger.read(path)), 1)

    def test_one_record_is_one_line_with_non_ascii_kept(self) -> None:
        ledger.append(self.path, {"kind": "friction", "where": "spec", "note": "줄바꿈\n이 든 글자 | 그리고 따옴표 \""})
        ledger.append(self.path, run_record())
        lines = raw_lines(self.path)
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[-1], b"", "마지막 줄도 줄바꿈으로 끝난다")
        self.assertIn("줄바꿈", lines[0].decode("utf-8"), "한글을 \\u로 바꾸지 않는다")
        self.assertEqual(json.loads(lines[0])["note"], "줄바꿈\n이 든 글자 | 그리고 따옴표 \"")

    def test_append_after_line_without_trailing_newline(self) -> None:
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(run_record(id="R-1", at="2026-01-01T00:00:00Z")))
        self.assertEqual(ledger.append(self.path, run_record())["id"], "R-2")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["R-1", "R-2"])
        self.assertEqual(errors, [])

    def test_append_locks_and_writes_once(self) -> None:
        with mock.patch.object(ledger.fcntl, "flock", wraps=ledger.fcntl.flock) as flock, \
                mock.patch.object(ledger.os, "write", wraps=ledger.os.write) as write:
            ledger.append(self.path, run_record())
        self.assertEqual([call.args[1] for call in flock.call_args_list], [ledger.fcntl.LOCK_EX])
        self.assertEqual(write.call_count, 1)
        self.assertTrue(write.call_args.args[1].endswith(b"\n"))


class ReadTest(LedgerTestCase):
    def test_missing_file(self) -> None:
        self.assertEqual(ledger.read(self.path), [])
        self.assertEqual(ledger.read_with_errors(self.path), ([], []))

    def test_broken_lines_are_skipped_and_counted(self) -> None:
        path = os.path.join(FIXTURES, "broken.jsonl")
        self.assertEqual([record["id"] for record in ledger.read(path)], ["R-1", "F-4", "R-7"])
        records, errors = ledger.read_with_errors(path)
        self.assertEqual(records, ledger.read(path))
        self.assertEqual(len(errors), 4)
        for error, line in zip(errors, (2, 4, 6, 7)):
            self.assertTrue(error.startswith(f"{line}번째 줄"), error)

    def test_clean_file_has_no_errors(self) -> None:
        for record in load_fixture("valid-records.json"):
            ledger.append(self.path, record)
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual(len(records), 18)
        self.assertEqual(errors, [])

    def test_invalid_utf8_line_is_skipped(self) -> None:
        ledger.append(self.path, run_record())
        with open(self.path, "ab") as handle:
            handle.write(b'{"kind": "run", "note": "\xff\xfe"}\n')
        ledger.append(self.path, run_record())
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["R-1", "R-2"])
        self.assertEqual(len(errors), 1)

    def test_append_continues_numbering_past_broken_lines(self) -> None:
        shutil.copy(os.path.join(FIXTURES, "broken.jsonl"), self.path)
        self.assertEqual(ledger.append(self.path, run_record())["id"], "R-8")
        self.assertEqual(ledger.append(self.path, {"kind": "finding", "found_at": "qa", "class": "impl"})["id"], "F-5")
        self.assertEqual(len(ledger.read_with_errors(self.path)[1]), 4, "깨진 줄은 고치지 않고 그대로 둔다")

    def test_line_that_fails_validation_is_a_broken_line(self) -> None:
        ledger.append(self.path, run_record(outcome="fail"))
        raw = [
            {"id": "R-2", "at": "2026-01-01T00:00:00Z", "kind": "run", "work": "W-1", "spec": "v1", "tc": "TC-1",
             "outcome": "pass", "evidence": "out/tc-1.log"},
            {"id": "R-3", "at": "2026-01-01T00:00:01Z", "kind": "run", "work": "W-1", "spec": "v1", "tc": "TC-1",
             "outcome": "pass", "phase": "after-fix"},
            {"id": "R-4", "at": "2026-01-01T00:00:02Z", "kind": "note", "text": "모르는 종류"},
        ]
        with open(self.path, "a", encoding="utf-8") as handle:
            for record in raw:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["R-1"])
        self.assertEqual([record["outcome"] for record in records], ["fail"], "규칙에 안 맞는 통과는 읽히지 않는다")
        self.assertEqual(len(errors), 3)
        for error, line in zip(errors, (2, 3, 4)):
            self.assertTrue(error.startswith(f"{line}번째 줄"), error)
        self.assertIn("phase", errors[0])
        self.assertIn("evidence", errors[1])
        self.assertEqual(ledger.read(self.path), records)

    def test_id_of_a_line_that_fails_validation_is_not_reused(self) -> None:
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"id": "R-5", "at": "2026-01-01T00:00:00Z", "kind": "run", "work": "W-1", "spec": "v1", '
                         '"tc": "TC-1", "outcome": "pass"}\n')
        self.assertEqual(ledger.append(self.path, run_record())["id"], "R-6")
        with self.assertRaises(ValueError):
            ledger.append(self.path, run_record(id="R-5"))


class EvidenceTest(LedgerTestCase):
    BARE = {"kind": "run", "work": "W-1", "spec": "v1", "tc": "TC-1", "phase": "after-fix", "outcome": "pass"}

    def test_pass_without_evidence_is_rejected(self) -> None:
        for phase in ("before-fix", "after-fix", "recheck", "regression", "post-deploy"):
            with self.subTest(phase=phase):
                with self.assertRaises(ValueError) as caught:
                    ledger.append(self.path, dict(self.BARE, phase=phase))
                self.assertIn("evidence", str(caught.exception))
        self.assertFalse(os.path.exists(self.path))

    def test_pass_with_evidence_is_stored(self) -> None:
        stored = ledger.append(self.path, dict(self.BARE, evidence="out/tc-1.log"))
        self.assertEqual(stored["evidence"], "out/tc-1.log")
        self.assertEqual(ledger.read(self.path), [stored])

    def test_gate_pass_and_other_outcomes_need_no_evidence(self) -> None:
        gate = {"kind": "run", "work": "W-1", "spec": "v1", "phase": "gate", "outcome": "pass"}
        self.assertEqual(ledger.append(self.path, gate)["outcome"], "pass")
        for outcome in ("fail", "blocked", "flaky", "error"):
            with self.subTest(outcome=outcome):
                self.assertEqual(ledger.append(self.path, dict(self.BARE, outcome=outcome))["outcome"], outcome)
        self.assertEqual(ledger.read_with_errors(self.path)[1], [])

    def test_placeholder_value_is_not_evidence_for_a_pass(self) -> None:
        placeholders = (False, 0, [""], ["   "], True, 1, [], "", "  ", ["out/tc-1.log", ""], ["out/tc-1.log", 3],
                        [["out/tc-1.log"]], {"path": "out/tc-1.log"}, ("out/tc-1.log",))
        for value in placeholders:
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as caught:
                    ledger.append(self.path, dict(self.BARE, evidence=value))
                self.assertIn("evidence", str(caught.exception))
        self.assertFalse(os.path.exists(self.path), "칸만 채운 통과는 한 줄도 쓰이지 않는다")

    def test_text_and_list_of_texts_are_evidence(self) -> None:
        for value in ("out/tc-1.log", ["out/tc-1.log"], ["out/tc-1.log", "화면 갈무리 2장"]):
            with self.subTest(value=value):
                self.assertEqual(ledger.append(self.path, dict(self.BARE, evidence=value))["evidence"], value)
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual(len(records), 3)
        self.assertEqual(errors, [])

    def test_wrong_shaped_evidence_is_rejected_where_it_is_optional(self) -> None:
        optional = {
            "실패 기록": dict(self.BARE, outcome="fail"),
            "막힌 기록": dict(self.BARE, outcome="blocked"),
            "실행 전 검사 통과": {"kind": "run", "work": "W-1", "spec": "v1", "phase": "gate", "outcome": "pass"},
            "지적": {"kind": "finding", "found_at": "qa", "class": "impl"},
        }
        for where, record in optional.items():
            for value in (False, 0, [""], ["   "], "", [], ["out/tc-1.log", 3]):
                with self.subTest(where=where, value=value):
                    with self.assertRaises(ValueError) as caught:
                        ledger.append(self.path, dict(record, evidence=value))
                    self.assertIn("evidence", str(caught.exception))
        self.assertFalse(os.path.exists(self.path))
        for where, record in optional.items():
            with self.subTest(where=where):
                self.assertEqual(ledger.append(self.path, dict(record, evidence="out/fail.log"))["evidence"],
                                 "out/fail.log")
                self.assertEqual(ledger.append(self.path, dict(record, evidence=["a.log", "b.log"]))["evidence"],
                                 ["a.log", "b.log"])
                self.assertNotIn("evidence", ledger.append(self.path, record), "적지 않는 것은 여전히 된다")
                self.assertIsNone(ledger.append(self.path, dict(record, evidence=None))["evidence"],
                                  "null은 적지 않은 것으로 읽는다")
        self.assertEqual(ledger.read_with_errors(self.path)[1], [])

    def test_line_with_placeholder_evidence_is_a_broken_line(self) -> None:
        ledger.append(self.path, dict(self.BARE, evidence="out/tc-1.log"))
        with open(self.path, "a", encoding="utf-8") as handle:
            for number, value in enumerate((False, 0, [""], ["   "]), 2):
                line = dict(self.BARE, id=f"R-{number}", at="2026-01-01T00:00:00Z", evidence=value)
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
            failed = dict(self.BARE, id="R-6", at="2026-01-01T00:00:00Z", outcome="fail", evidence=False)
            handle.write(json.dumps(failed, ensure_ascii=False) + "\n")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["R-1"], "칸만 채운 통과는 통과로 읽히지 않는다")
        self.assertEqual(len(errors), 5)
        for error in errors:
            self.assertIn("evidence", error)
        self.assertEqual(ledger.append(self.path, dict(self.BARE, evidence="out/tc-1.log"))["id"], "R-7")

    def test_finding_layer_logic_is_accepted(self) -> None:
        stored = ledger.append(self.path, {"kind": "finding", "found_at": "qa", "class": "impl", "layer": "logic"})
        self.assertEqual(stored["layer"], "logic")
        self.assertEqual(ledger.read_with_errors(self.path), ([stored], []))


class LightFlowRecordsTest(LedgerTestCase):
    CRITERIA = {"goal": "항목을 삭제하면 목록이 바로 갱신된다", "acs": [], "tcs": [], "constraints": [], "scenarios": []}

    def baseline(self, **extra) -> dict:
        record = {"kind": "baseline", "work": "W-1", "spec": "v1", "seal": "0123456789ab",
                  "criteria": copy.deepcopy(self.CRITERIA)}
        record.update(extra)
        return record

    def test_baseline_is_numbered_with_b_and_read_back(self) -> None:
        first = ledger.append(self.path, self.baseline())
        ledger.append(self.path, run_record())
        second = ledger.append(self.path, self.baseline(spec="v2"))
        self.assertEqual([first["id"], second["id"]], ["B-1", "B-2"])
        self.assertEqual(first["criteria"], self.CRITERIA, "기준 내용은 그대로 저장한다")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["B-1", "R-1", "B-2"])
        self.assertEqual(errors, [])

    def test_baseline_without_a_required_field_is_rejected(self) -> None:
        for name in ledger.REQUIRED["baseline"]:
            with self.subTest(name=name):
                record = self.baseline()
                del record[name]
                with self.assertRaisesRegex(ValueError, name):
                    ledger.append(self.path, record)
        for criteria in ([], [self.CRITERIA], "목표", 3, True):
            with self.subTest(criteria=criteria):
                with self.assertRaisesRegex(ValueError, "criteria"):
                    ledger.append(self.path, self.baseline(criteria=criteria))
        self.assertFalse(os.path.exists(self.path))

    def test_baseline_line_with_wrong_criteria_is_a_broken_line(self) -> None:
        ledger.append(self.path, self.baseline())
        with open(self.path, "ab") as handle:
            handle.write(json.dumps(self.baseline(id="B-2", at="2026-01-01T00:00:00Z", criteria=["목표"]),
                                    ensure_ascii=False).encode("utf-8") + b"\n")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["B-1"])
        self.assertEqual(len(errors), 1)
        self.assertIn("criteria", errors[0])
        self.assertEqual(ledger.append(self.path, self.baseline())["id"], "B-3", "깨진 줄의 번호도 다시 쓰지 않는다")

    def test_finding_handled_takes_only_the_four_values(self) -> None:
        template = {"kind": "finding", "found_at": "self", "class": "impl", "work": "W-1"}
        self.assertEqual(ledger.ALLOWED["finding"]["handled"], ("fixed-here", "new-work", "asked", "none"))
        # 새 작업으로 넘기거나 물어본 결함은 그 작업 번호와 질문을 함께 적어야 받는다(`CompleteWhenWrittenTest`).
        needed = {"new-work": {"new_work": "W-2"}, "asked": {"question": "무엇이 맞는가"}}
        for value in ("fixed-here", "new-work", "asked", "none"):
            with self.subTest(value=value):
                stored = ledger.append(self.path, dict(template, handled=value, **needed.get(value, {})))
                self.assertEqual(stored["handled"], value)
        self.assertNotIn("handled", ledger.append(self.path, template), "선택 칸이다")
        before = raw_lines(self.path)
        for value in ("fixed", "FIXED-HERE", "", "new_work", ["asked"], False):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "handled"):
                    ledger.append(self.path, dict(template, handled=value))
        self.assertEqual(raw_lines(self.path), before)

    def test_run_by_takes_only_the_three_values(self) -> None:
        self.assertEqual(ledger.ALLOWED["run"]["by"], ("tool", "agent", "manual"))
        for value in ("tool", "agent", "manual"):
            with self.subTest(value=value):
                self.assertEqual(ledger.append(self.path, run_record(by=value))["by"], value)
        self.assertNotIn("by", ledger.append(self.path, run_record()), "없으면 통과한다")
        self.assertIsNone(ledger.append(self.path, run_record(by=None))["by"], "값이 없는 칸은 검사하지 않는다")
        before = raw_lines(self.path)
        for value in ("human", "Tool", "", " tool", ["agent"], 1):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "by"):
                    ledger.append(self.path, run_record(by=value))
        self.assertEqual(raw_lines(self.path), before)

    def test_line_with_unknown_by_is_a_broken_line(self) -> None:
        ledger.append(self.path, run_record(by="tool"))
        with open(self.path, "ab") as handle:
            handle.write(json.dumps(run_record(id="R-2", at="2026-01-01T00:00:00Z", by="human")).encode("utf-8") + b"\n")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["R-1"])
        self.assertEqual(len(errors), 1, "모르는 값으로 적힌 통과는 통과로 세지 않는다")


class ReviewRecordsTest(LedgerTestCase):
    def review(self, **extra) -> dict:
        record = {"kind": "review", "work": "W-1", "spec": "v1", "seal": "0123456789ab", "outcome": "pass",
                  "reviewer": "다른 문맥의 평가자", "note": "고칠 것 없음", "evidence": ["evidence/review.md"]}
        record.update(extra)
        return record

    def test_review_is_numbered_with_v_and_read_back(self) -> None:
        first = ledger.append(self.path, self.review(outcome="fail", findings=2))
        ledger.append(self.path, run_record())
        second = ledger.append(self.path, self.review())
        self.assertEqual([first["id"], second["id"]], ["V-1", "V-2"])
        self.assertEqual((first["findings"], first["reviewer"]), (2, "다른 문맥의 평가자"))
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["V-1", "R-1", "V-2"])
        self.assertEqual(errors, [])

    def test_review_without_a_required_field_is_rejected(self) -> None:
        self.assertEqual(ledger.REQUIRED["review"], ("work", "spec", "seal", "outcome", "reviewer", "note"))
        for name in ledger.REQUIRED["review"]:
            for value in (None, "", "  "):
                with self.subTest(name=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        ledger.append(self.path, self.review(**{name: value}))
        self.assertFalse(os.path.exists(self.path))

    def test_review_outcome_takes_only_the_three_values(self) -> None:
        for value in ("pass", "fail", "blocked"):
            with self.subTest(value=value):
                self.assertEqual(ledger.append(self.path, self.review(outcome=value))["outcome"], value)
        before = raw_lines(self.path)
        for value in ("error", "flaky", "ok", "Pass", ["pass"], True):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "outcome"):
                    ledger.append(self.path, self.review(outcome=value))
        self.assertEqual(raw_lines(self.path), before)

    def test_evidence_and_findings_are_optional_but_shaped(self) -> None:
        record = self.review(outcome="blocked", note="평가자를 띄울 수 없었다")
        del record["evidence"]
        saved = ledger.append(self.path, record)
        self.assertNotIn("evidence", saved)
        self.assertNotIn("findings", saved)
        self.assertEqual(ledger.append(self.path, self.review(outcome="fail", findings=0))["findings"], 0)
        before = raw_lines(self.path)
        for evidence in ("evidence/review.md", [], [""], [3], {"a": 1}):
            with self.subTest(evidence=evidence):
                with self.assertRaisesRegex(ValueError, "evidence"):
                    ledger.append(self.path, self.review(evidence=evidence))
        for findings in (-1, 1.5, "2", True, [1]):
            with self.subTest(findings=findings):
                with self.assertRaisesRegex(ValueError, "findings"):
                    ledger.append(self.path, self.review(outcome="fail", findings=findings))
        for name in ("reviewer", "note"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, name):
                    ledger.append(self.path, self.review(**{name: 7}))
        self.assertEqual(raw_lines(self.path), before)

    def test_review_line_with_an_unknown_outcome_is_a_broken_line(self) -> None:
        ledger.append(self.path, self.review())
        with open(self.path, "ab") as handle:
            handle.write(json.dumps(self.review(id="V-2", at="2026-01-01T00:00:00Z", outcome="approved"),
                                    ensure_ascii=False).encode("utf-8") + b"\n")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual([record["id"] for record in records], ["V-1"])
        self.assertEqual(len(errors), 1, "모르는 값으로 적힌 평가는 평가로 세지 않는다")
        self.assertEqual(ledger.append(self.path, self.review())["id"], "V-3", "깨진 줄의 번호도 다시 쓰지 않는다")


REAL_WRITE = os.write


def half_write(fd: int, data: bytes) -> int:
    return REAL_WRITE(fd, data[: len(data) // 2])


class PartialWriteTest(LedgerTestCase):
    def test_short_write_is_rolled_back(self) -> None:
        first = ledger.append(self.path, run_record())
        with open(self.path, "rb") as handle:
            before = handle.read()
        with mock.patch.object(ledger.os, "write", side_effect=half_write) as write:
            with self.assertRaises(OSError):
                ledger.append(self.path, run_record(outcome="fail"))
        self.assertEqual(write.call_count, 1)
        with open(self.path, "rb") as handle:
            self.assertEqual(handle.read(), before, "잘린 줄이 남지 않는다")
        self.assertEqual(ledger.read_with_errors(self.path), ([first], []))
        self.assertEqual(ledger.append(self.path, run_record())["id"], "R-2", "되돌린 뒤에는 다시 쓸 수 있다")

    def test_short_write_on_new_file_leaves_it_empty(self) -> None:
        with mock.patch.object(ledger.os, "write", side_effect=half_write):
            with self.assertRaises(OSError):
                ledger.append(self.path, run_record())
        self.assertEqual(os.path.getsize(self.path), 0)
        self.assertEqual(ledger.read_with_errors(self.path), ([], []))

    def test_write_error_is_rolled_back_too(self) -> None:
        ledger.append(self.path, run_record())
        size = os.path.getsize(self.path)

        def write_then_fail(fd: int, data: bytes) -> int:
            REAL_WRITE(fd, data[:5])
            raise OSError("디스크가 가득 찼다")

        with mock.patch.object(ledger.os, "write", side_effect=write_then_fail):
            with self.assertRaises(OSError):
                ledger.append(self.path, run_record())
        self.assertEqual(os.path.getsize(self.path), size)

    def test_full_write_is_synced_before_unlock(self) -> None:
        with mock.patch.object(ledger.os, "fsync", wraps=ledger.os.fsync) as fsync:
            ledger.append(self.path, run_record())
        self.assertEqual(fsync.call_count, 1)


class ConcurrentAppendTest(LedgerTestCase):
    def assert_two_hundred_valid_lines(self) -> None:
        lines = raw_lines(self.path)
        self.assertEqual(lines[-1], b"")
        lines = lines[:-1]
        self.assertEqual(len(lines), WORKERS * PER_WORKER)
        records = [json.loads(line.decode("utf-8")) for line in lines]
        for record in records:
            self.assertIsInstance(record, dict)
            self.assertEqual(record["kind"], "run")
        self.assertEqual(sorted(int(record["id"].split("-")[1]) for record in records),
                         list(range(1, WORKERS * PER_WORKER + 1)), "순번이 겹치거나 빠지지 않는다")
        self.assertEqual(len({record["tc"] for record in records}), WORKERS * PER_WORKER)
        self.assertEqual(ledger.read_with_errors(self.path)[1], [])

    def test_threads(self) -> None:
        failures: list = []

        def work(worker: int) -> None:
            try:
                for number in range(PER_WORKER):
                    ledger.append(self.path, run_record(tc=f"TC-{worker}-{number}"))
            except Exception as exc:  # noqa: BLE001 - 스레드의 실패를 본 스레드로 옮긴다
                failures.append(exc)

        threads = [threading.Thread(target=work, args=(worker,)) for worker in range(WORKERS)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(failures, [])
        self.assert_two_hundred_valid_lines()

    def test_processes(self) -> None:
        children = [
            subprocess.Popen([sys.executable, "-c", CHILD_SCRIPT, os.path.join(ROOT, "lib"), self.path,
                              str(worker), str(PER_WORKER)], stderr=subprocess.PIPE)
            for worker in range(WORKERS)
        ]
        for child in children:
            _, stderr = child.communicate(timeout=120)
            self.assertEqual(child.returncode, 0, stderr.decode("utf-8", "replace"))
        self.assert_two_hundred_valid_lines()


class CompleteWhenWrittenTest(LedgerTestCase):
    """기록은 지울 수 없으므로 뒤에 읽을 사람이 꼭 필요한 칸은 쓸 때 받는다."""

    FINDING = {"kind": "finding", "found_at": "self", "class": "impl", "work": "W-1"}

    def test_new_work_finding_needs_the_new_work_number(self) -> None:
        for value in (None, "", "  ", []):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "finding 기록에 필수 칸이 없다: new_work"):
                    ledger.append(self.path, dict(self.FINDING, handled="new-work", new_work=value))
        self.assertFalse(os.path.exists(self.path))
        stored = ledger.append(self.path, dict(self.FINDING, handled="new-work", new_work="W-2"))
        self.assertEqual(stored["new_work"], "W-2")

    def test_asked_finding_needs_the_question(self) -> None:
        for value in (None, "", "  "):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "finding 기록에 필수 칸이 없다: question"):
                    ledger.append(self.path, dict(self.FINDING, handled="asked", question=value))
        self.assertFalse(os.path.exists(self.path))
        stored = ledger.append(self.path, dict(self.FINDING, handled="asked", question="무엇이 맞는가"))
        self.assertEqual(stored["question"], "무엇이 맞는가")

    def test_an_incomplete_finding_already_on_file_is_still_read(self) -> None:
        line = dict(self.FINDING, id="F-1", at="2026-01-01T00:00:00Z", handled="new-work")
        with open(self.path, "wb") as handle:
            handle.write(json.dumps(line).encode("utf-8") + b"\n")
        records, errors = ledger.read_with_errors(self.path)
        self.assertEqual(([record["id"] for record in records], errors), (["F-1"], []))

    def test_no_target_is_a_recheck_outcome_only_the_tool_writes(self) -> None:
        stored = ledger.append(self.path, run_record(phase="recheck", outcome="no-target", by="tool"))
        self.assertEqual(stored["outcome"], "no-target")
        before = raw_lines(self.path)
        for extra in ({"phase": "after-fix", "by": "tool"}, {"phase": "recheck", "by": "manual"},
                      {"phase": "recheck", "by": "agent"}, {"phase": "recheck"}):
            with self.subTest(extra=extra):
                with self.assertRaisesRegex(ValueError, "no-target"):
                    ledger.append(self.path, run_record(outcome="no-target", **extra))
        self.assertEqual(raw_lines(self.path), before)


if __name__ == "__main__":
    unittest.main()
