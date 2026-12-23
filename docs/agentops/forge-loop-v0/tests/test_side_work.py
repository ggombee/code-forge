"""A live verification must leave the active work and pending decision intact."""
import json
import subprocess
import sys

from test_manual_delegation import ManualCase
from test_routing import HINT


class SideWorkTest(ManualCase):
    # tc: TC-1
    def setUp(self):
        super().setUp()
        self.side = self.pair('side', 'back')
        spec = self.side[1]
        spec.write_text(spec.read_text().replace('- 등급: 2', '- 등급: 1').replace('- 승인: 대기', '- 승인:'))

    def start(self, pair=None, cwd='back', session='example'):
        return subprocess.run([sys.executable, HINT, 'prepare', '--autopilot', '--side', *(pair or self.side)],
                              cwd=self.base / cwd, env=dict(self.env, PI_SESSION_ID=session),
                              capture_output=True, text=True)

    def step(self, *args):
        return json.loads(self.hint('advance', *args))

    def test_group_stays_bound_after_side_completion(self):
        drafts = [self.pair(name) for name in ('one', 'two')]
        for _, path in drafts:
            path.write_text(path.read_text().replace(self.request, '별도 결정이 필요한 동작'))
        batch = self.batch(*drafts)
        reply = '묶음 ' + self.decision(batch['decision'])
        result = self.start()
        self.assertTrue(json.loads(result.stdout)['autopilot'], result.stderr + result.stdout)
        self.assertEqual(self.step()['work'], self.side[1].stem)
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], drafts[-1][1].stem)
        self.assertFalse(self.step()['continue'])
        self.call('omp', 'prompt', prompt=reply)
        for _, path in drafts:
            self.assertIn('- 승인: OMP 사용자', path.read_text())

    def test_unapproved_or_same_workspace_cannot_replace_work(self):
        unapproved = self.pair('other', 'back')
        self.assertFalse(json.loads(self.start(unapproved).stdout)['autopilot'])
        first = self.pair('first')
        first[1].write_text(self.side[1].read_text().replace(self.side[1].stem, first[1].stem))
        self.assertEqual(self.start(first, 'front').returncode, 2)
        self.assertEqual(self.start(session='peer').returncode, 2)
        self.assertFalse(self.step()['continue'])
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], self.origin.stem)

    def test_changed_profile_or_prompt_cancels_without_touching_other_work(self):
        self.assertTrue(json.loads(self.start().stdout)['autopilot'])
        self.assertEqual(self.start().returncode, 2)
        profile, _ = self.side
        profile.write_text(profile.read_text() + '\n')
        self.assertFalse(self.step()['continue'])
        self.assertTrue(json.loads(self.start().stdout)['autopilot'])
        self.call('omp', 'prompt', prompt='지금 멈춰')
        self.assertFalse(self.step()['continue'])
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], self.origin.stem)
