import { resolve } from 'node:path';
import { compilePack } from './compiler';
import { installPack, uninstallPack } from './installer';
import type { HostTarget, PackProfile } from './types';

interface ParsedArgs {
  command?: string;
  flags: Record<string, string | boolean>;
}

function parseArgs(argv: string[]): ParsedArgs {
  const [command, ...rest] = argv;
  const flags: Record<string, string | boolean> = {};

  for (let i = 0; i < rest.length; i += 1) {
    const token = rest[i];
    if (!token.startsWith('-')) {
      continue;
    }
    if (token === '--dry-run' || token === '--json' || token === '--strict' || token === '--help' || token === '-h') {
      flags[token.replace(/^-+/, '')] = true;
      continue;
    }
    if (token.includes('=')) {
      const eqIdx = token.indexOf('=');
      const key = token.slice(0, eqIdx).replace(/^-+/, '');
      flags[key] = token.slice(eqIdx + 1);
      continue;
    }
    const key = token.replace(/^-+/, '');
    const next = rest[i + 1];
    if (next && !next.startsWith('-')) {
      flags[key] = next;
      i += 1;
    } else {
      flags[key] = true;
    }
  }

  return { command, flags };
}

function requireHost(value: string | boolean | undefined): HostTarget {
  if (value === 'claude' || value === 'codex') {
    return value;
  }
  throw new Error('Missing or invalid --host <claude|codex>');
}

function requireStringFlag(value: string | boolean | undefined, flagName: string): string {
  if (typeof value === 'string' && value.trim()) {
    return value.trim();
  }
  throw new Error(`Missing required flag --${flagName} <dir>`);
}

function parseProfile(value: string | boolean | undefined): PackProfile | undefined {
  if (value === undefined) return undefined;
  if (value === 'core' || value === 'full') return value;
  throw new Error('Invalid --pack <core|full>');
}

function defaultSourceDir(): string {
  return resolve(import.meta.dir, '..', '..');
}

function printHelp(): void {
  const text = [
    'code-forge pack compiler (zero-dependency Bun/TypeScript)',
    '',
    'Usage:',
    '  bun tools/pack-compiler/cli.ts build --host <claude|codex> --out <dir> [--pack <core|full>] [--source <dir>] [--dry-run] [--json]',
    '  bun tools/pack-compiler/cli.ts install --host <claude|codex> --target <dir> [--pack <core|full>] [--source <dir>] [--dry-run] [--strict] [--json]',
    '  bun tools/pack-compiler/cli.ts uninstall --target <dir> [--host <claude|codex>] [--dry-run] [--json]',
    '',
    'Notes:',
    '  - Never touches ~/.claude or ~/.codex unless explicitly passed via --target.',
    '  - Never overwrites modified or untracked user files.',
    '  - Codex .codex/agents/*.toml inherits parent sandbox/approval settings.',
  ].join('\n');
  console.log(text);
}

