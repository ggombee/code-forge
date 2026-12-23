"""Bind a pending request to an explicit descendant worktree. Never enumerate repositories."""
from contextlib import nullcontext, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import time

from . import activation, checkpoint, delegation, entry
from .profile import approval_policy, load_profile, project_root
from .spec import RISK, UNIT_COMMAND, fingerprint, lint_spec, parse_spec


_CHAT_MODE = '- 승인 방식: 채팅 (로컬 UI)'
_GENERAL = '- 승인 방식: 채팅 (일반)'
_AGREE = {'응 진행해', '응 진행해줘', '응 그렇게 진행해줘', '승인', '진행해줘'}
_APPROVAL_LINE = re.compile(r'^- 승인:[^\r\n]*', re.M)
_CONFIRM = re.compile(r'승인 #([0-9a-f]{12})')
_OFFER_TTL = 1800


def _allowed(path):
    """Only the installed personal-project guard can open a protected OMP target."""
    if 'kkombee' not in path.parts:
        return True
    session = os.environ.get('PI_SESSION_ID')
    log = Path(os.environ.get('PI_SESSION_FILE', ''))
    guard = Path.home() / '.config/personal-project-guard/guard.py'
    if (not session or not log.name.endswith('_' + session + '.jsonl') or not guard.is_file()
            or not log.is_absolute() or log.resolve() != log or Path.home() / '.omp/agent/sessions' not in log.parents):
        return False
    try:
        return subprocess.run([sys.executable, '-I', '-c',
            'import runpy,sys; g=runpy.run_path(sys.argv[1]); g["check_session"](g["load_policy"]())',
            str(guard)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _restore_decision(folder, active):
    """Only restore the exact signed bytes, never seal a different revision for an old signer."""
    saved = _read(Path(folder) / 'chat-decision.json')
    if (not saved or saved.get('active') != active or saved.get('source') != 'omp-user-prompt'
            or not _allowed(Path(active['spec'])) or not _allowed(Path(active['profile']))):
        return
    path = Path(active['spec'])
    raw = path.read_bytes()
    if (hashlib.sha256(raw).hexdigest() != saved.get('unsealed')
            or delegation._digest(Path(active['profile'])) != saved.get('profile')):
        return
    line = saved['line']
    signed = _APPROVAL_LINE.sub(lambda _: line, raw.decode(), count=1).encode()
    if hashlib.sha256(signed).hexdigest() != saved['signed']:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(signed)
    if path.read_bytes() != raw or path.stat().st_nlink != 1:
        Path(tmp.name).unlink()
        return
    os.replace(tmp.name, path)


def _chat_approval(state, active, folder, prompt, *, group=False):
    """Record workflow consent only. Tool, Git and account permissions remain independent."""
    if not active or not folder:
        return None, ''
    path = Path(active['spec'])
    home = Path(folder)
    profile_path = Path(active['profile'])
    if not _allowed(path) or not _allowed(profile_path):
        return None, ''
    profile = load_profile(str(profile_path))
    if active.get('manual'):
        root = home.parents[2]
        expected = delegation.manual_path(profile_path, profile, active['work'], root)
        if activation.state_dir(project_root(profile, str(profile_path.parent))) != str(root):
            return None, ''
    else:
        expected = home / active['work'] / f"{active['work']}.md"
    if path != expected or path.resolve() != path or path.stat().st_nlink != 1:
        return None, ''
    with path.open('rb') as stream:
        raw = stream.read()
        revision = os.fstat(stream.fileno()).st_ctime_ns
    text = raw.decode('utf-8')
    header = text.split('\n## ', 1)[0].splitlines()
    modes = [line for line in header if line.startswith('- 승인 방식:')]
    if modes not in ([], [_CHAT_MODE], [_GENERAL]) or len(_APPROVAL_LINE.findall(text)) != 1 or sum(
            line.startswith('- 승인:') for line in header) != 1:
        return None, ''
    spec = parse_spec(text)
    cases = spec.get('tcs') or []
    meta = spec['meta']
    spec['path'] = str(path)
    policy = approval_policy(profile)
    if policy.get('local_binding') and not modes:
        spec['_local_draft'] = True
    if (spec['work_id'] != active['work'] or not cases or not isinstance(prompt, str)
            or lint_spec(spec, **policy)['status'] != 'draft'):
        return None, ''
    fresh = all(tc['when'] == ['impl'] and tc['row'] == 'new' for tc in cases)
    if modes == [_CHAT_MODE] and (not fresh or any(
            tc['kind'] != 'human' or tc['domain'] != 'ui' for tc in cases)):
        return None, ''
    repair = bool(meta['approved_by'])
    general = (not repair and modes == [_GENERAL] and fresh and meta['grade'] == 2 and meta['grade_reason'].strip()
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
             'revision': revision, 'path': str(path), 'profile_path': str(profile_path),
             'profile': hashlib.sha256(profile_path.read_bytes()).hexdigest(), 'scope': str(folder)}
    reply = prompt.strip()
    decision = re.fullmatch(r'묶음 승인 #([0-9a-f]{12})', reply) if group else _CONFIRM.fullmatch(reply)
    plain = general and reply in _AGREE and state.get('plain_offer', False)
    prior = state.get('approval_offer', {})
    now = int(time.time())
    valid = (prior.get('nonce') and 0 <= now - prior.get('issued', 0) < _OFFER_TTL
             and all(prior.get(k) == v for k, v in offer.items()))
    # An exact reply received while another task was selected can be consumed
    # only at its original manual pin. Never turn a free-form reply into a code.
    received = (not prompt and not group and active.get('manual') and valid
                and prior['issued'] <= prior.get('received', -1) <= now)
    stale = (decision or plain) and (not valid or (decision and decision[1] != prior['nonce']))
    if received or ((decision or plain) and not stale):
        line = f'- 승인: OMP 사용자 {time.strftime("%Y-%m-%d")} #{seal}'
        approved = _APPROVAL_LINE.sub(lambda _: line, text, count=1)
        if lint_spec(parse_spec(approved), require_seal=True, approval_from_grade=2)['status'] != 'ready':
            return None, ' 채팅 승인 기록을 검증하지 못했습니다.'
        with activation.locked(folder):
            if (checkpoint.active_for(folder) != active or path.resolve() != path or profile_path.resolve() != profile_path
                    or path.stat().st_ctime_ns != revision or path.read_bytes() != raw
                    or hashlib.sha256(profile_path.read_bytes()).hexdigest() != offer['profile']):
                return None, ' 명세가 바뀌었습니다. 새 명세를 확인하세요.'
            unsealed = _APPROVAL_LINE.sub(lambda _: line.rsplit(' #', 1)[0], approved, count=1)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(approved.encode('utf-8'))
            os.replace(tmp.name, path)
            _save(Path(folder) / 'chat-decision.json', dict(active=active, profile=offer['profile'], line=line,
                  signed=hashlib.sha256(approved.encode()).hexdigest(),
                  unsealed=hashlib.sha256(unsealed.encode()).hexdigest(), source='omp-user-prompt'))
        return dict(prior, source='omp-user-prompt', approved_at=now), f' 사용자 채팅 승인 기록 완료: {active["work"]} #{seal}.'
    if valid and not stale and not reply and not prior.get('group'):
        offer = prior
    else:
        offer.update(nonce=secrets.token_hex(6), issued=now, manual=bool(active.get('manual')))
    options = '`응 진행해` 또는 ' if general and reply in ('', '명세 보여줘', '명세 확인', '승인 요청') else ''
    warning = ' 이전 응답은 적용하지 않았습니다.' if stale else ''
    changed = ', '.join(tc['id'] for tc in cases if tc['row'] == 'expect-changed')
    reason = f'기대값 변경({changed})' if changed else '위임 범위 또는 검증 기준 확인'
    if repair:
        reason = ('기존 승인과 현재 기준 불일치' if meta['approved_seal'] else '기존 승인 봉인 누락') + ' · ' + reason
    return offer, (f'{warning} 명세 {active["work"]}: {meta["goal"]} — {path}. {reason}. '
                   f'조건과 검사를 보여 준 뒤 이 채팅에서만 {options}`승인 #{offer["nonce"]}`으로 확인합니다(30분).'
                   ' 터미널 실행을 요청하지 마세요. 계정·전송·배포·삭제·권한 변경은 별도 결정입니다.'
                   ' 대기 중에도 독립 작업은 계속합니다.')


def _group_reply(state, active, folder, prompt, owner):
    """A single explicit user message, independently revalidated against each displayed proposal."""
    prior = state.get('approval_offer', {})
    if not prior.get('group'):
        return _chat_approval(state, active, folder, prompt)
    if not prompt.strip().startswith('묶음 승인 #'):
        return prior, ' 독립 작업의 결정 대기 중입니다. 승인된 건은 계속하고 변경된 건은 다시 판정하세요.'
    if (prior.get('work') != active['work'] or prior.get('scope') != str(folder)
            or prompt.strip() != '묶음 승인 #' + prior['nonce']):
        return None, ' 현재 묶음의 응답과 일치하지 않아 적용하지 않았습니다.'
    accepted, held = [], []
    for offer in prior['group']:
        target = Path(offer['scope'])
        try:
            if (target.parent.name != owner or target.resolve() != target or not _allowed(target)
                    or not _allowed(Path(offer['path'])) or not _allowed(Path(offer['profile_path']))):
                raise ValueError('대상 불일치')
            item = checkpoint.active_for(str(target))
            if (not item.get('manual') or item['work'] != offer['work'] or item['spec'] != offer['path']
                    or item['profile'] != offer['profile_path'] or not _allowed(target.parents[2])):
                raise ValueError('연결 불일치')
            result, _ = _chat_approval({'approval_offer': offer}, item, str(target), prompt, group=True)
            if result and result.get('approved_at'):
                accepted.append(item['work'])
            else:
                held.append(item['work'])
        except (OSError, ValueError):
            held.append(offer['work'])
    message = ' 채팅에서 확인한 명세: ' + (', '.join(accepted) or '없음')
    if held:
        message += '. 변경·만료로 보류: ' + ', '.join(held)
    return None, message + '. 독립 작업을 다시 판정한다. 실행 권한은 별도다.'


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


def pin_manual(root, session, active, *, receipt_locked=False, select=True):
    """Select the manual task under the same lock and receipt as prompt routing."""
    path = _receipt('omp', session)
    _secure_directory(path)
    if not all(_allowed(Path(p)) for p in (root, active['profile'], active['spec'])):
        raise ValueError('보호 대상의 현재 세션 개인 자격을 확인할 수 없다')
    folder = Path(manual_folder(root, session, active['work']))
    for key in ('profile', 'spec'):
        if Path(root, 'sessions') in Path(active[key]).parents:
            raise ValueError('자동 등록 작업은 원래 세션에서 재개한다')
    profile = active['profile']
    if activation.state_dir(project_root(load_profile(profile), os.path.dirname(profile))) != root:
        raise ValueError('프로필 root가 현재 워크트리와 다르다')
    marker = dict(active, manual=True, request=folder.name)
    with nullcontext() if receipt_locked else activation.locked(str(path.parent)):
        state = _read(path)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with activation.locked(root), activation.locked(str(folder)):
            legacy = checkpoint.active_for(root, unrelated_to=active)
            if not select and legacy:
                raise ValueError('독립 작업은 공용 작업이 없는 별도 워크트리에서 실행한다')
            if legacy and legacy != active and any(legacy[k] == active[k] for k in ('profile', 'spec', 'work')):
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
            if not select:
                return str(folder)
            if legacy == active:
                blocks = Path(root, 'stop-blocks.json')
                if blocks.is_file() and not blocks.is_symlink():
                    os.replace(blocks, folder / blocks.name)
                Path(root, 'active.json').unlink()
        cwd = project_root(load_profile(profile), os.path.dirname(profile))
        record = dict(at=int(time.time()), event='activate', base=hashlib.sha256(os.fsencode(cwd)).hexdigest(),
                      root=entry.request_key(root), pending=False, loop='ACTIVE',
                      request=folder.name, work=active['work'])
        if Path.cwd() in Path(cwd).parents and not state.get('base'):
            record.update(base=entry.request_key(str(Path.cwd())), target=str(Path(cwd).relative_to(Path.cwd())))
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
        if state.get('base') and state['base'] != record['base'] and not record.get('target'):
            record.update(base=state['base'], manual_target=cwd)
        prior = state.get('approval_offer') or state.get('deferred_offer')
        if prior and prior.get('manual') and not prior.get('group') and not state.get('conflict'):
            # Selecting an already runnable sibling is not a new proposal.
            record['deferred_offer'] = prior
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
    pilot = state.get('autopilot', {})
    if pilot.get('side') and pilot['queue'][0]['root'] == root:
        return manual_folder(root, session, pilot['queue'][0]['work'])
    if state.get('root') and state['root'] != entry.request_key(root):
        return None
    if not state.get('root') and state.get('base') != entry.request_key(str(Path(cwd).resolve())):
        return None
    folder = _selected(root, path, state)
    if folder == root and state.get('work') and checkpoint.active_for(root).get('work') != state['work']:
        return None
    return folder


def prepare(session, parent_work=None, *, cwd=None):
    """명세 작성 직후 제안만 저장한다. 사용자 응답을 받거나 대신 전송하지 않는다."""
    if not session:
        raise ValueError('OMP 세션 ID가 필요하다')
    target = Path(cwd or os.getcwd()).resolve()
    if not _allowed(target):
        raise ValueError('보호 대상의 현재 세션 개인 자격을 확인할 수 없다')
    path = _receipt('omp', session)
    if not path.is_file() or path.parent.is_symlink() or path.parent.stat().st_mode & 0o077:
        raise ValueError('이 세션에 연결된 작업이 없다')
    with activation.locked(str(path.parent)):
        state = _read(path)
        folder = current_folder(cwd or os.getcwd(), 'omp', session)
        active = checkpoint.active_for(folder)
        if not active and state.get('loop') == 'OFF' and not state.get('pending') and not state.get('conflict'):
            root = activation.state_dir(cwd or os.getcwd())
            if root and state.get('base') and not state.get('work') and not state.get('request') and not parent_work:
                owner = Path(root) / 'sessions' / path.stem
                candidates = [p.parent for p in owner.glob('*/active.json')
                              if p.resolve() == p and _read(p).get('manual')]
                if len(candidates) == 1:
                    folder = activation.scope(root, path.stem, candidates[0].name)
                    active = checkpoint.active_for(folder)
                    if (active and manual_folder(root, session, active['work']) == folder
                            and active.get('request') == Path(folder).name
                            and activation.state_dir(project_root(load_profile(active['profile']),
                                str(Path(active['profile']).parent))) == root):
                        state = dict(base=state['base'], root=entry.request_key(root), loop='ACTIVE',
                                     work=active['work'], request=Path(folder).name, at=int(time.time()),
                                     manual_target=str(Path(cwd or os.getcwd()).resolve()), event='recover')
                        _save(path, state)
                    else:
                        active = None
        if (not active or not state or state.get('conflict') or time.time() - state.get('at', 0) > 86400
                or state.get('work', active['work']) != active['work']):
            raise ValueError('세션의 작업을 다시 확인한다')
        parent = None
        if parent_work:
            root = activation.state_dir(os.getcwd())
            parent = checkpoint.active_for(_resume(root, path.stem, parent_work))
            if not parent or not active.get('manual'):
                raise ValueError('현재 세션의 상위 작업과 수동 하위 작업을 확인한다')
        result = _assess(folder, active, parent)
        status = result['counts']['state']
        deferred = state.get('deferred_offer', {})
        same_pin = deferred.get('scope') == str(folder) and active.get('manual')
        if status != 'awaiting-approval':
            if same_pin:
                state.pop('deferred_offer')
            if state.pop('approval_offer', None) or same_pin:
                _save(path, state)
            binding = load_profile(active['profile']).get('_local_binding', {})
            reason = ' (요청 범위 내 위임)' if binding.get('delegated') else ''
            return f"{active['work']}: {status}{reason} — {result['next']}"
        if state.get('approval_offer', {}).get('group'):
            state.pop('approval_offer')
        if same_pin:
            state['approval_offer'] = deferred
        state.pop('deferred_offer', None)
        offer, message = _chat_approval(state, active, folder, '')
        if offer and offer.get('approved_at'):
            state.pop('approval_offer', None)
            state.update(approval_record=offer, plain_offer=False)
            _save(path, state)
            current = checkpoint.refresh(folder, active, read_only=True)
            return f"{active['work']}: {current['counts']['state']} — {current['next']}{message}"
        if offer is None:
            state.pop('approval_offer', None)
            _save(path, state)
            return (f"{active['work']}: {status} — {result['next']}. 명세 경로·승인 상태와 미결 결정을 "
                    "확인한다. 터미널 일괄 승인을 요청하지 않고 독립 작업을 계속한다.")
        state.update(work=active['work'], approval_offer=offer, plain_offer=True)
        _save(path, state)
        return message


def _assess(folder, active, parent=None):
    with activation.locked(folder):
        if checkpoint.active_for(folder) != active:
            raise ValueError('활성 작업이 바뀌었다')
        _restore_decision(folder, active)
        delegation.bind(folder, active, parent)
    return checkpoint.refresh(folder, active, read_only=True)


def independent(session, pairs, read_next, *, runnable=None):
    """Recompute explicitly independent jobs. Select one, never execute or approve a batch."""
    if not session:
        raise ValueError('OMP 세션 ID가 필요하다')
    results, choices = [], []
    base = Path.cwd()
    for profile_arg, spec_arg in pairs:
        row = {'profile': profile_arg, 'spec': spec_arg}
        results.append(row)
        try:
            profile, path = Path(profile_arg).absolute(), Path(spec_arg).absolute()
            if any('..' in p.parts or not _allowed(p) or p.resolve() != p or not p.is_file()
                   for p in (profile, path)):
                raise ValueError('실제 명세와 프로필 경로가 필요하다')
            cfg = load_profile(str(profile))
            cwd = Path(project_root(cfg, str(profile.parent)))
            if not _allowed(cwd) or (cwd != base and base not in cwd.parents):
                raise ValueError('현재 폴더 또는 그 아래의 워크트리만 지정한다')
            root = activation.state_dir(str(cwd))
            work = path.stem
            if not re.fullmatch(r'W-[\w.-]+', work) or path != delegation.manual_path(profile, cfg, work, root):
                raise ValueError('작업 번호·프로필·명세 경로가 일치하지 않는다')
            active = dict(profile=str(profile), spec=str(path), work=work)
            info, error = read_next(active)
            if not info:
                raise ValueError(error)
            status = info['state']
            row.update(active, state=status, next=info['next'], cwd=str(cwd))
            if status in ('cancelled', 'invalid', 'blocked', 'confirmed'):
                continue
            waiting = status == 'awaiting-approval'
            if waiting and info.get('waiting') != '명세 승인':
                continue
            if waiting:
                waiting = not delegation.proposal(manual_folder(root, session, work), dict(active, manual=True))
                if not waiting and runnable is not None:
                    row['delegable'] = True
            elif runnable is not None and status not in runnable:
                continue
            choices.append((waiting, root, active, row))
        except (OSError, ValueError) as exc:
            row.update(state='invalid', next=str(exc))
    if len(choices) > 1 and all(choice[0] for choice in choices):
        return _prepare_group(session, choices, results)
    for _, root, active, row in sorted(choices, key=lambda choice: choice[0]):
        try:
            pin_manual(root, session, active)
            row['decision'] = prepare(session, cwd=row['cwd'])
            info, error = read_next(active)
            if not info:
                raise ValueError(error)
            row.update(state=info['state'], next=info['next'])
            return {'selected': row['work'], 'items': results}
        except (OSError, ValueError) as exc:
            row.update(state='invalid', next=str(exc))
    return {'selected': None, 'items': results}


def _prepare_group(session, choices, results):
    """Only explicitly paired, independent drafts. Never include an open ledger wait."""
    receipt = _receipt('omp', session)
    if len({active['work'] for _, _, active, _ in choices}) != len(choices):
        raise ValueError('묶음의 작업 번호가 중복된다')
    offers = []
    for _, root, active, row in choices:
        try:
            folder = pin_manual(root, session, active)
            marker = checkpoint.active_for(folder)
            result = _assess(folder, marker)
            row.update(state=result['counts']['state'], next=result['next'])
            if row['state'] != 'awaiting-approval':
                if row['state'] not in ('blocked', 'invalid', 'cancelled', 'confirmed'):
                    return {'selected': row['work'], 'items': results}
                continue
            offer, _ = _chat_approval({}, marker, folder, '')
            if not offer:
                continue
            raw = Path(active['spec']).read_bytes()
            if hashlib.sha256(raw).hexdigest() != offer['digest']:
                raise ValueError('명세가 바뀌었다')
            item = parse_spec(raw.decode('utf-8'))
            row.update(goal=item['meta']['goal'], seal=offer['seal'], constraints=item['constraints'],
                       criteria=[ac['check'] for ac in item['acs']],
                       checks=[tc['run'] for tc in item['tcs']],
                       changed=[tc['id'] for tc in item['tcs'] if tc['row'] == 'expect-changed'])
            offers.append(offer)
        except (ValueError, OSError) as exc:
            row.update(state='invalid', next=str(exc))
    if not offers:
        return {'selected': None, 'items': results}
    last = offers[-1]
    if last['work'] != choices[-1][2]['work']:
        _, root, active, _ = next(choice for choice in choices if choice[2]['work'] == last['work'])
        pin_manual(root, session, active)
    with activation.locked(str(receipt.parent)):
        state = _read(receipt)
        if state.get('work') != last['work'] or state.get('request') != Path(last['scope']).name:
            raise ValueError('활성 작업이 바뀌었다. 남은 묶음을 다시 판정한다')
        nonce = secrets.token_hex(6)
        for offer in offers:
            offer['nonce'] = nonce
        state.pop('deferred_offer', None)
        state.update(approval_offer=dict(last, group=offers), plain_offer=False)
        _save(receipt, state)
    return {'selected': last['work'], 'items': results, 'review': [o['work'] for o in offers],
            'decision': f'목표·조건·검사와 기대값 변경을 건별로 모두 보여 준 뒤 채팅에서 `묶음 승인 #{nonce}`. '
                        '표시된 명세만 확인하며 권한 확대·외부 작업은 포함하지 않는다.'}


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


def _pinned_target(base, path, state):
    """Explicitly activated worktrees may be outside the host's launch directory."""
    if not state.get('manual_target'):
        return _target(base, state.get('target'))
    target = Path(state['manual_target'])
    if not target.is_absolute() or not _allowed(target) or target.resolve() != target:
        return None
    root = activation.state_dir(str(target))
    if not root or entry.request_key(root) != state.get('root'):
        return None
    marker = checkpoint.active_for(_selected(root, path, state))
    return target if marker.get('manual') and marker['work'] == state.get('work') else None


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
    target = _pinned_target(base, _receipt(host, session), state) if state.get('target') or state.get('manual_target') else base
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
    if '..' in path.parts or '.git' in path.parts or base not in path.parents or len(raw) > 1024 or not _allowed(path):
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
    if not _allowed(base):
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
        if state.get('base') != hashlib.sha256(os.fsencode(base)).hexdigest():
            if event == 'pre-tool' and state.get('loop') == 'ACTIVE' and host == 'omp':
                print(json.dumps(dict(cwd=str(base), text='', pending=False, routed=False, block=False)))
                return 0
            state = {}
        elif time.time() - state.get('at', 0) > 86400:
            state = {}
        pending = state.get('pending', False)
        prompt = payload.get('prompt') or ''
        user = event == 'prompt' and payload.get('role', 'user') == 'user'
        if user:
            state.pop('autopilot', None)
        target = _pinned_target(base, path, state)
        if host == 'omp' and not pending and not state.get('conflict'):
            # A protected project can be inaccessible to the host hook. Retain
            # the reply without touching the project; prepare rechecks the guard.
            prior = state.get('deferred_offer')
            if not target and not prior and state.get('manual_target'):
                prior = state.get('approval_offer')
            if user and prior and prior.get('manual') and not prior.get('group'):
                now = int(time.time())
                match = _CONFIRM.fullmatch(prompt.strip())
                if (match and match[1] == prior.get('nonce') and 0 <= now - prior['issued'] < _OFFER_TTL):
                    state.pop('approval_offer', None)
                    state.update(deferred_offer=dict(prior, received=now))
                    _save(path, state)
                    text = f"[forge-loop] {prior['work']} 응답 수신. 해당 작업에서 prepare로 원본을 대조한다."
                    print(json.dumps(dict(cwd=str(base), text=text, pending=False, routed=False, block=False)))
                    return 0
            if not target and state.get('manual_target') and not user and event == 'pre-tool':
                print(json.dumps(dict(cwd=str(base), text='', pending=False, routed=False, block=False)))
                return 0
        inside = activation.state_dir(str(base))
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
        if inside and not pending and not target and not state.get('manual_target'):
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
                state.pop('deferred_offer', None)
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
                if active.get('manual') and not state.get('approval_offer'):
                    with activation.locked(folder):
                        if checkpoint.active_for(folder) == active:
                            _restore_decision(folder, active)
                            delegation.bind(folder, active)
                offer, approval_message = _group_reply(state, active, folder, prompt, path.stem)
        record = {'at': int(time.time()), 'event': event, 'base': hashlib.sha256(os.fsencode(base)).hexdigest(),
                  'target': str(target.relative_to(base)) if target and base in target.parents else None, 'pending': pending,
                  'loop': 'ACTIVE' if active else 'WAIT_TARGET' if pending else 'OFF'}
        if target and target != base and base not in target.parents and active and active.get('manual'):
            record['manual_target'] = str(target)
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
        if (not user and not conflict and not routed and active
                and record.get('request') == state.get('request') and record.get('root') == state.get('root')):
            for key in ('autopilot', 'deferred_offer'):
                if key in state:
                    record[key] = state[key]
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
            if user and not active and not pending and re.search(r'승인|루프|명세|이어[서가]|계속|재개', prompt):
                text += (' [forge-loop] OFF는 승인 거절이 아니라 작업 연결 없음입니다. 기존 수동 작업은 '
                         '대상 워크트리에서 에이전트가 forge-loop-hint prepare로 복구하고, 불명확하면 '
                         '알고 있는 명세와 프로필로 activate 후 prepare합니다. 여러 독립 작업은 공통 폴더에서 '
                         'prepare --independent PROFILE SPEC 쌍을 반복해 진행 가능한 건부터 처리합니다. '
                         'lint의 draft만 보고 멈추거나 이름·터미널 실행을 요청하지 마세요.')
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
