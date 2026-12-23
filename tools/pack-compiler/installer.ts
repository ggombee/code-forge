import { existsSync, mkdirSync, readdirSync, readFileSync, rmdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve } from 'node:path';
import {
  assertSafeRelativePath,
  compilePack,
  INSTALL_STATE_REL_PATH,
  normalizeLineEndings,
  OWNER_ID,
  sha256Hex,
} from './compiler';
import type {
  HostTarget,
  InstallAction,
  InstallOptions,
  InstallResult,
  InstallState,
  TrackedFileState,
  UninstallAction,
  UninstallOptions,
  UninstallResult,
} from './types';

export function getMergeMarkers(host: HostTarget): { start: string; end: string } {
  return {
    start: `<!-- BEGIN code-forge-pack:${host} -->`,
    end: `<!-- END code-forge-pack:${host} -->`,
  };
}

function wrapWithMarkers(host: HostTarget, innerContent: string): string {
  const { start, end } = getMergeMarkers(host);
  return `${start}\n${normalizeLineEndings(innerContent).trimEnd()}\n${end}`;
}

interface MarkerScan {
  status: 'none' | 'valid' | 'malformed';
  startIdx: number;
  endIdx: number;
  endAfterIdx: number;
  innerContent: string;
}

function scanMergeBlock(fileContent: string, startMarker: string, endMarker: string): MarkerScan {
  const startIdx = fileContent.indexOf(startMarker);
  const endIdx = fileContent.indexOf(endMarker);

  if (startIdx === -1 && endIdx === -1) {
    return { status: 'none', startIdx: -1, endIdx: -1, endAfterIdx: -1, innerContent: '' };
  }
  if (startIdx === -1 || endIdx === -1 || endIdx < startIdx) {
    return { status: 'malformed', startIdx, endIdx, endAfterIdx: -1, innerContent: '' };
  }
  const secondStart = fileContent.indexOf(startMarker, startIdx + startMarker.length);
  const secondEnd = fileContent.indexOf(endMarker, endIdx + endMarker.length);
  if (secondStart !== -1 || secondEnd !== -1) {
    return { status: 'malformed', startIdx, endIdx, endAfterIdx: -1, innerContent: '' };
  }

  const innerStart = startIdx + startMarker.length;
  const innerRaw = fileContent.slice(innerStart, endIdx).replace(/^\n/, '').replace(/\n$/, '');
  return {
    status: 'valid',
    startIdx,
    endIdx,
    endAfterIdx: endIdx + endMarker.length,
    innerContent: innerRaw,
  };
}

function resolveContainedPath(rootDir: string, relPath: string): string {
  const safeRel = assertSafeRelativePath(relPath);
  const root = resolve(rootDir);
  const target = resolve(root, safeRel);
  const rel = relative(root, target);
  if (rel.startsWith('..') || isAbsolute(rel)) {
    throw new Error(`Target path escapes root directory: ${relPath}`);
  }
  return target;
}

function readInstallState(targetDir: string): InstallState | null {
  const statePath = resolveContainedPath(targetDir, INSTALL_STATE_REL_PATH);
  if (!existsSync(statePath)) {
    return null;
  }
  const parsed = JSON.parse(readFileSync(statePath, 'utf8')) as InstallState;
  if (parsed.schemaVersion !== 'code-forge.install-state/v1' || !Array.isArray(parsed.files)) {
    throw new Error(`Invalid install state file: ${INSTALL_STATE_REL_PATH}`);
  }
  return parsed;
}

function writeInstallState(targetDir: string, state: InstallState): void {
  const statePath = resolveContainedPath(targetDir, INSTALL_STATE_REL_PATH);
  mkdirSync(dirname(statePath), { recursive: true });
  const sortedState: InstallState = {
    ...state,
    files: [...state.files].sort((a, b) => {
      const pathCmp = a.path.localeCompare(b.path);
      return pathCmp !== 0 ? pathCmp : a.host.localeCompare(b.host);
    }),
  };
  writeFileSync(statePath, `${JSON.stringify(sortedState, null, 2)}\n`, 'utf8');
}

