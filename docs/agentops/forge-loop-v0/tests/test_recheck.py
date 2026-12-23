from __future__ import annotations

import glob
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Optional
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from forge_loop import recheck  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "recheck")
MARK = "__forge_loop__"
# 다른 프로세스에서 재확인을 돌린다. 테스트를 띄운 쪽이 신호를 무시하게 해 두었더라도 기본 처리로 시작한다
CHILD = """\
import json, signal, sys
from forge_loop import recheck
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
signal.signal(signal.SIGINT, signal.default_int_handler)
print(json.dumps(recheck.run(sys.argv[1], sys.argv[2])))
"""


def _find_node() -> Optional[str]:
    pinned = os.path.expanduser("~/.nvm/versions/node/v22.23.2/bin/node")
    return pinned if os.path.isfile(pinned) else shutil.which("node")


NODE = _find_node()


def _found(source: str, lang: str) -> list[tuple[int, str, str, str]]:
    return [(m["line"], m["matcher"], m["original"], m["mutated"]) for m in recheck.find_mutants(source, lang)]


JS_FOUND = [
    ("toBe 숫자", "expect(count).toBe(3);", [(1, "toBe", "3", "4")]),
    ("toEqual 작은따옴표", "expect(name).toEqual('a');", [(1, "toEqual", "'a'", "'a__forge_loop__'")]),
    (
        "toStrictEqual 큰따옴표",
        'expect(state).toStrictEqual("done");',
        [(1, "toStrictEqual", '"done"', '"done__forge_loop__"')],
    ),
    ("toHaveLength", "expect(items).toHaveLength(0);", [(1, "toHaveLength", "0", "1")]),
    ("toHaveCount 자릿수 올림", "await expect(rows).toHaveCount(9);", [(1, "toHaveCount", "9", "10")]),
    (
        "toHaveText",
        "await expect(row).toHaveText('Buy milk');",
        [(1, "toHaveText", "'Buy milk'", "'Buy milk__forge_loop__'")],
    ),
    ("toContain 백틱", "expect(titles).toContain(`milk`);", [(1, "toContain", "`milk`", "`milk__forge_loop__`")]),
    ("true", "expect(done).toBe(true);", [(1, "toBe", "true", "false")]),
    ("false", "expect(done).toBe(false);", [(1, "toBe", "false", "true")]),
    ("음수", "expect(delta).toBe(-1);", [(1, "toBe", "-1", "0")]),
    ("더 작은 음수", "expect(delta).toBe(-3);", [(1, "toBe", "-3", "-2")]),
    ("소수", "expect(ratio).toBe(1.5);", [(1, "toBe", "1.5", "2.5")]),
    ("0으로 시작하는 소수", "expect(ratio).toBe(0.1);", [(1, "toBe", "0.1", "1.1")]),
    ("음의 소수가 양수로", "expect(ratio).toBe(-0.25);", [(1, "toBe", "-0.25", "0.75")]),
    ("음의 소수가 음수로", "expect(ratio).toBe(-2.50);", [(1, "toBe", "-2.50", "-1.50")]),
    ("밑줄 든 숫자", "expect(total).toBe(1_000);", [(1, "toBe", "1_000", "1001")]),
    ("괄호 안쪽 공백", "expect(count).toBe( 3 );", [(1, "toBe", "3", "4")]),
    ("옵션 인자가 뒤따름", "await expect(rows).toHaveCount(3, { timeout: 100 });", [(1, "toHaveCount", "3", "4")]),
    ("resolves", "await expect(load()).resolves.toBe(3);", [(1, "toBe", "3", "4")]),
    ("assert.equal", "assert.equal(total, 7);", [(1, "assert.equal", "7", "8")]),
    (
        "assert.strictEqual",
        "assert.strictEqual(label, 'x');",
        [(1, "assert.strictEqual", "'x'", "'x__forge_loop__'")],
    ),
    ("assert.deepStrictEqual", "assert.deepStrictEqual(done, true);", [(1, "assert.deepStrictEqual", "true", "false")]),
    ("앞에 객체가 붙은 assert", "t.assert.strictEqual(count, 2);", [(1, "assert.strictEqual", "2", "3")]),
    (
        "인자 3개면 두 번째가 기댓값",
        "assert.equal(total, 7, 'total of the order');",
        [(1, "assert.equal", "7", "8")],
    ),
    (
        "여러 줄과 끝 쉼표",
        "assert.strictEqual(\n  total(items),\n  7,\n);\n",
        [(3, "assert.strictEqual", "7", "8")],
    ),
    (
        "한 줄에 두 개",
        "expect(a).toBe(1); expect(b).toBe(2);",
        [(1, "toBe", "1", "2"), (1, "toBe", "2", "3")],
    ),
    ("인자 안의 괄호·대괄호·중괄호", "assert.equal(sum([1, 2], { extra: 3 }), 6);", [(1, "assert.equal", "6", "7")]),
    (
        "인자 안의 화살표 함수",
        "assert.equal(items.filter((item) => item.qty > 1).length, 2);",
        [(1, "assert.equal", "2", "3")],
    ),
    (
        "문자열 안의 괄호와 쉼표",
        "expect(label).toBe('a, (b)');",
        [(1, "toBe", "'a, (b)'", "'a, (b)__forge_loop__'")],
    ),
    (
        "앞 인자의 문자열에 닫는 괄호와 쉼표",
        "assert.equal(format('x, )', \"(\"), \"a,b)\", 'why (it, matters');",
        [(1, "assert.equal", '"a,b)"', '"a,b)__forge_loop__"')],
    ),
    (
        "expect 안의 문자열에 괄호",
        "expect(format('a, b)', \"(\")).toBe('a, b) (');",
        [(1, "toBe", "'a, b) ('", "'a, b) (__forge_loop__'")],
    ),
    (
        "이스케이프한 작은따옴표",
        "expect(text).toBe('it\\'s');",
        [(1, "toBe", "'it\\'s'", "'it\\'s__forge_loop__'")],
    ),
    (
        "이스케이프한 큰따옴표",
        'expect(text).toBe("say \\"hi\\"");',
        [(1, "toBe", '"say \\"hi\\""', '"say \\"hi\\"__forge_loop__"')],
    ),
    (
        "역슬래시로 끝나는 문자열",
        "expect(path).toBe('a\\\\');",
        [(1, "toBe", "'a\\\\'", "'a\\\\__forge_loop__'")],
    ),
    (
        "앞줄의 보간 안에 백틱과 괄호",
        "const title = `${wrap(`a)`)} )`;\nexpect(count).toBe(1);",
        [(2, "toBe", "1", "2")],
    ),
    (
        "같은 줄의 정규식 안에 따옴표",
        "const hit = /it's (not) done/.test(title); expect(hit).toBe(true);",
        [(1, "toBe", "true", "false")],
    ),
    (
        "나눗셈은 정규식이 아니다",
        "const half = total / 2; expect(half).toBe('x / y');",
        [(1, "toBe", "'x / y'", "'x / y__forge_loop__'")],
    ),
    (
        "줄 끝 주석 앞의 단언",
        "expect(count).toBe(3); // was toBe(2)",
        [(1, "toBe", "3", "4")],
    ),
    (
        "문자열 안의 주석 표시",
        "expect(url).toBe('http://example.test/a');",
        [(1, "toBe", "'http://example.test/a'", "'http://example.test/a__forge_loop__'")],
    ),
]

