// 外壳：侧栏导航 + 路由（hash）。
//
// 导航按「用户关心的对象」分组，只有十个入口——
//   概览 ｜ 研究：任务库（模板）/ 直接对话（一问一答）/ 研究记录（结果：全部记录 · 案例 · 按问题三种看法）/ 教训
//        ｜ 能力：它能做什么 / 基准 ｜ 系统：定时任务 / 成本 / 设置
// 此前十四个入口平铺：研究记录、案例、问题摆的是同一批研究的三个切面；内置引擎的原始记录（回测 / 因子 / 数据源）
// 占着一整组——用户看不懂它们是什么、该点哪个。
//
// 详情有四种，共用统一详情头（ui.tsx 的 DetailHead）：研究 #/runs/<slug>、对话 #/session/<sid>、问题 #/topics/<key>、
// 对比 #/compare。返回按钮回来源页（文案就是来源页的名字）。旧的 #/backtests /#/factors /#/raw/data 落到「它能做什么」页尾的
// 原始记录区——那是排错用的引擎内部状态，不再配一级入口。
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, type Health, type Session, post, setToken, token, useUnauthorized } from './api'
import { SessionView } from './session'
import { CapabilitiesPage, type RawId } from './capabilities'
import { HomePage } from './home'
import { Icon } from './icons'
import { TasksPage } from './tasks'
import { Empty, ErrorNote, PageHead, isSystemSession, useApi, useHashRoute, usePolling, useTheme } from './ui'
import type { Launch } from './types'
import { RunPage } from './runs'
import { CostPage } from './cost'
import { SchedulesPage } from './schedules'
import { DataPage } from './data'
import { FilesPage } from './files'
import { LessonsPage } from './lessons'
import { BenchPage } from './bench'
import { TopicPage } from './topics'
import { SettingsPage } from './settings'
import { ComparePage } from './compare'
import { StudiesPage, type StudyView } from './studies'

// ---------------------------------------------------------------- 直接对话（新建 + 历史列表）
const PROFILES = [
  ['quant-researcher', '量化研究员（缺省：带 QuantMan 的研究工作流与 17 个工具）'],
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
        <Empty title="还没有对话">点右上角「直接对话」，写清你想让它研究什么。</Empty>
      )}
      <div className="card-grid">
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

// ---------------------------------------------------------------- 外壳
const NAV: { to: string; label: string; icon: string; group?: string }[] = [
  { to: '/', label: '概览', icon: 'home' },
  { to: '/tasks', label: '任务库', icon: 'tasks', group: '研究' },
  { to: '/sessions', label: '直接对话', icon: 'chat' },
  { to: '/studies', label: '研究记录', icon: 'layers' },
  { to: '/lessons', label: '教训', icon: 'book' },
  { to: '/data', label: '数据', icon: 'database', group: '数据与文件' },
  { to: '/files', label: '文件', icon: 'file' },
  { to: '/capabilities', label: '它能做什么', icon: 'spark', group: '能力' },
  { to: '/bench', label: '基准', icon: 'sigma' },
  { to: '/schedules', label: '定时任务', icon: 'clock', group: '系统' },
  { to: '/cost', label: '成本', icon: 'activity' },
  { to: '/settings', label: '设置', icon: 'shield' },
]

/** 旧地址 → 「它能做什么」页尾先展开的那一块原始记录（地址不变，刷新还在）。
 *  `#/data` 原来也指这里的引擎原始记录，2026-12-21 起让给了「数据」页；那一块挪到 `#/raw/data`。 */
const LEGACY_RAW: Record<string, RawId> = { '/backtests': 'backtests', '/factors': 'factors', '/raw/data': 'data' }

/** 返回按钮与侧栏高亮用的页名：入口页 + 研究记录的两种看法（它们不是侧栏入口，但是合法的来源页）。 */
const LABELS: Record<string, string> = {
  ...Object.fromEntries(NAV.map((n) => [n.to, n.label])),
  '/cases': '案例',
  '/topics': '按问题',
}

/** 侧栏该高亮哪个入口：案例与按问题高亮「研究记录」，其余按路径。 */
function navKeyOf(path: string): string {
  return path === '/cases' || path === '/topics' ? '/studies' : path
}

const decode = (s: string): string => {
  try {
    return decodeURIComponent(s)
  } catch {
    return s
  }
}

