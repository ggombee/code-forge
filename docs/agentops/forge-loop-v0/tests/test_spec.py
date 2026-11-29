import copy
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from forge_loop import spec  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "spec")


def fixture_path(name: str) -> str:
    return os.path.join(FIXTURES, name)


def fixture_text(name: str) -> str:
    with open(fixture_path(name), "r", encoding="utf-8") as handle:
        return handle.read()


def swapped(text: str, old: str, new: str) -> str:
    """바꿀 글자가 실제로 있을 때만 바꾼다. 없으면 테스트가 아무것도 확인하지 않게 되기 때문이다."""
    if old not in text:
        raise AssertionError(f"바꿀 글자가 fixture에 없다: {old!r}")
    return text.replace(old, new)


def lint_fixture(name: str) -> dict:
    return spec.lint_spec(spec.load_spec(fixture_path(name)))


def lint_text(text: str) -> dict:
    return spec.lint_spec(spec.parse_spec(text))


def codes(items: list) -> list:
    return [item["code"] for item in items]


def minimal_spec(**overrides) -> dict:
    """손으로 만든 명세 dict. 읽기를 거치지 않고 검사만 볼 때 쓴다."""
    base = {
        "work_id": "W-20260101-delete-count",
        "meta": {"goal": "목표", "source": "", "input": "", "grade": 1, "grade_reason": "",
                 "lane": "", "engine": "", "version": "v1", "approved_by": "홍길동", "approved_at": "2026-01-01"},
        "acs": [{"id": "AC-1", "original": "원문", "check": "확인", "basis": "docs/spec.md#L10", "judge": "machine"}],
        "tcs": [{"id": "TC-1", "covers": ["AC-1"], "text": "내용", "type": "", "kind": "unit",
                 "run": "node --test", "when": ["impl"], "row": "new", "domain": ""}],
        "questions": [], "constraints": [], "unverified": [], "phases": [],
        "errors": [], "warnings": [],
    }
    base.update(overrides)
    return base


def tc_table_spec(kind: str = "단위", when: str = "구현", row: str = "새로 만듦", judge: str = "기계") -> str:
    return (
        "# W-1\n- 목표: 목표\n- 등급: 1\n- 명세 버전: v1\n- 승인: 홍길동 2026-01-01\n\n"
        "## 인수 조건\n| ID | 원문 | 확인할 것 | 근거 | 판정 |\n|---|---|---|---|---|\n"
        f"| AC-1 | \"원문\" | 확인 | docs/a.md | {judge} |\n\n"
        "## 테스트 케이스\n| ID | 덮는 AC | 내용 | 유형 | 종류 | 실행 | 언제 | 줄 |\n|---|---|---|---|---|---|---|---|\n"
        f"| TC-1 | AC-1 | 내용 | 유형 | {kind} | node --test | {when} | {row} |\n"
    )


