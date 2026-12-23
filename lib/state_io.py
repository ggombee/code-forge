"""Bounded, process-safe JSON snapshot updates shared by host adapters."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import time
import uuid

MAX_BYTES = 1024 * 1024


def decode(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("snapshot exceeds size limit")
    def invalid(value):
        raise ValueError("non-finite JSON value: " + value)
    value = json.loads(raw, parse_constant=invalid)
    if not isinstance(value, dict):
        raise ValueError("snapshot must be a JSON object")
    return value


def merge(old, patch):
    result = dict(old)
    for key, value in patch.items():
        result[key] = merge(result[key], value) if isinstance(result.get(key), dict) and isinstance(value, dict) else value
    return result


@contextmanager
def file_lock(path, timeout, dir_fd=None):
    """Hold an exclusive flock without following links; never delete lock files."""
    lock = os.open(str(path), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=dir_fd)
    try:
        info = os.fstat(lock)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("unsafe lock file: " + str(path))
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("lock timeout: " + str(path))
                time.sleep(0.01)
        yield
    finally:
        os.close(lock)


@contextmanager
def locked_directory(root, parts, timeout=2):
    """Open relative directories without following links and lock the last one."""
    root = Path(root)
    if not root.is_absolute() or root != root.resolve():
        raise ValueError("state root must be an absolute path without symlinks")
    if not parts or any(not p or p in {".", "..", ".git"} or "/" in p for p in parts):
        raise ValueError("invalid state directory")
    directory = os.open(str(root), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts:
            try:
                os.mkdir(part, 0o700, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
            try:
                os.stat(".git", dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError("state directory is a nested repository")
        with file_lock(".snapshot.lock", timeout, dir_fd=directory):
            yield directory
    finally:
        os.close(directory)


def update_snapshot(root, parts, patch, timeout=2):
    """Each explicit relative scope has its own route snapshot and lock."""
    patch = decode(json.dumps(patch, allow_nan=False).encode())
    # v1 is additive: readers stop at any other version (event-schema.md §4).
    if patch.get("schema_version") not in (None, "1"):
        raise ValueError('schema_version must be "1"')
    with locked_directory(root, parts, timeout) as directory:
        previous = {}
        try:
            source = os.open("route.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            pass
        else:
            with os.fdopen(source, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("unsafe snapshot file")
                previous = decode(stream.read(MAX_BYTES + 1))
        result = merge(previous, patch)
        result["ts"] = patch.get("ts") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        result["producer"] = patch.get("producer") or "bin/forge emit-event"
        result["schema_version"] = "1"
        raw = (json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n").encode()
        if len(raw) > MAX_BYTES:
            raise ValueError("merged snapshot exceeds size limit")
        temporary = ".snapshot-" + uuid.uuid4().hex + ".tmp"
        try:
            target = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            with os.fdopen(target, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, "route.json", src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", required=True)
    args = parser.parse_args()
    try:
        patch = decode(sys.stdin.buffer.read(MAX_BYTES + 1))
        update_snapshot(args.project_root, (".claude", "state"), patch)
    except (OSError, ValueError, RecursionError) as error:
        print("emit-event: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
