// 对话详情：统一详情头（返回 / 类型「对话」/ 实时流状态 / 标题 / 元信息）+ 历史回看 + 实时流 + 计划卡 + 审批卡 + 任务清单 + 产物预览。
// 数据源全是控制面现成的接口：历史（详情尾窗 / 更早分页 / 归档回源）、审批、计划、产物；
// 实时流只补「活跃轮的尾窗 + 之后的事件」——轮次一落库，它的实时行就让位给历史。
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import {
  ApiError,
  get,
  post,
  subscribe,
  upload,
  type Approval,
  type Artifact,
  type EventHandler,
  type Msg,
  type Plan,
  type SessionDetail,
  type Todo,
  type TurnInfo,
} from './api'
import { ArtifactList, PreviewPane, TodoList, type Preview } from './preview'
import { DetailHead } from './ui'

const ACTIVE = new Set(['running', 'queued'])
const TERMINAL_LABEL: Record<string, string> = { error: '出错', stopped: '已停止', interrupted: '被中断' }
const ACTION_LABEL: Record<string, string> = {
  mail_send: '发邮件',
  account_write: '写凭证',
  account_delete: '删凭证',
  sms_send: '发短信',
  wechat_send: '发微信',
  pay: '支付',
  browser_export: '导出登录态',
  egress: '临时放行外联',
  bash_allow: '放行 Bash 命令规则',
}

type LineKind = 'text' | 'tool' | 'result' | 'done' | 'info' | 'me' | 'steer'

interface Line {
  key: string
  kind: LineKind
  text: string
  /** 归属轮次：这一轮落库后，它的实时行让位给历史 */
  turn?: number
  /** 工具调用 id：结果回填到同一条 */
  id?: string
  result?: string
  isError?: boolean
}

interface Snapshot {
  messages: Msg[]
  messages_earlier?: number
  messages_folded?: number
  turns: TurnInfo[]
  artifacts?: Artifact[]
}

const enc = encodeURIComponent
const errText = (e: unknown) => (e instanceof ApiError ? e.message : String(e))

function parseBlocks(json: string | null | undefined): Record<string, unknown>[] {
  if (!json) return []
  try {
    const raw: unknown = JSON.parse(json)
    return Array.isArray(raw) ? (raw.filter((b) => b && typeof b === 'object') as Record<string, unknown>[]) : []
  } catch {
    return []
  }
}

function safeJson(v: unknown): string {
  try {
    return JSON.stringify(v ?? '')
  } catch {
    return ''
  }
}

function who(b: Record<string, unknown>): string {
  const n = b.agent_name ?? (b.agent_n != null ? `子${String(b.agent_n)}` : null)
  return n ? `[${String(n)}] ` : ''
}

function blockLine(b: Record<string, unknown>): Line | null {
  const t = b.type
  if (t === 'text') {
    const s = String(b.text ?? '')
    return s.trim() ? { key: '', kind: 'text', text: who(b) + s } : null
  }
  if (t === 'thinking') {
    const s = String(b.text ?? '')
    return s.trim() ? { key: '', kind: 'info', text: `${who(b)}思考：${s}` } : null
  }
  if (t === 'steer') return { key: '', kind: 'steer', text: `插话：${String(b.text ?? '')}` }
  if (t === 'tool') {
    const shown = String(b.brief ?? '') || safeJson(b.input).slice(0, 220)
    return {
      key: '',
      kind: 'tool',
      text: `⚙ ${String(b.name ?? '?')} ${shown}`,
      result: b.result == null ? undefined : String(b.result).slice(0, 600),
      isError: Boolean(b.is_error),
    }
  }
  return null // todos 在侧栏单独呈现；附件块不在文字流里
}

function msgLines(m: Msg): Line[] {
  const base = `m${m.id}`
  if (m.role === 'user') return m.content.trim() ? [{ key: base, kind: 'me', text: m.content }] : []
  const out = parseBlocks(m.blocks_json)
    .map((b) => blockLine(b))
    .filter((l): l is Line => l !== null)
    .map((l, i) => ({ ...l, key: `${base}-${i}` }))
  // 旧格式没有 text 块：整段 content 就是正文
  if (out.length === 0 && m.content.trim()) out.push({ key: base, kind: 'text', text: m.content })
  return out
}

