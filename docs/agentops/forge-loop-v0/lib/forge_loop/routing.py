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
from .profile import approval_policy, load_profile, project_root
from .spec import RISK, UNIT_COMMAND, fingerprint, lint_spec, parse_spec


_CHAT_MODE = '- 승인 방식: 채팅 (로컬 UI)'
_GENERAL = '- 승인 방식: 채팅 (일반)'
_AGREE = {'응 진행해', '응 진행해줘', '응 그렇게 진행해줘', '승인', '진행해줘'}
_WAITING = re.compile(r'^- 승인: 대기[ \t]*$', re.M)
_CONFIRM = re.compile(r'승인 ([가-힣A-Za-z][가-힣A-Za-z ._-]{0,49}) #([0-9a-f]{12})')


def _chat_approval(state, active, folder, prompt):
    """Record workflow consent only. Tool, Git and account permissions remain independent."""
    if not active or not folder:
        return None, ''
    path = Path(active['spec'])
    # Only host-generated work directories; no alternate specs or symlink targets.
    home = Path(folder)
    if active.get('manual'):
        home = home.parents[2]
    if path != home / active['work'] / f"{active['work']}.md" or path.resolve() != path:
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
    spec['path'] = str(path)
    profile = load_profile(active['profile'])
    policy = approval_policy(profile)
    if policy.get('local_binding') and not modes:
        spec['_local_draft'] = True
    if (meta['grade'] != 2 or spec['work_id'] != active['work'] or not cases or not isinstance(prompt, str)
            or lint_spec(spec, **policy)['status'] != 'draft'):
        return None, ''
    fresh = all(tc['when'] == ['impl'] and tc['row'] == 'new' for tc in cases)
    if modes == [_CHAT_MODE] and (not fresh or any(
            tc['kind'] != 'human' or tc['domain'] != 'ui' for tc in cases)):
        return None, ''
    general = (modes == [_GENERAL] and fresh and meta['grade_reason'].strip()
               and not profile['risk_paths'] and policy['approval_from_grade'] == 2
               and all(tc['domain'] == 'logic' and tc['kind'] == 'unit'
                       and (tc['run'] == 'python3 -m unittest' or UNIT_COMMAND.fullmatch(tc['run']))
                       for tc in cases)
               and not RISK.search('\n'.join(line for line in text.splitlines()
                   if not line.startswith(('- 승인:', '- 승인 방식:'))
                   and line not in ('- 바꾸면 안 되는 것: 기존 승인 범위',
                                    '- 사람 승인이 필요한 동작: 기존 권한을 넘는 작업'))))
    seal = fingerprint(spec)
    offer = {'work': active['work'], 'seal': seal, 'digest': hashlib.sha256(raw).hexdigest(),
             'revision': revision, 'path': str(path),
             'profile': hashlib.sha256(Path(active['profile']).read_bytes()).hexdigest()}
    reply = prompt.strip()
    decision = _CONFIRM.fullmatch(reply)
    plain = general and reply in _AGREE and state.get('plain_offer', False)
    stale = (decision or plain) and (state.get('approval_offer') != offer or (decision and decision[2] != seal))
    if (decision or plain) and not stale:
        name = decision[1].strip() if decision else 'OMP 사용자'
        line = f'- 승인: {name} {time.strftime("%Y-%m-%d")} #{seal}'
        approved = _WAITING.sub(lambda _: line, text, count=1)
        if lint_spec(parse_spec(approved), require_seal=True, approval_from_grade=2)['status'] != 'ready':
            return None, ' 채팅 승인 기록을 검증하지 못했습니다.'
        with activation.locked(folder):
            if (checkpoint.active_for(folder) != active or path.is_symlink()
                    or path.stat().st_ctime_ns != revision or path.read_bytes() != raw
                    or hashlib.sha256(Path(active['profile']).read_bytes()).hexdigest() != offer['profile']):
                return None, ' 명세가 바뀌었습니다. 새 명세를 확인하세요.'
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(approved.encode('utf-8'))
            os.replace(tmp.name, path)
        return dict(offer, source='omp-user-prompt', approved_at=int(time.time())), f' 사용자 채팅 승인 기록 완료: {active["work"]} #{seal}.'
    options = '`응 진행해` 또는 ' if general and reply in ('', '명세 보여줘', '명세 확인', '승인 요청') else ''
    warning = ' 이전 응답은 적용하지 않았습니다.' if stale else ''
    return offer, (f'{warning} 명세 {active["work"]}: {meta["goal"]} — {path}. 조건과 검사 내용을 지금 함께 보여주세요.'
                   f' 확인 후 다음 메시지로 {options}`승인 이름 #{seal}`을 입력하세요.'
                   ' 이 승인은 계정·전송·배포·삭제·권한 변경에 사용할 수 없습니다.')


