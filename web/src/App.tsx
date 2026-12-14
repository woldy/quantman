// 外壳：侧栏导航 + 路由（hash）。页面：概览 / 研究任务 / 案例 / 能力 / 研究会话 / finhack 原始数据页；研究详情走抽屉（#/runs/<slug>）。
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, type Health, type Session, post, setToken, token } from './api'
import { SessionView } from './session'
import { CasesPage } from './cases'
import { CapabilitiesPage } from './capabilities'
import { HomePage } from './home'
import { Icon } from './icons'
import { TasksPage } from './tasks'
import { DataTable, JsonView } from './views'
import { Empty, ErrorNote, PageHead, isSystemSession, useApi, useHashRoute, usePolling, useTheme } from './ui'
import type { Launch } from './types'
import { RunPage } from './runs'
import { CostPage } from './cost'
import { SchedulesPage } from './schedules'
import { LessonsPage } from './lessons'
import { BenchPage } from './bench'
import { TopicsPage } from './topics'
import { SettingsPage } from './settings'
import { ComparePage } from './compare'
import { StudiesPage } from './studies'

// ---------------------------------------------------------------- 研究会话（自由对话）
const PROFILES = [
  ['quant-researcher', '量化研究员（缺省：带 QuantMan 的研究工作流与 14 个工具）'],
  ['researcher', '通用研究员'],
  ['coder', '工程师'],
  ['assistant', '助理'],
  ['chat', '纯聊天'],
]
// 规划档：留空=跟随平台设置；0=不规划直接执行；1=一律先出计划（会话页出计划卡，批准后才执行）
const PLAN_MODES: [string, string][] = [
  ['', '跟随平台设置（缺省）'],
  ['0', '不规划，直接执行'],
  ['1', '先出计划，批准后再执行'],
]

