import copy
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from forge_loop import profile  # noqa: E402


class ProfileTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="forge-loop-profile-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write(self, content) -> str:
        path = os.path.join(self.folder, "profile.json")
        with open(path, "w", encoding="utf-8") as handle:
            if isinstance(content, str):
                handle.write(content)
            else:
                json.dump(content, handle, ensure_ascii=False)
        return path


class DefaultProfileTest(ProfileTestCase):
    def test_none_and_missing_file_give_defaults(self) -> None:
        self.assertEqual(profile.load_profile(None), profile.DEFAULT_PROFILE)
        self.assertEqual(profile.load_profile(os.path.join(self.folder, "none.json")), profile.DEFAULT_PROFILE)

    def test_result_is_a_copy(self) -> None:
        before = copy.deepcopy(profile.DEFAULT_PROFILE)
        loaded = profile.load_profile(None)
        loaded["forbidden"].append({"id": "x"})
        loaded["selection"]["full_when"].clear()
        loaded["runners"]["unit"] = "changed"
        self.assertEqual(profile.DEFAULT_PROFILE, before)
        self.assertEqual(profile.load_profile(None), before)

    def test_default_keys(self) -> None:
        self.assertEqual(set(profile.DEFAULT_PROFILE), {
            "version", "data_dir", "root", "criteria", "approval", "review", "runners", "markers", "forbidden",
            "selection", "risk_paths", "presentation", "skills", "spec_dir", "publish"})
        self.assertEqual(profile.DEFAULT_PROFILE["data_dir"], ".forge-loop")
        self.assertEqual(profile.DEFAULT_PROFILE["selection"]["max_files"], 150)
        self.assertEqual([item["id"] for item in profile.DEFAULT_PROFILE["forbidden"]],
                         ["focused-test", "skipped-test", "skip-option", "py-skip", "fixed-wait"])

    def test_default_approval_and_test_globs(self) -> None:
        self.assertEqual(profile.DEFAULT_PROFILE["approval"], {"require_seal": False, "required_from_grade": 2})
        self.assertEqual(profile.DEFAULT_PROFILE["selection"]["test_globs"], [])

    def test_defaults_ask_for_no_separate_review_and_no_other_project_folder(self) -> None:
        self.assertEqual(profile.DEFAULT_PROFILE["review"], {"required_from_grade": None})
        self.assertIsNone(profile.DEFAULT_PROFILE["root"])

    def test_defaults_read_markers_from_comments_and_know_no_empty_run(self) -> None:
        self.assertEqual(profile.DEFAULT_PROFILE["markers"]["by"], "comment")
        self.assertIsNone(profile.DEFAULT_PROFILE["selection"]["empty_run_pattern"])

    def test_example_profile_is_the_defaults_plus_a_required_review(self) -> None:
        with open(os.path.join(ROOT, "examples", "profile.json"), "r", encoding="utf-8") as handle:
            example = json.load(handle)
        expected = copy.deepcopy(profile.DEFAULT_PROFILE)
        expected["review"]["required_from_grade"] = 1
        self.assertEqual(example, expected, "실제로 쓸 때의 본보기는 등급 1부터 따로 평가를 요구한다")
        self.assertEqual(profile.load_profile(os.path.join(ROOT, "examples", "profile.json")), expected)

    def test_sandbox_profile_requires_a_review_too(self) -> None:
        loaded = profile.load_profile(os.path.join(ROOT, "examples", "sandbox", "profile.json"))
        self.assertEqual(loaded["review"], {"required_from_grade": 1})
        self.assertIsNone(loaded["root"])

    def test_default_marker_regex_finds_tc_ids(self) -> None:
        pattern = re.compile(profile.DEFAULT_PROFILE["markers"]["tc_regex"])
        found = pattern.search("// tc: TC-1, todo#TC-2")
        self.assertIsNotNone(found)
        self.assertEqual([part.strip() for part in found.group(1).split(",")], ["TC-1", "todo#TC-2"])
        self.assertIsNotNone(pattern.search("# covers=TC-10"))
        self.assertIsNone(pattern.search("// 표식이 없는 줄"))

    def test_default_forbidden_patterns_match_and_miss(self) -> None:
        patterns = {item["id"]: re.compile(item["pattern"]) for item in profile.DEFAULT_PROFILE["forbidden"]}
        hits = {
            "focused-test": ["test.only('a', () => {})", "test.only ('x', () => {})", "describe . only('x', () => {})"],
            "skipped-test": ["describe.skip('a', () => {})", "test . skip ('x', () => {})", "it.todo('나중에')",
                             "test.fixme ('x', () => {})"],
            "skip-option": ["test('x', {skip: true}, () => {})", "test('x', { only : true }, () => {})",
                            "it('x', { todo: true }, () => {})", "test('x', {\n  skip: true\n}, () => {})",
                            "test('x', {\n  timeout: 5,\n  only: true,\n}, () => {})"],
            "py-skip": ["@unittest.skip('나중에')", "    @pytest.mark.skip(reason='나중에')", "@pytest.mark.xfail",
                        "@ unittest . skipIf(True, '나중에')"],
            "fixed-wait": ["await page.waitForTimeout(500)", "await page.waitForTimeout (500)"],
        }
        misses = {
            "focused-test": ["test('only one', () => {})", "const only = contest.only;"],
            "skipped-test": ["describe('skip list', () => {})", "const skip = contest.skip;"],
            "skip-option": ["test('x', {skip: false}, () => {})", "const options = { skipped: true, readonly: true };",
                            "const skip = true;", "run({ retries: 1 });\nconst label = 'skip: true';",
                            "test('x', {\n  skip: false\n}, () => {})"],
            "py-skip": ["self.skipTest('나중에')", "@pytest.mark.parametrize('n', [1, 2])", "import unittest"],
            "fixed-wait": ["await page.waitForSelector('#a')"],
        }
        self.assertEqual(set(hits), set(patterns))
        for pattern_id, lines in hits.items():
            for line in lines:
                with self.subTest(pattern=pattern_id, hit=line):
                    self.assertTrue(patterns[pattern_id].search(line))
        for pattern_id, lines in misses.items():
            for line in lines:
                with self.subTest(pattern=pattern_id, miss=line):
                    self.assertFalse(patterns[pattern_id].search(line))