JS_SKIPPED = [
    ("변수", "expect(count).toBe(expected);"),
    ("식", "expect(count).toBe(1 + 1);"),
    ("변수가 든 식", "expect(count).toBe(before + 1);"),
    ("부호 붙은 변수", "expect(count).toBe(-before);"),
    ("보간이 있는 백틱", "expect(label).toBe(`${count} items`);"),
    ("문자열 이어 붙이기", "expect(label).toBe('a' + suffix);"),
    ("문자열의 속성", "expect(size).toBe('abc'.length);"),
    ("배열", "expect(list).toEqual([1, 2]);"),
    ("객체", "expect(cart).toEqual({ count: 1 });"),
    ("null", "expect(value).toBe(null);"),
    ("undefined", "expect(value).toBe(undefined);"),
    ("인자 없음", "expect(value).toBe();"),
    ("16진수", "expect(value).toBe(0x10);"),
    ("지수 표기", "expect(value).toBe(1e3);"),
    ("BigInt", "expect(value).toBe(10n);"),
    ("더하기 부호", "expect(value).toBe(+1);"),
    ("0으로 시작하는 정수", "expect(value).toBe(007);"),
    ("점으로 시작하는 소수", "expect(value).toBe(.5);"),
    ("+1이 같은 값이 되는 큰 수", "expect(value).toBe(12345678901234567890);"),
    ("괄호로 싼 숫자", "expect(value).toBe((3));"),
    ("형 단언", "expect(value).toBe(3 as number);"),
    ("py의 True", "expect(value).toBe(True);"),
    ("인자가 너무 많음", "expect(value).toBe(1, 2, 3);"),
    ("부정 단언", "expect(count).not.toBe(3);"),
    ("줄을 바꾼 부정 단언", "expect(count).not\n  .toBe(3);"),
    ("목록에 없는 matcher", "expect(ratio).toBeCloseTo(3);"),
    ("목록에 없는 matcher 2", "expect(count).toBeGreaterThan(3);"),
    ("assert.notEqual", "assert.notEqual(total, 3);"),
    ("assert.ok", "assert.ok(total, 3);"),
    ("이름이 다른 객체", "myassert.equal(total, 3);"),
    ("리터럴이 앞에만 있음", "assert.equal(1, total);"),
    ("기댓값은 변수이고 설명만 문자열", "assert.equal(total, expected, 'message text');"),
    ("인자 하나", "assert.equal(total);"),
    ("인자 넷", "assert.equal(total, 1, 'message', 2);"),
    ("펼침 인자", "assert.equal(...pair);"),
    ("뒤쪽 펼침 인자", "assert.equal(total, ...rest);"),
    ("줄 주석", "// expect(count).toBe(3);"),
    ("들여쓴 줄 주석", "    // assert.equal(total, 7);"),
    ("코드 뒤 줄 주석", "run(); // expect(count).toBe(3);"),
    ("블록 주석", "/* expect(count).toBe(3); */"),
    ("여러 줄 블록 주석", "/*\n * assert.equal(total, 7);\n */"),
    ("문자열 안", 'const note = "expect(count).toBe(3)";'),
    ("백틱 문자열 안", "const note = `assert.equal(total, 7)`;"),
    ("닫히지 않은 호출", "expect(count).toBe(3"),
    ("짝이 안 맞는 괄호", "expect(count).toBe(3];"),
    ("py 단언", "self.assertEqual(total, 3)"),
]

PY_FOUND = [
    ("숫자", "self.assertEqual(total, 3)", [(1, "assertEqual", "3", "4")]),
    ("음수", "self.assertEqual(delta, -1)", [(1, "assertEqual", "-1", "0")]),
    ("소수", "self.assertEqual(ratio, 2.5)", [(1, "assertEqual", "2.5", "3.5")]),
    ("큰 정수", "self.assertEqual(big, 12345678901234567890)", [
        (1, "assertEqual", "12345678901234567890", "12345678901234567891")
    ]),
    ("큰따옴표", 'self.assertEqual(status, "open")', [(1, "assertEqual", '"open"', '"open__forge_loop__"')]),
    ("작은따옴표", "self.assertEqual(status, 'open')", [(1, "assertEqual", "'open'", "'open__forge_loop__'")]),
    ("True", "self.assertEqual(done, True)", [(1, "assertEqual", "True", "False")]),
    ("False", "self.assertEqual(done, False)", [(1, "assertEqual", "False", "True")]),
    (
        "인자 3개면 두 번째가 기댓값",
        'self.assertEqual(total, 3, "total of the order")',
        [(1, "assertEqual", "3", "4")],
    ),
    ("msg 키워드 인자", 'self.assertEqual(total, 3, msg="total")', [(1, "assertEqual", "3", "4")]),
    (
        "삼중 따옴표",
        'self.assertEqual(text, """done""")',
        [(1, "assertEqual", '"""done"""', '"""done__forge_loop__"""')],
    ),
    ("raw 문자열", "self.assertEqual(pattern, r'\\d+')", [(1, "assertEqual", "r'\\d+'", "r'\\d+__forge_loop__'")]),
    ("bytes", 'self.assertEqual(data, b"ab")', [(1, "assertEqual", 'b"ab"', 'b"ab__forge_loop__"')]),
    (
        "여러 줄과 끝 쉼표",
        "self.assertEqual(\n    order_total(lines),\n    11,\n)\n",
        [(3, "assertEqual", "11", "12")],
    ),
    (
        "문자열 안의 괄호와 쉼표",
        'self.assertEqual(render("a, b)"), "x, (y")',
        [(1, "assertEqual", '"x, (y"', '"x, (y__forge_loop__"')],
    ),
    ("문자열 안의 주석 표시", 'self.assertEqual(tag, "#1")', [(1, "assertEqual", '"#1"', '"#1__forge_loop__"')]),
    (
        "줄 끝 주석 앞의 단언",
        "self.assertEqual(total, 3)  # was assertEqual(total, 2)",
        [(1, "assertEqual", "3", "4")],
    ),
]

PY_SKIPPED = [
    ("변수", "self.assertEqual(total, expected)"),
    ("식", "self.assertEqual(total, before + 1)"),
    ("f-문자열", 'self.assertEqual(label, f"{count} items")'),
    ("None", "self.assertEqual(value, None)"),
    ("목록", "self.assertEqual(values, [1, 2])"),
    ("튜플", "self.assertEqual(pair, (1, 2))"),
    ("이어 붙인 문자열", 'self.assertEqual(text, "a" "b")'),
    ("문자열 곱", 'self.assertEqual(text, "a" * 3)'),
    ("16진수", "self.assertEqual(value, 0x10)"),
    ("js의 true", "self.assertEqual(done, true)"),
    ("리터럴이 앞에만 있음", "self.assertEqual(3, total)"),
    ("기댓값은 변수이고 설명만 문자열", 'self.assertEqual(total, expected, "message text")'),
    ("assertNotEqual", "self.assertNotEqual(total, 3)"),
    ("이름이 다른 함수", "myassertEqual(total, 3)"),
    ("펼침 인자", "self.assertEqual(*pair)"),
    ("키워드로만 넘김", "self.assertEqual(first=total, second=3)"),
    ("줄 주석", "# self.assertEqual(total, 3)"),
    ("들여쓴 줄 주석", "        # self.assertEqual(total, 3)"),
    ("문서 문자열 안", '"""Checks that assertEqual(total, 3) holds."""'),
    ("닫히지 않은 호출", "self.assertEqual(total, 3"),
    ("js 단언", "expect(count).toBe(3);"),
    ("js assert", "assert.equal(total, 3);"),
]


