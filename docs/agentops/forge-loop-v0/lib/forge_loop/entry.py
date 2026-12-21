"""Register an unapproved intake without copying user text into executable spec fields."""
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

from . import activation, checkpoint
from .spec import lint_spec, parse_spec


def request_key(prompt):
    return hashlib.sha256(prompt.strip().encode()).hexdigest()


def mismatch(active):
    return (f"[forge-loop] 요청 불일치: 활성 작업 {active['work']}을 재사용하지 않는다. "
            f"다음 행동: 별도 작업으로 시작한다. 기존 작업을 계속하려면 `재개 {active['work']}`를 입력한다.")


def repair(folder, active, prompt):
    """자동 등록한 미승인 초안만 고친다. 자유문에서 기준·명령·승인을 추론하지 않는다."""
    path = Path(active['spec'])
    work = active['work']
    if path != Path(folder) / work / f'{work}.md' or path.resolve() != path:
        return False
    raw = path.read_bytes()
    text = raw.decode()
    if '- 승인: 대기' not in text.split('\n## ', 1)[0].splitlines():
        return False
    spec = parse_spec(text)
    if spec['work_id'] != work or spec['errors'] or spec['meta']['approved_by']:
        return False
    before = lint_spec(spec, approval_from_grade=2, require_seal=True)
    if before['status'] != 'invalid':
        return False
    table = '## 인수 조건\n| ID | 원문 | 확인할 것 | 근거 | 판정 |\n|---|---|---|---|---|\n'
    if text.count(table) != 1:
        return False
    head, body = text.split(table)
    rows, sep, tail = body.partition('\n## ')
    if not sep:
        return False
    if not spec['acs'] and not rows.strip():
        # 사용자가 별도 행으로 명시한 기준만 옮긴다. TC가 없으면 S003을 그대로 남긴다.
        given = re.findall(r'^(AC-[0-9]+|인수 조건):[ \t]*([^|\r\n`\\]+)$', prompt, re.M)
        if not given or '```' in prompt:
            return False
        if len(given) != len(re.findall(r'^(?:AC-[0-9]+|인수 조건):', prompt, re.M)):
            return False
        for name, value in given:
            name = 'AC-1' if name == '인수 조건' else name
            value = value.strip()
            if not value or value.lower() in ('없음', '미정', '대기', 'tbd', '-'):
                return False
            cases = [tc for tc in spec['tcs'] if name in tc['covers']]
            judge = '사람' if cases and all(tc['kind'] == 'human' for tc in cases) else '기계'
            rows += f'| {name} | {value} | {value} | 사용자 명시 {name} | {judge} |\n'
    else:
        # 원문과 출처가 모두 남은 행에서만 비어 있는 확인 문구를 복원한다.
        lines = rows.splitlines(keepends=True)
        for i, line in enumerate(lines):
            cells = line.strip().split('|')
            if (len(cells) == 7 and not cells[0] and not cells[-1] and cells[2].strip()
                    and not cells[3].strip() and cells[4].strip() not in ('', '없음', '-')):
                cells[3] = cells[2]
                lines[i] = '|'.join(cells) + ('\n' if line.endswith('\n') else '')
        rows = ''.join(lines)
    fixed = head + table + rows + sep + tail
    if fixed == text:
        return False
    revised = parse_spec(fixed)
    after = lint_spec(revised, approval_from_grade=2, require_seal=True)
    if (revised['errors'] or revised['tcs'] != spec['tcs'] or revised['meta'] != spec['meta']
            or any(e['code'] in ('S002', 'S014') for e in after['errors'])):
        return False
    with activation.locked(folder):
        if checkpoint.active_for(folder) != active or path.read_bytes() != raw:
            return False
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(fixed.encode())
        os.replace(tmp.name, path)
    return True


def register(cwd, state_dir, key):
    root = Path(cwd).resolve()
    while not (root / '.git').exists():
        if root.parent == root:
            raise ValueError('Git 작업 폴더를 확인할 수 없다')
        root = root.parent
    if not activation.belongs(activation.state_dir(str(root)), state_dir):
        raise ValueError('워크트리 불일치')
    folder = Path(state_dir)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with activation.locked(state_dir):
        active = checkpoint.active_for(state_dir)
        if active:
            return active
        work = f'W-{date.today():%Y%m%d}-{secrets.token_hex(6)}'
        directory = folder / work
        directory.mkdir(mode=0o700)
        profile = directory / 'profile.json'
        spec = directory / f'{work}.md'
        approval = {'require_seal': True, 'required_from_grade': 2}
        if folder.name == key:
            approval['local_request'] = key
        profile.write_text(json.dumps({'version': 'v0', 'root': str(root), 'data_dir': 'data',
                                       'approval': approval}), encoding='utf-8')
        # No executable TC or invented acceptance criterion until the agent scopes the request.
        spec.write_text(f'''# {work}
- 목표: 사용자 요청의 범위와 인수 조건 확정 전
- 요청 원본: 현재 대화의 업무 요청
- 입력: 말
- 등급: 2
- 등급 근거: 분류 전 보수적 기본값
- 차선: 목표
- 엔진: todo
- 명세 버전: v1
- 승인: 대기

## 인수 조건
| ID | 원문 | 확인할 것 | 근거 | 판정 |
|---|---|---|---|---|

## 사용자 시나리오

## 테스트 케이스
| ID | 덮는 AC | 내용 | 유형 | 종류 | 실행 | 언제 | 줄 | 분야 |
|---|---|---|---|---|---|---|---|---|

## 질문
| ID | 막는가 | 질문 | 답 | 답한 사람·날짜 |
|---|---|---|---|---|

## 제약
- 바꾸면 안 되는 것: 기존 승인 범위
- 사람 승인이 필요한 동작: 기존 권한을 넘는 작업

## 확인하지 못한 것
''', encoding='utf-8')
        active = {'profile': str(profile), 'spec': str(spec), 'work': work, 'request': key,
                  'intake': hashlib.sha256(spec.read_bytes() + profile.read_bytes()).hexdigest()}
        with tempfile.NamedTemporaryFile(mode='w', dir=directory, delete=False) as marker:
            json.dump(active, marker)
        os.replace(marker.name, folder / 'active.json')
        return active
