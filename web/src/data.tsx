// 数据：数据根里有哪些数据集、到哪一天、哪个代码掉队了；下载任务下什么、多久下一次、上次跑得怎么样。
//
// 此前数据各看各的（开源日线一个命令、期权一个命令、自己放进数据根的文件没人管），下载只有按次敲参数的命令。
// 这一页把它们合成两个页签：数据集（看、体检、删进回收站）与下载任务（建、改、立即跑、定时、看历史）。
// finhack 数据中枢不是一个要「同步」的数据源：它是一个配置项，行情经配置只读直达——逐市场一行，能看、能体检，不能删。
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, del, get, patch, post } from './api'
import { fmtBytes } from './files'
import { Icon } from './icons'
import { Empty, ErrorNote, Modal, PageHead, usePolling } from './ui'

type Dataset = {
  id: string
  kind: 'open' | 'options' | 'file' | 'cache' | 'hub'
  name?: string
  market?: string
  path?: string
  // 有些条目没有行数 / 代码数（数据中枢的基础表、只给元数据的分钟线市场）：一律按「没有」显示，不能因为缺字段整页报错
  rows?: number | null
  codes?: number | null
  range?: [string, string] | null
  columns?: string[]
  size?: number
  updated?: string
  stale_codes?: number
  synthetic?: boolean            // 示例 / 基准用的合成行情（不是真实行情）：徽标与说明都换
  stale_examples?: string[]
  by_exchange?: Record<string, number>
  years?: [string, string] | null
  freqs?: Record<string, { years?: [string, string] | null; files?: number; rows?: number | null; per_code_csv_years?: [string, string] }>
  tables?: number | null
  // 数据中枢（只读）：能不能体检、这次读没读到最新一年分片、读不了 / 体检不了的原因
  auditable?: boolean
  sampled?: boolean
  sample_note?: string
  audit_note?: string
  deletable: boolean
  note?: string
}
type Run = { status: string; rows?: number; up_to_date?: number; finished?: string; trigger?: string; error?: string; seconds?: number }
type Job = {
  id: string
  title?: string
  source: 'open' | 'options'
  market?: string
  codes?: string[]
  exchanges?: string[]
  start: string
  end?: string
  adjust?: string
  cadence: string
  at?: string
  enabled: boolean
  notes?: string
  last?: Run | null
  running?: boolean
  due?: boolean
  next_due?: string | null
  broken?: string
}
type Catalog = {
  available: boolean
  reason?: string
  datasets: Dataset[]
  errors: { path: string; error: string }[]
  jobs: Job[]
  trash: { id: string; original: string; deleted_at?: string; size?: number }[]
}
type Detail = {
  dataset: Dataset
  head: Record<string, string | null>[]
  per_code?: { code: string; first: string; last: string; rows: number }[]
  nulls?: Record<string, number>
  note?: string
  tables?: { name: string; rows: number | null; cols: number; desc?: string }[]
}
type Audit = { dataset: string; issues: { kind?: string; level?: string; detail?: string }[]; summary: Record<string, number | string>; range?: string[]; rows?: number; codes?: number; note?: string }

const KIND: Record<string, string> = { open: '开源日线', options: '期权行情', file: '用户文件', cache: '缓存', hub: '数据中枢' }
const MARKETS: [string, string][] = [['cn_index', 'A股指数'], ['cn_stock', 'A股个股'], ['cn_fund', '场内基金'], ['cn_future', '国内期货'], ['hk_stock', '港股'], ['us_stock', '美股']]
const EXCHANGES = ['SSE', 'SZSE', 'CFFEX', 'SHFE', 'DCE', 'CZCE', 'INE', 'GFEX']

function when(iso: string | null | undefined): string {
  return iso ? iso.slice(0, 16).replace('T', ' ') : '—'
}

function statusBadge(run: Run | null | undefined): ReactNode {
  if (!run) return <span className="muted small">还没跑过</span>
  const cls = run.status === 'ok' ? 'ok' : run.status === 'partial' ? 'warn' : 'bad'
  return (
    <span className={`badge ${cls}`} title={run.error ?? ''}>
      {run.status === 'ok' ? '成功' : run.status === 'partial' ? '部分失败' : run.status === 'lost' ? '没留下结果' : '失败'}
    </span>
  )
}

