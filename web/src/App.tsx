import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, type Health, type RuntimeConfig, type Session, get, post, setToken, token } from './api'
import { SessionView } from './session'
import { TasksPage } from './tasks'
import { DataTable } from './views'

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
// 规划档：留空=跟随平台设置；0=不规划直接执行；1=一律先出计划（会话页出计划卡，批准后才执行）
const PLAN_MODES: [string, string][] = [
  ['', '跟随平台设置（缺省）'],
  ['0', '不规划，直接执行'],
  ['1', '先出计划，批准后再执行'],
]

function Sessions({ onOpen }: { onOpen: (id: string) => void }): ReactNode {
  const list = useApi<{ sessions: Session[] }>('/api/sessions')
  const [title, setTitle] = useState('')
  const [profile, setProfile] = useState('quant-researcher')
  const [planMode, setPlanMode] = useState('')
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
        ...(planMode ? { plan_mode: Number(planMode) } : {}),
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
          规划
          <select value={planMode} onChange={(e) => setPlanMode(e.target.value)}>
            {PLAN_MODES.map(([v, label]) => (
              <option key={v || 'default'} value={v}>
                {label}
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
                <td>
                  {s.active_turn ? <span className="badge ok">执行中</span> : s.status}
                </td>
                <td className="mono">{s.id}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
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