function todosOf(m: Msg): Todo[] | null {
  if (m.role !== 'assistant') return null
  const blocks = parseBlocks(m.blocks_json)
  for (let i = blocks.length - 1; i >= 0; i--) {
    const b = blocks[i]
    if (b.type === 'todos') return Array.isArray(b.todos) ? (b.todos as Todo[]) : null
  }
  return null
}

function usageOf(t: TurnInfo): { input: number; output: number } {
  try {
    const u = JSON.parse(t.usage_json ?? '{}') as Record<string, unknown>
    return { input: Number(u.input_tokens ?? 0), output: Number(u.output_tokens ?? 0) }
  } catch {
    return { input: 0, output: 0 }
  }
}

function k(n: number): string {
  return n >= 1000 ? `${Math.round(n / 1000)}k` : String(n)
}

/** 一轮的状态行：跟在该轮最后一条消息后面。进行中的不写（头部徽标与实时流已经说明）。 */
function turnFooter(t: TurnInfo, answered: boolean): Line | null {
  if (ACTIVE.has(t.status)) return null
  if (t.status === 'done') {
    if (!answered) return null
    const u = usageOf(t)
    const dur = t.duration_s != null ? `${Math.round(t.duration_s)}s` : '?'
    return { key: `f${t.id}`, kind: 'done', text: `完成 · ${dur} · tokens 入 ${k(u.input)} / 出 ${k(u.output)}` }
  }
  const why = t.error ? `：${String(t.error).slice(0, 300)}` : ''
  return { key: `f${t.id}`, kind: 'done', text: `✗ 本轮${TERMINAL_LABEL[t.status] ?? t.status}${why}` }
}

