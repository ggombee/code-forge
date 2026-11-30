from __future__ import annotations

import copy
import hashlib
import os
import re
import shutil
import sys
import tempfile
import unittest
from typing import Dict, List

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))

from forge_loop import gate  # noqa: E402
from forge_loop.profile import DEFAULT_PROFILE  # noqa: E402
from forge_loop.spec import fingerprint, lint_spec  # noqa: E402

TC_REGEX = DEFAULT_PROFILE["markers"]["tc_regex"]


def make_tc(tc_id: str, covers: str, kind: str = "unit", row: str = "new") -> dict:
    return {"id": tc_id, "covers": [covers], "text": f"{tc_id} 확인", "type": "변경 뒤 갱신", "kind": kind,
            "run": "node --test", "when": [] if kind == "human" else ["impl"], "row": row, "domain": "ui"}


def make_spec() -> dict:
    return {
        "work_id": "W-20260101-todo-delete",
        "meta": {"goal": "할 일을 지우면 목록과 건수가 바로 바뀐다", "source": "docs/requirements.md",
                 "input": "결함", "grade": 1, "grade_reason": "동작이 바뀌지만 새 흐름 없음",
                 "lane": "목표", "engine": "goal", "version": "v1",
                 "approved_by": "검토자A", "approved_at": "2026-01-01"},
        "acs": [
            {"id": "AC-1", "original": "지우면 목록에서 사라진다", "check": "삭제 뒤 목록에 그 항목이 없다",
             "basis": "docs/requirements.md#L10", "judge": "machine"},
            {"id": "AC-2", "original": "건수가 맞다", "check": "삭제 뒤 건수가 1 줄어든다",
             "basis": "docs/requirements.md#L12", "judge": "machine"},
        ],
        "tcs": [make_tc("TC-1", "AC-1"), make_tc("TC-2", "AC-2", row="expect-changed")],
        "questions": [], "constraints": [], "unverified": [], "phases": [],
        "errors": [], "warnings": [],
    }


def codes(items: List[Dict[str, str]]) -> List[str]:
    return [item["code"] for item in items]


