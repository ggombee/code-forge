# code-forge Pack Compiler

Zero-dependency Bun/TypeScript compiler that builds host-specific `claude` and `codex` packs from shared `rules/`, `skills/`, and `agents/`.

## Status

- **Implemented & locally tested (fixture/temp dirs):** deterministic compilation, `manifest.json` generation, conflict preview, non-destructive merge markers, idempotent install, owned-only uninstall, and CLI.
- **Unverified:** live Claude Code and Codex host discovery, implicit/explicit trigger behavior in real host sessions, runtime sandbox enforcement, and marketplace/update manager integration.

## CLI Usage

```bash
# Preview (dry-run) Codex core pack
bun tools/pack-compiler/cli.ts build --host codex --out /tmp/codex-pack --dry-run

# Write Claude pack
bun tools/pack-compiler/cli.ts build --host claude --out /tmp/claude-pack

# Preview install against an existing target directory
bun tools/pack-compiler/cli.ts install --host codex --target /tmp/my-project --dry-run --json

# Install (non-destructive; preserves user files & merges root instructions via markers)
bun tools/pack-compiler/cli.ts install --host codex --target /tmp/my-project

# Preview / run owned-only uninstall
bun tools/pack-compiler/cli.ts uninstall --target /tmp/my-project --dry-run
bun tools/pack-compiler/cli.ts uninstall --target /tmp/my-project
```

Flags:
- `--host <claude|codex>`: target host adapter.
- `--pack <core|full>`: pack profile (defaults to `core` for Codex, `full` for Claude).
- `--source <dir>`: optional source repository root (defaults to the repository root containing this tool).
- `--dry-run`: preview actions without creating, modifying, or deleting any files.
- `--strict`: (install only) exit with code `2` when conflicts are detected (still preserves user files).
- `--json`: emit structured JSON output.

## Generated Pack Layout

### Codex (`--host codex`, default `--pack core`)

- `plugin.json`: portable Codex plugin descriptor (`skills: "./skills"`, `hooks: null`).
- `AGENTS.md`: auto-loaded root instruction contract embedding `alwaysApply` rules directly (no pointer to `CLAUDE.md`) plus sandbox-inheritance notice.
- `rules/*.md`: lazy-loaded shared rule references with `CLAUDE_PLUGIN_ROOT` rewritten to relative paths.
- `skills/<name>/SKILL.md`: core skills (`start`, `test`, `handoff`, `forge-status`, `research`).
- `skills/<name>/agents/openai.yaml`: explicit/implicit invocation policy (`allow_implicit_invocation: false` for high-cost/workflow skills like `start`).
- `.codex/agents/<role>.toml`: optional role candidates (`scanner`, `builder`, `critic`, `researcher`) with explicit sandbox-inheritance warning headers.
- `manifest.json`: deterministic manifest with component IDs, aliases, source SHA-256 digests, owned file digests, zero hardcoded cache paths, and `CODEX_SANDBOX_INHERITANCE` warning metadata.

### Claude (`--host claude`, default `--pack full`)

- `.claude-plugin/plugin.json`: generated plugin descriptor.
- `CLAUDE.md`: auto-loaded root instruction contract embedding `alwaysApply` rules.
- `rules/*.md`, `skills/<name>/SKILL.md`, `agents/*.md`: compiled shared components with relative path rewrites.
- `manifest.json`: deterministic manifest.

## Important Codex Security Note

`.codex/agents/*.toml` inherits parent session sandbox, approval, provider, and MCP settings. TOML instructions and comments do **not** create an independent read-only sandbox. Enforce isolation via a restricted parent session or separate `codex exec --sandbox read-only` process.

## Testing

```bash
bun test tools/pack-compiler/pack-compiler.test.ts
```

All tests execute strictly inside `mkdtempSync(tmpdir())` and never touch `~/.claude` or `~/.codex`.