class FindMutantsTest(unittest.TestCase):
    def _assert_single_change(self, source: str, mutant: dict) -> None:
        before_lines = source.split("\n")
        after_lines = mutant["source"].split("\n")
        self.assertEqual(len(before_lines), len(after_lines))
        changed = [number for number, pair in enumerate(zip(before_lines, after_lines), 1) if pair[0] != pair[1]]
        self.assertEqual(changed, [mutant["line"]])
        before = before_lines[mutant["line"] - 1]
        original = mutant["original"]
        candidates = [
            before[:at] + mutant["mutated"] + before[at + len(original) :]
            for at in range(len(before))
            if before.startswith(original, at)
        ]
        self.assertIn(after_lines[mutant["line"] - 1], candidates)

    def test_js_literals_are_found(self) -> None:
        for label, source, expected in JS_FOUND:
            with self.subTest(label):
                self.assertEqual(_found(source, "js"), expected)
                for mutant in recheck.find_mutants(source, "js"):
                    self._assert_single_change(source, mutant)

    def test_js_non_literals_and_comments_are_skipped(self) -> None:
        for label, source in JS_SKIPPED:
            with self.subTest(label):
                self.assertEqual(recheck.find_mutants(source, "js"), [])

    def test_py_literals_are_found(self) -> None:
        for label, source, expected in PY_FOUND:
            with self.subTest(label):
                self.assertEqual(_found(source, "py"), expected)
                for mutant in recheck.find_mutants(source, "py"):
                    self._assert_single_change(source, mutant)

    def test_py_non_literals_and_comments_are_skipped(self) -> None:
        for label, source in PY_SKIPPED:
            with self.subTest(label):
                self.assertEqual(recheck.find_mutants(source, "py"), [])

    def test_ts_and_default_lang_use_js_rules(self) -> None:
        source = "expect(count).toBe(3);\nself.assertEqual(total, 3)\n"
        self.assertEqual(_found(source, "ts"), [(1, "toBe", "3", "4")])
        self.assertEqual(
            [(m["line"], m["matcher"]) for m in recheck.find_mutants(source)],
            [(1, "toBe")],
        )
        self.assertEqual(_found(source, "py"), [(2, "assertEqual", "3", "4")])

    def test_message_argument_is_never_changed(self) -> None:
        source = "assert.equal(total, 7, 'seven');\n"
        mutants = recheck.find_mutants(source, "js")
        self.assertEqual([m["source"] for m in mutants], ["assert.equal(total, 8, 'seven');\n"])
        self.assertEqual(recheck.find_mutants("assert.equal(total, expected, 'seven');\n", "js"), [])

    def test_each_mutant_changes_only_its_own_place(self) -> None:
        source = "expect(a).toBe(1); expect(b).toBe('x');\nexpect(c).toBe(true);\n"
        self.assertEqual(
            [m["source"] for m in recheck.find_mutants(source, "js")],
            [
                "expect(a).toBe(2); expect(b).toBe('x');\nexpect(c).toBe(true);\n",
                "expect(a).toBe(1); expect(b).toBe('x__forge_loop__');\nexpect(c).toBe(true);\n",
                "expect(a).toBe(1); expect(b).toBe('x');\nexpect(c).toBe(false);\n",
            ],
        )

    def test_fixture_spec_file(self) -> None:
        with open(os.path.join(FIXTURES, "todo_page.spec.ts"), encoding="utf-8") as handle:
            source = handle.read()
        self.assertEqual(
            _found(source, "ts"),
            [
                (9, "toHaveCount", "3", "4"),
                (
                    10,
                    "toHaveText",
                    "'Buy milk (2 litres, semi-skimmed)'",
                    "'Buy milk (2 litres, semi-skimmed)__forge_loop__'",
                ),
                (12, "toContain", '"Call \\"Sam\\""', '"Call \\"Sam\\"__forge_loop__"'),
                (16, "toBe", "false", "true"),
                (18, "toBe", "1.5", "2.5"),
                (19, "toBe", "false", "true"),
            ],
        )
        for mutant in recheck.find_mutants(source, "ts"):
            self._assert_single_change(source, mutant)

    def test_source_without_assertions(self) -> None:
        self.assertEqual(recheck.find_mutants("", "js"), [])
        self.assertEqual(recheck.find_mutants("const total = 3;\n", "js"), [])
        self.assertEqual(recheck.find_mutants("total = 3\n", "py"), [])


SAMPLE = (
    "expect(count).toBe(3);\n"
    "expect(label).toBe('three');\n"
    "expect(done).toBe(true);\n"
    "assert.equal(total, 7.5, 'total');\n"
)
ZERO = {"killed": 0, "survived": 0, "error": 0, "skipped": 0}