class ParseReadyFixtureTest(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec.load_spec(fixture_path("ready.md"))

    def test_work_id_and_meta(self) -> None:
        self.assertEqual(self.spec["work_id"], "W-20260101-delete-count")
        self.assertEqual(self.spec["meta"], {
            "goal": "항목을 삭제하면 목록과 건수가 바로 갱신된다",
            "source": "https://example.test/issue/12 (2026-01-01 확인)",
            "input": "결함",
            "grade": 1,
            "grade_reason": "동작이 바뀌지만 새 흐름 없음",
            "lane": "목표",
            "engine": "goal",
            "version": "v1",
            "approved_by": "홍길동",
            "approved_at": "2026-01-01",
            "approved_seal": "",
        })

    def test_path_is_added(self) -> None:
        self.assertEqual(self.spec["path"], fixture_path("ready.md"))

    def test_acs(self) -> None:
        self.assertEqual(self.spec["acs"][0], {
            "id": "AC-1",
            "original": '"삭제하면 목록에서 사라진다"',
            "check": "삭제 뒤 목록에 그 항목이 없다",
            "basis": "docs/spec.md#L10",
            "judge": "machine",
        })
        self.assertEqual([ac["id"] for ac in self.spec["acs"]], ["AC-1", "AC-2", "AC-3"])
        self.assertEqual([ac["judge"] for ac in self.spec["acs"]], ["machine", "machine", "human"])

    def test_tcs(self) -> None:
        self.assertEqual(self.spec["tcs"][0], {
            "id": "TC-1", "covers": ["AC-1"], "text": "항목 1개 삭제 → 목록 길이 0", "type": "변경 뒤 갱신",
            "kind": "unit", "run": "node --test", "when": ["impl", "pr"], "row": "new", "domain": "ui",
        })
        by_id = {tc["id"]: tc for tc in self.spec["tcs"]}
        self.assertEqual(by_id["TC-2"]["covers"], ["AC-1", "AC-2"])
        self.assertEqual(by_id["TC-2"]["kind"], "integration")
        self.assertEqual(by_id["TC-2"]["row"], "new", "줄이 비어 있으면 new")
        self.assertEqual(by_id["TC-3"]["kind"], "human")
        self.assertEqual(by_id["TC-3"]["when"], [])
        self.assertEqual(by_id["TC-3"]["run"], "")
        self.assertEqual(by_id["TC-4"]["kind"], "e2e")
        self.assertEqual(by_id["TC-4"]["when"], ["pr", "post-deploy"])
        self.assertEqual(by_id["TC-4"]["row"], "keep")

    def test_questions(self) -> None:
        self.assertEqual(self.spec["questions"], [
            {"id": "Q1", "blocking": False, "text": "삭제를 되돌리는 기능이 필요한가",
             "answer": "이번 범위가 아니다", "answered_by": "홍길동 2026-01-01"},
            {"id": "Q2", "blocking": True, "text": "마지막 항목을 지우면 빈 목록 안내를 보이는가",
             "answer": "보인다", "answered_by": "홍길동 2026-01-01"},
            {"id": "Q3", "blocking": False, "text": "건수에 완료한 항목도 세는가", "answer": "", "answered_by": ""},
        ])

    def test_lists(self) -> None:
        self.assertEqual(self.spec["constraints"], ["기존 테스트의 단언을 바꾸지 않는다"])
        self.assertEqual(self.spec["unverified"], ["항목이 1000개를 넘을 때의 속도 (측정하지 않았다)"],
                         "들여 쓴 다음 줄은 앞 항목에 이어 붙는다")
        self.assertEqual(self.spec["phases"], [], "괄호뿐인 안내 글은 항목이 아니다")

    def test_no_errors(self) -> None:
        self.assertEqual(self.spec["errors"], [])
        self.assertEqual(self.spec["warnings"], [])


class ParseVariantsTest(unittest.TestCase):
    def test_english_names_and_reordered_columns(self) -> None:
        parsed = spec.load_spec(fixture_path("english-names.md"))
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(parsed["work_id"], "W-20260102-order-total")
        self.assertEqual(parsed["meta"]["goal"], "주문 합계가 할인 뒤 금액으로 보인다")
        self.assertEqual(parsed["meta"]["grade"], 1)
        self.assertEqual(parsed["meta"]["grade_reason"], "계산식만 바뀐다")
        self.assertEqual(parsed["meta"]["version"], "v2")
        self.assertEqual((parsed["meta"]["approved_by"], parsed["meta"]["approved_at"]), ("김하나", "2026-01-02"))
        self.assertEqual(parsed["acs"], [{
            "id": "AC-1", "original": '"할인을 뺀 값을 보인다"', "check": "합계 = 단가 × 수량 − 할인",
            "basis": "docs/order.md#L5", "judge": "machine",
        }])
        self.assertEqual(parsed["tcs"], [{
            "id": "TC-1", "covers": ["AC-1"], "text": "1000원 2개에 할인 300원 → 1700원", "type": "계산",
            "kind": "unit", "run": "python3 -m unittest", "when": ["impl", "pr"], "row": "new", "domain": "",
        }], "분야 칸이 없어도 읽히고 domain은 빈 글자다")
        self.assertEqual(parsed["questions"][0]["blocking"], False)
        self.assertEqual(parsed["constraints"], ["통화 표시는 바꾸지 않는다"])
        self.assertEqual(parsed["unverified"], [], "「없음」은 항목이 아니다")
        self.assertEqual(parsed["phases"], [])

    def test_parenthesized_names_escapes_and_code_blocks(self) -> None:
        parsed = spec.load_spec(fixture_path("format-variants.md"))
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(parsed["work_id"], "W-20260103-search-filter", "H1의 첫 낱말만 작업 번호다")
        self.assertEqual(parsed["meta"]["goal"], "검색어를 넣으면 맞는 항목만 남는다")
        self.assertEqual(parsed["meta"]["version"], "v1")
        self.assertEqual((parsed["meta"]["approved_by"], parsed["meta"]["approved_at"]), ("이두리", "2026-01-03"))

        self.assertEqual([ac["id"] for ac in parsed["acs"]], ["AC-1", "AC-2"], "코드 블록 안의 AC-99는 읽지 않는다")
        self.assertEqual(parsed["acs"][0]["check"], "검색어 `a|b`는 a 또는 b가 든 항목을 남긴다")
        self.assertEqual(parsed["acs"][0]["original"], '"a|b처럼 적으면 둘 중 하나"')
        self.assertEqual(parsed["acs"][1]["basis"], "", "붙임표만 있는 칸은 빈칸이다")
        self.assertEqual(parsed["acs"][1]["judge"], "human")

        self.assertEqual([tc["id"] for tc in parsed["tcs"]], ["TC-1", "TC-2"], "물결 코드 블록 안의 TC-98은 읽지 않는다")
        self.assertEqual(parsed["tcs"][0]["text"], "검색어 a|b → 2건")
        self.assertEqual(parsed["tcs"][0]["when"], ["impl", "pr"], "가운뎃점으로 나눠도 읽는다")
        self.assertEqual(parsed["tcs"][0]["run"], "node --test", "칸 전체를 감싼 백틱은 뗀다")
        self.assertEqual(parsed["tcs"][1]["when"], [])

        self.assertEqual(parsed["questions"], [], "머리글만 있는 표는 빈 목록이다")
        self.assertEqual(parsed["constraints"], ["기존 정렬 순서를 바꾸지 않는다", "검색은 대소문자를 가리지 않는다"])
        self.assertEqual(parsed["unverified"], ["항목이 아주 많을 때의 속도"])
        self.assertEqual(parsed["phases"], ["1단계: 걸러 내기 → 여기서 인계", "2단계: 강조 표시"])

    def test_canonical_values(self) -> None:
        kinds = {"단위": "unit", "통합": "integration", "E2E": "e2e", "e2e": "e2e", "화면 측정": "screen",
                 "전수 확인": "sweep", "사람 확인": "human", "계약 대조": "contract", "마이그레이션": "migration",
                 "정적 검증": "static", "unit": "unit", "Static": "static"}
        for written, expected in kinds.items():
            with self.subTest(kind=written):
                parsed = spec.parse_spec(tc_table_spec(kind=written))
                self.assertEqual(parsed["tcs"][0]["kind"], expected)
                self.assertEqual(parsed["warnings"], [])

        whens = {"구현": ["impl"], "PR": ["pr"], "배포 뒤": ["post-deploy"], "주기": ["periodic"],
                 "구현, PR, 배포 뒤, 주기": ["impl", "pr", "post-deploy", "periodic"],
                 "impl,pr": ["impl", "pr"], "구현, 구현": ["impl"], "": []}
        for written, expected in whens.items():
            with self.subTest(when=written):
                parsed = spec.parse_spec(tc_table_spec(when=written))
                self.assertEqual(parsed["tcs"][0]["when"], expected)
                self.assertEqual(parsed["warnings"], [])

        rows = {"새로 만듦": "new", "기대값 고침": "expect-changed", "그대로 돌림": "keep", "": "new",
                "keep": "keep", "expect-changed": "expect-changed"}
        for written, expected in rows.items():
            with self.subTest(row=written):
                self.assertEqual(spec.parse_spec(tc_table_spec(row=written))["tcs"][0]["row"], expected)

        for written, expected in {"기계": "machine", "사람": "human", "machine": "machine", "Human": "human"}.items():
            with self.subTest(judge=written):
                self.assertEqual(spec.parse_spec(tc_table_spec(judge=written))["acs"][0]["judge"], expected)

    def test_unknown_kind_and_when_are_kept_lowercase_with_warning(self) -> None:
        parsed = spec.parse_spec(tc_table_spec(kind="Smoke", when="구현, Nightly"))
        self.assertEqual(parsed["tcs"][0]["kind"], "smoke")
        self.assertEqual(parsed["tcs"][0]["when"], ["impl", "nightly"])
        self.assertEqual(codes(parsed["warnings"]), ["S013", "S013"])
        self.assertEqual({item["where"] for item in parsed["warnings"]}, {"TC-1"})
        self.assertEqual(parsed["errors"], [])

    def test_approval_is_split_into_name_and_date(self) -> None:
        cases = {
            "홍길동 2026-01-01": ("홍길동", "2026-01-01"),
            "김하나 · 2026-01-02": ("김하나", "2026-01-02"),
            "이두리 (2026-01-03)": ("이두리", "2026-01-03"),
            "홍길동": ("홍길동", ""),
            "대기": ("", ""),
            "대기 (검토 중)": ("", ""),
            "": ("", ""),
            "-": ("", ""),
            "<사람> · <날짜>": ("", ""),
            "2026-01-01": ("", ""),
        }
        for written, expected in cases.items():
            with self.subTest(approval=written):
                meta = spec.parse_spec(f"# W-1\n- 승인: {written}\n")["meta"]
                self.assertEqual((meta["approved_by"], meta["approved_at"]), expected)

    def test_missing_approval_line_is_not_approved(self) -> None:
        meta = spec.parse_spec("# W-1\n- 등급: 1\n")["meta"]
        self.assertEqual((meta["approved_by"], meta["approved_at"]), ("", ""))

    def test_grade_is_an_integer_or_none(self) -> None:
        cases = {"0": 0, "1": 1, "2": 2, "2 (새 흐름)": 2, "3": 3, "높음": None, "": None, "1.5": None}
        for written, expected in cases.items():
            with self.subTest(grade=written):
                self.assertEqual(spec.parse_spec(f"# W-1\n- 등급: {written}\n")["meta"]["grade"], expected)

    def test_blocking_defaults_to_true_unless_clearly_negative(self) -> None:
        cases = {"예": True, "아니오": False, "아니요": False, "no": False, "N": False, "": True, "모름": True}
        for written, expected in cases.items():
            with self.subTest(blocking=written):
                text = ("# W-1\n\n## 질문\n| ID | 막는가 | 질문 | 답 | 답한 사람·날짜 |\n|---|---|---|---|---|\n"
                        f"| Q1 | {written} | 질문 | | |\n")
                self.assertEqual(spec.parse_spec(text)["questions"][0]["blocking"], expected)

    def test_placeholder_answers_are_empty(self) -> None:
        for written in ("", "-", "대기", "미정", "TBD", "?"):
            with self.subTest(answer=written):
                text = ("# W-1\n\n## 질문\n| ID | 막는가 | 질문 | 답 | 답한 사람·날짜 |\n|---|---|---|---|---|\n"
                        f"| Q1 | 예 | 질문 | {written} | |\n")
                self.assertEqual(spec.parse_spec(text)["questions"][0]["answer"], "")

    def test_meta_after_first_section_is_not_meta(self) -> None:
        parsed = spec.parse_spec("# W-1\n- 등급: 1\n\n## 제약\n- 승인: 홍길동 2026-01-01\n- 명세 버전: v9\n")
        self.assertEqual(parsed["meta"]["approved_by"], "")
        self.assertEqual(parsed["meta"]["version"], "")
        self.assertEqual(parsed["constraints"], ["승인: 홍길동 2026-01-01", "명세 버전: v9"])

    def test_empty_and_missing_sections(self) -> None:
        parsed = spec.parse_spec("# W-1\n")
        for key in ("acs", "tcs", "questions", "constraints", "unverified", "phases", "errors", "warnings"):
            self.assertEqual(parsed[key], [], key)
        self.assertEqual(parsed["meta"]["grade"], None)
        self.assertEqual(parsed["meta"]["version"], "")

    def test_result_has_every_documented_key(self) -> None:
        parsed = spec.parse_spec("")
        for key in ("work_id", "meta", "acs", "tcs", "questions", "constraints", "unverified", "phases",
                    "errors", "warnings"):
            self.assertIn(key, parsed)
        self.assertEqual(set(parsed["meta"]), {"goal", "source", "input", "grade", "grade_reason", "lane", "engine",
                                               "version", "approved_by", "approved_at", "approved_seal"})

    def test_same_section_twice_is_merged(self) -> None:
        text = swapped(fixture_text("ready.md"), "## 제약\n", "## 제약\n- 첫 번째\n\n## 제약 (Constraints)\n")
        self.assertEqual(spec.parse_spec(text)["constraints"], ["첫 번째", "기존 테스트의 단언을 바꾸지 않는다"])


class ParseErrorTest(unittest.TestCase):
    def test_broken_format_is_reported_not_raised(self) -> None:
        parsed = spec.load_spec(fixture_path("broken-format.md"))
        self.assertEqual(set(codes(parsed["errors"])), {"S000"})
        where = [item["where"] for item in parsed["errors"]]
        self.assertIn("L6", where, "머리말 키가 두 번 나온다")
        self.assertIn("L9", where, "ID 칸이 없는 표")
        self.assertIn("L14", where, "구분선이 없는 표")
        self.assertIn("L16", where, "칸 수가 많은 줄")
        self.assertIn("L17", where, "ID가 빈 줄")
        self.assertIn("L19", where, "닫히지 않은 코드 블록")
        self.assertEqual(parsed["acs"], [])
        self.assertEqual([tc["id"] for tc in parsed["tcs"]], ["TC-1", "TC-2"])
        self.assertEqual(parsed["meta"]["approved_by"], "홍길동", "두 번 나오면 처음 것만 읽는다")
        self.assertEqual(spec.lint_spec(parsed)["status"], "invalid")

    def test_well_formed_spec_has_no_format_error(self) -> None:
        for name in ("ready.md", "english-names.md", "format-variants.md"):
            with self.subTest(name=name):
                self.assertEqual(spec.load_spec(fixture_path(name))["errors"], [])

    def test_parse_never_raises(self) -> None:
        for text in ("", "\n\n", "|||", "# ", "```", "| ID |\n| AC-1 |", "- :", "## \n| a | b |\n|---|", None, 3):
            with self.subTest(text=text):
                parsed = spec.parse_spec(text)  # type: ignore[arg-type]
                self.assertIsInstance(parsed["errors"], list)
                self.assertIn(spec.lint_spec(parsed)["status"], ("invalid",))

    def test_missing_file_is_an_error_in_the_result(self) -> None:
        path = fixture_path("no-such-file.md")
        parsed = spec.load_spec(path)
        self.assertEqual(codes(parsed["errors"]), ["S000"])
        self.assertEqual(parsed["path"], path)
        self.assertEqual(spec.lint_spec(parsed)["status"], "invalid")


class LintRuleTest(unittest.TestCase):
    """규칙마다 위반 fixture에서 그 코드가 나오고, 통과 fixture에서는 나오지 않는지 본다."""

    # (fixture, 코드, where, 수준, 상태)
    VIOLATIONS = [
        ("s001-no-work-id.md", "S001", "H1", "errors", "invalid"),
        ("s002-duplicate-id.md", "S002", "AC-1", "errors", "invalid"),
        ("s003-uncovered-ac.md", "S003", "AC-2", "errors", "invalid"),
        ("s004-unknown-ac.md", "S004", "TC-1", "errors", "invalid"),
        ("s005-blocked.md", "S005", "Q1", "warnings", "blocked"),
        ("s006-no-version.md", "S006", "meta", "errors", "invalid"),
        ("s007-draft.md", "S007", "meta", "warnings", "draft"),
        ("s008-bad-grade.md", "S008", "meta", "errors", "invalid"),
        ("s009-no-kind.md", "S009", "TC-1", "errors", "invalid"),
        ("s009-no-when.md", "S009", "TC-1", "errors", "invalid"),
        ("s010-no-basis.md", "S010", "AC-1", "errors", "invalid"),
        ("s011-expect-changed-unapproved.md", "S011", "TC-1", "warnings", "draft"),
        ("s012-grade2-thin.md", "S012", "meta", "warnings", "ready"),
        ("s013-unknown-values.md", "S013", "TC-1", "warnings", "ready"),
        ("s014-no-ac.md", "S014", "인수 조건", "errors", "invalid"),
        ("s015-empty-required.md", "S015", "meta", "errors", "invalid"),
        ("s015-empty-required.md", "S015", "AC-1", "errors", "invalid"),
        ("s015-empty-required.md", "S015", "TC-1", "errors", "invalid"),
        ("s016-no-run.md", "S016", "TC-1", "warnings", "ready"),
        ("s016-no-run.md", "S016", "TC-2", "warnings", "ready"),
        ("s017-seal-mismatch.md", "S017", "meta", "warnings", "draft"),
    ]

    def test_ready_fixture_passes_every_rule(self) -> None:
        result = lint_fixture("ready.md")
        self.assertEqual(result, {"status": "ready", "errors": [], "warnings": []})

    def test_each_violation_fixture_reports_its_code(self) -> None:
        for name, code, where, level, status in self.VIOLATIONS:
            with self.subTest(fixture=name):
                result = lint_fixture(name)
                found = [item for item in result[level] if item["code"] == code]
                self.assertTrue(found, f"{name}에서 {code}가 나오지 않았다: {result}")
                self.assertIn(where, [item["where"] for item in found])
                for item in found:
                    self.assertEqual(set(item), {"code", "message", "where"})
                    self.assertTrue(item["message"])
                self.assertEqual(result["status"], status)
                # fixture 하나는 규칙 하나만 어긴다. 다른 오류에 묻혀 통과한 것이 아님을 보인다.
                if level == "errors":
                    self.assertEqual(set(codes(result["errors"])), {code})
                else:
                    self.assertEqual(result["errors"], [])

    def test_every_rule_has_a_violation_fixture(self) -> None:
        covered = {code for _, code, _, _, _ in self.VIOLATIONS}
        self.assertEqual(covered, {f"S{number:03d}" for number in range(1, 18)})

    def test_four_statuses(self) -> None:
        self.assertEqual(lint_fixture("ready.md")["status"], "ready")
        self.assertEqual(lint_fixture("s005-blocked.md")["status"], "blocked")
        self.assertEqual(lint_fixture("s007-draft.md")["status"], "draft")
        self.assertEqual(lint_fixture("s003-uncovered-ac.md")["status"], "invalid")

    def test_status_order_invalid_then_blocked_then_draft(self) -> None:
        blocked_and_draft = swapped(fixture_text("s005-blocked.md"), "- 승인: 홍길동 2026-01-01", "- 승인: 대기")
        result = lint_text(blocked_and_draft)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(sorted(codes(result["warnings"])), ["S005", "S007"])
        self.assertEqual(result["errors"], [])

        all_three = swapped(blocked_and_draft, "- 명세 버전: v1\n", "")
        result = lint_text(all_three)
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(codes(result["errors"]), ["S006"])
        self.assertEqual(sorted(codes(result["warnings"])), ["S005", "S007"], "상태가 invalid여도 나머지 사유를 함께 보인다")

    def test_s002_duplicates_across_tables(self) -> None:
        duplicated_tc = swapped(
            fixture_text("ready.md"), "| TC-2 | AC-1, AC-2 |", "| TC-1 | AC-1, AC-2 |")
        self.assertIn("S002", codes(lint_text(duplicated_tc)["errors"]))
        duplicated_question = swapped(fixture_text("ready.md"), "| Q2 | 예 |", "| Q1 | 예 |")
        self.assertIn("S002", codes(lint_text(duplicated_question)["errors"]))
        across = minimal_spec(questions=[{"id": "AC-1", "blocking": False, "text": "", "answer": "", "answered_by": ""}])
        self.assertEqual(codes(spec.lint_spec(across)["errors"]), ["S002"])

    def test_s003_does_not_apply_to_human_judged_ac(self) -> None:
        text = swapped(fixture_text("s003-uncovered-ac.md"), "docs/spec.md#L11 | 기계 |", "docs/spec.md#L11 | 사람 |")
        self.assertEqual(lint_text(text), {"status": "ready", "errors": [], "warnings": []})

    def test_s003_machine_ac_covered_only_by_human_tc(self) -> None:
        # 고치기 전에는 기계 판정 AC를 사람 확인 TC 하나로만 덮어도 ready였다.
        human_only = swapped(fixture_text("s009-no-when.md"), "| 단위 |", "| 사람 확인 |")
        result = lint_text(human_only)
        self.assertEqual([(item["code"], item["where"]) for item in result["errors"]], [("S003", "AC-1")])
        self.assertEqual(result["status"], "invalid")

        built = minimal_spec()
        built["tcs"][0].update({"kind": "human", "run": "", "when": []})
        self.assertEqual(codes(spec.lint_spec(built)["errors"]), ["S003"])

        built["tcs"].append({"id": "TC-2", "covers": ["AC-1"], "text": "내용", "type": "", "kind": "unit",
                             "run": "node --test", "when": ["impl"], "row": "new", "domain": ""})
        self.assertEqual(spec.lint_spec(built), {"status": "ready", "errors": [], "warnings": []},
                         "사람 확인 TC와 단위 TC가 함께 덮으면 통과한다")

        human_ac = minimal_spec()
        human_ac["acs"][0]["judge"] = "human"
        human_ac["tcs"][0].update({"kind": "human", "run": "", "when": []})
        self.assertEqual(spec.lint_spec(human_ac)["errors"], [], "판정이 사람인 AC는 사람 확인 TC만으로 된다")

    def test_s001_work_id_must_be_a_safe_file_name(self) -> None:
        # 고치기 전에는 `../../../x` 같은 작업 번호가 그대로 받아들여져 파일 경로가 됐다.
        for work_id in ("../../../x", "/tmp/x", "W 1", "..", ".hidden", "-x", "a/b", "a\\b", "W-1\n", " W-1", "작업-1"):
            with self.subTest(work_id=work_id):
                result = spec.lint_spec(minimal_spec(work_id=work_id))
                self.assertEqual([(item["code"], item["where"]) for item in result["errors"]], [("S001", "H1")])
                self.assertEqual(result["status"], "invalid")
        for work_id in ("W-20260101-delete-count", "W-1", "fix_2.a", "7"):
            with self.subTest(work_id=work_id):
                self.assertEqual(spec.lint_spec(minimal_spec(work_id=work_id)),
                                 {"status": "ready", "errors": [], "warnings": []})

    def test_s001_work_id_read_from_heading(self) -> None:
        for heading in ("../../../x", "/tmp/x", "`W 1`", "`../x` 제목"):
            with self.subTest(heading=heading):
                result = lint_text(swapped(fixture_text("ready.md"), "# W-20260101-delete-count\n", f"# {heading}\n"))
                self.assertEqual(codes(result["errors"]), ["S001"])
        for heading, expected in (("W-1", "W-1"), ("fix_2.a 제목이 붙는다", "fix_2.a"), ("`W-1` 제목", "W-1")):
            with self.subTest(heading=heading):
                parsed = spec.parse_spec(swapped(fixture_text("ready.md"), "# W-20260101-delete-count\n", f"# {heading}\n"))
                self.assertEqual(parsed["work_id"], expected)
                self.assertEqual(spec.lint_spec(parsed), {"status": "ready", "errors": [], "warnings": []})

    def test_s005_only_blocking_unanswered_questions_block(self) -> None:
        answered = swapped(fixture_text("s005-blocked.md"), "빈 목록 안내를 보이는가 | | |",
                           "빈 목록 안내를 보이는가 | 보인다 | 홍길동 2026-01-01 |")
        self.assertEqual(lint_text(answered)["status"], "ready")
        not_blocking = swapped(fixture_text("s005-blocked.md"), "| Q1 | 예 |", "| Q1 | 아니오 |")
        self.assertEqual(lint_text(not_blocking)["status"], "ready")
        placeholder = swapped(fixture_text("s005-blocked.md"), "빈 목록 안내를 보이는가 | | |",
                              "빈 목록 안내를 보이는가 | 대기 | |")
        self.assertEqual(lint_text(placeholder)["status"], "blocked")

    def test_s007_name_is_required_for_approval(self) -> None:
        date_only = swapped(fixture_text("ready.md"), "- 승인: 홍길동 2026-01-01", "- 승인: 2026-01-01")
        self.assertEqual(lint_text(date_only)["status"], "draft")
        name_only = swapped(fixture_text("ready.md"), "- 승인: 홍길동 2026-01-01", "- 승인: 홍길동")
        self.assertEqual(lint_text(name_only)["status"], "ready")
        no_line = swapped(fixture_text("ready.md"), "- 승인: 홍길동 2026-01-01\n", "")
        self.assertEqual(lint_text(no_line)["status"], "draft")

    def test_s008_grade_values(self) -> None:
        for grade in ("0", "1"):
            with self.subTest(grade=grade):
                text = swapped(fixture_text("s008-bad-grade.md"), "- 등급: 3", f"- 등급: {grade}")
                self.assertEqual(lint_text(text)["errors"], [])
        for line in ("", "- 등급: 높음\n", "- 등급: -1\n", "- 등급:\n"):
            with self.subTest(line=line):
                text = swapped(fixture_text("s008-bad-grade.md"), "- 등급: 3\n", line)
                self.assertEqual(codes(lint_text(text)["errors"]), ["S008"])
        for grade in (True, "1", 1.0, None, 3):
            with self.subTest(grade=grade):
                built = minimal_spec()
                built["meta"]["grade"] = grade
                self.assertEqual(codes(spec.lint_spec(built)["errors"]), ["S008"])

    def test_s009_human_kind_needs_no_when(self) -> None:
        text = swapped(fixture_text("s009-no-when.md"), "| 단위 |", "| 사람 확인 |")
        text = swapped(text, "docs/spec.md#L10 | 기계 |", "docs/spec.md#L10 | 사람 |")
        self.assertEqual(lint_text(text)["errors"], [])

    def test_s010_basis_values(self) -> None:
        for basis in ("", "-", "없음", "없음 → 질문 Q1", "none"):
            with self.subTest(basis=basis):
                text = swapped(fixture_text("s010-no-basis.md"), "| 없음 |", f"| {basis} |")
                self.assertEqual(codes(lint_text(text)["errors"]), ["S010"])
        human = swapped(fixture_text("s010-no-basis.md"), "| 없음 | 기계 |", "| 없음 | 사람 |")
        self.assertEqual(lint_text(human)["errors"], [], "판정이 사람이면 근거가 없어도 된다")

    def test_s011_expect_changed_with_approval_passes(self) -> None:
        text = swapped(fixture_text("s011-expect-changed-unapproved.md"), "- 승인: 대기", "- 승인: 홍길동 2026-01-01")
        parsed = spec.parse_spec(text)
        self.assertEqual(parsed["tcs"][0]["row"], "expect-changed")
        self.assertEqual(spec.lint_spec(parsed), {"status": "ready", "errors": [], "warnings": []})

    def test_s012_needs_both_scenario_and_failure_ac(self) -> None:
        thin = lint_fixture("s012-grade2-thin.md")
        self.assertEqual(codes(thin["warnings"]), ["S012", "S012"])

        full = lint_fixture("grade2-full.md")
        self.assertEqual(full, {"status": "ready", "errors": [], "warnings": []})

        no_scenario = swapped(fixture_text("grade2-full.md"),
                              "\n## 사용자 시나리오\n- 사용자가 다 끝낸 할 일을 목록에서 지우고, 남은 건수를 바로 확인한다\n", "\n")
        warnings = lint_text(no_scenario)["warnings"]
        self.assertEqual(codes(warnings), ["S012"])
        self.assertIn("시나리오", warnings[0]["message"])

        no_failure_ac = swapped(swapped(fixture_text("grade2-full.md"), "| TC-2 | AC-2 |", "| TC-2 | AC-1 |"),
                                '| AC-2 | "삭제에 실패하면 알려 준다" | 저장이 실패하면 실패 안내가 보이고 항목이 남는다 '
                                '| docs/spec.md#L12 | 기계 |\n', "")
        no_failure_ac = swapped(no_failure_ac, "저장 실패 → 안내 문구가 보이고 목록 길이 그대로", "항목 2개 삭제 → 목록 길이 0")
        warnings = lint_text(no_failure_ac)["warnings"]
        self.assertEqual(codes(warnings), ["S012"])
        self.assertIn("실패", warnings[0]["message"])

        referenced = swapped(fixture_text("s012-grade2-thin.md"), "docs/spec.md#L10", "docs/scenario.md#3 시나리오")
        self.assertEqual(len(lint_text(referenced)["warnings"]), 1, "근거가 시나리오를 가리키면 시나리오는 있는 것으로 본다")

        grade_one = lint_fixture("ready.md")
        self.assertNotIn("S012", codes(grade_one["warnings"]), "등급 2가 아니면 묻지 않는다")

    def test_s013_is_not_duplicated_between_parse_and_lint(self) -> None:
        parsed = spec.load_spec(fixture_path("s013-unknown-values.md"))
        self.assertEqual(codes(parsed["warnings"]), ["S013", "S013"])
        self.assertEqual(codes(spec.lint_spec(parsed)["warnings"]), ["S013", "S013"])
        built = minimal_spec()
        built["tcs"][0]["kind"] = "smoke"
        self.assertEqual(codes(spec.lint_spec(built)["warnings"]), ["S013"], "읽기를 거치지 않은 dict에서도 잡는다")

    def test_unknown_judge_and_row_are_errors(self) -> None:
        judge = lint_text(tc_table_spec(judge="자동"))
        self.assertEqual(codes(judge["errors"]), ["S000"])
        self.assertEqual(judge["errors"][0]["where"], "AC-1")
        row = lint_text(tc_table_spec(row="지움"))
        self.assertEqual(codes(row["errors"]), ["S000"])
        self.assertEqual(row["errors"][0]["where"], "TC-1")
        self.assertEqual(lint_text(tc_table_spec())["errors"], [])

    def test_lint_works_on_hand_built_dict_and_does_not_mutate(self) -> None:
        built = minimal_spec()
        before = copy.deepcopy(built)
        self.assertEqual(spec.lint_spec(built), {"status": "ready", "errors": [], "warnings": []})
        self.assertEqual(built, before)
        self.assertEqual(spec.lint_spec({})["status"], "invalid")
        self.assertEqual(sorted(set(codes(spec.lint_spec({})["errors"]))), ["S001", "S006", "S008", "S014", "S015"])

    def test_s008_grade_with_trailing_text_is_rejected(self) -> None:
        # 고치기 전에는 `1oops`가 등급 1로 읽혀 ready였다.
        for written in ("1oops", "2 새 흐름", "1 2", "1-2"):
            with self.subTest(grade=written):
                self.assertIsNone(spec.parse_spec(f"# W-1\n- 등급: {written}\n")["meta"]["grade"])
                result = lint_text(swapped(fixture_text("ready.md"), "- 등급: 1\n", f"- 등급: {written}\n"))
                self.assertEqual(codes(result["errors"]), ["S008"])
                self.assertEqual(result["status"], "invalid")
        for written in ("2 (새 흐름)", "2(새 흐름)", "2 （새 흐름）"):
            with self.subTest(grade=written):
                self.assertEqual(spec.parse_spec(f"# W-1\n- 등급: {written}\n")["meta"]["grade"], 2)
        described = swapped(fixture_text("grade2-full.md"), "- 등급: 2\n", "- 등급: 2 (새 흐름)\n")
        self.assertEqual(lint_text(described), {"status": "ready", "errors": [], "warnings": []})

    def test_s015_emptied_required_text_is_invalid(self) -> None:
        # 고치기 전에는 AC의 원문·확인할 것과 TC의 내용을 모두 비워도 ready였다.
        text = swapped(fixture_text("ready.md"),
                       '| AC-1 | "삭제하면 목록에서 사라진다" | 삭제 뒤 목록에 그 항목이 없다 |', "| AC-1 | | |")
        text = swapped(text, "| TC-1 | AC-1 | 항목 1개 삭제 → 목록 길이 0 |", "| TC-1 | AC-1 | |")
        result = lint_text(text)
        self.assertEqual(result["status"], "invalid")
        self.assertEqual([(item["code"], item["where"]) for item in result["errors"]],
                         [("S015", "AC-1"), ("S015", "TC-1")])

    def test_s015_each_required_field(self) -> None:
        no_goal = swapped(fixture_text("ready.md"), "- 목표: 항목을 삭제하면 목록과 건수가 바로 갱신된다\n", "- 목표:\n")
        self.assertEqual([(item["code"], item["where"]) for item in lint_text(no_goal)["errors"]], [("S015", "meta")])
        no_goal_line = swapped(fixture_text("ready.md"), "- 목표: 항목을 삭제하면 목록과 건수가 바로 갱신된다\n", "")
        self.assertEqual(codes(lint_text(no_goal_line)["errors"]), ["S015"])

        for empty in ("", "   ", None):
            with self.subTest(empty=empty):
                built = minimal_spec()
                built["acs"][0]["check"] = empty
                self.assertEqual([(item["code"], item["where"]) for item in spec.lint_spec(built)["errors"]],
                                 [("S015", "AC-1")])
                built = minimal_spec()
                built["tcs"][0]["text"] = empty
                self.assertEqual([(item["code"], item["where"]) for item in spec.lint_spec(built)["errors"]],
                                 [("S015", "TC-1")])

        dash = swapped(fixture_text("ready.md"), "| 사라지는 움직임이 어색하지 않다 |", "| - |")
        self.assertEqual([(item["code"], item["where"]) for item in lint_text(dash)["errors"]], [("S015", "AC-3")],
                         "판정이 사람인 AC도 확인할 것은 있어야 하고, 붙임표뿐인 칸은 빈칸이다")

        no_original = minimal_spec()
        no_original["acs"][0]["original"] = ""
        self.assertEqual(spec.lint_spec(no_original)["errors"], [], "원문은 필수 글 칸이 아니다")

    def test_s016_run_values_and_kinds(self) -> None:
        for run in ("", "  ", "-", "준비 안 됨", "준비안됨", "준비 안 됨 (Q7)", None):
            with self.subTest(run=run):
                built = minimal_spec()
                built["tcs"][0]["run"] = run
                result = spec.lint_spec(built)
                self.assertEqual([(item["code"], item["where"]) for item in result["warnings"]], [("S016", "TC-1")])
                self.assertEqual((result["status"], result["errors"]), ("ready", []), "경고일 뿐 상태를 바꾸지 않는다")
        for kind in ("human", "sweep"):
            with self.subTest(kind=kind):
                built = minimal_spec()
                built["tcs"][0].update({"kind": kind, "run": ""})
                self.assertEqual(spec.lint_spec(built)["warnings"], [])
        self.assertEqual(spec.lint_spec(minimal_spec())["warnings"], [])

    def test_s016_fixture_skips_sweep_row(self) -> None:
        result = lint_fixture("s016-no-run.md")
        self.assertEqual([(item["code"], item["where"]) for item in result["warnings"]],
                         [("S016", "TC-1"), ("S016", "TC-2")], "전수 확인인 TC-3은 실행 칸이 비어도 된다")
        fixed = swapped(swapped(fixture_text("s016-no-run.md"), "| 단위 | | 구현, PR |", "| 단위 | node --test | 구현, PR |"),
                        "| 준비 안 됨 |", "| npm run e2e |")
        self.assertEqual(lint_text(fixed), {"status": "ready", "errors": [], "warnings": []})

    def test_logic_domain_is_read_without_warning(self) -> None:
        parsed = spec.load_spec(fixture_path("s016-no-run.md"))
        self.assertEqual(parsed["tcs"][0]["domain"], "logic")
        self.assertEqual((parsed["errors"], parsed["warnings"]), ([], []))


class SealTest(unittest.TestCase):
    """봉인: 승인이 묶인 기준이 승인 뒤에 바뀌면 알아챈다."""

    def setUp(self) -> None:
        self.text = fixture_text("sealed.md")
        self.seal = spec.fingerprint(spec.parse_spec(self.text))

    def print_of(self, text: str) -> str:
        return spec.fingerprint(spec.parse_spec(text))

    def test_fingerprint_is_twelve_hex_characters(self) -> None:
        self.assertRegex(self.seal, r"^[0-9a-f]{12}$")
        self.assertRegex(spec.fingerprint({}), r"^[0-9a-f]{12}$")

    def test_seal_is_parsed_from_the_end_of_approval(self) -> None:
        cases = {
            "홍길동 2026-01-01 #a1b2c3d4e5f6": ("홍길동", "2026-01-01", "a1b2c3d4e5f6"),
            "홍길동 2026-01-01 #A1B2C3D4E5F6": ("홍길동", "2026-01-01", "a1b2c3d4e5f6"),
            "김하나 · 2026-01-02 · #a1b2c3d4e5f6": ("김하나", "2026-01-02", "a1b2c3d4e5f6"),
            "홍길동 #a1b2c3d4e5f6": ("홍길동", "", "a1b2c3d4e5f6"),
            "홍길동 2026-01-01": ("홍길동", "2026-01-01", ""),
            "대기 #a1b2c3d4e5f6": ("", "", ""),
            "2026-01-01 #a1b2c3d4e5f6": ("", "", ""),
            "#a1b2c3d4e5f6": ("", "", ""),
        }
        for written, expected in cases.items():
            with self.subTest(approval=written):
                meta = spec.parse_spec(f"# W-1\n- 승인: {written}\n")["meta"]
                self.assertEqual((meta["approved_by"], meta["approved_at"], meta["approved_seal"]), expected)
        malformed = {
            "홍길동 2026-01-01 #a1b2": "a1b2",
            "홍길동 2026-01-01 #a1b2c3d4e5f6zz": "a1b2c3d4e5f6zz",
            "홍길동 #g1b2c3d4e5f6": "g1b2c3d4e5f6",
            "홍길동 2026-01-01 #A1B2C3D4E5F6!": "A1B2C3D4E5F6!",
            "홍길동 2026-01-01 #": "#",
        }
        for written, expected in malformed.items():
            with self.subTest(approval=written):
                meta = spec.parse_spec(f"# W-1\n- 승인: {written}\n")["meta"]
                self.assertEqual(meta["approved_seal"], expected, "봉인처럼 적었으면 꼴이 틀려도 봉인 칸에 그대로 담는다")
                self.assertEqual(meta["approved_by"], "홍길동", "틀린 봉인을 이름에 넣지 않는다")
        for written, name in {"홍길동 (#a1b2)": "홍길동 (#a1b2", "#a1b2 홍길동": "#a1b2 홍길동"}.items():
            with self.subTest(approval=written):
                meta = spec.parse_spec(f"# W-1\n- 승인: {written}\n")["meta"]
                self.assertEqual((meta["approved_by"], meta["approved_seal"]), (name, ""),
                                 "마지막 낱말이 #으로 시작하지 않으면 봉인이 아니다")

    def test_sealed_fixture_matches_and_is_ready(self) -> None:
        parsed = spec.load_spec(fixture_path("sealed.md"))
        self.assertEqual(parsed["meta"]["approved_seal"], self.seal)
        self.assertEqual((parsed["meta"]["approved_by"], parsed["meta"]["approved_at"]), ("홍길동", "2026-01-01"))
        for require_seal in (False, True):
            with self.subTest(require_seal=require_seal):
                self.assertEqual(spec.lint_spec(parsed, require_seal=require_seal),
                                 {"status": "ready", "errors": [], "warnings": []})

    def test_s017_expectation_changed_after_approval(self) -> None:
        # 고치기 전에는 승인과 v1을 그대로 두고 기대 결과만 바꿔도 ready였다.
        result = lint_text(swapped(self.text, "건수 0", "건수 999"))
        self.assertEqual(result["status"], "draft")
        self.assertEqual(result["errors"], [])
        self.assertEqual([(item["code"], item["where"]) for item in result["warnings"]], [("S017", "meta")])
        self.assertEqual(lint_fixture("s017-seal-mismatch.md")["status"], "draft")

    def test_s017_malformed_seal_is_not_an_unsealed_approval(self) -> None:
        # 고치기 전에는 기대 결과를 바꾸고 봉인 끝에 `!`만 붙여도 봉인 없는 승인으로 읽혀 ready였다.
        tampered = swapped(self.text, "건수 0", "건수 999")
        for written in (f"#{self.seal}!", "#abc", f"#{self.seal}ff", "#zzzzzzzzzzzz", "#"):
            for label, text in (("바뀐 내용", tampered), ("그대로인 내용", self.text)):
                with self.subTest(seal=written, content=label):
                    parsed = spec.parse_spec(swapped(text, f"#{self.seal}", written))
                    self.assertEqual(parsed["meta"]["approved_by"], "홍길동")
                    for require_seal in (False, True):
                        result = spec.lint_spec(parsed, require_seal=require_seal)
                        self.assertEqual(result["status"], "draft")
                        self.assertEqual(result["errors"], [])
                        self.assertEqual([(item["code"], item["where"]) for item in result["warnings"]],
                                         [("S017", "meta")])

        unsealed = swapped(self.text, f" #{self.seal}", "")
        self.assertEqual(lint_text(unsealed), {"status": "ready", "errors": [], "warnings": []},
                         "봉인을 아예 적지 않은 승인은 전처럼 통과한다")
        upper = swapped(self.text, f"#{self.seal}", f"#{self.seal.upper()}")
        self.assertEqual(lint_text(upper)["status"], "ready", "대문자로 적은 바른 봉인은 통과한다")

    def test_s017_goal_or_scenario_changed_after_approval(self) -> None:
        # 고치기 전에는 목표나 사용자 시나리오를 바꿔도 봉인값이 같았다.
        scenario = "- 사용자가 다 끝낸 할 일을 목록에서 지우고, 남은 건수를 바로 확인한다\n"
        base = fixture_text("grade2-full.md")
        seal = self.print_of(base)
        sealed = swapped(base, "- 승인: 홍길동 2026-01-01\n", f"- 승인: 홍길동 2026-01-01 #{seal}\n")
        self.assertEqual(spec.lint_spec(spec.parse_spec(sealed), require_seal=True),
                         {"status": "ready", "errors": [], "warnings": []})
        changes = {
            "목표": ("- 목표: 항목을 삭제하면 목록과 건수가 바로 갱신된다", "- 목표: 항목을 삭제해도 건수는 그대로다"),
            "시나리오 고침": (scenario, "- 사용자가 할 일을 지우고 다음 날 건수를 확인한다\n"),
            "시나리오 더함": (scenario, scenario + "- 하나 더\n"),
            "시나리오 지움": ("\n## 사용자 시나리오\n" + scenario, ""),
        }
        seen = {seal}
        for label, (old, new) in changes.items():
            with self.subTest(changed=label):
                changed = swapped(sealed, old, new)
                value = self.print_of(changed)
                self.assertNotIn(value, seen)
                seen.add(value)
                result = lint_text(changed)
                self.assertEqual(result["status"], "draft")
                self.assertIn("S017", codes(result["warnings"]))

    def test_s017_missing_seal_only_when_required(self) -> None:
        parsed = spec.load_spec(fixture_path("s017-no-seal.md"))
        self.assertEqual(parsed["meta"]["approved_seal"], "")
        self.assertEqual(spec.lint_spec(parsed), {"status": "ready", "errors": [], "warnings": []})
        self.assertEqual(spec.lint_spec(parsed, False), {"status": "ready", "errors": [], "warnings": []})
        required = spec.lint_spec(parsed, require_seal=True)
        self.assertEqual(required["status"], "draft")
        self.assertEqual([(item["code"], item["where"]) for item in required["warnings"]], [("S017", "meta")])
        self.assertIn(spec.fingerprint(parsed), required["warnings"][0]["message"], "적어야 할 값을 알려 준다")

    def test_existing_fixtures_stay_ready_without_seal(self) -> None:
        for name in ("ready.md", "english-names.md", "format-variants.md", "grade2-full.md"):
            with self.subTest(name=name):
                self.assertEqual(lint_fixture(name)["status"], "ready")
                self.assertEqual(spec.lint_spec(spec.load_spec(fixture_path(name)), require_seal=True)["status"], "draft")

    def test_s017_does_not_outrank_other_statuses(self) -> None:
        unapproved = spec.lint_spec(spec.load_spec(fixture_path("s007-draft.md")), require_seal=True)
        self.assertEqual(codes(unapproved["warnings"]), ["S007"], "승인이 없으면 봉인을 따로 묻지 않는다")
        blocked = swapped(swapped(self.text, "건수 0", "건수 999"), "|---|---|---|---|---|\n\n## 제약",
                          "|---|---|---|---|---|\n| Q1 | 예 | 건수에 완료한 항목도 세는가 | | |\n\n## 제약")
        self.assertEqual(lint_text(blocked)["status"], "blocked")
        invalid = swapped(swapped(self.text, "건수 0", "건수 999"), "- 목표: 항목을 삭제하면 목록과 건수가 바로 갱신된다\n", "")
        self.assertEqual(lint_text(invalid)["status"], "invalid")

    def test_fingerprint_ignores_notation(self) -> None:
        english = (
            "#   W-20260101-delete-count   (다시 적음)\n"
            "- approval: 김하나 · 2026-02-02\n- version:   v1  \n- grade: 1 (작은 변경)\n"
            "- goal:   항목을 삭제하면 목록과 건수가 바로 갱신된다  \n\n"
            "## Constraints\n*   기존 테스트의 단언을 바꾸지 않는다  \n\n"
            "## Test cases\n| domain | row | when | run | kind | type | text | covers | ID |\n"
            "|---|---|---|---|---|---|---|---|---|\n"
            "|  UI  | new | impl , pr | `node --test` | Unit | 변경 뒤 갱신 |   항목 1개 삭제 → 건수 0   | AC-1 | TC-1 |\n\n"
            "## Acceptance\n| judge | basis | check | original | ID |\n|---|---|---|---|---|\n"
            '| Machine | docs/spec.md#L10 |  삭제 뒤 건수가 삭제 전보다 1 작다  | "삭제하면 건수가 바뀐다" | `AC-1` |\n'
        )
        self.assertEqual(spec.parse_spec(english)["errors"], [])
        self.assertEqual(self.print_of(english), self.seal)
        blank_row = swapped(self.text, "| 새로 만듦 | ui |", "| | ui |")
        self.assertEqual(self.print_of(blank_row), self.seal, "줄이 비어 있으면 new다")

    def test_fingerprint_ignores_fields_outside_the_baseline(self) -> None:
        changes = {
            "승인 칸": (f"- 승인: 홍길동 2026-01-01 #{self.seal}", "- 승인: 김하나 2026-03-03"),
            "승인 대기": (f"- 승인: 홍길동 2026-01-01 #{self.seal}", "- 승인: 대기"),
            "질문": ("|---|---|---|---|---|\n\n## 제약",
                   "|---|---|---|---|---|\n| Q1 | 아니오 | 되돌리기가 필요한가 | 아니다 | 홍길동 2026-01-01 |\n\n## 제약"),
            "확인하지 못한 것": ("- 없음", "- 항목이 아주 많을 때의 속도"),
            "단계": ("- (큰 작업만)", "- 1단계: 삭제 → 여기서 인계"),
            "등급 근거": ("- 등급 근거: 동작이 바뀌지만 새 흐름 없음", "- 등급 근거: 다시 적은 근거"),
            "차선": ("- 차선: 목표", "- 차선: 계획"),
            "엔진": ("- 엔진: goal", "- 엔진: plan"),
        }
        for label, (old, new) in changes.items():
            with self.subTest(changed=label):
                self.assertEqual(self.print_of(swapped(self.text, old, new)), self.seal)

    def test_fingerprint_changes_with_the_baseline(self) -> None:
        changes = {
            "작업 번호": ("# W-20260101-delete-count", "# W-20260101-delete-counts"),
            "목표": ("- 목표: 항목을 삭제하면 목록과 건수가 바로 갱신된다", "- 목표: 항목을 삭제하면 목록만 갱신된다"),
            "시나리오 추가": ("\n## 제약", "\n## 사용자 시나리오\n- 사용자가 항목을 지우고 건수를 본다\n\n## 제약"),
            "버전": ("- 명세 버전: v1", "- 명세 버전: v2"),
            "등급": ("- 등급: 1\n", "- 등급: 0\n"),
            "AC 확인할 것": ("삭제 전보다 1 작다", "삭제 전보다 2 작다"),
            "AC 원문": ('"삭제하면 건수가 바뀐다"', '"삭제하면 건수가 바뀐다."'),
            "AC 근거": ("docs/spec.md#L10", "docs/spec.md#L11"),
            "AC 판정": ("| 기계 |", "| 사람 |"),
            "TC 내용": ("건수 0", "건수 9"),
            "TC 유형": ("| 변경 뒤 갱신 |", "| 변경 뒤 갱신함 |"),
            "TC 종류": ("| 단위 |", "| 통합 |"),
            "TC 실행": ("| node --test |", "| node --test x |"),
            "TC 언제": ("| 구현, PR |", "| 구현 |"),
            "TC 줄": ("| 새로 만듦 |", "| 그대로 돌림 |"),
            "TC 분야": ("| ui |", "| logic |"),
            "제약": ("- 기존 테스트의 단언을 바꾸지 않는다", "- 기존 테스트의 단언을 바꾸지 않는다."),
            "제약 추가": ("- 기존 테스트의 단언을 바꾸지 않는다\n", "- 기존 테스트의 단언을 바꾸지 않는다\n- 하나 더\n"),
            "TC 추가": ("\n\n## 질문", "\n| TC-2 | AC-1 | 항목 2개 삭제 → 건수 0 | 변경 뒤 갱신 | 단위 | node --test | 구현 | | ui |"
                               "\n\n## 질문"),
        }
        seen = {self.seal}
        for label, (old, new) in changes.items():
            with self.subTest(changed=label):
                changed = swapped(self.text, old, new)
                value = self.print_of(changed)
                self.assertNotIn(value, seen)
                seen.add(value)
                self.assertIn("S017", codes(lint_text(changed)["warnings"]))

    def test_fingerprint_does_not_mutate_and_reads_hand_built_dict(self) -> None:
        built = minimal_spec()
        before = copy.deepcopy(built)
        value = spec.fingerprint(built)
        self.assertEqual(built, before)
        built["meta"]["approved_seal"] = value
        self.assertEqual(spec.lint_spec(built, require_seal=True), {"status": "ready", "errors": [], "warnings": []})
        built["tcs"][0]["text"] = "다른 내용"
        self.assertEqual(spec.lint_spec(built)["status"], "draft")


class ExampleSpecTest(unittest.TestCase):
    def test_example_spec_is_ready(self) -> None:
        parsed = spec.load_spec(os.path.join(ROOT, "examples", "spec-example.md"))
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(spec.lint_spec(parsed), {"status": "ready", "errors": [], "warnings": []})
        self.assertEqual(parsed["meta"]["approved_seal"], spec.fingerprint(parsed))
        self.assertEqual(spec.lint_spec(parsed, require_seal=True), {"status": "ready", "errors": [], "warnings": []})
        self.assertEqual(parsed["work_id"], "W-20260101-delete-count")
        self.assertTrue(parsed["acs"])
        self.assertTrue(parsed["tcs"])


def unapproved_spec(grade: int = 1) -> dict:
    base = minimal_spec()
    base["meta"].update({"approved_by": "", "approved_at": "", "grade": grade})
    return base


class ApprovalFromGradeTest(unittest.TestCase):
    """등급이 문턱보다 낮으면 시작 전에 사람 승인을 받지 않는다."""

    def test_low_grade_without_approval_is_ready(self) -> None:
        for grade in (0, 1):
            with self.subTest(grade=grade):
                self.assertEqual(spec.lint_spec(unapproved_spec(grade), approval_from_grade=2),
                                 {"status": "ready", "errors": [], "warnings": []})

    def test_grade_at_threshold_without_approval_is_draft(self) -> None:
        result = spec.lint_spec(unapproved_spec(2), approval_from_grade=2)
        self.assertEqual(result["status"], "draft")
        self.assertIn("S007", codes(result["warnings"]))
        self.assertEqual(spec.lint_spec(unapproved_spec(1), approval_from_grade=1)["status"], "draft")

    def test_default_threshold_always_requires_approval(self) -> None:
        for grade in (0, 1, 2):
            with self.subTest(grade=grade):
                result = spec.lint_spec(unapproved_spec(grade))
                self.assertEqual(result["status"], "draft")
                self.assertIn("S007", codes(result["warnings"]))
        self.assertEqual(spec.lint_spec(unapproved_spec(1), False, 0)["status"], "draft")

    def test_expect_changed_needs_approval_at_any_grade(self) -> None:
        changed = unapproved_spec(1)
        changed["tcs"][0]["row"] = "expect-changed"
        result = spec.lint_spec(changed, approval_from_grade=2)
        self.assertEqual(result["status"], "draft")
        self.assertIn("S011", codes(result["warnings"]))
        approved = minimal_spec()
        approved["tcs"][0]["row"] = "expect-changed"
        self.assertEqual(spec.lint_spec(approved, approval_from_grade=2),
                         {"status": "ready", "errors": [], "warnings": []})

    def test_blocking_question_still_blocks(self) -> None:
        blocked = unapproved_spec(1)
        blocked["questions"] = [{"id": "Q1", "blocking": True, "text": "무엇이 맞는가", "answer": "", "answered_by": ""}]
        result = spec.lint_spec(blocked, approval_from_grade=2)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(codes(result["warnings"]), ["S005"])

    def test_written_approval_with_wrong_seal_is_draft_at_any_grade(self) -> None:
        wrong = minimal_spec()
        wrong["meta"]["approved_seal"] = "0" * 12
        self.assertNotEqual(spec.fingerprint(wrong), "0" * 12)
        result = spec.lint_spec(wrong, approval_from_grade=2)
        self.assertEqual(result["status"], "draft")
        self.assertEqual(codes(result["warnings"]), ["S017"])
        malformed = minimal_spec()
        malformed["meta"]["approved_seal"] = "xyz"
        self.assertEqual(codes(spec.lint_spec(malformed, approval_from_grade=2)["warnings"]), ["S017"])

    def test_matching_seal_stays_ready(self) -> None:
        sealed = minimal_spec()
        sealed["meta"]["approved_seal"] = spec.fingerprint(sealed)
        self.assertEqual(spec.lint_spec(sealed, require_seal=True, approval_from_grade=2)["status"], "ready")

    def test_missing_seal_is_asked_only_when_approval_is_needed(self) -> None:
        low = minimal_spec()
        self.assertEqual(spec.lint_spec(low, require_seal=True, approval_from_grade=2),
                         {"status": "ready", "errors": [], "warnings": []})
        self.assertEqual(spec.lint_spec(unapproved_spec(1), require_seal=True, approval_from_grade=2)["status"], "ready")
        changed = minimal_spec()
        changed["tcs"][0]["row"] = "expect-changed"
        self.assertEqual(codes(spec.lint_spec(changed, require_seal=True, approval_from_grade=2)["warnings"]), ["S017"])
        high = minimal_spec()
        high["meta"]["grade"] = 2
        self.assertIn("S017", codes(spec.lint_spec(high, require_seal=True, approval_from_grade=2)["warnings"]))
        self.assertEqual(codes(spec.lint_spec(low, require_seal=True)["warnings"]), ["S017"])

    def test_invalid_spec_is_not_rescued_by_low_grade(self) -> None:
        no_grade = unapproved_spec(1)
        no_grade["meta"]["grade"] = None
        result = spec.lint_spec(no_grade, approval_from_grade=2)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("S007", codes(result["warnings"]), "등급을 모르면 승인이 필요한 쪽으로 본다")


if __name__ == "__main__":
    unittest.main()
