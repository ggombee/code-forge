from __future__ import annotations

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))

from forge_loop import grade  # noqa: E402
from forge_loop.profile import DEFAULT_PROFILE  # noqa: E402


def make_profile() -> dict:
    profile = copy.deepcopy(DEFAULT_PROFILE)
    profile["risk_paths"] = [{"glob": "**/auth/**", "reason": "인증"}, {"glob": "db/migrations/**", "reason": "데이터 구조"}]
    profile["presentation"]["text_only_extensions"] = [".jsx"]
    return profile


def file_diff(path: str, hunk: str, header: str = "@@ -10,5 +10,5 @@") -> str:
    return (f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n"
            f"--- a/{path}\n+++ b/{path}\n{header}\n{hunk}")


SPACING = file_diff("src/list.css", (
    " .todo-item {\n"
    "-  margin-top: 4px;\n"
    "-  padding: 8px 12px;\n"
    "+  margin-top: 8px;\n"
    "+  padding: 8px 16px;\n"
    "   color: #333;\n"
    " }\n"), "@@ -10,5 +10,5 @@ .todo-list {")

SPACING_FAMILY = file_diff("src/list.scss", (
    " .todo-item {\n"
    "-  row-gap: 4px;\n"
    "+  row-gap: 8px;\n"
    "+  column-gap: 8px;\n"
    "+  padding-inline: 12px;\n"
    "+  margin-block-end: 2px;\n"
    "+  font-size: 14px;\n"
    "+  line-height: 1.5;\n"
    "+  letter-spacing: -0.01em;\n"
    "+  gap: $space-2;\n"
    " }\n"), "@@ -1,3 +1,10 @@")

COLOR = file_diff("src/list.css", (
    " .todo-item {\n"
    "   margin-top: 4px;\n"
    "-  color: #333;\n"
    "+  color: #c00;\n"
    " }\n"), "@@ -10,4 +10,4 @@")

SELECTOR = file_diff("src/list.css", (
    "-.todo-item {\n"
    "+.todo-item:not(.done) {\n"
    "   margin-top: 4px;\n"
    " }\n"), "@@ -10,3 +10,3 @@")

BRACE = file_diff("src/list.css", (
    " .todo-item {\n"
    "   margin-top: 4px;\n"
    "+}\n"
    "+.todo-count {\n"
    "+  margin-top: 4px;\n"
    " }\n"), "@@ -10,3 +10,6 @@")

TEXT_ONLY = file_diff("src/TodoList.jsx", (
    " export function TodoList({ items }) {\n"
    "-  const title = \"할 일\";\n"
    "-    <h1 className=\"title\">목록 보기</h1>\n"
    "+  const title = \"오늘 할 일\";\n"
    "+    <h1 className=\"title\">전체 목록</h1>\n"
    " }\n"), "@@ -1,4 +1,4 @@")

IDENTIFIER = file_diff("src/TodoList.jsx", (
    " export function TodoList({ items }) {\n"
    "-  return <h1>{items.length}건</h1>;\n"
    "+  return <h1>{items.size}건</h1>;\n"
    " }\n"), "@@ -1,3 +1,3 @@")

TEXT_ADDED_LINE = file_diff("src/TodoList.jsx", (
    " export function TodoList({ items }) {\n"
    "-  const title = \"할 일\";\n"
    "+  const title = \"오늘 할 일\";\n"
    "+  const hint = \"끝낸 일은 지운다\";\n"
    " }\n"), "@@ -1,3 +1,4 @@")

TEMPLATE = file_diff("src/TodoList.jsx", (
    "-  const label = `${count}건`;\n"
    "+  const label = `${total}건`;\n"), "@@ -3 +3 @@")

LOGIC = file_diff("src/count.js", (
    " export function count(items) {\n"
    "-  return items.length;\n"
    "+  return items.filter((item) => !item.done).length;\n"
    " }\n"), "@@ -1,3 +1,3 @@")

RENAME = ("diff --git a/src/list.css b/src/todo.css\nsimilarity index 100%\n"
          "rename from src/list.css\nrename to src/todo.css\n")

NEW_FILE = ("diff --git a/src/extra.css b/src/extra.css\nnew file mode 100644\nindex 0000000..2222222\n"
            "--- /dev/null\n+++ b/src/extra.css\n@@ -0,0 +1 @@\n+margin-top: 4px;\n")


