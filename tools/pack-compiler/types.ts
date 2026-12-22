export type HostTarget = 'claude' | 'codex';

export type PackProfile = 'core' | 'full';

export type ComponentKind = 'rule' | 'skill' | 'agent';

export type ExecutionBoundary = 'read-only' | 'workspace-write' | 'unrestricted-advisory';

export type ModelClass = 'FAST' | 'BALANCED' | 'DEEP';

export type ReasoningEffort = 'low' | 'medium' | 'high';

export type MergeMode = 'owned-file' | 'merge-block';

export interface PackWarning {
  code: string;
  severity: 'info' | 'warning';
  message: string;
  paths: string[];
}

export interface ComponentDescriptor {
  id: string;
  kind: ComponentKind;
  name: string;
  aliases: string[];
  sourcePath: string;
  sourceSha256: string;
  outputPaths: string[];
  requiredBoundary?: ExecutionBoundary;
  modelClass?: ModelClass;
  reasoningEffort?: ReasoningEffort;
  implicitInvocation?: boolean;
  alwaysApply?: boolean;
  paths?: string[];
  capabilities: string[];
  triggers: string[];
}

export interface GeneratedFileMeta {
  path: string;
  sha256: string;
  bytes: number;
  owner: string;
  mergeMode: MergeMode;
  componentIds: string[];
}

export interface HostCapabilities {
  liveHostDiscovery: 'unverified';
  tomlSandboxEnforcement?: 'inherited-from-parent';
  hooksIncluded: boolean;
  autoLoadedRootFile: string;
  pluginManifestPath: string;
}

export interface PackManifest {
  schemaVersion: 'code-forge.pack-manifest/v1';
  compilerVersion: string;
  packVersion: string;
  host: HostTarget;
  packProfile: PackProfile;
  sourceRootMode: 'relative';
  sourceDigest: string;
  componentCount: number;
  components: ComponentDescriptor[];
  files: GeneratedFileMeta[];
  warnings: PackWarning[];
  hostCapabilities: HostCapabilities;
  ownership: {
    ownerId: string;
    cachePathsIncluded: false;
    stateFile: string;
  };
}

export interface CompiledFile {
  path: string;
  content: string;
  sha256: string;
  bytes: number;
  mergeMode: MergeMode;
  componentIds: string[];
}

export interface CompileOptions {
  host: HostTarget;
  sourceDir: string;
  packProfile?: PackProfile;
  dryRun?: boolean;
  outDir?: string;
}

export interface CompileResult {
  host: HostTarget;
  packProfile: PackProfile;
  dryRun: boolean;
  outDir?: string;
  manifest: PackManifest;
  files: CompiledFile[];
  writtenPaths: string[];
}

export type InstallActionKind =
  | 'create'
  | 'update'
  | 'unchanged'
  | 'merge-append'
  | 'merge-update'
  | 'conflict';

export interface InstallAction {
  path: string;
  action: InstallActionKind;
  mergeMode: MergeMode;
  reason: string;
  previousSha256?: string;
  nextSha256?: string;
}

export interface TrackedFileState {
  path: string;
  host: HostTarget;
  mergeMode: MergeMode;
  sha256: string;
  markerStart?: string;
  markerEnd?: string;
  blockSha256?: string;
  createdFile: boolean;
}

export interface InstallState {
  schemaVersion: 'code-forge.install-state/v1';
  ownerId: string;
  hosts: Partial<Record<HostTarget, { packVersion: string; sourceDigest: string; packProfile: PackProfile }>>;
  files: TrackedFileState[];
}

export interface InstallOptions {
  host: HostTarget;
  sourceDir: string;
  targetDir: string;
  packProfile?: PackProfile;
  dryRun?: boolean;
}

export interface InstallResult {
  host: HostTarget;
  packProfile: PackProfile;
  targetDir: string;
  dryRun: boolean;
  actions: InstallAction[];
  conflicts: InstallAction[];
  appliedCount: number;
  unchangedCount: number;
  conflictCount: number;
  stateFile: string;
  manifest: PackManifest;
}

export type UninstallActionKind =
  | 'remove'
  | 'remove-merge-block'
  | 'preserve-modified'
  | 'already-removed';

export interface UninstallAction {
  path: string;
  host: HostTarget;
  action: UninstallActionKind;
  reason: string;
}

export interface UninstallOptions {
  targetDir: string;
  host?: HostTarget;
  dryRun?: boolean;
}

export interface UninstallResult {
  targetDir: string;
  dryRun: boolean;
  stateFound: boolean;
  actions: UninstallAction[];
  removedCount: number;
  preservedCount: number;
  alreadyRemovedCount: number;
}
