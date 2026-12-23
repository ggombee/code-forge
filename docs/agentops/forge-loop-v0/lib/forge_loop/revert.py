"""고친 것을 잠시 되돌리기: 파일을 고치기 전 내용으로 바꾼 채 무언가를 돌리고, 어떻게 끝나든 원래대로 돌려놓는다.

잠금과 심볼릭 링크의 규칙.

잠금: 현재 폴더가 아니라 바꿀 파일이 든 폴더에 건다. 바꿀 파일마다 그 파일이 든 실제 폴더를 열어 쥐고, 쥔 폴더에
기다리지 않는 배타 잠금(`flock`)을 건다. 실제 경로 순으로 모두 잡고, 하나라도 다른 실행이 잡고 있으면 잡은 것을
다 놓고 아무것도 건드리지 않은 채 `ValueError`다. 그래서 같은 폴더의 파일을 바꾸는 두 실행은 어디서 어떤 경로로
부르든 겹치지 않고, 서로 다른 폴더의 파일만 바꾸는 두 실행은 함께 돈다. 잠금 파일은 만들지 않는다. 잠금은 폴더
자체(inode)에 걸리므로 현재 폴더·임시 폴더 설정·경로를 적은 모양과 무관하고, 프로세스가 죽으면 운영체제가 푼다.

심볼릭 링크: 준 경로를 (상대 경로면 현재 폴더에 이어) 루트 폴더에서부터 한 마디씩 따라간다. 마지막 마디(파일)든
중간 마디(폴더)든 심볼릭 링크면 아무것도 건드리지 않고 `ValueError`다. 예외는 중간 마디의 「시스템 링크」뿐이다:
링크가 관리자(uid 0) 소유이고, 루트 폴더에서 그 링크가 놓인 폴더까지 모든 폴더가 관리자 소유이며 group·other가
쓸 수 없는 것(macOS의 `/var` → `/private/var`처럼 관리자만 만들고 바꿀 수 있는 링크). 시스템 링크는 시작할 때 한 번
풀어 실제 경로로 바꾸고, 풀린 경로의 나머지 마디에도 같은 규칙을 적용한다. 관리자로 돌 때는 제가 만든 링크와 가릴
수 없으므로 예외 없이 모두 거부한다. 시작한 뒤의 읽기·쓰기는 모두 쥐고 있는 폴더를 거친다(경로로 다시 찾아가지
않는다). 도는 동안 경로의 어느 마디가 링크로 바뀌어도 그 링크가 가리키는 곳은 읽지도 쓰지도 않는다.
"""
from __future__ import annotations

import dataclasses
import errno
import fcntl
import json
import os
import shutil
import signal
import stat
import tempfile
import threading
from typing import Any, Callable, NamedTuple, Optional, TypeVar

T = TypeVar("T")

# SIGINT를 먼저 바꾼다. 나머지를 바꾸는 도중에 KeyboardInterrupt로 나가면 바꿔 둔 처리기가 남는다
_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
# 한 파일에 어디까지 손댔는가. `_PLACING`은 바꾸다 만 것이라 그 자리의 내용이 무엇인지 모른다
_UNTOUCHED, _PLACING, _PLACED = range(3)
_INDEX = "index.json"
_INDEX_ABOUT = "kept가 null인 경로는 원래 없던 파일이다(있으면 지운다). 나머지는 이 폴더의 kept 파일을 path로 복사한다."
# 폴더를 여는 방식. 마지막 마디가 그 사이에 링크로 바뀌었으면 열리지 않는다
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# 시스템 링크가 서로를 가리키며 도는 것을 끊는 한도
_MAX_LINKS = 40
# 새로 만드는 파일의 권한. 원본을 돌려놓을 때는 주인만 볼 수 있게 만들고, 원래 권한은 내용을 쓴 뒤에 맞춘다.
# 잠시 만드는 파일은 보통 파일을 만들 때와 같은 권한으로 둔다. 다른 사용자로 도는 검사도 읽을 수 있어야 한다
_PRIVATE, _SHARED = 0o600, 0o666