class GateCase(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="forge-loop-gate-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.profile = copy.deepcopy(DEFAULT_PROFILE)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def both_marked(self, extra: str = "") -> str:
        return self.write("list.test.js", "// tc: TC-1, TC-2\ntest('지운다', () => {});\n" + extra)


class SpecFixtureTest(unittest.TestCase):
    def test_fixture_spec_is_ready(self) -> None:
        self.assertEqual(lint_spec(make_spec())["status"], "ready")


class ScanMarkersTest(GateCase):
    def test_marker_shapes(self) -> None:
        js = self.write("a.test.js", "// tc: TC-1\ntest('a', () => {});\n// tc: TC-2, TC-3\ntest('b', () => {});\n")
        py = self.write("b_test.py", "# covers: TC-4\ndef test_b(): pass\n")
        other = self.write("c.test.js", "/* covers: list#TC-5 */\n// tc: TC-1\n")
        found = gate.scan_markers([js, py, other], TC_REGEX)
        self.assertEqual(found, {"TC-1": [js, other], "TC-2": [js], "TC-3": [js], "TC-4": [py], "TC-5": [other]})

    def test_no_marker_is_empty(self) -> None:
        path = self.write("a.test.js", "test('TC-1 이라고만 적음', () => {});\n")
        self.assertEqual(gate.scan_markers([path], TC_REGEX), {})

    def test_paths_are_not_repeated(self) -> None:
        path = self.write("a.test.js", "// tc: TC-1\n// tc: TC-1\n")
        self.assertEqual(gate.scan_markers([path, path], TC_REGEX), {"TC-1": [path]})

    def test_unreadable_and_binary_files_are_skipped_here(self) -> None:
        # 여기에는 알릴 자리가 없다. 읽지 못한 파일은 `check`가 G021로 알린다
        binary = os.path.join(self.dir, "image.bin")
        with open(binary, "wb") as handle:
            handle.write(b"\x00\x01 tc: TC-9\n")
        text = self.write("a.test.js", "// tc: TC-1\n")
        found = gate.scan_markers([os.path.join(self.dir, "none.js"), self.dir, binary, text], TC_REGEX)
        self.assertEqual(found, {"TC-1": [text]})

    def test_invalid_bytes_are_replaced_not_fatal(self) -> None:
        path = os.path.join(self.dir, "latin.test.js")
        with open(path, "wb") as handle:
            handle.write(b"// \xff\xfe\n// tc: TC-1\n")
        self.assertEqual(gate.scan_markers([path], TC_REGEX), {"TC-1": [path]})

    def test_bad_regex_raises_here(self) -> None:
        with self.assertRaises(re.error):
            gate.scan_markers([], "(")

    def test_marker_after_any_comment_start_is_counted(self) -> None:
        for line in ("// tc: TC-1", "# tc: TC-1", "/* tc: TC-1 */", "<!-- tc: TC-1 -->", "-- tc: TC-1",
                     "   * tc: TC-1", "test('a', () => {}); // tc: TC-1", "run()  # tc: TC-1",
                     "SELECT 1; -- tc: TC-1", "{/* tc: TC-1 */}", "const a = 1; /* 설명 */ // tc: TC-1",
                     "const s = \"it's // here\"; // tc: TC-1", "const s = 'a \\' b'; // tc: TC-1"):
            with self.subTest(line=line):
                path = self.write("marked.txt", line + "\n")
                self.assertEqual(gate.scan_markers([path], TC_REGEX), {"TC-1": [path]})

    def test_marker_in_a_string_or_plain_code_is_not_counted(self) -> None:
        for line in ("const note = 'tc: TC-1';", 'const note = "tc: TC-1";', "const note = `tc: TC-1`;",
                     "const note = '// tc: TC-1';", 'note = "# tc: TC-1"',
                     "const url = 'http://example.test/#tc: TC-1';", "tc: TC-1",
                     "count--; const note = 'tc: TC-1';", "--count; const note = 'tc: TC-1';",
                     "this.#note = 'tc: TC-1';", "/* 설명 */ const note = 'tc: TC-1';",
                     "const note = 'tc: TC-1'; // 표식이 아니다", "const text = 'unclosed // tc: TC-1"):
            with self.subTest(line=line):
                path = self.write("unmarked.txt", line + "\n")
                self.assertEqual(gate.scan_markers([path], TC_REGEX), {})

    def test_profile_regex_anchored_to_the_line_start_still_works(self) -> None:
        path = self.write("a.test.js", "    // covers: TC-1\nconst note = 'covers: TC-2'; // covers 아님\n  TC-3\n")
        self.assertEqual(gate.scan_markers([path], r"^\s*//\s*covers:\s*(TC-\d+)"), {"TC-1": [path]})
        self.assertEqual(gate.scan_markers([path], r"^\s*//\s*covers:\s*TC-\d+"), {"// covers: TC-1": [path]})
        self.assertEqual(gate.scan_markers([path], r"TC-\d+"), {"TC-1": [path]})

    def test_marker_inside_a_multiline_string_is_not_counted(self) -> None:
        for body in ("const note = `\n// tc: TC-1, TC-2, TC-3\n`;\n",
                     "const note = `첫 줄\n  /* tc: TC-1 */\n  ${value} // tc: TC-1\n끝`;\n",
                     "NOTE = \"\"\"\n# tc: TC-1\n\"\"\"\n",
                     "NOTE = '''\n# tc: TC-1\n'''\n",
                     "def test_a():\n    \"\"\"설명\n    # tc: TC-1\n    \"\"\"\n",
                     "const a = `\n`; const b = `\n// tc: TC-1\n`;\n",
                     "const note = `\n\\`\n// tc: TC-1\n`;\n"):
            with self.subTest(body=body):
                path = self.write("unmarked.txt", body)
                self.assertEqual(gate.scan_markers([path], TC_REGEX), {})

    def test_marker_in_a_multiline_comment_or_after_a_closed_string_is_counted(self) -> None:
        for body in ("/*\n   tc: TC-1\n*/\n",
                     "/* 설명\ntc: TC-1 */ test('a', () => {});\n",
                     "<!--\n  covers: TC-1\n-->\n",
                     "/* `\n tc: TC-1 */\n",
                     "const note = `\n글\n`; // tc: TC-1\n",
                     "const note = `\n글\n`;\n// tc: TC-1\n",
                     "const note = `한 줄`; // tc: TC-1\n",
                     "NOTE = \"\"\"\n글\n\"\"\"  # tc: TC-1\n",
                     "NOTE = \"\"\"한 줄\"\"\"  # tc: TC-1\n",
                     "NOTE = '''\n글\n'''\n# tc: TC-1\n",
                     "// 주석 속 ` 하나\n// tc: TC-1\n"):
            with self.subTest(body=body):
                path = self.write("marked.txt", body)
                self.assertEqual(gate.scan_markers([path], TC_REGEX), {"TC-1": [path]})

    def test_text_after_a_multiline_comment_closes_is_code_again(self) -> None:
        path = self.write("unmarked.txt", "/*\n 설명\n*/ const note = 'tc: TC-1';\n<!--\n-->\ntc: TC-1\n")
        self.assertEqual(gate.scan_markers([path], TC_REGEX), {})


class CoverageTest(GateCase):
    def test_all_marked_passes(self) -> None:
        path = self.both_marked()
        result = gate.check(make_spec(), [path], self.profile)
        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["covered"], {"TC-1": [path], "TC-2": [path]})
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["allowed"], [])

    def test_g001_marker_inside_a_string_does_not_cover(self) -> None:
        path = self.write("list.test.js", "// tc: TC-2\nconst note = 'tc: TC-1';\ntest('지운다', () => {});\n")
        result = gate.check(make_spec(), [path], self.profile)
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G001"])
        self.assertEqual(result["missing"], ["TC-1"])
        self.assertEqual(result["covered"], {"TC-2": [path]})

    def test_g001_marker_inside_a_multiline_string_does_not_cover(self) -> None:
        path = self.write("list.test.js", "const note = `\n// tc: TC-1, TC-2, TC-3\n`;\ntest('지운다', () => {});\n")
        result = gate.check(make_spec(), [path], self.profile)
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G001", "G001"])
        self.assertEqual(result["missing"], ["TC-1", "TC-2"])
        self.assertEqual(result["covered"], {})
        self.assertEqual(result["warnings"], [])

    def test_marker_in_a_multiline_comment_covers(self) -> None:
        path = self.write("list.test.js", "/*\n   tc: TC-1, TC-2\n*/\ntest('지운다', () => {});\n")
        result = gate.check(make_spec(), [path], self.profile)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["covered"], {"TC-1": [path], "TC-2": [path]})

    def test_g001_missing_marker(self) -> None:
        path = self.write("list.test.js", "// tc: TC-1\ntest('지운다', () => {});\n")
        result = gate.check(make_spec(), [path], self.profile)
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G001"])
        self.assertEqual(result["errors"][0]["where"], "TC-2")
        self.assertEqual(result["missing"], ["TC-2"])
        self.assertEqual(result["covered"], {"TC-1": [path]})

    def test_g001_when_no_files(self) -> None:
        result = gate.check(make_spec(), [], self.profile)
        self.assertEqual(codes(result["errors"]), ["G001", "G001"])
        self.assertEqual(result["missing"], ["TC-1", "TC-2"])

    def test_g001_empty_row_counts_as_new(self) -> None:
        spec = make_spec()
        spec["tcs"].append(make_tc("TC-3", "AC-1", row=""))
        result = gate.check(spec, [self.both_marked()], self.profile)
        self.assertEqual(result["missing"], ["TC-3"])

    def test_human_sweep_keep_need_no_marker(self) -> None:
        spec = make_spec()
        spec["tcs"] += [make_tc("TC-3", "AC-1", kind="human"), make_tc("TC-4", "AC-1", kind="sweep"),
                        make_tc("TC-5", "AC-2", row="keep")]
        self.assertEqual(lint_spec(spec)["status"], "ready")
        result = gate.check(spec, [self.both_marked()], self.profile)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["missing"], [])

    def test_same_tcs_as_plain_rows_are_g001(self) -> None:
        spec = make_spec()
        spec["tcs"] += [make_tc("TC-3", "AC-1"), make_tc("TC-4", "AC-1", kind="e2e"),
                        make_tc("TC-5", "AC-2", row="expect-changed")]
        result = gate.check(spec, [self.both_marked()], self.profile)
        self.assertEqual(result["missing"], ["TC-3", "TC-4", "TC-5"])
        self.assertFalse(result["ok"])

    def test_g002_unknown_marker_is_warning_only(self) -> None:
        path = self.both_marked("// covers: TC-9\ntest('다른 것', () => {});\n")
        result = gate.check(make_spec(), [path], self.profile)
        self.assertTrue(result["ok"])
        self.assertEqual(codes(result["warnings"]), ["G002"])
        self.assertEqual(result["warnings"][0]["where"], "TC-9")
        self.assertNotIn("TC-9", result["covered"])

    def test_g003_not_ready_spec(self) -> None:
        path = self.both_marked()
        # 기본 프로필은 등급 2부터 승인을 받으므로, 승인 없는 초안은 등급 2로 만든다.
        for status, change in (("draft", lambda s: s["meta"].update(approved_by="", grade=2)),
                               ("invalid", lambda s: s["meta"].update(version="")),
                               ("blocked", lambda s: s["questions"].append(
                                   {"id": "Q1", "blocking": True, "text": "지운 뒤 되돌릴 수 있나", "answer": "",
                                    "answered_by": ""}))):
            spec = make_spec()
            spec["tcs"] = [make_tc("TC-1", "AC-1"), make_tc("TC-2", "AC-2")]
            change(spec)
            self.assertEqual(lint_spec(spec)["status"], status)
            result = gate.check(spec, [path], self.profile)
            self.assertFalse(result["ok"])
            self.assertEqual(codes(result["errors"]), ["G003"])
            self.assertIn(status, result["errors"][0]["message"])

    def test_g003_absent_for_ready_spec(self) -> None:
        result = gate.check(make_spec(), [self.both_marked()], self.profile)
        self.assertNotIn("G003", codes(result["errors"]))


