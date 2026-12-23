"""Bind a pending request to an explicit descendant worktree. Never enumerate repositories."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import time

from . import activation, checkpoint, entry
from .spec import fingerprint, lint_spec, parse_spec


_CHAT_MODE = '- 승인 방식: 채팅 (로컬 UI)'
_GENERAL = '- 승인 방식: 채팅 (일반)'
_REVIEW = {'명세 보여줘', '명세 확인', '승인 요청'}
_AGREE = {'응 진행해', '응 진행해줘', '응 그렇게 진행해줘', '승인', '진행해줘'}
_RISK = re.compile(r'권한|인증|계정|보안|승인|결제|요금|삭제|배포|전송|마이그레이션|설정|공용|'
                   r'위험|미분류|분류 전|기대값 고침|auth|permission|security|deploy|delete|migration|payment', re.I)
_WAITING = re.compile(r'^- 승인: 대기[ \t]*$', re.M)
_CONFIRM = re.compile(r'승인 ([가-힣A-Za-z][가-힣A-Za-z ._-]{0,49}) #([0-9a-f]{12})')


def _chat_approval(state, active, folder, prompt):
    """Record workflow consent only. Tool, Git and account permissions remain independent."""
    if not active or not folder:
        return None, ''
    path = Path(active['spec'])
    # Only host-generated work directories; no alternate specs or symlink targets.
    if path != Path(folder) / active['work'] / f"{active['work']}.md" or path.resolve() != path:
        return None, ''
    with path.open('rb') as stream:
        raw = stream.read()
        revision = os.fstat(stream.fileno()).st_ctime_ns
    text = raw.decode('utf-8')
    header = text.split('\n## ', 1)[0].splitlines()
    modes = [line for line in header if line.startswith('- 승인 방식:')]
    if modes not in ([], [_CHAT_MODE], [_GENERAL]) or len(_WAITING.findall(text)) != 1 or sum(
            line.startswith('- 승인:') for line in header) != 1:
        return None, ''
    spec = parse_spec(text)
    cases = spec.get('tcs') or []
    meta = spec['meta']
    if (meta['grade'] != 2 or not cases or not isinstance(prompt, str)
            or lint_spec(spec, require_seal=True, approval_from_grade=2)['status'] != 'draft'):
        return None, ''
    fresh = all(tc['when'] == ['impl'] and tc['row'] == 'new' for tc in cases)
    if modes == [_CHAT_MODE] and (not fresh or any(
            tc['kind'] != 'human' or tc['domain'] != 'ui' for tc in cases)):
        return None, ''
    general = (modes == [_GENERAL] and fresh and meta['grade_reason'].strip()
               and all(tc['domain'] == 'logic' and tc['kind'] == 'unit' for tc in cases)
               and not _RISK.search('\n'.join(line for line in text.splitlines()
                   if not line.startswith(('- 승인:', '- 승인 방식:'))
                   and line not in ('- 바꾸면 안 되는 것: 기존 승인 범위',
                                    '- 사람 승인이 필요한 동작: 기존 권한을 넘는 작업'))))
    seal = fingerprint(spec)
    offer = {'work': active['work'], 'seal': seal, 'digest': hashlib.sha256(raw).hexdigest(),
             'revision': revision, 'path': str(path)}
    reply = prompt.strip()
    decision = _CONFIRM.fullmatch(reply)
    plain = general and reply in _AGREE
    if (decision or plain) and (state.get('approval_offer') != offer or (decision and decision[2] != seal)):
        return None, ' 이 세션에서 확인한 명세와 승인 코드가 다릅니다. 명세를 다시 확인하세요.'
    if decision or plain:
        name = decision[1].strip() if decision else 'OMP 사용자'
        line = f'- 승인: {name} {time.strftime("%Y-%m-%d")} #{seal}'
        approved = _WAITING.sub(lambda _: line, text, count=1)
        if lint_spec(parse_spec(approved), require_seal=True, approval_from_grade=2)['status'] != 'ready':
            return None, ' 채팅 승인 기록을 검증하지 못했습니다.'
        with activation.locked(folder):
            if (checkpoint.active_for(folder) != active or path.is_symlink()
                    or path.stat().st_ctime_ns != revision or path.read_bytes() != raw):
                return None, ' 명세가 바뀌었습니다. 새 명세를 확인하세요.'
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(approved.encode('utf-8'))
            os.replace(tmp.name, path)
        return dict(offer, source='omp-user-prompt', approved_at=int(time.time())), f' 사용자 채팅 승인 기록 완료: {active["work"]} #{seal}.'
    if reply not in _REVIEW:
        return None, ' 채팅 승인을 원하면 `명세 보여줘`를 입력하세요.'
    options = '`응 진행해` 또는 ' if general else ''
    return offer, (f' 명세 {active["work"]}: {meta["goal"]} — {path}. 사용자에게 명세와 코드를 보여주세요.'
                   f' 확인 후 다음 메시지로 {options}`승인 이름 #{seal}`을 입력하세요.'
                   ' 이 승인은 계정·전송·배포·삭제·권한 변경에 사용할 수 없습니다.')


def _receipt(host, session):
    digest = hashlib.sha256(session.encode()).hexdigest()
    return Path.home() / '.local/state/forge-loop-hooks' / f'{host}-{digest}.json'


def _read(path):
    if path.is_symlink() or not path.is_file():
        return {}
    return activation.load_json(str(path), {})


def health(host, session):
    state = _read(_receipt(host, session))
    if not state:
        return 'HOOK UNOBSERVED'
    return f"HOOK SEEN · LOOP {state['loop']} · {state['event']} · {max(0, int(time.time()) - state['at'])}s ago"


def _target(base, raw):
    if not isinstance(raw, str) or not raw or '\0' in raw or '://' in raw:
        return None
    path = base / raw
    if '..' in path.parts or 'kkombee' in path.parts or '.git' in path.parts or base not in path.parents or len(raw) > 1024:
        return None
    if path.resolve() != path:
        return None
    while path != base:
        git = path / '.git'
        if not git.is_symlink() and git.exists() and activation.state_dir(str(path)):
            return path
        path = path.parent
    return None


def _prompt_paths(text):
    # Explicit paths only. A bare noun must not become a repository lookup.
    for token in re.findall(r'`([^`]+)`|(?:^|\s)([^\s`]+)', text.split('\n', 1)[0][:4096]):
        value = (token[0] or token[1]).rstrip(',:')
        if '/' in value or token[0] or value.endswith('에서'):
            yield value.removesuffix('에서')


def _tool_paths(payload):
    data = payload.get('tool_input') or {}
    if not isinstance(data, dict):
        return
    for field in ('file_path', 'path', 'cwd', 'workdir'):
        if data.get(field):
            yield data[field]
    patch = data.get('patch') or data.get('input') or ''
    if isinstance(patch, str):
        yield from re.findall(r'^(?:\*\*\* (?:Update|Add|Delete) File: |\*\*\* Move to: )(.+)$', patch, re.M)
        yield from re.findall(r'^\[(.+?)#[A-F0-9]{4}\]$', patch, re.M)
    command = data.get('command') or data.get('cmd') or ''
    if isinstance(command, str):
        try:
            args = shlex.split(command.replace('&&', ' && ').replace(';', ' ; '))
        except ValueError:
            return
        if len(args) >= 2 and args[0] == 'cd':
            yield args[1]
        if len(args) >= 3 and args[:2] == ['git', '-C']:
            yield args[2]


def dispatch(event, host, payload, hook, classify):
    session = payload.get('session_id')
    if not isinstance(session, str) or not session:
        return 0 if event == 'pre-tool' else hook(event, host, payload)
    path = _receipt(host, session)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    meta = path.parent.lstat()
    if path.parent.is_symlink() or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise ValueError('unsafe hook state')
    base = Path(payload.get('cwd') or os.getcwd()).resolve()
    if 'kkombee' in base.parts:
        return 0
    with activation.locked(str(path.parent)):
        state = _read(path)
        # Some hosts set cwd to the tool directory rather than the launch directory.
        if event == 'pre-tool' and state.get('pending'):
            for parent in base.parents:
                if hashlib.sha256(os.fsencode(parent)).hexdigest() == state.get('base'):
                    data = dict(payload.get('tool_input') or {})
                    data.setdefault('cwd', str(base))
                    payload, base = dict(payload, tool_input=data), parent
                    break
        if state.get('base') != hashlib.sha256(os.fsencode(base)).hexdigest() or time.time() - state.get('at', 0) > 86400:
            state = {}
        pending = state.get('pending', False)
        target = _target(base, state.get('target'))
        inside = activation.state_dir(str(base))
        prompt = payload.get('prompt') or ''
        request = event == 'prompt' and classify(prompt)
        if request:
            candidates = {_target(base, p) for p in _prompt_paths(prompt)}
            candidates.discard(None)
            target = next(iter(candidates)) if len(candidates) == 1 else base if inside and not candidates else None
            pending = not target
        elif event == 'prompt':
            pending = False
        if inside and not pending and not target:
            target = base
        routed = False
        if event == 'pre-tool' and (pending or not inside):
            candidates = {_target(base, p) for p in _tool_paths(payload)}
            candidates.discard(None)
            if len(candidates) == 1:
                candidate = next(iter(candidates))
                folder = activation.state_dir(str(candidate))
                if pending and folder and str(payload.get('tool_name', '')).lower() not in ('read', 'glob', 'grep'):
                    entry.register(str(candidate), folder)
                    routed = True
                    pending = False
                    target = candidate
                elif not pending and folder and checkpoint.active_for(folder) and target != candidate:
                    target, routed = candidate, True
        cwd = str(target or base)
        folder = activation.state_dir(cwd) if target else None
        active = checkpoint.active_for(folder)
        if request and folder and not active:
            active = entry.register(cwd, folder)
        offer, approval_message = (None, '')
        if host == 'omp' and event == 'prompt' and payload.get('role', 'user') == 'user':
            offer, approval_message = _chat_approval(state, active, folder, prompt)
        record = {'at': int(time.time()), 'event': event, 'base': hashlib.sha256(os.fsencode(base)).hexdigest(),
                  'target': str(target.relative_to(base)) if target and target != base else None, 'pending': pending,
                  'loop': 'ACTIVE' if active else 'WAIT_TARGET' if pending else 'OFF'}
        if offer is not None:
            record['approval_record' if 'approved_at' in offer else 'approval_offer'] = offer
        elif (event not in ('prompt', 'session-start') and state.get('approval_offer') and active
              and state['approval_offer']['work'] == active['work'] and not routed):
            record['approval_offer'] = state['approval_offer']
        if 'approval_record' not in record and active and state.get('approval_record', {}).get('work') == active['work']:
            record['approval_record'] = state['approval_record']
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as tmp:
            json.dump(record, tmp)
        os.replace(tmp.name, path)
    if event == 'pre-tool' and not routed and host != 'omp':
        return 0
    capture = io.StringIO()
    if pending and request:
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit',
            'additionalContext': '[forge-loop] 새 작업 제안: 대상 대기. 실제 하위 워크트리를 cwd 또는 편집 경로로 지정하면 자동 등록한다. 승인 전에는 구현하지 않는다.'}}, ensure_ascii=False), file=capture)
    elif event != 'pre-tool' or routed:
        with redirect_stdout(capture):
            hook('prompt' if routed else event, host, dict(payload, cwd=cwd))
    raw = capture.getvalue()
    if (host == 'omp' and event not in ('stop', 'pre-compact')) or routed:
        text = json.loads(raw)['hookSpecificOutput']['additionalContext'] if raw else ''
        if host == 'omp':
            text += approval_message
        block = routed and any(f': {s} —' in text for s in ('invalid', 'awaiting-approval', 'blocked', 'cancelled'))
        if host == 'omp':
            print(json.dumps({'cwd': cwd, 'pending': pending, 'text': text, 'block': block, 'routed': routed}))
        elif text:
            out = {'hookEventName': 'PreToolUse', 'additionalContext': text}
            if block and str(payload.get('tool_name', '')).lower() not in ('read', 'glob', 'grep'):
                out.update(permissionDecision='deny', permissionDecisionReason=text)
            print(json.dumps({'hookSpecificOutput': out}, ensure_ascii=False))
    elif host == 'codex' and event in ('session-start', 'prompt'):
        out = json.loads(raw) if raw else {'hookSpecificOutput': {
            'hookEventName': 'SessionStart' if event == 'session-start' else 'UserPromptSubmit'}}
        context = out['hookSpecificOutput']
        context['additionalContext'] = (context.get('additionalContext', '') + ' [forge-loop] HOOK ON · LOOP ' + record['loop']).strip()
        print(json.dumps(out, ensure_ascii=False))
    elif raw:
        print(raw, end='')
    return 0