class RevertError(OSError):
    """바꿔 둔 파일을 원래대로 돌려놓지 못했거나, 도는 동안 누가 그 파일을 건드렸다.

    `kept_dir`에 원본 보관본과 남이 고친 내용(`changed-`로 시작)이 남아 있다.
    어느 보관본이 어느 경로의 것인지는 그 폴더의 `index.json`에 적혀 있다.
    """

    def __init__(self, kept_dir: str, reason: str) -> None:
        super().__init__(f"{reason}. 원본 보관 폴더: {kept_dir}")
        self.kept_dir = kept_dir


def run_with_base(swap: dict[str, Optional[bytes]], action: Callable[[], T]) -> T:
    """`swap`의 파일을 모두 고치기 전 내용으로 바꾼 채 `action()`을 부르고, 어떻게 끝나든 원래대로 돌려놓는다.

    `swap`은 경로 → 고치기 전 내용. `None`은 그때 없던 파일이라 잠시 치우고, 지금 없는 파일의 내용은
    잠시 만들었다가 지운다(지금도 없고 그때도 없던 파일은 건드리지 않는다).
    돌려놓는 것은 내용·권한·수정 시각이고, 돌려놓은 뒤 바이트를 대조한다.

    아무것도 건드리지 않고 `ValueError`: 바꿀 파일이 든 폴더 가운데 하나라도 다른 실행이 잡고 있을 때(현재 폴더와
    무관하다), 경로의 어느 마디든 심볼릭 링크인 것(시스템 링크만 예외. 모듈 설명), 하드 링크가 둘 이상인 파일,
    보통 파일이 아닌 것, 폴더가 없거나 열 수 없거나 쓸 수 없는 것, 같은 파일이 두 번 든 것.
    `RevertError`: 돌려놓지 못했거나 도는 동안 누가 그 파일을 건드렸다(그 내용은 보관하고 원본을 돌려놓는다).
    `SIGTERM`·`SIGHUP`·`SIGINT`는 주 스레드에서 돌 때 `action`을 끊고, 돌려놓은 뒤에 프로세스를 끝낸다.
    """
    if not swap:
        return action()
    # 신호 쪽을 바깥에 둔다: 잠금까지 푼 뒤에 받은 신호를 넘긴다
    with _StopSignals() as stop, _Folders() as folders:
        entries = _inspect_all(swap, folders)
        kept_dir = _keep_originals(entries)
        try:
            try:
                for entry in entries:
                    _place(entry)
                stop.arm()
                return action()
            finally:
                # `finally`를 두 겹으로 둔 까닭: 이 줄 직전에 온 신호는 여기서 예외가 된다. 그래도 바깥의 되돌리기는 돈다
                stop.disarm()
        finally:
            _put_back(entries, kept_dir)


class _Linked(OSError):
    """경로 중간에 따라가지 않을 심볼릭 링크(`link`)가 있다."""

    def __init__(self, link: str) -> None:
        super().__init__(f"경로 중간에 심볼릭 링크가 있다: {link}")
        self.link = link