export function DataPage(): ReactNode {
  const [tab, setTab] = useState<'datasets' | 'jobs'>('datasets')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const cat = usePolling<Catalog>('/api/qm/datasets', 15000)
  const data = cat.data
  const restore = async (id: string) => {
    setError('')
    try {
      await post('/api/qm/files/restore', { id })
      cat.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    }
  }

  return (
    <div>
      <PageHead
        title="数据"
        sub="数据根里有哪些数据、到哪一天、谁掉队了；finhack 数据中枢只读直达。要下的数据存成任务，到点自己拉。删数据集进回收站，能恢复。"
      />
      <ErrorNote error={error || cat.error} />
      {notice && (
        <p className="notice ok" onClick={() => setNotice('')} style={{ cursor: 'pointer', marginBottom: 12 }}>{notice}（点一下关掉）</p>
      )}
      <nav className="tabs" style={{ marginTop: 4, borderBottom: '1px solid var(--line)' }} data-testid="data-tabs">
        <button type="button" className={tab === 'datasets' ? 'on' : ''} onClick={() => setTab('datasets')}>
          数据集 <span className="n">{data?.datasets.length ?? '…'}</span>
        </button>
        <button type="button" className={tab === 'jobs' ? 'on' : ''} onClick={() => setTab('jobs')} data-testid="data-tab-jobs">
          下载任务 <span className="n">{data?.jobs.length ?? 0}</span>
        </button>
      </nav>

      {tab === 'datasets' ? (
        <DatasetsTab data={data} loading={Boolean(cat.error) && !data} onError={setError} onChanged={() => cat.reload()}
          onTrash={restore} />
      ) : (
        <JobsTab jobs={data?.jobs ?? []} ready={Boolean(data)} onError={setError} onNotice={setNotice} onChanged={() => cat.reload()} />
      )}
    </div>
  )
}

