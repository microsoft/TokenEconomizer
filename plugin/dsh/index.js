/**
 * TokenEconomizer for DeepSeek Harness (deepseek-ai/dsh).
 *
 * dsh's plugins are Cordis modules on its event bus. Its Claude Code hook bridge
 * (`@deepseek-ai/dsh-hooks-claude-code`, 0.0.1-rc.5) cannot serve here: it sends no
 * `SessionEnd`, no `prompt_id`, and as `transcript_path` at most dsh's Zstandard-compressed log
 * (often ''), and it logs a hook's `systemMessage` without showing it. So this plugin speaks
 * the protocol the Claude Code, Codex and Pi integrations use, on dsh's behalf: every event
 * below becomes one call of the shared dispatcher (`../scripts/te-hook --host dsh`, JSON in,
 * JSON out), and the answer is applied with dsh's own levers. All of the mechanism logic lives
 * in the dispatcher; this file only translates.
 *
 *   agent/created          -> SessionStart       the learned manual, registered as the agent's
 *                                                `tokeneconomizer` system-prompt section
 *   agent/pre-step, the first step of a person's prompt
 *                          -> UserPromptSubmit   opens a prompt-turn; context it returns enters
 *                                                that step as a plugin-sourced user message
 *   tools/post-execute     -> PostToolUse        the guard; a redirect is appended to the tool
 *                                                result the model reads next
 *   agent/status idle      -> Stop               closes the turn, with the path of the export
 *                                                and why the turn ended (`turn/end`)
 *   session/event          (no hook)             appends the parts of each committed event the
 *                                                fold reads to the session's JSONL export
 *   agent/disposed, or the process exiting
 *                          -> SessionEnd         hands the session to a detached fold
 *
 * Subagents (`header.origin === 'subagent'`, or a delegation depth) get no hooks: they are part
 * of the session that started them, whose export takes their usage.
 *
 * Plain JavaScript that imports no dsh package, so it needs no build step and is not bound to
 * the exact dsh version its packages' peer ranges would pin. Like the hooks on the other agents
 * it fails open: a dispatcher that is missing, slow or broken answers "no change". It does
 * nothing under TE_SIDECALL=1 (the plugin's own side calls) or TE_DISABLE=1.
 */