class _Folder:
    """바꿀 파일이 든 실제 폴더 하나를 연 채로 쥔 것. 잠금도, 그 안의 파일을 읽고 쓰는 길도 이 `fd`다."""

    def __init__(self, real: str, fd: int) -> None:
        # 링크가 없는 실제 경로. 사람에게 보이는 글과, 폴더째 지워졌을 때 다시 만드는 데만 쓴다
        self.real = real
        self.fd = fd

    def lock(self) -> None:
        """기다리지 않고 잠근다. 두 실행이 겹치면 뒤에 온 쪽이 앞쪽이 바꿔 둔 내용을 원본으로 알고 「돌려놓는다」."""
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(
                f"이 폴더의 파일을 고치기 전 내용으로 바꿔 둔 실행이 이미 돌고 있어 아무것도 건드리지 않았다: {self.real}"
            ) from None
        except OSError as error:
            # 겹치는 실행을 막을 수 없는 곳(잠금이 안 되는 파일 시스템)에서는 시작하지 않는다
            raise ValueError(f"폴더를 잠글 수 없어 아무것도 건드리지 않았다: {self.real} ({error})") from error

    def strayed(self) -> bool:
        """처음의 실제 경로가 이제 쥐고 있는 폴더로 이어지지 않는가(지워졌거나, 옮겨졌거나, 경로가 링크로 바뀌었다)."""
        try:
            return _real_folder(self.real) != self.real or not os.path.samestat(os.fstat(self.fd), os.lstat(self.real))
        except OSError:
            return True

    def remake(self) -> None:
        """폴더째 지워졌을 때 같은 자리에 다시 만들어 쥔다. 그 자리로 가는 길에 링크가 놓여 있으면 만들지 않는다."""
        missing = []
        path = self.real
        while not os.path.lexists(path):
            missing.append(path)
            path = os.path.dirname(path)
        if _real_folder(path) != path:
            raise _Linked(path)
        for path in reversed(missing):
            os.mkdir(path)
        fd = os.open(self.real, _FOLDER)
        os.close(self.fd)
        self.fd = fd
        # 다 돌려놓을 때까지 새 폴더에도 다른 실행이 들어오지 못하게 한다. 이미 잡혀 있어도 원본은 돌려놓는다
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            pass

    def close(self) -> None:
        # 먼저 푼다. 닫기만 하면 `fd`를 물려받은(fork) 프로세스가 사는 동안 잠금이 남는다
        try:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(self.fd)


class _Folders:
    """이번 실행이 쥔 폴더들. `with`를 어떻게 나가든 모두 놓는다(잠금도 같이 풀린다)."""

    def __init__(self) -> None:
        self._by_parent: dict[str, _Folder] = {}
        self._by_identity: dict[tuple[int, int], _Folder] = {}

    def __enter__(self) -> _Folders:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        for folder in self._by_identity.values():
            folder.close()

    def hold(self, parent: str) -> _Folder:
        """절대 경로 `parent`가 가리키는 실제 폴더를 열어 쥔다. 열지 못하면 `OSError`(링크 때문이면 `_Linked`)."""
        folder = self._by_parent.get(parent)
        if folder is None:
            real = _real_folder(parent)
            opened = _Folder(real, os.open(real, _FOLDER))
            # 따라가 본 뒤 여는 사이에 중간 마디가 링크로 바뀌었으면 다른 폴더를 쥔 것이다. 쥔 뒤에 한 번 더 따라가 가린다
            if opened.strayed():
                opened.close()
                raise _Linked(real)
            info = os.fstat(opened.fd)
            # 같은 폴더는 한 번만 쥔다. 두 번 열어 잠그면 제 잠금에 제가 걸린다
            folder = self._by_identity.setdefault((info.st_dev, info.st_ino), opened)
            if folder is not opened:
                opened.close()
            self._by_parent[parent] = folder
        return folder

    def lock_all(self) -> None:
        # 실제 경로 순으로 잡는다. 같은 폴더들을 노리는 두 실행이 하나씩 나눠 쥐고 둘 다 물러나는 일이 없다
        for folder in sorted(self._by_identity.values(), key=lambda folder: folder.real):
            folder.lock()


