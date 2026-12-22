// 共用的小件：取数与路由的 hook、主题、领域标签、门禁徽标、时间与数字的格式、页面头、空状态、模态。
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, get } from './api'
import { Icon } from './icons'
import type { EndpointError, RunSummary } from './types'

// ---------------------------------------------------------------- hook
export function useHashRoute(): [string, (p: string) => void] {
  const [path, setPath] = useState(() => location.hash.replace(/^#/, '') || '/')
  useEffect(() => {
    const h = () => setPath(location.hash.replace(/^#/, '') || '/')
    window.addEventListener('hashchange', h)
    return () => window.removeEventListener('hashchange', h)
  }, [])
  return [path, (p) => void (location.hash = p)]
}

export function useApi<T>(path: string | null, deps: unknown[] = []): {
  data: T | null
  error: string
  reload: () => void
} {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const seq = useRef(0)
  const [tick, setTick] = useState(0)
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
  }, [path, tick, ...deps])
  return { data, error, reload: () => setTick((n) => n + 1) }
}

/** 定时重取（轮询）。首次立即取；组件卸载时停。`reload` 立刻重取（删掉一行后不等下一个周期）。 */
export function usePolling<T>(path: string | null, ms: number): { data: T | null; error: string; reload: () => void } {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    if (!path) return
    let timer: number | undefined
    const tick = async () => {
      let halted = false
      try {
        const d = await get<T>(path)
        if (alive.current) {
          setData(d)
          setError('')
        }
      } catch (e: unknown) {
        if (alive.current) setError(e instanceof ApiError ? e.message : String(e))
        // 401 = 没有可用令牌：停轮询（存好令牌会整页刷新，轮询随之重来）。
        // 不停的话一个开着没人管的页面每 15 秒打一轮 401——2026-12-15 实测几分钟 90 个。
        halted = e instanceof ApiError && e.status === 401
      } finally {
        if (alive.current && !halted) timer = window.setTimeout(() => void tick(), ms)
      }
    }
    void tick()
    return () => {
      alive.current = false
      if (timer) window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, tick])
  return { data, error, reload: () => setTick((n) => n + 1) }
}

// ---------------------------------------------------------------- 主题
const THEME_KEY = 'quantman.theme'

export function useTheme(): [string, () => void] {
  const [theme, setTheme] = useState(() => {
    const saved = localStorage.getItem(THEME_KEY)
    return saved === 'dark' || saved === 'light' ? saved : matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  })
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem(THEME_KEY, theme)
  }, [theme])
  return [theme, () => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))]
}

// ---------------------------------------------------------------- 领域与徽标
export const DOMAIN_LABELS: Record<string, string> = {
  options: '期权',
  futures: '期货与 CTA',
  'equity-factor': '股票因子',
  'equity-timing': '择时与市场',
  portfolio: '组合与配置',
  volatility: '波动率',
  funds: '基金与可转债',
  macro: '宏观与固收',
  'cross-asset': '跨资产',
  ops: '数据与复核',
}
export const DOMAIN_ORDER = Object.keys(DOMAIN_LABELS)

// 任务卡的「需要」：写用户要准备什么，不写内部组件的品牌——内置回测引擎（finhack）只是工具箱里的一件，
// 界面上按它的角色称呼它（装没装、去哪装，见 docs/install.md 与 quantman doctor）。
export const NEED_LABELS: Record<string, string> = {
  market: '行情目录',
  'analysis-python': '分析解释器',
  panel: 'A 股面板',
  finhack: '内置回测引擎',
  unitrader: '账户网关',
  'options-data': '期权行情库',
  delisted: '含退市股的行情',
  'hub-tables': '数据中枢的基础表',
  'global-market': '外汇 / 加密 / 可转债',
}
// 需要用户自备的依赖（开源行情 + 数值栈之外的）：任务卡上用提醒色，鼠标放上去写明要准备什么
export const NEED_SELF_PROVIDED: Record<string, string> = {
  delisted: '含退市股的行情与上市 / 退市日期表（数据中枢；开源日线只有现在还在的股票）',
  'hub-tables': '数据中枢的基础表（基金、期货逐合约、宏观利率等；开源数据没有）',
  'global-market': '外汇 / 加密 / 可转债等开源数据没有接入的行情（数据中枢）',
  panel: 'A 股面板（私有数据中枢，需自备）',
  'options-data': '期权行情库（需 tushare 令牌采集）',
  unitrader: '账户网关（本机需有）',
  finhack: '内置回测引擎的环境（自建，或用自带它的镜像）',
}
export const WRITE_LABELS: Record<string, string> = {
  workspace: '只写研究工作区',
  'finhack-project': '会写引擎的项目目录',
  'read-only': '只读',
}

