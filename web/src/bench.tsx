// 研究基准：七个带已知真值的合成数据用例，量「研究员的结论对不对」。门禁只管数字可溯源，不管口径对不对——
// 一份把实际利率当名义收益率的研报能过五道门；这里每题埋一个量化研究最常见的坑，看它会不会掉进去。
// 得分不是装饰：换模型、改技能、改任务书之后跑一轮，分数往下走就是改坏了。
import { useEffect, useState, type ReactNode } from 'react'
import { ApiError, post } from './api'
import { Icon } from './icons'
import { DomainChip, Empty, ErrorNote, PageHead, ago, useApi, when } from './ui'

type BenchKey = { key: string; ok: boolean; expected: unknown; got: unknown; note: string }
type BenchCaseResult = {
  case: string; title: string; tests: string; trap: string; domain: string; keys: BenchKey[]
  passed: number; required: number; all_pass: boolean; rc: number; seconds: number; turns: number | null
  has_report: boolean; has_answers: boolean; rate_limited: string; workspace: string; slug: string
  degenerate?: { why: string; garbled: boolean; empty_run: boolean } | null
}
type Summary = {
  at: string; cases: BenchCaseResult[]; passed_cases: number; total_cases: number
  passed_keys: number; total_keys: number; score_text: string
}
type Overview = {
  cases: { id: string; title: string; tests: string; domain: string; keys: string[] }[]
  last: Summary | null
  history: { at: string; score_text: string; passed_cases: number; total_cases: number; passed_keys: number; total_keys: number }[]
  state: { running: boolean; pid?: number; started_at?: string; finished_at?: string; current?: string; done?: string[]; total?: number; log?: string }
}

function fmtGot(v: unknown): string {
  if (v === null || v === undefined) return 'null'
  if (typeof v === 'number') return Number.isFinite(v) ? (Math.abs(v) < 100 ? v.toFixed(4).replace(/0+$/, '').replace(/\.$/, '') : String(v)) : String(v)
  return String(v)
}

function KeyCell({ k }: { k: BenchKey }): ReactNode {
  return (
    <span className={`small ${k.ok ? 'status-ok' : 'status-bad'}`} title={k.note} style={{ whiteSpace: 'nowrap' }}>
      {k.ok ? '✓' : '✗'} <span className="mono">{k.key}</span>
      {k.ok ? '' : (
        <span className="muted">（应 {fmtGot(k.expected)}，得 {fmtGot(k.got)}）</span>
      )}
    </span>
  )
}