def _real_folder(folder: str) -> str:
    """절대 경로 `folder`를 루트 폴더에서부터 한 마디씩 따라가 링크가 없는 실제 경로를 돌려준다.

    시스템 링크(모듈 설명의 규칙)만 풀고, 그 밖의 링크를 만나면 `_Linked`. 폴더가 아니거나 없으면 `OSError`.
    """
    pending = [part for part in reversed(folder.split(os.sep)) if part]
    real = os.sep
    # 마지막 값: 루트 폴더에서 `real`까지 모든 폴더가 관리자만 고칠 수 있는 것인가
    guarded = [_admin_only(os.lstat(real))]
    followed = 0
    while pending:
        part = pending.pop()
        if part == os.curdir:
            continue
        if part == os.pardir:
            # `real`에는 링크가 없으므로 글자로 한 마디 올라가는 것이 실제로 올라가는 것과 같다
            if real != os.sep:
                real = os.path.dirname(real)
                guarded.pop()
            continue
        step = os.path.join(real, part)
        info = os.lstat(step)
        if stat.S_ISLNK(info.st_mode):
            followed += 1
            if not (guarded[-1] and info.st_uid == 0 and os.geteuid() != 0) or followed > _MAX_LINKS:
                raise _Linked(step)
            target = os.readlink(step)
            if target.startswith(os.sep):
                real = os.sep
                del guarded[1:]
            pending.extend(part for part in reversed(target.split(os.sep)) if part)
        elif stat.S_ISDIR(info.st_mode):
            real = step
            guarded.append(guarded[-1] and _admin_only(info))
        else:
            raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), step)
    return real


def _admin_only(info: os.stat_result) -> bool:
    return info.st_uid == 0 and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


@dataclasses.dataclass
class _Entry:
    """한 파일을 바꿨다가 돌려놓는 데 필요한 것. `original`이 None이면 원래 없던 파일이다."""

    shown: str
    # 파일은 언제나 쥔 폴더 안의 이름으로 읽고 쓴다. `action`이 현재 폴더를 바꿔도, 경로가 링크로 바뀌어도 같은 파일이다
    folder: _Folder
    name: str
    base: Optional[bytes]
    original: Optional[bytes]
    mode: int = 0
    atime_ns: int = 0
    mtime_ns: int = 0
    stage: int = _UNTOUCHED

    @property
    def path(self) -> str:
        """실제 경로. 보관 목록에 적는 데 쓴다."""
        return os.path.join(self.folder.real, self.name)


class _Target(NamedTuple):
    """`swap`의 한 줄이 가리키는 곳: 쥔 폴더와 그 안의 이름."""

    shown: str
    base: Optional[bytes]
    folder: _Folder
    name: str


class _State(NamedTuple):
    """어떤 경로에 놓인 것. `content`가 None이면 아무것도 없다."""

    content: Optional[bytes]
    # 링크·폴더처럼 보통 파일이 아닌 것이 놓여 있거나 읽지 못했다
    odd: bool = False


class _Stopped(BaseException):
    """끝내라는 신호를 받았다. `finally`의 되돌리기를 거쳐 나가려고 예외로 바꾼 것이다."""


class _StopSignals:
    """`SIGTERM`·`SIGHUP`·`SIGINT`를 받아도 원래대로 돌려놓은 뒤에 끝나게 한다.

    신호는 `action`이 도는 동안에만, 그리고 한 번만 예외(`_Stopped`)가 된다. 파일을 바꾸거나 돌려놓는
    도중에 오면 적어만 둔다. 쓰다 만 파일로 끝나지 않게 하려는 것이다.
    나갈 때 이전 처리기를 되돌려 놓고, 받은 신호를 그 처리기에 다시 보낸다.
    """

    def __init__(self) -> None:
        self.received: Optional[int] = None
        self._waiting = False
        self._previous: dict[int, Any] = {}

    def __enter__(self) -> _StopSignals:
        # 처리기는 주 스레드에서만 바꿀 수 있다. 다른 스레드에서 돌 때 신호는 주 스레드의 몫이다
        if threading.current_thread() is threading.main_thread():
            for signum in _STOP_SIGNALS:
                previous = signal.getsignal(signum)
                # 무시하게 해 둔 신호는 계속 무시한다. None은 파이썬 밖에서 건 처리기라 되돌려 놓을 수 없다
                if previous is not None and previous != signal.SIG_IGN:
                    self._previous[signum] = previous
                    signal.signal(signum, self._handle)
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        for signum, previous in self._previous.items():
            signal.signal(signum, previous)
        # 돌려놓지 못했다는 예외만은 신호보다 먼저다. 프로세스가 끝나 버리면 보관 폴더의 위치를 알릴 길이 없다
        if self.received is None or (exc_type is not None and issubclass(exc_type, RevertError)):
            return
        if self._previous[self.received] is signal.default_int_handler:
            raise KeyboardInterrupt() from None
        os.kill(os.getpid(), self.received)
        # 이전 처리기가 프로세스를 끝내지 않았다(적어만 두는 처리기 등)
        raise SystemExit(128 + self.received) from None

    def _handle(self, signum: int, frame: Any) -> None:
        if self.received is None:
            self.received = signum
        if self._waiting:
            self._waiting = False
            raise _Stopped()

    def arm(self) -> None:
        """이제부터는 신호가 오면 바로 멈춘다. 그 전에 와 있었으면 지금 멈춘다."""
        self._waiting = True
        if self.received is not None:
            self._waiting = False
            raise _Stopped()

    def disarm(self) -> None:
        self._waiting = False


