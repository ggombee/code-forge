from __future__ import annotations

import copy
import os
import shlex
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))

from forge_loop import selection  # noqa: E402
from forge_loop.profile import DEFAULT_PROFILE  # noqa: E402


def make_profile(with_commands: bool = True, max_files: int = 150) -> dict:
    profile = copy.deepcopy(DEFAULT_PROFILE)
    profile["selection"]["max_files"] = max_files
    if with_commands:
        profile["selection"]["related"] = "node --test --related {files}"
        profile["selection"]["full"] = "node --test"
    return profile


class DecideTest(unittest.TestCase):
    def test_unknown_changed_is_full(self) -> None:
        result = selection.decide(None, make_profile())
        self.assertEqual(result["mode"], "full")
        self.assertEqual(result["files"], [])
        self.assertEqual(result["command"], "node --test")
        self.assertIn("알 수 없", result["reason"])

    def test_empty_changed_is_none(self) -> None:
        result = selection.decide([], make_profile())
        self.assertEqual(result["mode"], "none")
        self.assertEqual(result["files"], [])
        self.assertIsNone(result["command"])

    def test_plain_files_are_related(self) -> None:
        changed = ["src/list.js", "src/count.js"]
        result = selection.decide(changed, make_profile())
        self.assertEqual(result["mode"], "related")
        self.assertEqual(result["files"], changed)
        self.assertEqual(result["command"], "node --test --related src/list.js src/count.js")
        self.assertIn("2개", result["reason"])
        self.assertIn("150", result["reason"])

    def test_full_when_patterns(self) -> None:
        for path, pattern in (("package.json", "package.json"),
                              ("apps/web/package.json", "package.json"),
                              ("apps/web/build.config.js", "*.config.*"),
                              ("src/messages/ko.json", "**/messages/**"),
                              ("repo/packages/ui/button.js", "**/packages/**")):
            changed = ["src/list.js", path]
            result = selection.decide(changed, make_profile())
            self.assertEqual(result["mode"], "full", path)
            self.assertEqual(result["files"], changed)
            self.assertEqual(result["command"], "node --test")
            self.assertIn(path, result["reason"])
            self.assertIn(pattern, result["reason"])

    def test_near_misses_stay_related(self) -> None:
        changed = ["src/package.json.md", "src/config/list.js", "src/messages.js", "src/my-package.jsonx"]
        result = selection.decide(changed, make_profile())
        self.assertEqual(result["mode"], "related", result["reason"])

    def test_custom_full_when(self) -> None:
        profile = make_profile()
        profile["selection"]["full_when"] = ["db/schema/**"]
        self.assertEqual(selection.decide(["db/schema/orders.sql"], profile)["mode"], "full")
        self.assertEqual(selection.decide(["package.json"], profile)["mode"], "related")

    def test_exactly_max_files_is_related(self) -> None:
        changed = [f"src/f{index}.js" for index in range(3)]
        result = selection.decide(changed, make_profile(max_files=3))
        self.assertEqual(result["mode"], "related")

    def test_one_over_max_files_is_full(self) -> None:
        changed = [f"src/f{index}.js" for index in range(4)]
        result = selection.decide(changed, make_profile(max_files=3))
        self.assertEqual(result["mode"], "full")
        self.assertEqual(result["files"], changed)
        self.assertEqual(result["command"], "node --test")
        self.assertIn("4개", result["reason"])
        self.assertIn("3개", result["reason"])

    def test_full_when_wins_over_count(self) -> None:
        changed = [f"src/f{index}.js" for index in range(4)] + ["package.json"]
        result = selection.decide(changed, make_profile(max_files=3))
        self.assertEqual(result["mode"], "full")
        self.assertIn("package.json", result["reason"])

    def test_paths_are_shell_quoted(self) -> None:
        changed = ["src/my list.js", "src/it's.js", 'src/"q".js', "src/a;b.js", "src/plain.js"]
        result = selection.decide(changed, make_profile())
        self.assertEqual(result["mode"], "related")
        self.assertEqual(shlex.split(result["command"]), ["node", "--test", "--related"] + changed)
        self.assertIn("'src/my list.js'", result["command"])
        self.assertIn(" src/plain.js", result["command"])

    def test_commands_are_none_without_profile_commands(self) -> None:
        profile = make_profile(with_commands=False)
        self.assertIsNone(selection.decide(["src/list.js"], profile)["command"])
        self.assertIsNone(selection.decide(None, profile)["command"])
        self.assertIsNone(selection.decide(["package.json"], profile)["command"])

    def test_missing_selection_section_uses_defaults(self) -> None:
        self.assertEqual(selection.decide(["src/list.js"], {})["mode"], "full")
        self.assertEqual(selection.decide(["package.json"], {})["mode"], "full")
        self.assertEqual(selection.decide([], {})["mode"], "none")
        only_related = {"selection": {"related": "node --test --related {files}"}}
        self.assertEqual(selection.decide(["src/list.js"], only_related)["mode"], "related")
        self.assertEqual(selection.decide(["package.json"], only_related)["mode"], "full")

    def test_no_related_command_is_full(self) -> None:
        for related in (None, "", "   "):
            with self.subTest(related=related):
                profile = make_profile(with_commands=False)
                profile["selection"]["full"] = "python3 -m unittest"
                profile["selection"]["related"] = related
                result = selection.decide(["src/a.py"], profile)
                self.assertEqual(result["mode"], "full")
                self.assertEqual(result["command"], "python3 -m unittest")
                self.assertEqual(result["files"], ["src/a.py"])
                self.assertIn("selection.related", result["reason"])
        self.assertEqual(selection.decide([], make_profile(with_commands=False))["mode"], "none")

    def test_source_file_outside_test_globs_is_full(self) -> None:
        profile = make_profile()
        profile["selection"]["related"] = "node --test {files}"
        unset = selection.decide(["src/todo.js"], profile)
        self.assertEqual((unset["mode"], unset["command"]), ("related", "node --test src/todo.js"),
                         "무늬가 없으면 실행 도구가 소스 경로도 받는다고 본다")
        profile["selection"]["test_globs"] = ["test/**"]
        for changed in (["src/todo.js"], ["test/todo.test.js", "src/todo.js"], ["tests/todo.test.js"]):
            with self.subTest(changed=changed):
                result = selection.decide(changed, profile)
                self.assertEqual(result["mode"], "full")
                self.assertEqual(result["command"], "node --test")
                self.assertEqual(result["files"], changed)
                self.assertIn("test/**", result["reason"])
        self.assertIn("src/todo.js", selection.decide(["test/a.test.js", "src/todo.js"], profile)["reason"])

    def test_only_test_files_are_related(self) -> None:
        profile = make_profile()
        profile["selection"]["related"] = "node --test {files}"
        profile["selection"]["test_globs"] = ["test/**", "*.spec.js"]
        changed = ["test/todo.test.js", "test/unit/count.test.js", "src/pages/list.spec.js"]
        result = selection.decide(changed, profile)
        self.assertEqual(result["mode"], "related")
        self.assertEqual(result["files"], changed)
        self.assertEqual(result["command"],
                         "node --test test/todo.test.js test/unit/count.test.js src/pages/list.spec.js")
        self.assertIn("테스트 파일", result["reason"])

    def test_full_when_and_count_still_win_over_test_globs(self) -> None:
        profile = make_profile(max_files=1)
        profile["selection"]["test_globs"] = ["test/**"]
        self.assertIn("package.json", selection.decide(["test/a.test.js", "package.json"], profile)["reason"])
        self.assertIn("상한", selection.decide(["test/a.test.js", "test/b.test.js"], profile)["reason"])

    def test_path_that_looks_like_an_option_is_not_read_as_one(self) -> None:
        profile = make_profile()
        profile["selection"]["related"] = "node --test {files}"
        result = selection.decide(["--help"], profile)
        self.assertEqual(result["mode"], "related")
        self.assertEqual(result["command"], "node --test ./--help")
        self.assertEqual(result["files"], ["--help"])
        changed = ["-x.test.js", "src/-y.js", "- z.js", "src/list.js"]
        command = selection.decide(changed, profile)["command"]
        self.assertEqual(shlex.split(command),
                         ["node", "--test", "./-x.test.js", "src/-y.js", "./- z.js", "src/list.js"])

    def test_input_list_is_not_shared(self) -> None:
        changed = ["src/list.js"]
        result = selection.decide(changed, make_profile())
        result["files"].append("x")
        self.assertEqual(changed, ["src/list.js"])


if __name__ == "__main__":
    unittest.main()
