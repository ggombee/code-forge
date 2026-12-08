# code-forge

[한국어](README.md)

> Install it. Claude Code gets better.

A Claude Code plugin that ships specialized agents, slash skills, and stack modules.
A proven thinking model (GROUND→APPLY→VERIFY→ADAPT) keeps quality consistent across every task.
(Agent/skill counts: the disk is the source of truth — `ls agents/*.md | wc -l`, `ls skills/*/SKILL.md | wc -l`)

**Current status**: actively maintained on personal GitHub (marketplace release 4.10.0). Patch notes: [CHANGELOG.md](CHANGELOG.md)

---

## Installation

### Option 1: Marketplace (recommended)

```bash
# 1. Register the marketplace (once)
claude plugin marketplace add https://github.com/ggombee/forge-market.git

# 2. Install the plugin
claude plugin install code-forge
```

### Option 2: Local clone

```bash
git clone https://github.com/ggombee/code-forge.git
claude --plugin-dir /path/to/code-forge
```

Add an alias to avoid retyping every time:

```bash
alias claude-forge='claude --plugin-dir /path/to/code-forge'
```

### First run

There is no separate setup step. The environment check of your first task (`/start` etc.) handles it:

1. Test, lint and type-check commands come from the repository's instructions (`AGENTS.md`, `CLAUDE.md`) and `package.json` / build config.
2. Which checks count as required is proposed only when there is evidence, such as existing CI or test setup.
3. Only what the repository cannot answer is asked.
4. Per-app conventions (commands, conventions, no-go areas) go straight into that app folder's `AGENTS.md`. No generated docs.

---

## What it does

### `/start feature.md` — from a defect or feature to a PR

New defect fixes and features: path-by-path preparation → implementation → real-caller verification → commit → PR. If your user or repository instructions restrict commits, pushes or PRs, those local rules win. `--plan-only` stops after preparation.

```
/start feature.md              # prepare → implement → verify → commit → PR
/start feature.md --plan-only  # analysis and plan only
/start "change button color"   # free text works too
```

It judges complexity by uncertainty, shared contracts and risk, not by file count.
Follow-ups like completion-validation and bug-fixing aren't separate skills; they're absorbed into rules and hooks (replacement mapping: [docs/CATALOG.md](docs/CATALOG.md)).

### `/handoff` — cut a session, continue later

It records decisions, rationale and progress in one active checkpoint whenever a decision lands or a stage ends, and hands off from that record when the context is full or you ask. "Hand off" opens a new session when the tool supports it, confirms it started, then closes the old one; otherwise it copies the prompt. When every item is done it calls `/cleanup`.

### Other key skills

| Skill | What it does |
|-------|-------------|
| `/test` | Verify a prepared spec and run tests — routes to unit / E2E / setup automatically |
| `/e2e` | Screen-level E2E automation (Playwright + autonomous run loop) |
| `/debate` | Run a structured debate between models to decide direction |
| `/research` | Fact-based structured research |
| `/codex` | Pair programming with OpenAI Codex |
| `/voice` | Voice input setup (local Whisper, hands-free) |

Full catalog: [docs/REFERENCE.md](docs/REFERENCE.md)

### `bin/forge` — state surface (for external tools)

```bash
bin/forge status --json   # quality gate / routing / REFLECT state (the only sanctioned read surface)
bin/forge whet --draft    # recurring quality issues (3+ times) → personal-convention draft candidates (human adopts)
bin/forge doctor          # self-diagnosis of injection circuit / version match / stuck-red (report-only)
```

[forge-glow](https://github.com/ggombee/forge-glow) (the HUD) consumes this surface to show the quality gate and effort recommendation on the status line.

---

## Agents

Agents with write access and agents without are strictly separated.

| Permission | Agents | Capabilities |
|-----------|--------|-------------|
| **Read-only** | analyst, architect, refactor-advisor, vision | Analysis, architecture, review — no code changes |
| **Bash-only** | scout, code-reviewer, git-operator, researcher | Exploration, review, git, research — no file edits |
| **Edit-only** | lint-fixer, build-fixer | Modify existing files — cannot create new files |
| **Full access** | implementor, deep-executor, assayer, codex | Anything |

Simple exploration goes to haiku (fast), complex implementation to sonnet, architecture analysis to opus.
Routing policy (tier pin = cost control): [references/routing-policy.md](references/routing-policy.md)

---

## Smith — the agent that builds agents (Claude Code only)

Agents are defined by splitting STATE (what the agent knows) and ACT (what the agent does), then compiled at build time.

Project agents embed the thinking model (Blueprint) inline, so core rules work even without the plugin.

```
/code-forge:smith-create-agent    # analyze project → generate a custom agent (call it when you need it)
/code-forge:smith-build           # manual build
```

---

## Stack modules

Stack modules live in `modules/` and are read only when a task needs them. To pin modules for a project, list their paths in the app's `AGENTS.md`.

| Category | Options |
|---------|---------|
| Framework | Next.js Pages Router, App Router, React SPA |
| Design System | MUI, Ant Design |
| State | Jotai+TanStack, Zustand+TanStack, Redux RTK |
| Styling | Emotion, Tailwind, Styled Components |
| Testing | Jest, Vitest |

---

## Sister tools (the 5-family)

code-forge is complete on its own, but composes with sister tools over shared contracts.
The contract + wiring status (🟢 wired / 📐 designed) is canonically tracked in [docs/contracts/INTEGRATION.md](docs/contracts/INTEGRATION.md).

| Tool | Role | Status |
|---|---|---|
| [forge-glow](https://github.com/ggombee/forge-glow) | Real-time HUD (status line) | 🟢 wired — consumes `bin/forge status --json` |
| flow-toolkit | Model-agnostic workflow CLI | 📐 dormant — every call is a graceful skip when absent |
| forge-hearth | Multi-project dashboard | 📐 dormant |
| coding-practice | Personal-convention source (`.candidate/profile.md`) | 🟢 consumed by the candidate-profile rule |

---

## The Forge metaphor

code-forge uses a blacksmith metaphor — a cognitive apprenticeship model where each component has a clear role:

| Name | Role |
|------|------|
| **Forge** | The platform itself |
| **Smith** | Builds and compiles agents (STATE + ACT) |
| **Anvil** | User-facing interface (CLI, skills, commands) |
| **Whetstone** | Sharpens coding skills (separate repo: coding-practice) |
| **Assayer** | Test generation and validation |
| **Bellows** | Usage logging and statistics |
| **Blueprint** | Thinking model and rules |

---

## MCP integrations

The plugin works standalone. These add more:

| MCP | Effect |
|-----|--------|
| Figma | Auto-analyze design specs in `/start` |
| Codex | Pair programming with another model |

Not installed? It just doesn't activate. No errors.

---

## License

MIT