# ---------------------------------------------------------------------------
# 바꾸기 전: 폴더 쥐기, 살피기, 보관
# ---------------------------------------------------------------------------


def _inspect_all(swap: dict[str, Optional[bytes]], folders: _Folders) -> list[_Entry]:
    """바꿀 파일이 든 폴더를 모두 쥐고 잠근 다음 파일을 읽고 살핀다.

    받아들일 수 없는 것이 하나라도 있으면 한꺼번에 알리고 시작하지 않는다.
    """
    refused: list[str] = []
    targets: list[_Target] = []
    cwd = os.getcwd()
    for shown, base in swap.items():
        try:
            target = _find(shown, base, cwd, folders)
        except ValueError as error:
            refused.append(str(error))
            continue
        if target is not None:
            targets.append(target)
    # 읽기 전에 잠근다. 다른 실행이 바꿔 둔 내용을 원본으로 알고 읽지 않으려는 것이다
    folders.lock_all()
    entries: list[_Entry] = []
    identities: set[tuple] = set()
    for target in targets:
        try:
            found = _inspect(target)
        except ValueError as error:
            refused.append(str(error))
            continue
        if found is None:
            continue
        entry, identity = found
        if identity in identities:
            # 뒤의 것이 앞의 것을 덮으면, 돌려놓을 때 앞의 것을 남이 고친 내용으로 잘못 본다
            refused.append(f"같은 파일이 두 번 들어 있다: {target.shown}")
            continue
        identities.add(identity)
        entries.append(entry)
    if refused:
        raise ValueError("고치기 전 내용으로 바꿀 수 없는 파일이 있어 아무것도 건드리지 않았다. " + "; ".join(refused))
    return entries


def _find(shown: str, base: Optional[bytes], cwd: str, folders: _Folders) -> Optional[_Target]:
    """한 경로의 폴더를 쥐고 (쥔 폴더, 그 안의 이름)을 돌려준다. 폴더가 없어 바꿀 것이 없으면 None."""
    if base is not None and not isinstance(base, bytes):
        raise ValueError(f"고치기 전 내용은 bytes나 None이어야 한다: {shown}")
    # `..`를 글자로 지우지 않고(`abspath`) 그대로 따라간다. 링크 뒤의 `..`는 글자로 지운 곳과 다른 폴더다
    parent, name = os.path.split(os.path.join(cwd, shown))
    if name in ("", os.curdir, os.pardir):
        raise ValueError(f"보통 파일이 아니다: {shown}")
    try:
        folder = folders.hold(parent)
    except _Linked as error:
        raise ValueError(
            f"경로 중간의 심볼릭 링크({error.link})는 따라가지 않는다. 링크를 거치지 않는 실제 경로를 준다: {shown}"
        ) from None
    except (FileNotFoundError, NotADirectoryError):
        if base is None:
            return None
        raise ValueError(f"파일을 둘 폴더가 없다(없던 폴더는 만들지 않는다): {shown}") from None
    except OSError as error:
        raise ValueError(f"폴더를 열 수 없다: {shown} ({error})") from error
    return _Target(shown, base, folder, name)


