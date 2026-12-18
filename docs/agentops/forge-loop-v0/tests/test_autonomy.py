"""Exercise real prompt, approval, status, verification and closure boundaries."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

import test_cli
from test_routing import HINT, RoutingCase


class SessionCase(RoutingCase):
    request = 'front/src 계산 기능 추가해줘'

    def hint(self, *args, session='example'):
        return subprocess.check_output([sys.executable, HINT, *args], cwd=self.base / 'front', text=True,
                                       env=dict(self.env, PI_SESSION_ID=session))

    def local(self):
        path = self.development()
        text = path.read_text().replace('사용자 요청의 범위와 인수 조건 확정 전', self.request)
        text = text.replace('새 계산 기능', '로컬 로직: 두 수의 합계').replace('계산 | 합계', self.request + ' | 합계')
        path.write_text(text.replace('python3 -m unittest |', 'python3 -m unittest test_sum |'))
        return path


class PolicyTest(SessionCase):
    # tc: TC-1
    def test_local_request_runs_without_creating_consent(self):
        path = self.local()
        original = path.read_bytes()
        self.assertIn(': ready', self.hint('prepare'))
        self.assertIn(': ready', self.call('omp', 'hook-status'))
        self.assertNotIn('승인 이름', json.loads(self.call('omp', 'prompt', prompt='계속'))['text'])
        self.assertEqual(path.read_bytes(), original)
        self.assertNotIn('approval_record', next((self.base / '.local/state/forge-loop-hooks').glob('*.json')).read_text())

    def test_unsafe_or_unbound_spec_requires_review(self):
        path = self.local()
        text = path.read_text()
        for old, new in [('합계가 일치한다', '권한 변경'), ('로컬 로직: 두 수의 합계', '미분류'),
                         ('새로 만듦', '기대값 고침'), ('test_sum |', 'test_sum && echo other |'),
                         ('| logic |', '| data |'), (self.request, '정렬 기능 추가해줘'),
                         ('| 단위 |', '| 통합 |'), ('| 구현 |', '| 구현, PR |')]:
            with self.subTest(new=new):
                path.write_text(text.replace(old, new))
                self.assertEqual(json.loads(self.hint('status', '--json'))['state'], 'awaiting-approval')
        path.write_text(text.replace('\n## 제약', '| Q1 | 예 | 반올림 규칙은? | | |\n\n## 제약'))
        self.assertIn(': blocked', self.hint('prepare'))
        path.write_text(text)
        profile = path.parent / 'profile.json'
        cfg = json.loads(profile.read_text())
        cfg['approval']['required_from_grade'] = 0
        profile.write_text(json.dumps(cfg))
        self.assertIn('승인 이름 #', self.hint('prepare'))

    def test_offer_without_review_prompt_rejects_changed_content(self):
        path = self.development()
        offer = self.hint('prepare')
        answer = '승인 본인 #' + offer.split('승인 이름 #')[1][:12]
        path.write_text(path.read_text().replace('합계가 일치한다', '합계는 4다'))
        replacement = json.loads(self.call('omp', 'prompt', prompt=answer))['text']
        self.assertIn('awaiting-approval', replacement)
        self.assertIn('- 승인: 대기', path.read_text())
        answer = '승인 본인 #' + replacement.split('승인 이름 #')[1][:12]
        self.assertIn(': ready', json.loads(self.call('omp', 'prompt', prompt=answer))['text'])


class IsolationTest(SessionCase):
    # tc: TC-2
    def test_parallel_identical_requests_cannot_share_drafts_or_consent(self):
        def start(session):
            self.call('omp', 'prompt', session=session, prompt=self.request)
            return json.loads(self.marker('front', session=session).read_text())
        with ThreadPoolExecutor(2) as pool:
            first, other = pool.map(start, ('example', 'two'))
        self.assertNotEqual(first['work'], other['work'])
        self.assertNotEqual(first['profile'], other['profile'])
        self.assertEqual(first, start('example'))
        path = self.development('- 승인 방식: 채팅 (일반)')
        self.assertIn('응 진행해', self.hint('prepare'))
        refused = self.call('omp', 'prompt', session='two', prompt='재개 ' + first['work'])
        self.assertIn('재개할 수 없는', json.loads(refused)['text'])
        self.call('omp', 'prompt', session='two', prompt='승인')
        self.assertIn('- 승인: 대기', path.read_text())
        self.assertIn(': ready', json.loads(self.call('omp', 'prompt', prompt='승인'))['text'])
        self.assertIn('- 승인: 대기', Path(other['spec']).read_text())
        selected = json.loads(self.hint('status', '--json'))
        self.assertEqual(selected['state'], 'ready')
        peer = json.loads(self.hint('checkpoint', session='two'))
        self.assertEqual(peer['work'], other['work'])
        self.assertEqual(peer['counts']['state'], 'invalid')

    def test_new_request_and_resume_do_not_replay_an_offer(self):
        path = self.development('- 승인 방식: 채팅 (일반)')
        self.hint('prepare')
        self.call('omp', 'prompt', prompt='front/src 결제 기능 추가해줘')
        second = json.loads(self.marker('front').read_text())
        self.assertNotEqual(second['work'], path.stem)
        self.call('omp', 'prompt', prompt='재개 ' + path.stem)
        self.call('omp', 'prompt', prompt='승인')
        self.assertIn('- 승인: 대기', path.read_text())
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], path.stem)
        self.assertTrue(Path(second['spec']).is_file())


class LifecycleTest(SessionCase):
    # tc: TC-3
    def test_close_failure_preserves_selection_success_clears_only_selected_task(self):
        path = self.local()
        repo = self.base / 'front'
        own = self.marker('front')
        self.call('omp', 'prompt', session='two', prompt=self.request)
        other = self.marker('front', session='two')
        original = other.read_bytes()
        legacy = repo / '.git/forge-loop/active.json'
        legacy.write_bytes(original)
        self.assertIn('block', self.call('omp', 'stop'))
        self.assertFalse(self.call('omp', 'stop'))
        self.assertFalse((other.parent / 'stop-blocks.json').exists())
        def run(*args):
            return test_cli.run_cli(*args, '--profile', path.parent / 'profile.json', cwd=repo)
        close = ('close', path.stem, '--spec', path, '--json')
        self.assertEqual(run(*close).returncode, 2)
        self.assertTrue(own.is_file())
        (repo / 'calc.py').write_text('def add(a, b):\n    return a + b\n')
        (repo / 'test_sum.py').write_text('import unittest\nfrom calc import add\nclass Sum(unittest.TestCase):\n'
                                           '    # tc: TC-1\n    def test_sum(self):\n        self.assertEqual(add(2, 3), 5)\n')
        done = run('verify', path, '--tests', 'test_sum.py', '--json')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        run('step', path.stem, '--event', 'skip', '--stage', 'publish', '--note', 'local only').check_returncode()
        self.assertTrue(json.loads(run(*close).stdout)['clean'])
        self.assertFalse(own.exists())
        self.assertFalse((own.parent / 'stop-blocks.json').exists())
        self.assertEqual(json.loads(self.hint('status', '--json'))['state'], 'off')
        self.assertEqual(legacy.read_bytes(), original)
        self.assertEqual(other.read_bytes(), original)
        self.assertEqual(json.loads(self.hint('status', '--json', session='two'))['state'], 'invalid')

    def test_activation_cannot_replace_an_unrelated_legacy_task(self):
        repo = self.base / 'front'
        self.call('claude', 'prompt', session='', cwd=str(repo), prompt='이전 기능 추가해줘')
        marker = repo / '.git/forge-loop/active.json'
        original = marker.read_bytes()
        path = self.local()
        result = subprocess.run([sys.executable, HINT, 'activate', '--profile', path.parent / 'profile.json',
                                 '--spec', path], cwd=repo, env=self.env, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(marker.read_bytes(), original)

    def test_upgrade_prepares_legacy_offer_without_a_user_review_turn(self):
        repo = self.base / 'front'
        old = self.development()
        marker = json.loads(self.marker('front').read_text())
        folder = repo / '.git/forge-loop'
        target = folder / old.stem
        target.mkdir()
        (target / old.name).write_bytes(old.read_bytes())
        (target / 'profile.json').write_text(json.dumps({
            'root': str(repo), 'data_dir': 'data', 'approval': {'require_seal': True, 'required_from_grade': 2}}))
        marker = dict(work=old.stem, spec=str(target / old.name), profile=str(target / 'profile.json'))
        (folder / 'active.json').write_text(json.dumps(marker))
        receipt, = (self.base / '.local/state/forge-loop-hooks').glob('omp-*.json')
        state = json.loads(receipt.read_text())
        # The prior host stored only the launch directory hash and ACTIVE, not a work ID.
        import hashlib
        state = dict(at=state['at'], loop='ACTIVE', base=hashlib.sha256(str(repo).encode()).hexdigest())
        receipt.write_text(json.dumps(state))
        offer = self.hint('prepare')
        self.assertIn('승인 이름 #', offer)
        self.assertIn('- 승인: 대기', Path(marker['spec']).read_text())
        answer = '승인 본인 #' + offer.split('승인 이름 #')[1][:12]
        result = json.loads(self.call('omp', 'prompt', cwd=str(repo), prompt=answer))
        self.assertIn(': ready', result['text'])

    def test_without_session_never_claims_a_scoped_draft(self):
        path = self.local()
        result = self.call('claude', 'prompt', session='', cwd=str(self.base / 'front'), prompt=self.request)
        self.assertIn('invalid', result)
        self.assertNotIn(str(path), result)
        self.assertIn(': ready', self.call('omp', 'hook-status'))