class MergeTest(ProfileTestCase):
    def test_deep_merge_keeps_unmentioned_keys(self) -> None:
        path = self.write({
            "data_dir": ".loop-data",
            "criteria": {"source": "docs/requirements.md"},
            "runners": {"unit": "node --test", "lint": "npm run lint"},
            "selection": {"related": "node --test {files}", "full_when": ["package.json"]},
            "risk_paths": [{"glob": "**/auth/**", "reason": "인증"}],
            "publish": {"target": "tracker"},
            "extra": {"anything": 1},
        })
        loaded = profile.load_profile(path)
        default = profile.DEFAULT_PROFILE
        self.assertEqual(loaded["data_dir"], ".loop-data")
        self.assertEqual(loaded["version"], "v0")
        self.assertEqual(loaded["criteria"], {"source": "docs/requirements.md", "id_pattern": None})
        self.assertEqual(loaded["runners"], {"unit": "node --test", "integration": None, "e2e": None,
                                             "screen": None, "sweep": None, "lint": "npm run lint"})
        self.assertEqual(loaded["selection"], {"related": "node --test {files}", "full": None, "max_files": 150,
                                               "full_when": ["package.json"], "test_globs": [],
                                               "empty_run_pattern": None},
                         "목록은 합치지 않고 통째로 바꾼다")
        self.assertEqual(loaded["approval"], {"require_seal": False, "required_from_grade": 2})
        self.assertEqual(loaded["markers"], default["markers"])
        self.assertEqual(loaded["forbidden"], default["forbidden"])
        self.assertEqual(loaded["presentation"], default["presentation"])
        self.assertEqual(loaded["risk_paths"], [{"glob": "**/auth/**", "reason": "인증"}])
        self.assertEqual(loaded["publish"], {"target": "tracker"})
        self.assertEqual(loaded["extra"], {"anything": 1}, "모르는 키도 버리지 않는다")

    def test_approval_and_test_globs_can_be_set(self) -> None:
        loaded = profile.load_profile(self.write({
            "approval": {"require_seal": True},
            "selection": {"test_globs": ["test/**", "*.test.js"]},
        }))
        self.assertEqual(loaded["approval"], {"require_seal": True, "required_from_grade": 2})
        always = profile.load_profile(self.write({"approval": {"required_from_grade": 0}}))
        self.assertEqual(always["approval"], {"require_seal": False, "required_from_grade": 0})
        self.assertEqual(loaded["selection"]["test_globs"], ["test/**", "*.test.js"])
        self.assertEqual(loaded["selection"]["full_when"], profile.DEFAULT_PROFILE["selection"]["full_when"])

    def test_root_review_marker_source_and_empty_run_pattern_can_be_set(self) -> None:
        loaded = profile.load_profile(self.write({
            "root": "../project", "review": {"required_from_grade": 1},
            "markers": {"by": "command"}, "selection": {"empty_run_pattern": "^No tests found"},
        }))
        self.assertEqual(loaded["root"], "../project")
        self.assertEqual(loaded["review"], {"required_from_grade": 1})
        self.assertEqual(loaded["markers"]["by"], "command")
        self.assertEqual(loaded["markers"]["tc_regex"], profile.DEFAULT_PROFILE["markers"]["tc_regex"])
        self.assertEqual(loaded["selection"]["empty_run_pattern"], "^No tests found")
        nothing = profile.load_profile(self.write({"root": None, "review": {"required_from_grade": None},
                                                   "selection": {"empty_run_pattern": None}}))
        self.assertEqual(nothing, profile.DEFAULT_PROFILE, "null은 기본값과 같다")
        self.assertEqual(profile.load_profile(self.write({"review": {"required_from_grade": 0}}))["review"],
                         {"required_from_grade": 0}, "0은 「모든 등급에서 평가」이지 「요구하지 않음」이 아니다")

    def test_empty_object_gives_defaults(self) -> None:
        self.assertEqual(profile.load_profile(self.write({})), profile.DEFAULT_PROFILE)

    def test_list_can_be_emptied(self) -> None:
        self.assertEqual(profile.load_profile(self.write({"forbidden": []}))["forbidden"], [])

    def test_null_over_object_or_list_keeps_default(self) -> None:
        loaded = profile.load_profile(self.write({"selection": None, "forbidden": None, "criteria": {"source": None}}))
        self.assertEqual(loaded, profile.DEFAULT_PROFILE)

    def test_merge_does_not_change_defaults(self) -> None:
        before = copy.deepcopy(profile.DEFAULT_PROFILE)
        profile.load_profile(self.write({"selection": {"max_files": 10}, "runners": {"unit": "x"}}))
        self.assertEqual(profile.DEFAULT_PROFILE, before)

    def test_wrong_shapes_are_rejected(self) -> None:
        cases = {
            "객체 자리에 글자": {"selection": "full"},
            "객체 자리에 목록": {"runners": ["node --test"]},
            "목록 자리에 글자": {"forbidden": "none"},
            "목록 자리에 객체": {"selection": {"full_when": {"a": 1}}},
            "수 자리에 글자": {"selection": {"max_files": "150"}},
            "수 자리에 참·거짓": {"selection": {"max_files": True}},
            "글자 자리에 수": {"data_dir": 3},
            "글자 자리에 null": {"data_dir": None},
            "참·거짓 자리에 글자": {"approval": {"require_seal": "yes"}},
            "참·거짓 자리에 수": {"approval": {"require_seal": 1}},
            "객체 자리에 참·거짓": {"approval": True},
            "수 자리에 글자(required_from_grade)": {"approval": {"required_from_grade": "2"}},
            "수 자리에 참·거짓(required_from_grade)": {"approval": {"required_from_grade": True}},
            "수 자리에 null(required_from_grade)": {"approval": {"required_from_grade": None}},
            "목록 자리에 글자(test_globs)": {"selection": {"test_globs": "test/**"}},
            "글자 자리에 수(root)": {"root": 3},
            "글자 자리에 목록(root)": {"root": ["../project"]},
            "빈 글자(root)": {"root": " "},
            "객체 자리에 수(review)": {"review": 1},
            "수 자리에 글자(review.required_from_grade)": {"review": {"required_from_grade": "1"}},
            "수 자리에 참·거짓(review.required_from_grade)": {"review": {"required_from_grade": True}},
            "수 자리에 소수(review.required_from_grade)": {"review": {"required_from_grade": 1.5}},
            "모르는 값(markers.by)": {"markers": {"by": "filename"}},
            "글자 자리에 null(markers.by)": {"markers": {"by": None}},
            "글자 자리에 수(markers.by)": {"markers": {"by": 1}},
            "글자 자리에 수(empty_run_pattern)": {"selection": {"empty_run_pattern": 0}},
            "글자 자리에 목록(empty_run_pattern)": {"selection": {"empty_run_pattern": ["^Ran 0 tests"]}},
        }
        for why, content in cases.items():
            with self.subTest(why=why):
                with self.assertRaises(ValueError):
                    profile.load_profile(self.write(content))

    def test_broken_json_and_non_object_are_rejected(self) -> None:
        for content in ("{not json", "", "[1, 2]", '"글자"'):
            with self.subTest(content=content):
                with self.assertRaises(ValueError):
                    profile.load_profile(self.write(content))