class CoverageByCommandTest(GateCase):
    """테스트 파일에 표식을 남기지 못하는 프로젝트: TC의 실행 칸이 가리키는 파일이 그 TC를 덮는다."""

    def setUp(self) -> None:
        super().setUp()
        self.profile["markers"]["by"] = "command"
        os.makedirs(os.path.join(self.dir, "app", "src"))
        self.first = self.write(os.path.join("app", "src", "delete.test.js"), "test('지운다', () => {});\n")
        self.second = self.write(os.path.join("app", "src", "count.test.js"), "test('센다', () => {});\n")

    def spec(self, first: str, second: str) -> dict:
        spec = make_spec()
        spec["tcs"][0]["run"], spec["tcs"][1]["run"] = first, second
        return spec

    def test_a_command_that_names_the_file_covers_without_any_marker(self) -> None:
        spec = self.spec("cd app && runner run src/delete.test.js --pool=forks",
                         "cd app && runner run 'src/count.test.js' -t '건수가 준다'")
        result = gate.check(spec, [self.first, self.second], self.profile)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["covered"], {"TC-1": [self.first], "TC-2": [self.second]})

    def test_a_command_that_names_no_given_file_does_not_cover(self) -> None:
        cases = {
            "폴더만 적음": "cd app && runner run src",
            "다른 파일": "cd app && runner run src/other.test.js",
            "이름의 일부": "cd app && runner run delete",
            "다른 폴더의 같은 이름": "cd app && runner run lib/delete.test.js",
            "빈 명령": "",
        }
        for why, command in cases.items():
            with self.subTest(why=why):
                spec = self.spec(command, "runner run src/count.test.js")
                result = gate.check(spec, [self.first, self.second], self.profile)
                self.assertEqual((codes(result["errors"]), result["missing"]), (["G001"], ["TC-1"]))
                self.assertEqual(result["covered"], {"TC-2": [self.second]})

    def test_a_file_named_from_the_folder_the_command_moved_to_covers(self) -> None:
        os.makedirs(os.path.join(self.dir, "app", "shared"))
        shared = self.write(os.path.join("app", "shared", "terms.test.js"), "test('낱말', () => {});\n")
        spec = self.spec("cd app/src && runner run ../shared/terms.test.js --pool=forks",
                         "cd app && runner run src/count.test.js")
        result = gate.check(spec, [shared, self.second], self.profile)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["covered"], {"TC-1": [shared], "TC-2": [self.second]})

    def test_a_parent_path_that_lands_elsewhere_does_not_cover(self) -> None:
        cases = {
            "옮겨 간 곳에서 풀면 다른 폴더": "cd app/src && runner run ../lib/delete.test.js",
            "옮기지 않고 위로만 감": "runner run ../src/delete.test.js",
            "풀어도 위로 벗어남": "cd app && runner run ../../src/delete.test.js",
        }
        for why, command in cases.items():
            with self.subTest(why=why):
                spec = self.spec(command, "runner run src/count.test.js")
                result = gate.check(spec, [self.first, self.second], self.profile)
                self.assertEqual((codes(result["errors"]), result["missing"]), (["G001"], ["TC-1"]))

    def test_a_jvm_test_selector_covers_the_class_file(self) -> None:
        os.makedirs(os.path.join(self.dir, "svc", "src", "test", "java", "com", "acme", "chat"))
        delete = self.write(os.path.join("svc", "src", "test", "java", "com", "acme", "chat", "DeleteTest.java"),
                            "class DeleteTest {}\n")
        count = self.write(os.path.join("svc", "src", "test", "java", "com", "acme", "chat", "CountTest.kt"),
                           "class CountTest\n")
        cases = {
            "패키지까지": ("./gradlew :svc:test --tests 'com.acme.chat.DeleteTest'", "./gradlew test --tests=*.CountTest"),
            "메서드까지": ("./gradlew test --tests com.acme.chat.DeleteTest.should_delete",
                         "./gradlew test --tests 'CountTest.should_count'"),
            "안쪽 클래스": ("./gradlew test --tests 'com.acme.chat.DeleteTest$WhenEmpty'", "./gradlew test --tests 'CountTest*'"),
        }
        for why, (first, second) in cases.items():
            with self.subTest(why=why):
                result = gate.check(self.spec(first, second), [delete, count], self.profile)
                self.assertTrue(result["ok"], result["errors"])
                self.assertEqual(result["covered"], {"TC-1": [delete], "TC-2": [count]})

    def test_a_jvm_selector_for_another_class_does_not_cover(self) -> None:
        os.makedirs(os.path.join(self.dir, "svc", "src", "test", "java", "com", "acme", "chat"))
        delete = self.write(os.path.join("svc", "src", "test", "java", "com", "acme", "chat", "DeleteTest.java"),
                            "class DeleteTest {}\n")
        cases = {
            "다른 클래스": "./gradlew test --tests com.acme.chat.OtherTest",
            "다른 패키지": "./gradlew test --tests org.other.DeleteTest",
            "이름이 더 긴 클래스": "./gradlew test --tests '*.SoftDeleteTest'",
            "넓은 선택자": "./gradlew test --tests 'com.acme.*'",
            "선택자 없이 이름만": "./gradlew test DeleteTest",
        }
        for why, command in cases.items():
            with self.subTest(why=why):
                result = gate.check(self.spec(command, "runner run src/count.test.js"), [delete, self.second],
                                    self.profile)
                self.assertEqual((codes(result["errors"]), result["missing"]), (["G001"], ["TC-1"]))

    def test_markers_in_files_are_not_what_counts_in_this_mode(self) -> None:
        marked = self.write("marked.test.js", "// tc: TC-1, TC-2, TC-9\ntest('x', () => {});\n")
        result = gate.check(self.spec("runner run", "runner run"), [marked], self.profile)
        self.assertEqual(result["missing"], ["TC-1", "TC-2"])
        self.assertEqual(result["warnings"], [], "이 방식에서는 파일 안의 표식을 읽지 않는다")

    def test_forbidden_patterns_are_still_checked(self) -> None:
        only = self.write(os.path.join("app", "src", "delete.test.js"), "test.only('지운다', () => {});\n")
        spec = self.spec("runner run src/delete.test.js", "runner run src/count.test.js")
        self.assertIn("G010", codes(gate.check(spec, [only, self.second], self.profile)["errors"]))

    def test_an_unknown_way_of_covering_is_not_read_as_covered(self) -> None:
        self.profile["markers"]["by"] = "trust-me"
        result = gate.check(make_spec(), [self.both_marked()], self.profile)
        self.assertEqual(codes(result["errors"]), ["G020"])
        self.assertEqual(result["covered"], {})


