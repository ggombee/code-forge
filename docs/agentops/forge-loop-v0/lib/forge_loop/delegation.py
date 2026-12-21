"""Workflow scope, not execution permission. Only prepare may bind the first baseline."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from . import activation, spec


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Local, file-scoped Vitest runs only. No switches, shell syntax or suite discovery.
_VITEST = re.compile(
    r'pnpm (?:--filter (?:@[\w-]+/)?[\w][\w.-]*|--dir (?:[\w-]+/)*[\w-]+) '
    r'exec vitest run (?:[\w-]+/)*[\w-]+\.(?:test|spec)\.[jt]sx?')


def _eligible(item):
    meta = item['meta']
    if (not item.get('_local_draft') or meta['grade'] != 2 or meta['version'] != 'v1'
            or not meta['grade_reason'].strip() or item['questions'] or item['unverified'] or item['phases']
            or not item['acs'] or not item['tcs'] or item['constraints'] != [
                '바꾸면 안 되는 것: 기존 승인 범위', '사람 승인이 필요한 동작: 기존 권한을 넘는 작업']
            or spec.lint_spec(item, require_seal=True, approval_from_grade=2)['status'] != 'draft'):
        return False
    goal = meta['goal']
    if not re.search(r'기능|구현|개선|수정|추가|리팩터링|고쳐|refactor|implement|fix|add|build', goal, re.I):
        return False
    fields = [goal, meta['grade_reason'], meta['source'], *item['scenarios']]
    for ac in item['acs']:
        if ac['original'] != goal or ac['judge'] != 'machine':
            return False
        fields.extend((ac['check'], ac['basis']))
    for tc in item['tcs']:
        if (tc['domain'] not in ('logic', 'ui') or tc['kind'] not in ('unit', 'integration')
                or tc['row'] not in ('new', 'keep') or tc['when'] not in (['impl'], ['impl', 'pr'])
                or not (spec.UNIT_COMMAND.fullmatch(tc['run']) or _VITEST.fullmatch(tc['run']))):
            return False
        fields.extend((tc['text'], tc['type'], tc['run']))
    return not spec.RISK.search('\n'.join(fields))


def _subset(child, parent):
    assigned = {ac['id'] for ac in child['acs']}
    required = [tc for tc in parent['tcs'] if assigned.intersection(tc['covers'])]
    return (all(child['meta'][key] == parent['meta'][key] for key in ('goal', 'grade', 'source'))
            and child['constraints'] == parent['constraints'] and child['tcs'] == required
            and all(row in parent[key] for key in ('acs', 'tcs', 'scenarios') for row in child[key]))


def manual_path(profile, cfg, work, root):
    """Only the Git work directory or the profile's own data/specs directory."""
    if profile.name != 'profile.json' or profile.resolve() != profile or not root:
        return None
    directory = profile.parent
    if directory == Path(root) / work:
        return directory / f'{work}.md'
    data = directory / cfg['data_dir']
    if data not in (directory, directory / 'data', directory / '.forge-loop') or cfg['spec_dir']:
        return None
    return data / 'specs' / f'{work}.md'


def _origin(root, owner, request, work):
    from .checkpoint import active_for
    folder = Path(activation.scope(root, owner, request))
    marker = active_for(str(folder))
    if (not marker or marker.get('manual') or marker.get('request') != request
            or marker['work'] == work):
        return None
    directory = folder / marker['work']
    if (directory / 'profile.json' != Path(marker['profile'])
            or directory / f"{marker['work']}.md" != Path(marker['spec'])):
        return None
    return marker


def _inherit(origin, item, cfg, explicit):
    """A pristine intake can back a manual task; a scoped parent can only delegate a subset."""
    from .profile import load_profile
    path = Path(origin['spec'])
    profile = Path(origin['profile'])
    parent = load_profile(str(profile))
    binding = parent.pop('_local_binding', {})
    if (binding.get('request') != origin['request']
            or dict(cfg, data_dir='data') != parent):
        return None
    if binding.get('delegated'):
        baseline = spec.load_spec(str(path))
        if _subset(item, baseline) and spec.fingerprint(baseline) == binding['delegated']['seal']:
            return {'parent_seal': binding['delegated']['seal']}
    elif not explicit and not (profile.parent / 'authorization.json').exists():
        intake = hashlib.sha256(path.read_bytes() + profile.read_bytes()).hexdigest()
        if intake == origin.get('intake'):
            return {'intake': intake}
    return None


