import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HINT = Path(__file__).resolve().parents[1] / 'bin/forge-loop-hint'


class RoutingCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'FORGE_LOOP_'))}
        self.env['HOME'] = str(self.base)
        self.env.pop('PI_SESSION_ID', None)
        for name in ('front', 'back'):
            subprocess.run(['git', 'init', '-q', self.base / name], env=self.env, check=True)

    def call(self, host, event, session='example', **payload):
        args = [sys.executable, HINT, event, '--host', host]
        if event == 'hook-status':
            args.extend(['--session-id', session])
        payload.setdefault('cwd', str(self.base))
        result = subprocess.run(args, cwd=self.base, env=self.env, text=True, check=True, capture_output=True,
                                input=json.dumps(dict(payload, session_id=session)))
        self.assertEqual(result.stderr, '')
        return result.stdout

    def marker(self, repo, host='omp', session='example'):
        name = host + '-' + hashlib.sha256(session.encode()).hexdigest()
        receipt = self.base / '.local/state/forge-loop-hooks' / (name + '.json')
        state = json.loads(receipt.read_text()) if receipt.exists() else {}
        return self.base / repo / '.git/forge-loop/sessions' / name / state.get('request', 'none') / 'active.json'

    def decision(self, offer):
        self.assertNotIn('승인 이름', offer)
        return '승인 #' + offer.split('승인 #')[1][:12]

    def development(self, mode='', domain='logic'):
        self.call('omp', 'prompt', prompt='front/src 계산 기능 추가해줘')
        path = Path(json.loads(self.marker('front').read_text())['spec'])
        text = path.read_text().replace('분류 전 보수적 기본값', '새 계산 기능')
        text = text.replace('- 승인: 대기', '- 승인: 대기\n' + mode)
        text = text.replace('\n## 사용자 시나리오',
            '| AC-1 | 계산 | 합계가 일치한다 | 요청 | 기계 |\n\n## 사용자 시나리오')
        text = text.replace('\n## 질문',
            f'| TC-1 | AC-1 | 합계 | 정상 | 단위 | python3 -m unittest | 구현 | 새로 만듦 | {domain} |\n\n## 질문')
        path.write_text(text)
        return path