function pruneEmptyParents(filePath: string, stopAtRoot: string): void {
  const root = resolve(stopAtRoot);
  let current = dirname(resolve(filePath));
  while (current !== root) {
    const rel = relative(root, current);
    if (!rel || rel.startsWith('..') || isAbsolute(rel)) {
      break;
    }
    if (!existsSync(current)) {
      current = dirname(current);
      continue;
    }
    const entries = readdirSync(current);
    if (entries.length > 0) {
      break;
    }
    rmdirSync(current);
    current = dirname(current);
  }
}

export function installPack(options: InstallOptions): InstallResult {
  const targetDir = resolve(options.targetDir);
  const dryRun = options.dryRun ?? false;
  const compiled = compilePack({
    host: options.host,
    sourceDir: options.sourceDir,
    packProfile: options.packProfile,
    dryRun: true,
  });

  const existingState = readInstallState(targetDir);
  const nextState: InstallState = existingState
    ? {
        schemaVersion: 'code-forge.install-state/v1',
        ownerId: OWNER_ID,
        hosts: { ...existingState.hosts },
        files: [...existingState.files],
      }
    : {
        schemaVersion: 'code-forge.install-state/v1',
        ownerId: OWNER_ID,
        hosts: {},
        files: [],
      };

  const trackedByPathAndHost = new Map<string, TrackedFileState>();
  const trackedByPathAnyHost = new Map<string, TrackedFileState[]>();
  for (const entry of nextState.files) {
    trackedByPathAndHost.set(`${entry.host}:${entry.path}`, entry);
    const list = trackedByPathAnyHost.get(entry.path) ?? [];
    list.push(entry);
    trackedByPathAnyHost.set(entry.path, list);
  }

  const actions: InstallAction[] = [];
  const conflicts: InstallAction[] = [];
  const writes: Array<{ fullPath: string; content: string; stateEntry: TrackedFileState }> = [];

  for (const file of compiled.files) {
    const destPath = resolveContainedPath(targetDir, file.path);
    const exists = existsSync(destPath);
    const trackedSameHost = trackedByPathAndHost.get(`${options.host}:${file.path}`);
    const trackedOtherHost = (trackedByPathAnyHost.get(file.path) ?? []).find(
      (entry) => entry.host !== options.host
    );

    if (file.mergeMode === 'merge-block') {
      const { start, end } = getMergeMarkers(options.host);
      const innerNormalized = normalizeLineEndings(file.content).trimEnd();
      const blockSha = sha256Hex(Buffer.from(innerNormalized, 'utf8'));
      const wrapped = wrapWithMarkers(options.host, innerNormalized);

      if (!exists) {
        const finalContent = `${wrapped}\n`;
        const finalSha = sha256Hex(Buffer.from(finalContent, 'utf8'));
        actions.push({
          path: file.path,
          action: 'create',
          mergeMode: 'merge-block',
          reason: 'new host root instruction file with merge markers',
          nextSha256: finalSha,
        });
        writes.push({
          fullPath: destPath,
          content: finalContent,
          stateEntry: {
            path: file.path,
            host: options.host,
            mergeMode: 'merge-block',
            sha256: finalSha,
            markerStart: start,
            markerEnd: end,
            blockSha256: blockSha,
            createdFile: true,
          },
        });
        continue;
      }

      const existingRaw = normalizeLineEndings(readFileSync(destPath, 'utf8'));
      const existingSha = sha256Hex(Buffer.from(existingRaw, 'utf8'));
      const scan = scanMergeBlock(existingRaw, start, end);

      if (scan.status === 'malformed') {
        const conflict: InstallAction = {
          path: file.path,
          action: 'conflict',
          mergeMode: 'merge-block',
          reason: 'malformed merge markers detected; existing user file preserved untouched',
          previousSha256: existingSha,
          nextSha256: blockSha,
        };
        actions.push(conflict);
        conflicts.push(conflict);
        continue;
      }

      if (scan.status === 'valid') {
        const currentBlockSha = sha256Hex(Buffer.from(scan.innerContent, 'utf8'));
        if (currentBlockSha === blockSha) {
          actions.push({
            path: file.path,
            action: 'unchanged',
            mergeMode: 'merge-block',
            reason: 'managed merge block already up to date',
            previousSha256: currentBlockSha,
            nextSha256: blockSha,
          });
          continue;
        }
        if (trackedSameHost?.blockSha256 && currentBlockSha !== trackedSameHost.blockSha256) {
          const conflict: InstallAction = {
            path: file.path,
            action: 'conflict',
            mergeMode: 'merge-block',
            reason: 'managed merge block was edited by user; preserved untouched',
            previousSha256: currentBlockSha,
            nextSha256: blockSha,
          };
          actions.push(conflict);
          conflicts.push(conflict);
          continue;
        }

        const updatedContent = `${existingRaw.slice(0, scan.startIdx)}${wrapped}${existingRaw.slice(scan.endAfterIdx)}`;
        const finalSha = sha256Hex(Buffer.from(updatedContent, 'utf8'));
        actions.push({
          path: file.path,
          action: 'merge-update',
          mergeMode: 'merge-block',
          reason: 'updated managed merge block while preserving surrounding user content',
          previousSha256: currentBlockSha,
          nextSha256: blockSha,
        });
        writes.push({
          fullPath: destPath,
          content: updatedContent,
          stateEntry: {
            path: file.path,
            host: options.host,
            mergeMode: 'merge-block',
            sha256: finalSha,
            markerStart: start,
            markerEnd: end,
            blockSha256: blockSha,
            createdFile: trackedSameHost?.createdFile ?? false,
          },
        });
        continue;
      }

      const separator = existingRaw.length === 0 ? '' : existingRaw.endsWith('\n\n') ? '' : existingRaw.endsWith('\n') ? '\n' : '\n\n';
      const appended = `${existingRaw}${separator}${wrapped}\n`;
      const finalSha = sha256Hex(Buffer.from(appended, 'utf8'));
      actions.push({
        path: file.path,
        action: 'merge-append',
        mergeMode: 'merge-block',
        reason: 'appended managed merge block to existing user file without overwriting',
        previousSha256: existingSha,
        nextSha256: blockSha,
      });
      writes.push({
        fullPath: destPath,
        content: appended,
        stateEntry: {
          path: file.path,
          host: options.host,
          mergeMode: 'merge-block',
          sha256: finalSha,
          markerStart: start,
          markerEnd: end,
          blockSha256: blockSha,
          createdFile: false,
        },
      });
      continue;
    }

    // owned-file
    if (!exists) {
      actions.push({
        path: file.path,
        action: 'create',
        mergeMode: 'owned-file',
        reason: 'new compiler-owned file',
        nextSha256: file.sha256,
      });
      writes.push({
        fullPath: destPath,
        content: file.content,
        stateEntry: {
          path: file.path,
          host: options.host,
          mergeMode: 'owned-file',
          sha256: file.sha256,
          createdFile: true,
        },
      });
      continue;
    }

    const existingBytes = readFileSync(destPath);
    const existingSha = sha256Hex(existingBytes);

    if (trackedOtherHost && !trackedSameHost) {
      const conflict: InstallAction = {
        path: file.path,
        action: 'conflict',
        mergeMode: 'owned-file',
        reason: `file is already owned by host=${trackedOtherHost.host}; preserved untouched`,
        previousSha256: existingSha,
        nextSha256: file.sha256,
      };
      actions.push(conflict);
      conflicts.push(conflict);
      continue;
    }

    if (!trackedSameHost) {
      const conflict: InstallAction = {
        path: file.path,
        action: 'conflict',
        mergeMode: 'owned-file',
        reason: 'existing untracked user file detected; preserved untouched',
        previousSha256: existingSha,
        nextSha256: file.sha256,
      };
      actions.push(conflict);
      conflicts.push(conflict);
      continue;
    }

    if (existingSha === file.sha256 && trackedSameHost.sha256 === file.sha256) {
      actions.push({
        path: file.path,
        action: 'unchanged',
        mergeMode: 'owned-file',
        reason: 'compiler-owned file already up to date',
        previousSha256: existingSha,
        nextSha256: file.sha256,
      });
      continue;
    }

    if (existingSha !== trackedSameHost.sha256) {
      const conflict: InstallAction = {
        path: file.path,
        action: 'conflict',
        mergeMode: 'owned-file',
        reason: 'compiler-owned file was modified by user; preserved untouched',
        previousSha256: existingSha,
        nextSha256: file.sha256,
      };
      actions.push(conflict);
      conflicts.push(conflict);
      continue;
    }

    actions.push({
      path: file.path,
      action: 'update',
      mergeMode: 'owned-file',
      reason: 'updated unchanged compiler-owned file',
      previousSha256: existingSha,
      nextSha256: file.sha256,
    });
    writes.push({
      fullPath: destPath,
      content: file.content,
      stateEntry: {
        path: file.path,
        host: options.host,
        mergeMode: 'owned-file',
        sha256: file.sha256,
        createdFile: trackedSameHost.createdFile,
      },
    });
  }

  if (!dryRun) {
    for (const write of writes) {
      mkdirSync(dirname(write.fullPath), { recursive: true });
      writeFileSync(write.fullPath, write.content, 'utf8');
      const idx = nextState.files.findIndex(
        (entry) => entry.host === write.stateEntry.host && entry.path === write.stateEntry.path
      );
      if (idx >= 0) {
        nextState.files[idx] = write.stateEntry;
      } else {
        nextState.files.push(write.stateEntry);
      }
    }

    if (writes.length > 0 || !existingState) {
      nextState.hosts[options.host] = {
        packVersion: compiled.manifest.packVersion,
        sourceDigest: compiled.manifest.sourceDigest,
        packProfile: compiled.manifest.packProfile,
      };
      writeInstallState(targetDir, nextState);
    }
  }

  actions.sort((a, b) => a.path.localeCompare(b.path));
  conflicts.sort((a, b) => a.path.localeCompare(b.path));

  const appliedCount = actions.filter(
    (a) => a.action === 'create' || a.action === 'update' || a.action === 'merge-append' || a.action === 'merge-update'
  ).length;
  const unchangedCount = actions.filter((a) => a.action === 'unchanged').length;

  return {
    host: options.host,
    packProfile: compiled.packProfile,
    targetDir,
    dryRun,
    actions,
    conflicts,
    appliedCount,
    unchangedCount,
    conflictCount: conflicts.length,
    stateFile: INSTALL_STATE_REL_PATH,
    manifest: compiled.manifest,
  };
}

