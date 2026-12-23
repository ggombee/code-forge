"""Small, dependency-free helpers shared by the runtime checks and cleanup."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile


def git(root, *args):
    return subprocess.check_output(
        ["git", "-C", str(root), *args], stderr=subprocess.PIPE
    )


def project_root(value):
    path = Path(value).absolute()
    if path != path.resolve():
        raise ValueError("project root must not contain symlinks")
    root = Path(os.fsdecode(git(path, "rev-parse", "--show-toplevel")).rstrip("\n"))
    if path != root:
        raise ValueError("--project-root must be the Git repository root")
    return root


def safe_path(root, path):
    """Reject links and nested repositories, including linked Git worktrees."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    current = root
    for part in relative.parts:
        if part in ("..", ".git"):
            return False
        current = current / part
        if current.is_symlink():
            return False
        if current.is_dir() and ((current / ".git").exists() or (current / ".git").is_symlink()):
            return False
    return True


def run(command, cwd, timeout):
    """Bound runtime, kill child processes on timeout, truncate only after exit."""
    if timeout <= 0:
        return None, "budget exhausted"
    try:
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen(
                [str(arg) for arg in command], cwd=str(cwd), stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
            )
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                return 124, "timeout"
            except BaseException:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                raise
            output.seek(0)
            return code, output.read(16384).decode("utf-8", errors="replace")
    except OSError as error:
        return 127, str(error)