class FilesTest(GateCase):
    def test_g021_file_that_cannot_be_read(self) -> None:
        marked = self.both_marked()
        absent = os.path.join(self.dir, "none.test.js")
        result = gate.check(make_spec(), [marked, absent, self.dir], self.profile)
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G021", "G021"])
        self.assertEqual([error["where"] for error in result["errors"]], [absent, self.dir])
        self.assertIn(absent, result["errors"][0]["message"])
        self.assertEqual(list(result["files"]), [marked])

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "권한으로 읽기를 막을 수 없는 환경")
    def test_g021_file_without_read_permission(self) -> None:
        marked = self.both_marked()
        locked = self.write("locked.test.js", "// tc: TC-1\n")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o600)
        result = gate.check(make_spec(), [marked, locked], self.profile)
        self.assertEqual(codes(result["errors"]), ["G021"])
        self.assertEqual(result["errors"][0]["where"], locked)

    def test_g021_alone_blocks_when_every_tc_is_marked_elsewhere(self) -> None:
        result = gate.check(make_spec(), [self.both_marked(), os.path.join(self.dir, "none.test.js")], self.profile)
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], [])
        self.assertEqual(codes(result["errors"]), ["G021"])

    def test_binary_file_is_skipped_without_g021(self) -> None:
        binary = os.path.join(self.dir, "image.bin")
        with open(binary, "wb") as handle:
            handle.write(b"\x00\x01 tc: TC-9\ntest.only(\n")
        marked = self.both_marked()
        result = gate.check(make_spec(), [marked, binary], self.profile)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(list(result["files"]), [marked])

    def test_files_maps_each_given_path_to_its_content_hash(self) -> None:
        marked = self.both_marked()
        other = os.path.join(self.dir, "other.test.js")
        with open(other, "wb") as handle:
            handle.write(b"// \xff\r\ntest('b', () => {});")
        result = gate.check(make_spec(), [marked, other, marked], self.profile)
        expected = {}
        for path in (marked, other):
            with open(path, "rb") as handle:
                expected[path] = hashlib.sha256(handle.read()).hexdigest()[:16]
        self.assertEqual(result["files"], expected)
        self.assertEqual([len(value) for value in result["files"].values()], [16, 16])
        with open(marked, "a", encoding="utf-8") as handle:
            handle.write("\n")
        changed = gate.check(make_spec(), [marked, other], self.profile)["files"]
        self.assertNotEqual(changed[marked], expected[marked])
        self.assertEqual(changed[other], expected[other])

    def test_files_is_empty_without_files(self) -> None:
        self.assertEqual(gate.check(make_spec(), [], self.profile)["files"], {})


