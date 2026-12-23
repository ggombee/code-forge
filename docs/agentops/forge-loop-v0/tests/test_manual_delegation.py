"""Real OMP hooks and CLI, isolated Git worktrees and external data/specs bundles."""
import json
from pathlib import Path
import subprocess
import sys

from test_autonomy import SessionCase
from test_routing import HINT


class ManualCase(SessionCase):
    request = 'front/src 계산 로직 리팩터링 해줘'

    def setUp(self):
        super().setUp()
        self.call('omp', 'prompt', prompt=self.request)
        self.origin = Path(json.loads(self.marker('front').read_text())['spec'])
        self.repo = self.base / 'front'

    def pair(self, name, repo='front'):
        folder = self.base / 'external' / name
        data = folder / 'data'
        (data / 'specs').mkdir(parents=True)
        profile = folder / 'profile.json'
        profile.write_text(json.dumps({'root': str(self.base / repo), 'data_dir': str(data),
                                       'approval': {'require_seal': True, 'required_from_grade': 2}}))
        path = data / 'specs' / ('W-20261218-' + name + '.md')
        text = self.origin.read_text().replace(self.origin.stem, path.stem)
        text = text.replace('사용자 요청의 범위와 인수 조건 확정 전', self.request).replace('분류 전 보수적 기본값', '계산 동작 유지')
        text = text.replace('\n## 사용자 시나리오',
                            f'| AC-1 | {self.request} | 합계가 일치한다 | 요청 | 기계 |\n\n## 사용자 시나리오')
        text = text.replace('\n## 질문', '| TC-1 | AC-1 | 합계 | 정상 | 단위 | python3 -m unittest test_sum | 구현 | 새로 만듦 | logic |\n\n## 질문')
        path.write_text(text)
        return profile, path

    def activate(self, profile, path):
        self.hint('activate', '--profile', profile, '--spec', path)

    def batch(self, *pairs):
        args = [sys.executable, HINT, 'prepare', '--session-id', 'example']
        for pair in pairs:
            args.extend(('--independent', *pair))
        return json.loads(subprocess.check_output(args, cwd=self.base, env=self.env))


