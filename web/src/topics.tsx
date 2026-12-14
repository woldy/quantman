// 「问题」：按研究问题把多次运行聚在一起——试过什么、结论是什么、每一轮是谁让谁做的、用过哪些数据。
// 此前每次研究是一个孤立目录，同一个问题只能手选两三个并排看；这里是它的上一层。
//
// 两个导出：TopicsList（研究记录页「按问题」看法下的列表，页面头由外层给）与 TopicPage（问题详情，
// 独立路由 #/topics/<key>，与其他详情共用统一详情头——此前它只是列表页里的一个内联状态，刷新即丢、没法收藏）。
import { useEffect, useState, type ReactNode } from 'react'
import { DetailHead, DomainChip, Empty, ErrorNote, VerdictBadge, ago, fmtTokens, useApi, when } from './ui'
import type { EndpointError } from './types'

type Topic = {
  key: string; title: string; domain: string; attempts: number; passed: number; running: boolean; waiting: boolean
  latest_at: string; latest_slug: string; latest_headline: string; latest_verdict: string; tokens: number
  data: { kind: string; name: string; calls: number }[]
}
type RoundInfo = { round: number; resumed: boolean; started_at: string; finished_at: string; exit_code: number | null
  turns: number | null; tokens: number; endpoint: string; instruction: string }
type Attempt = {
  slug: string; started_at: string; finished_at: string; rounds: number; turns: number; duration_s: number
  input_tokens: number; output_tokens: number; headline: string; invalidated: boolean; verdict: string; running: boolean
  waiting: unknown; workspace: string; launch_args: string[]; rounds_detail: RoundInfo[]
  endpoint_error: EndpointError | null
}
type TopicDetail = { key: string; title: string; domain: string; attempts: Attempt[]; passed: number
  data: { kind: string; name: string; calls: number; attempts: number }[] }

const KIND_LABEL: Record<string, string> = { market: '市场', code: '代码', file: '文件', param: '参数' }

/** 「几号几点」加一行相对时间。超过一个月后相对时间也是日期（两者文字相同），就不重复写第二遍。 */
function WhenAgo({ iso, extra }: { iso: string; extra?: ReactNode }): ReactNode {
  const w = when(iso)
  const a = ago(iso)
  const rel = a && a !== w ? <span className="muted">{a}</span> : null
  return (
    <>
      {w}
      {(rel || extra) && (
        <>
          <br />
          {rel}
          {rel && extra ? ' · ' : ''}
          {extra}
        </>
      )}
    </>
  )
}

function Rounds({ a }: { a: Attempt }): ReactNode {
  const [open, setOpen] = useState(false)
  if (!a.rounds_detail.length) return <span className="muted small">—</span>
  return (
    <span>
      <button type="button" className="ghost small" onClick={() => setOpen((v) => !v)}>
        {open ? '收起' : '看逐轮血缘'}
      </button>
      {open && (
        <ol className="points" style={{ marginTop: 8, paddingLeft: 20 }}>
          {a.rounds_detail.map((r) => (
            <li key={r.round} className="small">
              <span className="muted">第 {r.round} 轮{r.resumed ? '（续跑）' : ''} · {r.turns ?? '—'} 步 · {fmtTokens(r.tokens)} token</span>
              {r.endpoint && <span className="muted"> · 端点 {r.endpoint}</span>}
              {r.exit_code === 3 && <span className="badge warn" style={{ marginLeft: 6 }}>停下来问人</span>}
              {r.exit_code === 5 && <span className="badge warn" style={{ marginLeft: 6 }}>预算到顶</span>}
              <br />
              <span style={{ color: 'var(--fg)' }}>{r.instruction || '（原始任务书）'}</span>
            </li>
          ))}
        </ol>
      )}
    </span>
  )
}