function DatasetsTab(props: { data: Catalog | null; loading: boolean; onError: (e: string) => void; onChanged: () => void; onTrash: (id: string) => Promise<void> }): ReactNode {
  const { data, onError } = props
  const [openId, setOpenId] = useState<string | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [audit, setAudit] = useState<Audit | null>(null)
  const [busy, setBusy] = useState('')

  useEffect(() => {
    let alive = true
    setDetail(null)
    // 只在换了数据集时清体检结果：runAudit 是先 setAudit 再 setOpenId，这里无条件清空会把刚拿到的结果抹掉
    // （2026-12-22 净室实测：没先点过「查看」的行直接点「体检」，请求成功了、结果永远不显示）
    setAudit((a) => (a && a.dataset === openId ? a : null))
    if (!openId) return
    get<Detail>(`/api/qm/datasets/detail?id=${encodeURIComponent(openId)}&rows=12`)
      .then((d) => alive && setDetail(d))
      .catch((e: unknown) => alive && onError(e instanceof ApiError ? e.message : String(e)))
    return () => { alive = false }
  }, [openId, onError])

  const runAudit = async (id: string) => {
    setBusy(id)
    props.onError('')
    try {
      setAudit(await post<Audit>('/api/qm/datasets/audit', { id }))
      setOpenId(id)
    } catch (err) {
      props.onError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy('')
    }
  }

  const remove = async (d: Dataset) => {
    if (!confirm(`把数据集「${d.id}」移进回收站？（能恢复）`)) return
    setBusy(d.id)
    props.onError('')
    try {
      await post('/api/qm/datasets/remove', { id: d.id })
      if (openId === d.id) setOpenId(null)
      props.onChanged()
    } catch (err) {
      props.onError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy('')
    }
  }

  if (!data) return <Empty title={props.loading ? '没读出来' : '加载中…'} />
  if (!data.available) {
    return (
      <Empty title="数据集这一段看不了">
        {data.reason}
        <div className="muted small" style={{ marginTop: 8 }}>下载任务照常能建、能跑；装上数值栈以后这里就能列出数据集。</div>
      </Empty>
    )
  }
  return (
    <>
      {data.datasets.length === 0 ? (
        <Empty title="还没有数据">
          到「下载任务」页签建一个（比如沪深 300 的日线），或把 CSV / parquet 放到数据根的 data/ 下、或在「文件」页传进去。
          <div className="muted small" style={{ marginTop: 8 }}>
            有 finhack 数据中枢的机器（quantman init --finhack-market 挂接过）这里会逐市场列出来。
          </div>
        </Empty>
      ) : (
        <div className="table-wrap" style={{ marginTop: 14 }}>
          <table data-testid="data-datasets">
            <thead>
              <tr>
                <th>数据集</th>
                <th style={{ textAlign: 'right' }}>行数</th>
                <th>覆盖</th>
                <th style={{ textAlign: 'right' }}>大小</th>
                <th>更新</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {data.datasets.map((d) => (
                <tr key={d.id} data-testid="data-dataset-row">
                  <td className="wrap" style={{ maxWidth: 360 }}>
                    <b>{d.name ?? d.id}</b> <span className="badge neutral">{d.synthetic ? '示例行情（合成）' : (KIND[d.kind] ?? d.kind)}</span>
                    <div className="muted small" title={d.id}>{d.id}</div>
                    {d.stale_codes ? (
                      <div className="small" style={{ color: 'var(--bad)', marginTop: 2 }}
                        title={(d.stale_examples ?? []).join('、')}>
                        掉队 {d.stale_codes} 个代码{d.stale_examples?.length ? `：${d.stale_examples.slice(0, 3).join('、')}` : ''}
                      </div>
                    ) : null}
                    {d.by_exchange ? <div className="muted small">{Object.entries(d.by_exchange).map(([k, v]) => `${k} ${v}`).join(' · ')}</div> : null}
                    {d.freqs ? (
                      <div className="muted small">
                        {(['1d', '1m'] as const).filter((f) => d.freqs?.[f]).map((f) => {
                          const m = d.freqs![f]
                          const label = f === '1d' ? '日线' : '分钟线'
                          if (!m.years) return m.per_code_csv_years ? `${label} 按代码 ${m.per_code_csv_years[0]}–${m.per_code_csv_years[1]}` : `${label}`
                          return `${label} ${m.years[0]}–${m.years[1]}`
                        }).join('；')}
                      </div>
                    ) : null}
                    {d.tables !== undefined && d.tables !== null ? <div className="muted small">{d.tables} 张基础表</div> : null}
                    {d.sample_note ? <div className="muted small">{d.sample_note}</div> : null}
                  </td>
                  <td className="small" style={{ textAlign: 'right' }}>{d.rows == null ? '—' : d.rows.toLocaleString('zh-CN')}</td>
                  <td className="small">
                    {d.range ? <span>{d.range[0]} ~ {d.range[1]}</span> : <span className="muted">—</span>}
                    {d.codes ? <div className="muted">{d.codes.toLocaleString('zh-CN')} 个代码</div> : null}
                  </td>
                  <td className="small" style={{ textAlign: 'right' }}>{d.size === undefined ? '—' : fmtBytes(d.size)}</td>
                  <td className="small muted">{when(d.updated)}</td>
                  <td>
                    <div className="row" style={{ gap: 6 }}>
                      <button type="button" className="ghost small" onClick={() => setOpenId(openId === d.id ? null : d.id)}
                        data-testid="data-dataset-view">查看</button>
                      {d.auditable ? (
                        <button type="button" className="ghost small" disabled={busy === d.id} onClick={() => void runAudit(d.id)}
                          data-testid="data-dataset-audit">体检</button>
                      ) : d.audit_note ? (
                        <span className="muted small" title={d.audit_note}>体检不了</span>
                      ) : null}
                      {d.deletable ? (
                        <button type="button" className="ghost small" disabled={busy === d.id} onClick={() => void remove(d)}
                          data-testid="data-dataset-remove">删除</button>
                      ) : <span className="muted small" title={d.note}>只读</span>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data.errors.map((e) => (
        <p key={e.path} className="small" style={{ color: 'var(--bad)', marginTop: 8 }}>读不了：{e.path} — {e.error}</p>
      ))}
      {openId && (
        <div className="card" style={{ marginTop: 14 }} data-testid="data-dataset-detail">
          <h2>{openId}</h2>
          {!detail ? <p className="muted small">读取中…</p> : (
            <>
              {detail.note && <p className="muted small" data-testid="data-dataset-note">{detail.note}</p>}
              {detail.tables ? (
                <div className="table-wrap" style={{ maxHeight: 420, overflow: 'auto' }} data-testid="data-hub-tables">
                  <table>
                    <thead><tr><th>表</th><th style={{ textAlign: 'right' }}>行数</th><th style={{ textAlign: 'right' }}>列</th><th>说明</th></tr></thead>
                    <tbody>
                      {detail.tables.map((t) => (
                        <tr key={t.name}>
                          <td className="small">{t.name}</td>
                          <td className="small" style={{ textAlign: 'right' }}>{t.rows === null || t.rows === undefined ? '—' : t.rows.toLocaleString('zh-CN')}</td>
                          <td className="small" style={{ textAlign: 'right' }}>{t.cols}</td>
                          <td className="small muted">{t.desc ?? ''}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
              {(detail.dataset.columns ?? []).length > 0 && (
                <p className="small"><b>列</b>：{(detail.dataset.columns ?? []).join('、')}</p>
              )}
              {Object.keys(detail.nulls ?? {}).length > 0 && (
                <p className="muted small">空值比例：{Object.entries(detail.nulls ?? {}).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join('、')}</p>
              )}
              {detail.head.length > 0 ? (
                <div className="table-wrap">
                  <table>
                    <thead><tr>{Object.keys(detail.head[0] ?? {}).slice(0, 10).map((c) => <th key={c}>{c}</th>)}</tr></thead>
                    <tbody>
                      {detail.head.map((row, i) => (
                        <tr key={i}>{Object.keys(row).slice(0, 10).map((c) => <td key={c} className="small" title={row[c] ?? ''}>{(row[c] ?? '').slice(0, 24)}</td>)}</tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
              {detail.per_code && detail.per_code.length > 0 && (
                <p className="muted small" style={{ marginTop: 8 }}>
                  逐代码覆盖（掉队的在前）：{detail.per_code.slice(0, 10).map((r) => `${r.code} ${r.first}~${r.last}`).join('；')}
                  {detail.per_code.length >= 300 ? ' …最多列 300 个' : detail.per_code.length > 10 ? ` …共 ${detail.per_code.length} 个` : ''}
                </p>
              )}
            </>
          )}
          {openId === audit?.dataset && (
            <div style={{ marginTop: 10 }} data-testid="data-audit-result">
              <b>体检</b>：{audit.rows ?? '—'} 行 · {audit.codes ?? '—'} 个代码 · 范围 {(audit.range ?? []).join(' ~ ')}
              {audit.note ? <span className="muted">（{audit.note}）</span> : null}
              <div className="small" style={{ marginTop: 4 }}>
                {audit.issues.length === 0 ? '没有发现问题。' : audit.issues.map((x, i) => <div key={i}>· {x.detail ?? JSON.stringify(x)}</div>)}
              </div>
            </div>
          )}
        </div>
      )}
      {data.trash.length > 0 && (
        <details style={{ marginTop: 14 }} data-testid="data-trash">
          <summary>回收站（{data.trash.length} 条）</summary>
          {data.trash.map((t) => (
            <div key={t.id} className="row small" style={{ gap: 10, marginTop: 6 }}>
              <span className="wrap" style={{ maxWidth: 480 }}>{t.original}</span>
              <span className="muted">{fmtBytes(t.size)}</span>
              <button type="button" className="ghost small" onClick={() => void props.onTrash(t.id)} data-testid="data-trash-restore">恢复</button>
            </div>
          ))}
        </details>
      )}
    </>
  )
}

function JobsTab(props: { jobs: Job[]; ready: boolean; onError: (e: string) => void; onNotice: (m: string) => void; onChanged: () => void }): ReactNode {
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<Job | null>(null)
  const [historyOf, setHistoryOf] = useState<string | null>(null)
  const { jobs, onError } = props
  const [history, setHistory] = useState<Run[]>([])
  const [busy, setBusy] = useState('')
  // 刚建好的任务先就地显示：总目录重取要一两秒，此前这段时间「已建任务」与「还没有下载任务」会同屏（2026-12-23 录屏时看到）
  const [fresh, setFresh] = useState<Job | null>(null)
  useEffect(() => {
    if (fresh && jobs.some((j) => j.id === fresh.id)) setFresh(null)      // 重取到了就交还给总目录的数据
  }, [jobs, fresh])
  const shownJobs = fresh && !jobs.some((j) => j.id === fresh.id) ? [...jobs, fresh] : jobs
  const historyRunning = Boolean(historyOf && jobs.find((j) => j.id === historyOf)?.running)

  useEffect(() => {
    let alive = true
    setHistory([])
    if (!historyOf) return
    get<{ history: Run[] }>(`/api/qm/data-jobs/${encodeURIComponent(historyOf)}/history?limit=10`)
      .then((d) => alive && setHistory(d.history))
      .catch((e: unknown) => alive && onError(e instanceof ApiError ? e.message : String(e)))
    const timer = historyRunning
      ? window.setInterval(() => {
          get<{ history: Run[] }>(`/api/qm/data-jobs/${encodeURIComponent(historyOf)}/history?limit=10`)
            .then((d) => alive && setHistory(d.history)).catch(() => undefined)
        }, 5000)
      : 0
    return () => { alive = false; if (timer) window.clearInterval(timer) }
  }, [historyOf, historyRunning, onError])

  const act = async (id: string, fn: () => Promise<unknown>, done?: string) => {
    setBusy(id)
    props.onError('')
    try {
      await fn()
      if (done) props.onNotice(done)
      props.onChanged()
    } catch (err) {
      props.onError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy('')
    }
  }

  const describe = (j: Job): string => j.source === 'open'
    ? `${(MARKETS.find((m) => m[0] === j.market)?.[1]) ?? j.market}：${(j.codes ?? []).join('、')}`
    : `期权：${(j.exchanges ?? []).join('、')}`

  return (
    <>
      <div className="row" style={{ gap: 10, margin: '14px 0 10px', alignItems: 'center' }}>
        <button type="button" onClick={() => setCreating(true)} data-testid="data-job-new">
          <Icon name="refresh" size={14} /> 新建下载任务
        </button>
        <span className="muted small">
          任务定义在数据根 data/jobs/ 里，令牌不写进去（tushare 的令牌放 config.yaml 或环境变量）。定时的任务每天到点后拉库里没有的日子。
        </span>
      </div>
      {!props.ready ? <Empty title="加载中…" /> : shownJobs.length === 0 ? (
        <Empty title="还没有下载任务">比如建一个：A 股指数 000300.SH，从 2015 年起，每天 18:30 之后更新。</Empty>
      ) : (
        <div className="table-wrap">
          <table data-testid="data-jobs">
            <thead>
              <tr>
                <th>任务</th>
                <th>下什么</th>
                <th>节奏</th>
                <th>最近一次</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {shownJobs.map((j) => j.broken ? (
                <tr key={j.id}><td colSpan={5} className="small" style={{ color: 'var(--bad)' }}>{j.id}：任务文件坏了 — {j.broken}</td></tr>
              ) : (
                <tr key={j.id} data-testid="data-job-row">
                  <td className="wrap" style={{ maxWidth: 240 }}>
                    <b>{j.title || j.id}</b>
                    <div className="muted small">{j.id}</div>
                    {j.notes ? <div className="muted small clamp" title={j.notes}>{j.notes}</div> : null}
                  </td>
                  <td className="small wrap" style={{ maxWidth: 320 }}>
                    {describe(j)}
                    <div className="muted">{j.start} → {j.end ?? '今天'}{j.adjust ? ` · ${j.adjust}` : ''}</div>
                  </td>
                  <td className="small">
                    {j.cadence === 'manual' ? <span className="muted">只在手动时跑</span> : (
                      <span>{j.cadence === 'daily' ? '每天' : '每周一'} {j.at} 之后<div className="muted">下次 {when(j.next_due)}</div></span>
                    )}
                    <div style={{ marginTop: 4 }}>
                      <span className={`badge ${j.enabled || j.cadence === 'manual' ? 'neutral' : 'warn'}`}>{j.cadence === 'manual' ? '手动' : j.enabled ? '定时开着' : '定时停了'}</span>
                      {j.running ? <span className="badge ok" style={{ marginLeft: 6 }}>正在跑</span> : null}
                    </div>
                  </td>
                  <td className="small">
                    {statusBadge(j.last)}
                    {j.last ? (
                      <div className="muted">结束于 {when(j.last.finished)} · 新增 {j.last.rows ?? 0} 行{j.last.up_to_date ? ` · 已是最新 ${j.last.up_to_date} 个` : ''}</div>
                    ) : null}
                    {j.last?.error ? <div className="small clamp" style={{ color: 'var(--bad)' }} title={j.last.error}>{j.last.error}</div> : null}
                  </td>
                  <td>
                    <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                      <button type="button" className="ghost small" disabled={j.running || busy === j.id}
                        onClick={() => void act(j.id, () => post(`/api/qm/data-jobs/${encodeURIComponent(j.id)}/run`, {}), `已让「${j.id}」在后台跑`)}
                        data-testid="data-job-run">立即运行</button>
                      <button type="button" className="ghost small" onClick={() => setHistoryOf(historyOf === j.id ? null : j.id)}
                        data-testid="data-job-history">历史</button>
                      <button type="button" className="ghost small" disabled={busy === j.id || j.cadence === 'manual'}
                        title={j.cadence === 'manual' ? '手动任务没有定时可停' : ''}
                        onClick={() => void act(j.id, () => patch(`/api/qm/data-jobs/${encodeURIComponent(j.id)}`, { enabled: !j.enabled }))}
                        data-testid="data-job-toggle">{j.enabled ? '停掉定时' : '打开定时'}</button>
                      <button type="button" className="ghost small" onClick={() => setEditing(j)} data-testid="data-job-edit">改</button>
                      <button type="button" className="ghost small" disabled={j.running || busy === j.id}
                        onClick={() => { if (confirm(`删除下载任务「${j.id}」？已下载的数据不动。`)) void act(j.id, () => del(`/api/qm/data-jobs/${encodeURIComponent(j.id)}`)) }}
                        data-testid="data-job-remove">删除</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {historyOf && (
        <div className="card" style={{ marginTop: 14 }} data-testid="data-job-history-box">
          <h2>{historyOf} 的运行记录</h2>
          {history.length === 0 ? <p className="muted small">还没跑过</p> : history.map((r, i) => (
            <div key={i} className="row small" style={{ gap: 10, marginTop: 4 }}>
              {statusBadge(r)}
              <span className="muted">{when(r.finished)} · {r.trigger === 'schedule' ? '到点自动' : r.trigger === 'cli' ? '命令行' : r.trigger === 'stale-lock' ? '清理残留' : '手动'}</span>
              <span>新增 {r.rows ?? 0} 行{r.up_to_date ? ` · 已是最新 ${r.up_to_date} 个` : ''} · {r.seconds ?? 0} 秒</span>
              {r.error ? <span className="clamp" style={{ color: 'var(--bad)' }} title={r.error}>{r.error}</span> : null}
            </div>
          ))}
        </div>
      )}
      {creating && <JobForm onClose={() => setCreating(false)} onError={props.onError}
        onDone={(msg, created) => { setCreating(false); if (created) setFresh(created); props.onNotice(msg); props.onChanged() }} />}
      {editing && <JobForm job={editing} onClose={() => setEditing(null)} onError={props.onError}
        onDone={(msg) => { setEditing(null); props.onNotice(msg); props.onChanged() }} />}
    </>
  )
}

function JobForm(props: { job?: Job; onClose: () => void; onError: (e: string) => void; onDone: (m: string, created?: Job) => void }): ReactNode {
  const { job } = props
  const [source, setSource] = useState<'open' | 'options'>(job?.source ?? 'open')
  const [market, setMarket] = useState(job?.market ?? 'cn_index')
  const [codes, setCodes] = useState((job?.codes ?? []).join(','))
  const [exchanges, setExchanges] = useState((job?.exchanges ?? ['SSE']).join(','))
  const [start, setStart] = useState(job?.start ?? '2015-01-01')
  const [end, setEnd] = useState(job?.end ?? '')
  const [adjust, setAdjust] = useState(job?.adjust ?? '')
  const [cadence, setCadence] = useState(job?.cadence ?? 'manual')
  const [at, setAt] = useState(job?.at ?? '18:30')
  const [title, setTitle] = useState(job?.title ?? '')
  const [notes, setNotes] = useState(job?.notes ?? '')
  const [id, setId] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    try {
      const body: Record<string, unknown> = {
        source, start, cadence, title: title.trim() || null, notes: notes.trim() || null,
      }
      if (source === 'open') Object.assign(body, { market, codes: codes.split(/[,，]/).map((c) => c.trim()).filter(Boolean), adjust: adjust || null })
      else Object.assign(body, { exchanges: exchanges.split(/[,，]/).map((c) => c.trim().toUpperCase()).filter(Boolean) })
      if (cadence === 'manual') Object.assign(body, { at: null })
      else Object.assign(body, { at })
      if (job) {
        await patch(`/api/qm/data-jobs/${encodeURIComponent(job.id)}`, body)
        props.onDone(`已改「${job.id}」`)
      } else {
        const r = await post<{ job: Job }>('/api/qm/data-jobs', { id: id.trim(), ...body })
        props.onDone(`已建任务「${id.trim()}」`, r.job)
      }
    } catch (err) {
      props.onError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal title={job ? `改任务 ${job.id}` : '新建下载任务'} onClose={props.onClose}>
      <form onSubmit={(e) => void submit(e)} className="form" data-testid="data-job-form">
        {!job && (
          <label>任务名<input value={id} onChange={(e) => setId(e.target.value.toLowerCase())} placeholder="cn-index-daily" required
            pattern={'[a-z0-9][a-z0-9\\-]{0,47}'} data-testid="data-job-id" /></label>
        )}
        <label>一句话说明<input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="沪深 300 与中证 500 日线" /></label>
        <label>数据来源
          <select value={source} onChange={(e) => setSource(e.target.value as 'open' | 'options')} disabled={Boolean(job)} data-testid="data-job-source">
            <option value="open">开源日线（akshare / yfinance）</option>
            <option value="options">tushare 期权行情</option>
          </select>
        </label>
        {source === 'open' ? (
          <>
            <label>市场
              <select value={market} onChange={(e) => setMarket(e.target.value)} data-testid="data-job-market">
                {MARKETS.map(([k, label]) => <option key={k} value={k}>{label}（{k}）</option>)}
              </select>
            </label>
            <label>代码（逗号分隔）<input value={codes} onChange={(e) => setCodes(e.target.value)} placeholder="000300.SH,000905.SH" required data-testid="data-job-codes" /></label>
            <label>复权
              <select value={adjust} onChange={(e) => setAdjust(e.target.value)}>
                <option value="">按市场缺省（个股与基金前复权，指数与期货不复权）</option>
                <option value="qfq">前复权</option><option value="hfq">后复权</option><option value="none">不复权</option>
              </select>
            </label>
          </>
        ) : (
          <label>交易所（逗号分隔）<input value={exchanges} onChange={(e) => setExchanges(e.target.value)} required data-testid="data-job-exchanges" />
            <span className="muted small">{EXCHANGES.join(' / ')}；令牌不写在这里——放数据根 config.yaml 的 tushare_conf 或环境变量</span></label>
        )}
        <div className="grid cols-2">
          <label>起始日期<input type="date" value={start} onChange={(e) => setStart(e.target.value)} required /></label>
          <label>结束日期<input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
            <span className="muted small">留空 = 每次跑到当天</span></label>
        </div>
        <div className="grid cols-2">
          <label>多久跑一次
            <select value={cadence} onChange={(e) => setCadence(e.target.value)} data-testid="data-job-cadence">
              <option value="manual">只在手动时跑</option><option value="daily">每天</option><option value="weekly">每周一</option>
            </select>
          </label>
          {cadence !== 'manual' && <label>几点之后算到期<input type="time" value={at} onChange={(e) => setAt(e.target.value)} required data-testid="data-job-at" /></label>}
        </div>
        <label>备注<textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} /></label>
        <div className="row" style={{ gap: 8, marginTop: 8 }}>
          <button type="submit" disabled={busy} data-testid="data-job-submit">{job ? '保存' : '建任务'}</button>
          <button type="button" className="secondary" onClick={props.onClose}>取消</button>
        </div>
      </form>
    </Modal>
  )
}