function LineView({ l }: { l: Line }): ReactNode {
  if (l.kind === 'tool') {
    // 工具调用：一行摘要 + 可展开的结果（报错默认展开）
    return (
      <details className={`line tool ${l.isError ? 'bad' : ''}`} open={l.isError || undefined}>
        <summary>{l.text}</summary>
        {l.result && <pre className="tool-result">{l.result}</pre>}
      </details>
    )
  }
  return (
    <div className={`line ${l.kind}`}>
      {l.kind === 'text' ? (
        <>
          <span className="avatar" aria-hidden="true">
            研
          </span>
          <pre>{l.text}</pre>
        </>
      ) : (
        <span>{l.text}</span>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- 计划卡
function PlanCard({ sid, plan, onDecided }: { sid: string; plan: Plan; onDecided: (msg: string) => void }): ReactNode {
  const defaults = () => plan.questions.map((q) => (q.default != null && q.options[q.default] != null ? q.options[q.default] : ''))
  const [steps, setSteps] = useState(plan.steps)
  const [answers, setAnswers] = useState<string[]>(defaults)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const reset = () => {
    setSteps(plan.steps)
    setAnswers(defaults())
  }
  useEffect(reset, [plan])
  const decide = async (action: 'approve' | 'abort') => {
    setBusy(true)
    setError('')
    try {
      const body: Record<string, unknown> = { action }
      if (action === 'approve') {
        body.steps = steps.map((s) => s.trim()).filter(Boolean)
        if (plan.questions.length > 0) body.answers = answers.map((a) => a.trim())
      }
      await post(`/api/sessions/${enc(sid)}/plan/decide`, body)
      onDecided(action === 'approve' ? '计划已批准，开始执行。' : '计划已放弃。')
    } catch (e) {
      setError(errText(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="card decision">
      <h2>
        待裁决的计划
        {plan.revision != null && plan.revision > 1 ? <span className="muted">（第 {plan.revision} 版）</span> : null}
      </h2>
      {plan.task && <p className="muted">任务：{plan.task}</p>}
      <p>
        <b>目标：</b>
        {plan.goal}
      </p>
      {plan.raw && <pre className="raw">{plan.raw}</pre>}
      {steps.length > 0 && (
        <ol className="plan-steps">
          {steps.map((s, i) => (
            <li key={i}>
              <input value={s} onChange={(e) => setSteps((prev) => prev.map((x, j) => (j === i ? e.target.value : x)))} />
            </li>
          ))}
        </ol>
      )}
      {plan.files.length > 0 && <p className="muted">涉及：{plan.files.join('；')}</p>}
      {plan.risks.length > 0 && <p className="muted">风险与对策：{plan.risks.join('；')}</p>}
      {plan.questions.map((q, i) => (
        <label key={i}>
          {q.q}
          {q.options.length > 0 ? (
            <select value={answers[i] ?? ''} onChange={(e) => setAnswers((prev) => prev.map((x, j) => (j === i ? e.target.value : x)))}>
              <option value="">（不答复，按计划执行）</option>
              {q.options.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          ) : (
            <input value={answers[i] ?? ''} placeholder="不答复则按计划执行" onChange={(e) => setAnswers((prev) => prev.map((x, j) => (j === i ? e.target.value : x)))} />
          )}
        </label>
      ))}
      {error && <p className="error">裁决失败：{error}</p>}
      <div className="actions">
        <button type="button" disabled={busy} onClick={() => void decide('approve')}>
          {busy ? '提交中…' : '批准并执行'}
        </button>{' '}
        <button type="button" className="ghost" disabled={busy} onClick={() => void decide('abort')}>
          放弃计划
        </button>
        <span className="muted small">步骤与问题可以在卡上直接改；要重出计划，发一条新消息说明要改什么。</span>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 审批卡
function ApprovalCard({ a, onDecided }: { a: Approval; onDecided: (msg: string) => void }): ReactNode {
  const [arming, setArming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!arming) return
    const id = window.setTimeout(() => setArming(false), 6000)
    return () => window.clearTimeout(id)
  }, [arming])
  const decide = async (approve: boolean) => {
    setBusy(true)
    setError('')
    try {
      const d = await post<{ ok: boolean; status?: string; error?: string; code?: string; injected?: boolean }>(
        `/api/approvals/${a.id}/decide`,
        { approve },
      )
      if (!d.ok) setError(`裁决未生效：${d.error ?? d.status ?? ''}`)
      else if (!approve) onDecided(`已拒绝审批 #${a.id}。`)
      else if (d.code && d.injected) onDecided(`已批准审批 #${a.id}：一次性确认码已自动发回会话，研究员会接着执行。`)
      else if (d.code) onDecided(`已批准审批 #${a.id}。请把一次性确认码转告研究员（10 分钟内有效）：${d.code}`)
      else onDecided(`已批准审批 #${a.id}。`)
    } catch (e) {
      setError(errText(e))
    } finally {
      setBusy(false)
      setArming(false)
    }
  }
  return (
    <div className="card decision">
      <h2>
        请求审批 #{a.id} · {ACTION_LABEL[a.action_type] ?? a.action_type}
      </h2>
      <p>{a.summary}</p>
      {a.agent_note && <p className="muted">说明：{a.agent_note}</p>}
      {a.params && Object.keys(a.params).length > 0 && <pre className="raw">{JSON.stringify(a.params, null, 2)}</pre>}
      {error && <p className="error">{error}</p>}
      <div className="actions">
        <button type="button" className={arming ? 'danger' : ''} disabled={busy} onClick={() => (arming ? void decide(true) : setArming(true))}>
          {arming ? '再点一次确认批准' : '批准'}
        </button>{' '}
        <button type="button" className="ghost" disabled={busy} onClick={() => void decide(false)}>
          拒绝
        </button>
        <span className="muted small">批准即放行上面这一项动作，请先核对参数。</span>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 对话详情
export function SessionView({ sid, back }: { sid: string; back: { label: string; onClick: () => void } }): ReactNode {
  const [title, setTitle] = useState('')
  const [profile, setProfile] = useState('')
  const [tail, setTail] = useState<Msg[]>([])
  const [earlier, setEarlier] = useState<Msg[]>([])
  const [archived, setArchived] = useState<Msg[]>([])
  const [earlierCount, setEarlierCount] = useState(0)
  const [folded, setFolded] = useState(0)
  const [turns, setTurns] = useState<TurnInfo[]>([])
  const [artifacts, setArtifacts] = useState<Artifact[]>([])
  const [live, setLive] = useState<Line[]>([])
  const [plan, setPlan] = useState<Plan | null>(null)
  const [approvals, setApprovals] = useState<Approval[]>([])
  const [liveTodos, setLiveTodos] = useState<Todo[] | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [status, setStatus] = useState('连接中…')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadingEarlier, setLoadingEarlier] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  // 已交给历史的轮次（已落库或已异常终止）：它们后到的实时事件一律丢弃
  const settled = useRef(new Set<number>())
  const seq = useRef(0)
  const box = useRef<HTMLDivElement>(null)
  const stick = useRef(true)
  const shift = useRef<number | null>(null)

  const applySnapshot = useCallback((d: Snapshot, first: boolean) => {
    const answered = new Set<number>()
    for (const m of d.messages) if (m.role === 'assistant' && m.turn_id != null) answered.add(m.turn_id)
    const dropped = new Set<number>()
    for (const t of d.turns) {
      if (answered.has(t.id) || (!ACTIVE.has(t.status) && t.status !== 'done')) {
        settled.current.add(t.id)
        dropped.add(t.id)
      }
    }
    setTurns(d.turns)
    setTail(d.messages)
    if (d.artifacts) setArtifacts(d.artifacts)
    if (first) {
      setEarlierCount(d.messages_earlier ?? 0)
      setFolded(d.messages_folded ?? 0)
    }
    // 实时行让位：轮次已落库（有回复）或已异常终止的交给历史；仍在跑的、或已结束但还没落库的保留
    setLive((prev) => prev.filter((l) => l.turn === undefined || !dropped.has(l.turn)))
  }, [])

  const loadDetail = useCallback(
    async (first: boolean) => {
      try {
        const d = await get<SessionDetail>(`/api/sessions/${enc(sid)}`)
        applySnapshot(d, first)
        if (first) {
          setTitle(d.title || '')
          setProfile(d.profile || '')
        }
        return true
      } catch (e) {
        setError(errText(e))
        return false
      } finally {
        if (first) setLoading(false)
      }
    },
    [sid, applySnapshot],
  )

  const loadApprovals = useCallback(async () => {
    try {
      const d = await get<{ approvals: Approval[] }>(`/api/sessions/${enc(sid)}/approvals`)
      setApprovals(d.approvals ?? [])
    } catch (e) {
      setError(errText(e))
    }
  }, [sid])

  const loadPlan = useCallback(async () => {
    try {
      const d = await get<{ plan: Plan | null }>(`/api/sessions/${enc(sid)}/plan`)
      setPlan(d.plan ?? null)
    } catch (e) {
      setError(errText(e))
    }
  }, [sid])

  const loadArtifacts = useCallback(async () => {
    try {
      const d = await get<{ artifacts: Artifact[] }>(`/api/sessions/${enc(sid)}/artifacts`)
      setArtifacts(d.artifacts ?? [])
    } catch (e) {
      setError(errText(e))
    }
  }, [sid])

  useEffect(() => {
    // 先订阅再拉历史：订阅瞬间的活跃轮尾窗由实时流回放补齐，历史只管已落库的部分
    const onEvent: EventHandler = (type, data) => {
      const d = (data ?? {}) as Record<string, unknown>
      const tid = typeof d.turn_id === 'number' ? d.turn_id : undefined
      if (type === 'approval') return void loadApprovals()
      if (type === 'plan') return void setPlan((d.plan as Plan | null) ?? null)
      if (type === 'plan_decided') return void setPlan(null)
      if (type === 'resync') return void applySnapshot(d as unknown as Snapshot, false)
      if (type === 'files') return void loadArtifacts()
      if (type === 'todos') return void setLiveTodos(Array.isArray(d.todos) ? (d.todos as Todo[]) : [])
      if (tid !== undefined && settled.current.has(tid)) return // 这一轮已交给历史
      const next = () => `l${++seq.current}`
      const t = String(d.text ?? '')
      if (type === 'text' || type === 'thinking') {
        if (!t) return
        const kind: LineKind = type === 'text' ? 'text' : 'info'
        setLive((prev) => {
          const last = prev[prev.length - 1]
          // 同一轮的增量文本接到上一行，而不是每个 delta 一行
          if (d.delta && last && last.kind === kind && last.turn === tid)
            return [...prev.slice(0, -1), { ...last, text: last.text + t }]
          const prefix = kind === 'info' ? '思考：' : d.agent_name ? `[${String(d.agent_name)}] ` : ''
          return [...prev, { key: next(), kind, text: prefix + t, turn: tid }]
        })
      } else if (type === 'tool_use') {
        const shown = String(d.brief ?? '') || safeJson(d.input).slice(0, 220)
        setLive((prev) => [...prev, { key: next(), kind: 'tool', text: `⚙ ${String(d.name ?? '')} ${shown}`, turn: tid, id: d.id != null ? String(d.id) : undefined }])
      } else if (type === 'tool_result') {
        const body = String(d.result ?? d.brief ?? '').slice(0, 600)
        setLive((prev) => {
          const idx = d.id != null ? prev.findIndex((l) => l.id === String(d.id)) : -1
          if (idx >= 0) {
            const copy = prev.slice()
            copy[idx] = { ...copy[idx], result: body, isError: Boolean(d.is_error) }
            return copy
          }
          return [...prev, { key: next(), kind: 'result', text: `${d.is_error ? '✗ ' : '← '}${body.slice(0, 400)}`, turn: tid }]
        })
      } else if (type === 'turn_done' || type === 'turn_error' || type === 'turn_stopped') {
        // 这轮已落库：稍等写库完成再对齐历史，实时行随之让位
        window.setTimeout(() => void loadDetail(false), 400)
      } else if (type === 'turn_queued' || type === 'turn_started') {
        setLive((prev) => [...prev, { key: next(), kind: 'info', text: type === 'turn_started' ? '开始执行…' : '已排队', turn: tid }])
      } else if (type === 'steer') {
        if (t) setLive((prev) => [...prev, { key: next(), kind: 'steer', text: `插话：${t}`, turn: tid }])
      } else if (type === 'session_rotated') {
        setLive((prev) => [...prev, { key: next(), kind: 'info', text: '上下文已轮换，新一段会话接着跑。' }])
      }
      // loadn stream-json 方言（命令行研究的事件流等场景仍可能出现）
      else if (type === 'assistant' || type === 'user') {
        const content = (d.message as { content?: unknown } | undefined)?.content
        if (Array.isArray(content)) {
          const ls = (content as Record<string, unknown>[])
            .map((b) => blockLine(b))
            .filter((l): l is Line => l !== null)
            .map((l) => ({ ...l, key: next() }))
          if (ls.length) setLive((prev) => [...prev, ...ls])
        }
      } else if (type === 'system' && d.subtype === 'init') {
        setLive((prev) => [...prev, { key: next(), kind: 'info', text: `会话 ${String(d.session_id)} · 模型 ${String(d.model)}` }])
      } else if (type === 'result') {
        const usage = (d.usage ?? {}) as Record<string, number>
        const lines: Line[] = []
        if (String(d.result ?? '').trim()) lines.push({ key: next(), kind: 'text', text: String(d.result) })
        lines.push({ key: next(), kind: 'done', text: `${String(d.subtype)} · ${String(d.num_turns)} 轮 · tokens 入 ${String(usage.input_tokens)} / 出 ${String(usage.output_tokens)}` })
        setLive((prev) => [...prev, ...lines])
      } else if (type === 'subagent_text' || type === 'subagent_thinking') {
        if (t) setLive((prev) => [...prev, { key: next(), kind: 'info', text: `子代理：${t.slice(0, 300)}` }])
      }
    }
    stick.current = true
    const unsub = subscribe(sid, onEvent, setStatus, () => {
      // 重连：断线窗口内已落库的轮次由历史对齐，实时行随之让位
      void loadDetail(false)
      void loadApprovals()
      void loadPlan()
    })
    void loadDetail(true)
    void loadApprovals()
    void loadPlan()
    return unsub
  }, [sid, applySnapshot, loadDetail, loadApprovals, loadPlan, loadArtifacts])

  const all = useMemo(() => [...archived, ...earlier, ...tail], [archived, earlier, tail])
  const history = useMemo(() => {
    const byId = new Map(turns.map((t) => [t.id, t]))
    const answered = new Set<number>()
    for (const m of all) if (m.role === 'assistant' && m.turn_id != null) answered.add(m.turn_id)
    const lastAt = new Map<number, number>()
    all.forEach((m, i) => {
      if (m.turn_id != null) lastAt.set(m.turn_id, i)
    })
    const lines: Line[] = []
    let todos: Todo[] | null = null
    all.forEach((m, i) => {
      lines.push(...msgLines(m))
      const t = m.turn_id != null ? byId.get(m.turn_id) : undefined
      if (t && lastAt.get(m.turn_id as number) === i) {
        const foot = turnFooter(t, answered.has(t.id))
        if (foot) lines.push(foot)
      }
      const td = todosOf(m)
      if (td) todos = td
    })
    return { lines, todos }
  }, [all, turns])

  useEffect(() => {
    // 前插更早的历史：保住阅读位置（视口内容不被顶走）；贴底时才自动跟随到最新
    const el = box.current
    if (!el) return
    if (shift.current != null) {
      const delta = el.scrollHeight - shift.current
      el.scrollTop = Math.max(0, el.scrollTop + delta)
      shift.current = null
      return
    }
    if (stick.current) el.scrollTop = el.scrollHeight
  }, [history.lines, live])

  const onScroll = () => {
    const el = box.current
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80
  }

  const loadEarlier = async () => {
    const oldest = earlier[0] ?? tail[0]
    if (!oldest || loadingEarlier) return
    setLoadingEarlier(true)
    shift.current = box.current?.scrollHeight ?? null
    try {
      const d = await get<{ messages: Msg[]; earlier: number }>(`/api/sessions/${enc(sid)}/messages/page?before_id=${oldest.id}&limit=100`)
      setEarlier((prev) => [...d.messages, ...prev])
      setEarlierCount(d.earlier)
    } catch (e) {
      setError(errText(e))
    } finally {
      setLoadingEarlier(false)
    }
  }

  const loadArchived = async () => {
    if (loadingEarlier) return
    setLoadingEarlier(true)
    shift.current = box.current?.scrollHeight ?? null
    try {
      const d = await get<{ messages: Msg[] }>(`/api/sessions/${enc(sid)}/messages/archived`)
      setArchived(d.messages ?? [])
      setFolded(0)
    } catch (e) {
      setError(errText(e))
    } finally {
      setLoadingEarlier(false)
    }
  }

  const send = async (e: FormEvent) => {
    e.preventDefault()
    const t = text.trim()
    if (!t) return
    setBusy(true)
    setError('')
    try {
      await post(`/api/sessions/${enc(sid)}/messages`, { text: t })
      setText('')
      stick.current = true
      await loadDetail(false) // 用户消息已落库：从历史出，不在实时流里重复一行
    } catch (err) {
      setError(errText(err))
    } finally {
      setBusy(false)
    }
  }

  const running = turns.some((t) => ACTIVE.has(t.status))
  const pending = approvals.filter((a) => a.status === 'pending')
  const approved = approvals.filter((a) => a.status === 'approved')
  const empty = history.lines.length === 0 && live.length === 0

  return (
    <section>
      <DetailHead
        back={back}
        kind="session"
        badges={
          <>
            <span className={`badge ${status === '已连接' ? 'ok' : 'warn'}`}>
              {status === '已连接' && <span className="dot pulse" />} 实时流 {status}
            </span>
            {running && (
              <span className="badge run">
                <span className="dot pulse" /> 执行中
              </span>
            )}
            {profile && <span className="badge neutral">角色 {profile}</span>}
          </>
        }
        title={title || <span className="mono">会话 {sid}</span>}
        meta={[
          <>{turns.length} 轮对话{running ? ` · ${turns.filter((t) => ACTIVE.has(t.status)).length} 轮在跑` : ''}</>,
          <>{artifacts.length} 个产物（右侧可预览）</>,
        ]}
      />
      {error && <p className="error">请求失败：{error}</p>}
      {notice && <p className="muted">{notice}</p>}
      {plan && <PlanCard sid={sid} plan={plan} onDecided={(m) => (setNotice(m), setPlan(null))} />}
      {pending.map((a) => (
        <ApprovalCard key={a.id} a={a} onDecided={(m) => (setNotice(m), void loadApprovals())} />
      ))}
      {approved.length > 0 && (
        <p className="muted small">
          已批准、等待研究员执行：{approved.map((a) => `#${a.id}`).join('、')}
        </p>
      )}
      <div className="session-grid">
        <div className="chat">
          <div className="stream" ref={box} onScroll={onScroll}>
            {folded > 0 && (
              <button type="button" className="load-earlier" disabled={loadingEarlier} onClick={() => void loadArchived()}>
                ⋯ {folded} 条历史已归档，点击展开
              </button>
            )}
            {earlierCount > 0 && (
              <button type="button" className="load-earlier" disabled={loadingEarlier} onClick={() => void loadEarlier()}>
                {loadingEarlier ? '⋯ 加载中…' : `⋯ 加载更早的 ${earlierCount} 条历史`}
              </button>
            )}
            {loading && empty && <p className="muted">历史加载中…</p>}
            {history.lines.map((l) => (
              <LineView key={l.key} l={l} />
            ))}
            {live.map((l) => (
              <LineView key={l.key} l={l} />
            ))}
            {empty && !loading && (
              <div className="empty" style={{ margin: 'auto' }}>
                <b>还没有消息</b>
                写清你想让它研究什么，例如「检验低波动因子在 A 股 2023 年的表现」。研究员会调工具去做，产物出现在右侧。
              </div>
            )}
          </div>
          <form className="composer" onSubmit={(e) => void send(e)}>
            <UploadButton sid={sid} onDone={(m) => setNotice(m)} />
            <textarea
              rows={1}
              value={text}
              autoComplete="off"
              placeholder="发消息给研究员…（Enter 发送，Shift+Enter 换行）"
              onChange={(e) => {
                setText(e.target.value)
                e.target.style.height = 'auto'
                e.target.style.height = `${Math.min(160, e.target.scrollHeight)}px`
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  void send(e)
                }
              }}
            />
            <button type="submit" disabled={busy || !text.trim()} title="发送（Enter）">
              发送
            </button>
          </form>
        </div>
        <aside className="side">
          <TodoList todos={liveTodos ?? history.todos} />
          <ArtifactList artifacts={artifacts} onPreview={setPreview} />
        </aside>
      </div>
      {preview && <PreviewPane preview={preview} onClose={() => setPreview(null)} />}
    </section>
  )
}

/** 上传文件到会话工作区：研究员在下一轮就能读到（落在 inputs/，兄弟任务共读）。
 *
 *  控制面的 /api/sessions/{sid}/upload 一直是现成的，只是前端没接——用户想把一份 CSV 或
 *  一份研报丢给它时，只能自己想办法放进工作区。 */
function UploadButton({ sid, onDone }: { sid: string; onDone: (msg: string) => void }): ReactNode {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const inputRef = useRef<HTMLInputElement | null>(null)
  const onPick = async (file: File | undefined) => {
    if (!file) return
    setBusy(true)
    setErr('')
    try {
      const fd = new FormData()
      fd.append('file', file)
      const r = await upload<{ path: string; kb: number }>(`/api/sessions/${encodeURIComponent(sid)}/upload`, fd)
      onDone(`已上传 ${file.name}（${r.kb} KB）到 ${r.path}，研究员下一轮就能读到。`)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      if (inputRef.current) inputRef.current.value = ''
    }
  }
  return (
    <>
      <input ref={inputRef} type="file" style={{ display: 'none' }}
        onChange={(e) => void onPick(e.target.files?.[0])} />
      <button type="button" className="ghost" disabled={busy} title="上传文件到会话工作区（CSV / 研报 / 图片）"
        onClick={() => inputRef.current?.click()}>
        {busy ? '上传中…' : '上传'}
      </button>
      {err && <span className="error small">{err}</span>}
    </>
  )
}
