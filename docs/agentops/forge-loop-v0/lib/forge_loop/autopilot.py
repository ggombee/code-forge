"""Opt-in OMP continuation. Re-evaluate evidence, never run commands from a spec here."""
from __future__ import annotations

from pathlib import Path
import os
import time

from . import activation, checkpoint, delegation, entry, routing

RUNNABLE = frozenset({'ready', 'running', 'reviewed', 'review-waived', 'confirmed'})
_MAX_TURNS = 12
_LIFETIME = 4 * 3600


def _candidate(cwd, active):
    paths = [Path(cwd), Path(active['profile']), Path(active['spec'])]
    if any(not routing._allowed(p) or not p.is_absolute() or p.resolve() != p for p in paths):
        raise ValueError('작업 경로·자격 불일치')
    root = activation.state_dir(cwd)
    if not root or not routing._allowed(Path(root)):
        raise ValueError('워크트리를 확인할 수 없다')
    return dict(work=active['work'], cwd=str(cwd), root=root, profile=str(paths[1]), spec=str(paths[2]),
                criteria=delegation._digest(paths[2]), policy=delegation._digest(paths[1]))


def arm(session, batch=None):
    """Freeze just the selected work and explicitly independent, already runnable siblings."""
    path = routing._receipt('omp', session)
    with activation.locked(str(path.parent)):
        state = routing._read(path)
        work = state.get('work')
        if (state.get('loop') != 'ACTIVE' or state.get('conflict') or state.get('pending')
                or not state.get('request') or state.get('approval_offer')
                or (batch and (batch.get('review') or batch['selected'] != work))):
            return False
        rows = batch['items'] if batch else []
        cwd = next((r['cwd'] for r in rows if r.get('work') == work), os.getcwd())
        folder = routing.current_folder(cwd, 'omp', session)
        active = checkpoint.active_for(folder)
        if not active or active['work'] != work or Path(folder).name != state['request']:
            raise ValueError('다른 작업으로 전환됐다')
        current = _candidate(cwd, active)
        if checkpoint.refresh(folder, active, read_only=True)['counts']['state'] not in RUNNABLE:
            return False
        queue = [current]
        for row in rows:
            if row.get('work') == work or row['state'] in ('invalid', 'confirmed'):
                continue
            if row['state'] in RUNNABLE or row.get('delegable'):
                queue.append(_candidate(row['cwd'], row))
        if len({item['work'] for item in queue}) != len(queue):
            raise ValueError('작업 번호가 중복된다')
        state['autopilot'] = dict(queue=queue, expires=int(time.time()) + _LIFETIME, turns=_MAX_TURNS)
        routing._save(path, state)
        return True


def arm_side(session, pair, read_next):
    """An independently ready worktree must not replace a pending chat decision."""
    if not session:
        raise ValueError('OMP 세션 ID가 필요하다')
    cwd = Path.cwd()
    profile, spec = (Path(p).absolute() for p in pair)
    active = dict(work=spec.stem, profile=str(profile), spec=str(spec))
    item = _candidate(cwd, active)
    cfg = routing.load_profile(str(profile))
    if spec != delegation.manual_path(profile, cfg, spec.stem, item['root']):
        raise ValueError('독립 작업의 명세와 프로필 경로가 다르다')
    info, error = read_next(active)
    if not info:
        raise ValueError(error)
    result = dict(autopilot=False, work=spec.stem, decision=info['next'])
    if info['state'] not in RUNNABLE:
        return result
    path = routing._receipt('omp', session)
    routing._secure_directory(path)
    with activation.locked(str(path.parent)):
        state = routing._read(path)
        if (state.get('loop') not in ('ACTIVE', 'OFF') or state.get('pending') or state.get('conflict')
                or state.get('autopilot') or state.get('root') == entry.request_key(item['root'])
                or state.get('work') == spec.stem or time.time() - state.get('at', 0) > 86400):
            raise ValueError('기존 작업과 겹치거나 세션을 확인할 수 없다')
        folder = routing.pin_manual(item['root'], session, active, receipt_locked=True, select=False)
        snapshot = checkpoint.refresh(folder, checkpoint.active_for(folder), read_only=True, feedback=True)
        if (_candidate(cwd, active) != item or snapshot['counts']['state'] not in RUNNABLE
                or snapshot['feedback']['action'] == 'hold'):
            return result
        state['autopilot'] = dict(side=True, queue=[item], expires=int(time.time()) + _LIFETIME, turns=_MAX_TURNS)
        routing._save(path, state)
        result['autopilot'] = True
        return result