class RunCase(unittest.TestCase):
    def setUp(self) -> None:
        self.work = tempfile.mkdtemp(prefix="recheck-work-")
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.backups = tempfile.mkdtemp(prefix="recheck-backups-")
        self.addCleanup(shutil.rmtree, self.backups, ignore_errors=True)
        # 보관본이 남았는지 셀 수 있게, 이 테스트의 보관본만 모이는 폴더를 임시 폴더로 쓰게 한다
        patcher = mock.patch.object(tempfile, "tempdir", self.backups)
        patcher.start()
        self.addCleanup(patcher.stop)

    def place(self, name: str, content: bytes) -> str:
        path = os.path.join(self.work, name)
        with open(path, "wb") as handle:
            handle.write(content)
        return path

    def place_fixture(self, name: str) -> str:
        with open(os.path.join(FIXTURES, name), "rb") as handle:
            return self.place(name, handle.read())

    def place_sample(self, name: str = "sample.test.js") -> str:
        self.sample = SAMPLE.encode("utf-8")
        path = self.place(name, self.sample)
        self.keep = self.place("keep.copy", self.sample)
        return path

    def differs_cmd(self, path: str, then: str) -> str:
        """원본 그대로면 통과하고, 바뀌어 있으면 `then`을 실행하는 명령."""
        return f"if cmp -s {shlex.quote(path)} {shlex.quote(self.keep)}; then exit 0; fi; {then}"

    def spawn_run(self, path: str, cmd: str) -> subprocess.Popen:
        """다른 프로세스에서 `recheck.run(path, cmd)`를 시작한다. 보관본과 잠금은 이 테스트의 임시 폴더에 생긴다."""
        env = dict(os.environ, TMPDIR=self.backups, PYTHONPATH=os.path.join(ROOT, "lib"))
        process = subprocess.Popen(
            [sys.executable, "-c", CHILD, path, cmd], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        self.addCleanup(self.reap, process)
        return process

    @staticmethod
    def reap(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.kill()
        process.communicate()

    def wait_for_file(self, path: str, process: subprocess.Popen, seconds: float = 20) -> None:
        deadline = time.monotonic() + seconds
        while not os.path.exists(path):
            if process.poll() is not None or time.monotonic() > deadline:
                self.reap(process)
                self.fail(f"다른 프로세스의 재확인이 기다리던 곳까지 가지 못했다(종료 코드 {process.returncode})")
            time.sleep(0.02)

    def mutant(self, before: str, after: str) -> bytes:
        return SAMPLE.replace(before, after).encode("utf-8")

    def read(self, path: str) -> bytes:
        with open(path, "rb") as handle:
            return handle.read()

    def assert_no_backup_left(self) -> None:
        self.assertEqual(os.listdir(self.backups), [])


class RunVerdictTest(RunCase):
    def test_changed_expectation_that_fails_is_killed(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, self.differs_cmd(path, "exit 3"))
        self.assertEqual(
            result,
            {
                "file": path,
                "baseline": "pass",
                "mutants": [
                    {"line": 1, "matcher": "toBe", "original": "3", "mutated": "4", "verdict": "killed"},
                    {
                        "line": 2,
                        "matcher": "toBe",
                        "original": "'three'",
                        "mutated": "'three__forge_loop__'",
                        "verdict": "killed",
                    },
                    {"line": 3, "matcher": "toBe", "original": "true", "mutated": "false", "verdict": "killed"},
                    {"line": 4, "matcher": "assert.equal", "original": "7.5", "mutated": "8.5", "verdict": "killed"},
                ],
                "summary": {"killed": 4, "survived": 0, "error": 0, "skipped": 0},
            },
        )
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_changed_expectation_that_still_passes_survives(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, "true")
        self.assertEqual([m["verdict"] for m in result["mutants"]], ["survived"] * 4)
        self.assertEqual(result["summary"], {"killed": 0, "survived": 4, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_command_that_cannot_run_is_error_not_killed(self) -> None:
        path = self.place_sample()
        for label, then in (
            ("없는 명령", "forge-loop-no-such-command-for-recheck"),
            ("신호로 죽음", "kill -9 $$"),
            ("신호로 죽은 실행을 셸이 137로 돌려줌", "sh -c 'kill -9 $$'; exit $?"),
            ("종료 128", "exit 128"),
            ("종료 255", "exit 255"),
            ("종료 126", "exit 126"),
        ):
            with self.subTest(label):
                result = recheck.run(path, self.differs_cmd(path, then), max_mutants=1)
                self.assertEqual([m["verdict"] for m in result["mutants"]], ["error"])
                self.assertEqual(result["summary"], {"killed": 0, "survived": 0, "error": 1, "skipped": 3})
                self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_ordinary_failure_codes_are_still_killed(self) -> None:
        path = self.place_sample()
        for code in (1, 2, 125):
            with self.subTest(code=code):
                result = recheck.run(path, self.differs_cmd(path, f"exit {code}"), max_mutants=1)
                self.assertEqual([m["verdict"] for m in result["mutants"]], ["killed"])
        self.assert_no_backup_left()

    def test_mutants_beyond_the_limit_are_skipped(self) -> None:
        path = self.place_sample()
        cmd = self.differs_cmd(path, "exit 1")
        limited = recheck.run(path, cmd, max_mutants=2)
        self.assertEqual([m["line"] for m in limited["mutants"]], [1, 2])
        self.assertEqual(limited["summary"], {"killed": 2, "survived": 0, "error": 0, "skipped": 2})
        none = recheck.run(path, cmd, max_mutants=0)
        self.assertEqual(none["mutants"], [])
        self.assertEqual(none["summary"], {"killed": 0, "survived": 0, "error": 0, "skipped": 4})
        everything = recheck.run(path, cmd, max_mutants=10)
        self.assertEqual(everything["summary"], {"killed": 4, "survived": 0, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), self.sample)

    def test_file_without_literal_assertions(self) -> None:
        content = b"expect(count).toBe(expected);\n"
        path = self.place("plain.test.js", content)
        result = recheck.run(path, "true")
        self.assertEqual(result, {"file": path, "baseline": "pass", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(path), content)
        self.assert_no_backup_left()

    def test_each_run_sees_one_change_on_top_of_the_original(self) -> None:
        path = self.place_sample()
        log = os.path.join(self.work, "seen.log")
        cmd = f"cat {shlex.quote(path)} >> {shlex.quote(log)} && printf '=====' >> {shlex.quote(log)}"
        recheck.run(path, cmd)
        seen = self.read(log).decode("utf-8").split("=====")
        self.assertEqual(
            seen,
            [SAMPLE] + [m["source"] for m in recheck.find_mutants(SAMPLE, "js")] + [""],
        )
        self.assertEqual(self.read(path), self.sample)

    def test_lang_follows_the_extension_unless_given(self) -> None:
        content = b"self.assertEqual(done, True)\nexpect(done).toBe(true);\n"
        cases = (
            ("checks.py", None, [("assertEqual", "False")]),
            ("checks.ts", None, [("toBe", "false")]),
            ("checks.txt", None, [("toBe", "false")]),
            ("checks.txt", "py", [("assertEqual", "False")]),
            ("checks.py", "js", [("toBe", "false")]),
        )
        for name, lang, expected in cases:
            with self.subTest(name=name, lang=lang):
                path = self.place(name, content)
                result = recheck.run(path, "true", lang=lang)
                self.assertEqual([(m["matcher"], m["mutated"]) for m in result["mutants"]], expected)
                self.assertEqual(self.read(path), content)

    def test_command_runs_through_the_shell_in_the_callers_folder(self) -> None:
        path = self.place_sample()
        out = os.path.join(self.work, "cwd.txt")
        result = recheck.run(path, f"pwd -P > {shlex.quote(out)} && test -n \"$HOME\"", max_mutants=0)
        self.assertEqual(result["baseline"], "pass")
        self.assertEqual(self.read(out).decode("utf-8").strip(), os.path.realpath(os.getcwd()))

    def test_runs_do_not_write_bytecode(self) -> None:
        path = self.place_sample()
        self.assertEqual(recheck.run(path, 'test "$PYTHONDONTWRITEBYTECODE" = 1', max_mutants=0)["baseline"], "pass")
        self.assertEqual(recheck.run(path, 'test -z "$PYTHONDONTWRITEBYTECODE"', max_mutants=0)["baseline"], "fail")


class RunBaselineTest(RunCase):
    def test_failing_baseline_stops_before_any_mutant(self) -> None:
        path = self.place_sample()
        log = os.path.join(self.work, "runs.log")
        result = recheck.run(path, f"echo run >> {shlex.quote(log)}; exit 1")
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(log), b"run\n")
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_passing_baseline_goes_on_to_the_mutants(self) -> None:
        path = self.place_sample()
        log = os.path.join(self.work, "runs.log")
        result = recheck.run(path, f"echo run >> {shlex.quote(log)}")
        self.assertEqual(result["baseline"], "pass")
        self.assertEqual(self.read(log), b"run\n" * 5)

    def test_baseline_that_cannot_run_is_fail(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, "forge-loop-no-such-command-for-recheck")
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(path), self.sample)

    def test_baseline_timeout_is_fail(self) -> None:
        path = self.place_sample()
        started = time.monotonic()
        result = recheck.run(path, "exec sleep 5", timeout=1)
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()


class RunFolderTest(RunCase):
    """명령을 도는 폴더를 부르는 쪽이 정한다(`cwd`)."""

    def test_every_run_of_the_command_happens_in_the_given_folder(self) -> None:
        path = self.place_sample()
        elsewhere = os.path.join(self.work, "project")
        os.mkdir(elsewhere)
        result = recheck.run(path, "pwd -P > here.txt; echo run >> runs.log", max_mutants=2, cwd=elsewhere)
        self.assertEqual(result["baseline"], "pass")
        self.assertEqual(self.read(os.path.join(elsewhere, "here.txt")).decode("utf-8").strip(),
                         os.path.realpath(elsewhere))
        self.assertEqual(self.read(os.path.join(elsewhere, "runs.log")), b"run\n" * 3, "바꾸기 전 1번과 변이 2번")
        self.assertFalse(os.path.exists(os.path.join(os.getcwd(), "runs.log")), "부른 쪽의 폴더에서 돌지 않는다")
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_test_file_is_still_read_from_where_the_caller_names_it(self) -> None:
        path = self.place_sample()
        elsewhere = os.path.join(self.work, "project")
        os.mkdir(elsewhere)
        result = recheck.run(path, self.differs_cmd(path, "exit 1"), cwd=elsewhere)
        self.assertEqual(result["summary"], {"killed": 4, "survived": 0, "error": 0, "skipped": 0})

    def test_folder_that_does_not_exist_is_a_baseline_that_could_not_run(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, "true", cwd=os.path.join(self.work, "none"))
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()


class RunEmptyTest(RunCase):
    """테스트가 하나도 돌지 않은 실행은 통과도 실패도 아니다(`empty_run`)."""

    EMPTY = re.compile(r"^Ran 0 tests", re.MULTILINE)

    def test_changed_test_that_runs_nothing_is_an_error_not_a_kill(self) -> None:
        path = self.place_sample()
        cmd = self.differs_cmd(path, "echo 'Ran 0 tests in 0.000s'; exit 1")
        told = recheck.run(path, cmd, empty_run=self.EMPTY)
        self.assertEqual(told["baseline"], "pass")
        self.assertEqual(told["summary"], {"killed": 0, "survived": 0, "error": 4, "skipped": 0})
        self.assertEqual({mutant["verdict"] for mutant in told["mutants"]}, {"error"})
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()
        untold = recheck.run(path, cmd)
        self.assertEqual(untold["summary"]["killed"], 4, "무늬를 받지 않으면 종료 코드로만 읽는다")

    def test_baseline_that_runs_nothing_is_not_a_pass(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, "echo 'Ran 0 tests in 0.000s' >&2", empty_run=self.EMPTY)
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO},
                         "표준 오류로 나온 출력도 본다")
        self.assert_no_backup_left()

    def test_other_output_is_judged_by_the_exit_code_as_before(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, self.differs_cmd(path, "echo 'Ran 3 tests'; exit 1"), empty_run=self.EMPTY)
        self.assertEqual(result["summary"], {"killed": 4, "survived": 0, "error": 0, "skipped": 0})
        survived = recheck.run(path, "echo 'Ran 3 tests'", empty_run=self.EMPTY)
        self.assertEqual(survived["summary"], {"killed": 0, "survived": 4, "error": 0, "skipped": 0})


class RunRestoreTest(RunCase):
    def test_bytes_and_mode_are_kept_after_a_normal_run(self) -> None:
        # BOM, CRLF, 한글, 끝 줄바꿈 없음: 글자가 아니라 바이트로 같아야 한다
        content = "\ufeffexpect(label).toBe('세 개');\r\nexpect(count).toBe(3);".encode("utf-8")
        path = self.place("bytes.test.js", content)
        self.keep = self.place("keep.copy", content)
        os.chmod(path, 0o754)
        result = recheck.run(path, self.differs_cmd(path, "exit 1"))
        self.assertEqual(result["summary"], {"killed": 2, "survived": 0, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), content)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o754)
        self.assert_no_backup_left()

    def test_restored_after_mutant_timeout(self) -> None:
        path = self.place_sample()
        cmd = f"if grep -q {MARK} {shlex.quote(path)}; then exec sleep 5; fi"
        started = time.monotonic()
        result = recheck.run(path, cmd, max_mutants=2, timeout=1)
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual([m["verdict"] for m in result["mutants"]], ["survived", "error"])
        self.assertEqual(result["summary"], {"killed": 0, "survived": 1, "error": 1, "skipped": 2})
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_restored_when_interrupted_during_a_mutant(self) -> None:
        path = self.place_sample()
        seen: list[bytes] = []
        calls: list[tuple[str, int]] = []

        def fake_execute(cmd: str, timeout: int, stop: object, *where: object) -> str:
            calls.append((cmd, timeout))
            seen.append(self.read(path))
            if len(seen) == 1:
                return "pass"
            raise KeyboardInterrupt

        with mock.patch.object(recheck, "_execute", side_effect=fake_execute):
            with self.assertRaises(KeyboardInterrupt):
                recheck.run(path, "run the checks", timeout=9)
        self.assertEqual(calls, [("run the checks", 9)] * 2)
        self.assertEqual(seen[0], self.sample)
        # 끊긴 순간에는 파일이 바뀐 판이었다. 그 상태에서 되돌아온 것이다
        self.assertEqual(seen[1], self.mutant("toBe(3)", "toBe(4)"))
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_restored_when_interrupted_during_the_baseline(self) -> None:
        path = self.place_sample()
        with mock.patch.object(recheck, "_execute", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                recheck.run(path, "run the checks")
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_restored_when_the_run_raises(self) -> None:
        path = self.place_sample()
        seen: list[bytes] = []

        def fake_execute(cmd: str, timeout: int, stop: object, *where: object) -> str:
            seen.append(self.read(path))
            if len(seen) < 3:
                return "fail" if len(seen) == 2 else "pass"
            raise RuntimeError("boom")

        with mock.patch.object(recheck, "_execute", side_effect=fake_execute):
            with self.assertRaises(RuntimeError):
                recheck.run(path, "run the checks")
        self.assertEqual(seen[0], self.sample)
        self.assertNotEqual(seen[1], self.sample)
        self.assertNotEqual(seen[2], self.sample)
        self.assertNotEqual(seen[1], seen[2])
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def assert_backup_holds_original(self, error: recheck.RestoreError, path: str) -> None:
        self.assertIsInstance(error, OSError)
        self.assertEqual(error.path, path)
        self.assertEqual(os.path.dirname(error.backup_path), self.backups)
        self.assertNotEqual(os.path.dirname(error.backup_path), os.path.dirname(path))
        self.assertIn(error.backup_path, str(error))
        self.assertEqual(self.read(error.backup_path), self.sample)
        self.assertEqual(os.listdir(self.backups), [os.path.basename(error.backup_path)])

    def test_raises_with_backup_path_when_the_file_cannot_be_written_back(self) -> None:
        path = self.place_sample()
        quoted = shlex.quote(path)
        with self.assertRaises(recheck.RestoreError) as caught:
            recheck.run(path, self.differs_cmd(path, f"rm -f {quoted} && mkdir {quoted}; exit 1"))
        self.assertTrue(os.path.isdir(path))
        self.assert_backup_holds_original(caught.exception, path)

    def test_raises_with_backup_path_when_restored_bytes_differ(self) -> None:
        path = self.place_sample()
        real_write = recheck._write_plain

        def lossy_write(target: str, data: bytes) -> None:
            # 원본을 쓰는 것만 성공한 척 버린다: 쓰기는 되는데 되읽은 내용이 원본과 다른 상황
            if data != self.sample:
                real_write(target, data)

        with mock.patch.object(recheck, "_write_plain", side_effect=lossy_write):
            with self.assertRaises(recheck.RestoreError) as caught:
                recheck.run(path, "true")
        self.assertEqual(self.read(path), self.mutant("toBe(3)", "toBe(4)"))
        self.assert_backup_holds_original(caught.exception, path)
        self.assertIn("내용이 원본과 다르다", str(caught.exception))

    def test_file_that_is_not_utf8_is_rejected_untouched(self) -> None:
        content = b"expect(count).toBe(3);\n\xff\xfe\n"
        path = self.place("binary.test.js", content)
        with self.assertRaises(ValueError):
            recheck.run(path, "true")
        self.assertEqual(self.read(path), content)
        self.assert_no_backup_left()

    def test_missing_file_is_an_os_error(self) -> None:
        with self.assertRaises(OSError):
            recheck.run(os.path.join(self.work, "absent.test.js"), "true")
        self.assert_no_backup_left()


class RunConflictTest(RunCase):
    def test_content_changed_during_a_mutant_is_kept_aside_and_the_run_stops(self) -> None:
        path = self.place_sample()
        os.chmod(path, 0o640)
        quoted = shlex.quote(path)
        log = os.path.join(self.work, "runs.log")
        first = self.mutant("toBe(3)", "toBe(4)")
        for label, then, foreign in (
            ("덧붙이고 실패로 끝남", f"echo junk >> {quoted}; chmod 600 {quoted}; exit 1", first + b"junk\n"),
            ("통째로 바꾸고 통과로 끝남", f"printf mine > {quoted}", b"mine"),
        ):
            with self.subTest(label):
                result = recheck.run(path, f"echo run >> {shlex.quote(log)}; " + self.differs_cmd(path, then))
                conflict = result["conflict"]
                self.assertEqual(os.path.dirname(conflict), self.backups)
                self.assertEqual(self.read(conflict), foreign)
                self.assertEqual(result["baseline"], "pass")
                self.assertEqual([(m["line"], m["verdict"]) for m in result["mutants"]], [(1, "error")])
                self.assertEqual(result["summary"], {"killed": 0, "survived": 0, "error": 1, "skipped": 3})
                self.assertEqual(self.read(log), b"run\n" * 2, "남은 변이는 돌리지 않는다")
                self.assertEqual(self.read(path), self.sample)
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
                self.assertEqual(os.listdir(self.backups), [os.path.basename(conflict)])
                os.unlink(conflict)
                os.unlink(log)

    def test_content_changed_during_the_baseline_stops_before_any_mutant(self) -> None:
        path = self.place_sample()
        log = os.path.join(self.work, "runs.log")
        for exit_code, baseline, skipped in ((0, "pass", 4), (1, "fail", 0)):
            with self.subTest(baseline=baseline):
                cmd = f"echo run >> {shlex.quote(log)}; echo junk >> {shlex.quote(path)}; exit {exit_code}"
                result = recheck.run(path, cmd)
                conflict = result.get("conflict", "")
                self.assertEqual(
                    result,
                    {"file": path, "baseline": baseline, "mutants": [], "summary": dict(ZERO, skipped=skipped),
                     "conflict": conflict},
                )
                self.assertEqual(os.path.dirname(conflict), self.backups)
                self.assertEqual(self.read(conflict), self.sample + b"junk\n")
                self.assertEqual(self.read(log), b"run\n")
                self.assertEqual(self.read(path), self.sample)
                self.assertEqual(os.listdir(self.backups), [os.path.basename(conflict)])
                os.unlink(conflict)
                os.unlink(log)

    def test_file_removed_during_a_mutant_is_put_back_and_not_counted_as_killed(self) -> None:
        path = self.place_sample()
        os.chmod(path, 0o640)
        result = recheck.run(path, self.differs_cmd(path, f"rm -f {shlex.quote(path)}; exit 1"))
        self.assertNotIn("conflict", result)
        self.assertEqual(result["summary"], {"killed": 0, "survived": 0, "error": 4, "skipped": 0})
        self.assertEqual(self.read(path), self.sample)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
        self.assert_no_backup_left()

    def test_file_put_back_to_the_original_by_the_command_is_error_not_killed(self) -> None:
        # 명령이 변이를 원본으로 덮었다면 실패 종료는 그 변이를 잡았다는 증거가 아니다
        path = self.place_sample()
        then = f"cp {shlex.quote(self.keep)} {shlex.quote(path)}; exit 1"
        result = recheck.run(path, self.differs_cmd(path, then), max_mutants=2)
        self.assertNotIn("conflict", result)
        self.assertEqual([m["verdict"] for m in result["mutants"]], ["error", "error"])
        self.assertEqual(result["summary"], {"killed": 0, "survived": 0, "error": 2, "skipped": 2})
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_mutant_left_in_place_by_a_failing_command_is_still_killed(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, self.differs_cmd(path, "exit 1"), max_mutants=2)
        self.assertEqual(result["summary"], {"killed": 2, "survived": 0, "error": 0, "skipped": 2})

    def test_content_changed_between_the_check_and_the_write_back_is_kept_aside(self) -> None:
        path = self.place_sample()
        first = self.mutant("toBe(3)", "toBe(4)")
        real_seen = recheck._seen
        edited: list[bool] = []

        def seen_then_edited(target: str) -> Optional[bytes]:
            content = real_seen(target)
            if not edited and content == first:
                # 변이가 그대로인 것을 확인한 직후, 되돌려 쓰기 전에 바깥에서 고친다
                edited.append(True)
                with open(path, "wb") as handle:
                    handle.write(b"edited outside\n")
            return content

        with mock.patch.object(recheck, "_seen", side_effect=seen_then_edited):
            result = recheck.run(path, self.differs_cmd(path, "exit 1"))
        self.assertEqual(self.read(result["conflict"]), b"edited outside\n")
        self.assertEqual([(m["line"], m["verdict"]) for m in result["mutants"]], [(1, "error")])
        self.assertEqual(result["summary"], {"killed": 0, "survived": 0, "error": 1, "skipped": 3})
        self.assertEqual(self.read(path), self.sample)
        self.assertEqual(os.listdir(self.backups), [os.path.basename(result["conflict"])])

    def test_content_changed_before_an_interrupt_is_kept_aside_too(self) -> None:
        path = self.place_sample()

        def fake_execute(cmd: str, timeout: int, stop: object, *where: object) -> str:
            if self.read(path) == self.sample:
                return "pass"
            with open(path, "ab") as handle:
                handle.write(b"junk\n")
            raise KeyboardInterrupt

        with mock.patch.object(recheck, "_execute", side_effect=fake_execute):
            with self.assertWarns(RuntimeWarning) as warned:
                with self.assertRaises(KeyboardInterrupt):
                    recheck.run(path, "run the checks")
        self.assertEqual(self.read(path), self.sample)
        kept = os.listdir(self.backups)
        self.assertEqual(len(kept), 1)
        self.assertEqual(self.read(os.path.join(self.backups, kept[0])), self.mutant("toBe(3)", "toBe(4)") + b"junk\n")
        self.assertIn(kept[0], str(warned.warning))


class RunTimesTest(RunCase):
    OLD_NS = 1577836800 * 10**9  # 2020-01-01

    def place_old_sample(self) -> str:
        path = self.place_sample()
        os.chmod(path, 0o640)
        os.utime(path, ns=(self.OLD_NS, self.OLD_NS))
        return path

    def assert_as_before(self, path: str) -> None:
        info = os.stat(path)
        self.assertEqual(self.read(path), self.sample)
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o640)
        self.assertEqual(info.st_mtime_ns, self.OLD_NS)

    def test_modified_time_is_put_back_on_every_way_out(self) -> None:
        path = self.place_old_sample()
        quoted = shlex.quote(path)
        marked = f"if grep -q {MARK} {quoted}; then exec sleep 5; fi"
        for label, cmd, limit, timeout, verdicts in (
            ("변이가 잡힘", self.differs_cmd(path, "exit 1"), 1, 120, ["killed"]),
            ("변이가 살아남음", "true", 2, 120, ["survived", "survived"]),
            ("고치기 전 실패", "exit 1", 5, 120, []),
            ("명령이 시각만 바꿈", f"touch {quoted}", 1, 120, ["survived"]),
            ("명령이 되돌림", self.differs_cmd(path, f"cp {shlex.quote(self.keep)} {quoted}; exit 1"), 1, 120,
             ["error"]),
            ("명령이 지움", self.differs_cmd(path, f"rm -f {quoted}; exit 1"), 1, 120, ["error"]),
            ("시간 초과", marked, 2, 1, ["survived", "error"]),
        ):
            with self.subTest(label):
                result = recheck.run(path, cmd, max_mutants=limit, timeout=timeout)
                self.assertEqual([m["verdict"] for m in result["mutants"]], verdicts)
                self.assert_as_before(path)
                self.assert_no_backup_left()

    def test_modified_time_is_put_back_after_a_conflict(self) -> None:
        path = self.place_old_sample()
        result = recheck.run(path, self.differs_cmd(path, f"echo junk >> {shlex.quote(path)}; exit 1"))
        self.assertIn("conflict", result)
        self.assert_as_before(path)

    def test_modified_time_is_put_back_when_interrupted(self) -> None:
        path = self.place_old_sample()

        def fake_execute(cmd: str, timeout: int, stop: object, *where: object) -> str:
            if self.read(path) == self.sample:
                return "pass"
            raise KeyboardInterrupt

        with mock.patch.object(recheck, "_execute", side_effect=fake_execute):
            with self.assertRaises(KeyboardInterrupt):
                recheck.run(path, "run the checks")
        self.assert_as_before(path)
        self.assert_no_backup_left()

    def test_mutant_still_gets_a_modified_time_unlike_the_original(self) -> None:
        path = self.place_old_sample()
        seen = os.path.join(self.work, "mtimes.log")
        cmd = f"{shlex.quote(sys.executable)} -c 'import os,sys; print(os.stat(sys.argv[1]).st_mtime_ns)' " \
              f"{shlex.quote(path)} >> {shlex.quote(seen)}"
        recheck.run(path, cmd, max_mutants=1)
        baseline, mutant = [int(line) for line in self.read(seen).split()]
        self.assertEqual(baseline, self.OLD_NS)
        self.assertNotEqual(mutant // 10**9, self.OLD_NS // 10**9)
        self.assert_as_before(path)


class RunHardLinkTest(RunCase):
    def test_file_with_another_hard_link_is_refused_untouched(self) -> None:
        path = self.place_sample()
        other = os.path.join(self.work, "other-name.test.js")
        os.link(path, other)
        before = os.stat(path).st_mtime_ns
        log = os.path.join(self.work, "runs.log")
        with self.assertRaises(ValueError) as caught:
            recheck.run(path, f"echo run >> {shlex.quote(log)}")
        self.assertIn("하드 링크", str(caught.exception))
        self.assertFalse(os.path.exists(log), "명령을 돌리지 않는다")
        self.assertEqual(self.read(path), self.sample)
        self.assertEqual(self.read(other), self.sample)
        self.assertEqual(os.stat(path).st_mtime_ns, before)
        self.assertTrue(os.path.samefile(path, other))
        self.assert_no_backup_left()

    def test_same_file_is_accepted_once_it_has_a_single_name(self) -> None:
        path = self.place_sample()
        other = os.path.join(self.work, "other-name.test.js")
        os.link(path, other)
        os.unlink(other)
        self.assertEqual(recheck.run(path, "true")["summary"], {"killed": 0, "survived": 4, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), self.sample)


class RunSymlinkTest(RunCase):
    def test_symlink_is_refused_untouched(self) -> None:
        real = self.place_sample("real.test.js")
        link = os.path.join(self.work, "link.test.js")
        os.symlink(real, link)
        with self.assertRaises(ValueError):
            recheck.run(link, "true")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(self.read(real), self.sample)
        self.assert_no_backup_left()
        self.assertEqual(recheck.run(real, "true")["summary"], {"killed": 0, "survived": 4, "error": 0, "skipped": 0})

    def test_path_swapped_for_a_link_is_put_back_as_a_plain_file(self) -> None:
        path = self.place_sample()
        os.chmod(path, 0o640)
        other = self.place("other.txt", b"someone else's file\n")
        result = recheck.run(path, f"ln -sf {shlex.quote(other)} {shlex.quote(path)}")
        self.assertFalse(os.path.islink(path))
        self.assertEqual(self.read(path), self.sample)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
        self.assertEqual(self.read(other), b"someone else's file\n", "링크가 가리키던 파일에는 쓰지 않는다")
        self.assertEqual(result["baseline"], "pass")
        self.assertEqual([m["verdict"] for m in result["mutants"]], ["error"] * 4)
        self.assertNotIn("conflict", result)
        self.assert_no_backup_left()


class RunLockTest(RunCase):
    def test_second_run_on_the_same_file_is_refused_while_the_first_is_running(self) -> None:
        path = self.place_sample()
        started = os.path.join(self.work, "started")
        release = os.path.join(self.work, "release")
        # 두 번째 변이(MARK가 붙은 것)를 돌리는 중에 풀어 줄 때까지 멈춰 있는다
        hold = (
            f"if grep -q {MARK} {shlex.quote(path)}; then touch {shlex.quote(started)}; i=0; "
            f"while [ ! -e {shlex.quote(release)} ] && [ $i -lt 600 ]; do sleep 0.05; i=$((i+1)); done; fi"
        )
        first = self.spawn_run(path, hold)
        self.wait_for_file(started, first)
        mutated = self.read(path)
        self.assertEqual(mutated, self.mutant("'three'", f"'three{MARK}'"))
        held = sorted(os.listdir(self.backups))
        alias = os.path.join(self.work, os.pardir, os.path.basename(self.work), os.path.basename(path))
        for same_file in (path, alias):
            with self.subTest(path=same_file):
                with self.assertRaises(ValueError):
                    recheck.run(same_file, "true")
                self.assertEqual(self.read(path), mutated, "뒤에 온 실행은 파일을 건드리지 않는다")
                self.assertEqual(sorted(os.listdir(self.backups)), held, "보관본도 만들지 않는다")
        other = self.place("other.test.js", self.sample)
        self.assertEqual(recheck.run(other, "true")["summary"]["survived"], 4, "잠금은 대상 파일마다 따로다")

        self.place("release", b"")
        out, err = first.communicate(timeout=60)
        self.assertEqual(first.returncode, 0, err.decode("utf-8", "replace"))
        self.assertEqual(json.loads(out)["summary"], {"killed": 0, "survived": 4, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()
        self.assertEqual(recheck.run(path, "true")["summary"]["survived"], 4, "앞선 실행이 끝나면 다시 돌 수 있다")

    def test_lock_is_released_after_a_failed_start(self) -> None:
        path = self.place("binary.test.js", b"\xff\xfe\n")
        for _ in range(2):
            with self.assertRaises(ValueError):
                recheck.run(path, "true")
        self.assert_no_backup_left()


class RunSignalTest(RunCase):
    def test_signal_during_a_mutant_restores_the_file_before_the_process_ends(self) -> None:
        started = os.path.join(self.work, "started")
        pid_file = os.path.join(self.work, "command.pid")
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=signum.name):
                path = self.place_sample()
                for leftover in (started, pid_file):
                    if os.path.exists(leftover):
                        os.unlink(leftover)
                cmd = (
                    f"if grep -q {MARK} {shlex.quote(path)}; then echo $$ > {shlex.quote(pid_file)}; "
                    f"touch {shlex.quote(started)}; exec sleep 30; fi"
                )
                process = self.spawn_run(path, cmd)
                self.wait_for_file(started, process)
                self.assertEqual(self.read(path), self.mutant("'three'", f"'three{MARK}'"))
                process.send_signal(signum)
                _, err = process.communicate(timeout=20)
                self.assertEqual(process.returncode, -signum, err.decode("utf-8", "replace"))
                self.assertEqual(self.read(path), self.sample)
                self.assert_no_backup_left()
                with open(pid_file, encoding="utf-8") as handle:
                    command_pid = int(handle.read())
                with self.assertRaises(ProcessLookupError, msg="돌리던 명령이 살아 남았다"):
                    os.kill(command_pid, 0)

    def test_previous_handlers_are_put_back_and_get_the_signal(self) -> None:
        got: list[int] = []
        watched = (signal.SIGTERM, signal.SIGHUP)
        for signum in watched:
            self.addCleanup(signal.signal, signum, signal.signal(signum, lambda number, frame: got.append(number)))
        mine = [signal.getsignal(signum) for signum in watched]
        path = self.place_sample()

        recheck.run(path, "true", max_mutants=1)
        self.assertEqual([signal.getsignal(signum) for signum in watched], mine)
        self.assertEqual(got, [])

        # 첫 변이를 돌리는 명령이 이 프로세스에 SIGTERM을 보낸다
        started = time.monotonic()
        with self.assertRaises(SystemExit) as caught:
            recheck.run(path, self.differs_cmd(path, "kill -TERM $PPID; sleep 30"))
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)
        self.assertEqual(got, [signal.SIGTERM], "되돌린 뒤에 이전 처리기가 신호를 받는다")
        self.assertEqual([signal.getsignal(signum) for signum in watched], mine)
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_interrupt_that_arrives_while_restoring_waits_for_the_restore(self) -> None:
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        path = self.place_sample()
        log = os.path.join(self.work, "runs.log")
        real_restore = recheck._restore
        restores: list[bytes] = []

        def interrupted_restore(kept: object, mutant: Optional[bytes]) -> Optional[str]:
            restores.append(self.read(path))
            if len(restores) == 2:
                # 첫 변이를 되돌리려는 순간에 Ctrl-C가 온다
                os.kill(os.getpid(), signal.SIGINT)
                time.sleep(0.05)
            return real_restore(kept, mutant)

        with mock.patch.object(recheck, "_restore", side_effect=interrupted_restore):
            with self.assertRaises(KeyboardInterrupt):
                recheck.run(path, f"echo run >> {shlex.quote(log)}")
        self.assertEqual(restores[1], self.mutant("toBe(3)", "toBe(4)"))
        self.assertEqual(self.read(path), self.sample)
        self.assertEqual(self.read(log), b"run\n" * 2, "신호를 받은 뒤에는 다음 변이를 돌리지 않는다")
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        self.assert_no_backup_left()

    def test_runs_in_a_worker_thread(self) -> None:
        path = self.place_sample()
        box: dict = {}
        worker = threading.Thread(target=lambda: box.update(result=recheck.run(path, "true")))
        worker.start()
        worker.join(60)
        self.assertEqual(box["result"]["summary"], {"killed": 0, "survived": 4, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), self.sample)


class RunLeftoverProcessTest(RunCase):
    def test_child_left_by_a_timed_out_command_cannot_touch_the_restored_file(self) -> None:
        path = self.place_sample()
        started = time.monotonic()
        result = recheck.run(path, f"(sleep 2; echo JUNK >> {shlex.quote(path)}) & wait", timeout=1)
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(path), self.sample)
        # 남은 자식이 살아 있었다면 시작 2초 뒤에 파일에 덧붙인다
        time.sleep(max(0.0, started + 2.6 - time.monotonic()))
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()

    def test_child_left_behind_after_a_normal_exit_is_ended_too(self) -> None:
        path = self.place_sample()
        result = recheck.run(path, f"(sleep 1; echo JUNK >> {shlex.quote(path)}) > /dev/null 2>&1 &", max_mutants=1)
        self.assertEqual(result["summary"], {"killed": 0, "survived": 1, "error": 0, "skipped": 3})
        time.sleep(1.5)
        self.assertEqual(self.read(path), self.sample)
        self.assert_no_backup_left()


