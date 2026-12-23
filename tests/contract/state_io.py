"""Snapshot concurrency and preservation checks in isolated Git fixtures."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("forge_state_io", SOURCE / "lib/state_io.py")
state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(state)


class StateIO(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="forge-state-")
        self.root = Path(self.temp.name).resolve()
        self.parts = (".claude", "state")
        self.directory = self.root.joinpath(*self.parts)
        self.directory.mkdir(parents=True)
        self.snapshot = self.directory / "route.json"
        self.env = dict(os.environ, HOME=str(self.root), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("CLAUDE_PLUGIN_ROOT", None)
        subprocess.run(["git", "init", "-q", str(self.root)], env=self.env, check=True)

    def tearDown(self):
        self.temp.cleanup()

    def update(self, patch, **kwargs):
        return state.update_snapshot(self.root, self.parts, patch, **kwargs)

    def test_concurrent_cli_updates_preserve_every_writer(self):
        writers = []
        for index in range(24):
            process = subprocess.Popen(["/bin/bash", str(SOURCE / "bin/forge"), "emit-event"],
                                       cwd=self.root, env=self.env, stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            process.stdin.write(json.dumps({"writers": {str(index): index}}))
            process.stdin.close()
            writers.append(process)
        for process in writers:
            self.assertEqual(process.wait(timeout=15), 0, process.stderr.read())
            self.assertEqual(process.stdout.read(), "")
            process.stdout.close()
            process.stderr.close()
        self.assertEqual(json.loads(self.snapshot.read_text())["writers"], {str(i): i for i in range(24)})
        self.assertEqual(list(self.directory.glob("*.tmp")), [])

    def test_deep_merge_retains_null_and_replaces_lists(self):
        self.update({"nested": {"a": 1, "b": 2}, "items": [1, 2], "unknown": 5})
        result = self.update({"nested": {"a": 3}, "items": [4], "unknown": None})
        self.assertEqual(result["nested"], {"a": 3, "b": 2})
        self.assertEqual(result["items"], [4])
        self.assertIsNone(result["unknown"])
        self.assertEqual(result["schema_version"], "1")
        self.assertEqual(result["producer"], "bin/forge emit-event")

    # tc: TC-4
    def test_schema_version_is_always_one(self):
        self.snapshot.write_text('{"schema_version":"2","old":1}')
        self.assertEqual(self.update({"new": 1})["schema_version"], "1")
        before = self.snapshot.read_bytes()
        for version in ["2", 1, ""]:
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    self.update({"schema_version": version})
                self.assertEqual(self.snapshot.read_bytes(), before)

    def test_explicit_scopes_keep_gate_results_independent(self):
        a = (*self.parts, "runs", "run-a")
        b = (*self.parts, "runs", "run-b")
        state.update_snapshot(self.root, a, {"last_gate": {"status": "fail"}, "reflect_active": True})
        state.update_snapshot(self.root, b, {"last_gate": {"status": "pass"}, "reflect_active": False})
        self.assertEqual(json.loads(self.root.joinpath(*a, "route.json").read_text())["last_gate"]["status"], "fail")
        self.assertFalse(self.snapshot.exists())

    def test_corrupt_snapshot_is_preserved(self):
        for raw in [b"{partial", b"[]", b'{"bad":NaN}', b"x" * (state.MAX_BYTES + 1)]:
            self.snapshot.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.update({"new": 1})
            self.assertEqual(self.snapshot.read_bytes(), raw)

    def test_lock_timeout_is_bounded_and_preserves_snapshot(self):
        self.update({"old": 1})
        before = self.snapshot.read_bytes()
        with (self.directory / ".snapshot.lock").open("r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                self.update({"new": 2}, timeout=0.05)
            self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(before, self.snapshot.read_bytes())

    def test_symlink_and_hardlink_targets_are_preserved(self):
        outside = self.root / "outside"
        outside.write_text('{"outside":true}')
        for name in ["route.json", ".snapshot.lock"]:
            for kind in ["symbolic", "hard"]:
                with self.subTest(name=name, kind=kind):
                    target = self.directory / name
                    if target.exists():
                        target.unlink()
                    if kind == "symbolic":
                        target.symlink_to(outside)
                    else:
                        os.link(outside, target)
                    with self.assertRaises((OSError, ValueError)):
                        self.update({"new": 1})
                    self.assertEqual(outside.read_text(), '{"outside":true}')
                    target.unlink()

    def test_symlink_directory_and_nested_repository_are_rejected(self):
        outside = self.root / "outside-dir"
        outside.mkdir()
        (self.directory / "linked").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            state.update_snapshot(self.root, (*self.parts, "linked"), {"new": 1})
        self.assertEqual(list(outside.iterdir()), [])
        nested = self.directory / "nested"
        nested.mkdir()
        (nested / ".git").write_text("gitdir: elsewhere")
        with self.assertRaises(ValueError):
            state.update_snapshot(self.root, (*self.parts, "nested"), {"new": 1})
        self.assertFalse((nested / "route.json").exists())

    def test_invalid_input_does_not_create_state(self):
        for patch in [[], {"bad": float("nan")}, {"large": "x" * state.MAX_BYTES}]:
            with self.assertRaises(ValueError):
                self.update(patch)
        self.assertFalse(self.snapshot.exists())

    def test_cli_error_is_nonzero_and_silent_on_stdout(self):
        process = subprocess.run(["/bin/bash", str(SOURCE / "bin/forge"), "emit-event"],
                                 cwd=self.root, env=self.env, input="[]", capture_output=True, text=True, timeout=5)
        self.assertEqual(process.returncode, 1)
        self.assertEqual(process.stdout, "")
        self.assertIn("JSON object", process.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