function main(argv: string[]): number {
  const { command, flags } = parseArgs(argv);

  if (!command || command === '--help' || command === '-h' || flags.help || flags.h) {
    printHelp();
    return 0;
  }

  const asJson = flags.json === true;
  const dryRun = flags['dry-run'] === true;

  if (command === 'build') {
    const host = requireHost(flags.host);
    const outDir = requireStringFlag(flags.out, 'out');
    const sourceDir = typeof flags.source === 'string' ? resolve(flags.source) : defaultSourceDir();
    const packProfile = parseProfile(flags.pack);

    const result = compilePack({
      host,
      sourceDir,
      outDir: resolve(outDir),
      packProfile,
      dryRun,
    });

    if (asJson) {
      console.log(
        JSON.stringify(
          {
            command: 'build',
            host: result.host,
            packProfile: result.packProfile,
            dryRun: result.dryRun,
            outDir: result.outDir,
            componentCount: result.manifest.componentCount,
            fileCount: result.files.length,
            sourceDigest: result.manifest.sourceDigest,
            warnings: result.manifest.warnings,
            writtenPaths: result.writtenPaths,
            files: result.manifest.files.map((f) => f.path),
          },
          null,
          2
        )
      );
    } else {
      console.log(
        `[build] host=${result.host} profile=${result.packProfile} dryRun=${result.dryRun} components=${result.manifest.componentCount} files=${result.files.length} sourceDigest=${result.manifest.sourceDigest.slice(0, 12)}`
      );
      for (const warning of result.manifest.warnings) {
        console.log(`WARNING [${warning.code}]: ${warning.message}`);
      }
      if (result.dryRun) {
        console.log(`Preview only (no files written to ${result.outDir}).`);
      } else {
        console.log(`Wrote ${result.writtenPaths.length} files to ${result.outDir}.`);
      }
    }
    return 0;
  }

  if (command === 'install') {
    const host = requireHost(flags.host);
    const targetDir = requireStringFlag(flags.target, 'target');
    const sourceDir = typeof flags.source === 'string' ? resolve(flags.source) : defaultSourceDir();
    const packProfile = parseProfile(flags.pack);
    const strict = flags.strict === true;

    const result = installPack({
      host,
      sourceDir,
      targetDir: resolve(targetDir),
      packProfile,
      dryRun,
    });

    if (asJson) {
      console.log(
        JSON.stringify(
          {
            command: 'install',
            host: result.host,
            packProfile: result.packProfile,
            targetDir: result.targetDir,
            dryRun: result.dryRun,
            appliedCount: result.appliedCount,
            unchangedCount: result.unchangedCount,
            conflictCount: result.conflictCount,
            warnings: result.manifest.warnings,
            actions: result.actions,
            conflicts: result.conflicts,
          },
          null,
          2
        )
      );
    } else {
      console.log(
        `[install] host=${result.host} profile=${result.packProfile} dryRun=${result.dryRun} applied=${result.appliedCount} unchanged=${result.unchangedCount} conflicts=${result.conflictCount}`
      );
      for (const warning of result.manifest.warnings) {
        console.log(`WARNING [${warning.code}]: ${warning.message}`);
      }
      for (const conflict of result.conflicts) {
        console.log(`CONFLICT ${conflict.path}: ${conflict.reason}`);
      }
    }

    if (strict && result.conflictCount > 0) {
      return 2;
    }
    return 0;
  }

  if (command === 'uninstall') {
    const targetDir = requireStringFlag(flags.target, 'target');
    const host = flags.host !== undefined ? requireHost(flags.host) : undefined;

    const result = uninstallPack({
      targetDir: resolve(targetDir),
      host,
      dryRun,
    });

    if (asJson) {
      console.log(
        JSON.stringify(
          {
            command: 'uninstall',
            targetDir: result.targetDir,
            dryRun: result.dryRun,
            stateFound: result.stateFound,
            removedCount: result.removedCount,
            preservedCount: result.preservedCount,
            alreadyRemovedCount: result.alreadyRemovedCount,
            actions: result.actions,
          },
          null,
          2
        )
      );
    } else if (!result.stateFound) {
      console.log(`[uninstall] dryRun=${result.dryRun} no install state found at ${result.targetDir}.`);
    } else {
      console.log(
        `[uninstall] dryRun=${result.dryRun} removed=${result.removedCount} preserved=${result.preservedCount} alreadyRemoved=${result.alreadyRemovedCount}`
      );
      for (const action of result.actions) {
        if (action.action === 'preserve-modified') {
          console.log(`PRESERVED ${action.path}: ${action.reason}`);
        }
      }
    }
    return 0;
  }

  throw new Error(`Unknown command: ${command}`);
}

try {
  const exitCode = main(process.argv.slice(2));
  process.exit(exitCode);
} catch (error) {
  const message = error instanceof Error ? error.message : String(error);
  console.error(`Error: ${message}`);
  process.exit(1);
}