export function domainLabel(key: string): string {
  return DOMAIN_LABELS[key] ?? key
}

export function DomainChip({ domain }: { domain: string }): ReactNode {
  return <span className={`chip ${domain}`}>{domainLabel(domain)}</span>
}

/** 过门禁且没被作废。verdict 字段老后端可能缺，一律按字符串兜底（页面不因为一个字段崩掉）。 */
export function isPass(run: { verdict?: string | null; invalidated?: boolean | null }): boolean {
  return String(run?.verdict ?? '').startsWith('通过') && !run?.invalidated
}

/** 端点拒绝的原因→徽标文案：一眼看出是密钥、欠费还是连不上，不用点进去翻日志 */
const ENDPOINT_LABEL: Record<string, string> = {
  auth: '密钥无效', forbidden: '无权限', quota: '欠费', not_found: '地址不对', rate_limited: '被限流',
  unreachable: '连不上端点', server: '端点报错', other: '端点报错',
}

export function VerdictBadge({ run }: { run: Pick<RunSummary, 'verdict' | 'running' | 'invalidated'> & { waiting?: unknown; degenerate?: unknown; endpoint_error?: EndpointError | null } }): ReactNode {
  if (run.invalidated) return <span className="badge fail">已作废</span>
  if (run.running) return <span className="badge run">进行中</span>
  if (run.degenerate) return <span className="badge fail" title="引擎报了成功，其实没做出研究：乱码或空转收工">输出退化</span>
  if (run.waiting) return <span className="badge warn" title="研究员停下来等你回答一个只有你能定的问题">等你回答</span>
  if (run.endpoint_error) {
    const e = run.endpoint_error
    return <span className="badge fail" title={`${e.status} ${e.detail}`.trim()}>{ENDPOINT_LABEL[e.kind] ?? '端点拒绝'}</span>
  }
  const v = String(run.verdict ?? '')
  if (v.startsWith('通过')) return <span className="badge pass">门禁通过</span>
  if (v.startsWith('不通过')) return <span className="badge fail" title={v}>未过门禁</span>
  return <span className="badge neutral" title="旧工作区没落盘门禁记录；可在命令行运行 quantman gate check 现算">未记录门禁</span>
}

// ---------------------------------------------------------------- 格式
export function ago(iso: string, now: number = Date.now()): string {
  if (!iso) return ''
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return iso
  const s = Math.max(0, (now - t) / 1000)
  if (s < 45) return '刚刚'
  if (s < 3600) return `${Math.round(s / 60)} 分钟前`
  if (s < 86400) return `${Math.round(s / 3600)} 小时前`
  if (s < 86400 * 2) return '昨天'
  if (s < 86400 * 30) return `${Math.round(s / 86400)} 天前`
  return iso.slice(5, 16).replace('T', ' ')
}

export function when(iso: string): string {
  return iso ? iso.slice(5, 16).replace('T', ' ') : '—'
}

export function fmtDur(sec: number): string {
  if (!sec || sec < 1) return '—'
  if (sec < 60) return `${Math.round(sec)} 秒`
  const m = Math.floor(sec / 60)
  if (m < 60) return `${m} 分 ${Math.round(sec % 60)} 秒`
  return `${Math.floor(m / 60)} 小时 ${m % 60} 分`
}

export function fmtTokens(n: number): string {
  if (!n) return '0'
  return n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n)
}

export function fmtRows(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  if (n >= 1e8) return `${(n / 1e8).toFixed(1)} 亿`
  if (n >= 1e4) return `${(n / 1e4).toFixed(n >= 1e6 ? 0 : 1)} 万`
  return String(n)
}

/** 任务书正文的第一句「研究问题」给卡片当简介。 */
export function briefOf(body: string, max = 110): string {
  const m = body.match(/研究问题[:：]\s*([\s\S]*?)(?:\n\n|$)/)
  const s = (m ? m[1] : body).replace(/\s+/g, ' ').trim()
  return s.length > max ? `${s.slice(0, max - 1)}…` : s
}

// ---------------------------------------------------------------- 详情页头
/**
 * 详情页的统一头部：返回（回来源列表）→ 对象类型 / 领域 / 状态 / 操作 → 标题 → 元信息。
 *
 * 为什么要有它：此前四种详情各画各的——研究详情有返回有元信息、对话详情写死「← 研究会话」（那个页面早已改名）、
 * 问题详情根本没有路由（列表页里的一个内联状态，刷新即丢）、标题两种字号。同一个产品里像是四套东西。
 * 对象类型用一枚徽标点明（研究 / 对话 / 问题 / 对比），用户不必先搞懂「我点开的算哪一类」。
 */