class ManualDelegationTest(ManualCase):
    # tc: TC-1
    def test_unrelated_wait_and_bad_pair_do_not_block_verify_and_close(self):
        pending = self.pair('pending', 'back')
        pending[1].write_text(pending[1].read_text().replace('새로 만듦', '기대값 고침'))
        before = pending[1].read_bytes()
        profile, path = self.pair('inside')
        result = self.batch(pending, (pending[0], path), (profile, path))
        self.assertEqual(result['selected'], path.stem)
        self.assertEqual([r['state'] for r in result['items']], ['awaiting-approval', 'invalid', 'ready'])
        self.assertIn('- 승인: 대기', path.read_text())
        self.call('omp', 'session-start')
        self.assertIn(': ready', self.call('omp', 'hook-status'))
        self.assertEqual(json.loads(self.hint('checkpoint'))['counts']['state'], 'ready')
        self.assertEqual(json.loads(self.hint('status', '--json'))['authorization']['parent_work'], self.origin.stem)
        (self.repo / 'test_sum.py').write_text('import unittest\nclass TestSum(unittest.TestCase):\n'
            '    # tc: TC-1\n    def test_total(self):\n        self.assertEqual(sum([3, 4]), 7)\n')

        def run(*args):
            return subprocess.check_output([sys.executable, HINT.with_name('forge-loop'), *args, '--profile', profile],
                                           cwd=self.repo, env=dict(self.env, PI_SESSION_ID='example'))
        self.assertTrue(json.loads(run('verify', path, '--tests', 'test_sum.py', '--json'))['ready']['done'])
        run('step', path.stem, '--event', 'skip', '--stage', 'publish', '--note', 'local only')
        self.assertTrue(json.loads(run('close', path.stem, '--spec', path, '--json'))['clean'])
        self.assertEqual(json.loads(self.hint('status', '--json'))['state'], 'off')
        remaining = self.batch(pending)
        self.assertEqual(remaining['selected'], pending[1].stem)
        self.assertIn('기대값 변경', remaining['items'][0]['decision'])
        self.assertEqual(pending[1].read_bytes(), before)
        answer = self.decision(remaining['items'][0]['decision'])
        self.assertIn(': ready', self.call('omp', 'prompt', prompt=answer))
        self.assertIn('- 승인: 대기', path.read_text())

    def test_deferred_reply_requires_original_session_profile_and_current_offer(self):
        sibling = self.pair('runnable')
        for change in ('peer', 'assistant', 'profile', 'expired', 'resume', 'cancel'):
            with self.subTest(change=change):
                pending = self.pair(change, 'back')
                profile, path = pending
                path.write_text(path.read_text().replace(self.request, '별도 결정이 필요한 변경'))
                reply = self.decision(self.batch(pending)['items'][0]['decision'])
                self.activate(*sibling)
                self.assertIn(': ready', self.hint('prepare'))
                self.call('omp', 'prompt', prompt=reply, session='peer' if change == 'peer' else 'example',
                          role='assistant' if change == 'assistant' else 'user')
                if change == 'profile':
                    profile.write_text(profile.read_text() + '\n')
                elif change == 'expired':
                    receipt, = [p for p in (self.base / '.local/state/forge-loop-hooks').glob('omp-*.json')
                                if 'deferred_offer' in json.loads(p.read_text())]
                    state = json.loads(receipt.read_text())
                    state['deferred_offer']['issued'] -= 1900
                    receipt.write_text(json.dumps(state))
                elif change == 'resume':
                    self.call('omp', 'prompt', prompt='재개 W-20261218-missing')
                elif change == 'cancel':
                    self.call('omp', 'prompt', prompt='지금은 중단해')
                self.assertEqual(self.batch(pending)['items'][0]['state'], 'awaiting-approval')
                self.assertIn('- 승인: 대기', path.read_text())

    def test_unrelated_launch_directory_expiry_and_profile_swap(self):
        launch = self.base / 'back'
        self.call('omp', 'prompt', cwd=str(launch), prompt='상태 확인')
        profile, path = self.pair('unbound')
        path.write_text(path.read_text().replace(self.request, '다른 기능 추가해줘').replace('- 승인: 대기', '- 승인:'))
        before = path.read_bytes()
        self.activate(profile, path)
        answer = self.decision(self.hint('prepare'))
        receipt, = (self.base / '.local/state/forge-loop-hooks').glob('omp-*.json')
        state = json.loads(receipt.read_text())
        state['approval_offer']['issued'] -= 1900
        receipt.write_text(json.dumps(state))
        def reply(value):
            return json.loads(self.call('omp', 'prompt', cwd=str(launch), prompt=value))['text']
        stale = reply(answer)
        self.assertIn('적용하지 않았습니다', stale)
        profile.write_text(profile.read_text() + '\n')
        changed = reply(self.decision(stale))
        self.assertIn('적용하지 않았습니다', changed)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn(': ready', reply(self.decision(changed)))
        self.assertIn('- 승인: OMP 사용자 ', path.read_text())

    def test_other_session_drift_and_changed_scope_require_decision(self):
        profile, path = self.pair('drift')
        self.activate(profile, path)
        self.assertIn(': ready', self.hint('prepare'))
        peer = subprocess.check_output([sys.executable, HINT.with_name('forge-loop'), 'next', path,
                                        '--profile', profile, '--json'], cwd=self.repo,
                                       env=dict(self.env, PI_SESSION_ID='peer'))
        self.assertEqual(json.loads(peer)['state'], 'awaiting-approval')
        original = path.read_text()
        path.write_text(original.replace('test_sum', 'test_other'))
        self.assertIn('승인 #', self.hint('prepare'))
        path.write_text(original)
        self.origin.write_text(self.origin.read_text() + '\n')
        self.assertEqual(json.loads(self.hint('status', '--json'))['state'], 'awaiting-approval')

    def test_unsafe_scope_never_delegates_or_accepts_generic_assent(self):
        profile, path = self.pair('outside')
        self.activate(profile, path)
        original = path.read_text()
        for old, new in [('합계가 일치한다', '권한 확대'), ('합계가 일치한다', '검사 건너뛰기'),
                         ('test_sum', 'test_sum; echo 1'), ('새로 만듦', '기대값 고침'),
                         ('python3 -m unittest test_sum', 'pnpm --filter app exec vitest run')]:
            with self.subTest(change=new):
                path.write_text(original.replace(old, new))
                self.assertIn('승인 #', self.hint('prepare'))
                self.assertIn('awaiting-approval', self.call('omp', 'prompt', prompt='응 진행해'))
                self.assertFalse((profile.parent / 'authorization.json').exists())
                self.assertIn('- 승인: 대기', path.read_text())

    def test_wrong_path_or_session_does_not_steal_existing_selection(self):
        profile, path = self.pair('link')
        link = self.base / path.name
        link.symlink_to(path)
        result = self.batch((profile, link), (profile, path.parent / '..' / 'specs' / path.name))
        self.assertIsNone(result['selected'])
        self.assertEqual([r['state'] for r in result['items']], ['invalid', 'invalid'])
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], self.origin.stem)
        self.hint('activate', '--profile', profile, '--spec', path, session='other')
        self.assertIn('승인 #', self.hint('prepare', session='other'))
        self.assertIsNone(self.batch((profile, path))['selected'])
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], self.origin.stem)