function stripMergeBlock(existingRaw: string, startIdx: number, endAfterIdx: number): string {
  let before = existingRaw.slice(0, startIdx);
  let after = existingRaw.slice(endAfterIdx);

  if (after.startsWith('\n')) {
    after = after.slice(1);
  }
  if (after === '' && before.endsWith('\n\n')) {
    before = before.slice(0, -1);
  } else if (after === '' && before.endsWith('\n') && before.length > 1) {
    // Keep original single trailing newline on preceding user content.
  }

  return `${before}${after}`;
}

export function uninstallPack(options: UninstallOptions): UninstallResult {
  const targetDir = resolve(options.targetDir);
  const dryRun = options.dryRun ?? false;
  const state = readInstallState(targetDir);

  if (!state) {
    return {
      targetDir,
      dryRun,
      stateFound: false,
      actions: [],
      removedCount: 0,
      preservedCount: 0,
      alreadyRemovedCount: 0,
    };
  }

  const actions: UninstallAction[] = [];
  const remainingFiles: TrackedFileState[] = [];
  const removedHosts = new Set<HostTarget>();

  for (const entry of state.files) {
    if (options.host && entry.host !== options.host) {
      remainingFiles.push(entry);
      continue;
    }

    const fullPath = resolveContainedPath(targetDir, entry.path);
    if (!existsSync(fullPath)) {
      actions.push({
        path: entry.path,
        host: entry.host,
        action: 'already-removed',
        reason: 'tracked file was already absent on disk',
      });
      removedHosts.add(entry.host);
      continue;
    }

    if (entry.mergeMode === 'merge-block' && entry.markerStart && entry.markerEnd && entry.blockSha256) {
      const existingRaw = normalizeLineEndings(readFileSync(fullPath, 'utf8'));
      const scan = scanMergeBlock(existingRaw, entry.markerStart, entry.markerEnd);
      if (scan.status !== 'valid') {
        actions.push({
          path: entry.path,
          host: entry.host,
          action: 'preserve-modified',
          reason: 'merge markers missing or malformed; user file preserved',
        });
        remainingFiles.push(entry);
        continue;
      }

      const currentBlockSha = sha256Hex(Buffer.from(scan.innerContent, 'utf8'));
      if (currentBlockSha !== entry.blockSha256) {
        actions.push({
          path: entry.path,
          host: entry.host,
          action: 'preserve-modified',
          reason: 'managed merge block was modified by user; preserved',
        });
        remainingFiles.push(entry);
        continue;
      }

      const stripped = stripMergeBlock(existingRaw, scan.startIdx, scan.endAfterIdx);
      actions.push({
        path: entry.path,
        host: entry.host,
        action: 'remove-merge-block',
        reason:
          entry.createdFile && stripped.trim() === ''
            ? 'removed compiler-created root file containing only managed block'
            : 'removed managed merge block while preserving user content',
      });

      if (!dryRun) {
        if (entry.createdFile && stripped.trim() === '') {
          rmSync(fullPath);
          pruneEmptyParents(fullPath, targetDir);
        } else {
          writeFileSync(fullPath, stripped, 'utf8');
        }
      }
      removedHosts.add(entry.host);
      continue;
    }

    // owned-file
    const currentSha = sha256Hex(readFileSync(fullPath));
    if (currentSha !== entry.sha256) {
      actions.push({
        path: entry.path,
        host: entry.host,
        action: 'preserve-modified',
        reason: 'compiler-owned file was modified by user; preserved',
      });
      remainingFiles.push(entry);
      continue;
    }

    actions.push({
      path: entry.path,
      host: entry.host,
      action: 'remove',
      reason: 'removed unchanged compiler-owned file',
    });

    if (!dryRun) {
      rmSync(fullPath);
      pruneEmptyParents(fullPath, targetDir);
    }
    removedHosts.add(entry.host);
  }

  if (!dryRun) {
    const statePath = resolveContainedPath(targetDir, INSTALL_STATE_REL_PATH);
    if (remainingFiles.length === 0) {
      if (existsSync(statePath)) {
        rmSync(statePath);
        pruneEmptyParents(statePath, targetDir);
      }
    } else {
      const nextHosts = { ...state.hosts };
      for (const h of removedHosts) {
        if (!remainingFiles.some((f) => f.host === h)) {
          delete nextHosts[h];
        }
      }
      writeInstallState(targetDir, {
        ...state,
        hosts: nextHosts,
        files: remainingFiles,
      });
    }
  }

  actions.sort((a, b) => a.path.localeCompare(b.path));

  return {
    targetDir,
    dryRun,
    stateFound: true,
    actions,
    removedCount: actions.filter((a) => a.action === 'remove' || a.action === 'remove-merge-block').length,
    preservedCount: actions.filter((a) => a.action === 'preserve-modified').length,
    alreadyRemovedCount: actions.filter((a) => a.action === 'already-removed').length,
  };
}