function Sessions({ onOpen }: { onOpen: (id: string) => void }): ReactNode {
  const list = useApi<{ sessions: Session[] }>('/api/sessions')
  const [creating, setCreating] = useState(false)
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
  const [showSystem, setShowSystem] = useState(false)
  const allRows = list.data?.sessions ?? []
  const systemCount = allRows.filter(isSystemSession).length
  const rows = showSystem ? allRows : allRows.filter((s) => !isSystemSession(s))
  return (
    <div>
      <PageHead
        title="直接对话"
        sub="任务库之外的问题，直接跟研究员说：一问一答、过程实时流式、可以插话改方向。它用同一套工具，产物在右侧预览。"
        right={<button type="button" onClick={() => setCreating((x) => !x)}><Icon name="chat" size={14} /> 直接对话</button>}
      />
      <ErrorNote error={error || list.error} />
      {systemCount > 0 && (
        <p className="muted small" style={{ margin: '0 0 10px' }}>
          已隐藏 {systemCount} 个系统会话（心跳巡检 / 定时投递）。
          <button type="button" className="ghost small" onClick={() => setShowSystem((v) => !v)}>
            {showSystem ? '收起' : '显示'}
          </button>
        </p>
      )}
      {creating && (
        <form className="card form" onSubmit={(e) => void submit(e)} style={{ marginBottom: 16 }}>
          <div className="grid cols-2">
            <label>
              标题
              <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="检验沪金期权的隐含波动率微笑" autoComplete="off" autoFocus />
            </label>
            <label>
              角色
              <select value={profile} onChange={(e) => setProfile(e.target.value)}>
                {PROFILES.map(([v, label]) => (
                  <option key={v} value={v}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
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
          <div className="chips">
            <button type="submit" disabled={busy || !title.trim()}>
              {busy ? '创建中…' : '新建并进入'}
            </button>
            <button type="button" className="ghost" onClick={() => setCreating(false)}>
              取消
            </button>
          </div>
        </form>
      )}
      {!creating && !list.data && !list.error && <p className="skel">加载中…</p>}
      {rows.length === 0 && list.data && (
        <Empty title="还没有研究会话">点右上角「直接对话」，写清你想让它研究什么。</Empty>
      )}
      <div className="grid cols-2">
        {rows.map((s) => (
          <div key={s.id} className="card case" role="button" tabIndex={0} onClick={() => onOpen(s.id)} onKeyDown={(e) => e.key === 'Enter' && onOpen(s.id)}>
            <div className="chips">
              {s.active_turn ? <span className="badge run"><span className="dot pulse" /> 执行中</span> : <span className="badge neutral">{s.status}</span>}
              <span className="badge neutral">{s.profile}</span>
            </div>
            <h3>{s.title}</h3>
            <div className="foot">
              <span className="mono">{s.id}</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

function FinhackPage({ title, intro, path }: { title: string; intro: string; path: string }): ReactNode {
  const q = useApi<unknown>(path)
  return (
    <div>
      <PageHead title={title} sub={intro} />
      <ErrorNote error={q.error} />
      {q.error && <p className="muted">数据取自 finhack 自带 HTTP 服务；不可达时在 finhack 项目目录执行 <code>finhack server run</code>。</p>}
      {q.data !== null && <DataTable data={q.data} />}
      {q.data === null && !q.error && <JsonView data={null} />}
    </div>
  )
}

// ---------------------------------------------------------------- 外壳
const NAV: { to: string; label: string; icon: string; group?: string }[] = [
  { to: '/', label: '概览', icon: 'home' },
  { to: '/studies', label: '研究记录', icon: 'layers' },
  { to: '/topics', label: '问题', icon: 'search' },
  { to: '/tasks', label: '任务库', icon: 'tasks' },
  { to: '/cases', label: '案例', icon: 'cases' },
  { to: '/capabilities', label: '它能做什么', icon: 'spark' },
  { to: '/sessions', label: '直接对话', icon: 'chat', group: '自由研究' },
  { to: '/backtests', label: '回测', icon: 'table', group: 'finhack 原始数据' },
  { to: '/factors', label: '因子', icon: 'sigma' },
  { to: '/data', label: '数据源', icon: 'database' },
  { to: '/cost', label: '成本', icon: 'activity', group: '系统' },
  { to: '/schedules', label: '定时任务', icon: 'clock', group: '系统' },
  { to: '/lessons', label: '教训', icon: 'book', group: '系统' },
  { to: '/bench', label: '基准', icon: 'sigma', group: '系统' },
  { to: '/settings', label: '设置', icon: 'shield', group: '系统' },
]

export default function App(): ReactNode {
  const [path, navigate] = useHashRoute()
  const [theme, toggleTheme] = useTheme()
  const [tok, setTok] = useState(token())
  const [lastPage, setLastPage] = useState('/')
  const health = useApi<Health>('/api/qm/health')
  const live = usePolling<{ runs: Launch[] }>('/api/qm/task-runs', 15000)
  const running = (live.data?.runs ?? []).filter((x) => x.running).length
  const runRoute = path.match(/^\/runs\/([A-Za-z0-9_-]{1,80})$/)
  const compareRoute = path.startsWith('/compare')
  const page = runRoute ? null : path
  useEffect(() => {
    if (page && page !== lastPage) setLastPage(page)
  }, [page, lastPage])
  const session = page ? page.match(/^\/session\/(.+)$/) : undefined
  const openRun = (slug: string) => navigate(`/runs/${encodeURIComponent(slug)}`)
  const backFromRun = () => navigate(lastPage)
  const backFromSession = () => navigate('/sessions')
  return (
    <div className="shell">
      <aside>
        <div className="brand" role="button" tabIndex={0} onClick={() => navigate('/')} onKeyDown={(e) => e.key === 'Enter' && navigate('/')} style={{ cursor: 'pointer' }}>
          <span className="logomark">Q</span>
          <span>
            <b>QuantMan</b>
            <span className="tag">量化研究智能体</span>
          </span>
        </div>
        <nav className="nav">
          {NAV.map((n, i) => (
            <div key={n.to}>
              {/* 分组标题只在变化时渲染一次：同一个组里有三个条目时，此前会重复三遍 */}
              {n.group && n.group !== NAV[i - 1]?.group && <div className="group">{n.group}</div>}
              <a href={`#${n.to}`} className={(page ?? lastPage) === n.to ? 'active' : ''}>
                <Icon name={n.icon} size={16} />
                {n.label}
                {n.to === '/tasks' && running > 0 && <span className="count">{running} 在跑</span>}
              </a>
            </div>
          ))}
        </nav>
        <div className="side-foot">
          <div className="row">
            <span>
              v{health.data?.version ?? '…'} · powered by <span className="powered">loadn</span>
            </span>
            <button type="button" className="ghost small" onClick={toggleTheme} title="切换明暗主题">
              <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={14} />
            </button>
          </div>
          <details>
            <summary className="muted" style={{ cursor: 'pointer' }}>
              访问令牌
            </summary>
            <form
              className="token"
              onSubmit={(e) => {
                e.preventDefault()
                setToken(tok)
                location.reload()
              }}
            >
              <input value={tok} onChange={(e) => setTok(e.target.value)} placeholder="远程访问时填写" type="password" autoComplete="new-password" style={{ width: '100%', marginTop: 6 }} />
            </form>
          </details>
        </div>
      </aside>
      <main>
        {compareRoute ? (
          <ComparePage />
        ) : runRoute ? (
          <RunPage key={runRoute[1]} slug={runRoute[1]} onBack={backFromRun} />
        ) : session ? (
          <SessionView key={session[1]} sid={decodeURIComponent(session[1])} onBack={backFromSession} />
        ) : page === '/' ? (
          <HomePage onNavigate={navigate} onOpen={openRun} />
        ) : page === '/studies' ? (
          <StudiesPage onOpen={(href) => { location.hash = href.replace(/^#/, '') }} />
        ) : page === '/topics' ? (
          <TopicsPage onOpen={openRun} />
        ) : page === '/tasks' ? (
          <TasksPage onOpen={openRun} />
        ) : page === '/cases' ? (
          <CasesPage onOpen={openRun} />
        ) : page === '/capabilities' ? (
          <CapabilitiesPage />
        ) : page === '/sessions' ? (
          <Sessions onOpen={(id) => navigate(`/session/${encodeURIComponent(id)}`)} />
        ) : page === '/backtests' ? (
          <FinhackPage title="回测" intro="自建 finhack 项目里的回测结果（只读，finhack 自带服务的原始返回）。" path="/api/qm/finhack/backtests" />
        ) : page === '/factors' ? (
          <FinhackPage title="因子" intro="已计算的因子与覆盖情况（只读）。" path="/api/qm/finhack/factors" />
        ) : page === '/data' ? (
          <FinhackPage title="数据源" intro="行情与基础数据的覆盖情况（只读）。各市场有什么、多少行，见「它能做什么 → 数据地图」。" path="/api/qm/finhack/data_coverage" />
        ) : page === '/cost' ? (
          <CostPage />
        ) : page === '/schedules' ? (
          <SchedulesPage />
        ) : page === '/lessons' ? (
          <LessonsPage onOpen={openRun} />
        ) : page === '/bench' ? (
          <BenchPage onOpen={openRun} />
        ) : page === '/settings' ? (
          <SettingsPage />
        ) : (
          <div>
            <PageHead title="页面不存在" sub="侧栏里没有这个入口。" />
            <Empty title="没有这个页面">
              <button type="button" className="secondary" onClick={() => navigate('/')}>
                回概览
              </button>
            </Empty>
          </div>
        )}
      </main>
    </div>
  )
}