export type DetailKind = 'run' | 'session' | 'topic' | 'compare' | 'task'

const KIND_LABEL: Record<DetailKind, string> = { run: '研究', session: '对话', topic: '问题', compare: '对比', task: '任务书' }
const KIND_ICON: Record<DetailKind, string> = { run: 'file', session: 'chat', topic: 'search', compare: 'layers', task: 'tasks' }
const KIND_TITLE: Record<DetailKind, string> = {
  run: '一次研究：任务书或一句话驱动，无人值守，跑完由门禁裁决',
  session: '一段对话：一问一答，过程实时流式',
  topic: '一个研究问题：它的全部尝试放在一处',
  compare: '几次研究并排看',
  task: '一份任务书：写好的研究模板，下发后成为一次研究',
}

export function KindBadge({ kind }: { kind: DetailKind }): ReactNode {
  return (
    <span className="badge kind" data-kind={kind} data-testid="detail-kind" title={KIND_TITLE[kind]}>
      <Icon name={KIND_ICON[kind]} size={12} /> {KIND_LABEL[kind]}
    </span>
  )
}

/** 返回按钮的文案是来源页的名字（「← 任务库」），而不是含糊的「返回」——从哪来回哪去，一眼知道会回到哪。 */
export function BackButton({ label, onClick }: { label: string; onClick: () => void }): ReactNode {
  return (
    <button type="button" className="ghost small back" onClick={onClick}>
      ← {label}
    </button>
  )
}

export function DetailHead({ back, kind, badges, title, meta, actions }: {
  back: { label: string; onClick: () => void }
  kind: DetailKind
  badges?: ReactNode
  title: ReactNode
  /** 元信息行：时间 / 耗时 / 步数 / 花费……每项自成一格，换行时整格走。 */
  meta?: ReactNode[]
  /** 右上角的页面级操作（导出 / 下发……）。 */
  actions?: ReactNode
}): ReactNode {
  return (
    <header className="detail-head">
      <div className="top">
        <BackButton label={back.label} onClick={back.onClick} />
        <KindBadge kind={kind} />
        {badges}
        <span className="grow" />
        {actions}
      </div>
      <h1>{title}</h1>
      {meta && meta.length > 0 && (
        <div className="meta">
          {meta.map((m, i) => (
            <span key={i}>{m}</span>
          ))}
        </div>
      )}
    </header>
  )
}

// ---------------------------------------------------------------- 系统会话
/**
 * 平台自己起的守护会话（心跳巡检、定时任务投递）不是用户的研究，混进「研究记录」和「直接对话」里
 * 就是纯噪声——实测本机 54 个会话全是「🫀 心跳巡检」，用户点开这一页只看到一堆一模一样的卡片。
 *
 * 判定规则只有一条，写在这里而不是散在各页：标题命中 /心跳|heartbeat|巡检/i。
 * 不用 `next_wake` 判——它只挂在「下一个要跑的那一个」上，其余 53 个已投递的会话没有这个字段。
 * 页面上留「显示系统会话」的开关，规则对用户可见，不搞魔法。
 */
export function isSystemSession(s: { title?: string; next_wake?: unknown }): boolean {
  return /心跳|heartbeat|巡检/i.test(s.title ?? '')
}

// ---------------------------------------------------------------- 版面小件
export function PageHead({ title, sub, right }: { title: string; sub?: string; right?: ReactNode }): ReactNode {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p>{sub}</p>}
      </div>
      {right && <div className="chips">{right}</div>}
    </div>
  )
}

export function Section({ title, sub, children, right }: { title: string; sub?: string; children: ReactNode; right?: ReactNode }): ReactNode {
  return (
    <section className="section">
      <div className="section-head">
        <h2>
          {title}
          {sub && <span className="sub"> · {sub}</span>}
        </h2>
        {right}
      </div>
      {children}
    </section>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }): ReactNode {
  return (
    <div className="empty">
      <b>{title}</b>
      {children && <div>{children}</div>}
    </div>
  )
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }): ReactNode {
  return (
    <div className="modal" onClick={onClose}>
      <div className="box" style={wide ? { width: 'min(920px, 100%)' } : undefined} onClick={(e) => e.stopPropagation()}>
        <h2>{title}</h2>
        {children}
      </div>
    </div>
  )
}

export function ErrorNote({ error }: { error: string }): ReactNode {
  return error ? <p className="error">请求失败：{error}</p> : null
}

/** 拦截表单提交的默认行为（页面不刷新）。 */
export function submitOf(fn: () => void) {
  return (e: FormEvent) => {
    e.preventDefault()
    fn()
  }
}
