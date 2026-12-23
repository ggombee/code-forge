"""Register an unapproved intake without copying user text into executable spec fields."""
from datetime import date
import json
import os
from pathlib import Path
import secrets
import tempfile

from . import activation, checkpoint


def register(cwd, state_dir):
    root = Path(cwd).resolve()
    while not (root / '.git').exists():
        if root.parent == root:
            raise ValueError('Git 작업 폴더를 확인할 수 없다')
        root = root.parent
    if activation.state_dir(str(root)) != state_dir:
        raise ValueError('워크트리 불일치')
    folder = Path(state_dir)
    folder.mkdir(mode=0o700, exist_ok=True)
    with activation.locked(state_dir):
        active = checkpoint.active_for(state_dir)
        if active:
            return active
        work = f'W-{date.today():%Y%m%d}-{secrets.token_hex(6)}'
        directory = folder / work
        directory.mkdir(mode=0o700)
        profile = directory / 'profile.json'
        spec = directory / f'{work}.md'
        profile.write_text(json.dumps({'version': 'v0', 'root': str(root), 'data_dir': 'data',
                                       'approval': {'require_seal': True, 'required_from_grade': 2}}), encoding='utf-8')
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
        active = {'profile': str(profile), 'spec': str(spec), 'work': work}
        with tempfile.NamedTemporaryFile(mode='w', dir=directory, delete=False) as marker:
            json.dump(active, marker)
        os.replace(marker.name, folder / 'active.json')
        return active