@unittest.skipUnless(NODE, "node를 찾지 못했다")
class RunNodeTest(RunCase):
    def run_fixture(self, name: str) -> tuple[dict, str, bytes]:
        self.place_fixture("cart.js")
        path = self.place_fixture(name)
        original = self.read(path)
        result = recheck.run(path, f"{shlex.quote(NODE or '')} --test {shlex.quote(path)}")
        return result, path, original

    def test_real_assertions_are_killed(self) -> None:
        result, path, original = self.run_fixture("cart_strong.test.js")
        self.assertEqual(result["baseline"], "pass")
        self.assertEqual(
            [(m["line"], m["matcher"], m["original"], m["mutated"], m["verdict"]) for m in result["mutants"]],
            [
                (13, "assert.strictEqual", "2", "3", "killed"),
                (17, "assert.equal", "7", "8", "killed"),
                (21, "assert.strictEqual", "'2 items'", "'2 items__forge_loop__'", "killed"),
                (25, "assert.strictEqual", "false", "true", "killed"),
            ],
        )
        self.assertEqual(result["summary"], {"killed": 4, "survived": 0, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), original)
        self.assert_no_backup_left()

    def test_swallowed_assertion_survives(self) -> None:
        result, path, original = self.run_fixture("cart_weak.test.js")
        self.assertEqual(result["baseline"], "pass")
        self.assertEqual(
            [(m["line"], m["original"], m["verdict"]) for m in result["mutants"]],
            [(13, "2", "killed"), (18, "7", "survived")],
        )
        self.assertEqual(result["summary"], {"killed": 1, "survived": 1, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), original)
        self.assert_no_backup_left()

    def test_broken_module_fails_the_baseline(self) -> None:
        self.place("cart.js", b"module.exports = { count: () => 0, total: () => 0 };\n")
        path = self.place_fixture("cart_weak.test.js")
        original = self.read(path)
        result = recheck.run(path, f"{shlex.quote(NODE or '')} --test {shlex.quote(path)}")
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(path), original)


