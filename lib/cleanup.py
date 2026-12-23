"""Conservative cleanup of known, ignored, untracked artifacts only."""
import argparse
import json
import os
import stat
import subprocess
import sys

from runtime import git, project_root, safe_path


def tracked_files(root):
    tracked = git(root, "ls-files", "-z")
    try:
        git(root, "rev-parse", "--verify", "HEAD")
    except subprocess.CalledProcessError:
        pass
    else:
        # Preserve tracked content even after a staged deletion.
        tracked += git(root, "ls-tree", "-r", "--name-only", "-z", "HEAD")
    return {os.fsdecode(p) for p in tracked.split(b"\0") if p}


def exclusion(root, path, tracked):
    relative = str(path.relative_to(root))
    if not safe_path(root, path):
        return "symlink-or-nested-repository"
    if not path.is_file():
        return "not-regular-file"
    if relative in tracked:
        return "tracked"
    code = subprocess.run(["git", "-C", str(root), "check-ignore", "--quiet", "--", relative],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE).returncode
    if code not in (0, 1):
        raise RuntimeError("git check-ignore failed")
    return None if code == 0 else "not-ignored"


def unlink_artifact(root, path):
    # Open parents without following links; never recursively remove directories.
    relative = path.relative_to(root)
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
            try:
                os.stat(".git", dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError("nested repository appeared during cleanup")
        info = os.stat(relative.name, dir_fd=descriptor, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("artifact is no longer a regular file")
        os.unlink(relative.name, dir_fd=descriptor)
    finally:
        os.close(descriptor)


def cleanup(root, apply=False, all_temp=False):
    candidates = []
    refs = root / ".design-refs"
    if safe_path(root, refs) and refs.is_dir():
        candidates.extend(p for p in sorted(refs.iterdir()) if p.suffix.lower() in {".png", ".jpg"})
    if all_temp:
        for name in ("plan.md", "analysis.md"):
            path = root / ".claude/temp" / name
            if path.exists() or path.is_symlink():
                candidates.append(path)
    tracked = tracked_files(root)
    result = dict(mode="apply" if apply else "dry-run", candidates=[], deleted=[], preserved=[])
    for path in candidates:
        relative = str(path.relative_to(root))
        reason = exclusion(root, path, tracked)
        if reason:
            result["preserved"].append(dict(path=relative, reason=reason))
            continue
        result["candidates"].append(relative)
        if apply:
            reason = exclusion(root, path, tracked_files(root))
            if reason:
                result["preserved"].append(dict(path=relative, reason=reason))
                continue
            unlink_artifact(root, path)
            result["deleted"].append(relative)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    parser.add_argument("--all", action="store_true", dest="all_temp")
    args = parser.parse_args()
    try:
        result = cleanup(project_root(args.project_root), args.apply, args.all_temp)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(error=str(error))), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
