"""Run checks without host events or state writes; stdout is one JSON result."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

from runtime import git, project_root, run, safe_path

EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte"}
ES_CONFIGS = (
    "eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts",
    "eslint.config.mts", "eslint.config.cts", ".eslintrc", ".eslintrc.js",
    ".eslintrc.cjs", ".eslintrc.json", ".eslintrc.yml", ".eslintrc.yaml",
)


def changed_files(root):
    try:
        git(root, "rev-parse", "--verify", "HEAD")
    except Exception:
        tracked = git(root, "ls-files", "-z")
    else:
        tracked = git(root, "diff", "--name-only", "--no-renames", "-z", "HEAD", "--")
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted({os.fsdecode(p) for p in (tracked + untracked).split(b"\0") if p})


def workspace(root, filename, kind):
    directory = (root / filename).parent
    while True:
        configs = ES_CONFIGS if kind == "eslint" else ("tsconfig.json",)
        if any((directory / name).is_file() for name in configs):
            return directory
        if kind == "eslint" and (directory / "package.json").is_file():
            try:
                if "eslintConfig" in json.loads((directory / "package.json").read_text()):
                    return directory
            except (ValueError, OSError):
                pass
        if directory == root:
            return None
        directory = directory.parent


class Gate:
    def __init__(self, root, timeout=10, budget=25, max_files=20, max_workspaces=3):
        self.root = root
        self.timeout = timeout
        self.deadline = time.monotonic() + budget
        self.max_files = max_files
        self.max_workspaces = max_workspaces
        self.events = []
        self.changed = []

    def emit(self, kind, status, reason, detail, **fields):
        self.events.append(dict(type=kind, status=status, reason=reason, detail=detail, **fields))

    def execute(self, kind, command, cwd, **fields):
        remaining = self.deadline - time.monotonic()
        code, output = run(command, cwd, min(self.timeout, remaining))
        if code is None:
            status, reason = "warn", "budget"
        elif code == 124:
            status, reason = "warn", "timeout"
        elif code in (126, 127) or code < 0:
            status, reason = "warn", "execution-error"
        elif code == 0:
            status, reason = "pass", "checked"
        elif kind == "eslint" and code != 1:
            status, reason = "warn", "config-error"
        else:
            status, reason = "fail", "check-failed"
        self.emit(kind, status, reason, output.strip(), exit_code=code,
                  workspace=str(cwd.relative_to(self.root)), **fields)
        return code, output

    def check_tools(self, files):
        for kind in ("eslint", "tsc"):
            groups = {}
            relevant = [f for f in files if kind == "eslint" or Path(f).suffix.lower() in {".ts", ".tsx", ".mts", ".cts"}
                        or workspace(self.root, f, "tsc") is not None]
            for filename in relevant:
                ws = workspace(self.root, filename, kind)
                if ws is None:
                    self.emit(kind, "warn", "config-missing", filename, files=[filename])
                else:
                    groups.setdefault(ws, []).append(filename)
            for index, (ws, members) in enumerate(sorted(groups.items())):
                if index >= self.max_workspaces:
                    self.emit(kind, "warn", "workspace-limit", str(ws.relative_to(self.root)), files=members)
                    continue
                binary_dir = ws
                while not os.access(binary_dir / "node_modules/.bin" / kind, os.X_OK):
                    if binary_dir == self.root:
                        binary_dir = None
                        break
                    binary_dir = binary_dir.parent
                if binary_dir is None:
                    self.emit(kind, "warn", "tool-missing", str(ws.relative_to(self.root)), files=members)
                    continue
                binary = binary_dir / "node_modules/.bin" / kind
                args = ["--quiet", "--", *[self.root / f for f in members]] if kind == "eslint" else ["-p", ws, "--noEmit", "--pretty", "false"]
                self.execute(kind, [binary, *args], ws, files=members)

    def policies(self):
        found = []
        for directory, dirs, _ in os.walk(self.root, followlinks=False):
            parent = Path(directory)
            dirs[:] = sorted(d for d in dirs if d not in {".git", "node_modules", ".claude"}
                             and safe_path(self.root, parent / d))
            if len(parent.relative_to(self.root).parts) >= 4:
                dirs[:] = []
            if ".policy" in dirs:
                found.append(parent / ".policy")
                dirs.remove(".policy")
        return found

    def run_test(self, target, executed):
        if target in executed:
            return
        executed.add(target)
        relative = str(target.relative_to(self.root))
        if not safe_path(self.root, target) or not target.is_file():
            self.emit("test-trigger", "warn", "test-path-invalid", relative)
            return
        if "e2e" in target.relative_to(self.root).parts:
            self.emit("test-trigger", "warn", "manual-e2e", relative)
            return
        app = target.parent
        while True:
            runner = next((app / "node_modules/.bin" / name for name in ("jest", "vitest")
                           if os.access(app / "node_modules/.bin" / name, os.X_OK)), None)
            if runner is not None:
                args = ["--runInBand", "--runTestsByPath", target] if runner.name == "jest" else ["run", target]
                self.execute("test-trigger", [runner, *args], app, files=[relative])
                return
            if app == self.root:
                self.emit("test-trigger", "warn", "runner-missing", relative)
                return
            app = app.parent

    def check_tests_and_policy(self, files):
        policies = self.policies()
        if len(policies) > self.max_workspaces:
            self.emit("policy-sync", "warn", "workspace-limit", "policy scan limited",
                      files=[str(p.relative_to(self.root)) for p in policies[self.max_workspaces:]])
        executed = set()
        for filename in files:
            path = Path(filename)
            if re.search(r"\.(test|spec)\.", path.name):
                self.run_test(self.root / filename, executed)
                continue
            if (path.name.startswith(("styled.", "types.", "constants."))
                    or ".styles." in path.name or path.name.endswith(".d.ts")
                    or "pages" in path.parts or ("views" in path.parts and path.name == "index.tsx")):
                continue
            matched = False
            for policy in policies[:self.max_workspaces]:
                app = policy.parent
                if app != self.root and app not in (self.root / filename).parents:
                    continue
                checker = app / "scripts/policy-check.py"
                if not checker.is_file() or not safe_path(self.root, checker):
                    continue
                code, output = self.execute("policy-match", [sys.executable, checker, "--match", filename], app)
                if code != 0:
                    continue
                for line in output.splitlines():
                    if not line.startswith("TEST_FILES="):
                        continue
                    # Legacy matcher emits a space-separated list. Reject ambiguity.
                    for test in line[len("TEST_FILES="):].split():
                        target = app / test
                        if not safe_path(self.root, target) or not target.is_file():
                            self.emit("test-trigger", "warn", "test-path-invalid", test)
                            continue
                        matched = True
                        if "e2e" in Path(test).parts or ".spec." in target.name:
                            self.emit("test-trigger", "warn", "manual-e2e", test)
                            continue
                        self.run_test(target, executed)
            if not matched:
                existing = []
                for directory in ((self.root / filename).parent / "__tests__", (self.root / filename).parent.parent / "__tests__"):
                    if safe_path(self.root, directory) and directory.is_dir():
                        existing.extend(str(p.relative_to(self.root)) for p in directory.iterdir()
                                        if p.name.startswith((path.stem + ".test.", path.stem + ".spec.")))
                if existing:
                    for test in sorted(set(existing)):
                        self.run_test(self.root / test, executed)
                else:
                    self.emit("test-trigger", "warn", "test-missing", filename, files=[filename])
        for policy in policies[:self.max_workspaces]:
            for source in sorted(policy.glob("*.json")):
                if "schema" in source.stem or source.stem == "config" or not safe_path(self.root, source):
                    continue
                try:
                    data = json.loads(source.read_text())
                    affected = data.get("affectedFiles", [])
                    doc = data.get("sourceDoc", "")
                    if not isinstance(affected, list) or not all(isinstance(f, str) for f in affected) or not isinstance(doc, str):
                        raise ValueError("invalid affectedFiles/sourceDoc")
                except (ValueError, OSError, AttributeError) as error:
                    self.emit("policy-sync", "warn", "config-error", str(error))
                    continue
                if any(f in self.changed for f in affected) and doc and doc not in self.changed:
                    self.emit("policy-sync", "warn", "document-unchanged", str(source.relative_to(self.root)), files=[doc])

    def check_scope(self):
        plan = self.root / ".claude/temp/plan.md"
        if not plan.is_file() or not safe_path(self.root, plan):
            return
        for line in plan.read_text().splitlines():
            match = re.match(r"^- (.+?)(?: \[([^]]+)\])?$", line)
            if not match:
                continue
            filename, tag = match.groups()
            if filename not in self.changed or not tag:
                continue
            path = self.root / filename
            if not safe_path(self.root, path):
                continue
            if path.is_file() and not git(self.root, "ls-files", "--", filename):
                added = "\n".join("+" + row for row in path.read_text(errors="replace").splitlines())
            else:
                diff = os.fsdecode(git(self.root, "diff", "HEAD", "--", filename))
                added = "\n".join(row for row in diff.splitlines() if row.startswith("+") and not row.startswith("+++"))
            patterns = {"no-style": r"(variant|fontSize|fontWeight|color|padding|margin|gap|size)[=:\"']",
                        "no-new-deps": r"^\+import ", "ui-only": r"\b(if\s*\(|else\s|switch\s*\(|return\s|throw\s|await\s)"}
            pattern = patterns.get(tag.split(":")[-1])
            if pattern and re.search(pattern, added, re.I | re.M):
                self.emit("scope-type", "warn", "scope-violation", filename + " [" + tag + "]")
        planned = {re.sub(r" \[.*$", "", line[2:]) for line in plan.read_text().splitlines() if line.startswith("- ")}
        if planned:
            for filename in self.changed:
                if filename not in planned:
                    self.emit("scope", "warn", "outside-plan", filename)

    def check(self):
        self.changed = changed_files(self.root)
        files = []
        for filename in self.changed:
            if Path(filename).suffix.lower() not in EXTENSIONS:
                continue
            path = self.root / filename
            if not safe_path(self.root, path):
                self.emit("scope", "warn", "unsafe-path", filename)
            elif path.is_file():
                files.append(filename)
            else:
                self.emit("scope", "warn", "deleted-file", filename)
        if len(files) > self.max_files:
            self.emit("scope", "warn", "file-limit", "changed file limit", files=files[self.max_files:])
        selected = files[:self.max_files]
        self.check_tools(selected)
        self.check_tests_and_policy(selected)
        self.check_scope()
        if any(e["status"] == "fail" for e in self.events):
            status, code = "fail", 1
        elif any(e["status"] == "warn" for e in self.events):
            status, code = "warn", 2
        elif any(e["reason"] == "checked" for e in self.events):
            status, code = "pass", 0
        else:
            status, code = "skipped", 3
        return dict(status=status, exit_code=code, changed_files=self.changed, events=self.events)


def positive(value):
    number = float(value)
    if not 0 < number < float("inf"):
        raise argparse.ArgumentTypeError("must be finite and positive")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--timeout", type=positive, default=10)
    parser.add_argument("--budget", type=positive, default=25)
    args = parser.parse_args()
    try:
        result = Gate(project_root(args.project_root), args.timeout, args.budget).check()
    except Exception as error:
        result = dict(status="warn", exit_code=2, changed_files=[], events=[dict(
            type="runtime", status="warn", reason="execution-error", detail=str(error))])
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