class RiskTest(unittest.TestCase):
    def test_risk_path_is_grade_2(self) -> None:
        result = grade.suggest(["src/auth/session.js", "src/list.css"], None, make_profile())
        self.assertEqual(result["grade"], 2)
        self.assertTrue(result["confident"])
        self.assertEqual(len(result["evidence"]), 1)
        self.assertIn("src/auth/session.js", result["evidence"][0])
        self.assertIn("인증", result["evidence"][0])

    def test_risk_wins_over_spacing_diff(self) -> None:
        diff = SPACING.replace("src/list.css", "src/auth/login.css")
        result = grade.suggest(["src/auth/login.css"], diff, make_profile())
        self.assertEqual(result["grade"], 2)

    def test_risk_file_only_in_diff_is_still_grade_2(self) -> None:
        diff = SPACING + file_diff("db/migrations/002_orders.sql", "+ALTER TABLE orders ADD note TEXT;\n", "@@ -0,0 +1 @@")
        result = grade.suggest(["src/list.css"], diff, make_profile())
        self.assertEqual(result["grade"], 2)
        self.assertIn("데이터 구조", result["evidence"][0])

    def test_same_path_without_risk_profile_is_not_2(self) -> None:
        result = grade.suggest(["src/auth/session.js"], None, copy.deepcopy(DEFAULT_PROFILE))
        self.assertEqual(result["grade"], 1)

    def test_near_miss_path_is_not_2(self) -> None:
        result = grade.suggest(["src/author/list.js"], LOGIC.replace("src/count.js", "src/author/list.js"),
                               make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])