def _inspect(target: _Target) -> Optional[tuple[_Entry, tuple]]:
    """한 파일을 읽어 (돌려놓는 데 필요한 것, 같은 파일인지 가릴 값)을 돌려준다. 바꿀 것이 없으면 None."""
    shown, base, folder, name = target
    try:
        info = os.lstat(name, dir_fd=folder.fd)
    except FileNotFoundError:
        if base is None:
            return None
        _require_writable(folder, os.curdir, shown)
        return _Entry(shown, folder, name, base, None), ("name", id(folder), name)
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f"심볼릭 링크는 바꾸지 않는다. 링크가 가리키는 파일의 경로를 준다: {shown}")
    # 열기 전에 가린다. FIFO는 여는 것만으로 멈춘다
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"보통 파일이 아니다: {shown}")
    _require_writable(folder, os.curdir if base is None else name, shown)
    try:
        with open(name, "rb", opener=_within(folder, _PRIVATE)) as handle:
            info = os.fstat(handle.fileno())
            original = handle.read()
    except OSError as error:
        raise ValueError(f"읽을 수 없는 파일이다: {shown} ({error})") from error
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"보통 파일이 아니다: {shown}")
    # 그 자리에서 고쳐 쓰므로 다른 이름으로도 바뀐 내용이 보이고, 치웠다가 다시 만들면 연결이 끊긴다
    if info.st_nlink > 1:
        raise ValueError(f"하드 링크가 {info.st_nlink}개인 파일은 바꾸지 않는다: {shown}")
    entry = _Entry(
        shown, folder, name, base, original, stat.S_IMODE(info.st_mode), info.st_atime_ns, info.st_mtime_ns
    )
    return entry, ("inode", info.st_dev, info.st_ino)


def _require_writable(folder: _Folder, name: str, shown: str) -> None:
    # 바꾸다가 중간에 막히는 것보다 시작하지 않는 쪽이 낫다. 만들거나 치우는 것은 폴더(`.`)에 쓰는 일이다
    needed = os.W_OK | os.X_OK if name == os.curdir else os.W_OK
    if not os.access(name, needed, dir_fd=folder.fd):
        raise ValueError(f"쓸 수 없는 파일이나 폴더다: {shown}")


def _keep_originals(entries: list[_Entry]) -> str:
    """원본을 모두 시스템 임시 폴더에 적어 두고 그 폴더를 돌려준다.

    메모리에 쥔 원본은 프로세스가 죽으면 같이 사라진다. 그때 사람이 손으로 돌려놓을 수 있게 목록을 같이 둔다.
    """
    kept_dir = tempfile.mkdtemp(prefix="forge-loop-revert-")
    try:
        files = []
        for number, entry in enumerate(entries):
            name = None
            if entry.original is not None:
                name = _label(number, entry)
                _write_new(os.path.join(kept_dir, name), entry.original)
            files.append(
                {
                    "path": entry.path,
                    "kept": name,
                    "mode": None if name is None else format(entry.mode, "04o"),
                    "mtime_ns": None if name is None else entry.mtime_ns,
                }
            )
        index = json.dumps({"about": _INDEX_ABOUT, "files": files}, ensure_ascii=False, indent=2)
        _write_new(os.path.join(kept_dir, _INDEX), index.encode("utf-8", "backslashreplace"))
    except BaseException:
        shutil.rmtree(kept_dir, ignore_errors=True)
        raise
    return kept_dir


def _label(number: int, entry: _Entry) -> str:
    # 긴 이름은 뒤쪽만 쓴다. 앞에 붙는 글자 때문에 파일 이름 길이 한도를 넘지 않게 한다
    return f"{number:04d}-{entry.name[-60:]}"


# ---------------------------------------------------------------------------
# 바꾸기와 돌려놓기
# ---------------------------------------------------------------------------