class ForbiddenTest(GateCase):
    def check_line(self, body: str) -> dict:
        return gate.check(make_spec(), [self.both_marked(body)], self.profile)

    def test_g010_each_default_pattern(self) -> None:
        for line, pattern_id in (("test.only('하나만', () => {});", "focused-test"),
                                 ("describe.only('묶음', () => {});", "focused-test"),
                                 ("test.only ('하나만', () => {});", "focused-test"),
                                 ("it.skip('건너뜀', () => {});", "skipped-test"),
                                 ("test.fixme('나중에', () => {});", "skipped-test"),
                                 ("test . skip ('건너뜀', () => {});", "skipped-test"),
                                 ("it.todo('나중에');", "skipped-test"),
                                 ("test('건너뜀', {skip: true}, () => {});", "skip-option"),
                                 ("test('하나만', { only: true }, () => {});", "skip-option"),
                                 ("@unittest.skip('나중에')", "py-skip"),
                                 ("    @pytest.mark.skip(reason='나중에')", "py-skip"),
                                 ("  await page.waitForTimeout(500);", "fixed-wait"),
                                 ("  await page.waitForTimeout (500);", "fixed-wait")):
            result = self.check_line(line + "\n")
            self.assertFalse(result["ok"], line)
            self.assertEqual(codes(result["errors"]), ["G010"], line)
            error = result["errors"][0]
            self.assertTrue(error["where"].endswith("list.test.js:3"), error["where"])
            self.assertIn(pattern_id, error["message"])
            message = next(e["message"] for e in DEFAULT_PROFILE["forbidden"] if e["id"] == pattern_id)
            self.assertIn(message, error["message"])

    def test_similar_lines_are_not_forbidden(self) -> None:
        result = self.check_line("test('only 라는 낱말', () => {});\nawait page.waitForSelector('li');\n"
                                 "const skip = contest.only;\ntest('건너뛰지 않음', {skip: false}, () => {});\n"
                                 "@pytest.mark.parametrize('n', [1, 2])\n")
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["warnings"], [])

    def test_allow_phrase_inside_a_string_is_not_allowed(self) -> None:
        for body in ("const note = 'forge-loop: allow x'; test.skip('환불', () => {});\n",
                     "const note = 'forge-loop: allow x';\ntest.skip('환불', () => {});\n",
                     "test.skip('forge-loop: allow x', () => {});\n",
                     "test.skip(\"환불 // forge-loop: allow x\", () => {});\n",
                     "forge-loop: allow x\ntest.skip('환불', () => {});\n"):
            result = self.check_line(body)
            self.assertFalse(result["ok"], body)
            self.assertEqual(codes(result["errors"]), ["G010"], body)
            self.assertEqual(result["warnings"], [], body)
            self.assertEqual(result["allowed"], [], body)

    def test_allow_in_each_comment_form(self) -> None:
        for body in ("/* forge-loop: allow 결제 대역이 아직 없다 */ test.skip('환불', () => {});\n",
                     "test.skip('환불', () => {}); /* forge-loop: allow 결제 대역이 아직 없다 */\n",
                     "# forge-loop: allow 결제 대역이 아직 없다\n@unittest.skip('환불')\n",
                     "<!-- forge-loop: allow 결제 대역이 아직 없다 -->\ntest.skip('환불', () => {});\n",
                     " * forge-loop: allow 결제 대역이 아직 없다\ntest.skip('환불', () => {});\n"):
            result = self.check_line(body)
            self.assertTrue(result["ok"], body)
            self.assertEqual(codes(result["warnings"]), ["G011"], body)
            self.assertEqual([item["reason"] for item in result["allowed"]], ["결제 대역이 아직 없다"], body)

    def test_allowed_lists_only_the_allowed_hits(self) -> None:
        path = self.both_marked("test.skip('환불', () => {}); // forge-loop: allow 결제 대역이 아직 없다\n"
                                "\ntest.only('취소', () => {});\n")
        result = gate.check(make_spec(), [path], self.profile)
        self.assertEqual(codes(result["errors"]), ["G010"])
        self.assertEqual(result["errors"][0]["where"], f"{path}:5")
        self.assertEqual(result["allowed"],
                         [{"where": f"{path}:3", "pattern": "skipped-test", "reason": "결제 대역이 아직 없다"}])

    def test_g011_allow_on_same_line(self) -> None:
        result = self.check_line("test.skip('환불', () => {}); // forge-loop: allow 결제 대역이 아직 없다\n")
        self.assertTrue(result["ok"])
        self.assertEqual(codes(result["warnings"]), ["G011"])
        warning = result["warnings"][0]
        self.assertTrue(warning["where"].endswith("list.test.js:3"))
        self.assertIn("skipped-test", warning["message"])
        self.assertIn("결제 대역이 아직 없다", warning["message"])

    def test_g011_allow_on_previous_line(self) -> None:
        result = self.check_line("// forge-loop: allow 결제 대역이 아직 없다\ntest.skip('환불', () => {});\n")
        self.assertTrue(result["ok"])
        self.assertEqual(codes(result["warnings"]), ["G011"])
        self.assertTrue(result["warnings"][0]["where"].endswith("list.test.js:4"))

    def test_allow_two_lines_above_is_not_allowed(self) -> None:
        result = self.check_line("// forge-loop: allow 결제 대역이 아직 없다\n\ntest.skip('환불', () => {});\n")
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G010"])
        self.assertEqual(result["warnings"], [])

    def test_allow_without_reason_is_not_allowed(self) -> None:
        for body in ("// forge-loop: allow\ntest.skip('환불', () => {});\n",
                     "// forge-loop: allow   \ntest.skip('환불', () => {});\n",
                     "test.skip('환불', () => {}); // forge-loop: allow\n",
                     "/* forge-loop: allow */ test.skip('환불', () => {});\n"):
            result = self.check_line(body)
            self.assertFalse(result["ok"], body)
            self.assertEqual(codes(result["errors"]), ["G010"], body)
            self.assertEqual(result["warnings"], [], body)

    def test_allow_covers_only_next_line(self) -> None:
        result = self.check_line("// forge-loop: allow 결제 대역이 아직 없다\ntest.skip('환불', () => {});\n"
                                 "test.skip('취소', () => {});\n")
        self.assertEqual(codes(result["errors"]), ["G010"])
        self.assertTrue(result["errors"][0]["where"].endswith(":5"))
        self.assertEqual(codes(result["warnings"]), ["G011"])

    def test_custom_pattern_from_profile(self) -> None:
        self.profile["forbidden"] = [{"id": "debug-print", "pattern": r"console\.log\(", "message": "출력이 남았다"}]
        result = self.check_line("console.log('x');\ntest.only('기본 패턴은 이제 없다', () => {});\n")
        self.assertEqual(codes(result["errors"]), ["G010"])
        self.assertIn("debug-print", result["errors"][0]["message"])
        self.assertIn("출력이 남았다", result["errors"][0]["message"])

    def test_g010_option_spread_over_lines(self) -> None:
        path = self.write("list.test.js", "// tc: TC-1, TC-2\ntest('검사', {\n  skip: true\n}, () => {});\n")
        result = gate.check(make_spec(), [path], self.profile)
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G010"])
        self.assertEqual(result["errors"][0]["where"], f"{path}:3")
        self.assertIn("skip-option", result["errors"][0]["message"])
        deeper = self.check_line("test('검사', {\n  timeout: 5,\n\n  only:\n    true,\n}, () => {});\n")
        self.assertEqual(codes(deeper["errors"]), ["G010"])
        self.assertTrue(deeper["errors"][0]["where"].endswith(":7"), deeper["errors"][0]["where"])

    def test_options_over_lines_without_skip_are_not_forbidden(self) -> None:
        result = self.check_line("test('검사', {\n  timeout: 5,\n  skip: false\n}, () => {});\n"
                                 "const options = { retries: 1 };\nconst skip = true;\n"
                                 "const label = 'skip: true';\n")
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["warnings"], [])

    def test_allow_around_a_match_spread_over_lines(self) -> None:
        reason = "결제 대역이 아직 없다"
        for label, body, line in (
            ("맞은 부분의 마지막 줄", f"test('검사', {{\n  skip: true // forge-loop: allow {reason}\n}}, () => {{}});\n", 4),
            ("마지막 줄의 윗줄", f"test('검사', {{\n  // forge-loop: allow {reason}\n  skip: true\n}}, () => {{}});\n", 5),
            ("첫 줄의 윗줄", f"// forge-loop: allow {reason}\ntest('검사', {{\n  timeout: 5,\n  skip: true\n}}, () => {{}});\n",
             6),
        ):
            with self.subTest(label):
                result = self.check_line(body)
                self.assertTrue(result["ok"], result["errors"])
                self.assertEqual(codes(result["warnings"]), ["G011"])
                self.assertEqual(result["allowed"], [
                    {"where": f"{os.path.join(self.dir, 'list.test.js')}:{line}", "pattern": "skip-option",
                     "reason": reason}])

    def test_allow_too_far_from_a_match_spread_over_lines_is_not_allowed(self) -> None:
        for body in ("// forge-loop: allow 사유\n\ntest('검사', {\n  timeout: 5,\n  skip: true\n}, () => {});\n",
                     "test('검사', {\n  // forge-loop: allow 사유\n  timeout: 5,\n  retries: 1,\n  skip: true\n"
                     "}, () => {});\n",
                     "test('검사', {\n  skip: true\n}, () => {});\n// forge-loop: allow 사유\n"):
            result = self.check_line(body)
            self.assertEqual(codes(result["errors"]), ["G010"], body)
            self.assertEqual(result["allowed"], [], body)

    def test_allow_phrase_inside_a_multiline_string_is_not_allowed(self) -> None:
        for body in ("const note = `\n// forge-loop: allow x\n`; test.skip('환불', () => {});\n",
                     "const note = `\n// forge-loop: allow x\ntest.skip('환불', () => {});\n`;\n",
                     "NOTE = '''\n# forge-loop: allow x\n@unittest.skip('환불')\n'''\n"):
            result = self.check_line(body)
            self.assertFalse(result["ok"], body)
            self.assertEqual(codes(result["errors"]), ["G010"], body)
            self.assertEqual(result["warnings"], [], body)
            self.assertEqual(result["allowed"], [], body)

    def test_allow_inside_a_multiline_comment_is_allowed(self) -> None:
        for body in ("/*\n forge-loop: allow 결제 대역이 아직 없다\n*/ test.skip('환불', () => {});\n",
                     "/* 설명\n   forge-loop: allow 결제 대역이 아직 없다 */\ntest.skip('환불', () => {});\n",
                     "<!-- 설명\n  forge-loop: allow 결제 대역이 아직 없다 -->\ntest.skip('환불', () => {});\n",
                     "const note = `\n글\n`; // forge-loop: allow 결제 대역이 아직 없다\ntest.skip('환불', () => {});\n"):
            result = self.check_line(body)
            self.assertTrue(result["ok"], body)
            self.assertEqual([item["reason"] for item in result["allowed"]], ["결제 대역이 아직 없다"], body)

    def test_profile_pattern_anchored_to_one_line_works_as_before(self) -> None:
        self.profile["forbidden"] = [{"id": "debugger", "pattern": r"^\s*debugger;$", "message": "멈춤이 남았다"},
                                     {"id": "pair", "pattern": r"first.*second", "message": "한 줄에 둘"}]
        result = self.check_line("debugger;\n  debugger;\nrun(); debugger;\n  debugger; // 설명\nfirst\nsecond\n"
                                 "first then second\n")
        self.assertEqual([(error["where"].rsplit(":", 1)[1], error["message"].split(":")[0])
                          for error in result["errors"]],
                         [("3", "금지 패턴 debugger"), ("4", "금지 패턴 debugger"), ("9", "금지 패턴 pair")])

    def test_same_pattern_twice_on_a_line_is_reported_once(self) -> None:
        result = self.check_line("test.skip('a', () => {}); test.skip('b', () => {});\n")
        self.assertEqual(codes(result["errors"]), ["G010"])

    def test_g020_bad_forbidden_regex(self) -> None:
        self.profile["forbidden"].append({"id": "broken", "pattern": "(", "message": "깨진 무늬"})
        result = self.check_line("test.only('하나만', () => {});\n")
        self.assertFalse(result["ok"])
        self.assertEqual(sorted(codes(result["errors"])), ["G010", "G020"])
        broken = next(e for e in result["errors"] if e["code"] == "G020")
        self.assertIn("broken", broken["message"])

    def test_g020_alone_blocks_clean_files(self) -> None:
        self.profile["forbidden"] = [{"id": "broken", "pattern": "[a-", "message": ""}]
        result = self.check_line("")
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G020"])

    def test_g020_bad_marker_regex(self) -> None:
        self.profile["markers"]["tc_regex"] = "tc: (TC-"
        result = self.check_line("")
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G020"])
        self.assertIn("markers.tc_regex", result["errors"][0]["message"])
        self.assertEqual(result["missing"], [])

    def test_g020_absent_for_valid_profile(self) -> None:
        result = self.check_line("")
        self.assertNotIn("G020", codes(result["errors"]))
        self.assertTrue(result["ok"])