class StyleTest(unittest.TestCase):
    def test_spacing_only_is_grade_0(self) -> None:
        result = grade.suggest(["src/list.css"], SPACING, make_profile())
        self.assertEqual(result, {"grade": 0, "evidence": result["evidence"], "confident": True})
        self.assertEqual(len(result["evidence"]), 1)

    def test_spacing_family_properties_are_grade_0(self) -> None:
        result = grade.suggest(["src/list.scss"], SPACING_FAMILY, make_profile())
        self.assertEqual(result["grade"], 0, result["evidence"])

    def test_color_change_is_grade_1(self) -> None:
        result = grade.suggest(["src/list.css"], COLOR, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])
        self.assertIn("src/list.css:12", result["evidence"][0])
        self.assertIn("color", result["evidence"][0])

    def test_selector_change_is_grade_1(self) -> None:
        result = grade.suggest(["src/list.css"], SELECTOR, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])
        self.assertIn("src/list.css:10", result["evidence"][0])

    def test_brace_change_is_grade_1(self) -> None:
        result = grade.suggest(["src/list.css"], BRACE, make_profile())
        self.assertEqual(result["grade"], 1)

    def test_other_properties_are_grade_1(self) -> None:
        for line in ("display: none;", "margin-top: 4px; color: red;", "$gap: 4px;", "--gap: 4px;",
                     "font-size-adjust: 0.5;", "margin-top: 4px", "width: 10px;"):
            diff = file_diff("src/list.css", f" .a {{\n+  {line}\n }}\n", "@@ -1,2 +1,3 @@")
            result = grade.suggest(["src/list.css"], diff, make_profile())
            self.assertEqual(result["grade"], 1, line)

    def test_removed_line_that_looks_like_header_is_still_read(self) -> None:
        diff = file_diff("src/list.css", " .a {\n--- x\n+  margin: 0;\n }\n", "@@ -1,3 +1,3 @@")
        result = grade.suggest(["src/list.css"], diff, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])

    def test_rename_and_new_file_are_grade_1(self) -> None:
        self.assertEqual(grade.suggest(["src/todo.css"], RENAME, make_profile())["grade"], 1)
        self.assertEqual(grade.suggest(["src/extra.css"], NEW_FILE, make_profile())["grade"], 1)

    def test_evidence_is_capped(self) -> None:
        lines = "".join(f"+  color: #{index}{index}{index};\n" for index in range(8))
        diff = file_diff("src/list.css", lines, "@@ -1,0 +2,8 @@")
        result = grade.suggest(["src/list.css"], diff, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertEqual(len(result["evidence"]), grade.MAX_EVIDENCE + 1)
        self.assertIn("3건", result["evidence"][-1])


class TextOnlyTest(unittest.TestCase):
    def test_text_only_change_is_grade_0(self) -> None:
        result = grade.suggest(["src/TodoList.jsx"], TEXT_ONLY, make_profile())
        self.assertEqual(result["grade"], 0, result["evidence"])
        self.assertTrue(result["confident"])

    def test_identifier_change_is_grade_1(self) -> None:
        result = grade.suggest(["src/TodoList.jsx"], IDENTIFIER, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])
        self.assertIn("src/TodoList.jsx:2", result["evidence"][0])

    def test_unpaired_lines_are_grade_1(self) -> None:
        result = grade.suggest(["src/TodoList.jsx"], TEXT_ADDED_LINE, make_profile())
        self.assertEqual(result["grade"], 1)

    def test_template_expression_change_is_grade_1(self) -> None:
        result = grade.suggest(["src/TodoList.jsx"], TEMPLATE, make_profile())
        self.assertEqual(result["grade"], 1)

    def test_same_diff_is_grade_1_when_extension_not_listed(self) -> None:
        result = grade.suggest(["src/TodoList.jsx"], TEXT_ONLY, copy.deepcopy(DEFAULT_PROFILE))
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])

    def test_style_and_text_together_are_grade_0(self) -> None:
        result = grade.suggest(["src/list.css", "./src/TodoList.jsx"], SPACING + TEXT_ONLY, make_profile())
        self.assertEqual(result["grade"], 0, result["evidence"])

    def suggest_json(self, before: str, after: str) -> dict:
        profile = make_profile()
        profile["presentation"]["text_only_extensions"] = [".json"]
        diff = file_diff("src/labels.json", f" {{\n-  {before}\n+  {after}\n }}\n", "@@ -1,3 +1,3 @@")
        return grade.suggest(["src/labels.json"], diff, profile)

    def test_quoted_key_change_is_grade_1(self) -> None:
        result = self.suggest_json('"delete": "삭제"', '"create": "삭제"')
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])
        self.assertIn("src/labels.json:2", result["evidence"][0])

    def test_quoted_identifier_like_values_are_grade_1(self) -> None:
        for before, after in (('"mode": "dark"', '"mode": "light"'),
                              ('"icon": "img/trash.svg"', '"icon": "img/bin.svg"'),
                              ('"event": "todo:deleted"', '"event": "todo:removed"'),
                              ("'size': 'sm'", "'size': 'lg'"),
                              ('"삭제": "delete"', '"삭제": "remove"')):
            with self.subTest(before=before, after=after):
                self.assertEqual(self.suggest_json(before, after)["grade"], 1)

    def test_quoted_text_change_next_to_same_key_is_grade_0(self) -> None:
        for before, after in (('"title": "삭제"', '"title": "지우기"'),
                              ('"title": "Delete item"', '"title": "Remove this item"'),
                              ('"title": "할 일 삭제"', '"title": "Delete item"')):
            with self.subTest(before=before, after=after):
                result = self.suggest_json(before, after)
                self.assertEqual(result["grade"], 0, result["evidence"])
                self.assertTrue(result["confident"])

    def test_quoted_change_without_space_or_non_ascii_on_both_sides_is_grade_1(self) -> None:
        # 공백도 비ASCII도 없는 따옴표 안은 코드 조각일 수 있다. 한쪽만 글자여도 0을 주지 않는다
        for before, after in (('"title": "Delete?"', '"title": "Delete!"'),
                              ('"title": ""', '"title": "지우기"'),
                              ('"title": "삭제"', '"title": "remove()"'),
                              ('"title": "a()"', '"title": "b()"')):
            with self.subTest(before=before, after=after):
                result = self.suggest_json(before, after)
                self.assertEqual(result["grade"], 1)
                self.assertTrue(result["confident"])

    def suggest_jsx(self, before: str, after: str) -> dict:
        diff = file_diff("src/TodoList.jsx", f" function A() {{\n-{before}\n+{after}\n }}\n", "@@ -1,3 +1,3 @@")
        return grade.suggest(["src/TodoList.jsx"], diff, make_profile())

    def test_code_inside_quotes_is_grade_1(self) -> None:
        result = self.suggest_jsx("  eval('allowed()')", "  eval('forbidden()')")
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])
        self.assertIn("src/TodoList.jsx:2", result["evidence"][0])
        same = self.suggest_jsx("  eval('allowed()'); // 설명", "  eval('allowed()'); // 설명")
        self.assertEqual(same["grade"], 0, same["evidence"])

    def test_non_ascii_outside_quotes_next_to_code_is_grade_1(self) -> None:
        for before, after in (("  const 허용 = true", "  const 거부 = true"),
                              ("  return <h1>목록 보기</h1>;", "  return <h1>전체 목록</h1>;"),
                              ("  <h1>{count}건 남음</h1>", "  <h1>{count}개 남음</h1>"),
                              ("  <Item 허용 />", "  <Item 거부 />"),
                              ("  <허용>", "  <거부>"),
                              ("  허용", "  거부"),
                              ("  check(허용, \"안내 문구\")", "  check(거부, \"안내 문구\")"),
                              ("  run(); // 허용한다", "  run(); // 거부한다")):
            with self.subTest(before=before, after=after):
                result = self.suggest_jsx(before, after)
                self.assertEqual(result["grade"], 1)
                self.assertTrue(result["confident"])

    def test_non_ascii_between_tags_only_is_grade_0(self) -> None:
        for before, after in (("<p>안녕</p>", "<p>반가워요</p>"),
                              ("    <p>안녕</p>", "    <p>반가워요</p>"),
                              ("  <p className=\"lead\">안녕하세요.</p>", "  <p className=\"lead\">반갑습니다.</p>"),
                              ("  <li>첫 줄<br/>둘째 줄</li>", "  <li>첫째 줄<br/>다음 줄</li>"),
                              ("  const 허용 = \"안내 문구\"", "  const 허용 = \"새 안내 문구\"")):
            with self.subTest(before=before, after=after):
                result = self.suggest_jsx(before, after)
                self.assertEqual(result["grade"], 0, result["evidence"])
                self.assertTrue(result["confident"])


