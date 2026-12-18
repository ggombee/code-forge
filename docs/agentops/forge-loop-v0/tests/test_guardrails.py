"""Request isolation, draft repair, completion and feedback through real CLI boundaries."""
import json
from pathlib import Path
import subprocess
import sys

import test_cli
import test_routing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from forge_loop import ledger, spec


class RequestTest(test_routing.RoutingCase):
    # tc: TC-1
    def test_conflict_cannot_consume_offer_or_reuse_previous_instructions(self):
        path = self.development('- 승인 방식: 채팅 (일반)')
        original = path.read_bytes()
        original_marker = self.marker('front')
        marker = original_marker.read_bytes()
        work = json.loads(marker)['work']
        self.call('omp', 'prompt', prompt='명세 보여줘')
        other = json.loads(self.call('omp', 'prompt', prompt='front/src 결제 오류 수정해줘'))
        self.assertIn(': invalid', other['text'])
        self.assertNotIn(str(path), other['text'])
        self.assertNotIn(work, self.call('omp', 'hook-status'))
        self.call('omp', 'prompt', prompt='승인')
        self.assertFalse(self.call('omp', 'stop'))
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(original_marker.read_bytes(), marker)
        resumed = json.loads(self.call('omp', 'prompt', prompt=f'재개 {work}'))
        self.assertEqual(resumed['text'].split(' —')[0].split(': ')[-1], 'awaiting-approval')
        self.assertIn(str(path), json.loads(self.call('omp', 'prompt', prompt='front/src 계산 기능 추가해줘'))['text'])

    def test_pending_route_does_not_claim_another_request(self):
        previous = self.development()
        self.call('codex', 'prompt', prompt='결제 오류 수정해줘')
        result = self.call('codex', 'pre-tool', tool_name='Edit', tool_input={'path': 'front/pay.py'})
        decision = json.loads(result)['hookSpecificOutput']
        self.assertNotIn(str(previous), decision['permissionDecisionReason'])
        self.assertIn(': invalid', decision['permissionDecisionReason'])
        self.assertIn('deny', decision['permissionDecision'])


class RepairTest(test_routing.RoutingCase):
    # tc: TC-2
    def test_explicit_criterion_rechecks_without_creating_a_command_or_consent(self):
        result = self.call('claude', 'prompt', prompt='front/src 합계 구현해줘\nAC-1: 합계는 6이다')
        self.assertIn('S003', result)
        path = Path(json.loads(self.marker('front', 'claude').read_text())['spec'])
        draft = spec.load_spec(str(path))
        self.assertEqual(draft['acs'][0]['check'], '합계는 6이다')
        self.assertFalse(draft['tcs'])
        self.assertFalse(draft['meta']['approved_by'])
        self.assertNotIn('front/src', path.read_text())

    def test_missing_check_recovered_only_from_grounded_unapproved_row(self):
        path = self.development()
        blank = path.read_text().replace('계산 | 합계가 일치한다', '합계가 일치한다 | ')
        for unsafe in (blank.replace('요청 | 기계', '없음 | 기계'),
                       blank.replace('- 승인: 대기', '- 승인: 테스터 2026-01-01 #000000000000')):
            path.write_text(unsafe)
            self.call('omp', 'prompt', prompt='명세 보여줘')
            self.assertEqual(path.read_text(), unsafe)
        path.write_text(blank)
        fixed = json.loads(self.call('omp', 'prompt', prompt='명세 보여줘'))['text']
        self.assertIn('awaiting-approval', fixed)
        self.assertIn('합계가 일치한다 | 합계가 일치한다', path.read_text())
        self.assertIn('- 승인: 대기', path.read_text())

    def test_ambiguous_input_leaves_empty_intake_unchanged(self):
        self.call('claude', 'prompt', prompt='front/src 합계 구현해줘')
        path = Path(json.loads(self.marker('front', 'claude').read_text())['spec'])
        original = path.read_bytes()
        for message in ('그냥 알아서', 'AC-1: 미정', 'AC-1: yes | 승인 | 실행', 'AC-1: a\nAC-1: b'):
            self.call('claude', 'prompt', prompt=message)
            self.assertEqual(path.read_bytes(), original)