import { spawn, spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { appendFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'tokeneconomizer'
export const inject = []

const HERE = dirname(fileURLToPath(import.meta.url))
const SCRIPTS = join(HERE, '..', 'scripts')
const HOOK_TIMEOUT_MS = 60_000
const SECTION = 'tokeneconomizer'
// After dsh's own sections (the last, WEB_SURFACE, is 10100 in dsh-system-prompt's
// SECTION_ORDERS) and before the persona suffix (10200).
const SECTION_ORDER = 10_150

const truthy = (v) => ['1', 'true', 'yes', 'on'].includes(String(v ?? '').trim().toLowerCase())
const disabled = () => truthy(process.env.TE_SIDECALL) || truthy(process.env.TE_DISABLE)

/** `dsh --profile headless` (or `dsh headless`) runs one task, then the process ends. */
export const mode = (env = process.env, argv = process.argv) =>
  env.TE_DSH_MODE || (argv.includes('headless') ? 'headless' : 'interactive')

/** The program and arguments that run a launcher. The launchers are POSIX `sh`, which Windows
 * cannot start; there the bootstrap they run is started with Python itself (`TE_PYTHON`, else
 * `python`). */
export function launch(script, args, platform = process.platform) {
  if (platform !== 'win32') return [join(SCRIPTS, script), args]
  const kind = script === 'te-hook' ? 'hook' : 'cli'
  return [process.env.TE_PYTHON || 'python', [join(SCRIPTS, 'te_bootstrap.py'), kind, ...args]]
}

const childEnv = () => ({ ...process.env, PYTHONUTF8: '1', TE_DSH_MODE: mode() })

/** One dispatcher call; `{}` (no change) on any failure. */
function hook(payload) {
  if (disabled()) return Promise.resolve({})
  return new Promise((done) => {
    let out = ''
    let child
    try {
      const [program, argv] = launch('te-hook', ['--host', 'dsh'])
      child = spawn(program, argv, {
        windowsHide: true,
        env: childEnv(),
        stdio: ['pipe', 'pipe', 'ignore'],
      })
    } catch {
      done({})
      return
    }
    const timer = setTimeout(() => {
      child.kill('SIGKILL')
      done({})
    }, HOOK_TIMEOUT_MS)
    child.stdout.setEncoding('utf8')
    child.stdout.on('data', (d) => (out += d))
    child.on('error', () => {
      clearTimeout(timer)
      done({})
    })
    child.on('close', () => {
      clearTimeout(timer)
      try {
        done(JSON.parse(out.trim().split('\n').pop() || '{}') ?? {})
      } catch {
        done({})
      }
    })
    child.stdin.on('error', () => {})
    child.stdin.end(JSON.stringify(payload))
  })
}

/** The same call, blocking: for a process that is exiting and cannot wait on an event loop. */
function hookSync(payload) {
  if (disabled()) return
  try {
    const [program, argv] = launch('te-hook', ['--host', 'dsh'])
    spawnSync(program, argv, {
      windowsHide: true,
      env: childEnv(),
      input: JSON.stringify(payload),
      timeout: HOOK_TIMEOUT_MS,
      stdio: ['pipe', 'ignore', 'ignore'],
    })
  } catch {
    /* fail open */
  }
}

const stateRoot = () =>
  resolve(process.env.TOKENECONOMIZER_HOME || join(homedir(), '.tokeneconomizer'))

/** A delegated child, which belongs to the session that started it. */
export function isSubagent(agent) {
  const header = agent?.session?.header
  return header?.origin === 'subagent' || (header?.delegationDepth ?? 0) > 0
}

const textOf = (content) =>
  Array.isArray(content)
    ? content.filter((b) => b?.type === 'text').map((b) => b.text ?? '').join('\n')
    : typeof content === 'string' ? content : ''

/** Where a session's export lives; '' for an id that is not a plain file name. */
export function exportPath(id) {
  return /^[\w.-]+$/.test(String(id ?? '')) ? join(stateRoot(), 'dsh-sessions', `${id}.jsonl`)
    : ''
}

const textBlocks = (content) => (Array.isArray(content) ? content : [])
  .filter((b) => b?.type === 'text' && typeof b.text === 'string')
  .map((b) => ({ type: 'text', text: b.text }))

/** The usage of an attempt's stream: its last `usage` chunk, as dsh-headless reads it. */
export function streamUsage(stream) {
  if (!Array.isArray(stream)) return undefined
  for (let i = stream.length - 1; i >= 0; i--) {
    const r = stream[i]
    if (r?.type === 'chunk' && r.chunk?.type === 'usage' && r.chunk.usage) return r.chunk.usage
  }
  return undefined
}

const modelOf = (event) => event.type === 'request/context' ? event.data?.model
  : event.data?.header?.config?.model

/** The part of a committed session event the fold reads (`trace/dsh.py`), or null for one it
 * does not: a person's prompt; a reply's text and tool calls with the step's usage and model (no
 * timed `stream`, no reasoning); the usage of an attempt that committed no message (a retried
 * or failed request, billed all the same); the usage and model of a compaction's summarizing
 * request, as a `usage` record; a tool result; the model a request names. Only append-origin
 * messages count: a replacement (compaction) is a model-only copy of earlier ones. */
export function slimEvent(event) {
  const d = event?.data
  if (!d || typeof d !== 'object') return null
  const surface = event.surfaceOp === undefined || event.surfaceOp === 'append'
  switch (event.type) {
    case 'user/message':
      if (!surface || d.source?.kind !== 'user' || !textOf(d.content).trim()) return null
      return { type: event.type, data: { content: textBlocks(d.content),
                                         source: { kind: 'user' } } }
    case 'assistant/message': {
      const msg = d.message
      if (!surface || !msg) return null
      const content = (msg.content ?? []).flatMap((b) =>
        b?.type === 'text' && b.text ? [{ type: 'text', text: b.text }]
          : b?.type === 'tool-call' ? [{ type: 'tool-call', id: b.id, name: b.name,
                                         arguments: b.arguments }] : [])
      const model = msg.source?.model
      return { type: event.type, data: { usage: d.usage ?? streamUsage(d.stream),
        ...(model ? { model: String(model) } : {}), message: { id: msg.id, content } } }
    }
    case 'assistant/attempt': {
      const usage = streamUsage(d.stream)
      return usage ? { type: event.type, data: { usage } } : null
    }
    case 'compaction/summary':
      // A compaction summarizes the conversation so far with a model request of its own,
      // often the largest of a long session; dsh records its usage only here.
      return d.usage ? { type: 'usage', data: { usage: d.usage, compaction: true,
        ...(d.model ? { model: String(d.model) } : {}) } } : null
    case 'tool/result': {
      const msg = d.message
      if (!surface || !msg) return null
      return { type: event.type, data: { message: { toolCallId: msg.toolCallId,
        content: textBlocks(msg.content), isError: !!msg.isError } } }
    }
    case 'request/context':
    case 'request/header': {
      const model = modelOf(event)
      return model ? { type: 'request/context', data: { model: String(model) } } : null
    }
    default:
      return null
  }
}

/** Appends a session's records to its export, creating it with its header line. Synchronous,
 * so records committed while the process exits are still written. '' on failure. */
function appendExport(header, records) {
  try {
    const file = exportPath(header.id)
    if (!file) return ''
    const lines = records.map((r) => JSON.stringify(r, (_k, v) =>
      typeof v === 'bigint' ? Number(v) : v) + '\n')
    if (!existsSync(file)) {
      mkdirSync(dirname(file), { recursive: true, mode: 0o700 })
      lines.unshift(JSON.stringify({ header: { id: header.id, cwd: header.cwd ?? '' } }) + '\n')
    }
    if (lines.length) appendFileSync(file, lines.join(''), { mode: 0o600 })
    return file
  } catch {
    return ''
  }
}

/** How many prompts the plugin already wrote for a session (a resumed one keeps counting). */
export function exportedPrompts(id) {
  try {
    const file = exportPath(id)
    if (!file || !existsSync(file)) return 0
    return readFileSync(file, 'utf8').split('\n')
      .filter((ln) => ln.startsWith('{"type":"user/message"')).length
  } catch {
    return 0
  }
}

/** A user-role message the plugin adds; its `source.kind` keeps it apart from the person's. */
function pluginMessage(text) {
  return Object.freeze({
    id: randomUUID(),
    role: 'user',
    content: [{ type: 'text', text }],
    source: { kind: SECTION, form: 'snapshot', sections: [{ name: SECTION, text }] },
  })
}

const USAGE_RECORDS = ['assistant/message', 'assistant/attempt', 'usage']

/** What a subagent's event adds to the export of the session that started it: its usage, as a
 * `usage` record with the model that served it, or null. `model` is the subagent's own last
 * model, for a record that names none (an attempt): a subagent can run on another model than
 * the session that started it. */
export function subagentUsage(event, model = '') {
  const rec = slimEvent(event)
  if (!USAGE_RECORDS.includes(rec?.type) || !rec.data.usage) return null
  const m = rec.data.model || model
  return { type: 'usage', data: { usage: rec.data.usage, subagent: true,
                                  ...(rec.data.compaction ? { compaction: true } : {}),
                                  ...(m ? { model: m } : {}) } }
}

export function apply(ctx) {
  // Both are set when the process starts (a side call's nested dsh), so nothing is subscribed.
  if (disabled()) return
  const sessions = new Map()     // session id -> {agent, manual, prompts, turn, reason}
  const roots = new Map()        // subagent session id -> the top-level session that owns it
  const queues = new Map()       // session id -> the last dispatcher call queued for it

  // One session's calls run one at a time, in the order its events came, as an agent runs its
  // hooks: dsh does not await `agent/status` listeners, so a prompt can start while the last
  // turn's Stop is still in the dispatcher.
  const send = (sid, payload) => {
    const call = (queues.get(sid) ?? Promise.resolve()).then(() => hook(payload))
    queues.set(sid, call)
    return call
  }

  const base = (agent, transcript = '') => ({
    session_id: String(agent.session.header?.id ?? agent.session.id ?? ''),
    transcript_path: transcript,
    cwd: agent.session.header?.cwd || process.cwd(),
  })

  const notify = (text) => {
    if (typeof text !== 'string' || !text) return
    try {
      if (mode() === 'headless') console.error(text)
      else ctx.logger?.info?.(text)
    } catch {
      /* fail open */
    }
  }

  // Each event is recorded as dsh commits it, as its headless `--json` stream reads them.
  // Events restored with a resumed session are not published again; its export already holds
  // them. The last model written per session, so a model line is added only when it changes;
  // for a subagent, the model its usage records name when its own event does not.
  const models = new Map()
  ctx.on('session/event', (session, event) => {
    try {
      const header = session?.header
      if (!header) return
      const id = String(header.id ?? session.id ?? '')
      if (isSubagent({ session })) {
        // A child's usage is billed to the top-level session; a grandchild's parent is a child.
        const parent = String(header.parentSession ?? '')
        const root = roots.get(parent) ?? parent
        if (!root) return
        roots.set(id, root)
        const ctxRec = slimEvent(event)
        if (ctxRec?.type === 'request/context') {
          models.set(id, ctxRec.data.model)
          return
        }
        const rec = subagentUsage(event, models.get(id))
        if (rec) appendExport({ id: root, cwd: header.cwd }, [rec])
        return
      }
      if (event?.type === 'turn/end') {
        // Committed before the agent goes idle; `Stop` sends it.
        const st = sessions.get(id)
        if (st) st.reason = String(event.data?.reason?.kind ?? '')
        return
      }
      const rec = slimEvent(event)
      if (!rec) return
      if (rec.type === 'request/context') {
        if (models.get(id) === rec.data.model) return
        models.set(id, rec.data.model)
      }
      appendExport({ ...header, id }, [rec])
    } catch {
      /* fail open */
    }
  })

  /** The session's export, '' before anything was written to it. */
  const transcript = (sid) => {
    const file = exportPath(sid)
    return file && existsSync(file) ? file : ''
  }

  const start = async (agent, source) => {
    const sid = base(agent).session_id
    if (!sid || sessions.has(sid)) return
    // A resumed conversation keeps counting from the prompts already exported for it, so turn
    // keys stay unique.
    const prompts = exportedPrompts(sid)
    const st = { agent, manual: '', prompts, turn: '', reason: '' }
    sessions.set(sid, st)
    const out = await send(sid, { ...base(agent), hook_event_name: 'SessionStart', source })
    st.manual = out?.hookSpecificOutput?.additionalContext ?? ''
    notify(out?.systemMessage)
    if (!st.manual) return
    try {
      // Agent-scoped: the section unwinds with the agent. dsh reads it at every assembly and
      // sends nothing again while the text is unchanged.
      agent.ctx.inject(['systemPrompt'], (scope) => {
        scope.systemPrompt.section({
          name: SECTION,
          order: SECTION_ORDER,
          interpolate: false,
          text: () => st.manual,
        })
      })
    } catch {
      /* fail open */
    }
  }

  const end = async (sid, reason) => {
    const st = sessions.get(sid)
    if (!st || st.ending) return
    st.ending = true
    await send(sid, { ...base(st.agent, transcript(sid)), hook_event_name: 'SessionEnd',
                     reason })
    // Dropped only once handed over: a process that exits first sends it from `exit`.
    sessions.delete(sid)
    queues.delete(sid)
  }

  // Where the process ends without `agent/disposed` (a killed TUI, a headless run torn down),
  // the sessions still open are handed over, once, synchronously.
  process.once('exit', () => {
    for (const [sid, st] of sessions) {
      hookSync({
        ...base(st.agent, transcript(sid)),
        hook_event_name: 'SessionEnd',
        reason: 'exit',
      })
    }
    sessions.clear()
  })

  ctx.on('agent/created', async (payload) => {
    try {
      const agent = payload?.agent
      if (!agent?.session || isSubagent(agent)) return
      // A conversation the plugin already exported prompts for is a resumption, whatever
      // started it.
      const source = payload.source === 'startup' && exportedPrompts(base(agent).session_id) > 0
        ? 'resume' : payload.source || 'startup'
      await start(agent, source)
    } catch {
      /* fail open */
    }
  })

  ctx.on('agent/pre-step', async (payload, next) => {
    const decision = await next()
    try {
      if (decision?.kind === 'reject') return decision
      const agent = payload?.agent
      if (!agent?.session || payload.signal?.aborted || isSubagent(agent)) return decision
      const prompt = (payload.messages ?? [])
        .filter((m) => m?.source?.kind === 'user')
        .map((m) => textOf(m.content))
        .join('\n')
      if (payload.step !== 1 || !prompt.trim()) return decision
      const sid = base(agent).session_id
      if (!sessions.has(sid)) await start(agent, 'startup')
      const st = sessions.get(sid)
      if (!st) return decision
      st.prompts += 1
      st.turn = `${sid}:${st.prompts}`
      st.reason = ''
      const out = await send(sid, {
        ...base(agent),
        hook_event_name: 'UserPromptSubmit',
        prompt_id: st.turn,
        prompt,
      })
      notify(out?.systemMessage)
      const extra = out?.hookSpecificOutput?.additionalContext
      if (!extra) return decision
      return { ...decision, messages: [...(decision.messages ?? payload.messages ?? []),
        pluginMessage(extra)] }
    } catch {
      return decision
    }
  }, { prepend: true })

  ctx.on('tools/post-execute', async (exec, result, next) => {
    const decision = await next()
    try {
      const agent = exec?.agent
      if (decision?.kind !== 'accept' || decision.value !== undefined) return decision
      if (!agent?.session || isSubagent(agent)) return decision
      const sid = base(agent).session_id
      const st = sessions.get(sid)
      const content = decision.content ?? result?.content ?? []
      const value = result?.value && typeof result.value === 'object' ? result.value : {}
      const exit = typeof value.exitCode === 'number' ? value.exitCode : undefined
      const out = await send(sid, {
        ...base(agent),
        hook_event_name: 'PostToolUse',
        prompt_id: st?.turn ?? '',
        tool_name: exec.name,
        tool_use_id: exec.callId,
        tool_input: exec.arguments ?? {},
        tool_response: { content: textOf(content), isError: !!result?.isError, exit_code: exit },
      })
      notify(out?.systemMessage)
      const nudge = out?.hookSpecificOutput?.additionalContext
      // The redirect rides on the result the model reads next.
      if (!nudge) return decision
      return { ...decision, content: [...content, { type: 'text', text: nudge }] }
    } catch {
      return decision
    }
  }, { prepend: true })

  ctx.on('agent/status', async (payload) => {
    try {
      if (payload?.status !== 'idle') return
      const agent = payload.agent
      if (!agent?.session || isSubagent(agent)) return
      const sid = base(agent).session_id
      const st = sessions.get(sid)
      const turn = st?.turn
      if (!turn) return
      // The export is current at every turn's end and its path sent with `Stop`, so a session
      // whose process is killed is still folded later. dsh does not await this listener, so a
      // prompt can open the next turn while the hook runs; its key is left alone. A headless
      // run's session ends at `agent/disposed` or `exit`: a settled subagent can wake it for
      // more turns after this one.
      await send(sid, {
        ...base(agent, transcript(sid)),
        hook_event_name: 'Stop',
        prompt_id: turn,
        reason: st.reason,
        stop_hook_active: false,
      })
      if (st.turn === turn) st.turn = ''
    } catch {
      /* fail open */
    }
  })

  ctx.on('agent/disposed', async (payload) => {
    try {
      const agent = payload?.agent
      if (!agent?.session) return
      await end(base(agent).session_id, 'disposed')
    } catch {
      /* fail open */
    }
  })
}