class SealTest(GateCase):
    def test_unsealed_approval_passes_unless_the_profile_requires_a_seal(self) -> None:
        path = self.both_marked()
        self.assertIs(self.profile["approval"]["require_seal"], False)
        self.assertTrue(gate.check(make_spec(), [path], self.profile)["ok"])
        del self.profile["approval"]
        self.assertTrue(gate.check(make_spec(), [path], self.profile)["ok"])

    def test_require_seal_blocks_an_unsealed_approval(self) -> None:
        self.profile["approval"]["require_seal"] = True
        result = gate.check(make_spec(), [self.both_marked()], self.profile)
        self.assertFalse(result["ok"])
        self.assertEqual(codes(result["errors"]), ["G003"])
        self.assertIn("draft", result["errors"][0]["message"])

    def test_require_seal_accepts_a_matching_seal(self) -> None:
        self.profile["approval"]["require_seal"] = True
        spec = make_spec()
        spec["meta"]["approved_seal"] = fingerprint(spec)
        result = gate.check(spec, [self.both_marked()], self.profile)
        self.assertTrue(result["ok"], result["errors"])


def unapproved_spec(grade: int = 1) -> dict:
    """승인이 없고 기대값을 고치는 줄도 없는 명세."""
    spec = make_spec()
    spec["meta"].update({"approved_by": "", "approved_at": "", "grade": grade})
    spec["tcs"][1]["row"] = "new"
    return spec