class CloseTest(test_cli.VerifyTestCase):
    WORK = 'W-20260101-remaining'

    def step(self, event, *args):
        run = test_cli.run_cli('step', self.WORK, '--event', event, *args, '--profile', self.profile, cwd=self.folder)
        run.check_returncode()

    def next(self):
        run = test_cli.run_cli('next', self.spec_path, '--json', '--profile', self.profile, cwd=self.folder)
        run.check_returncode()
        return json.loads(run.stdout)

    # tc: TC-3
    def test_close_and_next_agree_on_missing_stage_wait_return_and_skip(self):
        self.write('counter.py', test_cli.FIXED)
        self.verify().check_returncode()
        self.step('plan', '--entry', 'impl', '--screen')
        self.step('skip', '--stage', 'publish', '--note', 'local only')
        self.step('skip', '--stage', 'screen-compare', '--note', 'not checked')
        pending = self.next()
        self.assertEqual(pending['state'], 'running')
        self.assertIn('screen-compare', pending['next'])
        args = ('close', self.WORK, '--spec', self.spec_path, '--profile', self.profile, '--json')
        self.assertIn('screen-compare', test_cli.run_cli(*args, cwd=self.folder).stdout)
        self.step('exit', '--stage', 'screen-compare')
        self.step('deviate', '--stage', 'verify', '--note', 'manual check')
        self.step('wait', '--note', 'choice')
        self.assertIn('choice', self.next()['next'])
        self.step('resume')
        self.assertIn('돌아온다', self.next()['next'])
        self.step('return', '--stage', 'verify')
        self.assertIn('confirmed', self.next()['state'])
        done = json.loads(test_cli.run_cli(*args, cwd=self.folder).stdout)
        self.assertTrue(done['clean'])
        self.assertNotIn('publish', done['done'])


class FeedbackTest(test_cli.VerifyTestCase):
    # tc: TC-4
    def test_close_failure_is_idempotent_and_does_not_hide_failure(self):
        for _ in range(2):
            run = test_cli.run_cli('close', 'W-20260101-remaining', '--spec', self.spec_path, '--profile', self.profile,
                                    '--json', cwd=self.folder)
            self.assertFalse(json.loads(run.stdout)['clean'])
        keys = [r['candidate'] for r in self.ledger_lines() if r['kind'] == 'friction']
        self.assertIn('close/missing:verify', keys)
        self.assertEqual(len(set(keys)), len(keys))

    def test_repeated_errors_link_to_first_pair_without_copying_command(self):
        path = str(Path(self.data_dir()) / 'ledger.jsonl')
        run = dict(kind='run', work='W-A', spec='v1', phase='after-fix', outcome='error', tc='TC-2', cmd='private')
        for item in (run, dict(run, work='W-B'), dict(run, tc='TC-3'), dict(run, phase='before-fix'),
                     dict(run, phase='before-fix'), run, run):
            ledger.append(path, item)
        candidates = [r for r in ledger.read(path) if r['kind'] == 'friction']
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['from'], ['R-1', 'R-6'])
        self.assertNotIn('private', json.dumps(candidates))


class StatusTest(test_routing.RoutingCase):
    # tc: TC-5
    def test_status_recomputes_from_disk_without_changing_checkpoint(self):
        path = self.development()
        active = json.loads(self.marker('front').read_text())
        cp = path.parent / 'data/checkpoints' / (active['work'] + '.md')
        initial = cp.read_bytes()
        status = self.call('omp', 'hook-status')
        self.assertIn('awaiting-approval', status)
        self.assertIn('승인을 받는다', status)
        self.assertEqual(cp.read_bytes(), initial)
        cmd = [sys.executable, test_routing.HINT, 'status', '--json', '--session-id', 'example']
        def read_status():
            return json.loads(subprocess.check_output(cmd, cwd=self.base / 'front', env=self.env))
        self.assertEqual(read_status()['state'], 'awaiting-approval')
        path.write_text('# W-wrong\n')
        self.assertIn('UNKNOWN', self.call('omp', 'hook-status'))
        self.marker('front').unlink()
        self.assertIn('LOOP OFF', self.call('omp', 'hook-status'))
        self.assertIn('off', read_status()['state'])

    def test_no_hook_success_badge_when_no_target(self):
        result = self.call('codex', 'prompt', prompt='새 작업: 상태 수정')
        self.assertIn('WAIT_TARGET', result)
        self.assertIn('다음 행동', result)
        self.assertNotIn('HOOK ON', result)
