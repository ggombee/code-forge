from __future__ import annotations

import errno
import glob
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Any, Callable, Optional
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from forge_loop import revert  # noqa: E402

STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
# 옛 수정 시각. 돌려놓은 뒤에도 파일마다 이 값 그대로여야 한다
OLD_NS = 1_500_000_000_123_456_000
# 다른 프로세스에서 돌린다. 테스트를 띄운 쪽이 신호를 무시하게 해 두었더라도 기본 처리로 시작한다.
# `action`은 시작했다는 표시를 남기고 풀어 줄 때까지 기다린다
CHILD = """\
import json, os, signal, sys, time
from forge_loop import revert
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
signal.signal(signal.SIGINT, signal.default_int_handler)
plan = json.loads(sys.argv[1])
swap = {path: None if text is None else text.encode("utf-8") for path, text in plan["swap"].items()}


def action():
    open(plan["started"], "w").close()
    deadline = time.monotonic() + 60
    while not os.path.exists(plan["release"]) and time.monotonic() < deadline:
        time.sleep(0.02)
    return "finished"


try:
    print(revert.run_with_base(swap, action))
except ValueError:
    print("refused")
    sys.exit(3)
"""


class RevertCase(unittest.TestCase):
    def setUp(self) -> None:
        # 임시 폴더의 경로는 시스템 링크를 거칠 수 있다(macOS의 `/var`). 테스트는 실제 경로를 쓰고, 받은 그대로의 경로도 둔다
        self.top_as_given = tempfile.mkdtemp(prefix="revert-test-")
        top = self.top = os.path.realpath(self.top_as_given)
        self.addCleanup(shutil.rmtree, top, ignore_errors=True)
        self.work = os.path.join(top, "work")
        self.elsewhere = os.path.join(top, "elsewhere")
        self.kept = os.path.join(top, "kept")
        for folder in (self.work, self.elsewhere, self.kept):
            os.mkdir(folder)
        # 보관본과 잠금 파일이 남았는지 셀 수 있게, 이 테스트의 것만 모이는 폴더를 임시 폴더로 쓰게 한다
        patcher = mock.patch.object(tempfile, "tempdir", self.kept)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.placed = 0
        self.paths: tuple = ()

    def place(self, name: str, content: bytes, mode: int = 0o644) -> str:
        path = os.path.join(self.work, name)
        self.write(path, content)
        os.chmod(path, mode)
        self.placed += 1
        stamp = OLD_NS + self.placed * 3_000_000_000
        os.utime(path, ns=(stamp, stamp))
        return path

    def place_three(self) -> None:
        """고친 파일, 고치면서 새로 만든 파일, 고치면서 지운 파일(지금은 없다)."""
        self.changed = self.place("app.py", b"fixed = True\n", mode=0o755)
        self.added = self.place("helper.py", b"new helper\n", mode=0o600)
        self.deleted = os.path.join(self.work, "old.py")
        self.swap: dict = {self.changed: b"fixed = False\n", self.added: None, self.deleted: b"old code\n"}
        self.paths = (self.changed, self.added, self.deleted)

    @staticmethod
    def write(path: str, content: bytes) -> None:
        with open(path, "wb") as handle:
            handle.write(content)

    @staticmethod
    def read(path: str) -> bytes:
        with open(path, "rb") as handle:
            return handle.read()

    def snapshot(self, *paths: str) -> dict:
        """경로마다 지금 놓인 것. 보통 파일은 (내용, 권한, 수정 시각), 없으면 None."""
        found: dict = {}
        for path in paths or self.paths:
            try:
                info = os.lstat(path)
            except (FileNotFoundError, NotADirectoryError):
                found[path] = None
                continue
            if stat.S_ISREG(info.st_mode):
                found[path] = (self.read(path), stat.S_IMODE(info.st_mode), info.st_mtime_ns)
            elif stat.S_ISLNK(info.st_mode):
                found[path] = ("link", os.readlink(path))
            elif stat.S_ISDIR(info.st_mode):
                found[path] = ("folder", sorted(os.listdir(path)))
            else:
                found[path] = ("other", stat.S_IFMT(info.st_mode))
        return found

    def assert_swapped(self) -> None:
        self.assertEqual(self.read(self.changed), b"fixed = False\n")
        self.assertFalse(os.path.lexists(self.added))
        self.assertEqual(self.read(self.deleted), b"old code\n")

    def assert_nothing_kept(self) -> None:
        self.assertEqual(os.listdir(self.kept), [], "보관 폴더나 잠금 파일이 남았다")

    def kept_dirs(self) -> list:
        return [path.rstrip(os.sep) for path in glob.glob(os.path.join(self.kept, "forge-loop-revert-*", ""))]

    def kept_originals(self, kept_dir: str) -> dict:
        """보관 폴더의 목록을 따라 읽은 경로 → 원본 내용(원래 없던 파일은 None)."""
        with open(os.path.join(kept_dir, "index.json"), encoding="utf-8") as handle:
            index = json.load(handle)
        return {
            item["path"]: None if item["kept"] is None else self.read(os.path.join(kept_dir, item["kept"]))
            for item in index["files"]
        }

    def kept_changes(self, kept_dir: str) -> list:
        return sorted(glob.glob(os.path.join(kept_dir, "changed-*")))

    def flag(self, tag: str, kind: str) -> str:
        return os.path.join(self.elsewhere, f"{tag}.{kind}")

    def spawn(
        self, swap: dict, tag: str = "first", cwd: Optional[str] = None, tmp: Optional[str] = None
    ) -> subprocess.Popen:
        """다른 프로세스에서 `run_with_base`를 시작한다. 보관본은 이 테스트의 임시 폴더(`tmp`를 주면 그곳)에 생긴다."""
        plan = {
            "swap": {path: None if content is None else content.decode("utf-8") for path, content in swap.items()},
            "started": self.flag(tag, "started"),
            "release": self.flag(tag, "release"),
        }
        env = dict(
            os.environ, TMPDIR=tmp or self.kept, PYTHONPATH=os.path.join(ROOT, "lib"), PYTHONDONTWRITEBYTECODE="1"
        )
        process = subprocess.Popen(
            [sys.executable, "-c", CHILD, json.dumps(plan)],
            cwd=cwd or self.work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.reap, process)
        return process

    @staticmethod
    def reap(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.kill()
        process.communicate()

    def wait_until_started(self, process: subprocess.Popen, tag: str = "first", seconds: float = 20) -> None:
        deadline = time.monotonic() + seconds
        while not os.path.exists(self.flag(tag, "started")):
            if process.poll() is not None or time.monotonic() > deadline:
                self.reap(process)
                self.fail(f"다른 프로세스가 기다리던 곳까지 가지 못했다(종료 코드 {process.returncode})")
            time.sleep(0.02)

    def release(self, tag: str = "first") -> None:
        self.write(self.flag(tag, "release"), b"")


class SwapTest(RevertCase):
    def test_files_hold_the_base_content_while_the_action_runs_and_come_back_after(self) -> None:
        self.place_three()
        before = self.snapshot()
        seen: dict = {}

        def action() -> str:
            seen.update(self.snapshot())
            return "action result"

        self.assertEqual(revert.run_with_base(self.swap, action), "action result")
        self.assertEqual(seen[self.changed][:2], (b"fixed = False\n", 0o755), "권한은 도는 동안에도 그대로다")
        self.assertIsNone(seen[self.added], "고치기 전에 없던 파일은 치워져 있다")
        self.assertEqual(seen[self.deleted][0], b"old code\n", "고치면서 지운 파일은 잠시 생긴다")
        self.assertEqual(self.snapshot(), before, "내용·권한·수정 시각이 모두 원래대로다")
        self.assert_nothing_kept()

    def test_everything_comes_back_when_the_action_raises(self) -> None:
        for raised in (RuntimeError("boom"), KeyboardInterrupt(), SystemExit(3)):
            with self.subTest(raised=type(raised).__name__):
                self.place_three()
                before = self.snapshot()
                seen: list = []

                def action() -> None:
                    self.assert_swapped()
                    seen.append("swapped")
                    raise raised

                with self.assertRaises(type(raised)) as caught:
                    revert.run_with_base(self.swap, action)
                self.assertIs(caught.exception, raised, "action의 예외를 그대로 다시 던진다")
                self.assertEqual(seen, ["swapped"])
                self.assertEqual(self.snapshot(), before)
                self.assert_nothing_kept()

    def test_empty_swap_only_calls_the_action(self) -> None:
        self.assertEqual(revert.run_with_base({}, lambda: os.listdir(self.kept)), [], "잠금도 보관 폴더도 없다")
        self.assert_nothing_kept()
        # 반대: 바꿀 것이 있으면 도는 동안 보관 폴더가 있다. 잠금은 파일이 든 폴더에 걸므로 잠금 파일은 생기지 않는다
        self.place_three()
        during = revert.run_with_base(self.swap, lambda: sorted(os.listdir(self.kept)))
        self.assertEqual(len(during), 1)
        self.assertTrue(during[0].startswith("forge-loop-revert-"), during)

    def test_empty_swap_runs_even_while_the_folder_is_held_but_a_real_swap_does_not(self) -> None:
        self.place_three()
        before = self.snapshot()
        other = self.place("other.py", b"other\n")
        other_before = self.snapshot(other)

        def action() -> str:
            inner = revert.run_with_base({}, lambda: "inner ran")
            with self.assertRaises(ValueError):
                revert.run_with_base({other: b"base\n"}, lambda: self.fail("잠금이 잡혀 있는데 돌았다"))
            self.assertEqual(self.snapshot(other), other_before, "거부된 실행은 파일을 건드리지 않는다")
            self.assertEqual(len(self.kept_dirs()), 1, "보관 폴더도 만들지 않는다")
            self.assert_swapped()
            return inner

        self.assertEqual(revert.run_with_base(self.swap, action), "inner ran")
        self.assertEqual(self.snapshot(), before)
        self.assert_nothing_kept()

    def test_originals_are_kept_in_the_temp_folder_while_the_action_runs(self) -> None:
        self.place_three()

        def action() -> dict:
            (kept_dir,) = self.kept_dirs()
            return self.kept_originals(kept_dir)

        self.assertEqual(
            revert.run_with_base(self.swap, action),
            {self.changed: b"fixed = True\n", self.added: b"new helper\n", self.deleted: None},
        )
        self.assert_nothing_kept()

    def test_swapped_file_gets_a_modified_time_unlike_the_original(self) -> None:
        path = self.place("app.py", b"fixed = True\n")
        # 방금 고친 파일: 바꿔 쓰는 순간과 같은 초에 고쳐졌다
        now = time.time_ns()
        os.utime(path, ns=(now, now))
        before = self.snapshot(path)
        during = revert.run_with_base({path: b"fixed = Nope\n"}, lambda: os.lstat(path).st_mtime_ns)
        self.assertNotEqual(during // 10**9, before[path][2] // 10**9)
        self.assertEqual(self.snapshot(path), before)

    def test_python_does_not_run_the_other_versions_bytecode(self) -> None:
        # 내용의 길이가 같고 같은 초에 쓰인 두 판: 수정 시각을 벌려 두지 않으면 캐시된 바이트코드가 대신 돈다
        path = self.place("mod.py", b"VALUE = 1\n")
        now = time.time_ns()
        os.utime(path, ns=(now, now))
        # 캐시를 이 테스트의 임시 폴더에 쓰게 한다. 캐시를 사용자 폴더에 두도록 만들어진 파이썬이 있다
        cache = os.path.join(self.elsewhere, "pycache")
        env = {key: value for key, value in os.environ.items() if key != "PYTHONDONTWRITEBYTECODE"}
        env["PYTHONPYCACHEPREFIX"] = cache

        def value() -> str:
            done = subprocess.run(
                [sys.executable, "-c", "import mod; print(mod.VALUE)"],
                cwd=self.work,
                env=env,
                capture_output=True,
                text=True,
            )
            return done.stdout.strip() or done.stderr

        self.assertEqual(value(), "1")
        cached = glob.glob(os.path.join(cache, "**", "mod.*.pyc"), recursive=True)
        self.assertTrue(cached, "캐시가 생겨야 뜻이 있는 테스트다")
        self.assertEqual(revert.run_with_base({path: b"VALUE = 0\n"}, value), "0", "고치기 전 내용으로 돈다")
        self.assertEqual(value(), "1", "돌려놓은 뒤에는 다시 고친 내용으로 돈다")

    def test_file_absent_now_and_absent_then_is_left_alone(self) -> None:
        self.place_three()
        before = self.snapshot()
        nowhere = os.path.join(self.work, "no-folder", "never.py")
        never = os.path.join(self.work, "never.py")
        swap = dict(self.swap)
        swap.update({never: None, nowhere: None})

        def action() -> str:
            self.assert_swapped()
            self.assertFalse(os.path.lexists(never))
            return "ran"

        self.assertEqual(revert.run_with_base(swap, action), "ran")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.snapshot(never, os.path.dirname(nowhere)), {never: None, os.path.dirname(nowhere): None})
        self.assert_nothing_kept()

    def test_relative_paths_are_put_back_even_if_the_action_changes_folder(self) -> None:
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.work)
        path = self.place("app.py", b"fixed = True\n")
        gone = os.path.join(self.work, "old.py")
        before = self.snapshot(path, gone)

        def action() -> bytes:
            seen = self.read("app.py") + self.read("old.py")
            os.chdir(self.elsewhere)
            return seen

        self.assertEqual(revert.run_with_base({"app.py": b"base\n", "old.py": b"old\n"}, action), b"base\nold\n")
        self.assertEqual(self.snapshot(path, gone), before)
        self.assertEqual(os.listdir(self.elsewhere), [], "옮겨 간 폴더에 파일을 만들지 않는다")
        self.assert_nothing_kept()

    def test_folder_of_a_file_that_was_made_for_a_while_stays(self) -> None:
        folder = os.path.join(self.work, "pkg")
        os.mkdir(folder)
        gone = os.path.join(folder, "old.py")
        self.assertEqual(revert.run_with_base({gone: b"old\n"}, lambda: self.read(gone)), b"old\n")
        self.assertEqual(self.snapshot(folder), {folder: ("folder", [])})


