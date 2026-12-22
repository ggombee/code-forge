import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, join, normalize, relative, resolve, sep } from 'node:path';
import type {
  CompiledFile,
  CompileOptions,
  CompileResult,
  ComponentDescriptor,
  ExecutionBoundary,
  HostCapabilities,
  HostTarget,
  ModelClass,
  PackManifest,
  PackProfile,
  PackWarning,
  ReasoningEffort,
} from './types';

export const COMPILER_VERSION = '0.1.0';
export const OWNER_ID = 'code-forge-pack-compiler';
export const INSTALL_STATE_REL_PATH = '.code-forge-pack/install-state.json';

export const CODEX_SANDBOX_WARNING: PackWarning = {
  code: 'CODEX_SANDBOX_INHERITANCE',
  severity: 'warning',
  message:
    '.codex/agents/*.toml inherits parent session sandbox, approval, provider, and MCP settings. Do not assume independent read-only sandbox enforcement from TOML files alone; enforce boundaries via a restricted parent session or separate codex exec process.',
  paths: ['.codex/agents/*.toml'],
};

const CODEX_CORE_SKILLS = new Set<string>(['start', 'test', 'handoff', 'forge-status', 'research']);

const CODEX_IMPLICIT_ALLOWED_SKILLS = new Set<string>(['handoff', 'forge-status', 'research']);

interface RoleMapping {
  codexRoleName: string;
  aliases: string[];
  boundary: ExecutionBoundary;
  modelClass: ModelClass;
  reasoningEffort: ReasoningEffort;
}

const CORE_ROLE_MAPPINGS: Record<string, RoleMapping> = {
  scout: {
    codexRoleName: 'scanner',
    aliases: ['scanner', 'scout'],
    boundary: 'read-only',
    modelClass: 'FAST',
    reasoningEffort: 'low',
  },
  implementor: {
    codexRoleName: 'builder',
    aliases: ['builder', 'implementor'],
    boundary: 'workspace-write',
    modelClass: 'BALANCED',
    reasoningEffort: 'medium',
  },
  architect: {
    codexRoleName: 'critic',
    aliases: ['critic', 'architect'],
    boundary: 'read-only',
    modelClass: 'DEEP',
    reasoningEffort: 'high',
  },
  researcher: {
    codexRoleName: 'researcher',
    aliases: ['researcher'],
    boundary: 'read-only',
    modelClass: 'BALANCED',
    reasoningEffort: 'medium',
  },
};

