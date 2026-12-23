"""`verify.py`의 판정 조각: 기준 시점 풀기, 바뀐 파일 뽑기, 재확인 판정 합치기, 증거 파일 다시 보기."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from forge_loop import runner, spec as spec_module, verify  # noqa: E402

WORK = "W-20260101-todo-delete"


def found(*verdicts: str, skipped: int = 0, baseline: str = "pass", **extra) -> dict:
    """`recheck.run`이 돌려주는 결과의 꼴."""
    summary = {"killed": 0, "survived": 0, "error": 0, "skipped": skipped}
    for verdict in verdicts:
        summary[verdict] += 1
    result = {
        "file": "test/a.test.js", "baseline": baseline, "summary": summary,
        "mutants": [{"line": number + 1, "matcher": "toBe", "original": "1", "mutated": "2", "verdict": verdict}
                    for number, verdict in enumerate(verdicts)],
    }
    result.update(extra)
    return result


def judged(*runs: dict) -> list:
    """명령마다의 재확인 결과로, 그 명령을 쓰는 TC의 판정을 차례로 낸다."""
    named = [(f"명령 {number}", run) for number, run in enumerate(runs, 1)]
    combined = verify._combined_mutants(named)
    return [verify._recheck_outcome(run, combined) for _, run in named]


class RecheckJudgementTest(unittest.TestCase):
    def test_one_command_is_judged_as_before(self) -> None:
        cases = {
            "모두 잡음": (found("killed", "killed"), "pass"),
            "하나가 살아남음": (found("killed", "survived"), "fail"),
            "바꿀 단언이 없음": (found(), None),
            "건너뛴 변이가 있음": (found("killed", skipped=2), "blocked"),
            "살아남은 것이 있으면 건너뛴 것이 있어도 실패": (found("survived", skipped=2), "fail"),
            "바꾸기 전에도 통과하지 않음": (found(baseline="fail"), "error"),
            "도는 동안 누가 파일을 고침": (found("killed", conflict="/tmp/kept"), "error"),
            "바꾼 뒤 명령이 돌지 못함": (found("killed", "error"), "error"),
            "재확인을 시작하지 못함": ({"file": "test/a.test.js", "failed": "하드 링크가 둘 이상이다"}, "error"),
        }
        for why, (run, expected) in cases.items():
            with self.subTest(why=why):
                self.assertEqual(judged(run), [expected])

    def test_a_tc_is_credited_only_with_what_its_own_command_caught(self) -> None:
        self.assertEqual(judged(found("killed"), found("survived")), ["pass", None],
                         "둘째 명령이 잡은 변이가 없다. 첫째 명령이 잡은 것으로 「잡아냄」을 얻지 못한다")
        self.assertEqual(judged(found("killed", "survived"), found("survived", "killed")), ["pass", "pass"],
                         "다른 TC의 단언은 자기 명령이 돌리지 않을 뿐이다. 살아남은 것이 아니다")

    def test_an_assertion_no_command_catches_fails_every_tc_of_the_file(self) -> None:
        self.assertEqual(judged(found("killed", "survived", "survived"), found("survived", "killed", "survived")),
                         ["fail", "fail"])

    def test_a_command_that_could_not_run_is_an_error_only_for_its_own_tc(self) -> None:
        self.assertEqual(judged(found("killed", "killed"), found(baseline="fail")), ["pass", "error"],
                         "모든 변이를 다른 명령이 잡았으면 살아남은 것이 없다는 것은 확실하다")
        self.assertEqual(judged(found("killed", "survived"), found(baseline="fail")), ["blocked", "error"],
                         "돌지 못한 명령이 그 단언을 확인하는지 알 수 없다. 실패로도 통과로도 적지 않는다")
        self.assertEqual(judged(found("killed", "survived"), found("survived", "error")), ["blocked", "error"])

    def test_skipped_mutants_leave_it_undecided(self) -> None:
        self.assertEqual(judged(found("killed", skipped=1), found("survived", skipped=1)), ["blocked", "blocked"])

    def test_combined_verdicts_keep_the_line_of_each_mutant(self) -> None:
        combined = verify._combined_mutants([("a", found("killed", "survived")), ("b", found("survived", "survived"))])
        self.assertEqual(combined, [{"line": 1, "matcher": "toBe", "verdict": "killed"},
                                    {"line": 2, "matcher": "toBe", "verdict": "survived"}])
        self.assertEqual(verify._combined_mutants([("a", found(baseline="fail"))]), [])


class EvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="forge-loop-verify-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.spec = {
            "work_id": WORK, "meta": {"version": "v1"},
            "tcs": [{"id": "TC-1", "kind": "unit"}, {"id": "TC-2", "kind": "human"}],
        }
        self.seal = spec_module.fingerprint(self.spec)

    def place(self, name: str, text: str = "갈무리") -> str:
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as handle:
            handle.write(text)
        return runner.file_digest(os.path.join(self.folder, name)) or ""

    def looked(self, rid: str = "R-1", **extra) -> dict:
        record = {"kind": "run", "id": rid, "work": WORK, "spec": "v1", "seal": self.seal, "tc": "TC-2",
                  "phase": "after-fix", "outcome": "pass", "by": "agent", "evidence": ["shot.png"],
                  "evidence_hashes": {"shot.png": self.place("shot.png")}}
        record.update(extra)
        return record

    def reviewed(self, vid: str = "V-1", **extra) -> dict:
        record = {"kind": "review", "id": vid, "work": WORK, "spec": "v1", "seal": self.seal, "outcome": "pass",
                  "reviewer": "다른 문맥의 평가자", "note": "요약", "evidence": ["review.md"],
                  "evidence_hashes": {"review.md": self.place("review.md", "# 평가\n")}}
        record.update(extra)
        return record

    def bad(self, *records: dict) -> list:
        return verify.bad_evidence(self.spec, list(records), self.folder)

    def test_evidence_that_is_still_the_same_is_fine(self) -> None:
        self.assertEqual(self.bad(self.looked(), self.reviewed()), [])

    def test_deleted_or_changed_evidence_is_reported_by_record_number(self) -> None:
        records = [self.looked(), self.reviewed()]
        os.remove(os.path.join(self.folder, "shot.png"))
        self.assertEqual(self.bad(*records), ["R-1"])
        self.place("review.md", "# 평가\n나중에 고침\n")
        self.assertEqual(self.bad(*records), ["R-1", "V-1"])

    def test_one_missing_file_of_several_is_enough(self) -> None:
        record = self.looked(evidence=["shot.png", "second.png"],
                             evidence_hashes={"shot.png": self.place("shot.png"), "second.png": "0" * 16})
        self.assertEqual(self.bad(record), ["R-1"])

    def test_evidence_without_a_recorded_hash_cannot_be_trusted(self) -> None:
        self.assertEqual(self.bad(self.looked(evidence_hashes=None)), ["R-1"])
        self.assertEqual(self.bad(self.reviewed(evidence_hashes={})), ["V-1"])
        self.assertEqual(self.bad(self.looked(evidence="shot.png", evidence_hashes={"other.png": "0" * 16})), ["R-1"])

    def test_only_the_records_that_decide_the_end_are_looked_at(self) -> None:
        old = self.looked("R-1")
        os.remove(os.path.join(self.folder, "shot.png"))
        newer = dict(self.looked("R-2"), evidence=["again.png"], evidence_hashes={"again.png": self.place("again.png")})
        self.assertEqual(self.bad(old, newer), [], "앞선 확인의 증거는 판정을 정하지 않는다")
        could_not = {"kind": "run", "id": "R-3", "work": WORK, "spec": "v1", "seal": self.seal, "tc": "TC-2",
                     "phase": "after-fix", "outcome": "blocked", "by": "agent", "note": "화면이 안 뜬다"}
        self.assertEqual(self.bad(old, could_not), [], "확인하지 못했다는 기록에는 볼 증거가 없다")
        by_hand = dict(old, id="R-4", by="manual", evidence="눈으로 봤다", evidence_hashes=None)
        self.assertEqual(self.bad(by_hand), [], "손으로 적은 기록의 증거는 파일이 아닐 수 있다")
        no_paper = self.reviewed(evidence=None, evidence_hashes=None)
        self.assertEqual(self.bad(no_paper), [], "평가 글이 없는 평가는 따로 「평가하지 못함」으로 읽힌다")


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class GitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = os.path.realpath(tempfile.mkdtemp(prefix="forge-loop-verify-git-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.git("init", "-q")
        self.write("a.txt", "하나\n")
        self.commit("first")
        self.first = self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", "-c", "user.name=tester", "-c", "user.email=tester@example.test", *args],
                              cwd=self.folder, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def test_names_of_a_commit_resolve_to_its_number(self) -> None:
        self.git("tag", "v1")
        self.git("tag", "-a", "noted", "-m", "주석이 있는 꼬리표")
        for ref in ("HEAD", "v1", "noted", self.first, self.first[:8]):
            with self.subTest(ref=ref):
                self.assertEqual(verify.resolve_commit(self.folder, ref), self.first)

    def test_what_is_not_a_commit_does_not_resolve(self) -> None:
        target = os.path.join(self.folder, "out.txt")
        blob = self.git("rev-parse", "HEAD:a.txt")
        for ref in ("no-such-ref", "", "  ", "-p", "--output=" + target, "--", "HEAD..HEAD", "HEAD -- a.txt", blob,
                    "HEAD\n--output=" + target):
            with self.subTest(ref=ref):
                self.assertIsNone(verify.resolve_commit(self.folder, ref))
        self.assertFalse(os.path.exists(target))
        outside = tempfile.mkdtemp(prefix="forge-loop-verify-plain-")
        self.addCleanup(shutil.rmtree, outside, True)
        self.assertIsNone(verify.resolve_commit(outside, "HEAD"), "저장소가 아닌 곳에서는 어느 시점도 모른다")

    def test_changed_until_a_point_leaves_out_what_came_later(self) -> None:
        self.write("b.txt", "둘\n")
        self.commit("second")
        second = self.git("rev-parse", "HEAD")
        self.write("c.txt", "셋\n")
        self.commit("third")
        self.write("wip.txt", "커밋하지 않음\n")
        self.write("a.txt", "하나를 고침\n")
        self.assertEqual(verify.changed_since(self.folder, self.first, second), ["b.txt"])
        self.assertEqual(verify.changed_since(self.folder, self.first), ["a.txt", "b.txt", "c.txt", "wip.txt"])
        self.assertEqual(verify.changed_since(self.folder, second, second), [])

    def test_source_changes_between_two_points_leave_out_the_record_folder(self) -> None:
        self.write(".forge-loop/ledger.jsonl", "{}\n")
        self.write("b.txt", "둘\n")
        self.commit("second")
        second = self.git("rev-parse", "HEAD")
        ledger_file = os.path.join(self.folder, ".forge-loop", "ledger.jsonl")
        self.assertEqual(verify.source_changes(self.folder, self.first, ledger_file, second), ["b.txt"])

    def test_paths_are_given_from_the_project_folder(self) -> None:
        self.write("app/src/x.py", "X = 1\n")
        self.write("other/y.py", "Y = 1\n")
        self.commit("second")
        second = self.git("rev-parse", "HEAD")
        project = os.path.join(self.folder, "app")
        self.assertEqual(verify.changed_since(project, self.first, second), ["src/x.py"])


if __name__ == "__main__":
    unittest.main()
