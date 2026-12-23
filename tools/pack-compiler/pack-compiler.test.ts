import { afterEach, describe, expect, it } from 'bun:test';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import {
  assertNoHardcodedCachePaths,
  assertSafeRelativePath,
  CODEX_SANDBOX_WARNING,
  compilePack,
  INSTALL_STATE_REL_PATH,
} from './compiler';
import { getMergeMarkers, installPack, uninstallPack } from './installer';

const REPO_ROOT = resolve(import.meta.dir, '..', '..');
const CLI_PATH = resolve(import.meta.dir, 'cli.ts');

const tempDirs: string[] = [];

function createTempDir(prefix = 'forge-pack-test-'): string {
  const dir = mkdtempSync(join(tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}

function createSyntheticRepo(root: string): void {
  mkdirSync(join(root, '.claude-plugin'), { recursive: true });
  mkdirSync(join(root, 'rules'), { recursive: true });
  mkdirSync(join(root, 'skills', 'handoff'), { recursive: true });
  mkdirSync(join(root, 'skills', 'start'), { recursive: true });
  mkdirSync(join(root, 'agents'), { recursive: true });

  writeFileSync(
    join(root, '.claude-plugin', 'plugin.json'),
    JSON.stringify({ name: 'code-forge', version: '1.2.3' }, null, 2),
    'utf8'
  );
  writeFileSync(
    join(root, 'rules', 'thinking-model.md'),
    '---\nalwaysApply: true\n---\n\n# Thinking Model\n\nGROUND -> APPLY -> VERIFY\n',
    'utf8'
  );
  writeFileSync(
    join(root, 'rules', 'coding-standards.md'),
    '---\npaths:\n  - "**/*.ts"\n---\n\n# Coding\n\nRef: @${CLAUDE_PLUGIN_ROOT}/references/detail.md\n',
    'utf8'
  );
  writeFileSync(
    join(root, 'skills', 'handoff', 'SKILL.md'),
    '---\nname: handoff\ndescription: Save session handoff context.\n---\n\n# /handoff\n\nUse ${CLAUDE_PLUGIN_ROOT}/bin/forge\n',
    'utf8'
  );
  writeFileSync(
    join(root, 'skills', 'start', 'SKILL.md'),
    '---\nname: start\ndescription: Full implementation workflow.\n---\n\n# /start\n\nUse @{CLAUDE_PLUGIN_ROOT}/rules/thinking-model.md\n',
    'utf8'
  );
  writeFileSync(
    join(root, 'agents', 'scout.md'),
    '---\nname: scout\ndescription: Fast codebase explorer.\ntools: Read, Glob, Grep\ndisallowedTools:\n  - Write\n  - Edit\nmodel: haiku\n---\n\n# Scout\n\nREAD-ONLY exploration.\n',
    'utf8'
  );
  writeFileSync(
    join(root, 'agents', 'implementor.md'),
    '---\nname: implementor\ndescription: Implements planned changes.\ntools: Read, Write, Edit, Bash\ndisallowedTools: []\nmodel: sonnet\n---\n\n# Implementor\n\nApply minimal changes.\n',
    'utf8'
  );
}

function runCli(args: string[]): { exitCode: number; stdout: string; stderr: string } {
  const proc = Bun.spawnSync([process.execPath, CLI_PATH, ...args], {
    stdout: 'pipe',
    stderr: 'pipe',
  });
  return {
    exitCode: proc.exitCode,
    stdout: proc.stdout.toString('utf8'),
    stderr: proc.stderr.toString('utf8'),
  };
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir && existsSync(dir)) {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe('compilePack', () => {
  it('supports dry-run mode without creating output files', () => {
    const outDir = join(createTempDir(), 'dry-run-out');
    const result = compilePack({
      host: 'codex',
      sourceDir: REPO_ROOT,
      outDir,
      dryRun: true,
    });

    expect(result.dryRun).toBe(true);
    expect(result.writtenPaths).toEqual([]);
    expect(existsSync(outDir)).toBe(false);
    expect(result.files.length).toBeGreaterThan(0);
    expect(result.manifest.files.length).toBeGreaterThan(0);
  });

  it('compiles Claude pack from real repo with stable IDs, aliases, digests, and zero cache paths', () => {
    const outDir = createTempDir();
    const result = compilePack({
      host: 'claude',
      sourceDir: REPO_ROOT,
      outDir,
    });

    expect(result.host).toBe('claude');
    expect(result.packProfile).toBe('full');
    expect(existsSync(join(outDir, 'manifest.json'))).toBe(true);
    expect(existsSync(join(outDir, 'CLAUDE.md'))).toBe(true);
    expect(existsSync(join(outDir, '.claude-plugin', 'plugin.json'))).toBe(true);
    expect(existsSync(join(outDir, 'rules', 'thinking-model.md'))).toBe(true);
    expect(existsSync(join(outDir, 'skills', 'handoff', 'SKILL.md'))).toBe(true);
    expect(existsSync(join(outDir, 'agents', 'scout.md'))).toBe(true);

    const manifest = result.manifest;
    expect(manifest.schemaVersion).toBe('code-forge.pack-manifest/v1');
    expect(manifest.ownership.cachePathsIncluded).toBe(false);
    expect(manifest.hostCapabilities.liveHostDiscovery).toBe('unverified');

    const scout = manifest.components.find((c) => c.id === 'agent:scout');
    expect(scout).toBeDefined();
    expect(scout?.aliases).toEqual(['scanner', 'scout']);
    expect(scout?.sourceSha256).toMatch(/^[a-f0-9]{64}$/);

    const handoff = manifest.components.find((c) => c.id === 'skill:handoff');
    expect(handoff?.aliases).toEqual(['/handoff', 'handoff']);

    for (const file of result.files) {
      expect(() => assertNoHardcodedCachePaths(file.content, file.path)).not.toThrow();
    }
  });

  it('compiles Codex core pack with sandbox-inheritance warning and openai.yaml policies', () => {
    const outDir = createTempDir();
    const result = compilePack({
      host: 'codex',
      sourceDir: REPO_ROOT,
      outDir,
    });

    expect(result.host).toBe('codex');
    expect(result.packProfile).toBe('core');
    expect(existsSync(join(outDir, 'plugin.json'))).toBe(true);
    expect(existsSync(join(outDir, 'AGENTS.md'))).toBe(true);
    expect(existsSync(join(outDir, 'manifest.json'))).toBe(true);

    // Core role TOMLs exist
    for (const role of ['scanner', 'builder', 'critic', 'researcher']) {
      const tomlPath = join(outDir, '.codex', 'agents', `${role}.toml`);
      expect(existsSync(tomlPath)).toBe(true);
      const content = readFileSync(tomlPath, 'utf8');
      expect(content).toContain('inherits parent session sandbox');
      expect(content).toContain('Do NOT assume independent read-only sandbox');
      expect(content).not.toMatch(/^\s*sandbox\s*=/m);
      expect(content).not.toMatch(/^\s*sandbox_mode\s*=/m);
    }

    // Explicit-only vs implicit-allowed openai.yaml policies
    const startYaml = readFileSync(join(outDir, 'skills', 'start', 'agents', 'openai.yaml'), 'utf8');
    expect(startYaml).toContain('allow_implicit_invocation: false');
    const handoffYaml = readFileSync(join(outDir, 'skills', 'handoff', 'agents', 'openai.yaml'), 'utf8');
    expect(handoffYaml).toContain('allow_implicit_invocation: true');

    // AGENTS.md embeds core rules directly instead of pointing to CLAUDE.md
    const agentsMd = readFileSync(join(outDir, 'AGENTS.md'), 'utf8');
    expect(agentsMd).toContain('GROUND');
    expect(agentsMd).toContain('.codex/agents/*.toml');
    expect(agentsMd).not.toContain('Read CLAUDE.md');

    // Manifest includes explicit Codex sandbox-inheritance warning metadata
    const warning = result.manifest.warnings.find((w) => w.code === CODEX_SANDBOX_WARNING.code);
    expect(warning).toBeDefined();
    expect(warning?.severity).toBe('warning');
    expect(warning?.message).toContain('inherits parent session sandbox');
    expect(warning?.paths).toContain('.codex/agents/*.toml');
    expect(result.manifest.hostCapabilities.tomlSandboxEnforcement).toBe('inherited-from-parent');
    expect(result.manifest.ownership.cachePathsIncluded).toBe(false);

    for (const file of result.files) {
      expect(() => assertNoHardcodedCachePaths(file.content, file.path)).not.toThrow();
    }
  });

  it('compiles Codex full pack with zero hardcoded cache paths or unexpanded CLAUDE_PLUGIN_ROOT', () => {
    const outDir = createTempDir();
    const result = compilePack({
      host: 'codex',
      sourceDir: REPO_ROOT,
      outDir,
      packProfile: 'full',
    });

    expect(result.packProfile).toBe('full');
    expect(result.manifest.components.some((c) => c.id === 'skill:debate')).toBe(true);
    expect(result.manifest.components.some((c) => c.id === 'skill:voice')).toBe(true);
    for (const file of result.files) {
      expect(() => assertNoHardcodedCachePaths(file.content, file.path)).not.toThrow();
    }
  });

  it('produces deterministic byte-for-byte output and reacts to source edits', () => {
    const fixture = createTempDir('forge-fixture-');
    createSyntheticRepo(fixture);

    const run1 = compilePack({ host: 'codex', sourceDir: fixture, dryRun: true });
    const run2 = compilePack({ host: 'codex', sourceDir: fixture, dryRun: true });

    expect(run1.manifest.sourceDigest).toBe(run2.manifest.sourceDigest);
    expect(run1.files.length).toBe(run2.files.length);
    for (let i = 0; i < run1.files.length; i += 1) {
      expect(run1.files[i].path).toBe(run2.files[i].path);
      expect(run1.files[i].sha256).toBe(run2.files[i].sha256);
      expect(run1.files[i].content).toBe(run2.files[i].content);
    }

    // Mutate one source file and verify digest updates deterministically
    writeFileSync(
      join(fixture, 'rules', 'thinking-model.md'),
      '---\nalwaysApply: true\n---\n\n# Thinking Model\n\nGROUND -> APPLY -> VERIFY -> ADAPT\n',
      'utf8'
    );
    const run3 = compilePack({ host: 'codex', sourceDir: fixture, dryRun: true });
    expect(run3.manifest.sourceDigest).not.toBe(run1.manifest.sourceDigest);

    const ruleBefore = run1.manifest.components.find((c) => c.id === 'rule:thinking-model');
    const ruleAfter = run3.manifest.components.find((c) => c.id === 'rule:thinking-model');
    expect(ruleAfter?.sourceSha256).not.toBe(ruleBefore?.sourceSha256);

    const handoffBefore = run1.manifest.components.find((c) => c.id === 'skill:handoff');
    const handoffAfter = run3.manifest.components.find((c) => c.id === 'skill:handoff');
    expect(handoffAfter?.sourceSha256).toBe(handoffBefore?.sourceSha256);
  });

  it('rejects unsafe paths and forbidden cache paths', () => {
    expect(() => assertSafeRelativePath('../escape.md')).toThrow();
    expect(() => assertSafeRelativePath('/etc/passwd')).toThrow();
    expect(() => assertSafeRelativePath('C:/temp/file.md')).toThrow();
    expect(() =>
      assertNoHardcodedCachePaths('path: ~/.claude/plugins/cache/forge/1.0/x.md', 'test')
    ).toThrow();
    expect(() => assertNoHardcodedCachePaths('root: ${CLAUDE_PLUGIN_ROOT}/rules', 'test')).toThrow();
  });
});

describe('installPack & uninstallPack', () => {
  it('previews conflicts in dry-run without touching existing user files', () => {
    const fixture = createTempDir('forge-fixture-');
    createSyntheticRepo(fixture);
    const target = createTempDir('forge-target-');

    const userAgents = '# My Custom Project\n\nKeep this rule.\n';
    const userSkill = '# User custom handoff\n';
    writeFileSync(join(target, 'AGENTS.md'), userAgents, 'utf8');
    mkdirSync(join(target, 'skills', 'handoff'), { recursive: true });
    writeFileSync(join(target, 'skills', 'handoff', 'SKILL.md'), userSkill, 'utf8');

    const preview = installPack({
      host: 'codex',
      sourceDir: fixture,
      targetDir: target,
      dryRun: true,
    });

    expect(preview.dryRun).toBe(true);
    expect(preview.actions.find((a) => a.path === 'AGENTS.md')?.action).toBe('merge-append');
    expect(preview.conflictCount).toBe(1);
    expect(preview.conflicts[0].path).toBe('skills/handoff/SKILL.md');

    // Disk must remain completely unchanged
    expect(readFileSync(join(target, 'AGENTS.md'), 'utf8')).toBe(userAgents);
    expect(readFileSync(join(target, 'skills', 'handoff', 'SKILL.md'), 'utf8')).toBe(userSkill);
    expect(existsSync(join(target, INSTALL_STATE_REL_PATH))).toBe(false);
  });

  it('preserves user content with merge markers, is idempotent, and uninstalls owned files only', () => {
    const fixture = createTempDir('forge-fixture-');
    createSyntheticRepo(fixture);
    const target = createTempDir('forge-target-');

    const userAgents = '# My Custom Project\n\nDo not lose this line.\n';
    const userSkill = '# User custom handoff skill\n';
    const unrelatedFile = 'keep-me\n';

    writeFileSync(join(target, 'AGENTS.md'), userAgents, 'utf8');
    mkdirSync(join(target, 'skills', 'handoff'), { recursive: true });
    writeFileSync(join(target, 'skills', 'handoff', 'SKILL.md'), userSkill, 'utf8');
    writeFileSync(join(target, 'NOTES.txt'), unrelatedFile, 'utf8');

    // 1st install
    const first = installPack({
      host: 'codex',
      sourceDir: fixture,
      targetDir: target,
    });
    expect(first.conflictCount).toBe(1);
    expect(first.appliedCount).toBeGreaterThan(0);

    // User skill untouched, user AGENTS preserved with markers
    expect(readFileSync(join(target, 'skills', 'handoff', 'SKILL.md'), 'utf8')).toBe(userSkill);
    const mergedAgents = readFileSync(join(target, 'AGENTS.md'), 'utf8');
    const markers = getMergeMarkers('codex');
    expect(mergedAgents.startsWith(userAgents)).toBe(true);
    expect(mergedAgents).toContain(markers.start);
    expect(mergedAgents).toContain(markers.end);

    // 2nd install is idempotent
    const second = installPack({
      host: 'codex',
      sourceDir: fixture,
      targetDir: target,
    });
    expect(second.appliedCount).toBe(0);
    expect(second.unchangedCount).toBeGreaterThan(0);
    expect(second.conflictCount).toBe(1);
    expect(readFileSync(join(target, 'AGENTS.md'), 'utf8')).toBe(mergedAgents);

    // User modifies one compiler-owned file after install
    const modifiedRulePath = join(target, 'rules', 'coding-standards.md');
    const modifiedRuleContent = '# User edited this rule\n';
    writeFileSync(modifiedRulePath, modifiedRuleContent, 'utf8');

    // Re-install must detect conflict and preserve user's edited owned file
    const third = installPack({
      host: 'codex',
      sourceDir: fixture,
      targetDir: target,
    });
    expect(third.conflicts.some((c) => c.path === 'rules/coding-standards.md')).toBe(true);
    expect(readFileSync(modifiedRulePath, 'utf8')).toBe(modifiedRuleContent);

    // Uninstall dry-run previews without deleting anything
    const uninstallPreview = uninstallPack({ targetDir: target, dryRun: true });
    expect(uninstallPreview.stateFound).toBe(true);
    expect(uninstallPreview.removedCount).toBeGreaterThan(0);
    expect(uninstallPreview.preservedCount).toBe(1);
    expect(existsSync(join(target, 'plugin.json'))).toBe(true);

    // Real uninstall removes only unchanged compiler-owned files
    const uninstalled = uninstallPack({ targetDir: target });
    expect(uninstalled.removedCount).toBeGreaterThan(0);
    expect(uninstalled.preservedCount).toBe(1);

    expect(existsSync(join(target, 'plugin.json'))).toBe(false);
    expect(existsSync(join(target, 'manifest.json'))).toBe(false);
    expect(existsSync(join(target, '.codex', 'agents', 'scanner.toml'))).toBe(false);

    // Preserved: unrelated file, untracked conflicting skill, user-modified owned rule, user AGENTS.md
    expect(readFileSync(join(target, 'NOTES.txt'), 'utf8')).toBe(unrelatedFile);
    expect(readFileSync(join(target, 'skills', 'handoff', 'SKILL.md'), 'utf8')).toBe(userSkill);
    expect(readFileSync(modifiedRulePath, 'utf8')).toBe(modifiedRuleContent);
    expect(readFileSync(join(target, 'AGENTS.md'), 'utf8')).toBe(userAgents);
  });

  it('refuses to overwrite malformed merge markers in AGENTS.md', () => {
    const fixture = createTempDir('forge-fixture-');
    createSyntheticRepo(fixture);
    const target = createTempDir('forge-target-');

    const malformed = '# Custom\n<!-- BEGIN code-forge-pack:codex -->\nbroken content\n';
    writeFileSync(join(target, 'AGENTS.md'), malformed, 'utf8');

    const result = installPack({ host: 'codex', sourceDir: fixture, targetDir: target });
    expect(result.conflicts.some((c) => c.path === 'AGENTS.md')).toBe(true);
    expect(readFileSync(join(target, 'AGENTS.md'), 'utf8')).toBe(malformed);
  });

  it('updates merge block cleanly when source rule changes while preserving user text', () => {
    const fixture = createTempDir('forge-fixture-');
    createSyntheticRepo(fixture);
    const target = createTempDir('forge-target-');

    const userHeader = '# Team Header\n\nKeep top.\n';
    writeFileSync(join(target, 'AGENTS.md'), userHeader, 'utf8');

    installPack({ host: 'codex', sourceDir: fixture, targetDir: target });

    writeFileSync(
      join(fixture, 'rules', 'thinking-model.md'),
      '---\nalwaysApply: true\n---\n\n# Thinking Model\n\nUPDATED_RULE_MARKER\n',
      'utf8'
    );

    const updated = installPack({ host: 'codex', sourceDir: fixture, targetDir: target });
    expect(updated.actions.find((a) => a.path === 'AGENTS.md')?.action).toBe('merge-update');

    const agentsContent = readFileSync(join(target, 'AGENTS.md'), 'utf8');
    expect(agentsContent.startsWith(userHeader)).toBe(true);
    expect(agentsContent).toContain('UPDATED_RULE_MARKER');

    // Uninstall strips updated block cleanly
    uninstallPack({ targetDir: target });
    expect(readFileSync(join(target, 'AGENTS.md'), 'utf8')).toBe(userHeader);
    expect(existsSync(join(target, INSTALL_STATE_REL_PATH))).toBe(false);
  });
});

describe('cli', () => {
  it('supports build, install (--dry-run / --strict), and uninstall via JSON output', () => {
    const fixture = createTempDir('forge-fixture-');
    createSyntheticRepo(fixture);
    const outDir = join(createTempDir('forge-out-'), 'pack');
    const targetDir = createTempDir('forge-target-');

    const buildDry = runCli([
      'build',
      '--host',
      'codex',
      '--out',
      outDir,
      '--source',
      fixture,
      '--dry-run',
      '--json',
    ]);
    expect(buildDry.exitCode).toBe(0);
    const buildJson = JSON.parse(buildDry.stdout) as { dryRun: boolean; warnings: Array<{ code: string }> };
    expect(buildJson.dryRun).toBe(true);
    expect(buildJson.warnings.some((w) => w.code === 'CODEX_SANDBOX_INHERITANCE')).toBe(true);
    expect(existsSync(outDir)).toBe(false);

    // Pre-create conflicting user file and verify --strict exits 2 while preserving it
    mkdirSync(join(targetDir, 'skills', 'handoff'), { recursive: true });
    writeFileSync(join(targetDir, 'skills', 'handoff', 'SKILL.md'), '# user file\n', 'utf8');

    const installStrict = runCli([
      'install',
      '--host',
      'codex',
      '--target',
      targetDir,
      '--source',
      fixture,
      '--strict',
      '--json',
    ]);
    expect(installStrict.exitCode).toBe(2);
    const installJson = JSON.parse(installStrict.stdout) as { conflictCount: number };
    expect(installJson.conflictCount).toBe(1);
    expect(readFileSync(join(targetDir, 'skills', 'handoff', 'SKILL.md'), 'utf8')).toBe('# user file\n');

    const uninstallRes = runCli(['uninstall', '--target', targetDir, '--json']);
    expect(uninstallRes.exitCode).toBe(0);
    const uninstallJson = JSON.parse(uninstallRes.stdout) as { removedCount: number; preservedCount: number };
    expect(uninstallJson.removedCount).toBeGreaterThan(0);
    expect(uninstallJson.preservedCount).toBe(0);
    expect(readFileSync(join(targetDir, 'skills', 'handoff', 'SKILL.md'), 'utf8')).toBe('# user file\n');
  });

  it('returns non-zero exit code on invalid host argument', () => {
    const res = runCli(['build', '--host', 'invalid', '--out', createTempDir()]);
    expect(res.exitCode).toBe(1);
    expect(res.stderr).toContain('invalid --host');
  });
});