def _place(entry: _Entry) -> None:
    """한 파일을 고치기 전 상태로 만든다."""
    folder, name = entry.folder, entry.name
    if entry.base is None:
        entry.stage = _PLACING
        os.unlink(name, dir_fd=folder.fd)
    elif entry.original is None:
        with open(name, "xb", opener=_within(folder, _SHARED)) as handle:
            # 만드는 데 성공한 뒤에만 손댄 것으로 적는다. 살핀 뒤에 남이 만든 파일을 우리 것으로 알고 지우지 않으려는 것이다
            entry.stage = _PLACING
            handle.write(entry.base)
    else:
        entry.stage = _PLACING
        with open(name, "wb", opener=_within(folder, _PRIVATE)) as handle:
            handle.write(entry.base)
        # 초 단위 수정 시각과 크기로 캐시를 판단하는 도구(.pyc 등)가 고친 뒤 내용의 캐시로 돌지 않게 한다
        info = os.lstat(name, dir_fd=folder.fd)
        if info.st_mtime_ns // 10**9 == entry.mtime_ns // 10**9:
            os.utime(name, ns=(info.st_atime_ns, entry.mtime_ns + 10**9), dir_fd=folder.fd, follow_symlinks=False)
    entry.stage = _PLACED


def _put_back(entries: list[_Entry], kept_dir: str) -> None:
    """손댄 파일을 모두 원래대로 돌려놓고 보관본을 지운다. 하나가 안 되어도 나머지는 끝까지 돌려놓는다.

    돌려놓지 못한 것이나 남이 건드린 것이 있으면 보관본을 남기고 `RevertError`.
    """
    failed: list[str] = []
    changed: list[str] = []
    for number, entry in enumerate(entries):
        if entry.stage == _UNTOUCHED:
            continue
        noted: list[str] = []
        try:
            _restore(entry, os.path.join(kept_dir, "changed-" + _label(number, entry)), noted)
        except Exception as error:  # 어떤 오류든 나머지 파일을 돌려놓는 일을 막지 않는다
            failed.append(f"{entry.shown}({'. '.join(noted + [str(error)])})")
        else:
            changed.extend(f"{entry.shown}: {note}" for note in noted)
    if not failed and not changed:
        shutil.rmtree(kept_dir, ignore_errors=True)
        return
    reasons = []
    if failed:
        reasons.append("원래대로 돌려놓지 못한 파일이 있다: " + "; ".join(failed))
    if changed:
        reasons.append("도는 동안 누가 건드린 파일이 있다(원래대로 돌려놓았다): " + "; ".join(changed))
    raise RevertError(kept_dir, ". ".join(reasons))


def _restore(entry: _Entry, aside: str, noted: list[str]) -> None:
    """한 파일을 원래대로 돌려놓는다. 우리가 둔 것과 달라져 있었으면 그 사정을 `noted`에 적는다.

    쓰기 직전에 읽어 틈을 줄일 뿐이다. 그 읽기와 쓰기 사이에 바깥에서 고친 내용은 보관 없이 덮인다.
    """
    current = _look(entry)
    # 바꾸다 만 파일은 무엇이 놓여 있든 우리가 그렇게 둔 것이다
    if entry.stage == _PLACED and current != _State(entry.base):
        noted.append(_set_aside(entry, current, aside))
    original = _State(entry.original)
    if current != original:
        if entry.original is None:
            _remove(entry)
        else:
            _write_plain(entry, entry.original)
    if entry.original is None:
        if _look(entry) != original:
            raise OSError("잠시 만든 파일이 지워지지 않았다")
    else:
        # `_write_plain`이 폴더를 다시 만들어 쥐었을 수 있다. 그 뒤의 `fd`를 쓴다
        fd = entry.folder.fd
        if stat.S_IMODE(os.lstat(entry.name, dir_fd=fd).st_mode) != entry.mode:
            os.chmod(entry.name, entry.mode, dir_fd=fd)
        if _look(entry) != original:
            raise OSError("돌려놓은 뒤의 내용이 원본과 다르다")
        # 내용을 확인한 읽기보다 뒤에 둔다. 수정 시각이 달라진 채로 두면 캐시·빌드 도구가 파일이 바뀐 것으로 본다
        if os.lstat(entry.name, dir_fd=fd).st_mtime_ns != entry.mtime_ns:
            os.utime(entry.name, ns=(entry.atime_ns, entry.mtime_ns), dir_fd=fd, follow_symlinks=False)
    if entry.folder.strayed():
        # 돌려놓은 곳은 처음에 쥔 그 폴더다. 처음의 경로로는 이제 그 파일에 닿지 않는다
        noted.append(f"폴더({entry.folder.real})가 지워졌거나 옮겨졌거나 그 경로가 링크로 바뀌어 있었다")


