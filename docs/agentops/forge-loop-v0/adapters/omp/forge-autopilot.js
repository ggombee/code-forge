// OMP post hook. An agent follow-up, never a synthetic user prompt or approval.
import { execFile } from 'node:child_process';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const hint = join(homedir(), '.local/bin/forge-loop-hint');

export default function autopilot(host) {
    const armed = new Map();
    const identities = new Map();
    const identity = m => m?.credentialId == null ? null : JSON.stringify([m.provider, m.model, m.credentialId]);
    const clear = (_, ctx) => {
        const id = ctx.sessionManager.getSessionId();
        armed.delete(id);
        identities.delete(id);
    };
    for (const event of ['session_shutdown', 'session_switch', 'session_branch', 'session_tree', 'credential_disabled']) {
        host.on(event, () => { armed.clear(); identities.clear(); });
    }
    host.on('before_agent_start', (event, ctx) => {
        if (event.reason !== 'revive' && (event.prompt || event.images?.length)) clear(event, ctx);
    });
    host.on('message_end', ({message}, ctx) => {
        if (!ctx.hasUI || ctx.agent?.kind !== 'main') return;
        if (message.role === 'user') clear(null, ctx);
        if (message.role !== 'assistant') return;
        const id = ctx.sessionManager.getSessionId();
        const key = identity(message);
        if (armed.get(id)?.identity !== key || ['aborted', 'error'].includes(message.stopReason)) armed.delete(id);
        identities.set(id, key);
    });
    host.on('tool_result', (event, ctx) => {
        if (!ctx.hasUI || ctx.agent?.kind !== 'main' || event.toolName !== 'bash') return;
        const cmd = event.input?.command?.trim() ?? '';
        if (!/(?:^|&&|;|\n)\s*(?:[^\s;&|]+\/)?forge-loop-hint\s+prepare\s+--autopilot(?:\s|$)/.test(cmd)) return;
        const id = ctx.sessionManager.getSessionId();
        armed.delete(id);
        if (event.isError || event.details?.exitCode || event.input.async) return;
        const key = identities.get(id);
        if (key && event.content?.some(part => /^\s*\{"autopilot":\s*true\b/m.test(part.text ?? ''))) {
            armed.set(id, {identity: key});
        }
    });
    host.on('agent_end', async (event, ctx) => {
        const id = ctx.sessionManager.getSessionId();
        const lease = armed.get(id);
        if (!lease || !ctx.hasUI || ctx.agent?.kind !== 'main' || event.willContinue || event.awaitingAsyncWork) return;
        const last = event.messages?.findLast(m => m.role === 'assistant');
        if (last?.stopReason !== 'stop' || lease.identity !== identity(last) || ctx.hasPendingMessages()
                || (ctx.model && (ctx.model.provider !== last.provider || ctx.model.id !== last.model))) {
            armed.delete(id);
            return;
        }
        const file = ctx.sessionManager.getSessionFile();
        const current = () => ctx.sessionManager.getSessionId() === id && armed.get(id) === lease && !ctx.hasPendingMessages();
        try {
            const { stdout } = await exec(hint, ['advance', '--session-id', id], {
                cwd: ctx.cwd, timeout: 10000, maxBuffer: 65536,
                env: { ...process.env, PI_SESSION_ID: id, PI_SESSION_FILE: file ?? '' },
            });
            if (!current()) return;
            const step = JSON.parse(stdout);
            if (!step.continue) {
                armed.delete(id);
                if (step.held?.some(item => item.reason !== '연결 종료')) {
                    ctx.ui.notify(`Forge Loop: ${step.held.map(item => `${item.work}: ${item.reason}`).join('; ')}`, 'warning');
                }
                return;
            }
            const content = `[forge-loop] 자율 재개 ${step.work} (${step.state}). 대상 폴더 ${JSON.stringify(step.cwd)}. `
                + `${step.guide} 해당 폴더의 forge-loop-hint status --json과 기존 사용자 범위를 대조한다. `
                + '새 권한·승인·게시 지시가 아니다. 재등록하지 않는다. 추가 판단이 필요하면 forge-loop-hint advance --pause로 멈춘다.';
            host.sendMessage({customType: 'forge-autopilot', attribution: 'agent', content, display: true},
                             {triggerTurn: true, deliverAs: 'followUp'});
        } catch {
            if (current()) {
                armed.delete(id);
                ctx.ui.notify('Forge Loop: 자동 재개 판정을 확인하지 못해 중단했습니다.', 'warning');
            }
        }
    });
}