class MixedAndMissingTest(unittest.TestCase):
    def test_logic_file_mixed_in_is_grade_1(self) -> None:
        result = grade.suggest(["src/list.css", "src/count.js"], SPACING + LOGIC, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertTrue(result["confident"])
        self.assertIn("src/count.js", result["evidence"][0])

    def test_no_diff_is_grade_1_not_confident(self) -> None:
        for diff in (None, "", "  \n"):
            result = grade.suggest(["src/list.css"], diff, make_profile())
            self.assertEqual(result["grade"], 1)
            self.assertFalse(result["confident"])
            self.assertIn("diff", result["evidence"][0])

    def test_changed_file_missing_from_diff_is_not_confident(self) -> None:
        result = grade.suggest(["src/list.css", "src/count.js"], SPACING, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertFalse(result["confident"])
        self.assertIn("src/count.js", result["evidence"][0])

    def test_diff_file_missing_from_changed_is_not_confident(self) -> None:
        result = grade.suggest(["src/list.css"], SPACING + TEXT_ONLY, make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertFalse(result["confident"])
        self.assertIn("src/TodoList.jsx", result["evidence"][0])

    def test_unparseable_diff_is_not_confident(self) -> None:
        result = grade.suggest(["src/list.css"], "간격만 바꿨다\n", make_profile())
        self.assertEqual(result["grade"], 1)
        self.assertFalse(result["confident"])

    def test_quoted_git_path_matches_changed(self) -> None:
        diff = ('diff --git "a/src/my list.css" "b/src/my list.css"\n--- "a/src/my list.css"\n'
                '+++ "b/src/my list.css"\n@@ -1,3 +1,3 @@\n .a {\n-  gap: 4px;\n+  gap: 8px;\n }\n')
        result = grade.suggest(["src/my list.css"], diff, make_profile())
        self.assertEqual(result["grade"], 0, result["evidence"])

    def test_plain_unified_diff_without_git_header(self) -> None:
        diff = "--- a/src/list.css\n+++ b/src/list.css\n@@ -1,3 +1,3 @@\n .a {\n-  gap: 4px;\n+  gap: 8px;\n }\n"
        self.assertEqual(grade.suggest(["src/list.css"], diff, make_profile())["grade"], 0)
        worse = diff.replace("gap: 8px", "display: grid")
        self.assertEqual(grade.suggest(["src/list.css"], worse, make_profile())["grade"], 1)


class MiscountedHunkTest(unittest.TestCase):
    def assert_not_judged(self, result: dict, path: str) -> None:
        self.assertEqual(result["grade"], 1)
        self.assertFalse(result["confident"])
        self.assertIn(path, result["evidence"][0])
        self.assertIn("줄 수", result["evidence"][0])

    def test_hunk_shorter_than_its_header_is_not_confident(self) -> None:
        cut = file_diff("src/list.css", "-  padding: 4px;\n+  padding: 8px;\n", "@@ -1,3 +1,3 @@")
        self.assert_not_judged(grade.suggest(["src/list.css"], cut, make_profile()), "src/list.css")
        whole = grade.suggest(
            ["src/list.css"], file_diff("src/list.css", "-  padding: 4px;\n+  padding: 8px;\n", "@@ -2 +2 @@"),
            make_profile())
        self.assertEqual((whole["grade"], whole["confident"]), (0, True), whole["evidence"])

    def test_hunk_cut_before_the_next_file_is_not_confident(self) -> None:
        cut = file_diff("src/list.css", " .a {\n-  gap: 4px;\n+  gap: 8px;\n", "@@ -1,9 +1,9 @@")
        result = grade.suggest(["src/list.css", "src/TodoList.jsx"], cut + TEXT_ONLY, make_profile())
        self.assert_not_judged(result, "src/list.css")
        self.assertEqual(len(result["evidence"]), 2)

    def test_lines_beyond_the_header_count_are_not_confident(self) -> None:
        longer = file_diff("src/list.css", "-  gap: 4px;\n+  gap: 8px;\n+  display: none;\n", "@@ -2 +2 @@")
        self.assert_not_judged(grade.suggest(["src/list.css"], longer, make_profile()), "src/list.css")
        lopsided = file_diff("src/list.css", "-  gap: 4px;\n-  display: none;\n+  gap: 8px;\n", "@@ -2,1 +2,2 @@")
        self.assert_not_judged(grade.suggest(["src/list.css"], lopsided, make_profile()), "src/list.css")

    def test_context_line_beyond_one_side_of_the_header_is_not_confident(self) -> None:
        # 옛 쪽 1줄을 예고하고 2줄(지운 줄 + 문맥 줄)이 나온다: 한쪽 잔량이 음수가 된다
        body = "-margin: 1px;\n+margin: 2px;\n color: red;\n"
        over = file_diff("src/list.css", body, "@@ -1 +1,2 @@")
        self.assert_not_judged(grade.suggest(["src/list.css"], over, make_profile()), "src/list.css")
        other_side = file_diff("src/list.css", body, "@@ -1,2 +1 @@")
        self.assert_not_judged(grade.suggest(["src/list.css"], other_side, make_profile()), "src/list.css")
        exact = grade.suggest(["src/list.css"], file_diff("src/list.css", body, "@@ -1,2 +1,2 @@"), make_profile())
        self.assertEqual((exact["grade"], exact["confident"]), (0, True), exact["evidence"])

    def test_cut_text_file_is_not_confident(self) -> None:
        cut = file_diff("src/TodoList.jsx", "-  const title = \"할 일\";\n+  const title = \"오늘 할 일\";\n",
                        "@@ -1,4 +1,4 @@")
        self.assert_not_judged(grade.suggest(["src/TodoList.jsx"], cut, make_profile()), "src/TodoList.jsx")

    def test_complete_hunks_are_still_judged(self) -> None:
        two_hunks = file_diff("src/list.css", (
            " .a {\n-  gap: 4px;\n+  gap: 8px;\n }\n"
            "@@ -20,2 +20,3 @@ .b {\n   color: #333;\n+  margin: 0;\n }\n"), "@@ -1,3 +1,3 @@")
        self.assertEqual(grade.suggest(["src/list.css"], two_hunks, make_profile())["grade"], 0)
        no_newline = file_diff("src/list.css", (
            "-  gap: 4px;\n\\ No newline at end of file\n+  gap: 8px;\n\\ No newline at end of file\n"),
            "@@ -3 +3 @@")
        self.assertEqual(grade.suggest(["src/list.css"], no_newline, make_profile())["grade"], 0)
        self.assertEqual(grade.suggest(["src/list.css", "src/TodoList.jsx"], SPACING + TEXT_ONLY,
                                       make_profile())["grade"], 0)

    def test_risk_path_wins_over_a_cut_diff(self) -> None:
        cut = file_diff("src/auth/login.css", "-  padding: 4px;\n+  padding: 8px;\n", "@@ -1,3 +1,3 @@")
        result = grade.suggest(["src/auth/login.css"], cut, make_profile())
        self.assertEqual((result["grade"], result["confident"]), (2, True))


if __name__ == "__main__":
    unittest.main()