def _guide(snapshot, pilot):
    counts = snapshot['counts']
    status = counts['state']
    if status not in RUNNABLE:
        return None, status
    feedback = snapshot['feedback']
    if feedback['action'] == 'hold':
        return None, '사람 판단·환경 확인 대기'
    progress = checkpoint._digest([snapshot['work'], counts, snapshot['remaining'], feedback['action']])
    repeated = progress == pilot.get('progress')
    if repeated and (snapshot['evidence'] == pilot.get('evidence') or pilot.get('retried')
                     or feedback['action'] != 'repair'):
        return None, '진전 없음: 같은 실행을 중단하고 실패 원인과 필요한 결정을 보고한다'
    pilot.update(progress=progress, evidence=snapshot['evidence'], retried=repeated)
    if feedback['action'] == 'repair':
        context = '반복 실패: 이전 가설을 바꿔 최소 재현부터 원인을 격리한다.' if repeated or feedback['repeat'] else '실패 근거를 먼저 읽는다.'
        return (f"{context} {', '.join(feedback['runs'])} · 기대값과 검사를 약화하지 말고 원인을 수정한 뒤 "
                'forge-loop verify로 재검증한다.'), None
    if status in ('reviewed', 'review-waived'):
        return '새 게시 권한은 없다. 로컬 작업이면 게시 생략 사유를 기록하고 마감 판정을 확인한다.', None
    if status == 'confirmed':
        return '검증 후 수정이 없을 때만 forge-loop close로 마감하고 clean을 확인한다.', None
    return '명세와 next를 읽고 미완료 구현·검증을 수행한다. 직접 확인은 실제 증거만 남긴다.', None


def advance(session, *, pause=False):
    """Consume one progress transition. A user turn or another pin revokes the receipt."""
    if not session:
        raise ValueError('OMP 세션 ID가 필요하다')
    path = routing._receipt('omp', session)
    routing._secure_directory(path)
    held = []
    with activation.locked(str(path.parent)):
        state = routing._read(path)
        pilot = state.pop('autopilot', None)
        if not pilot:
            return {'continue': False, 'reason': 'off'}
        queue = pilot['queue']
        side = pilot.get('side')
        if (pause or not queue or pilot['expires'] <= time.time() or pilot['turns'] <= 0
                or state.get('conflict') or state.get('pending')
                or (not side and (state.get('loop') != 'ACTIVE' or state.get('work') != queue[0]['work']
                                  or state.get('root') != entry.request_key(queue[0]['root'])))):
            routing._save(path, state)
            return {'continue': False, 'reason': '중단·만료·한도 또는 선택 변경'}
        for index, item in enumerate(queue):
            try:
                if _candidate(item['cwd'], item) != item:
                    raise ValueError('기준·프로필·워크트리 변경')
                if side:
                    folder = routing.manual_folder(item['root'], session, item['work'])
                elif index:
                    active = {key: item[key] for key in ('work', 'profile', 'spec')}
                    folder = routing.pin_manual(item['root'], session, active, receipt_locked=True)
                    state = routing._read(path)
                else:
                    folder = routing._selected(item['root'], path, state)
                active = checkpoint.active_for(folder)
                if not active:
                    held.append({'work': item['work'], 'reason': '연결 종료'})
                    continue
                if any(active[k] != item[k] for k in ('work', 'profile', 'spec')):
                    raise ValueError('선택 변경')
                if index:
                    with activation.locked(folder):
                        if checkpoint.active_for(folder) != active:
                            raise ValueError('활성 작업이 바뀌었다')
                        delegation.bind(folder, active)
                snapshot = checkpoint.refresh(folder, active, read_only=True, feedback=True)
                if _candidate(item['cwd'], active) != item:
                    raise ValueError('판정 중 기준 변경')
                guide, reason = _guide(snapshot, pilot)
                if not guide:
                    held.append({'work': item['work'], 'reason': reason})
                    continue
            except (ValueError, OSError) as exc:
                held.append({'work': item['work'], 'reason': str(exc)})
                continue
            pilot.update(queue=queue[index:], turns=pilot['turns'] - 1)
            state['autopilot'] = pilot
            routing._save(path, state)
            return {'continue': True, 'work': item['work'], 'cwd': item['cwd'], 'state': snapshot['counts']['state'],
                    'next': snapshot['next'], 'guide': guide, 'held': held, 'remaining': pilot['turns']}
        routing._save(path, state)
        return {'continue': False, 'held': held, 'reason': '실행 가능한 독립 작업 없음'}