def _receipt(host, session):
    digest = hashlib.sha256(session.encode()).hexdigest()
    return Path.home() / '.local/state/forge-loop-hooks' / f'{host}-{digest}.json'


def _read(path):
    if path.is_symlink() or not path.is_file():
        return {}
    return activation.load_json(str(path), {})


def _save(path, record):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as tmp:
        json.dump(record, tmp)
    os.replace(tmp.name, path)


def _selected(root, path, state):
    if not root or state.get('pending'):
        return None
    if state.get('request'):
        return activation.scope(root, path.stem, state['request'])
    # 업그레이드 이전의 활성 표시는 이미 해당 세션에서 보던 것만 이어받는다.
    if state.get('loop') == 'ACTIVE' and not state.get('conflict'):
        return root
    return None


def _secure_directory(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    meta = path.parent.lstat()
    if path.parent.is_symlink() or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise ValueError('unsafe hook state')


def manual_folder(root, session, work):
    return activation.scope(root, _receipt('omp', session).stem, entry.request_key('manual\0' + work))


def pin_manual(root, session, active):
    """Select the manual task under the same lock and receipt as prompt routing."""
    path = _receipt('omp', session)
    _secure_directory(path)
    folder = Path(manual_folder(root, session, active['work']))
    for key in ('profile', 'spec'):
        if Path(root, 'sessions') in Path(active[key]).parents:
            raise ValueError('자동 등록 작업은 원래 세션에서 재개한다')
    profile = active['profile']
    if activation.state_dir(project_root(load_profile(profile), os.path.dirname(profile))) != root:
        raise ValueError('프로필 root가 현재 워크트리와 다르다')
    marker = dict(active, manual=True, request=folder.name)
    with activation.locked(str(path.parent)):
        state = _read(path)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with activation.locked(root), activation.locked(str(folder)):
            legacy = checkpoint.active_for(root)
            if legacy and legacy != active and legacy['spec'] == active['spec']:
                raise ValueError('기존 작업에 연결된 명세다')
            current = checkpoint.active_for(str(folder))
            if current and current != marker:
                raise ValueError('같은 작업 번호에 다른 명세가 연결돼 있다')
            for other in activation.folders(root):
                if other in (root, str(folder)):
                    continue
                existing = _read(Path(other, 'active.json'))
                if existing.get('spec') == active['spec'] or existing.get('profile') == active['profile']:
                    raise ValueError('다른 작업에 연결된 명세나 프로필이다')
            if not current:
                _save(folder / 'active.json', marker)
            if legacy == active:
                blocks = Path(root, 'stop-blocks.json')
                if blocks.is_file() and not blocks.is_symlink():
                    os.replace(blocks, folder / blocks.name)
                Path(root, 'active.json').unlink()
        cwd = str(Path.cwd())
        record = dict(at=int(time.time()), event='activate', base=hashlib.sha256(os.fsencode(cwd)).hexdigest(),
                      root=entry.request_key(root), pending=False, loop='ACTIVE',
                      request=folder.name, work=active['work'])
        if state.get('root') == record['root'] and state.get('target'):
            record.update(base=state['base'], target=state['target'])
        elif state.get('base') and state['base'] != record['base']:
            for parent in Path(cwd).parents:
                if hashlib.sha256(os.fsencode(parent)).hexdigest() == state['base']:
                    relative = str(Path(cwd).relative_to(parent))
                    target = _target(parent, relative)
                    if target and activation.state_dir(str(target)) == root:
                        record.update(base=state['base'], target=str(target.relative_to(parent)))
                    break
        _save(path, record)
    return str(folder)


def current_folder(cwd, host, session):
    root = activation.state_dir(cwd)
    if not root or not session:
        return root
    path = _receipt(host, session)
    state = _read(path)
    if not state:
        return None
    if state.get('root') and state['root'] != entry.request_key(root):
        return None
    if not state.get('root') and state.get('base') != entry.request_key(str(Path(cwd).resolve())):
        return None
    folder = _selected(root, path, state)
    if folder == root and state.get('work') and checkpoint.active_for(root).get('work') != state['work']:
        return None
    return folder


def prepare(session):
    """명세 작성 직후 제안만 저장한다. 사용자 응답을 받거나 대신 전송하지 않는다."""
    if not session:
        raise ValueError('OMP 세션 ID가 필요하다')
    path = _receipt('omp', session)
    if not path.is_file() or path.parent.is_symlink() or path.parent.stat().st_mode & 0o077:
        raise ValueError('이 세션에 연결된 작업이 없다')
    with activation.locked(str(path.parent)):
        state = _read(path)
        folder = current_folder(os.getcwd(), 'omp', session)
        active = checkpoint.active_for(folder)
        if (not active or not state or state.get('conflict') or time.time() - state.get('at', 0) > 86400
                or state.get('work', active['work']) != active['work']):
            raise ValueError('세션의 작업을 다시 확인한다')
        result = checkpoint.refresh(folder, active, read_only=True)
        status = result['counts']['state']
        if status != 'awaiting-approval':
            return f"{active['work']}: {status} — {result['next']}"
        offer, message = _chat_approval(state, active, folder, '')
        if offer is None:
            raise ValueError('채팅 승인 대상이 아니다. 명세의 수동 승인 절차를 따른다')
        state.update(work=active['work'], approval_offer=offer, plain_offer=True)
        _save(path, state)
        return message


def _resume(root, owner, work):
    parent = Path(root) / 'sessions' / owner
    if parent.resolve() != parent or not parent.is_dir():
        return None
    for marker in parent.glob('*/active.json'):
        if marker.is_symlink() or marker.parent.is_symlink():
            continue
        if _read(marker).get('work') == work:
            return activation.scope(root, owner, marker.parent.name)
    return None


def health(host, session):
    state = _read(_receipt(host, session))
    if not state:
        return 'HOOK UNOBSERVED'
    base = Path.cwd().resolve()
    if (state.get('base') != hashlib.sha256(os.fsencode(base)).hexdigest()
            or time.time() - state.get('at', 0) > 86400):
        return 'LOOP UNKNOWN · 다음 행동: 세션 시작 폴더에서 작업을 다시 확인한다'
    if state.get('pending'):
        return 'LOOP WAIT_TARGET · 다음 행동: 작업할 워크트리 하나를 지정한다'
    target = _target(base, state['target']) if state.get('target') else base
    if not target:
        return 'LOOP UNKNOWN · 다음 행동: 작업 폴더를 확인한다'
    try:
        folder = _selected(activation.state_dir(str(target)), _receipt(host, session), state)
        active = checkpoint.active_for(folder)
        if not active:
            return 'LOOP OFF · 다음 행동: 작업 요청이 있으면 명세를 시작한다'
        if state.get('conflict') or (state.get('work') and state['work'] != active['work']):
            return entry.mismatch(active)
        result = checkpoint.refresh(folder, active, read_only=True)
        return f"LOOP {active['work']}: {result['counts']['state']} · 다음 행동: {result['next']}"
    except (OSError, ValueError):
        return 'LOOP UNKNOWN · 다음 행동: 명세·프로필·기록을 확인한다'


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
    _secure_directory(path)
    base = Path(payload.get('cwd') or os.getcwd()).resolve()
    if 'kkombee' in base.parts:
        return 0
    with activation.locked(str(path.parent)):
        state = _read(path)
        # Some hosts set cwd to the tool directory rather than the launch directory.
        if event == 'pre-tool' and (state.get('pending') or state.get('target')):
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
        user = event == 'prompt' and payload.get('role', 'user') == 'user'
        resume = re.fullmatch(r'재개 (W-[A-Za-z0-9._-]+)', prompt.strip()) if user else None
        request = user and not resume and classify(prompt)
        key = entry.request_key(prompt) if request else state.get('request')
        if request:
            candidates = {_target(base, p) for p in _prompt_paths(prompt)}
            candidates.discard(None)
            target = next(iter(candidates)) if len(candidates) == 1 else base if inside and not candidates else None
            pending = not target
        elif user and pending:
            candidates = {_target(base, p) for p in _prompt_paths(prompt)} - {None}
            if len(candidates) == 1:
                target, pending = candidates.pop(), False
        if inside and not pending and not target:
            target = base
        routed = False
        if event == 'pre-tool' and pending:
            candidates = {_target(base, p) for p in _tool_paths(payload)}
            candidates.discard(None)
            if len(candidates) == 1:
                candidate = next(iter(candidates))
                folder = activation.state_dir(str(candidate))
                if folder and key and str(payload.get('tool_name', '')).lower() not in ('read', 'glob', 'grep'):
                    routed = True
                    pending = False
                    target = candidate
        cwd = str(target or base)
        root = activation.state_dir(cwd) if target else None
        folder = _selected(root, path, state)
        starting = bool(root and key and (request or state.get('pending')))
        if resume:
            selected = _resume(root, path.stem, resume[1]) if root else None
            if not selected:
                text = '[forge-loop] 이 세션에서 재개할 수 없는 작업이다. 현재 작업은 바꾸지 않는다.'
                state.pop('approval_offer', None)
                _save(path, state)
                if host == 'omp':
                    print(json.dumps({'cwd': cwd, 'pending': pending, 'text': text, 'block': False, 'routed': False}))
                else:
                    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': text}}))
                return 0
            folder = selected
        elif starting:
            folder = activation.scope(root, path.stem, key)
        active = checkpoint.active_for(folder)
        if starting and not active:
            active = entry.register(cwd, folder, key)
        conflict = bool(active and (active.get('request') != Path(folder).name if folder != root else
                        state.get('work') and state['work'] != active['work']))
        offer, approval_message = (None, '')
        if not conflict and user and active:
            payload = dict(payload, repaired=entry.repair(folder, active, prompt))
            if host == 'omp':
                offer, approval_message = _chat_approval(state, active, folder, prompt)
        record = {'at': int(time.time()), 'event': event, 'base': hashlib.sha256(os.fsencode(base)).hexdigest(),
                  'target': str(target.relative_to(base)) if target and target != base else None, 'pending': pending,
                  'loop': 'ACTIVE' if active else 'WAIT_TARGET' if pending else 'OFF'}
        if pending:
            record['request'] = key
        if root:
            record['root'] = entry.request_key(root)
        if folder and folder != root:
            record['request'] = Path(folder).name
        if active:
            record['work'] = active['work']
        if conflict:
            record['conflict'] = True
            record['loop'] = 'MISMATCH'
        if offer is not None:
            record['approval_record' if 'approved_at' in offer else 'approval_offer'] = offer
            if 'approved_at' not in offer and prompt.strip() in ('명세 보여줘', '명세 확인', '승인 요청'):
                record['plain_offer'] = True
        elif (not conflict and event not in ('prompt', 'session-start') and state.get('approval_offer') and active
              and state['approval_offer']['work'] == active['work'] and not routed):
            record['approval_offer'] = state['approval_offer']
            record['plain_offer'] = state.get('plain_offer', False)
        if not conflict and 'approval_record' not in record and active and state.get('approval_record', {}).get('work') == active['work']:
            record['approval_record'] = state['approval_record']
        _save(path, record)
    if conflict:
        text = entry.mismatch(active)
        if event == 'pre-compact':
            print(text)
        elif event != 'stop':
            editing = event == 'pre-tool' and str(payload.get('tool_name', '')).lower() not in ('read', 'glob', 'grep')
            if host == 'omp':
                print(json.dumps({'cwd': cwd, 'pending': False, 'text': text, 'block': editing, 'routed': routed}))
            else:
                name = {'pre-tool': 'PreToolUse', 'prompt': 'UserPromptSubmit', 'session-start': 'SessionStart'}[event]
                out = {'hookEventName': name, 'additionalContext': text}
                if editing:
                    out.update(permissionDecision='deny', permissionDecisionReason=text)
                print(json.dumps({'hookSpecificOutput': out}, ensure_ascii=False))
        return 0
    if event == 'pre-tool' and not routed and host != 'omp':
        return 0
    capture = io.StringIO()
    if pending and event in ('session-start', 'prompt'):
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart' if event == 'session-start' else 'UserPromptSubmit',
            'additionalContext': '[forge-loop] LOOP WAIT_TARGET · 다음 행동: 작업할 워크트리 하나를 지정한다. 승인 전에는 구현하지 않는다.'}}, ensure_ascii=False), file=capture)
    elif not pending and (event != 'pre-tool' or routed):
        with redirect_stdout(capture):
            hook('prompt' if routed else event, host, dict(payload, cwd=cwd), active, folder)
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
    elif host == 'codex' and event in ('session-start', 'prompt') and not raw:
        print(json.dumps({'hookSpecificOutput': {
            'hookEventName': 'SessionStart' if event == 'session-start' else 'UserPromptSubmit',
            'additionalContext': '[forge-loop] LOOP OFF · 활성 작업 없음'}}, ensure_ascii=False))
    elif raw:
        print(raw, end='')
    return 0