class RefusalTest(RevertCase):
    def refused(self, swap: dict, *others: str) -> str:
        """`ValueError`로 거부되고, 아무것도 바뀌지 않았고, `action`이 불리지 않았음을 확인한다."""
        paths = tuple(swap) + others
        before = self.snapshot(*paths)
        called: list = []
        with self.assertRaises(ValueError) as caught:
            revert.run_with_base(swap, lambda: called.append("called"))
        self.assertEqual(called, [], "거부했으면 action을 부르지 않는다")
        self.assertEqual(self.snapshot(*paths), before, "거부했으면 아무것도 건드리지 않는다")
        self.assert_nothing_kept()
        return str(caught.exception)

    def test_symlink_is_refused_and_nothing_is_touched(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        target = self.place("real.py", b"real\n")
        link = os.path.join(self.work, "link.py")
        os.symlink(target, link)
        for base in (b"base\n", None):
            with self.subTest(base=base):
                self.assertIn(link, self.refused({good: b"base\n", link: base}, target))
        # 반대: 링크가 가리키는 파일의 경로를 주면 받아들인다
        seen = revert.run_with_base({good: b"base\n", target: b"base\n"}, lambda: self.read(good) + self.read(link))
        self.assertEqual(seen, b"base\nbase\n")

    def test_file_with_another_hard_link_is_refused_and_nothing_is_touched(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        path = self.place("shared.py", b"shared\n")
        twin = os.path.join(self.elsewhere, "twin.py")
        os.link(path, twin)
        for base in (b"base\n", None):
            with self.subTest(base=base):
                self.assertIn(path, self.refused({good: b"base\n", path: base}, twin))
        # 반대: 이름이 하나뿐이면 받아들인다
        os.unlink(twin)
        self.assertEqual(revert.run_with_base({good: b"base\n", path: b"base\n"}, lambda: self.read(path)), b"base\n")

    def test_missing_folder_is_refused_and_not_made(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        folder = os.path.join(self.work, "gone")
        missing = os.path.join(folder, "old.py")
        self.assertIn(missing, self.refused({good: b"base\n", missing: b"old\n"}, folder))
        under_a_file = os.path.join(good, "old.py")
        self.assertIn(under_a_file, self.refused({good: b"base\n", under_a_file: b"old\n"}))
        # 반대: 폴더가 있으면 그 파일을 잠시 만든다
        os.mkdir(folder)
        self.assertEqual(revert.run_with_base({good: b"base\n", missing: b"old\n"}, lambda: self.read(missing)), b"old\n")
        self.assertEqual(self.snapshot(folder), {folder: ("folder", [])})

    def test_what_is_not_a_plain_file_is_refused(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        folder = os.path.join(self.work, "pkg")
        os.mkdir(folder)
        pipe = os.path.join(self.work, "pipe")
        os.mkfifo(pipe)
        for odd in (folder, pipe):
            for base in (b"base\n", None):
                with self.subTest(path=os.path.basename(odd), base=base):
                    self.assertIn(odd, self.refused({good: b"base\n", odd: base}))

    def test_same_file_given_twice_is_refused(self) -> None:
        path = self.place("app.py", b"fixed = True\n")
        os.mkdir(os.path.join(self.work, "pkg"))
        new = os.path.join(self.work, "old.py")
        pairs = (
            (path, os.path.join(self.work, os.curdir, "app.py")),
            (path, os.path.join(self.work, "pkg", os.pardir, "app.py")),
            (new, os.path.join(self.work, os.curdir, "old.py")),
            (new, os.path.join(self.work, "pkg", os.pardir, "old.py")),
        )
        for first, second in pairs:
            with self.subTest(second=second):
                self.assertIn(second, self.refused({first: b"one\n", second: b"two\n"}, path, new))
        # 반대: 서로 다른 파일이면 받아들인다
        seen = revert.run_with_base({path: b"one\n", new: b"two\n"}, lambda: self.read(path) + self.read(new))
        self.assertEqual(seen, b"one\ntwo\n")

    def test_link_to_a_folder_anywhere_in_the_path_is_refused_and_nothing_is_touched(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        outside = os.path.join(self.elsewhere, "outside")
        os.makedirs(os.path.join(outside, "deep"))
        target = os.path.join(outside, "file.txt")
        deeper = os.path.join(outside, "deep", "file.txt")
        for path in (target, deeper):
            self.write(path, b"OUTSIDE\n")
        linked = os.path.join(self.work, "linked")
        os.symlink(outside, linked)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.top)
        through_the_link = (
            os.path.join("work", "linked", "file.txt"),
            os.path.join(linked, "file.txt"),
            os.path.join(linked, "deep", "file.txt"),
            os.path.join(linked, "deep", os.pardir, "file.txt"),
            os.path.join(linked, "new.txt"),
        )
        for path in through_the_link:
            for base in (b"BASE\n", None):
                with self.subTest(path=path, base=base):
                    # 바꿀 파일이 그것 하나뿐이어도(링크가 곧 바꿀 파일들의 공통 폴더여도), 다른 파일과 같이 주어도 거부한다
                    self.assertIn(path, self.refused({path: base}, target, deeper))
                    self.assertIn(path, self.refused({good: b"base\n", path: base}, target, deeper))
        self.assertEqual(sorted(os.listdir(outside)), ["deep", "file.txt"])
        # 반대: 링크를 거치지 않는 실제 경로를 주면 받아들인다
        seen = revert.run_with_base({target: b"BASE\n"}, lambda: self.read(os.path.join(linked, "file.txt")))
        self.assertEqual(seen, b"BASE\n")
        self.assertEqual(self.read(target), b"OUTSIDE\n")

    @unittest.skipIf(os.geteuid() == 0, "관리자로 돌 때는 시스템 링크도 따라가지 않는다")
    def test_path_through_a_link_only_the_administrator_can_make_is_accepted(self) -> None:
        if self.top_as_given == self.top:
            self.skipTest("이 시스템의 임시 폴더 경로에는 링크가 없다")
        path = self.place("app.py", b"fixed = True\n")
        gone = os.path.join(self.work, "old.py")
        before = self.snapshot(path, gone)
        as_given = os.path.join(self.top_as_given, "work", "app.py")
        gone_as_given = os.path.join(self.top_as_given, "work", "old.py")
        seen = revert.run_with_base(
            {as_given: b"base\n", gone_as_given: b"old\n"}, lambda: self.read(path) + self.read(gone)
        )
        self.assertEqual(seen, b"base\nold\n")
        self.assertEqual(self.snapshot(path, gone), before)
        self.assert_nothing_kept()
        # 링크를 풀어 실제 파일로 알아본다: 두 경로가 같은 파일이면 거부하고, 실제 경로로 도는 실행과도 겹치지 않는다
        self.assertIn(as_given, self.refused({path: b"one\n", as_given: b"two\n"}))
        with self.assertRaises(ValueError):
            revert.run_with_base({path: b"one\n"}, lambda: revert.run_with_base({as_given: b"two\n"}, lambda: None))
        self.assertEqual(self.snapshot(path, gone), before)
        self.assert_nothing_kept()

    def test_content_that_is_not_bytes_is_refused(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        path = self.place("text.py", b"text\n")
        swap: Any = {good: b"base\n", path: "base\n"}
        self.assertIn(path, self.refused(swap))

    @unittest.skipIf(os.geteuid() == 0, "관리자는 권한과 관계없이 쓴다")
    def test_file_or_folder_that_cannot_be_written_is_refused(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        read_only = self.place("read-only.py", b"read only\n", mode=0o444)
        self.assertIn(read_only, self.refused({good: b"base\n", read_only: b"base\n"}))
        sealed = os.path.join(self.work, "sealed")
        os.mkdir(sealed)
        inside = self.place(os.path.join("sealed", "inside.py"), b"inside\n")
        new = os.path.join(sealed, "old.py")
        os.chmod(sealed, 0o555)
        self.addCleanup(os.chmod, sealed, 0o755)
        self.assertIn(inside, self.refused({good: b"base\n", inside: None}))
        self.assertIn(new, self.refused({good: b"base\n", new: b"old\n"}, sealed))
        # 반대: 치우는 것은 폴더에 쓰는 일이라, 폴더에 쓸 수 있으면 읽기 전용 파일도 치웠다가 돌려놓는다
        before = self.snapshot(read_only)
        self.assertFalse(revert.run_with_base({read_only: None}, lambda: os.path.lexists(read_only)))
        self.assertEqual(self.snapshot(read_only), before)

    @unittest.skipIf(os.geteuid() == 0, "관리자는 권한과 관계없이 읽는다")
    def test_file_that_cannot_be_read_is_refused(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        hidden = self.place("hidden.py", b"hidden\n", mode=0o200)
        before = stat.S_IMODE(os.lstat(hidden).st_mode), os.lstat(hidden).st_mtime_ns
        called: list = []
        with self.assertRaises(ValueError) as caught:
            revert.run_with_base({good: b"base\n", hidden: b"base\n"}, lambda: called.append("called"))
        self.assertIn(hidden, str(caught.exception))
        self.assertEqual(called, [])
        self.assertEqual(self.read(good), b"fixed = True\n")
        self.assertEqual((stat.S_IMODE(os.lstat(hidden).st_mode), os.lstat(hidden).st_mtime_ns), before)
        self.assert_nothing_kept()

    def test_every_refused_file_is_named_at_once(self) -> None:
        good = self.place("app.py", b"fixed = True\n")
        link = os.path.join(self.work, "link.py")
        os.symlink(good, link)
        missing = os.path.join(self.work, "gone", "old.py")
        message = self.refused({link: b"base\n", good: b"base\n", missing: b"old\n"})
        self.assertIn(link, message)
        self.assertIn(missing, message)

    def test_folder_is_free_again_after_a_refusal(self) -> None:
        self.place_three()
        link = os.path.join(self.work, "link.py")
        os.symlink(self.changed, link)
        for _ in range(2):
            self.assertIn(link, self.refused({link: b"base\n"}), "잠금이 남았으면 두 번째는 다른 이유로 거부된다")
        before = self.snapshot()
        self.assertEqual(revert.run_with_base(self.swap, lambda: "ran"), "ran")
        self.assertEqual(self.snapshot(), before)


class LockTest(RevertCase):
    def test_second_run_in_the_same_folder_is_refused_while_the_first_is_running(self) -> None:
        self.place_three()
        before = self.snapshot()
        other = self.place("other.py", b"other\n")
        other_before = self.snapshot(other)
        first = self.spawn(self.swap)
        self.wait_until_started(first)
        self.assert_swapped()
        during = self.snapshot()
        held = sorted(os.listdir(self.kept))

        second = self.spawn({other: b"base\n"}, tag="second")
        out, err = second.communicate(timeout=30)
        self.assertEqual(second.returncode, 3, err.decode("utf-8", "replace"))
        self.assertEqual(out.strip(), b"refused")
        self.assertFalse(os.path.exists(self.flag("second", "started")), "뒤에 온 실행은 action을 부르지 않는다")
        self.assertEqual(self.snapshot(other), other_before, "뒤에 온 실행은 파일을 건드리지 않는다")
        self.assertEqual(self.snapshot(), during, "앞선 실행이 바꿔 둔 것도 그대로다")
        self.assertEqual(sorted(os.listdir(self.kept)), held, "보관 폴더도 만들지 않는다")

        # 잠금은 현재 폴더가 아니라 파일이 든 폴더에 걸린다: 다른 폴더에서 시작해도 거부한다
        third = self.spawn({other: b"base\n"}, tag="third", cwd=self.elsewhere)
        out, err = third.communicate(timeout=30)
        self.assertEqual(third.returncode, 3, err.decode("utf-8", "replace"))
        self.assertFalse(os.path.exists(self.flag("third", "started")))
        self.assertEqual(self.snapshot(other), other_before)
        self.assertEqual(self.snapshot(), during)
        self.assertEqual(sorted(os.listdir(self.kept)), held)

        self.release()
        out, err = first.communicate(timeout=30)
        self.assertEqual(first.returncode, 0, err.decode("utf-8", "replace"))
        self.assertEqual(out.strip(), b"finished")
        self.assertEqual(self.snapshot(), before)
        self.assert_nothing_kept()

        # 앞선 실행이 끝나면 같은 폴더에서 다시 돌 수 있다
        self.release("again")
        again = self.spawn({other: b"base\n"}, tag="again")
        out, err = again.communicate(timeout=30)
        self.assertEqual(again.returncode, 0, err.decode("utf-8", "replace"))
        self.assertEqual(self.snapshot(other), other_before)
        self.assert_nothing_kept()

    def test_run_sharing_a_file_is_refused_wherever_it_is_started_from(self) -> None:
        target = self.place("target.txt", b"ORIGINAL\n")
        before = self.snapshot(target)
        here, there, other_tmp = (os.path.join(self.elsewhere, name) for name in ("a", "b", "tmp"))
        for folder in (here, there, other_tmp):
            os.mkdir(folder)
        first = self.spawn({target: b"BASE-A\n"}, cwd=here)
        self.wait_until_started(first)
        during = self.snapshot(target)
        self.assertEqual(during[target][0], b"BASE-A\n")

        # 현재 폴더도, 임시 폴더도, 경로를 적은 모양도 앞선 실행과 다르다
        same_file = os.path.join(os.pardir, os.pardir, "work", "target.txt")
        second = self.spawn({same_file: b"BASE-B\n"}, tag="second", cwd=there, tmp=other_tmp)
        out, err = second.communicate(timeout=30)
        self.assertEqual(second.returncode, 3, err.decode("utf-8", "replace"))
        self.assertEqual(out.strip(), b"refused")
        self.assertFalse(os.path.exists(self.flag("second", "started")), "뒤에 온 실행은 action을 부르지 않는다")
        self.assertEqual(self.snapshot(target), during, "뒤에 온 실행은 파일을 건드리지 않는다")
        self.assertEqual(os.listdir(other_tmp), [], "보관 폴더도 만들지 않는다")

        self.release()
        out, err = first.communicate(timeout=30)
        self.assertEqual(first.returncode, 0, err.decode("utf-8", "replace"))
        self.assertEqual(self.snapshot(target), before, "앞선 실행이 끝나면 원래 내용 그대로다")
        self.assert_nothing_kept()

        # 앞선 실행이 끝나면 거부되던 실행도 돈다
        self.release("again")
        again = self.spawn({same_file: b"BASE-B\n"}, tag="again", cwd=there, tmp=other_tmp)
        out, err = again.communicate(timeout=30)
        self.assertEqual(again.returncode, 0, err.decode("utf-8", "replace"))
        self.assertEqual(self.snapshot(target), before)
        self.assertEqual(os.listdir(other_tmp), [])

    def test_runs_on_files_in_different_folders_run_at_the_same_time(self) -> None:
        one, two, three = (os.path.join(self.work, name) for name in ("one", "two", "three"))
        for project in (one, two, three):
            os.mkdir(project)
        in_one = self.place(os.path.join("one", "app.py"), b"fixed one\n")
        in_two = self.place(os.path.join("two", "app.py"), b"fixed two\n")
        in_three = self.place(os.path.join("three", "app.py"), b"fixed three\n")
        before = self.snapshot(in_one, in_two, in_three)
        # 프로젝트 폴더마다 하나씩. 셋째는 첫째와 같은 현재 폴더에서 시작한다
        runs = {
            "first": self.spawn({"app.py": b"base one\n"}, cwd=one),
            "second": self.spawn({in_two: b"base two\n"}, tag="second", cwd=two),
            "third": self.spawn({in_three: b"base three\n"}, tag="third", cwd=one),
        }
        for tag, run in runs.items():
            self.wait_until_started(run, tag=tag)
        self.assertEqual(
            self.read(in_one) + self.read(in_two) + self.read(in_three),
            b"base one\nbase two\nbase three\n",
            "셋 다 바꿔 둔 채로 돌고 있다",
        )
        for tag, run in runs.items():
            self.release(tag)
            out, err = run.communicate(timeout=30)
            self.assertEqual(run.returncode, 0, err.decode("utf-8", "replace"))
            self.assertEqual(out.strip(), b"finished")
        self.assertEqual(self.snapshot(in_one, in_two, in_three), before)
        self.assert_nothing_kept()

    def test_refused_run_lets_go_of_the_folders_it_had_already_taken(self) -> None:
        # 실제 경로 순으로 잡는다: `a`를 잡은 뒤 `b`에서 막힌다
        for name in ("a", "b"):
            os.mkdir(os.path.join(self.work, name))
        in_a = self.place(os.path.join("a", "app.py"), b"fixed a\n")
        in_b = self.place(os.path.join("b", "app.py"), b"fixed b\n")
        before = self.snapshot(in_a, in_b)

        def action() -> bytes:
            with self.assertRaises(ValueError):
                revert.run_with_base({in_a: b"base\n", in_b: b"base\n"}, lambda: self.fail("잠긴 폴더가 있는데 돌았다"))
            self.assertEqual(self.snapshot(in_a), {in_a: before[in_a]}, "거부된 실행은 잡았던 폴더의 파일도 건드리지 않는다")
            # `a`를 놓지 않았으면 여기서 거부된다
            return revert.run_with_base({in_a: b"base a\n"}, lambda: self.read(in_a) + self.read(in_b))

        self.assertEqual(revert.run_with_base({in_b: b"base b\n"}, action), b"base a\nbase b\n")
        self.assertEqual(self.snapshot(in_a, in_b), before)
        self.assert_nothing_kept()

    def test_killed_run_leaves_the_originals_where_a_person_can_find_them(self) -> None:
        self.place_three()
        first = self.spawn(self.swap)
        self.wait_until_started(first)
        first.kill()
        first.communicate(timeout=30)
        # 돌려놓을 틈 없이 죽었다. 남은 것은 보관 폴더뿐이다
        self.assert_swapped()
        (kept_dir,) = self.kept_dirs()
        self.assertEqual(
            self.kept_originals(kept_dir),
            {self.changed: b"fixed = True\n", self.added: b"new helper\n", self.deleted: None},
        )
        # 죽은 실행의 잠금은 남지 않는다
        other = self.place("other.py", b"other\n")
        other_before = self.snapshot(other)
        self.release("next")
        following = self.spawn({other: b"base\n"}, tag="next")
        _, err = following.communicate(timeout=30)
        self.assertEqual(following.returncode, 0, err.decode("utf-8", "replace"))
        self.assertEqual(self.snapshot(other), other_before)
        self.assertEqual(self.kept_dirs(), [kept_dir], "남의 보관 폴더는 건드리지 않는다")


class ChangedWhileRunningTest(RevertCase):
    def setUp(self) -> None:
        super().setUp()
        self.place_three()
        self.before = self.snapshot()

    def revert_error(self, action: Callable[[], Any], swap: Optional[dict] = None) -> revert.RevertError:
        with self.assertRaises(revert.RevertError) as caught:
            revert.run_with_base(self.swap if swap is None else swap, action)
        error = caught.exception
        self.assertIsInstance(error, OSError)
        self.assertEqual(os.path.dirname(error.kept_dir), self.kept)
        self.assertTrue(os.path.isdir(error.kept_dir), "보관 폴더를 지우지 않는다")
        self.assertIn(error.kept_dir, str(error))
        self.assertEqual(
            self.kept_originals(error.kept_dir),
            {self.changed: b"fixed = True\n", self.added: b"new helper\n", self.deleted: None},
        )
        return error

    def test_content_changed_while_running_is_kept_and_the_original_comes_back(self) -> None:
        error = self.revert_error(lambda: self.write(self.changed, b"edited by someone\n"))
        self.assertEqual(self.snapshot(), self.before)
        (aside,) = self.kept_changes(error.kept_dir)
        self.assertEqual(self.read(aside), b"edited by someone\n")
        self.assertIn(self.changed, str(error))
        self.assertIn(aside, str(error))
        self.assertNotIn(self.added, str(error), "건드리지 않은 파일은 말하지 않는다")

    def test_file_made_again_where_one_was_put_away_is_kept(self) -> None:
        error = self.revert_error(lambda: self.write(self.added, b"made again\n"))
        self.assertEqual(self.snapshot(), self.before)
        (aside,) = self.kept_changes(error.kept_dir)
        self.assertEqual(self.read(aside), b"made again\n")
        self.assertIn(self.added, str(error))

    def test_change_to_the_file_made_for_a_while_is_kept(self) -> None:
        error = self.revert_error(lambda: self.write(self.deleted, b"old code, edited\n"))
        self.assertEqual(self.snapshot(), self.before)
        (aside,) = self.kept_changes(error.kept_dir)
        self.assertEqual(self.read(aside), b"old code, edited\n")
        self.assertIn(self.deleted, str(error))

    def test_every_changed_file_is_kept_apart(self) -> None:
        def action() -> None:
            self.write(self.changed, b"one\n")
            self.write(self.deleted, b"two\n")

        error = self.revert_error(action)
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual([self.read(aside) for aside in self.kept_changes(error.kept_dir)], [b"one\n", b"two\n"])

    def test_file_removed_while_running_is_put_back(self) -> None:
        error = self.revert_error(lambda: os.unlink(self.changed))
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.kept_changes(error.kept_dir), [], "보관할 내용이 없다")
        self.assertIn(self.changed, str(error))

    def test_file_already_put_back_by_someone_is_still_reported(self) -> None:
        # 도는 동안 원래 내용으로 돌아가 있었으면 action이 본 것이 고치기 전 내용인지 알 수 없다
        error = self.revert_error(lambda: self.write(self.changed, b"fixed = True\n"))
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.kept_changes(error.kept_dir), [])
        self.assertIn(self.changed, str(error))

    def test_path_swapped_for_a_link_is_put_back_as_a_plain_file(self) -> None:
        target = self.place("target.py", b"target\n")
        target_before = self.snapshot(target)

        def action() -> None:
            os.unlink(self.changed)
            os.symlink(target, self.changed)

        error = self.revert_error(action)
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.snapshot(target), target_before, "링크가 가리키던 파일에는 쓰지 않는다")
        self.assertIn(self.changed, str(error))

    def test_file_is_put_back_even_if_its_folder_was_removed(self) -> None:
        folder = os.path.join(self.work, "pkg")
        os.mkdir(folder)
        inside = self.place(os.path.join("pkg", "mod.py"), b"fixed mod\n", mode=0o640)
        inside_before = self.snapshot(inside)
        swap = dict(self.swap)
        swap[inside] = b"base mod\n"
        with self.assertRaises(revert.RevertError) as caught:
            revert.run_with_base(swap, lambda: shutil.rmtree(folder))
        self.assertIn(inside, str(caught.exception))
        self.assertEqual(self.snapshot(inside), inside_before)
        self.assertEqual(self.snapshot(), self.before)

    def place_in_a_folder_with_a_stranger_elsewhere(self) -> tuple:
        """바꿀 파일이 든 폴더와, 다른 곳에 있는 같은 이름의 남의 파일."""
        folder = os.path.join(self.work, "pkg")
        os.mkdir(folder)
        inside = self.place(os.path.join("pkg", "mod.py"), b"fixed mod\n", mode=0o640)
        outside = os.path.join(self.elsewhere, "outside")
        os.mkdir(outside)
        stranger = os.path.join(outside, "mod.py")
        self.write(stranger, b"OUTSIDE\n")
        return folder, inside, outside, stranger

    def test_original_is_not_written_through_a_link_put_where_the_folder_was(self) -> None:
        folder, inside, outside, stranger = self.place_in_a_folder_with_a_stranger_elsewhere()
        stranger_before = self.snapshot(stranger)

        def action() -> None:
            shutil.rmtree(folder)
            os.symlink(outside, folder)

        with self.assertRaises(revert.RevertError) as caught:
            revert.run_with_base({inside: b"base mod\n"}, action)
        error = caught.exception
        self.assertEqual(self.snapshot(stranger), stranger_before, "링크가 가리키는 폴더의 파일에는 쓰지 않는다")
        self.assertEqual(os.listdir(outside), ["mod.py"])
        self.assertEqual(self.snapshot(folder), {folder: ("link", outside)})
        self.assertIn(inside, str(error))
        self.assertNotIn("돌려놓았다", str(error), "돌려놓지 못한 파일을 돌려놓았다고 하지 않는다")
        self.assertEqual(self.kept_originals(error.kept_dir), {inside: b"fixed mod\n"}, "원본은 보관 폴더에 있다")

    def test_folder_moved_away_for_a_link_gets_the_original_back_where_it_went(self) -> None:
        folder, inside, outside, stranger = self.place_in_a_folder_with_a_stranger_elsewhere()
        inside_before = self.snapshot(inside)
        stranger_before = self.snapshot(stranger)
        moved = os.path.join(self.work, "pkg-moved")

        def action() -> bytes:
            seen = self.read(inside)
            os.rename(folder, moved)
            os.symlink(outside, folder)
            return seen

        with self.assertRaises(revert.RevertError) as caught:
            revert.run_with_base({inside: b"base mod\n"}, action)
        self.assertEqual(self.snapshot(stranger), stranger_before, "링크가 가리키는 폴더의 파일에는 쓰지 않는다")
        went = os.path.join(moved, "mod.py")
        self.assertEqual(self.snapshot(went)[went], inside_before[inside], "우리가 바꾼 바로 그 파일을 돌려놓는다")
        self.assertIn(inside, str(caught.exception))
        self.assertIn("링크로 바뀌어", str(caught.exception), "처음의 경로가 더는 그 폴더가 아니라고 알린다")

    def test_only_mode_or_time_changed_is_put_back_quietly(self) -> None:
        def action() -> str:
            # 쓰기 권한까지 빠져도 돌려놓는다
            os.chmod(self.changed, 0o400)
            os.utime(self.changed, ns=(OLD_NS, OLD_NS))
            os.chmod(self.deleted, 0o400)
            return "ran"

        self.assertEqual(revert.run_with_base(self.swap, action), "ran")
        self.assertEqual(self.snapshot(), self.before)
        self.assert_nothing_kept()

    def test_revert_error_comes_first_when_the_action_also_raised(self) -> None:
        boom = RuntimeError("boom")

        def action() -> None:
            self.write(self.changed, b"edited by someone\n")
            raise boom

        error = self.revert_error(action)
        self.assertIs(error.__context__, boom, "action의 예외는 묻히지 않고 딸려 온다")
        self.assertEqual(self.snapshot(), self.before)


class CannotPutBackTest(RevertCase):
    def setUp(self) -> None:
        super().setUp()
        self.place_three()
        self.before = self.snapshot()

    def test_raises_with_the_kept_folder_and_still_puts_the_other_files_back(self) -> None:
        def action() -> None:
            # 지울 수 없는 것(비어 있지 않은 폴더)이 그 자리를 차지했다
            os.unlink(self.changed)
            os.mkdir(self.changed)
            self.write(os.path.join(self.changed, "inside"), b"")

        with self.assertRaises(revert.RevertError) as caught:
            revert.run_with_base(self.swap, action)
        error = caught.exception
        self.assertIn(self.changed, str(error))
        self.assertIn(error.kept_dir, str(error))
        self.assertNotIn("돌려놓았다", str(error), "돌려놓지 못한 파일을 돌려놓았다고 하지 않는다")
        self.assertEqual(self.kept_originals(error.kept_dir)[self.changed], b"fixed = True\n", "원본은 보관 폴더에 있다")
        self.assertEqual(self.snapshot(self.changed), {self.changed: ("folder", ["inside"])})
        self.assertEqual(
            self.snapshot(self.added, self.deleted),
            {path: self.before[path] for path in (self.added, self.deleted)},
            "하나가 안 되어도 나머지는 돌려놓는다",
        )

    def test_raises_when_the_bytes_read_back_are_not_the_original(self) -> None:
        # 썼다고 했는데 실제로는 쓰이지 않은 경우
        with mock.patch.object(revert, "_write_plain"):
            with self.assertRaises(revert.RevertError) as caught:
                revert.run_with_base(self.swap, lambda: "ran")
        error = caught.exception
        self.assertIn(self.changed, str(error))
        self.assertIn(self.added, str(error))
        self.assertNotIn(self.deleted, str(error), "잠시 만든 파일은 지워졌다")
        self.assertEqual(self.kept_originals(error.kept_dir)[self.changed], b"fixed = True\n")
        self.assertEqual(self.kept_originals(error.kept_dir)[self.added], b"new helper\n")
        self.assertIsNone(self.snapshot(self.deleted)[self.deleted])

    def test_raises_when_a_file_made_for_a_while_is_still_there(self) -> None:
        # 지웠다고 했는데 실제로는 지워지지 않은 경우
        with mock.patch.object(revert, "_remove"):
            with self.assertRaises(revert.RevertError) as caught:
                revert.run_with_base(self.swap, lambda: "ran")
        self.assertIn(self.deleted, str(caught.exception))
        self.assertNotIn(self.changed, str(caught.exception))
        self.assertTrue(os.path.isdir(caught.exception.kept_dir))
        self.assertEqual(
            self.snapshot(self.changed, self.added), {path: self.before[path] for path in (self.changed, self.added)}
        )

    def test_changed_content_that_cannot_be_kept_is_not_overwritten(self) -> None:
        real = revert._write_new

        def no_room_for_changes(path: str, data: bytes) -> None:
            if os.path.basename(path).startswith("changed-"):
                raise OSError(errno.ENOSPC, "꽉 찼다")
            real(path, data)

        with mock.patch.object(revert, "_write_new", side_effect=no_room_for_changes):
            with self.assertRaises(revert.RevertError) as caught:
                revert.run_with_base(self.swap, lambda: self.write(self.changed, b"edited by someone\n"))
        self.assertIn(self.changed, str(caught.exception))
        self.assertEqual(self.read(self.changed), b"edited by someone\n", "보관하지 못한 남의 내용을 덮어쓰지 않는다")
        self.assertEqual(self.kept_originals(caught.exception.kept_dir)[self.changed], b"fixed = True\n")
        self.assertEqual(
            self.snapshot(self.added, self.deleted), {path: self.before[path] for path in (self.added, self.deleted)}
        )


class FailedStartTest(RevertCase):
    def setUp(self) -> None:
        super().setUp()
        self.place_three()
        self.before = self.snapshot()
        self.called: list = []

    def run_expecting(self, expected: type) -> BaseException:
        with self.assertRaises(expected) as caught:
            revert.run_with_base(self.swap, lambda: self.called.append("called"))
        self.assertNotIsInstance(caught.exception, revert.RevertError)
        self.assertEqual(self.called, [], "다 바꾸지 못했으면 action을 부르지 않는다")
        self.assert_nothing_kept()
        return caught.exception

    def test_nothing_is_touched_when_the_originals_cannot_be_kept(self) -> None:
        with mock.patch.object(tempfile, "mkdtemp", side_effect=OSError(errno.ENOSPC, "꽉 찼다")):
            self.run_expecting(OSError)
        self.assertEqual(self.snapshot(), self.before)

        real = revert._write_new
        writes: list = []

        def second_fails(path: str, data: bytes) -> None:
            writes.append(path)
            if len(writes) == 2:
                raise OSError(errno.ENOSPC, "꽉 찼다")
            real(path, data)

        with mock.patch.object(revert, "_write_new", side_effect=second_fails):
            self.run_expecting(OSError)
        self.assertEqual(len(writes), 2)
        self.assertEqual(self.snapshot(), self.before)

    def test_files_already_swapped_come_back_when_a_later_one_fails(self) -> None:
        real = revert._place
        states: list = []

        def second_fails(entry: Any) -> None:
            real(entry)
            states.append(self.snapshot())
            if len(states) == 2:
                raise OSError(errno.EIO, "쓰다가 막혔다")

        with mock.patch.object(revert, "_place", side_effect=second_fails):
            self.run_expecting(OSError)
        self.assertEqual(len(states), 2)
        self.assertEqual(states[1][self.changed][0], b"fixed = False\n")
        self.assertIsNone(states[1][self.added])
        self.assertEqual(self.snapshot(), self.before)

    def test_file_made_by_someone_after_the_check_is_not_taken_for_ours(self) -> None:
        real = revert._keep_originals

        def someone_makes_the_file(entries: list) -> str:
            kept_dir = real(entries)
            self.write(self.deleted, b"made by someone else\n")
            return kept_dir

        with mock.patch.object(revert, "_keep_originals", side_effect=someone_makes_the_file):
            self.run_expecting(FileExistsError)
        self.assertEqual(self.read(self.deleted), b"made by someone else\n", "우리가 만들지 않은 파일은 지우지 않는다")
        self.assertEqual(
            self.snapshot(self.changed, self.added), {path: self.before[path] for path in (self.changed, self.added)}
        )

    @unittest.skipIf(os.geteuid() == 0, "관리자는 권한과 관계없이 쓴다")
    def test_file_that_could_not_be_swapped_is_put_back_as_it_was(self) -> None:
        real = revert._keep_originals

        def someone_seals_the_file(entries: list) -> str:
            kept_dir = real(entries)
            os.chmod(self.changed, 0o444)
            return kept_dir

        with mock.patch.object(revert, "_keep_originals", side_effect=someone_seals_the_file):
            self.run_expecting(PermissionError)
        self.assertEqual(self.snapshot(), self.before)


class SignalTest(RevertCase):
    def setUp(self) -> None:
        super().setUp()
        self.place_three()
        self.before = self.snapshot()
        # 테스트를 띄운 쪽의 처리기와 관계없이 같은 자리에서 시작한다
        self.got: list = []
        for signum in (signal.SIGTERM, signal.SIGHUP):
            self.addCleanup(signal.signal, signum, signal.signal(signum, self.note_signal))
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        self.mine = self.handlers()

    def note_signal(self, signum: int, frame: Any) -> None:
        self.got.append(signum)

    @staticmethod
    def handlers() -> list:
        return [signal.getsignal(signum) for signum in STOP_SIGNALS]

    def test_signal_puts_everything_back_before_the_process_ends(self) -> None:
        for signum in STOP_SIGNALS:
            with self.subTest(signal=signum.name):
                process = self.spawn(self.swap, tag=signum.name)
                self.wait_until_started(process, tag=signum.name)
                self.assert_swapped()
                process.send_signal(signum)
                _, err = process.communicate(timeout=30)
                self.assertEqual(process.returncode, -signum, err.decode("utf-8", "replace"))
                self.assertEqual(self.snapshot(), self.before)
                self.assert_nothing_kept()

    def test_previous_handlers_are_put_back_and_get_the_signal(self) -> None:
        during = revert.run_with_base(self.swap, self.handlers)
        for ours, theirs in zip(during, self.mine):
            self.assertIsNot(ours, theirs, "도는 동안에는 되돌리기를 지키는 처리기가 걸려 있다")
        self.assertEqual(self.handlers(), self.mine)
        self.assertEqual(self.got, [])

        after_signal: list = []

        def action() -> None:
            self.assert_swapped()
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(30)
            after_signal.append("신호를 받고도 action이 계속 돌았다")

        started = time.monotonic()
        with self.assertRaises(SystemExit) as caught:
            revert.run_with_base(self.swap, action)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)
        self.assertEqual(after_signal, [])
        self.assertEqual(self.got, [signal.SIGTERM], "돌려놓은 뒤에 이전 처리기가 신호를 받는다")
        self.assertEqual(self.handlers(), self.mine)
        self.assertEqual(self.snapshot(), self.before)
        self.assert_nothing_kept()

    def test_interrupt_while_the_action_runs_ends_as_keyboard_interrupt(self) -> None:
        def action() -> None:
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(30)

        with self.assertRaises(KeyboardInterrupt):
            revert.run_with_base(self.swap, action)
        self.assertEqual(self.handlers(), self.mine)
        self.assertEqual(self.snapshot(), self.before)
        self.assert_nothing_kept()

    def test_signal_that_arrives_while_putting_back_waits_for_all_files(self) -> None:
        real = revert._restore
        seen: list = []

        def interrupted(entry: Any, aside: str, changed: list) -> None:
            seen.append(self.snapshot())
            if len(seen) == 1:
                # 첫 파일을 돌려놓으려는 순간에 Ctrl-C가 온다
                os.kill(os.getpid(), signal.SIGINT)
                time.sleep(0.05)
            real(entry, aside, changed)

        with mock.patch.object(revert, "_restore", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                revert.run_with_base(self.swap, lambda: "ran")
        self.assertEqual(len(seen), 3, "신호가 와도 세 파일을 모두 돌려놓는다")
        self.assertEqual(seen[0][self.changed][0], b"fixed = False\n")
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.handlers(), self.mine)
        self.assert_nothing_kept()

    def test_signal_that_arrives_just_as_the_action_ends_still_puts_everything_back(self) -> None:
        real = revert._StopSignals.disarm

        def late_signal(stop: Any) -> None:
            # action이 끝나고, 신호를 예외로 바꾸는 것을 끄기 직전
            if stop.received is None:
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(0.05)
            real(stop)

        with mock.patch.object(revert._StopSignals, "disarm", late_signal):
            with self.assertRaises(SystemExit) as caught:
                revert.run_with_base(self.swap, lambda: "ran")
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)
        self.assertEqual(self.got, [signal.SIGTERM])
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.handlers(), self.mine)
        self.assert_nothing_kept()

    def test_signal_that_arrives_while_swapping_skips_the_action(self) -> None:
        real = revert._place
        placed: list = []
        called: list = []

        def interrupted(entry: Any) -> None:
            if not placed:
                os.kill(os.getpid(), signal.SIGHUP)
                time.sleep(0.05)
            real(entry)
            placed.append(entry.path)

        with mock.patch.object(revert, "_place", side_effect=interrupted):
            with self.assertRaises(SystemExit) as caught:
                revert.run_with_base(self.swap, lambda: called.append("called"))
        self.assertEqual(caught.exception.code, 128 + signal.SIGHUP)
        self.assertEqual(len(placed), 3, "바꾸는 도중에는 멈추지 않는다")
        self.assertEqual(called, [], "신호를 받았으면 action을 시작하지 않는다")
        self.assertEqual(self.got, [signal.SIGHUP])
        self.assertEqual(self.snapshot(), self.before)
        self.assert_nothing_kept()

    def test_revert_error_is_told_even_when_a_signal_came(self) -> None:
        def action() -> None:
            self.write(self.changed, b"edited by someone\n")
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(30)

        with self.assertRaises(revert.RevertError) as caught:
            revert.run_with_base(self.swap, action)
        (aside,) = self.kept_changes(caught.exception.kept_dir)
        self.assertEqual(self.read(aside), b"edited by someone\n")
        self.assertEqual(self.handlers(), self.mine)
        self.assertEqual(self.snapshot(), self.before)

    def test_ignored_signal_stays_ignored(self) -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

        def action() -> Any:
            os.kill(os.getpid(), signal.SIGHUP)
            time.sleep(0.05)
            return signal.getsignal(signal.SIGHUP)

        self.assertEqual(revert.run_with_base(self.swap, action), signal.SIG_IGN)
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        self.assertEqual(self.snapshot(), self.before)
        self.assert_nothing_kept()

    def test_worker_thread_gets_no_handlers_and_still_puts_everything_back(self) -> None:
        box: dict = {}
        boom = RuntimeError("boom")

        def action() -> None:
            box["handlers"] = self.handlers()
            box["during"] = self.snapshot()
            raise boom

        def work() -> None:
            try:
                revert.run_with_base(self.swap, action)
            except RuntimeError as error:
                box["error"] = error

        worker = threading.Thread(target=work)
        worker.start()
        worker.join(60)
        self.assertFalse(worker.is_alive())
        self.assertIs(box["error"], boom)
        self.assertEqual(box["handlers"], self.mine, "주 스레드가 아니면 처리기를 바꾸지 않는다")
        self.assertEqual(box["during"][self.changed][0], b"fixed = False\n")
        self.assertEqual(self.snapshot(), self.before)
        self.assert_nothing_kept()


if __name__ == "__main__":
    unittest.main()