class RoutingTest(RoutingCase):
    # tc: TC-1
    def test_plain_consent_after_review(self):
        path = self.development('- 승인 방식: 채팅 (일반)')
        for answer in ('응 진행해', '승인', '진행해줘'):
            original = path.read_text()
            offer = json.loads(self.call('omp', 'prompt', prompt='명세 보여줘'))['text']
            self.assertIn('응 진행해', offer)
            result = json.loads(self.call('omp', 'prompt', prompt=answer))['text']
            self.assertIn(': ready', result)
            self.assertIn('- 승인: OMP', path.read_text())
            path.write_text(original)

    # tc: TC-1
    def test_unknown_and_data_require_matching_code(self):
        path = self.development()
        for mode in ('', '- 승인 방식: 채팅 (일반)'):
            path.write_text(path.read_text().replace('| logic |', '| data |') if mode else path.read_text())
            if mode:
                path.write_text(path.read_text().replace('- 승인: 대기', '- 승인: 대기\n' + mode))
            original = path.read_text()
            def show():
                return json.loads(self.call('omp', 'prompt', prompt='명세 보여줘'))['text']
            offer = show()
            self.assertNotIn('응 진행해', offer)
            signed = self.decision(offer)
            self.call('omp', 'prompt', prompt='진행해줘')
            show()
            self.call('omp', 'prompt', prompt=signed)
            self.assertEqual(path.read_text(), original)
            self.assertIn(': ready', json.loads(self.call('omp', 'prompt', prompt=self.decision(show())))['text'])
            path.write_text(original)

    def test_chat_approval_is_bound_to_session_content_and_local_ui(self):
        self.call('omp', 'prompt', prompt='front/ui 버튼 추가해줘')
        active = json.loads(self.marker('front').read_text())
        path = Path(active['spec'])
        text = path.read_text().replace('- 승인: 대기',
            '- 승인: 대기\n- 승인 방식: 채팅 (로컬 UI)')
        text = text.replace('|---|---|---|---|---|\n',
            '|---|---|---|---|---|\n| AC-1 | 버튼 | 버튼 표시 | 요청 | 사람 |\n', 1)
        text = text.replace('|---|---|---|---|---|---|---|---|---|\n',
            '|---|---|---|---|---|---|---|---|---|\n'
            '| TC-1 | AC-1 | 화면 확인 | 사람 판정 | 사람 확인 | 브라우저 | 구현 | 새로 만듦 | ui |', 1)
        path.write_text(text)
        offer = json.loads(self.call('omp', 'prompt', prompt='명세 보여줘'))['text']
        signed = self.decision(offer)
        self.call('omp', 'prompt', session='other', prompt=signed)
        self.call('omp', 'prompt', prompt='> ' + signed)
        self.assertEqual(path.read_text(), text)
        path.write_text(text + '\n')
        self.call('omp', 'prompt', prompt=signed)
        self.assertIn('- 승인: 대기', path.read_text())
        path.write_text(text.replace('| ui |', '| logic |'))
        refused = self.call('omp', 'prompt', prompt='명세 보여줘')
        self.assertNotIn('승인 #', refused)
        self.call('omp', 'prompt', prompt=signed)
        self.assertIn('- 승인: 대기', path.read_text())
        path.write_text(text)
        signed = self.decision(json.loads(self.call('omp', 'prompt', prompt='명세 보여줘'))['text'])
        accepted = json.loads(self.call('omp', 'prompt', prompt=signed))['text']
        self.assertIn(': ready', accepted)
        self.assertIn('사용자 채팅 승인 기록 완료', accepted)
        saved = path.read_text()
        self.assertIn('- 승인: OMP 사용자 ', saved)
        receipts = self.base / '.local/state/forge-loop-hooks'
        records = [json.loads(file.read_text()).get('approval_record') for file in receipts.glob('omp-*.json')]
        approval, = [record for record in records if record]
        self.assertEqual(approval['source'], 'omp-user-prompt')
        self.assertEqual(approval['work'], active['work'])
        self.assertEqual(approval['nonce'], signed.split('#')[1])
        self.assertIn('#' + approval['seal'], saved)
        self.call('omp', 'prompt', prompt=signed)
        self.assertEqual(path.read_text(), saved)

    def test_claude_routes_pending_edit_not_question_or_other_session(self):
        self.assertIn('UNOBSERVED', self.call('claude', 'hook-status'))
        self.call('claude', 'session-start')
        self.assertIn('LOOP OFF', self.call('claude', 'hook-status'))
        self.call('claude', 'prompt', prompt='로그인 버그 고쳐줘')
        self.assertIn('WAIT_TARGET', self.call('claude', 'hook-status'))
        edit = dict(tool_name='Edit', tool_input={'file_path': str(self.base / 'front/src/x.ts')})
        self.call('claude', 'pre-tool', session='other', **edit)
        self.call('codex', 'pre-tool', **edit)
        self.assertFalse(list((self.base / 'front/.git/forge-loop').rglob('active.json')))
        output = self.call('claude', 'pre-tool', **edit)
        self.assertEqual(json.loads(output)['hookSpecificOutput']['permissionDecision'], 'deny')
        active = json.loads(self.marker('front', 'claude').read_text())
        self.assertIn(active['work'], self.call('claude', 'pre-compact'))
        self.assertIn(f"{active['work']}: invalid", self.call('claude', 'hook-status'))
        self.call('claude', 'prompt', prompt='back/src 구현 방법 설명해줘')
        self.call('claude', 'pre-tool', tool_name='Bash', tool_input={'command': 'cd back && pwd'})
        self.assertFalse(list((self.base / 'back/.git/forge-loop').rglob('active.json')))

    def test_codex_waits_for_single_worktree_and_keeps_private_request_out_of_receipt(self):
        text = self.call('codex', 'prompt', prompt='front/a back/b secret 기능 구현해줘')
        self.assertIn('LOOP WAIT_TARGET', text)
        self.call('codex', 'pre-tool', tool_name='apply_patch', tool_input={'input': '*** Add File: front/a\n*** Update File: back/b'})
        self.assertFalse(self.marker('front', 'codex').exists())
        self.assertFalse(self.marker('back', 'codex').exists())
        out = self.call('codex', 'pre-tool', tool_name='Bash', cwd=str(self.base / 'back'), tool_input={'command': 'pwd'})
        self.assertIn('invalid', out)
        self.assertTrue(self.marker('back', 'codex').exists())
        receipt = next((self.base / '.local/state/forge-loop-hooks').glob('codex-*.json'))
        self.assertNotIn('secret', receipt.read_text())

    def test_omp_explicit_and_deferred_worktree_and_link_rejection(self):
        route = json.loads(self.call('omp', 'prompt', prompt='front/src 오류 고쳐줘'))
        self.assertEqual(route['cwd'], str(self.base / 'front'))
        self.assertIn('invalid', route['text'])
        self.call('omp', 'prompt', prompt='결제 QA 진행해줘')
        (self.base / 'alias').symlink_to(self.base / 'back')
        for name in ('alias', '../back'):
            result = json.loads(self.call('omp', 'pre-tool', tool_name='bash', tool_input={'cwd': name}))
            self.assertTrue(result['pending'])
        self.assertFalse(self.marker('back').exists())
        out = json.loads(self.call('omp', 'pre-tool', tool_name='bash', tool_input={'command': 'cd back && npm test'}))
        self.assertTrue(out['routed'] and out['block'])
        self.assertEqual(out['cwd'], str(self.base / 'back'))