def proposal(folder, active, parent=None):
    from . import ledger, verify
    from .profile import ledger_path, load_profile
    profile, path = Path(active['profile']), Path(active['spec'])
    directory = profile.parent
    work = active['work']
    receipt = directory / 'authorization.json'
    if receipt.exists() or receipt.is_symlink() or profile.name != 'profile.json':
        return
    cfg = load_profile(str(profile))
    item = spec.load_spec(str(path))
    if item['work_id'] != work or not _eligible(item):
        return
    request = hashlib.sha256(item['meta']['goal'].encode()).hexdigest()
    record = dict(type='delegated', source='user_request', work=work, seal=spec.fingerprint(item),
                  profile=_digest(profile), scope=[ac['id'] for ac in item['acs']], request=request)
    if active.get('manual'):
        root, owner = Path(folder).parents[2], Path(folder).parent.name
        if path != manual_path(profile, cfg, work, root) or path.resolve() != path:
            return
        origin = _origin(root, owner, request, work)
        if not origin or (parent and parent != origin):
            return
        proof = _inherit(origin, item, cfg, bool(parent))
        if not proof:
            return
        record.update(proof, parent_work=origin['work'], owner=owner,
                      location=hashlib.sha256(os.fsencode(path)).hexdigest())
    else:
        source = cfg.get('_local_binding')
        if not source or source['request'] != request or source['spec'] != str(path) or source['work'] != work:
            return
    records, errors = ledger.read_with_errors(ledger_path(cfg, str(directory)))
    if errors or any(r.get('work') == work and r.get('kind') == 'baseline'
                     and r.get('criteria') != verify.criteria_of(item) for r in records):
        return
    return record


def bind(folder, active, parent=None):
    record = proposal(folder, active, parent)
    if record:
        receipt = Path(active['profile']).parent / 'authorization.json'
        with receipt.open('x', encoding='utf-8') as stream:
            json.dump(record, stream, ensure_ascii=False)


def resolve(profile, root, binding, cfg):
    directory = profile.parent
    receipt = directory / 'authorization.json'
    if not receipt.is_file() or receipt.is_symlink() or profile.resolve() != profile:
        return None
    record = activation.load_json(str(receipt), {})
    work = record.get('work')
    if (record.get('type') != 'delegated' or record.get('source') != 'user_request'
            or not isinstance(work, str) or not re.fullmatch(r'W-[\w.-]+', work)
            or record.get('profile') != _digest(profile)):
        return None
    if binding:
        if work != binding['work'] or record.get('parent_work'):
            return None
        path = Path(binding['spec'])
    else:
        path = manual_path(profile, cfg, work, root)
        session = os.environ.get('PI_SESSION_ID')
        if not path or not session or record.get('owner') != 'omp-' + hashlib.sha256(session.encode()).hexdigest():
            return None
        if record.get('location') != hashlib.sha256(os.fsencode(path)).hexdigest():
            return None
    if path.resolve() != path or not path.is_file():
        return None
    item = spec.load_spec(str(path))
    if item['work_id'] != work or not _eligible(item) or record.get('seal') != spec.fingerprint(item):
        return None
    request = hashlib.sha256(item['meta']['goal'].encode()).hexdigest()
    if request != record.get('request') or record.get('scope') != [ac['id'] for ac in item['acs']]:
        return None
    if binding:
        if request != binding['request']:
            return None
    else:
        origin = _origin(root, record['owner'], request, work)
        if not origin or record.get('parent_work') != origin['work']:
            return None
        proof = _inherit(origin, item, cfg, 'parent_seal' in record)
        if not proof or not proof.items() <= record.items():
            return None
    return dict(work=work, spec=str(path), request=request, delegated=record)
