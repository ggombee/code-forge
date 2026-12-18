"""작업 진입, 활성 작업 안내와 Stop 중복 방지."""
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
        env.pop("PI_SESSION_ID", None)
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

    # tc: TC-2
    def test_omp_consent_is_one_turn_and_workflow_only(self):
        from pathlib import Path
        root = Path(self.repo).resolve()
        env = dict(os.environ, HOME=self.tmp.name)
        env.pop('FORGE_LOOP_BIN', None)

        def submit(prompt, session='one', event='prompt', role='user'):
            data = dict(cwd=str(root), session_id=session, prompt=prompt, role=role)
            result = subprocess.run([sys.executable, HINT, event, '--host', 'omp'], cwd=root,
                env=env, input=json.dumps(data), capture_output=True, text=True, check=True)
            return json.loads(result.stdout)['text']

        submit('계산 기능 추가해줘')
        marker, = (root / '.git/forge-loop/sessions').glob('*/*/active.json')
        active = json.loads(marker.read_text())
        path = Path(active['spec'])
        profile = Path(active['profile'])
        profile_bytes = profile.read_bytes()
        text = path.read_text().replace('분류 전 보수적 기본값', '새 계산 기능')
        text = text.replace('- 승인: 대기', '- 승인: 대기\n- 승인 방식: 채팅 (일반)')
        text = text.replace('\n## 사용자 시나리오',
            '| AC-1 | 합계 | 합이 맞다 | 요청 | 기계 |\n\n## 사용자 시나리오')
        text = text.replace('\n## 질문',
            '| TC-1 | AC-1 | 합계 | 정상 | 단위 | python3 -m unittest | 구현 | 새로 만듦 | logic |\n\n## 질문')
        path.write_text(text)
        submit('응 진행해')
        submit('명세 보여줘')
        submit('승인', session='two')
        submit('승인', event='pre-tool')
        submit('승인', role='assistant')
        submit('명세 보여줘')
        submit('응 진행해 그리고 배포해')
        submit('승인')
        self.assertEqual(path.read_text(), text)
        submit('명세 보여줘')
        path.write_text(text + '\n')
        submit('승인')
        self.assertEqual(path.read_text(), text + '\n')
        self.assertIn('전송', submit('명세 보여줘'))
        self.assertIn(': ready', submit('응 진행해'))
        self.assertEqual(profile.read_bytes(), profile_bytes)
        path.write_text(text + '\n')
        submit('응 진행해')
        self.assertEqual(path.read_text(), text + '\n')

    def test_concurrent_intake_has_one_unapproved_worktree_draft(self):
        from pathlib import Path
        from concurrent.futures import ThreadPoolExecutor
        root = Path(self.repo).resolve()
        child = root / "src"
        child.mkdir()
        env = os.environ.copy()
        env.pop("FORGE_LOOP_BIN", None)

        def submit(prompt):
            result = subprocess.run([sys.executable, HINT, "prompt"], cwd=child, env=env,
                                    input=json.dumps({"prompt": prompt}), text=True, capture_output=True, check=True)
            return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(submit, ["로그인 오류 고쳐줘", "결제 QA 진행해줘"]))
        folder = root / ".git" / "forge-loop"
        marker = json.loads((folder / "active.json").read_text())
        self.assertEqual(list(folder.glob("W-*")), [folder / marker["work"]])
        self.assertEqual(sum(f"작업 {marker['work']}: invalid" in reply for reply in replies), 1)
        self.assertEqual(sum("요청 불일치" in reply for reply in replies), 1)
        self.assertEqual(json.loads(Path(marker["profile"]).read_text())["root"], str(root))
        self.assertIn("- 승인: 대기", Path(marker["spec"]).read_text())
        self.assertIn("요청 불일치", submit("Please implement pagination"))

    def test_new_request_without_active_work(self):
        for prompt in ("로그인 오류 고쳐줘", "결제 QA 진행해줘", "Please implement pagination"):
            result = self.run_hint("prompt", payload={"prompt": prompt, "cwd": self.tmp.name})
            self.assertIn("새 작업 제안", json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"])
        for prompt in ("구현 방법 설명해줘", "수정하지 마", "문서 수정해줘", "can you fix it?", "> fix this"):
            self.assertEqual(self.run_hint("prompt", payload={"prompt": prompt}).stdout, b"")
        self.activate()
        active = self.run_hint("prompt", payload={"prompt": "버그 수정해줘"}, state="running")
        self.assertIn("W-1", active.stdout.decode())
        self.assertNotIn("새 작업 제안", active.stdout.decode())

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

    def test_review_waived_warns_about_freshness_without_blocking_stop(self):
        self.activate()
        start = self.run_hint("session-start", state="review-waived")
        context = json.loads(start.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("verify를 다시", context)
        self.assertEqual(self.run_hint("stop", state="review-waived").stdout, b"")

    def test_stop_prompts_once_for_missing_publish_without_granting_permission(self):
        self.activate()
        info = json.dumps({"work": "W-1", "state": "review-waived", "next": "publish 생략 사유를 기록한다",
                           "stages": {"missing": ["publish"]}})
        reason = json.loads(self.run_hint("stop", next_out=info).stdout)["reason"]
        self.assertIn("남은 단계: publish", reason)
        self.assertNotIn("forge-loop close", reason)
        self.assertFalse(self.run_hint("stop", next_out=info).stdout)

    def test_confirmed_asks_for_close_with_freshness_warning(self):
        self.activate()
        reason = json.loads(self.run_hint("stop", state="confirmed").stdout)["reason"]
        self.assertIn("forge-loop close W-1", reason)
        self.assertIn("verify를 다시", reason)
        self.assertIn("--spec", reason)
        self.assertNotIn("forge-loop-hint deactivate", reason)

    def test_manual_deactivate_still_clears_the_stop_history(self):
        self.activate()
        self.assertTrue(self.run_hint("stop", state="running").stdout)
        self.assertEqual(self.run_hint("deactivate").returncode, 0)
        self.assertEqual(self.run_hint("session-start", state="running").stdout, b"")
        self.activate()
        self.assertTrue(self.run_hint("stop", state="running").stdout)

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
            json.dump({"profile": os.path.realpath(os.path.join(self.repo, "profile.json")),
                       "spec": os.path.realpath(os.path.join(self.repo, "spec.md")), "work": "W-2"}, handle)
        result = self.run_hint("status", "--all", "--root", self.tmp.name, "--json", state="running")
        report = json.loads(result.stdout)
        self.assertEqual(report["scanned"], 3)
        found = {(os.path.realpath(row["folder"]), row["work"]) for row in report["active"]}
        self.assertEqual(found, {(os.path.realpath(self.repo), "W-1"), (os.path.realpath(tree), "W-2")})


if __name__ == "__main__":
    unittest.main()
