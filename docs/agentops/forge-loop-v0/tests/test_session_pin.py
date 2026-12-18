import json
import subprocess
import sys

from test_autonomy import SessionCase
from test_routing import HINT

sys.path.insert(0, str(HINT.parents[1] / 'lib'))
from forge_loop import flow  # noqa: E402


class ManualSessionTest(SessionCase):
    # tc: TC-1
    def setUp(self):
        super().setUp()
        self.repo = self.base / 'front'
        self.root = self.repo / '.git/forge-loop'
        self.template = self.development()

    def manual(self, name):
        work = 'W-20261218-' + name
        folder = self.root / work
        folder.mkdir()
        spec = folder / (work + '.md')
        spec.write_text(self.template.read_text().replace(self.template.stem, work))
        profile = folder / 'profile.json'
        profile.write_text(json.dumps({'root': str(self.repo), 'approval': {'require_seal': True}}))
        return ('activate', '--spec', spec, '--profile', profile)

    def test_two_manual_tasks_and_approval_are_independent(self):
        left, right = self.manual('left'), self.manual('right')
        self.call('omp', 'prompt', cwd=str(self.repo), session='one', prompt='계속')
        self.hint(*left, session='one')
        self.hint(*right, session='two')
        offer = self.hint('prepare', session='one')
        answer = '승인 본인 #' + offer.split('승인 이름 #')[1][:12]
        self.call('omp', 'prompt', cwd=str(self.repo), session='two', prompt=answer)
        self.assertIn('- 승인: 대기', right[2].read_text())
        self.call('omp', 'prompt', cwd=str(self.repo), session='one', prompt=answer)
        self.assertEqual(json.loads(self.hint('status', '--json', session='one'))['state'], 'ready')
        peer = json.loads(self.hint('checkpoint', '--session-id', 'two', session='one'))
        self.assertEqual(peer['work'], right[2].stem)
        self.assertEqual(peer['counts']['state'], 'awaiting-approval')
        self.hint('deactivate', session='one')
        self.assertEqual(json.loads(self.hint('status', '--json', session='one'))['state'], 'off')
        self.assertIn(right[2].stem, self.hint('prepare', session='two'))

    def test_legacy_marker_requires_explicit_selection_and_cannot_be_stolen(self):
        args = self.manual('legacy')
        self.hint(*args, session='')
        self.assertEqual(json.loads(self.hint('status', '--json', session='new'))['state'], 'off')
        self.hint('deactivate', session='new')
        self.assertTrue((self.root / 'active.json').exists())
        self.hint(*args, session='one')
        self.assertFalse((self.root / 'active.json').exists())
        result = subprocess.run([sys.executable, HINT, *args, '--session-id', 'other'], cwd=self.repo,
                                env=self.env, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn(args[2].stem, self.hint('prepare', session='one'))

    def test_review_remains_required_without_assuming_a_prohibition(self):
        ready = {'done': False, 'reasons': ['따로 평가가 없다'], 'review': {'required': True, 'state': 'none'}}
        info = flow.next_info('W-1', {}, 'ready', ready, [], '평가', True)
        self.assertEqual(info['state'], 'verified')
        self.assertIn('하위 에이전트', info['next'])
        self.assertIn('구현자와 다른', info['next'])
