"""Isolated Git fixtures: never run cleanup or hooks against a real project."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parents[2]


class RuntimeSafety(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="forge-runtime-")
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "project with spaces"
        self.root.mkdir()
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", FORGE_OUTPUT="json")
        self.env.update(HOME=str(self.base / "home"), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="fixture", GIT_COMMITTER_NAME="fixture",
                        GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_COMMITTER_EMAIL="fixture@example.invalid")
        Path(self.env["HOME"]).mkdir()
        self.env["TMPDIR"] = str(self.base)
        self.git("init", "-q")
        self.git("config", "core.hooksPath", "/dev/null")
        self.write(".gitignore", "node_modules/\n.claude/\n.design-refs/\n")
        self.write("README", "fixture")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture baseline")

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], env=self.env, stderr=subprocess.PIPE)

    def write(self, name, content="fixture"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def tool(self, name, code=0, directory="", body=None):
        script = "#!/usr/bin/env python3\nimport json,os,sys,time\n"
        script += body if body is not None else "print('diagnostic')\nsys.exit(%d)\n" % code
        path = self.write(str(Path(directory) / "node_modules/.bin" / name), script)
        path.chmod(0o755)
        return path

    def setup_types(self, directory="", lint=0, tsc=0):
        prefix = directory + "/" if directory else ""
        self.write(prefix + "types.ts", "export type Value = string;\n")
        self.write(prefix + "eslint.config.js", "module.exports = [];\n")
        self.write(prefix + "tsconfig.json", "{}")
        self.git("add", prefix + "eslint.config.js", prefix + "tsconfig.json")
        self.git("commit", "-qm", "workspace configuration fixture")
        self.tool("eslint", lint, directory)
        self.tool("tsc", tsc, directory)

    def gate(self, *args):
        process = subprocess.run(["/bin/bash", str(SOURCE / "lib/quality-gate.sh"),
                                  "--project-root", str(self.root), *args],
                                 cwd=self.base, env=self.env, capture_output=True, text=True, timeout=15)
        result = json.loads(process.stdout)
        self.assertEqual(process.returncode, result["exit_code"], process.stderr)
        return result

    def hook(self, payload=None):
        process = subprocess.run(["/bin/bash", str(SOURCE / "hooks/quality-gate.sh")],
                                 input=json.dumps(payload or dict(cwd=str(self.root), session_id="fixture-session")),
                                 cwd=self.base, env=self.env, capture_output=True, text=True, timeout=35)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stdout, "")
        return [json.loads(line) for line in process.stderr.splitlines()]

    def events(self, result, kind):
        return [e for e in result["events"] if e["type"] == kind]

    def test_pass_requires_actual_checks_and_manual_does_not_write_state(self):
        self.setup_types()
        result = self.gate()
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["exit_code"], 0)
        self.assertFalse((self.root / ".claude/state").exists())

    def test_eslint_failure_configuration_and_unexpected_exit(self):
        self.setup_types()
        for code, status, reason, exit_code in [(1, "fail", "check-failed", 1), (2, "warn", "config-error", 2), (17, "warn", "config-error", 2)]:
            with self.subTest(code=code):
                self.tool("eslint", code)
                result = self.gate()
                self.assertEqual(result["status"], status)
                self.assertEqual(result["exit_code"], exit_code)
                self.assertEqual([e["reason"] for e in self.events(result, "eslint")], [reason])

    def test_missing_tool_and_config_do_not_pass(self):
        self.setup_types()
        (self.root / "node_modules/.bin/eslint").unlink()
        self.assertIn("tool-missing", [e["reason"] for e in self.gate()["events"]])
        (self.root / "eslint.config.js").unlink()
        result = self.gate()
        self.assertEqual(result["status"], "warn")
        self.assertIn("config-missing", [e["reason"] for e in result["events"]])

    def test_timeout_and_budget_do_not_pass(self):
        self.setup_types()
        self.tool("eslint", body="time.sleep(10)\n")
        before = time.monotonic()
        result = self.gate("--timeout", "0.1", "--budget", "0.1")
        self.assertLess(time.monotonic() - before, 3)
        self.assertEqual(result["status"], "warn")
        self.assertEqual([e["reason"] for e in result["events"]], ["timeout", "budget"])

    def test_timeout_kills_descendants(self):
        self.setup_types()
        marker = self.base / "escaped"
        self.tool("eslint", body="import subprocess\nsubprocess.Popen([sys.executable, '-c', "
                  + repr("import time; from pathlib import Path; time.sleep(0.5); Path(" + repr(str(marker)) + ").touch()")
                  + "])\ntime.sleep(10)\n")
        self.gate("--timeout", "0.1")
        time.sleep(0.6)
        self.assertFalse(marker.exists())

    def test_tsc_long_output_preserves_exit(self):
        self.setup_types()
        for code in (0, 1):
            self.tool("tsc", body="print('x\\n' * 10000)\nsys.exit(%d)\n" % code)
            result = self.gate()
            self.assertEqual(self.events(result, "tsc")[0]["exit_code"], code)
            self.assertEqual(result["exit_code"], code)

    def test_javascript_with_tsconfig_still_runs_typecheck(self):
        self.setup_types(tsc=1)
        (self.root / "types.ts").unlink()
        self.write("types.js")
        result = self.gate()
        self.assertEqual(result["status"], "fail")
        self.assertEqual(self.events(result, "tsc")[0]["exit_code"], 1)

    def test_untracked_deleted_and_special_paths(self):
        self.setup_types()
        names = ["types with spaces.ts", 'types\"quote.ts', "types\nnewline.ts", "-types.ts", "new.mjs"]
        for name in names:
            self.write(name)
        self.write("gone.ts")
        self.git("add", "gone.ts")
        self.git("commit", "-qm", "tracked deletion fixture")
        (self.root / "gone.ts").unlink()
        capture = self.base / "arguments.json"
        self.tool("eslint", body="from pathlib import Path\nPath(" + repr(str(capture)) + ").write_text(json.dumps(sys.argv[1:]))\n")
        result = self.gate()
        args = json.loads(capture.read_text())
        for name in names:
            self.assertIn(str(self.root / name), args)
        self.assertNotIn(str(self.root / "gone.ts"), args)
        self.assertIn("deleted-file", [e["reason"] for e in result["events"]])

    def test_monorepo_nearest_workspace_and_limits(self):
        self.setup_types()
        for i in range(4):
            self.setup_types("packages/work space %d" % i)
        result = self.gate()
        lint = self.events(result, "eslint")
        self.assertEqual(sum(e["reason"] == "checked" for e in lint), 3)
        self.assertEqual(sum(e["reason"] == "workspace-limit" for e in lint), 2)
        root_event = next(e for e in lint if e.get("workspace") == ".")
        self.assertEqual(root_event["files"], ["types.ts"])
        self.assertEqual(result["status"], "warn")

    def test_file_limit_is_reported(self):
        self.setup_types()
        for i in range(25):
            self.write("types.%02d.ts" % i)
        result = self.gate()
        excluded = next(e["files"] for e in result["events"] if e["reason"] == "file-limit")
        self.assertEqual(len(excluded), 6)
        self.assertEqual(result["status"], "warn")

    def test_policy_test_failure_never_emits_test_pass(self):
        self.setup_types()
        self.write("src/value.ts")
        self.write("tests/value.test.ts")
        self.write(".policy/rules.json", '{}')
        self.write("scripts/policy-check.py", "print('TEST_FILES=tests/value.test.ts')\n")
        self.tool("jest", 1)
        result = self.gate()
        self.assertEqual(result["status"], "fail")
        self.assertEqual([e["status"] for e in self.events(result, "test-trigger")], ["fail"])

    def test_discovered_and_changed_tests_execute_once(self):
        self.setup_types()
        self.write("src/value.ts")
        self.write("src/__tests__/value.test.ts")
        capture = self.base / "test-arguments.json"
        self.tool("jest", body="from pathlib import Path\np=Path(" + repr(str(capture))
                  + ")\np.write_text(p.read_text() + json.dumps(sys.argv[1:]) + '\\n' if p.exists() else json.dumps(sys.argv[1:]) + '\\n')\n")
        result = self.gate()
        self.assertEqual(result["status"], "pass")
        calls = capture.read_text().splitlines()
        self.assertEqual(len(calls), 1)
        self.assertIn("--runTestsByPath", json.loads(calls[0]))
        (self.root / "node_modules/.bin/jest").unlink()
        result = self.gate()
        self.assertEqual(result["status"], "warn")
        self.assertIn("runner-missing", [e["reason"] for e in result["events"]])

    def test_invalid_policy_and_test_paths_are_reported(self):
        self.setup_types()
        self.write("src/value.ts")
        self.write(".policy/rules.json", "{broken")
        self.write("scripts/policy-check.py", "print('TEST_FILES=../outside.test.ts')\n")
        (self.base / "outside.test.ts").write_text("outside")
        result = self.gate()
        reasons = [e["reason"] for e in result["events"]]
        self.assertIn("config-error", reasons)
        self.assertIn("test-path-invalid", reasons)
        self.assertEqual(result["status"], "warn")

    def test_unborn_repository_and_symlink_source(self):
        self.git("update-ref", "-d", "HEAD")
        self.write("new.js")
        outside = self.base / "outside.js"
        outside.write_text("outside")
        (self.root / "linked.js").symlink_to(outside)
        result = self.gate()
        self.assertIn("new.js", result["changed_files"])
        self.assertIn("unsafe-path", [e["reason"] for e in result["events"]])
        self.assertEqual(result["status"], "warn")

    def test_scope_type_warning_is_in_summary(self):
        self.setup_types()
        self.write("types.ts", "import value from 'new-package';\n")
        self.write(".claude/temp/plan.md", "- types.ts [bug-fix:no-new-deps]\n")
        self.assertEqual(self.events(self.gate(), "scope-type")[0]["reason"], "scope-violation")
        self.write("types.ts", "export type Value = string;\n")
        self.git("add", "types.ts")
        self.git("commit", "-qm", "scope baseline")
        self.write("types.ts", "import value from 'new-package';\n")
        self.write(".claude/temp/plan.md", "- types.ts [bug-fix:no-new-deps]\n")
        result = self.gate()
        self.assertEqual(result["status"], "warn")
        self.assertEqual(self.events(result, "scope-type")[0]["reason"], "scope-violation")

    def test_stop_rejects_symlink_state(self):
        self.setup_types(lint=1)
        outside = self.base / "outside-state"
        outside.mkdir()
        (outside / "reflect.flag").write_text("preserve")
        (self.root / ".claude").mkdir()
        (self.root / ".claude/state").symlink_to(outside, target_is_directory=True)
        events = self.hook()
        self.assertEqual((outside / "reflect.flag").read_text(), "preserve")
        self.assertEqual(events[0]["type"], "runtime")

    def lock_quality_log(self):
        """Hold the lock that both the Stop hook and session start need for quality.jsonl."""
        lock = self.write(".claude/state/.quality.jsonl.lock", "").open("r+")
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def start_hook(self, name, **env):
        return subprocess.Popen(["/bin/bash", str(SOURCE / "hooks" / name)], cwd=self.root, env=dict(self.env, **env),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def start_session(self):
        manifest = self.base / "plugin/.claude-plugin/plugin.json"
        if not manifest.exists():  # Rewriting would empty the file under a session that is still reading it.
            manifest.parent.mkdir(parents=True)
            manifest.write_text('{"version":"1.0.0"}\n')
        return self.start_hook("session-init.sh", CLAUDE_PLUGIN_ROOT=str(self.base / "plugin"), CLAUDE_CWD=str(self.root))

    def quality_row(self, sid, days):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
        return json.dumps(dict(ts=stamp, sid=sid), separators=(",", ":")) + "\n"

    # tc: TC-1
    def test_stop_waits_while_session_start_rotates_the_log(self):
        self.setup_types(lint=1)
        log = self.write(".claude/state/quality.jsonl", "")
        flag = self.root / ".claude/state/reflect.flag"
        lock = self.lock_quality_log()
        process = self.start_hook("quality-gate.sh")
        try:
            deadline = time.monotonic() + 15
            while not flag.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            time.sleep(0.3)  # The flag precedes the rows, so an unlocked writer is done by now.
            self.assertEqual(log.read_text(), "")
            os.replace(self.write(".claude/state/rotated", ""), log)
        finally:
            lock.close()
            self.assertEqual(process.wait(timeout=15), 0)
        self.assertIn("fail", [json.loads(line)["status"] for line in log.read_text().splitlines()])

    # tc: TC-2
    def test_session_start_waits_for_writers_and_archives_each_row_once(self):
        log = self.write(".claude/state/quality.jsonl", self.quality_row("old", 10) + self.quality_row("recent", 1))
        archive = self.root / ".claude/state/quality.archive.jsonl"
        lock = self.lock_quality_log()
        sessions = [self.start_session() for _ in range(4)]
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                sessions[0].wait(timeout=2)
            self.assertFalse(archive.exists())
            with log.open("a") as stream:
                stream.write(self.quality_row("late", 0))
        finally:
            lock.close()
            self.assertEqual([process.wait(timeout=15) for process in sessions], [0] * 4)
        self.assertEqual([json.loads(line)["sid"] for line in archive.read_text().splitlines()], ["old"])
        self.assertEqual([json.loads(line)["sid"] for line in log.read_text().splitlines()], ["recent", "late"])

    # tc: TC-3
    def test_linked_log_lock_never_touches_its_target(self):
        self.setup_types(lint=1)
        outside = self.base / "outside"
        outside.write_text("preserve")
        rows = self.quality_row("old", 10)
        log = self.write(".claude/state/quality.jsonl", rows)
        (self.root / ".claude/state/.quality.jsonl.lock").symlink_to(outside)
        self.assertEqual(self.hook()[0]["type"], "runtime")
        self.assertEqual(self.start_session().wait(timeout=15), 0)
        self.assertEqual(outside.read_text(), "preserve")
        self.assertEqual(log.read_text(), rows)

    def test_stop_route_and_forge_status_contract(self):
        self.setup_types(lint=2)
        self.hook()
        process = subprocess.run(["/bin/bash", str(SOURCE / "bin/forge"), "status", "--json"],
                                 cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["schema_version"], "1")
        self.assertEqual(result["route"]["last_gate"]["status"], "warn")
        self.assertGreater(result["state"]["quality_warn"], 0)

    def test_scope_is_exact_and_policy_doc_changes_are_seen(self):
        self.setup_types()
        self.write(".claude/temp/plan.md", "- types.ts\n")
        self.write(".policy/rules.json", json.dumps(dict(affectedFiles=["types.ts"], sourceDoc="policy.md")))
        self.write("policy.md", "updated")
        result = self.gate()
        self.assertFalse(self.events(result, "policy-sync"))
        self.assertNotIn("types.ts", [e["detail"] for e in self.events(result, "scope")])

    def test_stop_nonblocking_preserves_flag_until_full_pass(self):
        self.setup_types(lint=1)
        self.write(".design-refs/keep.png")
        self.hook()
        flag = self.root / ".claude/state/reflect.flag"
        self.assertTrue(flag.exists())
        original = flag.read_bytes()
        self.tool("eslint", 2)
        self.hook()
        self.assertEqual(flag.read_bytes(), original)
        self.tool("eslint", 0)
        self.hook()
        self.assertFalse(flag.exists())
        self.assertTrue((self.root / ".design-refs/keep.png").exists())
        logs = [json.loads(line) for line in (self.root / ".claude/state/quality.jsonl").read_text().splitlines()]
        self.assertTrue(all(e["status"] in {"pass", "warn", "fail"} for e in logs))

    def test_stop_skipped_and_malformed_input_preserve_files(self):
        flag = self.write(".claude/state/reflect.flag", "previous failure")
        self.write(".design-refs/keep.png")
        self.hook()
        self.assertEqual(flag.read_text(), "previous failure")
        self.assertEqual(self.gate()["exit_code"], 3)
        process = subprocess.run(["/bin/bash", str(SOURCE / "hooks/quality-gate.sh")], input="{broken",
                                 cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(process.returncode, 0)
        self.assertIn('"status":"warn"', process.stderr)
        self.assertTrue((self.root / ".design-refs/keep.png").exists())

    def clean(self, *args, root=None):
        process = subprocess.run(["/bin/bash", str(SOURCE / "lib/cleanup.sh"),
                                  "--project-root", str(root or self.root), *args],
                                 cwd=self.base, env=self.env, capture_output=True, text=True)
        return process

    def snapshot(self):
        return {str(p.relative_to(self.root)): ("link", os.readlink(p)) if p.is_symlink() else ("file", p.read_bytes())
                for p in self.root.rglob("*") if (p.is_file() or p.is_symlink()) and ".git" not in p.relative_to(self.root).parts}

    def test_cleanup_default_dry_run_and_apply_allowlist(self):
        for name in [".design-refs/a.png", ".design-refs/b.jpg", ".design-refs/user.txt", ".claude/temp/plan.md",
                     ".claude/temp/analysis.md", ".claude/state/reflect.flag", ".claude/state/quality.jsonl",
                     "test-results/user.txt", "playwright-report/user.txt", "src/.design-refs/user.png",
                     "e2e/.auth/login.json", ".policy/data.json", ".claude/docs/user.md"]:
            self.write(name)
        self.write(".design-refs/tracked.png")
        self.git("add", "-f", ".design-refs/tracked.png")
        self.git("commit", "-qm", "tracked artifact")
        self.git("rm", "--cached", "-q", ".design-refs/tracked.png")
        before = self.snapshot()
        result = self.clean("--all")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        result = self.clean("--all", "--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        deleted = set(json.loads(result.stdout)["deleted"])
        self.assertEqual(deleted, {".design-refs/a.png", ".design-refs/b.jpg", ".claude/temp/plan.md", ".claude/temp/analysis.md"})
        self.assertEqual(self.snapshot(), {k: v for k, v in before.items() if k not in deleted})

    def test_cleanup_symlinks_nested_repo_and_unignored_files(self):
        outside = self.base / "outside.png"
        outside.write_text("outside")
        self.write(".design-refs/ordinary.png")
        (self.root / ".design-refs/link.png").symlink_to(outside)
        self.write(".design-refs/nested.png/.git", "gitdir: elsewhere")
        self.write(".design-refs/nested.png/keep.png")
        self.write(".gitignore", "node_modules/\n.claude/\n")
        before = self.snapshot()
        result = self.clean("--apply", "--all")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(outside.read_text(), "outside")
        link = self.base / "linked-root"
        link.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.clean("--apply", root=link).returncode, 2)
        self.assertEqual(self.clean("--apply", root=self.root / ".design-refs").returncode, 2)

    def test_cleanup_symlink_parent_and_nested_repository_preserved(self):
        refs = self.root / ".design-refs"
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "keep.png").write_text("outside")
        refs.symlink_to(outside, target_is_directory=True)
        self.assertEqual(json.loads(self.clean("--apply").stdout)["deleted"], [])
        refs.unlink()
        refs.mkdir()
        (refs / ".git").write_text("gitdir: elsewhere")
        (refs / "keep.png").write_text("nested")
        self.assertEqual(json.loads(self.clean("--apply").stdout)["deleted"], [])
        self.assertTrue((refs / "keep.png").exists())

    def test_plan_only_prompt_does_not_call_flow_or_write_markers(self):
        flow = self.tool("flow", body="print(json.dumps(sys.argv[1:]))\n")
        env = dict(self.env, PATH=f"{flow.parent}{os.pathsep}{self.env['PATH']}")
        marker_dir = Path(env["HOME"]) / ".code-forge"

        def submit(prompt):
            process = subprocess.run(
                ["/bin/bash", str(SOURCE / "hooks/auto-flow-trigger.sh")],
                input=json.dumps({"prompt": prompt, "session_id": "fixture-session"}),
                cwd=self.root, env=env, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            return process.stdout

        for command in ("/start ABC-123 --plan-only", "/code-forge:start --plan-only ABC-123"):
            with self.subTest(command=command):
                self.assertEqual(submit(command), "")
                self.assertFalse(marker_dir.exists())

        for command in ("/start ABC-123 --auto", "/start ABC-123 --plan-only-extra"):
            with self.subTest(command=command):
                self.assertEqual(json.loads(submit(command).splitlines()[-1]), ["tc", "select", "ABC-123", "--json"])

    def test_stop_skips_plan_only_until_next_prompt_in_same_session(self):
        self.setup_types(lint=1)
        payload = dict(cwd=str(self.root), session_id="plan-session")

        plugin = self.base / "plugin with spaces"
        plugin.mkdir()
        for name in ("hooks", "lib"):
            (plugin / name).symlink_to(SOURCE / name, target_is_directory=True)
        config = json.loads((SOURCE / "hooks/hooks.json").read_text())["hooks"]
        env = dict(self.env, CLAUDE_PLUGIN_ROOT=str(plugin))

        def dispatch(event, data):
            command = config[event][0]["hooks"][0]["command"]
            process = subprocess.run(
                ["/bin/sh", "-c", command], input=json.dumps(data),
                cwd=self.root, env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            return process

        def submit(prompt, **overrides):
            dispatch("UserPromptSubmit", dict(payload, prompt=prompt) | overrides)

        def stop(**overrides):
            result = dispatch("Stop", payload | overrides)
            self.assertEqual(result.stdout, "")
            return [json.loads(line) for line in result.stderr.splitlines()]

        state = self.root / ".claude/state"
        for command in ("/start change.md --plan-only", "/code-forge:start --plan-only change.md"):
            with self.subTest(command=command):
                submit(command)
                self.assertEqual(stop(), [])
                self.assertEqual(stop(stop_hook_active=True), [])
                self.assertFalse(state.exists())

        submit("continue", session_id="other-session")
        self.assertEqual(stop(), [])
        self.assertFalse(state.exists())
        other = stop(session_id="other-session")
        self.assertTrue(any(event["status"] == "fail" for event in other))
        self.assertTrue((state / "reflect.flag").is_file())
        self.assertTrue((state / "route.json").is_file())

        quality = state / "quality.jsonl"
        before = quality.read_bytes()
        self.assertEqual(stop(), [])
        self.assertEqual(quality.read_bytes(), before)
        submit("continue")
        self.assertTrue(any(event["status"] == "fail" for event in stop()))
        self.assertGreater(len(quality.read_bytes()), len(before))

    def test_session_start_reads_current_and_checks_git_identity(self):
        plugin = self.base / "plugin"
        manifest = plugin / ".claude-plugin" / "plugin.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"version":"1.0.0"}\n')
        nested = self.root / "nested"
        nested.mkdir()
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD").decode().strip()
        head = self.git("rev-parse", "HEAD").decode().strip()
        current = (
            f"# Progress\n\n## ★ CURRENT\n**worktree**: {self.root}\n"
            f"**branch**: {branch}\n**head**: {head}\n**dirty**: no\n"
            "**phase**: VERIFY\n**next**: run the caller check\n"
            "### 미결 질문 ⚠️\nkeep this decision\n"
        )
        history = "## Old ticket\n**phase**: DONE\n**next**: none\n" + "old details\n" * 100
        incomplete = "## Interrupted ticket\n**phase**: APPLY\n"

        def resume(progress):
            path = self.write(".claude/state/progress.md", progress)
            process = subprocess.run(
                ["/bin/bash", str(SOURCE / "hooks/session-init.sh")],
                input="{}", cwd=nested,
                env=dict(self.env, CLAUDE_PLUGIN_ROOT=str(plugin), CLAUDE_CWD=str(nested)),
                capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(path.read_text(), progress)
            return process.stdout

        active = resume(current + history)
        self.assertIn("=== Active Progress", active)
        self.assertIn("keep this decision", active)
        self.assertNotIn("old details", active)
        self.assertIn("이전 검사 기록은 참고용", active)

        for stale in (current.replace(head, "0" * len(head)),
                      current.replace(f"**branch**: {branch}", "**branch**: other"),
                      current.replace(f"**worktree**: {self.root}", "**worktree**: another")):
            with self.subTest(stale=stale):
                result = resume(stale + history)
                self.assertIn("reference only: worktree, branch, or HEAD differs", result)
                self.assertNotIn("=== Active Progress", result)

        completed = resume(current.replace("**phase**: VERIFY", "**phase**: DONE") + history)
        self.assertIn("=== Completed Progress", completed)
        partial = resume(current.replace("**next**: run the caller check\n", "") + history)
        self.assertIn("reference only: missing phase or next step", partial)
        self.assertNotIn("=== Active Progress", partial)
        self.assertNotIn("## Old ticket", partial)

        legacy = resume(history + incomplete)
        self.assertIn("reference only: legacy checkpoint", legacy)
        self.assertIn("## Old ticket", legacy)
        self.assertNotIn("Interrupted ticket", legacy)

    def test_permission_guard_disabled_in_hooks_and_blocks_metacharacters(self):
        hooks_cfg = json.loads((SOURCE / "hooks/hooks.json").read_text(encoding="utf-8"))
        self.assertNotIn("PermissionRequest", hooks_cfg.get("hooks", {}))

        def run_guard(command, tool_name="Bash"):
            process = subprocess.run(
                ["/bin/bash", str(SOURCE / "hooks/permission-guard.sh")],
                input=json.dumps({"tool_name": tool_name, "tool_input": {"command": command}}),
                cwd=self.root, env=self.env, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            return process.stdout.strip()

        unsafe_commands = [
            "ls && rm -rf /tmp/x",
            "echo 1; git push",
            "cat a | sh",
            "git status $(whoami)",
            "echo `id`",
            "cat a > /tmp/out",
            "cat < /etc/passwd",
            "ls\nrm -rf /tmp/x",
            "ls\n",
            "git branch -D main",
            "git diff --output /tmp/x",
            "git remote add origin https://example.invalid/evil.git",
        ]
        for cmd in unsafe_commands:
            with self.subTest(unsafe=cmd):
                out = run_guard(cmd)
                self.assertNotIn('"decision":"allow"', out)
                self.assertEqual(out, "")

        safe_commands = [
            "pwd",
            "ls -la",
            "cat README.md",
            "echo hello",
            "git status",
            "git log --oneline -5",
            "git diff HEAD~1",
            "git branch --show-current",
            "git remote -v",
            "yarn test",
            "npm run lint",
        ]
        for cmd in safe_commands:
            with self.subTest(safe=cmd):
                out = run_guard(cmd)
                self.assertEqual(json.loads(out)["decision"], "allow")


if __name__ == "__main__":
    unittest.main(verbosity=2)