class ApprovalGradeTest(GateCase):
    def test_default_profile_requires_approval_from_grade_two(self) -> None:
        self.assertEqual(self.profile["approval"]["required_from_grade"], 2)

    def test_low_grade_without_approval_passes(self) -> None:
        result = gate.check(unapproved_spec(1), [self.both_marked()], self.profile)
        self.assertNotIn("G003", codes(result["errors"]))
        self.assertTrue(result["ok"], result["errors"])

    def test_grade_at_threshold_without_approval_is_blocked(self) -> None:
        spec = unapproved_spec(2)
        self.assertEqual(lint_spec(spec, approval_from_grade=2)["status"], "draft")
        result = gate.check(spec, [self.both_marked()], self.profile)
        self.assertEqual(codes(result["errors"]), ["G003"])
        self.assertIn("draft", result["errors"][0]["message"])

    def test_expect_changed_without_approval_is_blocked_at_any_grade(self) -> None:
        spec = unapproved_spec(1)
        spec["tcs"][1]["row"] = "expect-changed"
        result = gate.check(spec, [self.both_marked()], self.profile)
        self.assertEqual(codes(result["errors"]), ["G003"])

    def test_threshold_zero_or_missing_always_requires_approval(self) -> None:
        path = self.both_marked()
        self.profile["approval"]["required_from_grade"] = 0
        self.assertEqual(codes(gate.check(unapproved_spec(1), [path], self.profile)["errors"]), ["G003"])
        del self.profile["approval"]["required_from_grade"]
        self.assertEqual(codes(gate.check(unapproved_spec(1), [path], self.profile)["errors"]), ["G003"])
        del self.profile["approval"]
        self.assertEqual(codes(gate.check(unapproved_spec(1), [path], self.profile)["errors"]), ["G003"])

    def test_threshold_of_wrong_type_falls_back_to_always(self) -> None:
        path = self.both_marked()
        for value in (True, "2", None, 2.0):
            with self.subTest(value=value):
                self.profile["approval"]["required_from_grade"] = value
                self.assertEqual(codes(gate.check(unapproved_spec(1), [path], self.profile)["errors"]), ["G003"])


if __name__ == "__main__":
    unittest.main()