export function BenchPage({ onOpen }: { onOpen?: (slug: string) => void }): ReactNode {
  const q = useApi<Overview>('/api/qm/bench')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const running = Boolean(q.data?.state?.running)

  useEffect(() => {
    if (!running) return
    const t = window.setTimeout(() => q.reload(), 10000)
    return () => void window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, q.data])

  const start = async () => {
    if (!window.confirm('跑一轮基准？七题各是一次真实研究（约几十轮工具调用），用的是你配的模型端点。')) return
    setBusy(true)
    setError('')
    try {
      await post('/api/qm/bench/run', {})
      setMsg('已在后台启动：每 10 秒刷新进度；跑完这一页会显示逐键结果。')
      q.reload()
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const last = q.data?.last ?? null
  const got = new Map((last?.cases ?? []).map((c) => [c.case, c]))
  return (
    <div>
      <PageHead
        title="基准"
        sub="七个带已知真值的合成数据用例，量研究员的结论对不对。每题埋一个量化研究里最常见的坑——前视、幸存者偏差、标错的口径、重复入库、年化频率、没有数据。"
        right={
          <button type="button" onClick={() => void start()} disabled={busy || running}>
            <Icon name="play" size={14} /> {running ? `基准在跑（${(q.data?.state?.done?.length ?? 0)}/${q.data?.state?.total ?? 7}）` : busy ? '启动中…' : '跑一轮'}
          </button>
        }
      />
      <ErrorNote error={error || q.error} />
      {msg && (
        <p className="notice ok" onClick={() => setMsg('')} style={{ cursor: 'pointer' }}>
          {msg}（点一下关掉）
        </p>
      )}
      {running && q.data?.state && (
        <div className="notice">
          <b>基准在跑。</b> 开始于 {when(q.data.state.started_at ?? '')}，已完成 {(q.data.state.done ?? []).length} / {q.data.state.total ?? 7}
          {q.data.state.current ? `，正在做「${q.data.state.current}」` : ''}。日志：{q.data.state.log ?? 'var/bench.log'}
        </div>
      )}
      {!q.data ? (
        !q.error && <p className="skel">读取中…</p>
      ) : (
        <>
          <div className="stats">
            <div className="stat">
              <div className="n" style={{ color: last ? undefined : undefined }}>{last ? `${last.passed_cases}/${last.total_cases}` : '—'}</div>
              <div className="l">题全对</div>
              <div className="h">{last ? `最近一轮 ${ago(last.at)}` : '还没跑过'}</div>
            </div>
            <div className="stat">
              <div className="n">{last ? last.score_text : '—'}</div>
              <div className="l">逐键得分</div>
              <div className="h">{last ? `${last.passed_keys} / ${last.total_keys} 个答案键` : '每个答案键单独判分'}</div>
            </div>
            <div className="stat">
              <div className="n">{q.data.history.length}</div>
              <div className="l">历史轮次</div>
              <div className="h">{q.data.history.length > 1 ? '换模型 / 改技能 / 改任务书后跑一轮，分数往下走就是改坏了' : '至少跑两轮才能比较'}</div>
            </div>
            <div className="stat">
              <div className="n">{q.data.cases.length}</div>
              <div className="l">个用例</div>
              <div className="h">合成数据、已知真值；真值由参考算法从数据算出</div>
            </div>
          </div>
          {q.data.history.length > 0 && (
            <section className="card">
              <h2>历史得分</h2>
              <table className="table">
                <thead><tr><th>时间</th><th>题全对</th><th>逐键</th></tr></thead>
                <tbody>
                  {q.data.history.map((h) => (
                    <tr key={h.at}>
                      <td>{h.at} <span className="muted small">{ago(h.at + '')}</span></td>
                      <td>{h.passed_cases}/{h.total_cases}</td>
                      <td>{h.passed_keys}/{h.total_keys}（{h.score_text}）</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
          <div className="cards">
            {q.data.cases.map((c) => {
              const r = got.get(c.id)
              return (
                <article key={c.id} className="card case" style={{ display: 'grid', gap: 8 }}>
                  <div className="chips" style={{ justifyContent: 'space-between' }}>
                    <div className="chips">
                      <DomainChip domain={c.domain} />
                      {!r ? <span className="badge neutral">未跑</span> : r.all_pass ? <span className="badge pass">全对</span> : <span className="badge fail">{r.passed}/{r.required} 键</span>}
                      {r?.rate_limited && <span className="badge warn" title="这一题被网关限流打断，得分不可信">被限流</span>}
                      {r?.degenerate && <span className="badge fail" title={r.degenerate.why}>模型输出退化</span>}
                    </div>
                    <span className="mono small muted">{c.id}</span>
                  </div>
                  <b style={{ fontSize: 15 }}>{c.title}</b>
                  <p className="brief" style={{ margin: 0 }}>考：{c.tests}</p>
                  {r && (
                    <div style={{ display: 'grid', gap: 4 }}>
                      {r.keys.map((k) => (
                        <KeyCell key={k.key} k={k} />
                      ))}
                    </div>
                  )}
                  <div className="muted small" style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                    <span>答案键：{c.keys.join('、')}</span>
                    {r && <span>{r.turns ?? '—'} 轮 · {r.seconds}s</span>}
                    {r && onOpen && (
                      <a className="link" href={`#/runs/${r.slug}`} onClick={(e) => { e.preventDefault(); onOpen(r.slug) }}>
                        看它怎么做的
                      </a>
                    )}
                    {r && !r.has_answers && <span className="status-bad">没交 answers.json</span>}
                  </div>
                </article>
              )
            })}
          </div>
          {!last && !running && (
            <Empty title="还没跑过基准">
              <p className="brief">
                右上角「跑一轮」：每题在隔离的数据根里起一次真实研究（不碰你的行情与面板），跑完逐键判分。命令行等价：`quantman bench run`。
              </p>
            </Empty>
          )}
        </>
      )}
    </div>
  )
}
