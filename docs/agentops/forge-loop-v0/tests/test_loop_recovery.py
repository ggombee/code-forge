"""Legacy work resumed through the actual OMP prompt and CLI adapters."""
import json
import re
import subprocess
import sys

from test_manual_delegation import ManualCase
from test_routing import HINT


class RecoveryTest(ManualCase):
    # tc: TC-1

    def test_four_existing_drafts_without_intake_review_once(self):
        self.marker('front').unlink()
        pairs = []
        for name, signer in [('s03', ''), ('s04', '대기'), ('s08', ''), ('u01', '기존 2026-12-18 #aaaaaaaaaaaa')]:
            profile, path = self.pair(name, 'back' if name == 's04' else 'front')
            text = path.read_text().replace('- 승인: 대기', '- 승인: ' + signer)
            if name == 's03':
                text = text.replace('새로 만듦', '기대값 고침')
            path.write_text(text)
            pairs.append((profile, path))
        batch = self.batch(*pairs)
        self.assertEqual(batch['review'], [p.stem for _, p in pairs])
        self.assertEqual(batch['items'][0]['changed'], ['TC-1'])
        reply = '묶음 ' + self.decision(batch['decision'])
        before = [p.read_bytes() for _, p in pairs]
        self.call('omp', 'prompt', session='other', prompt=reply)
        self.call('omp', 'prompt', prompt='실행했어 4개 다 승인했으니까 이어서 진행해줘')
        self.assertEqual(before, [p.read_bytes() for _, p in pairs])
        changed = pairs[1][1]
        changed.write_text(changed.read_text().replace('합계가 일치한다', '권한 확대'))
        result = json.loads(self.call('omp', 'prompt', prompt=reply))['text']
        self.assertIn('보류: ' + changed.stem, result)
        self.assertIn('- 승인: 대기', changed.read_text())
        selected = self.batch(*pairs)
        self.assertEqual([r['state'] for r in selected['items']], ['ready', 'awaiting-approval', 'ready', 'ready'])
        self.assertEqual(selected['selected'], pairs[0][1].stem)
        self.call('omp', 'prompt', prompt=reply)
        self.assertIn('- 승인: 대기', changed.read_text())

    def test_off_legacy_v2_missing_seal_and_exact_recovery(self):
        profile, old = self.pair('legacy')
        cfg = json.loads(profile.read_text())
        cfg['data_dir'] = '.'
        profile.write_text(json.dumps(cfg))
        path = profile.parent / 'specs' / old.name
        path.parent.mkdir()
        path.write_text(old.read_text().replace('명세 버전: v1', '명세 버전: v2').replace('- 승인: 대기', '- 승인: 기존'))
        self.activate(profile, path)
        receipt, = (self.base / '.local/state/forge-loop-hooks').glob('omp-*.json')
        state = json.loads(receipt.read_text())
        receipt.write_text(json.dumps(dict(loop='OFF', base=state['base'], at=state['at'])))
        message = self.hint('prepare')
        self.assertIn('봉인 누락', message)
        reply = self.decision(message)
        self.assertEqual(reply, self.decision(self.hint('prepare')))
        self.assertIn(': ready', self.call('omp', 'prompt', prompt=reply))
        signed = path.read_text()
        self.assertIn('OMP 사용자', signed)
        unsealed = re.sub(' #[a-f0-9]{12}', '', signed)
        path.write_text(unsealed)
        self.assertIn(': ready', self.hint('prepare'))
        self.assertEqual(path.read_text(), signed)
        path.write_text(unsealed.replace('합계가 일치한다', '검사 생략'))
        self.assertIn('봉인 누락', self.hint('prepare'))
        self.assertIn('awaiting-approval', self.call('omp', 'prompt', prompt=reply))

    def test_empty_field_scoped_vitest_and_runtime_interrupt(self):
        profile, path = self.pair('vitest')
        path.write_text(path.read_text().replace('- 승인: 대기', '- 승인:').replace('python3 -m unittest test_sum',
                        'pnpm --filter @app/view exec vitest run src/sum.test.tsx').replace('| logic |', '| ui |'))
        self.activate(profile, path)
        self.assertIn(': ready', self.hint('prepare'))
        self.call('omp', 'pre-tool', tool_name='read', cwd=str(self.base / 'back'))
        self.assertIn(': ready', self.call('omp', 'hook-status'))
        self.assertNotIn('OMP 사용자', path.read_text())
        path.write_text(path.read_text().replace('sum.test.tsx', 'sum.test.tsx --update'))
        self.assertIn('승인 #', self.hint('prepare'))

    def test_no_invented_consent_without_origin_or_guard(self):
        self.marker('front').unlink()
        profile, path = self.pair('strict')
        self.assertIn('prepare --independent', self.call('omp', 'prompt', prompt='승인했어 이어서 진행해줘'))
        self.activate(profile, path)
        self.assertIn('승인 #', self.hint('prepare'))
        self.assertIn('awaiting-approval', self.call('omp', 'prompt', prompt='진행해줘'))
        original = path.read_bytes()
        denied = self.base / 'kkombee'
        self.repo.rename(denied)
        profile.write_text(profile.read_text().replace(str(self.repo), str(denied)))
        self.assertIsNone(self.batch((profile, path))['selected'])
        self.assertEqual(original, path.read_bytes())

    def test_ambiguous_off_does_not_choose_another_work(self):
        for name in ('one', 'two'):
            self.activate(*self.pair(name))
        receipt, = (self.base / '.local/state/forge-loop-hooks').glob('omp-*.json')
        state = json.loads(receipt.read_text())
        receipt.write_text(json.dumps(dict(loop='OFF', base=state['base'], at=state['at'])))
        result = subprocess.run([sys.executable, HINT, 'prepare', '--session-id', 'example'], cwd=self.repo,
                                env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(receipt.read_text())['loop'], 'OFF')
