import json
from pathlib import Path
from test_autonomy import SessionCase


class DelegationTest(SessionCase):
    # tc: TC-1
    request = 'front/src 목록 렌더링 리팩터링 해줘'

    def parent(self):
        self.call('omp', 'prompt', prompt=self.request)
        path = Path(json.loads(self.marker('front').read_text())['spec'])
        text = path.read_text().replace('사용자 요청의 범위와 인수 조건 확정 전', self.request)
        text = text.replace('분류 전 보수적 기본값', '표시 동작 유지')
        text = text.replace('\n## 사용자 시나리오', ''.join(
            f'| AC-{i} | {self.request} | 표시 {i} | 요청 | 기계 |\n' for i in (1, 2)) + '\n## 사용자 시나리오')
        path.write_text(text.replace('\n## 질문', ''.join(
            f'| TC-{i} | AC-{i} | 표시 {i} | 정상 | 통합 | python3 -m unittest test_list{i} | 구현 | 새로 만듦 | logic |\n'
            for i in (1, 2)) + '\n## 질문'))
        return path

    def child(self, parent, name):
        work = 'W-20261218-' + name
        folder = self.base / 'front/.git/forge-loop' / work
        folder.mkdir()
        profile = folder / 'profile.json'
        cfg = json.loads((parent.parent / 'profile.json').read_text())
        del cfg['approval']['local_request']
        profile.write_text(json.dumps(cfg))
        child = folder / (work + '.md')
        child.write_text(''.join(line for line in parent.read_text().replace(parent.stem, work).splitlines(True)
                                 if not line.startswith(('| AC-2', '| TC-2'))))
        self.hint('activate', '--profile', profile, '--spec', child)
        return child

    def test_delegated_without_signature_and_pinned_until_criteria_change(self):
        path = self.parent()
        self.assertIn(': ready', self.hint('prepare'))
        self.assertIn('- 승인: 대기', path.read_text())
        info = json.loads(self.hint('status', '--json'))
        self.assertEqual(info['authorization']['type'], 'delegated')
        path.write_text(path.read_text().replace('표시 1', '새 기준'))
        self.assertIn('승인 #', self.hint('prepare'))
        self.assertEqual(json.loads(self.hint('status', '--json'))['state'], 'awaiting-approval')

    def test_only_matching_subsets_inherit_and_parent_drift_revokes(self):
        parent = self.parent()
        self.hint('prepare')
        bad = self.child(parent, 'outside')
        bad.write_text(bad.read_text().replace('test_list1', 'test_other'))
        self.assertIn('승인 #', self.hint('prepare', '--parent', parent.stem))
        self.child(parent, 'inside')
        self.assertIn(': ready', self.hint('prepare', '--parent', parent.stem))
        info = json.loads(self.hint('status', '--json'))
        self.assertEqual(info['authorization']['parent_work'], parent.stem)
        parent.write_text(parent.read_text().replace('표시 2', '새 기준'))
        self.assertEqual(json.loads(self.hint('status', '--json'))['state'], 'awaiting-approval')

    def test_risk_command_and_changed_expectations_do_not_delegate(self):
        path = self.parent()
        original = path.read_text()
        for before, after in [('표시 1', '권한 변경'), ('새로 만듦', '기대값 고침'), ('test_list1', 'test_list1 && echo 1'),
                              (self.request, '다른 기능 구현해줘')]:
            path.write_text(original.replace(before, after))
            self.assertIn('승인 #', self.hint('prepare'))
            self.assertFalse((path.parent / 'authorization.json').exists())