class LedgerPathTest(unittest.TestCase):
    def test_ledger_path(self) -> None:
        base = os.path.join(os.sep, "work", "project")
        self.assertEqual(profile.ledger_path(profile.DEFAULT_PROFILE, base),
                         os.path.join(base, ".forge-loop", "ledger.jsonl"))
        self.assertEqual(profile.ledger_path({"data_dir": "var/loop"}, base),
                         os.path.join(base, "var", "loop", "ledger.jsonl"))
        self.assertEqual(profile.ledger_path({}, base), os.path.join(base, ".forge-loop", "ledger.jsonl"))
        absolute = os.path.join(os.sep, "data", "loop")
        self.assertEqual(profile.ledger_path({"data_dir": absolute}, base), os.path.join(absolute, "ledger.jsonl"))

    def test_ledger_stays_next_to_the_profile_even_when_the_project_is_elsewhere(self) -> None:
        profile_dir = os.path.join(os.sep, "work", "notes")
        elsewhere = {"root": os.path.join(os.sep, "work", "project"), "data_dir": "records"}
        self.assertEqual(profile.ledger_path(elsewhere, profile_dir),
                         os.path.join(profile_dir, "records", "ledger.jsonl"),
                         "기록 폴더는 프로젝트 폴더가 아니라 프로필 파일이 있는 폴더 기준이다")


