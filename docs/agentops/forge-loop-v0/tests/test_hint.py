"""forge-loop-hint: 활성 작업이 있을 때만 개입하고, Stop은 같은 상태로 한 번만 붙잡는다."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HINT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "forge-loop-hint")

FAKE = """#!/usr/bin/env python3
import os, sys
out = os.environ.get("FAKE_NEXT", "")
if out == "FAIL":
    sys.stderr.write("명세 오류\\n"); sys.exit(1)
sys.stdout.write(out)
"""


class HintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.fake = os.path.join(self.tmp.name, "forge-loop")
        with open(self.fake, "w", encoding="utf-8") as handle:
            handle.write(FAKE)
        os.chmod(self.fake, 0o755)
        for name in ("profile.json", "spec.md"):
            open(os.path.join(self.repo, name), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def run_hint(self, *args, payload=None, state=None, next_out=None):
        env = dict(os.environ, FORGE_LOOP_BIN=self.fake)
        env.pop("GIT_INDEX_FILE", None)
        if next_out is not None:
            env["FAKE_NEXT"] = next_out
        elif state is not None:
            env["FAKE_NEXT"] = json.dumps({"work": "W-1", "state": state, "state_words": "단어", "next": "TC-1 구현"})
        data = json.dumps(dict({"cwd": self.repo}, **(payload or {})))
        return subprocess.run([sys.executable, HINT, *args], input=data.encode(), cwd=self.repo,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

    def activate(self):
        result = self.run_hint("activate", "--profile", "profile.json", "--spec", "spec.md", state="ready")
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_inactive_hooks_are_silent(self):
        for event in ("session-start", "prompt", "pre-compact", "stop"):
            result = self.run_hint(event, state="running")
            self.assertEqual((result.returncode, result.stdout), (0, b""), event)

    def test_session_start_injects_next_action(self):
        self.activate()
        result = self.run_hint("session-start", state="running")
        context = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(context["hookEventName"], "SessionStart")
        self.assertIn("TC-1 구현", context["additionalContext"])

    def test_stop_blocks_once_per_state_and_next_action(self):
        self.activate()
        first = self.run_hint("stop", state="running")
        self.assertEqual(json.loads(first.stdout)["decision"], "block")
        self.assertEqual(self.run_hint("stop", state="running").stdout, b"")
        moved = self.run_hint("stop", next_out=json.dumps({"work": "W-1", "state": "running", "next": "TC-2"}))
        self.assertEqual(json.loads(moved.stdout)["decision"], "block")

    def test_stop_respects_waiting_states_and_reentry(self):
        self.activate()
        for state in ("blocked", "awaiting-approval", "invalid", "cancelled", "reviewed", "published"):
            self.assertEqual(self.run_hint("stop", state=state).stdout, b"", state)
        self.assertEqual(self.run_hint("stop", state="running", payload={"stop_hook_active": True}).stdout, b"")

    def test_confirmed_asks_for_close_with_freshness_warning(self):
        self.activate()
        reason = json.loads(self.run_hint("stop", state="confirmed").stdout)["reason"]
        self.assertIn("forge-loop close W-1", reason)
        self.assertIn("verify를 다시", reason)

    def test_unreadable_verdict_is_never_an_instruction(self):
        self.activate()
        stop = self.run_hint("stop", next_out="FAIL")
        self.assertEqual((stop.returncode, stop.stdout), (0, b""))
        start = self.run_hint("session-start", next_out="not json")
        self.assertIn("판정을 읽지 못했다", json.loads(start.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_activate_refuses_unreadable_verdict(self):
        result = self.run_hint("activate", "--profile", "profile.json", "--spec", "spec.md", next_out="FAIL")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.run_hint("session-start", state="running").stdout, b"")

    def test_context_ratio_only_with_configured_window(self):
        self.activate()
        transcript = os.path.join(self.tmp.name, "t.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"message": {"usage": {"input_tokens": 90, "output_tokens": 0}}}) + "\n")
        payload = {"transcript_path": transcript}
        plain = self.run_hint("prompt", state="running", payload=payload)
        self.assertNotIn("컨텍스트", plain.stdout.decode())
        os.environ["FORGE_LOOP_CONTEXT_WINDOW"] = "100"
        try:
            high = self.run_hint("prompt", state="running", payload=payload)
        finally:
            del os.environ["FORGE_LOOP_CONTEXT_WINDOW"]
        self.assertIn("handoff 스킬", high.stdout.decode())

    def test_status_all_finds_active_repos_and_worktrees(self):
        self.activate()
        idle = os.path.join(self.tmp.name, "idle")
        subprocess.run(["git", "init", "-q", idle], check=True)
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        tree = os.path.join(self.repo, ".forge", "wt")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", tree], check=True)
        state = os.path.join(self.repo, ".git", "worktrees", "wt", "forge-loop")
        os.makedirs(state)
        with open(os.path.join(state, "active.json"), "w", encoding="utf-8") as handle:
            json.dump({"profile": "p", "spec": "s", "work": "W-2"}, handle)
        result = self.run_hint("status", "--all", "--root", self.tmp.name, "--json", state="running")
        report = json.loads(result.stdout)
        self.assertEqual(report["scanned"], 3)
        found = {(os.path.realpath(row["folder"]), row["work"]) for row in report["active"]}
        self.assertEqual(found, {(os.path.realpath(self.repo), "W-1"), (os.path.realpath(tree), "W-2")})


if __name__ == "__main__":
    unittest.main()