const FORBIDDEN_CACHE_PATTERNS: ReadonlyArray<{ label: string; regex: RegExp }> = [
  { label: 'claude plugins cache path', regex: /\.claude\/plugins\/cache/i },
  { label: 'plugins cache path', regex: /plugins\/cache\//i },
  { label: 'windows user absolute path', regex: /[A-Za-z]:\\Users\\[^\\\s]+/i },
  { label: 'macos user absolute path', regex: /\/Users\/[^/\s]+/i },
  { label: 'linux home absolute path', regex: /\/home\/[^/\s]+/i },
  { label: 'unexpanded CLAUDE_PLUGIN_ROOT', regex: /CLAUDE_PLUGIN_ROOT/ },
];

export function sha256Hex(content: string | Uint8Array): string {
  return createHash('sha256').update(content).digest('hex');
}

export function normalizeLineEndings(text: string): string {
  return text.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
}

export function toPosixPath(filePath: string): string {
  return filePath.split(sep).join('/').replace(/\\/g, '/');
}

export function assertSafeRelativePath(relPath: string): string {
  const posix = toPosixPath(relPath);
  if (!posix || posix.startsWith('/') || /^[A-Za-z]:/.test(posix)) {
    throw new Error(`Unsafe absolute output path rejected: ${relPath}`);
  }
  const segments = posix.split('/');
  if (segments.some((seg) => seg === '..' || seg === '')) {
    throw new Error(`Unsafe relative output path rejected: ${relPath}`);
  }
  return posix;
}

export function assertNoHardcodedCachePaths(content: string, contextLabel: string): void {
  for (const pattern of FORBIDDEN_CACHE_PATTERNS) {
    if (pattern.regex.test(content)) {
      throw new Error(`Forbidden ${pattern.label} detected in generated artifact: ${contextLabel}`);
    }
  }
}

export function rewritePluginRootRefs(content: string, host: HostTarget): string {
  const importPrefix = host === 'claude' ? '@./' : 'reference: ./';
  return content
    .replace(/\$\{CLAUDE_PLUGIN_ROOT:-[^}]*\}/g, '${FORGE_ROOT:-.}')
    .replace(/@\$\{CLAUDE_PLUGIN_ROOT\}\//g, importPrefix)
    .replace(/@\{CLAUDE_PLUGIN_ROOT\}\//g, importPrefix)
    .replace(/\$\{CLAUDE_PLUGIN_ROOT\}\//g, './')
    .replace(/\$CLAUDE_PLUGIN_ROOT\//g, './')
    .replace(/\$\{CLAUDE_PLUGIN_ROOT\}/g, '.')
    .replace(/\$CLAUDE_PLUGIN_ROOT/g, '.');
}

interface ParsedFrontmatter {
  fields: Record<string, string | boolean | string[]>;
  body: string;
}

export function parseFrontmatter(raw: string): ParsedFrontmatter {
  const normalized = normalizeLineEndings(raw);
  if (!normalized.startsWith('---\n')) {
    return { fields: {}, body: normalized };
  }
  const endIdx = normalized.indexOf('\n---\n', 4);
  if (endIdx === -1) {
    if (normalized.endsWith('\n---')) {
      return parseYamlSubset(normalized.slice(4, -4), '');
    }
    return { fields: {}, body: normalized };
  }
  const fmBlock = normalized.slice(4, endIdx);
  const body = normalized.slice(endIdx + 5).replace(/^\n+/, '');
  return parseYamlSubset(fmBlock, body);
}

function unquoteYamlString(value: string): string {
  const trimmed = value.trim();
  if (
    (trimmed.startsWith("'") && trimmed.endsWith("'")) ||
    (trimmed.startsWith('"') && trimmed.endsWith('"'))
  ) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function parseYamlSubset(fmBlock: string, body: string): ParsedFrontmatter {
  const fields: Record<string, string | boolean | string[]> = {};
  const lines = fmBlock.split('\n');
  let activeListKey: string | null = null;

  for (const line of lines) {
    if (!line.trim() || line.trim().startsWith('#')) {
      continue;
    }
    if (activeListKey && /^\s+-\s+/.test(line)) {
      const item = unquoteYamlString(line.replace(/^\s+-\s+/, ''));
      const current = fields[activeListKey];
      if (Array.isArray(current)) {
        current.push(item);
      } else {
        fields[activeListKey] = [item];
      }
      continue;
    }
    activeListKey = null;

    const match = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line);
    if (!match) {
      continue;
    }
    const key = match[1];
    const rawVal = match[2].trim();

    if (rawVal === '') {
      fields[key] = [];
      activeListKey = key;
      continue;
    }
    if (rawVal === '[]') {
      fields[key] = [];
      continue;
    }
    if (rawVal === 'true') {
      fields[key] = true;
      continue;
    }
    if (rawVal === 'false') {
      fields[key] = false;
      continue;
    }
    fields[key] = unquoteYamlString(rawVal);
  }

  return { fields, body };
}

function readPackVersion(sourceDir: string): string {
  const pluginJsonPath = join(sourceDir, '.claude-plugin', 'plugin.json');
  if (!existsSync(pluginJsonPath)) {
    return '0.0.0';
  }
  try {
    const parsed = JSON.parse(readFileSync(pluginJsonPath, 'utf8')) as { version?: unknown };
    return typeof parsed.version === 'string' && parsed.version.trim() ? parsed.version.trim() : '0.0.0';
  } catch {
    return '0.0.0';
  }
}

function listMarkdownFiles(dirPath: string): string[] {
  if (!existsSync(dirPath) || !statSync(dirPath).isDirectory()) {
    return [];
  }
  return readdirSync(dirPath)
    .filter((entry) => entry.endsWith('.md'))
    .sort((a, b) => a.localeCompare(b));
}

function listSkillDirs(skillsDir: string): string[] {
  if (!existsSync(skillsDir) || !statSync(skillsDir).isDirectory()) {
    return [];
  }
  return readdirSync(skillsDir)
    .filter((entry) => {
      const full = join(skillsDir, entry, 'SKILL.md');
      return existsSync(full) && statSync(full).isFile();
    })
    .sort((a, b) => a.localeCompare(b));
}

function inferModelClass(rawModel: string | undefined): ModelClass {
  const m = (rawModel ?? '').toLowerCase();
  if (m.includes('haiku') || m.includes('fast') || m.includes('mini')) {
    return 'FAST';
  }
  if (m.includes('opus') || m.includes('deep')) {
    return 'DEEP';
  }
  return 'BALANCED';
}

function inferEffort(modelClass: ModelClass): ReasoningEffort {
  if (modelClass === 'FAST') return 'low';
  if (modelClass === 'DEEP') return 'high';
  return 'medium';
}

function inferBoundary(
  fields: Record<string, string | boolean | string[]>,
  body: string
): ExecutionBoundary {
  const tools = typeof fields.tools === 'string' ? fields.tools.split(',').map((t) => t.trim()) : [];
  const disallowed = Array.isArray(fields.disallowedTools) ? fields.disallowedTools : [];
  const hasWriteOrEdit =
    (tools.includes('Write') || tools.includes('Edit')) &&
    !(disallowed.includes('Write') && disallowed.includes('Edit'));
  if (!hasWriteOrEdit && (disallowed.includes('Write') || /READ-ONLY/i.test(body))) {
    return 'read-only';
  }
  if (hasWriteOrEdit) {
    return 'workspace-write';
  }
  return 'read-only';
}

function tomlBasicString(value: string): string {
  return JSON.stringify(value);
}

function tomlMultilineString(value: string): string {
  const safe = normalizeLineEndings(value).replace(/"""/g, '\\"\\"\\"');
  return `"""\n${safe.trimEnd()}\n"""`;
}

function buildOpenAiYaml(skillName: string, description: string, allowImplicit: boolean): string {
  const shortDesc = description.replace(/\s+/g, ' ').trim().slice(0, 120);
  return [
    'interface:',
    `  display_name: ${JSON.stringify(skillName)}`,
    `  short_description: ${JSON.stringify(shortDesc || `code-forge skill: ${skillName}`)}`,
    'policy:',
    `  allow_implicit_invocation: ${allowImplicit ? 'true' : 'false'}`,
    '',
  ].join('\n');
}

function buildCodexAgentToml(
  roleName: string,
  description: string,
  modelClass: ModelClass,
  reasoningEffort: ReasoningEffort,
  boundary: ExecutionBoundary,
  componentId: string,
  sourceSha256: string,
  instructions: string
): string {
  return [
    `# Generated by ${OWNER_ID} v${COMPILER_VERSION}`,
    `# source_component_id = ${tomlBasicString(componentId)}`,
    `# source_sha256 = ${tomlBasicString(sourceSha256)}`,
    `# model_class = ${tomlBasicString(modelClass)} (advisory; resolved by host runtime)`,
    `# required_execution_boundary = ${tomlBasicString(boundary)} (ADVISORY ONLY)`,
    '# WARNING: Codex .codex/agents/*.toml inherits parent session sandbox, approval, provider, and MCP settings.',
    '# Do NOT assume independent read-only sandbox enforcement from this TOML file alone.',
    '# Enforce read-only boundaries via a restricted parent session or separate `codex exec --sandbox read-only` process.',
    '',
    `name = ${tomlBasicString(roleName)}`,
    `description = ${tomlBasicString(description.replace(/\s+/g, ' ').trim())}`,
    `model_reasoning_effort = ${tomlBasicString(reasoningEffort)}`,
    `developer_instructions = ${tomlMultilineString(instructions)}`,
    '',
  ].join('\n');
}

function buildRootInstructions(
  host: HostTarget,
  packVersion: string,
  packProfile: PackProfile,
  alwaysApplyRules: Array<{ name: string; body: string }>,
  pathScopedRules: Array<{ name: string; paths: string[] }>,
  skills: ComponentDescriptor[],
  agents: ComponentDescriptor[]
): string {
  const title =
    host === 'codex'
      ? '# code-forge — Codex Project Instructions'
      : '# code-forge — Claude Project Instructions';

  const lines: string[] = [
    title,
    '',
    `> Generated by ${OWNER_ID} v${COMPILER_VERSION} (pack v${packVersion}, host=${host}, profile=${packProfile}).`,
    '> Core invariants are embedded directly below so initial sessions do not depend on a follow-up Read.',
    '',
  ];

  if (host === 'codex') {
    lines.push(
      '## Codex Runtime Boundary Notice',
      '',
      '- `.codex/agents/*.toml` inherits parent session sandbox, approval, provider, and MCP settings.',
      '- Never treat role prompt text or TOML comments as an independent read-only sandbox.',
      '- Enforce read-only isolation via a restricted parent session or `codex exec --sandbox read-only`.',
      '- Use progressive disclosure: load `rules/*.md` and `skills/*/SKILL.md` only when relevant.',
      ''
    );
  } else {
    lines.push(
      '## Claude Runtime Notes',
      '',
      '- Keep root context lean; load path-scoped rules and specialized skills on demand.',
      ''
    );
  }

  for (const rule of alwaysApplyRules) {
    lines.push(`## Embedded Rule: ${rule.name}`, '', rule.body.trim(), '');
  }

  if (pathScopedRules.length > 0) {
    lines.push('## On-Demand / Path-Scoped Rules', '');
    for (const rule of pathScopedRules) {
      const scope = rule.paths.length > 0 ? rule.paths.join(', ') : 'on-demand reference';
      lines.push(`- \`./rules/${rule.name}.md\` (${scope})`);
    }
    lines.push('');
  }

  if (skills.length > 0) {
    lines.push('## Included Skills', '');
    for (const skill of skills) {
      const mode =
        host === 'codex'
          ? skill.implicitInvocation
            ? 'implicit-allowed'
            : 'explicit-only'
          : 'native';
      lines.push(`- \`${skill.name}\` (\`./skills/${skill.name}/SKILL.md\`, ${mode})`);
    }
    lines.push('');
  }

  if (agents.length > 0) {
    lines.push('## Included Agent Roles', '');
    for (const agent of agents) {
      const aliasStr = agent.aliases.length > 0 ? `aliases: ${agent.aliases.join(', ')}` : '';
      const boundaryStr = agent.requiredBoundary ?? 'read-only';
      const meta = [aliasStr, `boundary=${boundaryStr}`, agent.modelClass ? `class=${agent.modelClass}` : '']
        .filter(Boolean)
        .join(', ');
      lines.push(`- \`${agent.id}\` (${meta})`);
    }
    lines.push('');
  }

  return `${lines.join('\n').trimEnd()}\n`;
}

function makeCompiledFile(
  relPath: string,
  content: string,
  mergeMode: 'owned-file' | 'merge-block',
  componentIds: string[]
): CompiledFile {
  const safePath = assertSafeRelativePath(relPath);
  const normalized = normalizeLineEndings(content);
  assertNoHardcodedCachePaths(normalized, safePath);
  return {
    path: safePath,
    content: normalized,
    sha256: sha256Hex(Buffer.from(normalized, 'utf8')),
    bytes: Buffer.byteLength(normalized, 'utf8'),
    mergeMode,
    componentIds: [...new Set(componentIds)].sort((a, b) => a.localeCompare(b)),
  };
}

function stableJson(value: unknown): string {
  return `${JSON.stringify(value, null, 2)}\n`;
}

function writeCompiledOutput(outDir: string, files: CompiledFile[]): string[] {
  const resolvedOut = resolve(outDir);
  mkdirSync(resolvedOut, { recursive: true });
  const written: string[] = [];
  for (const file of files) {
    const dest = resolve(resolvedOut, file.path);
    const relCheck = relative(resolvedOut, dest);
    if (relCheck.startsWith('..') || isAbsolute(relCheck)) {
      throw new Error(`Output path escapes output directory: ${file.path}`);
    }
    mkdirSync(dirname(dest), { recursive: true });
    writeFileSync(dest, file.content, 'utf8');
    written.push(file.path);
  }
  return written;
}

export function compilePack(options: CompileOptions): CompileResult {
  const host: HostTarget = options.host;
  if (host !== 'claude' && host !== 'codex') {
    throw new Error(`Unsupported host target: ${String(options.host)}`);
  }

  const sourceDir = resolve(options.sourceDir);
  if (!existsSync(sourceDir) || !statSync(sourceDir).isDirectory()) {
    throw new Error(`Source directory does not exist: ${sourceDir}`);
  }

  const packProfile: PackProfile = options.packProfile ?? (host === 'codex' ? 'core' : 'full');
  const dryRun = options.dryRun ?? false;
  const packVersion = readPackVersion(sourceDir);

  const compiledFiles: CompiledFile[] = [];
  const components: ComponentDescriptor[] = [];
  const warnings: PackWarning[] = [];

  if (host === 'codex') {
    warnings.push({ ...CODEX_SANDBOX_WARNING, paths: [...CODEX_SANDBOX_WARNING.paths] });
  }

  // 1. Rules
  const rulesDir = join(sourceDir, 'rules');
  const ruleFiles = listMarkdownFiles(rulesDir);
  const alwaysApplyRules: Array<{ name: string; body: string }> = [];
  const pathScopedRules: Array<{ name: string; paths: string[] }> = [];

  for (const fileName of ruleFiles) {
    const ruleName = fileName.slice(0, -3);
    const fullPath = join(rulesDir, fileName);
    const rawBuffer = readFileSync(fullPath);
    const sourceSha = sha256Hex(rawBuffer);
    const rawText = rawBuffer.toString('utf8');
    const parsed = parseFrontmatter(rawText);
    const rewrittenFull = rewritePluginRootRefs(normalizeLineEndings(rawText), host);
    const rewrittenBody = rewritePluginRootRefs(parsed.body, host);
    const componentId = `rule:${ruleName}`;
    const outPath = `rules/${fileName}`;

    const alwaysApply = parsed.fields.alwaysApply === true;
    const rulePaths = Array.isArray(parsed.fields.paths) ? parsed.fields.paths : [];

    if (alwaysApply) {
      alwaysApplyRules.push({ name: ruleName, body: rewrittenBody });
    } else {
      pathScopedRules.push({ name: ruleName, paths: rulePaths });
    }

    compiledFiles.push(makeCompiledFile(outPath, rewrittenFull, 'owned-file', [componentId]));
    components.push({
      id: componentId,
      kind: 'rule',
      name: ruleName,
      aliases: [ruleName].sort(),
      sourcePath: normalize(join('rules', fileName)).replace(/\\/g, '/'),
      sourceSha256: sourceSha,
      outputPaths: [outPath],
      alwaysApply,
      paths: rulePaths.length > 0 ? [...rulePaths].sort() : undefined,
      capabilities: alwaysApply ? ['auto-load', 'policy'] : ['lazy-load', 'reference'],
      triggers: rulePaths.length > 0 ? [...rulePaths].sort() : alwaysApply ? ['session-start'] : ['on-demand'],
    });
  }

  // 2. Skills
  const skillsDir = join(sourceDir, 'skills');
  const allSkillNames = listSkillDirs(skillsDir);
  const selectedSkillNames =
    host === 'codex' && packProfile === 'core'
      ? allSkillNames.filter((name) => CODEX_CORE_SKILLS.has(name))
      : allSkillNames;

  for (const skillName of selectedSkillNames) {
    const fullPath = join(skillsDir, skillName, 'SKILL.md');
    const rawBuffer = readFileSync(fullPath);
    const sourceSha = sha256Hex(rawBuffer);
    const rawText = rawBuffer.toString('utf8');
    const parsed = parseFrontmatter(rawText);
    const rewritten = rewritePluginRootRefs(normalizeLineEndings(rawText), host);
    const description = typeof parsed.fields.description === 'string' ? parsed.fields.description : skillName;
    const componentId = `skill:${skillName}`;
    const skillOutPath = `skills/${skillName}/SKILL.md`;
    const outputPaths = [skillOutPath];

    compiledFiles.push(makeCompiledFile(skillOutPath, rewritten, 'owned-file', [componentId]));

    let implicitInvocation: boolean | undefined;
    if (host === 'codex') {
      const userInvocableFalse = parsed.fields['user-invocable'] === false;
      implicitInvocation = !userInvocableFalse && CODEX_IMPLICIT_ALLOWED_SKILLS.has(skillName);
      const yamlOutPath = `skills/${skillName}/agents/openai.yaml`;
      const yamlContent = buildOpenAiYaml(skillName, description, implicitInvocation);
      compiledFiles.push(makeCompiledFile(yamlOutPath, yamlContent, 'owned-file', [componentId]));
      outputPaths.push(yamlOutPath);
    }

    components.push({
      id: componentId,
      kind: 'skill',
      name: skillName,
      aliases: [`/${skillName}`, skillName].sort(),
      sourcePath: `skills/${skillName}/SKILL.md`,
      sourceSha256: sourceSha,
      outputPaths: outputPaths.sort(),
      implicitInvocation,
      capabilities:
        host === 'codex'
          ? implicitInvocation
            ? ['skill', 'implicit-allowed']
            : ['skill', 'explicit-only']
          : ['skill', 'native'],
      triggers: [skillName, `/${skillName}`].sort(),
    });
  }

  // 3. Agents
  const agentsDir = join(sourceDir, 'agents');
  const allAgentFiles = listMarkdownFiles(agentsDir);
  const selectedAgentFiles =
    host === 'codex' && packProfile === 'core'
      ? allAgentFiles.filter((fileName) => fileName.slice(0, -3) in CORE_ROLE_MAPPINGS)
      : allAgentFiles;

  for (const fileName of selectedAgentFiles) {
    const agentName = fileName.slice(0, -3);
    const fullPath = join(agentsDir, fileName);
    const rawBuffer = readFileSync(fullPath);
    const sourceSha = sha256Hex(rawBuffer);
    const rawText = rawBuffer.toString('utf8');
    const parsed = parseFrontmatter(rawText);
    const componentId = `agent:${agentName}`;
    const mapping = CORE_ROLE_MAPPINGS[agentName];

    const modelClass =
      mapping?.modelClass ??
      inferModelClass(typeof parsed.fields.model === 'string' ? parsed.fields.model : undefined);
    const reasoningEffort = mapping?.reasoningEffort ?? inferEffort(modelClass);
    const requiredBoundary = mapping?.boundary ?? inferBoundary(parsed.fields, parsed.body);
    const description =
      typeof parsed.fields.description === 'string' ? parsed.fields.description : agentName;
    const aliases = mapping ? [...mapping.aliases].sort() : [agentName];

    if (host === 'codex') {
      const roleName = mapping?.codexRoleName ?? agentName;
      const outPath = `.codex/agents/${roleName}.toml`;
      const rewrittenBody = rewritePluginRootRefs(parsed.body, host);
      const tomlContent = buildCodexAgentToml(
        roleName,
        description,
        modelClass,
        reasoningEffort,
        requiredBoundary,
        componentId,
        sourceSha,
        rewrittenBody
      );
      compiledFiles.push(makeCompiledFile(outPath, tomlContent, 'owned-file', [componentId]));
      components.push({
        id: componentId,
        kind: 'agent',
        name: agentName,
        aliases,
        sourcePath: `agents/${fileName}`,
        sourceSha256: sourceSha,
        outputPaths: [outPath],
        requiredBoundary,
        modelClass,
        reasoningEffort,
        capabilities: ['custom-agent-candidate', requiredBoundary, 'sandbox-inherited-from-parent'],
        triggers: aliases,
      });
    } else {
      const outPath = `agents/${fileName}`;
      const rewrittenFull = rewritePluginRootRefs(normalizeLineEndings(rawText), host);
      compiledFiles.push(makeCompiledFile(outPath, rewrittenFull, 'owned-file', [componentId]));
      components.push({
        id: componentId,
        kind: 'agent',
        name: agentName,
        aliases,
        sourcePath: `agents/${fileName}`,
        sourceSha256: sourceSha,
        outputPaths: [outPath],
        requiredBoundary,
        modelClass,
        reasoningEffort,
        capabilities: ['claude-agent', requiredBoundary],
        triggers: aliases,
      });
    }
  }

  // 4. Host manifest & auto-loaded root instruction file
  const sortedSkills = components.filter((c) => c.kind === 'skill').sort((a, b) => a.id.localeCompare(b.id));
  const sortedAgents = components.filter((c) => c.kind === 'agent').sort((a, b) => a.id.localeCompare(b.id));
  const rootFileRel = host === 'codex' ? 'AGENTS.md' : 'CLAUDE.md';
  const rootContent = buildRootInstructions(
    host,
    packVersion,
    packProfile,
    alwaysApplyRules,
    pathScopedRules,
    sortedSkills,
    sortedAgents
  );
  const rootRuleIds = alwaysApplyRules.map((r) => `rule:${r.name}`);
  compiledFiles.push(makeCompiledFile(rootFileRel, rootContent, 'merge-block', rootRuleIds));

  const pluginManifestPath = host === 'codex' ? 'plugin.json' : '.claude-plugin/plugin.json';
  const pluginManifestPayload =
    host === 'codex'
      ? {
          name: 'code-forge',
          version: packVersion,
          description: 'Compiled portable Codex pack for code-forge (core rules, skills, optional agent candidates).',
          skills: './skills',
          hooks: null,
        }
      : {
          name: 'code-forge',
          version: packVersion,
          description: 'Compiled Claude Code pack for code-forge.',
          rules: './rules',
          skills: './skills',
          agents: './agents',
        };
  compiledFiles.push(
    makeCompiledFile(pluginManifestPath, stableJson(pluginManifestPayload), 'owned-file', [])
  );

  // 5. Sort components & files deterministically
  components.sort((a, b) => a.id.localeCompare(b.id));
  compiledFiles.sort((a, b) => a.path.localeCompare(b.path));

  const sourceDigestInput = components
    .map((c) => `${c.id}:${c.sourcePath}:${c.sourceSha256}`)
    .join('\n');
  const sourceDigest = sha256Hex(sourceDigestInput);

  const hostCapabilities: HostCapabilities =
    host === 'codex'
      ? {
          liveHostDiscovery: 'unverified',
          tomlSandboxEnforcement: 'inherited-from-parent',
          hooksIncluded: false,
          autoLoadedRootFile: 'AGENTS.md',
          pluginManifestPath: 'plugin.json',
        }
      : {
          liveHostDiscovery: 'unverified',
          hooksIncluded: false,
          autoLoadedRootFile: 'CLAUDE.md',
          pluginManifestPath: '.claude-plugin/plugin.json',
        };

  const manifest: PackManifest = {
    schemaVersion: 'code-forge.pack-manifest/v1',
    compilerVersion: COMPILER_VERSION,
    packVersion,
    host,
    packProfile,
    sourceRootMode: 'relative',
    sourceDigest,
    componentCount: components.length,
    components,
    files: compiledFiles.map((f) => ({
      path: f.path,
      sha256: f.sha256,
      bytes: f.bytes,
      owner: OWNER_ID,
      mergeMode: f.mergeMode,
      componentIds: f.componentIds,
    })),
    warnings,
    hostCapabilities,
    ownership: {
      ownerId: OWNER_ID,
      cachePathsIncluded: false,
      stateFile: INSTALL_STATE_REL_PATH,
    },
  };

  const manifestJson = stableJson(manifest);
  const manifestFile = makeCompiledFile('manifest.json', manifestJson, 'owned-file', []);
  compiledFiles.push(manifestFile);
  compiledFiles.sort((a, b) => a.path.localeCompare(b.path));

  const writtenPaths = !dryRun && options.outDir ? writeCompiledOutput(options.outDir, compiledFiles) : [];

  return {
    host,
    packProfile,
    dryRun,
    outDir: options.outDir,
    manifest,
    files: compiledFiles,
    writtenPaths,
  };
}