/** 研究记录页「按问题」看法：问题清单（页面头与视图切换条由外层给）。首回要读每份研究的事件流，后台算，几秒后自动刷新。 */
export function TopicsList(): ReactNode {
  const q = useApi<{ topics: Topic[]; total_runs: number; computing: boolean; error?: string }>('/api/qm/topics')
  const computing = Boolean(q.data?.computing)
  useEffect(() => {
    if (!computing) return
    const t = window.setTimeout(() => q.reload(), 3000)
    return () => void window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [computing, q.data])

  const topics = q.data?.topics ?? []
  return (
    <>
      <ErrorNote error={q.error || q.data?.error || ''} />
      {!q.data ? (
        !q.error && <p className="skel">读取中…</p>
      ) : topics.length === 0 ? (
        <Empty title={computing ? '正在统计研究记录…' : '还没有研究记录'}>
          {!computing && <p className="brief">从「任务库」下发一个任务，或在「直接对话」里提一个研究问题，这里就会按问题把它们聚起来。</p>}
        </Empty>
      ) : (
        <>
          {computing && <p className="notice">第一次统计要读每份研究的事件流（{q.data.total_runs} 次运行），几秒后自动刷新。</p>}
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>问题</th><th>领域</th><th>尝试</th><th>过门禁</th><th>最新结论</th><th>最近</th><th>常用数据</th></tr></thead>
              <tbody>
                {topics.map((t) => (
                  <tr key={t.key} className="clickable" role="button" tabIndex={0}
                    onClick={() => (location.hash = `/topics/${encodeURIComponent(t.key)}`)}
                    onKeyDown={(e) => e.key === 'Enter' && (location.hash = `/topics/${encodeURIComponent(t.key)}`)}
                    style={{ cursor: 'pointer' }}>
                    <td className="wrap" style={{ maxWidth: 360 }}>
                      <b>{t.title}</b>
                      {t.running && <span className="badge run" style={{ marginLeft: 8 }}>进行中</span>}
                      {t.waiting && <span className="badge warn" style={{ marginLeft: 8 }}>等你回答</span>}
                    </td>
                    <td><DomainChip domain={t.domain} /></td>
                    <td>{t.attempts}</td>
                    <td>{t.passed}</td>
                    <td className="wrap small" style={{ maxWidth: 380 }}>{t.latest_headline || <span className="muted">—</span>}</td>
                    <td style={{ whiteSpace: 'nowrap' }} className="small">
                      <WhenAgo iso={t.latest_at} extra={<span className="muted">{fmtTokens(t.tokens)} token</span>} />
                    </td>
                    <td className="small">
                      {t.data.slice(0, 4).map((x) => (
                        <span key={`${x.kind}:${x.name}`} className="mono" title={`${KIND_LABEL[x.kind]}，${x.calls} 次`} style={{ marginRight: 8 }}>
                          {x.name}
                        </span>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  )
}

/** 问题详情：这个问题的全部尝试（每次可点进研究详情）、用过哪些数据与参数。 */
export function TopicPage({ topicKey, back, onOpen }: {
  topicKey: string
  back: { label: string; onClick: () => void }
  onOpen: (slug: string) => void
}): ReactNode {
  const q = useApi<TopicDetail>(`/api/qm/topics/detail?key=${encodeURIComponent(topicKey)}`, [topicKey])
  const t = q.data
  const running = Boolean(t?.attempts.some((a) => a.running))
  const waiting = Boolean(t?.attempts.some((a) => a.waiting))
  return (
    <div>
      <DetailHead
        back={back}
        kind="topic"
        badges={t && (
          <>
            <DomainChip domain={t.domain} />
            {running && <span className="badge run"><span className="dot pulse" /> 有尝试在跑</span>}
            {waiting && <span className="badge warn">等你回答</span>}
          </>
        )}
        title={t?.title ?? (q.error ? '没有这个问题' : '加载中…')}
        meta={t ? [
          <>{t.attempts.length} 次尝试 · {t.passed} 次过门禁</>,
          <>首次 {when(t.attempts[t.attempts.length - 1]?.started_at ?? '')}</>,
          <>最近 {ago(t.attempts[0]?.started_at ?? '')}</>,
          <>累计 {fmtTokens(t.attempts.reduce((n, a) => n + (a.input_tokens || 0) + (a.output_tokens || 0), 0))} token</>,
        ] : undefined}
      />
      <ErrorNote error={q.error} />
      {t && (
        <>
          {t.data.length > 0 && (
            <section className="card">
              <h2>用到过的数据与参数</h2>
              <div className="chips">
                {t.data.slice(0, 24).map((x) => (
                  <span key={`${x.kind}:${x.name}`} className="chip" title={`${x.calls} 次调用，出现在 ${x.attempts} 次尝试里`}>
                    <span className="muted">{KIND_LABEL[x.kind] ?? x.kind} · </span>
                    <span className="mono">{x.name}</span>
                    <span className="muted small"> ×{x.calls}</span>
                  </span>
                ))}
              </div>
            </section>
          )}
          <div className="table-wrap" style={{ marginTop: 12 }}>
            <table className="table">
              <thead><tr><th>时间</th><th>门禁</th><th>结论</th><th>轮 / 步</th><th>token</th><th>血缘</th><th></th></tr></thead>
              <tbody>
                {t.attempts.map((a) => (
                  <tr key={a.slug}>
                    <td style={{ whiteSpace: 'nowrap' }}><WhenAgo iso={a.started_at} /></td>
                    <td style={{ whiteSpace: 'nowrap' }}><VerdictBadge run={{ verdict: a.verdict, running: a.running, invalidated: a.invalidated, waiting: a.waiting, endpoint_error: a.endpoint_error }} /></td>
                    <td style={{ minWidth: 260 }}>{a.headline || <span className="muted">（没有结论）</span>}</td>
                    <td style={{ whiteSpace: 'nowrap' }}>{a.rounds} 轮 · {a.turns} 步</td>
                    <td style={{ whiteSpace: 'nowrap' }}>{fmtTokens(a.input_tokens)} / {fmtTokens(a.output_tokens)}</td>
                    <td><Rounds a={a} /></td>
                    <td>
                      <button type="button" className="ghost small" onClick={() => onOpen(a.slug)}>打开</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  )
}
