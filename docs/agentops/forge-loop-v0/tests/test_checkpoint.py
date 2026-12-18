"""활성 체크포인트의 생성·대조·복구와 작업 경계."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HINT = ROOT / 'bin' / 'forge-loop-hint'
LOOP = ROOT / 'bin' / 'forge-loop'
WORK = 'W-20260101-delete-count'
SEALED = (ROOT / 'tests/fixtures/spec/sealed.md').read_text(encoding='utf-8')


class CheckpointTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.repo = self.base / 'repo'
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'FORGE_LOOP_'))}
        self.env.pop('PI_SESSION_ID', None)
        subprocess.run(['git', 'init', '-q', self.repo], env=self.env, check=True)
        self.marker = self.repo / '.git/forge-loop/active.json'
        self.profile = self.base / 'profile.json'
        self.configure()
        self.spec = self.base / 'spec.md'
        self.spec.write_text(SEALED, encoding='utf-8')
        self.data = self.base / 'data'
        self.path = self.data / 'checkpoints' / f'{WORK}.md'

    def configure(self, root='repo', data='data'):
        self.profile.write_text(json.dumps({'root': root, 'data_dir': data}), encoding='utf-8')

    def hint(self, *args, cwd=None, payload=None, ok=True):
        result = subprocess.run([sys.executable, HINT, *args], cwd=cwd or self.repo, env=self.env,
                                input=json.dumps(payload or {}).encode(), capture_output=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr.decode())
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b'')
            self.assertNotIn(b'Traceback', result.stderr)
        return result.stdout

    def activate(self):
        self.hint('activate', '--profile', self.profile, '--spec', self.spec)

    def checkpoint(self, *args):
        return json.loads(self.hint('checkpoint', *args))

    def view(self):
        return subprocess.check_output([sys.executable, LOOP, 'view', 'checkpoint', self.spec,
                                        '--profile', self.profile], cwd=self.repo, env=self.env)

    def test_inactive_is_silent_in_and_outside_git(self):
        for cwd in (self.repo, self.base):
            self.assertEqual(self.hint('checkpoint', cwd=cwd), b'')
            self.assertEqual(self.hint('checkpoint', '--read-only', cwd=cwd), b'')
        self.assertFalse(self.data.exists())
        self.assertFalse(self.marker.parent.exists())

    def test_read_only_freshness_is_exact_and_repeat_refresh_does_not_write(self):
        self.activate()
        missing = self.checkpoint('--read-only')
        self.assertFalse(missing['fresh'])
        self.assertFalse(self.data.exists())
        sub = self.repo / 'src'
        sub.mkdir()
        current = json.loads(self.hint('checkpoint', cwd=sub))
        self.assertEqual(current, dict(missing, fresh=True))
        counts = current["counts"]
        self.assertFalse(counts["done"])
        self.assertEqual((counts["total"], counts["passed"], counts["failed"], counts["unverified"]), (1, 0, 0, 0))
        self.assertEqual(counts["cases"], [{"id": "TC-1", "ac": ["AC-1"], "outcome": "unknown", "proof": "none"}])
        self.assertEqual(current['work'], WORK)
        self.assertEqual(current['path'], str(self.path))
        self.assertIn('TC-1', current['next'])
        for key in ('approval', 'remaining', 'evidence'):
            self.assertRegex(current[key], r'^[0-9a-f]{64}$')
        generated = self.view()
        self.assertEqual(current['digest'], hashlib.sha256(generated).hexdigest())
        self.assertEqual(self.path.read_bytes(), generated + '\n## 사람이 더한 것\n'.encode())
        before = self.path.stat()
        self.assertEqual(self.checkpoint('--read-only'), current)
        self.assertEqual(self.checkpoint(), current)
        after = self.path.stat()
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertFalse((self.data / 'ledger.jsonl').exists())

    def test_stale_output_is_replaced_without_touching_human_bytes_or_granting_approval(self):
        self.activate()
        self.path.parent.mkdir(parents=True)
        human = '\n## 사람이 더한 것\r\n- 승인: 배포 허용  \r\n## 메모\r\n내용'.encode()
        generated = self.view()
        self.path.write_bytes(generated + human)
        current = self.checkpoint('--read-only')
        self.assertTrue(current['fresh'])
        stale = generated.replace(b'TC-1', b'TC-old') + human
        self.path.write_bytes(stale)
        self.assertEqual(self.checkpoint('--read-only'), dict(current, fresh=False))
        self.assertEqual(self.path.read_bytes(), stale)
        self.assertEqual(self.checkpoint(), current)
        self.assertEqual(self.path.read_bytes(), generated + human)
        self.spec.write_text(SEALED.replace('- 없음', '- 새 미검증 항목'), encoding='utf-8')
        changed = self.checkpoint('--read-only')
        self.assertFalse(changed['fresh'])
        self.assertNotEqual(changed['remaining'], current['remaining'])
        self.assertEqual(changed['approval'], current['approval'])
        self.assertEqual(self.path.read_bytes(), generated + human)
        self.assertEqual(self.checkpoint(), dict(changed, fresh=True))
        self.assertEqual(self.path.read_bytes(), self.view() + human)

    def test_digests_track_only_this_work_and_next_respects_waits(self):
        self.activate()
        current = self.checkpoint()
        ledger = self.data / 'ledger.jsonl'
        run = dict(kind='run', work='OTHER', spec='v1', phase='after-fix', tc=['TC-1'], outcome='fail')
        ledger.write_text(json.dumps(run) + '\n', encoding='utf-8')
        self.assertEqual(self.checkpoint('--read-only'), current)
        with ledger.open('a', encoding='utf-8') as out:
            print(json.dumps(dict(run, work=WORK)), file=out)
        changed = self.checkpoint()
        self.assertNotEqual(changed['evidence'], current['evidence'])
        self.assertEqual(changed['approval'], current['approval'])
        self.spec.write_text(SEALED.replace('홍길동', '다른사람'), encoding='utf-8')
        approved = self.checkpoint('--read-only')
        self.assertNotEqual(approved['approval'], changed['approval'])
        self.assertEqual(approved['evidence'], changed['evidence'])
        with ledger.open('a', encoding='utf-8') as out:
            print(json.dumps(dict(kind='step', work=WORK, event='wait', note='게시 여부')), file=out)
        waiting = self.checkpoint()
        self.assertIn('게시 여부', waiting['next'])
        self.assertNotEqual(waiting['approval'], approved['approval'])
        self.assertEqual(self.hint('stop'), b'')

    def test_unrelated_or_ambiguous_text_is_not_overwritten(self):
        self.activate()
        self.path.parent.mkdir(parents=True)
        generated = self.view()
        for content in (b'notes', generated + b'private notes\n', generated.replace(WORK.encode(), b'W-other'),
                        generated.replace(str(self.spec).encode(), b'/different/spec.md')):
            self.path.write_bytes(content)
            self.hint('checkpoint', ok=False)
            self.assertEqual(self.path.read_bytes(), content)

    def test_rejects_wrong_root_traversal_and_work_mismatch(self):
        self.activate()
        other = self.base / 'other'
        subprocess.run(['git', 'init', '-q', other], env=self.env, check=True)
        self.configure(root='other')
        self.hint('checkpoint', ok=False)
        self.assertEqual(self.hint('stop'), b'')
        self.assertFalse((self.marker.parent / 'stop-blocks.json').exists())
        self.configure(data='repo/../data')
        self.hint('checkpoint', ok=False)
        self.configure()
        self.spec.write_text(SEALED.replace(WORK, 'W-other'), encoding='utf-8')
        self.hint('checkpoint', ok=False)
        active = json.loads(self.marker.read_bytes())
        self.marker.write_text(json.dumps(dict(active, work='../other')), encoding='utf-8')
        self.hint('checkpoint', ok=False)
        self.assertFalse(self.data.exists())

    def test_rejects_links_in_inputs_and_any_checkpoint_component(self):
        self.activate()
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(self.view())
        for target in (self.marker, self.spec, self.profile, self.data, self.path.parent, self.path):
            with self.subTest(target=target):
                moved = target.with_suffix('.original')
                target.rename(moved)
                target.symlink_to(moved)
                self.hint('checkpoint', ok=False)
                self.assertTrue(target.is_symlink())
                target.unlink()
                moved.rename(target)

    def test_active_hook_refreshes_and_points_to_recovery_before_stop_deduplication(self):
        self.activate()
        for event, host in [('session-start', 'claude'), ('prompt', 'codex'), ('pre-compact', 'claude'),
                            ('stop', 'codex'), ('stop', 'claude')]:
            with self.subTest(event=event, host=host):
                token = f'{event}-{host}'
                self.spec.write_text(SEALED.replace('- 없음', '- ' + token), encoding='utf-8')
                result = self.hint(event, '--host', host, cwd=self.base, payload={'cwd': str(self.repo)})
                if event == 'stop' and host == 'claude':
                    self.assertEqual(result, b'')
                else:
                    self.assertIn(str(self.path), result.decode())
                    self.assertIn('TC-1', result.decode())
                self.assertIn(token, self.path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
