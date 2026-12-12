import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, type EventHandler, type Health, type RuntimeConfig, type Session, get, post, setToken, subscribe, token } from './api'
import { DataTable } from './views'
import { TasksPage } from './tasks'

// ---------------------------------------------------------------- 路由（hash）
function useHashRoute(): [string, (p: string) => void] {
  const [path, setPath] = useState(() => location.hash.replace(/^#/, '') || '/')
  useEffect(() => {
    const h = () => setPath(location.hash.replace(/^#/, '') || '/')
    window.addEventListener('hashchange', h)
    return () => window.removeEventListener('hashchange', h)
  }, [])
  return [path, (p) => void (location.hash = p)]
}

function useApi<T>(path: string | null, deps: unknown[] = []): { data: T | null; error: string } {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const seq = useRef(0)
  useEffect(() => {
    if (!path) return
    const n = ++seq.current
    let alive = true
    get<T>(path)
      .then((d) => alive && n === seq.current && (setData(d), setError('')))
      .catch((e: unknown) => alive && n === seq.current && setError(e instanceof ApiError ? e.message : String(e)))
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps])
  return { data, error }
}

function ErrorNote({ error }: { error: string }): ReactNode {
  return error ? <p className="error">请求失败：{error}</p> : null
}

// ---------------------------------------------------------------- 各页
function Overview(): ReactNode {
  const health = useApi<Health>('/api/qm/health')
  const cfg = useApi<RuntimeConfig>('/api/qm/config')
  const finhack = useApi<unknown>('/api/qm/finhack/vendors')
  return (
    <section>
      <h1>概览</h1>
      <ErrorNote error={health.error || cfg.error} />
      <div className="cards">
        <div className="card">
          <h2>服务</h2>
          <dl>
            <dt>产品</dt>
            <dd>
              {health.data?.name ?? '…'} {health.data?.version}
            </dd>
            <dt>agent 框架</dt>
            <dd>loadn {health.data?.loadn ?? '…'}（唯一底层框架）</dd>
            <dt>交易边界</dt>
            <dd>
              <span className="badge">{cfg.data?.trading ?? '…'}</span> 一期只读
            </dd>
            <dt>数据根</dt>
            <dd className="mono">
              {cfg.data?.data_root ?? '…'}
            </dd>
          </dl>
        </div>
        <div className="card">
          <h2>量化投研框架</h2>
          <p className="muted">finhack 经命令行与自带 HTTP 接口接入，不分发、不 import。</p>
          <dl>
            <dt>HTTP 服务</dt>
            <dd className="mono">
              {cfg.data?.finhack_server ?? '…'}
            </dd>
            <dt>状态</dt>
            <dd>
              {finhack.data ? (
                <span className="badge ok">在线</span>
              ) : finhack.error ? (
                <span className="badge warn">不可达</span>
              ) : (
                '…'
              )}
            </dd>
          </dl>
          {finhack.error && (
            <p className="muted">
              在 finhack 项目目录执行 <code>finhack server run</code> 后，回测与因子页面才有数据。
            </p>
          )}
        </div>
        <div className="card">
          <h2>怎么开始</h2>
          <ol>
            <li>到「研究会话」新建一个任务，写清研究想法。</li>
            <li>研究员用 FinhackCLI / QuantPanel / QuantBacktest 做数据体检、因子与回测。</li>
            <li>研报写进 artifacts/，再跑 quantman gate check 过门禁。</li>
          </ol>
        </div>
      </div>
    </section>
  )
}

const PROFILES = ['quant-researcher', 'researcher', 'coder', 'assistant', 'chat']

function Sessions({ onOpen }: { onOpen: (id: string) => void }): ReactNode {
  const list = useApi<{ sessions: Session[] }>('/api/sessions')
  const [title, setTitle] = useState('')
  const [profile, setProfile] = useState('quant-researcher')
  const [first, setFirst] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return
    setBusy(true)
    setError('')
    try {
      const body = await post<{ session: Session } | Session>('/api/sessions', {
        title,
        profile,
        plan_mode: 0,
      })
      const sid = ('session' in body ? body.session.id : body.id) as string
      if (first.trim()) await post(`/api/sessions/${encodeURIComponent(sid)}/messages`, { text: first.trim() })
      onOpen(sid)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }
  const rows = list.data?.sessions ?? []
  return (
    <section>
      <h1>研究会话</h1>
      <form className="card form" onSubmit={(e) => void submit(e)}>
        <label>
          标题
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="检验低波动因子在 A 股 2023 年的表现" />
        </label>
        <label>
          角色档案
          <select value={profile} onChange={(e) => setProfile(e.target.value)}>
            {PROFILES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </label>
        <label>
          首条消息（可选）
          <textarea value={first} onChange={(e) => setFirst(e.target.value)} rows={3} placeholder="先做数据体检，再给出研究计划" />
        </label>
        {error && <p className="error">创建失败：{error}</p>}
        <button type="submit" disabled={busy || !title.trim()}>
          {busy ? '创建中…' : '新建研究会话'}
        </button>
      </form>
      <ErrorNote error={list.error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>标题</th>
              <th>角色</th>
              <th>状态</th>
              <th>会话</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.id} className="clickable" onClick={() => onOpen(s.id)}>
                <td>{s.title}</td>
                <td>{s.profile}</td>
                <td>{s.status}</td>
                <td className="mono">{s.id}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

type Line = { kind: 'text' | 'tool' | 'result' | 'done' | 'info' | 'me'; text: string; turn?: unknown }

function blocksToLines(data: unknown): Line[] {
  const d = data as { message?: { content?: unknown }; type?: string }
  const out: Line[] = []
  const content = d.message?.content
  if (Array.isArray(content)) {
    for (const b of content as Record<string, unknown>[]) {
      const t = b.type
      if (t === 'text' && typeof b.text === 'string' && b.text.trim()) out.push({ kind: 'text', text: b.text })
      else if (t === 'thinking' && typeof b.thinking === 'string' && b.thinking.trim())
        out.push({ kind: 'info', text: '思考：' + b.thinking })
      else if (t === 'tool_use')
        out.push({ kind: 'tool', text: `⚙ ${String(b.name)} ${JSON.stringify(b.input ?? {}).slice(0, 220)}` })
      else if (t === 'tool_result') {
        const c = b.content
        const text = typeof c === 'string' ? c : JSON.stringify(c ?? '')
        out.push({ kind: 'result', text: (b.is_error ? '✗ ' : '← ') + text.slice(0, 400) })
      }
    }
  }
  return out
}

function SessionView({ sid }: { sid: string }): ReactNode {
  const [lines, setLines] = useState<Line[]>([])
  const [status, setStatus] = useState('连接中…')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const bottom = useRef<HTMLDivElement>(null)
  const push = useCallback((ls: Line[]) => setLines((prev) => [...prev, ...ls]), [])
  useEffect(() => {
    setLines([])
    const onEvent: EventHandler = (type, data) => {
      const d = data as Record<string, unknown>
      // 平台实时流（控制面自己合成的事件）
      if (type === 'text' || type === 'thinking') {
        const text = String(d.text ?? '')
        if (!text) return
        setLines((prev) => {
          const last = prev[prev.length - 1]
          const kind = type === 'text' ? 'text' : 'info'
          // 同一轮的增量文本接到上一行，而不是每个 delta 一行
          if (d.delta && last && last.kind === kind && last.turn === d.turn_id)
            return [...prev.slice(0, -1), { ...last, text: last.text + text }]
          const prefix = kind === 'info' ? '思考：' : ''
          return [...prev, { kind, text: prefix + text, turn: d.turn_id }]
        })
      } else if (type === 'tool') {
        push([{ kind: 'tool', text: `⚙ ${String(d.name ?? d.tool ?? '')} ${JSON.stringify(d.input ?? d.args ?? '').slice(0, 220)}` }])
      } else if (type === 'tool_result') {
        push([{ kind: 'result', text: '← ' + String(d.text ?? d.output ?? JSON.stringify(d)).slice(0, 400) }])
      } else if (type === 'turn_done') {
        const usage = (d.usage ?? {}) as Record<string, number>
        push([
          {
            kind: 'done',
            text: `${String(d.status)} · ${String(d.duration_s ?? '?')}s · tokens 入 ${String(usage.input_tokens ?? '?')} / 出 ${String(usage.output_tokens ?? '?')}`,
          },
        ])
      } else if (type === 'turn_queued' || type === 'turn_started') {
        push([{ kind: 'info', text: type === 'turn_started' ? '开始执行…' : '已排队' }])
      } else if (type === 'turn_error' || type === 'error') {
        push([{ kind: 'done', text: '出错：' + (String(d.error ?? d.message ?? JSON.stringify(d)).slice(0, 400)) }])
      }
      // loadn stream-json 方言（历史回放等场景仍可能出现）
      else if (type === 'assistant') push(blocksToLines(data))
      else if (type === 'user') push(blocksToLines(data))
      else if (type === 'system' && d.subtype === 'init')
        push([{ kind: 'info', text: `会话 ${String(d.session_id)} · 模型 ${String(d.model)}` }])
      else if (type === 'result') {
        const usage = (d.usage ?? {}) as Record<string, number>
        push([
          { kind: 'text', text: String(d.result ?? '') },
          {
            kind: 'done',
            text: `${String(d.subtype)} · ${String(d.num_turns)} 轮 · tokens 入 ${String(usage.input_tokens)} / 出 ${String(usage.output_tokens)}`,
          },
        ])
      } else if (type === 'subagent_text' || type === 'subagent_thinking')
        push([{ kind: 'info', text: `子代理：${String(d.text ?? '').slice(0, 300)}` }])
    }
    return subscribe(sid, onEvent, setStatus)
  }, [sid, push])
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [lines])
  const send = async (e: FormEvent) => {
    e.preventDefault()
    const t = text.trim()
    if (!t) return
    setBusy(true)
    push([{ kind: 'me', text: t }])
    setText('')
    try {
      await post(`/api/sessions/${encodeURIComponent(sid)}/messages`, { text: t })
    } catch (err) {
      push([{ kind: 'done', text: '发送失败：' + (err instanceof ApiError ? err.message : String(err)) }])
    } finally {
      setBusy(false)
    }
  }
  return (
    <section>
      <h1 className="mono">会话 {sid}</h1>
      <p className="muted">
        实时流：<span className="badge">{status}</span>
      </p>
      <div className="stream">
        {lines.length === 0 && <p className="muted">还没有事件。发一条消息开始。</p>}
        {lines.map((l, i) => (
          <div key={i} className={`line ${l.kind}`}>
            {l.kind === 'text' ? <pre>{l.text}</pre> : <span>{l.text}</span>}
          </div>
        ))}
        <div ref={bottom} />
      </div>
      <form className="form inline" onSubmit={(e) => void send(e)}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="发消息给研究员…" />
        <button type="submit" disabled={busy || !text.trim()}>
          发送
        </button>
      </form>
    </section>
  )
}

function FinhackPage({ title, intro, path }: { title: string; intro: string; path: string }): ReactNode {
  const q = useApi<unknown>(path)
  return (
    <section>
      <h1>{title}</h1>
      <p className="muted">{intro}</p>
      <ErrorNote error={q.error} />
      {q.error && (
        <p className="muted">
          数据取自 finhack 自带 HTTP 服务；不可达时在 finhack 项目目录执行 <code>finhack server run</code>。
        </p>
      )}
      {q.data !== null && <DataTable data={q.data} />}
    </section>
  )
}

// ---------------------------------------------------------------- 外壳
const NAV: [string, string][] = [
  ['/', '概览'],
  ['/sessions', '研究会话'],
  ['/tasks', '研究任务'],
  ['/backtests', '回测'],
  ['/factors', '因子'],
  ['/data', '数据源'],
]

export default function App(): ReactNode {
  const [path, navigate] = useHashRoute()
  const [tok, setTok] = useState(token())
  const session = path.match(/^\/session\/(.+)$/)
  return (
    <div className="shell">
      <aside>
        <div className="brand">
          <span className="logo">QM</span> QuantMan
        </div>
        <nav>
          {NAV.map(([p, label]) => (
            <a key={p} href={`#${p}`} className={path === p ? 'active' : ''}>
              {label}
            </a>
          ))}
        </nav>
        <form
          className="token"
          onSubmit={(e) => {
            e.preventDefault()
            setToken(tok)
            location.reload()
          }}
        >
          <input value={tok} onChange={(e) => setTok(e.target.value)} placeholder="访问令牌（远程访问时填写）" type="password" />
        </form>
        <p className="muted small">
          量化研究智能体 · <span className="powered">powered by loadn</span>
        </p>
      </aside>
      <main>
        {session ? (
          <SessionView key={session[1]} sid={decodeURIComponent(session[1])} />
        ) : path === '/' ? (
          <Overview />
        ) : path === '/sessions' ? (
          <Sessions onOpen={(id) => navigate(`/session/${encodeURIComponent(id)}`)} />
        ) : path === '/tasks' ? (
          <TasksPage />
        ) : path === '/backtests' ? (
          <FinhackPage title="回测" intro="自建 finhack 项目里的回测结果（只读）。" path="/api/qm/finhack/backtests" />
        ) : path === '/factors' ? (
          <FinhackPage title="因子" intro="已计算的因子与覆盖情况（只读）。" path="/api/qm/finhack/factors" />
        ) : path === '/data' ? (
          <FinhackPage title="数据源" intro="行情与基础数据的覆盖情况（只读）。" path="/api/qm/finhack/data_coverage" />
        ) : (
          <p className="error">页面不存在：{path}</p>
        )}
      </main>
    </div>
  )
}