class ProjectRootTest(ProfileTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.real = os.path.realpath(self.folder)
        self.profile_dir = os.path.join(self.real, "notes")
        self.project = os.path.join(self.real, "project")
        os.mkdir(self.profile_dir)
        os.mkdir(self.project)

    def test_without_root_the_project_is_the_profile_folder(self) -> None:
        self.assertEqual(profile.project_root(profile.DEFAULT_PROFILE, self.profile_dir), self.profile_dir)
        self.assertEqual(profile.project_root({}, self.profile_dir), self.profile_dir)

    def test_relative_root_is_read_from_the_profile_folder(self) -> None:
        self.assertEqual(profile.project_root({"root": "../project"}, self.profile_dir), self.project)
        self.assertEqual(profile.project_root({"root": "."}, self.profile_dir), self.profile_dir)

    def test_absolute_root_is_used_as_it_is(self) -> None:
        self.assertEqual(profile.project_root({"root": self.project}, self.profile_dir), self.project)

    def test_root_given_through_a_link_is_the_real_folder(self) -> None:
        link = os.path.join(self.real, "link")
        os.symlink(self.project, link)
        self.assertEqual(profile.project_root({"root": link}, self.profile_dir), self.project)
        self.assertEqual(profile.project_root({"root": "../link"}, self.profile_dir), self.project)


class MatchGlobTest(unittest.TestCase):
    MATCHES = [
        ("package.json", "package.json"),
        ("apps/web/package.json", "package.json"),
        ("vite.config.ts", "*.config.*"),
        ("apps/web/vite.config.ts", "*.config.*"),
        ("messages/ko.json", "**/messages/**"),
        ("src/messages/ko/common.json", "**/messages/**"),
        ("packages/ui/src/button.js", "**/packages/**"),
        ("src/auth/login.py", "**/auth/**"),
        ("src/a.js", "src/*.js"),
        ("src/a.test.js", "src/**/*.test.js"),
        ("src/x/y/a.test.js", "src/**/*.test.js"),
        ("./src/a.js", "src/?.js"),
        ("src\\a.js", "src/*.js"),
        ("docs/a1.md", "docs/a[0-9].md"),
        ("docs/ab.md", "docs/a[!0-9].md"),
        ("dist/app/main.js", "dist/"),
        ("apps/web/dist/main.js", "dist/"),
        ("a/b/c.txt", "**"),
        ("package.json", "/package.json"),
        ("src/a.js", "src/**"),
    ]

    MISSES = [
        ("package.json.bak", "package.json"),
        ("apps/web/package.json", "/package.json"),
        ("src/x/a.js", "src/*.js"),
        ("lib/src/a.js", "src/*.js"),
        ("src/ab.js", "src/?.js"),
        ("src/messages.json", "**/messages/**"),
        ("src/my-messages/ko.json", "**/messages/**"),
        ("src/author/x.py", "**/auth/**"),
        ("SRC/a.js", "src/*.js"),
        ("src/a.spec.js", "src/**/*.test.js"),
        ("test/a.test.js", "src/**/*.test.js"),
        ("docs/ab.md", "docs/a[0-9].md"),
        ("config/app.json", "*.config.*"),
        ("distribution/main.js", "dist/"),
        ("", "*"),
        ("src/a.js", ""),
    ]

    def test_matches(self) -> None:
        self.assertGreaterEqual(len(self.MATCHES), 5)
        for path, pattern in self.MATCHES:
            with self.subTest(path=path, pattern=pattern):
                self.assertIs(profile.match_glob(path, pattern), True)

    def test_misses(self) -> None:
        self.assertGreaterEqual(len(self.MISSES), 5)
        for path, pattern in self.MISSES:
            with self.subTest(path=path, pattern=pattern):
                self.assertIs(profile.match_glob(path, pattern), False)

    def test_default_full_when_patterns(self) -> None:
        patterns = profile.DEFAULT_PROFILE["selection"]["full_when"]

        def hit(path: str) -> bool:
            return any(profile.match_glob(path, pattern) for pattern in patterns)

        for path in ("package.json", "apps/web/package.json", "jest.config.js", "src/messages/ko.json",
                     "packages/ui/index.js"):
            with self.subTest(path=path):
                self.assertTrue(hit(path))
        for path in ("src/todo.js", "test/todo.test.js", "README.md", "src/config/index.js", "src/package.js"):
            with self.subTest(path=path):
                self.assertFalse(hit(path))


if __name__ == "__main__":
    unittest.main()
