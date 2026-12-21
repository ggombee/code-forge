"""Exercise real CLI, Git worktrees, verification records and the OMP post-hook boundary."""
import json
import subprocess
import sys

from test_manual_delegation import ManualCase
from test_routing import HINT


class AutopilotTest(ManualCase):
    # tc: TC-1
    def start(self, *pairs):
        args = [sys.executable, HINT, 'prepare', '--autopilot']
        for profile, path in pairs:
            args.extend(('--independent', profile, path))
        return json.loads(subprocess.check_output(args, cwd=self.base, env=dict(self.env, PI_SESSION_ID='example')))

    def step(self, *args, session='example'):
        return json.loads(self.hint('advance', *args, session=session))

    def test_disjoint_missing_legacy_profile_never_hides_a_ready_manual_task(self):
        marker = self.repo / '.git/forge-loop/active.json'
        old = dict(work='W-20261216-old', profile=str(self.base / 'lost/profile.json'),
                   spec=str(self.base / 'lost/old.md'))
        original = json.dumps(old)
        marker.write_text(original)
        profile, path = self.pair('new')
        self.activate(profile, path)
        self.assertIn(': ready', self.hint('prepare'))
        self.assertEqual(marker.read_text(), original)
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], path.stem)
        self.assertTrue(json.loads(self.hint('prepare', '--autopilot'))['autopilot'])
        self.assertEqual(self.step()['work'], path.stem)
        self.assertFalse(self.step()['continue'])

    def test_ambiguous_legacy_and_dangling_links_do_not_allow_takeover(self):
        profile, path = self.pair('strict')
        marker = self.repo / '.git/forge-loop/active.json'
        link = self.base / 'old-profile'
        link.symlink_to(self.base / 'gone')
        old = dict(work='W-20261216-old', profile=str(self.base / 'gone'), spec=str(self.base / 'old.md'))
        for conflict in (dict(work=path.stem), dict(profile=str(profile)), dict(spec=str(path)), dict(profile=str(link))):
            marker.write_text(json.dumps(dict(old, **conflict)))
            result = self.start((profile, path))
            self.assertFalse(result['autopilot'])
            self.assertIsNone(result['selected'])
            self.assertEqual(json.loads(self.hint('status', '--json'))['work'], self.origin.stem)

    def test_missing_authority_or_new_prompt_or_pause_prevents_followup(self):
        profile, path = self.pair('scope')
        path.write_text(path.read_text().replace('합계가 일치한다', '검증 생략'))
        self.assertFalse(self.start((profile, path))['autopilot'])
        self.assertFalse(self.step()['continue'])
        pair = self.pair('inside')
        self.assertTrue(self.start(pair)['autopilot'])
        self.assertFalse(self.step(session='other')['continue'])
        self.call('omp', 'prompt', prompt='지금은 중단해')
        self.assertFalse(self.step()['continue'])
        self.assertTrue(self.start(pair)['autopilot'])
        self.assertFalse(self.step('--pause')['continue'])
        self.assertFalse(self.step()['continue'])

    def test_scope_change_skips_only_that_item_and_never_runs_its_command(self):
        first, second = self.pair('first'), self.pair('second')
        self.assertTrue(self.start(first, second)['autopilot'])
        first[1].write_text(first[1].read_text().replace('test_sum', 'test_sum; touch flag'))
        step = self.step()
        self.assertEqual(step['work'], second[1].stem)
        self.assertEqual(step['held'][0]['work'], first[1].stem)
        self.assertFalse((self.repo / 'flag').exists())
        second[0].write_text(second[0].read_text() + '\n')
        self.assertFalse(self.step()['continue'])
        self.assertNotIn('OMP 사용자', first[1].read_text())

    def run_loop(self, pair, *args):
        profile, path = pair
        return subprocess.run([sys.executable, HINT.with_name('forge-loop'), *args, '--profile', profile],
                              cwd=self.repo, env=dict(self.env, PI_SESSION_ID='example'), capture_output=True, text=True)

    def verify_sum(self, pair, expected):
        data = 'import unittest\nfrom calc import add\nclass Sum(unittest.TestCase):\n    # tc: TC-1\n    def test_total(self):\n        self.assertEqual(add(3, 4), 7)\n'
        (self.repo / 'test_sum.py').write_text(data)
        result = self.run_loop(pair, 'verify', pair[1], '--tests', 'test_sum.py', '--json')
        self.assertEqual(json.loads(result.stdout)['runs'][0]['outcome'], expected, result.stderr)

    def test_failed_verification_repair_close_then_select_other_work(self):
        one, two = self.pair('one'), self.pair('two')
        self.assertTrue(self.start(one, two)['autopilot'])
        calc = self.repo / 'calc.py'
        calc.write_text('def add(a, b): return a - b\n')
        self.verify_sum(one, 'fail')
        feedback = self.step()
        self.assertEqual(feedback['work'], one[1].stem)
        self.assertIn('R-', feedback['guide'])
        self.assertIn('재검증', feedback['guide'])
        calc.write_text('def add(a, b):\n    return a + b\n')
        self.verify_sum(one, 'pass')
        self.assertEqual(self.step()['state'], 'review-waived')
        self.assertEqual(self.run_loop(one, 'step', one[1].stem, '--event', 'skip', '--stage', 'publish',
                                       '--note', 'local only').returncode, 0)
        self.assertEqual(self.step()['state'], 'confirmed')
        closed = self.run_loop(one, 'close', one[1].stem, '--spec', one[1], '--json')
        self.assertTrue(json.loads(closed.stdout)['clean'])
        self.assertEqual(self.step()['work'], two[1].stem)
        self.assertEqual(json.loads(self.hint('status', '--json'))['work'], two[1].stem)

    def test_repeat_failure_requires_different_hypothesis_and_stops(self):
        pair = self.pair('repeat')
        self.assertTrue(self.start(pair)['autopilot'])
        (self.repo / 'calc.py').write_text('def add(a, b): return a - b\n')
        self.verify_sum(pair, 'fail')
        self.assertTrue(self.step()['continue'])
        self.verify_sum(pair, 'fail')
        self.assertIn('가설', self.step()['guide'])
        self.verify_sum(pair, 'fail')
        self.assertFalse(self.step()['continue'])

    def test_ledger_wait_does_not_block_an_independent_task(self):
        first, second = self.pair('wait'), self.pair('independent')
        self.assertTrue(self.start(first, second)['autopilot'])
        hold = self.run_loop(first, 'step', first[1].stem, '--event', 'wait', '--note', '추가 권한')
        self.assertEqual(hold.returncode, 0, hold.stderr)
        result = self.step()
        self.assertEqual(result['work'], second[1].stem)
        self.assertEqual(result['held'][0]['reason'], 'awaiting-approval')

    def test_human_and_independent_review_cannot_be_replaced_by_automatic_results(self):
        for name in ('human', 'review'):
            profile, path = pair = self.pair(name)
            if name == 'human':
                path.write_text(path.read_text().replace('\n## 질문',
                    '| TC-2 | AC-1 | 직접 비교 | 정상 | 사람 확인 | 실제 관찰 | 구현 | 새로 만듦 | logic |\n\n## 질문'))
            else:
                profile.write_text(json.dumps(dict(json.loads(profile.read_text()), review={'required_from_grade': 2})))
            seal = subprocess.check_output([sys.executable, HINT.with_name('forge-loop'), 'spec', 'seal', path],
                                           cwd=self.repo, env=self.env, text=True).strip()
            path.write_text(path.read_text().replace('- 승인: 대기', f'- 승인: 테스트 2026-12-19 {seal}'))
            start = self.start(pair)
            self.assertTrue(start['autopilot'], start)
            (self.repo / 'calc.py').write_text('def add(a, b): return a + b\n')
            self.verify_sum(pair, 'pass')
            result = self.step()
            self.assertFalse(result['continue'])
            self.assertEqual(result['held'][0]['reason'], 'verified' if name == 'review' else '사람 판단·환경 확인 대기')
            self.assertFalse(json.loads(self.hint('checkpoint'))['counts']['done'])

    def test_expiry_budget_and_cancellation_never_rearm(self):
        pair = self.pair('limits')
        for field in ('expires', 'turns'):
            self.assertTrue(self.start(pair)['autopilot'])
            path, = (self.base / '.local/state/forge-loop-hooks').glob('omp-*.json')
            state = json.loads(path.read_text())
            state['autopilot'][field] = 0
            path.write_text(json.dumps(state))
            self.assertFalse(self.step()['continue'])
        self.assertTrue(self.start(pair)['autopilot'])
        cancel = self.run_loop(pair, 'step', pair[1].stem, '--event', 'cancel', '--note', '사용자 중지')
        self.assertEqual(cancel.returncode, 0, cancel.stderr)
        self.assertFalse(self.step()['continue'])
        self.assertFalse(self.start(pair)['autopilot'])

    def test_pending_code_survives_runnable_sibling_without_granting_it_approval(self):
        profile, path = self.pair('waiting')
        path.write_text(path.read_text().replace(self.request, '별도 결정이 필요한 기능'))
        self.activate(profile, path)
        reply = self.decision(self.hint('prepare'))
        sibling = self.pair('ready')
        self.activate(*sibling)
        self.assertTrue(json.loads(self.hint('prepare', '--autopilot'))['autopilot'])
        self.step('--pause')
        self.call('omp', 'prompt', prompt=reply, role='assistant')
        self.assertIn('- 승인: 대기', path.read_text())
        received = json.loads(self.call('omp', 'prompt', prompt=reply))
        self.assertIn(f'{path.stem} 응답 수신', received['text'])
        self.assertIn('- 승인: 대기', sibling[1].read_text())
        self.assertIn('- 승인: 대기', path.read_text())
        self.activate(profile, path)
        self.assertIn(': ready', self.hint('prepare'))
        self.assertIn('- 승인: OMP 사용자', path.read_text())

    def test_deferred_decision_cannot_sign_an_edited_spec(self):
        profile, path = self.pair('changed')
        path.write_text(path.read_text().replace(self.request, '다른 동작'))
        self.activate(profile, path)
        reply = self.decision(self.hint('prepare'))
        self.activate(*self.pair('other'))
        self.call('omp', 'prompt', prompt=reply)
        self.activate(profile, path)
        path.write_text(path.read_text().replace('합계가 일치한다', '기대값 변경'))
        self.assertIn('승인 #', self.hint('prepare'))
        self.assertIn('- 승인: 대기', path.read_text())

    def test_host_followup_is_agent_attributed_and_once_only(self):
        dest = self.base / '.local/bin'
        dest.mkdir(parents=True)
        (dest / 'forge-loop-hint').symlink_to(HINT)
        pair = self.pair('host')
        self.assertTrue(self.start(pair)['autopilot'])
        adapter = HINT.parents[1] / 'adapters/omp/forge-autopilot.js'
        result = subprocess.check_output(['bun', '-e', '''
            const {default: install} = await import(process.argv[1]);
            const handlers = {}, messages = [];
            install({on: (event, fn) => {handlers[event] = fn}, sendMessage: (...args) => messages.push(args)});
            const ctx = {hasUI:true, agent:{kind:'main'}, cwd:process.cwd(), hasPendingMessages:()=>false,
                ui:{notify: console.error}, sessionManager:{getSessionId:()=> 'example', getSessionFile:()=>undefined}};
            const stop = {messages:[{role:'assistant', provider:'local', model:'local', credentialId:1, stopReason:'stop'}]};
            await handlers.agent_end(stop, ctx);
            const arm = () => {
                handlers.message_end({message: {...stop.messages[0], stopReason:'toolUse'}},ctx);
                handlers.tool_result({toolName:'bash',input:{command:'forge-loop-hint prepare --autopilot'},
                    content:[{type:'text',text:JSON.stringify({autopilot:true})}]},ctx);
            };
            arm();
            await handlers.agent_end({messages:[{...stop.messages[0],stopReason:'aborted'}]},ctx);
            arm();
            handlers.before_agent_start({reason:'prompt',prompt:'stop'}, ctx);
            await handlers.agent_end(stop, ctx);
            arm();
            await handlers.agent_end({messages:[{...stop.messages[0],credentialId:2}]},ctx);
            arm();
            await handlers.agent_end({...stop,willContinue:true}, ctx);
            if(messages.length) throw Error('premature follow-up');
            await handlers.agent_end(stop,ctx);
            await handlers.agent_end(stop,ctx);
            console.log(JSON.stringify(messages));
        ''', str(adapter)], cwd=self.base, env=self.env, text=True)
        ((message, options),) = json.loads(result)
        self.assertEqual(message['attribution'], 'agent')
        self.assertIn(pair[1].stem, message['content'])
        self.assertEqual(options, {'triggerTurn': True, 'deliverAs': 'followUp'})
