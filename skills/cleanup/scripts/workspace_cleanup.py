#!/usr/bin/env python3
"""Inventory and clean leftover agent work: git worktrees, local branches, handoff docs, tmp files.

scan  : read-only. Classifies every item as safe / review / keep and writes a plan JSON.
apply : re-checks each selected item right before acting, then removes it with the
        non-forcing command (git worktree remove, git branch -d) or moves files to the Trash.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

CACHE_DIRS = {"node_modules", ".next", "build", "dist", ".gradle", ".turbo", ".cache",
              "coverage", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
              "storybook-static", "out", "target", ".parcel-cache", ".vite",
              "test-results", "playwright-report", "blob-report", ".idea"}
# Files that tools regenerate on every build; losing them costs nothing.
REGENERATED_FILES = {"next-env.d.ts", ".DS_Store", ".eslintcache"}
REGENERATED_SUFFIXES = (".tsbuildinfo",)
# Other apps' runtime files in /tmp (Logitech, Orca, ...) are never ours to remove.
TMP_SKIP_PREFIX = ("com.apple", "launchd", "powerlog", ".", "tmux-", "KSOutOfProcessFetcher",
                   "devio_", "orca-")
APP_MANAGED_WORKTREE_PARTS = ("/orca/workspaces/",)
DEFAULT_PLAN = Path.home() / ".cache" / "workspace-cleanup" / "plan.json"


def run(args, cwd=None, timeout=60):
    try:
        r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def git(repo, *args, timeout=60):
    return run(["git", "-C", str(repo), *args], timeout=timeout)


# ---------- process usage ----------

def busy_paths():
    """Paths referenced by running processes: cwd, command line, and any open file under /tmp."""
    refs = []
    rc, out, _ = run(["lsof", "-d", "cwd", "-Fn"], timeout=60)
    refs += [l[1:] for l in out.splitlines() if l.startswith("n/")]
    rc, out, _ = run(["ps", "ax", "-o", "command="], timeout=30)
    for line in out.splitlines():
        refs += re.findall(r"(/(?:Users|private|tmp)/[^\s'\"]+)", line)
    # Apps keep sockets, locks and logs open in /tmp without it being their cwd.
    rc, out, _ = run(["lsof", "-nP", "-Fn"], timeout=300)
    for line in out.splitlines():
        if line.startswith("n/private/tmp/") or line.startswith("n/tmp/"):
            p = line[1:].split(" ")[0]
            refs.append("/private" + p if p.startswith("/tmp/") else p)
    return refs


def in_use(path: str, refs) -> bool:
    p = os.path.realpath(path).rstrip("/") + "/"
    alt = path.rstrip("/") + "/"
    for r in refs:
        rr = r.rstrip("/") + "/"
        if rr.startswith(p) or rr.startswith(alt):
            return True
    return False


def age_days(ts: float) -> float:
    return (time.time() - ts) / 86400


# ---------- git helpers ----------

def default_base(repo):
    for ref in ("origin/main", "origin/master"):
        if git(repo, "rev-parse", "--verify", "-q", ref)[0] == 0:
            return ref
    return None


def gh_pr_states(repo):
    rc, url, _ = git(repo, "remote", "get-url", "origin")
    m = re.search(r"[:/]([^/:]+)/([^/]+?)(?:\.git)?$", url.strip())
    host = re.search(r"(?:@|//)([^/:]+)", url)
    if not m or not shutil.which("gh"):
        return {}
    slug = f"{m.group(1)}/{m.group(2)}"
    env_host = host.group(1) if host else "github.com"
    rc, out, err = run(["gh", "pr", "list", "--repo", f"{env_host}/{slug}", "--state", "all",
                        "--limit", "3000", "--json", "headRefName,state,number"], timeout=180)
    if rc != 0:
        print(f"[warn] gh pr list failed for {repo}: {err.strip()[:200]}", file=sys.stderr)
        return {}
    states = {}
    order = {"OPEN": 3, "MERGED": 2, "CLOSED": 1}
    for pr in json.loads(out or "[]"):
        b = pr["headRefName"]
        if order.get(pr["state"], 0) >= order.get(states.get(b, {}).get("state"), 0):
            states[b] = {"state": pr["state"], "number": pr["number"]}
    return states


def unpushed_count(repo_or_wt, rev):
    rc, out, _ = git(repo_or_wt, "rev-list", "--count", rev, "--not", "--remotes")
    return int(out.strip()) if rc == 0 and out.strip().isdigit() else -1


def is_ancestor(repo, rev, base):
    return base is not None and git(repo, "merge-base", "--is-ancestor", rev, base)[0] == 0


# ---------- scanners ----------

def list_worktrees(repo):
    rc, out, _ = git(repo, "worktree", "list", "--porcelain")
    items, cur = [], {}
    for line in out.splitlines() + [""]:
        if not line:
            if cur:
                items.append(cur)
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v if v else True
    return items


def inspect_worktree(repo, wt, base, prs, refs, keep, days):
    path = wt["worktree"]
    branch = wt.get("branch", "").removeprefix("refs/heads/") or None
    item = {"kind": "worktree", "repo": str(repo), "path": path, "branch": branch,
            "head": wt.get("HEAD", "")[:10], "reasons": []}
    if wt.get("prunable"):
        item.update(category="safe", action="prune", reasons=["경로가 없는 등록 정보"])
        return item
    if wt.get("locked"):
        item["reasons"].append("locked")
    if any(path == k or path.startswith(k.rstrip("/") + "/") for k in keep):
        item["reasons"].append("보존 지정")
    if any(part in path for part in APP_MANAGED_WORKTREE_PARTS):
        item["reasons"].append("보존 지정(앱이 관리하는 작업 공간)")
    if not os.path.isdir(path):
        item.update(category="review", action="none", reasons=["경로 없음(등록만 남음)"])
        return item
    if in_use(path, refs):
        item["reasons"].append("실행 중인 프로세스가 사용 중")
    rc, out, _ = git(path, "status", "--porcelain", "--ignored=matching", "--untracked-files=normal", timeout=180)
    dirty, extra_ignored = 0, []
    for line in out.splitlines():
        code, name = line[:2], line[3:].rstrip("/")
        if code == "!!":
            top = name.split("/")[0]
            last = name.split("/")[-1]
            regenerated = (top in CACHE_DIRS or last in CACHE_DIRS or last in REGENERATED_FILES
                           or last.endswith(REGENERATED_SUFFIXES))
            if not regenerated:
                extra_ignored.append(name)
        else:
            dirty += 1
    item["dirty"] = dirty
    if dirty:
        item["reasons"].append(f"미커밋 변경 {dirty}건")
    for marker in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        rc, p, _ = git(path, "rev-parse", "--git-path", marker)
        mp = p.strip()
        if mp and os.path.exists(mp if os.path.isabs(mp) else os.path.join(path, mp)):
            item["reasons"].append(f"진행 중인 {marker}")
    if extra_ignored:
        item["ignored_extra"] = extra_ignored[:10]
        item["reasons"].append("캐시가 아닌 무시 파일: " + ", ".join(extra_ignored[:5]))
    unpushed = unpushed_count(path, "HEAD")
    item["unpushed"] = unpushed
    if unpushed != 0:
        item["reasons"].append(f"원격에 없는 커밋 {unpushed}개" if unpushed > 0 else "원격 비교 실패")
    item["merged"] = is_ancestor(path, "HEAD", base)
    pr = prs.get(branch) if branch else None
    if pr:
        item["pr"] = pr
        if pr["state"] == "OPEN":
            item["reasons"].append(f"열린 PR #{pr['number']}")
    rc, idx, _ = git(path, "rev-parse", "--git-path", "index")
    idx_path = idx.strip() if os.path.isabs(idx.strip()) else os.path.join(path, idx.strip())
    mtime = max(os.path.getmtime(path), os.path.getmtime(idx_path) if os.path.exists(idx_path) else 0)
    item["age_days"] = round(age_days(mtime), 1)
    if item["age_days"] < days:
        item["reasons"].append(f"최근 {days}일 안에 사용")
    blocking = [r for r in item["reasons"]]
    if not blocking:
        item.update(category="safe", action="worktree-remove")
        item["reasons"] = ["깨끗함·원격 반영됨·미사용"]
    elif any(r.startswith(("실행 중", "보존 지정", "열린 PR", "최근")) for r in blocking):
        item.update(category="keep", action="none")
    else:
        item.update(category="review", action="none")
    return item


def scan_branches(repo, base, prs, checked_out, keep_branches, days):
    rc, out, _ = git(repo, "for-each-ref", "--format=%(refname:short)\t%(committerdate:unix)", "refs/heads")
    items = []
    for line in out.splitlines():
        name, _, ts = line.partition("\t")
        if name in ("main", "master", "develop") or name in checked_out or name in keep_branches:
            continue
        it = {"kind": "branch", "repo": str(repo), "branch": name, "reasons": [],
              "age_days": round(age_days(int(ts or 0)), 1)}
        merged = is_ancestor(repo, name, base)
        unpushed = unpushed_count(repo, name)
        pr = prs.get(name)
        it.update(merged=merged, unpushed=unpushed, pr=pr)
        if pr and pr["state"] == "OPEN":
            it.update(category="keep", action="none", reasons=[f"열린 PR #{pr['number']}"])
        elif merged:
            it.update(category="safe", action="branch-delete", reasons=["기준 브랜치에 병합됨"])
        elif pr and pr["state"] == "MERGED":
            it.update(category="safe", action="branch-delete-merged-pr", reasons=[f"PR #{pr['number']} 병합됨(스쿼시)"])
        elif unpushed == 0 and it["age_days"] >= days:
            note = f"PR #{pr['number']} {pr['state']}" if pr else "PR 없음"
            it.update(category="safe", action="branch-delete-pushed",
                      reasons=[f"원격에 같은 커밋이 있어 로컬만 지움({note})"])
        elif unpushed > 0:
            it.update(category="review", action="none", reasons=[f"원격에 없는 커밋 {unpushed}개"])
        else:
            it.update(category="keep", action="none", reasons=[f"최근 {days}일 안에 커밋"])
        items.append(it)
    return items


def scan_handoffs(roots, refs, days):
    items = []
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in CACHE_DIRS and d != ".git"]
            if dirpath.count(os.sep) - str(root).count(os.sep) >= 3:
                dirnames[:] = []
            for f in filenames:
                if not f.endswith(".md"):
                    continue
                p = os.path.join(dirpath, f)
                is_named = f.upper().startswith("HANDOFF")
                if not is_named:
                    try:
                        with open(p, encoding="utf-8", errors="ignore") as fh:
                            if "★ CURRENT" not in fh.read(20000):
                                continue
                    except OSError:
                        continue
                st = os.stat(p)
                items.append({"kind": "handoff", "path": p, "size": st.st_size,
                              "age_days": round(age_days(st.st_mtime), 1),
                              "category": "review", "action": "trash",
                              "reasons": ["완료 여부는 사람이 판단한다"]})
    return items


def scan_tmp(tmp_root, refs, days, keep):
    items = []
    uid = os.getuid()
    for entry in os.scandir(tmp_root):
        name = entry.name
        if name.startswith(TMP_SKIP_PREFIX):
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if st.st_uid != uid or entry.is_symlink():
            continue
        if not (entry.is_file(follow_symlinks=False) or entry.is_dir(follow_symlinks=False)):
            continue
        path = entry.path
        newest = st.st_mtime
        if entry.is_dir(follow_symlinks=False):
            rc, out, _ = run(["find", path, "-newermt", f"-{days} days", "-print", "-quit"], timeout=30)
            if out.strip():
                newest = time.time()
        it = {"kind": "tmp", "path": path, "age_days": round(age_days(newest), 1), "reasons": []}
        if any(path == k or path.startswith(k.rstrip("/") + "/") for k in keep):
            it.update(category="keep", action="none", reasons=["보존 지정"])
        elif in_use(path, refs):
            it.update(category="keep", action="none", reasons=["실행 중인 프로세스가 사용 중"])
        elif os.path.isdir(os.path.join(path, ".git")) or os.path.isfile(os.path.join(path, ".git")):
            it.update(category="review", action="none", reasons=["Git 작업 트리(워크트리 항목에서 처리)"])
        elif it["age_days"] < days:
            it.update(category="keep", action="none", reasons=[f"최근 {days}일 안에 수정"])
        else:
            it.update(category="safe", action="trash", reasons=[f"{days}일 넘게 안 씀"])
        items.append(it)
    return items


def du_bytes(path):
    rc, out, _ = run(["du", "-sk", path], timeout=120)
    try:
        return int(out.split()[0]) * 1024
    except (IndexError, ValueError):
        return None


# ---------- commands ----------

def cmd_scan(a):
    refs = busy_paths()
    keep = [os.path.abspath(k) for k in a.keep]
    items = []
    for repo in a.repo:
        repo = os.path.abspath(repo)
        if a.fetch:
            git(repo, "fetch", "--prune", "origin", timeout=600)
        base = default_base(repo)
        prs = gh_pr_states(repo) if a.gh else {}
        wts = list_worktrees(repo)
        main_path = wts[0]["worktree"] if wts else repo
        checked_out = {w.get("branch", "").removeprefix("refs/heads/") for w in wts if w.get("branch")}
        others = [w for w in wts if w["worktree"] != main_path]
        with cf.ThreadPoolExecutor(max_workers=a.jobs) as ex:
            items += list(ex.map(lambda w: inspect_worktree(repo, w, base, prs, refs, keep, a.days), others))
        items += scan_branches(repo, base, prs, checked_out, set(a.keep_branch), a.days)
    if a.handoff_root:
        items += scan_handoffs([os.path.abspath(r) for r in a.handoff_root], refs, a.days)
    if a.tmp:
        items += scan_tmp(a.tmp_root, refs, a.days, keep)
    if a.sizes:
        targets = [i for i in items if i["category"] == "safe" and i.get("path") and os.path.exists(i["path"])]
        with cf.ThreadPoolExecutor(max_workers=a.jobs) as ex:
            for i, size in zip(targets, ex.map(lambda i: du_bytes(i["path"]), targets)):
                i["bytes"] = size
    for n, i in enumerate(items, 1):
        i["id"] = n
    plan = {"created": dt.datetime.now().isoformat(timespec="seconds"), "days": a.days, "items": items}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=1))
    summary = {}
    for i in items:
        key = (i["kind"], i["category"])
        s = summary.setdefault(key, {"count": 0, "bytes": 0})
        s["count"] += 1
        s["bytes"] += i.get("bytes") or 0
    print(f"plan: {out}")
    print("kind\tcategory\tcount\tGiB")
    for (k, c), s in sorted(summary.items()):
        print(f"{k}\t{c}\t{s['count']}\t{s['bytes'] / 2**30:.1f}")


def recheck(i, refs):
    if i["action"] == "prune":
        return True, ""
    if i["kind"] == "worktree":
        p = i["path"]
        if not os.path.isdir(p):
            return False, "경로 없음"
        if in_use(p, refs):
            return False, "사용 중"
        if git(p, "status", "--porcelain", "--untracked-files=normal")[1].strip():
            return False, "변경 생김"
        if unpushed_count(p, "HEAD") != 0:
            return False, "원격에 없는 커밋"
        return True, ""
    if i["kind"] == "branch":
        repo = i["repo"]
        wts = list_worktrees(repo)
        if any(w.get("branch") == f"refs/heads/{i['branch']}" for w in wts):
            return False, "체크아웃됨"
        if i["action"] == "branch-delete-pushed" and unpushed_count(repo, i["branch"]) != 0:
            return False, "원격에 없는 커밋"
        return True, ""
    if i["kind"] in ("tmp", "handoff"):
        if not os.path.exists(i["path"]):
            return False, "이미 없음"
        if in_use(i["path"], refs):
            return False, "사용 중"
        return True, ""
    return False, "알 수 없는 항목"


def to_trash(path, stamp):
    dest_dir = Path.home() / ".Trash" / f"workspace-cleanup-{stamp}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / Path(path).name
    n = 1
    while dest.exists():
        dest = dest_dir / f"{Path(path).name}.{n}"
        n += 1
    shutil.move(path, dest)
    return str(dest)


def cmd_apply(a):
    plan = json.loads(Path(a.plan).read_text())
    ids = {int(x) for x in a.ids.split(",") if x.strip()} if a.ids else set()
    kinds = set(a.kind or [])
    chosen = [i for i in plan["items"]
              if (i["id"] in ids) or (a.all_safe and i["category"] == "safe" and (not kinds or i["kind"] in kinds))]
    chosen = [i for i in chosen if i["action"] != "none"]
    refs = busy_paths()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    pruned = set()
    results = []
    for i in chosen:
        ok, why = recheck(i, refs)
        if not ok:
            results.append({"id": i["id"], "result": "skipped", "why": why})
            continue
        if i["action"] == "prune":
            if i["repo"] not in pruned:
                rc, _, err = git(i["repo"], "worktree", "prune")
                pruned.add(i["repo"])
            results.append({"id": i["id"], "result": "pruned"})
        elif i["action"] == "worktree-remove":
            rc, _, err = git(i["repo"], "worktree", "remove", i["path"], timeout=600)
            results.append({"id": i["id"], "result": "removed" if rc == 0 else "failed", "why": err.strip()[:200]})
        elif i["action"].startswith("branch-delete"):
            rc, _, err = git(i["repo"], "branch", "-d", i["branch"])
            # `-d` only checks HEAD/upstream; a branch already contained in origin/main is
            # refused when the local main lags behind, yet deleting it loses nothing.
            lossless = (i["action"] in ("branch-delete-merged-pr", "branch-delete-pushed")
                        or (i["action"] == "branch-delete"
                            and is_ancestor(i["repo"], i["branch"], default_base(i["repo"]))))
            if rc != 0 and lossless:
                rc, _, err = git(i["repo"], "branch", "-D", i["branch"])
            results.append({"id": i["id"], "result": "deleted" if rc == 0 else "failed", "why": err.strip()[:200]})
        elif i["action"] == "trash":
            try:
                results.append({"id": i["id"], "result": "trashed", "to": to_trash(i["path"], stamp)})
            except OSError as e:
                results.append({"id": i["id"], "result": "failed", "why": str(e)[:200]})
    counts = {}
    for r in results:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    print(json.dumps({"counts": counts, "results": results}, ensure_ascii=False, indent=1))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="읽기 전용 점검과 계획 파일 작성")
    s.add_argument("--repo", action="append", default=[], help="Git 저장소(여러 번 지정)")
    s.add_argument("--handoff-root", action="append", default=[], help="핸드오프 문서를 찾을 폴더")
    s.add_argument("--tmp", action="store_true", help="/private/tmp 항목도 점검")
    s.add_argument("--tmp-root", default="/private/tmp")
    s.add_argument("--keep", action="append", default=[], help="보존할 경로(하위 포함)")
    s.add_argument("--keep-branch", action="append", default=[], help="보존할 브랜치")
    s.add_argument("--days", type=float, default=3, help="이 기간 안에 쓴 것은 보존")
    s.add_argument("--gh", action="store_true", help="gh로 PR 상태 조회")
    s.add_argument("--fetch", action="store_true", help="origin을 먼저 fetch")
    s.add_argument("--sizes", action="store_true", help="삭제 후보 용량 계산")
    s.add_argument("--jobs", type=int, default=8)
    s.add_argument("--out", default=str(DEFAULT_PLAN))
    s.set_defaults(func=cmd_scan)
    ap = sub.add_parser("apply", help="승인된 항목만 다시 확인한 뒤 정리")
    ap.add_argument("--plan", default=str(DEFAULT_PLAN))
    ap.add_argument("--ids", help="정리할 항목 id(쉼표 구분)")
    ap.add_argument("--all-safe", action="store_true", help="safe 분류 전체")
    ap.add_argument("--kind", action="append", choices=["worktree", "branch", "tmp", "handoff"],
                    help="--all-safe 범위를 종류로 제한")
    ap.set_defaults(func=cmd_apply)
    a = p.parse_args()
    if a.cmd == "scan" and not (a.repo or a.handoff_root or a.tmp):
        p.error("--repo, --handoff-root, --tmp 중 하나 이상 지정")
    if a.cmd == "apply" and not (a.ids or a.all_safe):
        p.error("--ids 또는 --all-safe 지정")
    a.func(a)


if __name__ == "__main__":
    main()