class RunPythonTest(RunCase):
    def place_orders(self) -> tuple[str, bytes, str]:
        self.place_fixture("orders.py")
        path = self.place_fixture("orders_checks.py")
        cmd = f"cd {shlex.quote(self.work)} && {shlex.quote(sys.executable)} -m unittest orders_checks.py"
        return path, self.read(path), cmd

    def cached_bytecode(self) -> list[str]:
        return glob.glob(os.path.join(self.work, "__pycache__", "orders_checks*.pyc"))

    def test_real_assertions_are_killed_and_swallowed_one_survives(self) -> None:
        path, original, cmd = self.place_orders()
        result = recheck.run(path, cmd)
        self.assertEqual(result["baseline"], "pass")
        self.assertEqual(
            [(m["line"], m["matcher"], m["original"], m["mutated"], m["verdict"]) for m in result["mutants"]],
            [
                (10, "assertEqual", "11", "12", "killed"),
                (13, "assertEqual", '"open"', '"open__forge_loop__"', "killed"),
                (16, "assertEqual", "True", "False", "killed"),
                (21, "assertEqual", "11", "12", "survived"),
            ],
        )
        self.assertEqual(result["summary"], {"killed": 3, "survived": 1, "error": 0, "skipped": 0})
        self.assertEqual(self.read(path), original)
        self.assertEqual(self.cached_bytecode(), [])
        self.assert_no_backup_left()

    def test_bytecode_cached_from_the_original_is_not_used_for_a_mutant(self) -> None:
        # .pyc는 원본의 수정 시각(초)과 크기가 같으면 그대로 쓰인다. 11 → 12는 크기가 같으므로,
        # 원본을 쓴 바로 그 초 안에 변이를 돌려도 원본의 캐시로 통과해 버리면 안 된다
        time.sleep(1 - time.time() % 1)
        path, original, cmd = self.place_orders()
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
        plain = [sys.executable, "-m", "unittest", "orders_checks.py"]
        first = subprocess.run(plain, cwd=self.work, env=env, capture_output=True)
        self.assertEqual(first.returncode, 0)
        if not self.cached_bytecode():
            self.skipTest("이 환경에서는 바이트코드 캐시가 만들어지지 않는다")
        result = recheck.run(path, cmd, max_mutants=1)
        self.assertEqual([(m["original"], m["verdict"]) for m in result["mutants"]], [("11", "killed")])
        self.assertEqual(self.read(path), original)
        # 되돌린 원본이 바뀐 판의 캐시로 도는 일도 없어야 한다
        again = subprocess.run(plain, cwd=self.work, env=env, capture_output=True)
        self.assertEqual(again.returncode, 0)

    def test_broken_module_fails_the_baseline(self) -> None:
        path, original, cmd = self.place_orders()
        self.place("orders.py", b"def order_total(lines):\n    return 0\n")
        result = recheck.run(path, cmd)
        self.assertEqual(result, {"file": path, "baseline": "fail", "mutants": [], "summary": ZERO})
        self.assertEqual(self.read(path), original)


if __name__ == "__main__":
    unittest.main()