def _set_aside(entry: _Entry, current: _State, aside: str) -> str:
    """우리가 둔 것과 다른 내용을 덮어쓰기 전에 보관하고, 무엇이 달라져 있었는지를 돌려준다."""
    if current.odd:
        return "보통 파일이 아닌 것으로 바뀌어 있었다"
    if current.content is None:
        return "없어져 있었다"
    if current.content == entry.original:
        return "이미 원래 내용으로 돌아가 있었다"
    try:
        _write_new(aside, current.content)
    except OSError as error:
        raise OSError(f"남이 고친 내용을 보관하지 못해 덮어쓰지 않았다: {error}") from error
    return f"고쳐져 있던 내용을 {aside}에 보관했다"


def _look(entry: _Entry) -> _State:
    try:
        if not stat.S_ISREG(os.lstat(entry.name, dir_fd=entry.folder.fd).st_mode):
            return _State(None, True)
        with open(entry.name, "rb", opener=_within(entry.folder, _PRIVATE)) as handle:
            return _State(handle.read())
    except FileNotFoundError:
        return _State(None)
    except OSError:
        return _State(None, True)


def _within(folder: _Folder, mode: int) -> Callable[[str, int], int]:
    """`open`의 opener: 쥔 폴더 안의 이름을 연다. 링크를 따라가면 그것이 가리키는 다른 파일을 읽고 쓰게 된다."""

    def opener(name: str, flags: int) -> int:
        return os.open(name, flags | os.O_NOFOLLOW, mode, dir_fd=folder.fd)

    return opener


def _write_new(path: str, data: bytes) -> None:
    with open(path, "xb") as handle:
        handle.write(data)


def _write_plain(entry: _Entry, data: bytes) -> None:
    """그 자리에 보통 파일로 쓴다. 링크처럼 다른 것이 놓여 있으면 따라가지 않고 지운 뒤 새로 만든다."""
    folder, name = entry.folder, entry.name
    try:
        info: Optional[os.stat_result] = os.lstat(name, dir_fd=folder.fd)
    except FileNotFoundError:
        info = None
    if info is not None:
        if not stat.S_ISREG(info.st_mode):
            os.unlink(name, dir_fd=folder.fd)
        elif not info.st_mode & stat.S_IWUSR:
            # 도는 동안 쓰기 권한이 빠졌어도 돌려놓는다. 권한은 쓴 뒤에 원래 값으로 맞춘다
            os.chmod(name, stat.S_IMODE(info.st_mode) | stat.S_IWUSR, dir_fd=folder.fd)
    try:
        handle = open(name, "wb", opener=_within(folder, _PRIVATE))
    except FileNotFoundError:
        # 만들면서 여는데 없다는 것은 폴더가 없다는 뜻이다. 도는 동안 폴더째 지워졌어도 원본은 제자리에 돌려놓는다
        folder.remake()
        handle = open(name, "wb", opener=_within(folder, _PRIVATE))
    with handle:
        handle.write(data)


def _remove(entry: _Entry) -> None:
    try:
        os.unlink(entry.name, dir_fd=entry.folder.fd)
    except FileNotFoundError:
        pass
