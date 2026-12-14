// 「问题」页：按研究问题把多次运行聚在一起——试过什么、结论是什么、每一轮是谁让谁做的、用过哪些数据。
// 此前每次研究是一个孤立目录，同一个问题只能手选两三个并排看；这里是它的上一层。
import { useEffect, useState, type ReactNode } from 'react'
import { DomainChip, Empty, ErrorNote, PageHead, VerdictBadge, ago, fmtTokens, useApi, when } from './ui'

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
}
type TopicDetail = { key: string; title: string; domain: string; attempts: Attempt[]; passed: number
  data: { kind: string; name: string; calls: number; attempts: number }[] }

const KIND_LABEL: Record<string, string> = { market: '市场', code: '代码', file: '文件', param: '参数' }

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

export function TopicsPage({ onOpen }: { onOpen?: (slug: string) => void }): ReactNode {
  const q = useApi<{ topics: Topic[]; total_runs: number; computing: boolean; error?: string }>('/api/qm/topics')
  const [key, setKey] = useState('')
  const d = useApi<TopicDetail>(key ? `/api/qm/topics/detail?key=${encodeURIComponent(key)}` : null, [key])
  const computing = Boolean(q.data?.computing)
  useEffect(() => {
    if (!computing) return
    const t = window.setTimeout(() => q.reload(), 3000)
    return () => void window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [computing, q.data])

  if (key && d.data) {
    const t = d.data
    return (
      <div>
        <div className="chips" style={{ marginBottom: 10 }}>
          <button type="button" className="ghost small" onClick={() => setKey('')}>
            ← 所有问题
          </button>
          <DomainChip domain={t.domain} />
        </div>
        <h1 style={{ fontSize: 24, fontWeight: 750, letterSpacing: '-0.02em', margin: '0 0 6px', lineHeight: 1.25 }}>{t.title}</h1>
        <div className="muted" style={{ fontSize: 12.5, marginBottom: 12 }}>
          {t.attempts.length} 次尝试 · {t.passed} 次过门禁 · 首次 {when(t.attempts[t.attempts.length - 1]?.started_at ?? '')} · 最近 {ago(t.attempts[0]?.started_at ?? '')}
        </div>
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
                  <td style={{ whiteSpace: 'nowrap' }}>{when(a.started_at)}<br /><span className="muted small">{ago(a.started_at)}</span></td>
                  <td style={{ whiteSpace: 'nowrap' }}><VerdictBadge run={{ verdict: a.verdict, running: a.running, invalidated: a.invalidated, waiting: a.waiting }} /></td>
                  <td style={{ minWidth: 260 }}>{a.headline || <span className="muted">（没有结论）</span>}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>{a.rounds} 轮 · {a.turns} 步</td>
                  <td style={{ whiteSpace: 'nowrap' }}>{fmtTokens(a.input_tokens)} / {fmtTokens(a.output_tokens)}</td>
                  <td><Rounds a={a} /></td>
                  <td>
                    {onOpen && (
                      <button type="button" className="ghost small" onClick={() => onOpen(a.slug)}>打开</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    )
  }
  const topics = q.data?.topics ?? []
  return (
    <div>
      <PageHead
        title="问题"
        sub="同一个研究问题的所有尝试放在一处：试过几次、几次过门禁、最新结论是什么、每一轮是谁让谁做的、用过哪些数据。点一行看逐轮血缘。"
      />
      <ErrorNote error={q.error || d.error || q.data?.error || ''} />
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
                  <tr key={t.key} className="clickable" onClick={() => setKey(t.key)} style={{ cursor: 'pointer' }}>
                    <td style={{ maxWidth: 360 }}>
                      <b>{t.title}</b>
                      {t.running && <span className="badge run" style={{ marginLeft: 8 }}>进行中</span>}
                      {t.waiting && <span className="badge warn" style={{ marginLeft: 8 }}>等你回答</span>}
                    </td>
                    <td><DomainChip domain={t.domain} /></td>
                    <td>{t.attempts}</td>
                    <td>{t.passed}</td>
                    <td className="small" style={{ maxWidth: 380 }}>{t.latest_headline || <span className="muted">—</span>}</td>
                    <td style={{ whiteSpace: 'nowrap' }} className="small">{ago(t.latest_at)}<br /><span className="muted">{fmtTokens(t.tokens)} token</span></td>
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
    </div>
  )
}