/** 401 的门：没有可用令牌时整块主区换成它——以前只有侧栏脚一行「请求失败：…」，用户以为「登录上去就 401」。 */
function AuthGate({ tok, setTok }: { tok: string; setTok: (s: string) => void }): ReactNode {
  const [show, setShow] = useState(false)
  const save = (e: FormEvent) => {
    e.preventDefault()
    setToken(tok.trim())
    location.reload()
  }
  return (
    <div className="authgate" data-testid="auth-gate">
      <div className="card authgate-card">
        <h2>需要访问令牌</h2>
        <p>
          远程打开这台控制面要带访问令牌。这个浏览器里没有存，或者存的已失效——所以每个接口都回 401。
        </p>
        <ol>
          <li>
            在跑着 QuantMan 的那台机器上取令牌：<code>cat ~/.quantman/var/server_token</code>（或 <code>helmopc-web token show</code>
            ）。不是你部署的，就找部署它的人要。
          </li>
          <li>粘贴到下面，保存后页面自动刷新。令牌只保存在这台浏览器的本地存储里，不经过任何第三方。</li>
        </ol>
        <form className="token authgate-form" onSubmit={save}>
          <input
            value={tok}
            onChange={(e) => setTok(e.target.value)}
            placeholder="粘贴访问令牌"
            type={show ? 'text' : 'password'}
            autoComplete="off"
            autoFocus
            aria-label="访问令牌"
          />
          <button type="button" className="ghost small" onClick={() => setShow(!show)}>
            {show ? '隐藏' : '显示'}
          </button>
          <button type="submit" className="primary" disabled={!tok.trim()}>
            保存并刷新
          </button>
        </form>
        <p className="muted">令牌只对这一台控制面有效；换了网络、浏览器或隐身窗口要重新填一次，控制面重装或换了数据根要重新取。</p>
      </div>
    </div>
  )
}

export default function App(): ReactNode {
  const [path, navigate] = useHashRoute()
  const [theme, toggleTheme] = useTheme()
  const [tok, setTok] = useState(token())
  const denied = useUnauthorized()
  // 来源页：只记列表页，不记详情页——从问题详情点进某次研究，返回的是问题列表，不是又一层返回。
  // 空串 = 还没有来源（直接打开的深链、刷新过的详情页）：这时返回按钮回该类详情的缺省列表，而不是概览
  const [lastPage, setLastPage] = useState('')
  const health = useApi<Health>('/api/qm/health')
  const live = usePolling<{ runs: Launch[] }>('/api/qm/task-runs', 15000)
  const running = (live.data?.runs ?? []).filter((x) => x.running).length
  const runRoute = path.match(/^\/runs\/([A-Za-z0-9_-]{1,80})$/)
  const sessionRoute = path.match(/^\/session\/(.+)$/)
  const topicRoute = path.match(/^\/topics\/(.+)$/)
  const compareRoute = path === '/compare' || path.startsWith('/compare?')
  const legacyRaw = LEGACY_RAW[path]
  const isDetail = Boolean(runRoute || sessionRoute || topicRoute || compareRoute)
  const page = isDetail ? null : legacyRaw ? '/capabilities' : path
  const studyView: StudyView | null = path === '/studies' ? 'all' : path === '/cases' ? 'cases' : path === '/topics' ? 'topics' : null
  useEffect(() => {
    if (page && page !== lastPage) setLastPage(page)
  }, [page, lastPage])
  const activeKey = navKeyOf(isDetail ? lastPage || (sessionRoute ? '/sessions' : '/studies') : (page ?? lastPage) || '/')
  const openRun = (slug: string) => navigate(`/runs/${encodeURIComponent(slug)}`)
  /** 回来源页；直接打开的深链没有来源，回缺省的那个列表。 */
  const backTo = (fallback: string) => {
    const to = LABELS[lastPage] ? lastPage : fallback
    return { label: LABELS[to], onClick: () => navigate(to) }
  }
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
              <a href={`#${n.to}`} className={activeKey === n.to ? 'active' : ''} aria-current={activeKey === n.to ? 'page' : undefined}>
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
              {denied
                ? '需要访问令牌'
                : `v${health.data?.version ?? '…'} · powered by`}{!denied && ' '}
              {!denied && <span className="powered">HelmOPC</span>}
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
        {denied ? (
          <AuthGate tok={tok} setTok={setTok} />
        ) : compareRoute ? (
          <ComparePage back={backTo('/studies')} />
        ) : runRoute ? (
          <RunPage key={runRoute[1]} slug={runRoute[1]} back={backTo('/studies')} />
        ) : topicRoute ? (
          <TopicPage key={topicRoute[1]} topicKey={decode(topicRoute[1])} back={backTo('/topics')} onOpen={openRun} />
        ) : sessionRoute ? (
          <SessionView key={sessionRoute[1]} sid={decode(sessionRoute[1])} back={backTo('/sessions')} />
        ) : studyView ? (
          <StudiesPage key={studyView} view={studyView} onOpen={openRun} />
        ) : page === '/' ? (
          <HomePage onNavigate={navigate} onOpen={openRun} />
        ) : page === '/tasks' ? (
          <TasksPage onOpen={openRun} />
        ) : page === '/capabilities' ? (
          <CapabilitiesPage raw={legacyRaw} />
        ) : page === '/sessions' ? (
          <Sessions onOpen={(id) => navigate(`/session/${encodeURIComponent(id)}`)} />
        ) : page === '/cost' ? (
          <CostPage />
        ) : page === '/schedules' ? (
          <SchedulesPage />
        ) : page === '/lessons' ? (
          <LessonsPage onOpen={openRun} />
        ) : page === '/data' ? (
          <DataPage />
        ) : page === '/files' ? (
          <FilesPage />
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
